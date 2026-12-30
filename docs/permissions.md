# Permissions and trust

HarneSSS has one permission path for agent actions plus separate, explicit trust gates for project configuration, project content/instructions, and plugins. Nothing is silently approved by model output, tool output, project files, or plugins.

## Permission modes

One compiled permission policy governs every model-originated tool action. The default is strict `ask`; every permissive mode is an explicit opt-in.

| Mode | Behavior |
| --- | --- |
| `ask` (default) | Prompt before every gated action; headless `ask` without `--yes` fails closed (`exit 3`) and does not execute. |
| `auto-edit` | Auto-approve `write_file` create/edit actions whose resolved target is inside the workspace. Shell, capability tools, and outside-workspace paths still ask (and still fail closed headless without `--yes`). |
| `auto` | Auto-approve every gated action: workspace and outside-workspace writes/reads, shell, capability tools, MCP/extension tools, and web search. Explicit opt-in; legacy headless `--yes` still approves gated prompts but keeps its prompt logging. With the command sandbox active, shell commands that reference paths outside the workspace or match the dangerous-command classifier still ask; other shell commands auto-run under Work/Strict profiles (see Command sandbox). |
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

- **Write/file actions and shell commands** go through the agent's permission layer before execution under the active permission mode (`ask` by default). For actions that require approval in `ask`/`auto-edit`, the UI shows the exact resolved action and approval is explicit and idempotent. Headless `harness ask --json` emits a `permission` event for gated actions in `ask`/`auto-edit` and requires `--yes` (approved) or an explicit decision; without approval it fails closed and does not execute. In the TUI, answer `y`/`n` while a decision is pending; `/clear` cannot hide a pending decision. `auto` executes without a prompt except shell actions escalated to approval by the sandbox placement rules below; `read-only` denies without a prompt. Shell commands are additionally fenced as described in Command sandbox.
- **Optional capability tools** (`search`, `find`, `json`, `pick`, `diff`, `web_search`) are additionally gated by the installer configuration and the capability approval path. Disabled/invalid calls return ordered `ERROR invalid or disabled tool call` results and do not spawn anything. Web search requires approval in `ask`/`auto-edit` and refuses before reading the entry or spawning if not approved, even if a malformed/legacy manifest omits `network`; `auto` treats it like other gated actions, while `read-only` denies it.
- **Outside-workspace reads/writes** follow the active mode (`ask`/`auto-edit` require explicit resolved-path approval, `read-only` denies, `auto` permits) and use descriptor-verified confinement; symlinks/intermediate swaps fail closed. A cancellation/decision failure keeps the action denied; an uncertain interrupted action is recorded as uncertain and not replayed.
- **ACP `session/request_permission`** supports per-session in-memory `allow_once`, `reject_once`, `allow_always`, and `reject_always` for actions that reach the prompt in `ask`/`auto-edit`; `auto` and `read-only` decisions happen before a prompt is emitted. **Boundary:** allow-always/reject-always are keyed by **tool name only** for the session (e.g. all later `write_file` calls, regardless of path, are auto-decided); they are not durable across processes. See [sessions.md](sessions.md).

## Command sandbox

Model shell commands additionally pass through a Linux kernel fence (Landlock + seccomp; see [security.md](security.md) for design and limitations). Non-shell actions are never fenced.

Placement and precedence (later sources override earlier ones for that process):

- User configuration: `"sandbox": "on"|"offline"|"off"` in `$XDG_CONFIG_HOME/harness/config.json` (default `"on"`). Invalid values fail closed at configuration load. Project `.harness/config.json` cannot set it.
- Environment: `HARNESS_SANDBOX=on|offline|off`.
- CLI: `--sandbox LEVEL` (and `--sandbox=LEVEL`) on `ask`, `resume`, `acp`, `each`, and `race`, plus the top-level ask shorthand. Invalid values fail CLI validation (exit 2).
- TUI runtime: `/sandbox [LEVEL]` shows or changes the level. Changes are session-local and apply to subsequent actions/turns; a pending decision or in-flight request blocks changes.
- Diagnostics: `harness doctor` reports the effective level and probe readiness as a `sandbox:` note (`off`, `Landlock+seccomp ready; user+mount namespaces available`, `Landlock+seccomp ready`, or `unavailable (shell commands will fail or require approval)`).

