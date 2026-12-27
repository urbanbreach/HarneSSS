# Permissions and trust

HarneSSS has one permission path for agent actions plus separate, explicit trust gates for project configuration, project content/instructions, and plugins. Nothing is silently approved by model output, tool output, project files, or plugins.

## Permission modes

One compiled permission policy governs every model-originated tool action. The default is strict `ask`; every permissive mode is an explicit opt-in.

| Mode | Behavior |
| --- | --- |
| `ask` (default) | Prompt before every gated action; headless `ask` without `--yes` fails closed (`exit 3`) and does not execute. |
| `auto-edit` | Auto-approve `write_file` create/edit actions whose resolved target is inside the workspace. Shell, capability tools, and outside-workspace paths still ask (and still fail closed headless without `--yes`). |
| `auto` | Auto-approve every gated action: workspace and outside-workspace writes/reads, shell, capability tools, MCP/extension tools, and web search. Explicit opt-in; legacy headless `--yes` still approves gated prompts but keeps its prompt logging. |
| `read-only` | Deny every gated action with `ERROR permission denied`; ungated workspace reads, listing, search/find, json/pick/diff, and tool search remain allowed. Shell commands are denied as a class rather than parsed. |

Canonical mode names are `ask`, `auto-edit`, `auto`, and `read-only`. Input parsing also accepts `default` (`ask`), `accept-edits`/`acceptEdits` (`auto-edit`), `auto-approve`/`bypass`/`yolo` (`auto`), and `plan`/`deny` (`read-only`); labels and stored values are canonical. Invalid mode values fail closed at configuration load or CLI validation.

Where the mode comes from (later sources override earlier ones for that process):

- User configuration: `"permission_mode"` in `$XDG_CONFIG_HOME/harness/config.json` (default `ask`). Project `.harness/config.json` cannot set it.
- Environment: `HARNESS_PERMISSION_MODE=MODE`.
- CLI: `--permission-mode MODE` (and `=` form) on `ask`, `resume`, `rpc`, `json-v2`, `tui`, and `acp`, plus the top-level ask shorthand. `--yes` remains the legacy headless approval flag: it approves gated prompts (`ask --json` still emits the `permission` event before approving; JSON v2/RPC approve silently) and overrides a configured `read-only` mode; `--permission-mode auto` suppresses prompts entirely. An explicit `--permission-mode` wins over `--yes`.
- TUI runtime: `/permissions [MODE]`, the `/settings` **Permission mode** row, and `app.permissions.cycle` (default `alt+p`). Runtime changes are session-local and apply to subsequent actions/turns; the footer shows the active mode. Pending permission prompts and in-flight prompt requests block mode changes.
- RPC: `set_permission_mode {mode}` and `get_permission_mode`; changes emit `permission_mode_changed`, `get_state` reports `permissionMode`, and the mode applies to subsequent prompts and `bash` commands.

Mode changes affect only the same single action gate; capability allowlists, installer selection, extension enable/trust checks, MCP server configuration, plugin hashes, and project trust still apply. `auto` mode also passes the explicit approval flag to extension hooks, matching `--yes`; it does not enable disabled tools or trust untrusted plugins. In headless surfaces, modes that still produce an approval prompt continue to fail closed unless `--yes` is supplied.

## Model tool permissions

- **Write/file actions and shell commands** go through the agent's permission layer before execution under the active permission mode (`ask` by default). For actions that require approval in `ask`/`auto-edit`, the UI shows the exact resolved action and approval is explicit and idempotent. Headless `harness ask --json` emits a `permission` event for gated actions in `ask`/`auto-edit` and requires `--yes` (approved) or an explicit decision; without approval it fails closed and does not execute. In the TUI, answer `y`/`n` while a decision is pending; `/clear` cannot hide a pending decision. `auto` executes without a prompt; `read-only` denies without a prompt.
- **Optional capability tools** (`search`, `find`, `json`, `pick`, `diff`, `web_search`) are additionally gated by the installer configuration and the capability approval path. Disabled/invalid calls return ordered `ERROR invalid or disabled tool call` results and do not spawn anything. Web search requires approval in `ask`/`auto-edit` and refuses before reading the entry or spawning if not approved, even if a malformed/legacy manifest omits `network`; `auto` treats it like other gated actions, while `read-only` denies it.
- **Outside-workspace reads/writes** follow the active mode (`ask`/`auto-edit` require explicit resolved-path approval, `read-only` denies, `auto` permits) and use descriptor-verified confinement; symlinks/intermediate swaps fail closed. A cancellation/decision failure keeps the action denied; an uncertain interrupted action is recorded as uncertain and not replayed.
- **ACP `session/request_permission`** supports per-session in-memory `allow_once`, `reject_once`, `allow_always`, and `reject_always` for actions that reach the prompt in `ask`/`auto-edit`; `auto` and `read-only` decisions happen before a prompt is emitted. **Boundary:** allow-always/reject-always are keyed by **tool name only** for the session (e.g. all later `write_file` calls, regardless of path, are auto-decided); they are not durable across processes. See [sessions.md](sessions.md).

