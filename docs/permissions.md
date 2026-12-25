# Permissions and trust

HarneSSS has one permission path for agent actions plus separate, explicit trust gates for project configuration, project content/instructions, and plugins. Nothing is silently approved by model output, tool output, project files, or plugins.

## Model tool permissions

- **Write/file actions and shell commands** go through the agent's permission layer before execution. The UI shows the exact resolved action; approval is explicit and idempotent. Headless `harness ask --json` emits a `permission` event and requires `--yes` (approved) or an explicit decision; without approval it fails closed and does not execute. In the TUI, answer `y`/`n` while a decision is pending; `/clear` cannot hide a pending decision.
- **Optional capability tools** (`search`, `find`, `json`, `pick`, `diff`, `web_search`) are additionally gated by the installer configuration and the capability approval path. Disabled/invalid calls return ordered `ERROR invalid or disabled tool call` results and do not spawn anything. Web search requires approval and refuses before reading the entry or spawning if not approved, even if a malformed/legacy manifest omits `network`.
- **Outside-workspace reads/writes** are refused or require explicit resolved-path approval and descriptor-verified confinement; symlinks/intermediate swaps fail closed. A cancellation/decision failure keeps the action denied; an uncertain interrupted action is recorded as uncertain and not replayed.
- **ACP `session/request_permission`** supports per-session in-memory `allow_once`, `reject_once`, `allow_always`, and `reject_always`. **Boundary:** allow-always/reject-always are keyed by **tool name only** for the session (e.g. all later `write_file` calls, regardless of path, are auto-decided); they are not durable across processes. See [sessions.md](sessions.md).

## Project trust

- `.harness/config.json` may set only `model`, `max_turns`, and `timeout_ms` (lowering limits only); it cannot set provider/base_url/API key/approval. `.harness` symlinks are refused.
- **Project plugins**: installing or selecting a project-origin plugin requires explicit `--trust-project` in addition to being pinned; untrusted project entries are reported as `untrusted`/profile-denied. Dependencies must be enabled and trusted at their pinned version.
- **Project content and AGENTS.md**: project-origin content requires `--project WORKSPACE --trust-project` at install, and runtime resolve/read requires the normalized workspace to be present in the exact workspace trust roots (`harness content trust add WORKSPACE` / `remove`). Symlinked `.git`/paths are skipped/refused; project-origin content is only usable in the workspace whose normalized root matches and remains trusted. Prompt-injection text is data: injected skill/workspace blocks cannot alter capabilities, permissions, or tool approval; kind-2 prompt bodies are not injected on the wire and injected blocks never enter session logs/snapshots.
- **Project config** cannot grant itself approvals, extensions, or credentials.

## Plugin permissions and boundaries

Extension manifests declare `permissions` from the allowlist `fs.read`, `fs.write`, `process`, `network` (no duplicates, unknown keys refused).

- **Enforced at runtime:** `network`-declaring plugins and any `web-search` capability require explicit `--yes` approval before entry read/spawn; `web-search` is treated as network-equivalent even if its manifest omits `network`. Installed plugins must be enabled and trusted and provide the requested capability; the entry is read from a no-follow descriptor, SHA-256 verified on those exact bytes, and exec'd through `/proc/self/fd/N` while the descriptor is held. All sidecars receive a fixed scrubbed environment (`PATH=/usr/bin:/bin`, `HOME=/nonexistent`, `LANG=C.UTF-8`, `LC_ALL=C.UTF-8`); only validated web-search configuration, a validated capability token, and the manager-delegation marker cross the boundary. Provider keys and other `HARNESS_*` paths are not inherited.
- **Declarative only:** `fs.read`, `fs.write`, and `process` manifest permissions are **not enforced** by an OS sandbox; installed extensions are explicitly trusted user executables running with the invoking user's OS permissions. There is no seccomp/namespace/container isolation. Do not install plugins you do not trust; `--trust-project` on project plugins is a trust decision.
- **Integrity:** manifests and entries are SHA-256 pinned; install/update/doctor/call verify through the audited external `/usr/bin/sha256sum` (never `std.crypto`), and immutable per-version content prevents silent replacement. Checksums are not signatures; a custom catalog authority is trusted by the administrator.
- **Lifecycle:** install/update/enable/disable/remove are guarded by a stable flock; updates/replacements that would break an enabled dependent are blocked; install is pathname-safe and refuses differing existing content; identical reinstall is idempotent. Failed installs roll back newly installed plugins (not claimed safe against concurrent writers).

## Secrets and redaction

- Provider API keys are stored only in a 0600 header file under a 0700 directory (or supplied via environment); they are never put in curl argv.
- Web-search auth files must be 0600 non-symlink regular files with traversal-free absolute paths. The sidecar snapshots the validated bytes into an unlinked `/proc/self/fd/N` header file for curl; the header is never in argv, and errors are category-only (no upstream body/curl stderr).
- Redaction replaces exact secret substrings across model history, sessions, NDJSON `ask`, ACP chunks, and TUI output. It is exact-substring replacement, not general DLP; encoded/transformed secrets are not guaranteed to be detected. Same-user access to 0600 files is outside this boundary.
- See [security.md](security.md) for the full reviewed threat model and accepted limitations.