Levels:

| Level | Behavior |
| --- | --- |
| `on` (default) | Fence shell commands with Landlock + seccomp; Work commands may use the network. |
| `offline` | Same as `on`, plus seccomp blocks `AF_INET`/`AF_INET6` sockets while allowing other families and local Unix sockets (subject to Landlock socket rules). The separate `--offline` flag controls provider/network policy, not this level. |
| `off` | No fence; ordinary permission decisions apply. |

Placement and profiles:

- **Open (unfenced):** non-shell actions always use Open. At levels `on`/`offline`, shell actions with a `cwd` outside the workspace or requesting `outside: true` require explicit approval and run Open only after approval; `read-only` denies them.
- **Work:** workspace writes, `/tmp`/`/var/tmp`/per-user temp and development caches are writable with system paths read-only and local sockets allowed. Approved inside-workspace shell commands in `ask`/`auto-edit` run Work; in `auto`, commands matching the dangerous-command classifier ask and then run Work, and recognized read-only commands auto-run Work without a prompt.
- **Strict:** workspace and system paths are read-only (temp directories remain writable) and all sockets except `AF_NETLINK` are denied. In `auto`, unclassified commands (not reaching outside, not flagged dangerous, and not recognized as read-only) auto-run under Strict without a permission prompt. `read-only` denies all shell commands as a class; `auto-edit` and `ask` still require approval first.
- **`outside: true`:** the shell tool's explicit outside request. It always requires approval, including in `auto` (and still asks at level `off`), fails closed in headless runs without approval/`--yes`, and is denied in `read-only`. A sandbox refusal note suggests retrying with `outside: true` after user approval; it never auto-approves.

Fail-closed behavior: if the fence cannot be prepared or applied (unsupported Landlock ABI, missing seccomp, spec/argv/exec failure, unavailable wrapper executable), the wrapper exits 126 and the command does not run; there is no silent unfenced fallback from `on`/`offline` placement. An unavailable optional mount namespace only drops mount-based hiding/read-only Git bindings while still applying Landlock + seccomp. Only selecting level `off` disables the fence; explicitly approved Open actions are the other unfenced shell path. In headless surfaces, modes that still produce an approval prompt continue to fail closed unless `--yes` is supplied. Limits: Work permits workspace writes, caches, temp writes, and network when level is `on`; a workspace under `/tmp` inherits `/tmp` write access; only shell/spawned commands (including fleet/race checks) are fenced by this profile, not host file tools, capability adapters, provider/MCP traffic, or extension sidecars (which use the separate extension sidecar fence below); Linux x86-64 only. See [security.md](security.md) for full details.

## Project trust

- `.harness/config.json` may set only `model` and `timeout_ms` (lowering the timeout only); it cannot set provider/base_url/API key, `permission_mode`/approval, or unknown keys. `.harness` symlinks are refused.
- **Project plugins**: installing or selecting a project-origin plugin requires explicit `--trust-project` in addition to being pinned; untrusted project entries are reported as `untrusted`/profile-denied. Dependencies must be enabled and trusted at their pinned version.
- **Project content and AGENTS.md**: project-origin content requires `--project WORKSPACE --trust-project` at install, and runtime resolve/read requires the normalized workspace to be present in the exact workspace trust roots (`harness content trust add WORKSPACE` / `remove`). Symlinked `.git`/paths are skipped/refused; project-origin content is only usable in the workspace whose normalized root matches and remains trusted. Prompt-injection text is data: injected skill/workspace blocks cannot alter capabilities, permissions, or tool approval; kind-2 prompt bodies are not injected on the wire and injected blocks never enter session logs/snapshots.
- **Project config** cannot grant itself approvals, extensions, or credentials.

## Plugin permissions and boundaries