## Project trust

- `.harness/config.json` may set only `model` and `timeout_ms` (lowering the timeout only); it cannot set provider/base_url/API key, `permission_mode`/approval, or unknown keys. `.harness` symlinks are refused.
- **Project plugins**: installing or selecting a project-origin plugin requires explicit `--trust-project` in addition to being pinned; untrusted project entries are reported as `untrusted`/profile-denied. Dependencies must be enabled and trusted at their pinned version.
- **Project content and AGENTS.md**: project-origin content requires `--project WORKSPACE --trust-project` at install, and runtime resolve/read requires the normalized workspace to be present in the exact workspace trust roots (`harness content trust add WORKSPACE` / `remove`). Symlinked `.git`/paths are skipped/refused; project-origin content is only usable in the workspace whose normalized root matches and remains trusted. Prompt-injection text is data: injected skill/workspace blocks cannot alter capabilities, permissions, or tool approval; kind-2 prompt bodies are not injected on the wire and injected blocks never enter session logs/snapshots.
- **Project config** cannot grant itself approvals, extensions, or credentials.

## Plugin permissions and boundaries

Extension manifests declare `permissions` from the allowlist `fs.read`, `fs.write`, `process`, `network` (no duplicates, unknown keys refused).

- **Enforced at runtime:** `network`-declaring plugins and any `web-search` capability require explicit approval (`--yes`, RPC `approve`, or an explicit `auto` permission mode) before entry read/spawn; `web-search` is treated as network-equivalent even if its manifest omits `network`. Installed plugins must be enabled and trusted and provide the requested capability; the entry is read from a no-follow descriptor, SHA-256 verified on those exact bytes, and exec'd through `/proc/self/fd/N` while the descriptor is held. All sidecars receive a fixed scrubbed environment (`PATH=/usr/bin:/bin`, `HOME=/nonexistent`, `LANG=C.UTF-8`, `LC_ALL=C.UTF-8`); only validated web-search configuration, a validated capability token, and the manager-delegation marker cross the boundary. Provider keys and other `HARNESS_*` paths are not inherited.
- **Declarative only:** `fs.read`, `fs.write`, and `process` manifest permissions are **not enforced** by an OS sandbox; installed extensions are explicitly trusted user executables running with the invoking user's OS permissions. There is no seccomp/namespace/container isolation. Do not install plugins you do not trust; `--trust-project` on project plugins is a trust decision.
- **Integrity:** manifests and entries are SHA-256 pinned; install/update/doctor/call verify through the audited external `/usr/bin/sha256sum` (never `std.crypto`), and immutable per-version content prevents silent replacement. Checksums are not signatures; a custom catalog authority is trusted by the administrator.
- **Lifecycle:** install/update/enable/disable/remove are guarded by a stable flock; updates/replacements that would break an enabled dependent are blocked; install is pathname-safe and refuses differing existing content; identical reinstall is idempotent. Failed installs roll back newly installed plugins (not claimed safe against concurrent writers).

## Secrets and redaction

- Provider API keys are stored only in a 0600 header file under a 0700 directory (or supplied via environment); they are never put in curl argv.
- Web-search auth files must be 0600 non-symlink regular files with traversal-free absolute paths. The sidecar snapshots the validated bytes into an unlinked `/proc/self/fd/N` header file for curl; the header is never in argv, and errors are category-only (no upstream body/curl stderr).
- Redaction replaces exact secret substrings across model history, sessions, NDJSON `ask`, ACP chunks, and TUI output. It is exact-substring replacement, not general DLP; encoded/transformed secrets are not guaranteed to be detected. Same-user access to 0600 files is outside this boundary.
- See [security.md](security.md) for the full reviewed threat model and accepted limitations.