Extension manifests declare `permissions` from the allowlist `fs.read`, `fs.write`, `process`, `network` (no duplicates, unknown keys refused).

- **Enforced at runtime:** `network`-declaring plugins and any `web-search` capability require explicit approval (`--yes`, RPC `approve`, or an explicit `auto` permission mode) before entry read/spawn; `web-search` is treated as network-equivalent even if its manifest omits `network`. Installed plugins must be enabled and trusted and provide the requested capability; the entry is read from a no-follow descriptor, SHA-256 verified on those exact bytes, and exec'd through `/proc/self/fd/N` while the descriptor is held. All sidecars receive a fixed scrubbed environment (`PATH=/usr/bin:/bin`, `HOME=/nonexistent`, `LANG=C.UTF-8`, `LC_ALL=C.UTF-8`); only validated web-search configuration, a validated capability token, and the manager-delegation marker cross the boundary. Provider keys and other `HARNESS_*` paths are not inherited.
- **Sidecar fence:** every extension sidecar is wrapped before `/usr/bin/env` with the Landlock + seccomp extension fence. Baseline rules grant system-root reads, temp-directory writes, and read access to the extension's own version directory. Workspace access is `fs.read` -> read-only, `fs.write` -> read/write, and neither -> no workspace access. IP sockets are allowed only when `network` is declared and approved; otherwise seccomp blocks `AF_INET`/`AF_INET6`. The fence is probed before spawn and an unavailable Landlock/seccomp fence fails closed (the sidecar does not run); child processes inherit the fence. Temp directories (`/tmp`, `/var/tmp`, `/tmp/harnessbox-<uid>`) remain writable, so secrets stored under temp are not protected.
- **Declarative only:** the `process` manifest permission has no enforceable fence equivalent and remains declarative. `fs.read`, `fs.write`, and `network` are enforced by the sidecar fence above; installed extensions remain explicitly trusted user executables with the invoking user's OS identity inside that fence. Do not install plugins you do not trust; `--trust-project` on project plugins and `--trust-publisher` on signed plugins are trust decisions.
- **Integrity and publisher signatures:** manifests and entries are SHA-256 pinned; install/update/doctor/call verify through the audited external `/usr/bin/sha256sum` (never `std.crypto`), and immutable per-version content prevents silent replacement. Manifests may carry `publisher`, `key_id`, and a base64 `signature` over the canonical manifest-without-signature payload. Signed installs/updates require explicit `--trust-publisher` and verify via fixed `/usr/bin/env -i ... /usr/bin/openssl dgst -sha256 -verify` against `<config_root>/extensions/trusted-publishers/<key_id>.pem` (0700 directory, 0600 non-symlink public key, bounded, fail closed); unsigned installs with `--trust-publisher` are rejected and unsigned installs without it keep existing behavior. `harness extension verify [ID] [--json] [--strict]` checks entry integrity, lock signature binding, and signatures (with `--strict` rejecting unsigned extensions); signed extensions are re-verified on enable and by `doctor`. A custom catalog authority is still trusted by the administrator.
- **Lifecycle:** install/update/enable/disable/remove are guarded by a stable flock; updates/replacements that would break an enabled dependent are blocked; install is pathname-safe and refuses differing existing content; identical reinstall is idempotent. Failed installs roll back newly installed plugins (not claimed safe against concurrent writers).

## Secrets and redaction

- Provider API keys are stored only in a 0600 header file under a 0700 directory (or supplied via environment); they are never put in curl argv.
- Web-search auth files must be 0600 non-symlink regular files with traversal-free absolute paths. The sidecar snapshots the validated bytes into an unlinked `/proc/self/fd/N` header file for curl; the header is never in argv, and errors are category-only (no upstream body/curl stderr).
- Redaction replaces exact secret substrings across model history, sessions, NDJSON `ask`, ACP chunks, and TUI output. It is exact-substring replacement, not general DLP; encoded/transformed secrets are not guaranteed to be detected. Same-user access to 0600 files is outside this boundary.
- See [security.md](security.md) for the full reviewed threat model and accepted limitations.
