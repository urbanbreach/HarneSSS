# Configuration

HarneSSS follows XDG paths, requires absolute `HOME` or `XDG_CONFIG_HOME`, and refuses symlinked configuration or `.harness` directories. Unknown keys are rejected (fail closed). `--agent-dir DIR` (or `HARNESS_AGENT_DIR=DIR`) overrides the XDG configuration and state roots and places `config.json`, `installer/`, `extensions/`, `packages/`, `content/`, `mcp.json`, and `sessions/` directly under `DIR`.

## User provider configuration

File: `$XDG_CONFIG_HOME/harness/config.json` (fallback `$HOME/.config/harness/config.json`). It must be a regular, non-symlink file with **mode 0600**.

Allowed keys: `provider` (`openai` or `anthropic`), `base_url`, `model`, `api_key`, `theme`, `timeout_ms`, `thinking`, `context_window`, `compaction_reserve_tokens`, `compaction_keep_tokens`, `sessionShareDestination`, `permission_mode`, `sandbox`.

- Defaults: `provider=openai`, `base_url` defaults to `https://api.openai.com/v1` or `https://api.anthropic.com/v1`, `timeout_ms=30000` (1..300000), `permission_mode=ask`, `sandbox=on`. A nonempty `model` and `api_key` (≤4096 bytes, single line) are required at provider load.
- `permission_mode` selects the model tool permission policy: `ask` (default), `auto-edit` (workspace-local file edits only), `auto` (all gated actions), or `read-only` (deny gated actions). Aliases `default`, `accept-edits`/`acceptEdits`, `auto-approve`/`bypass`/`yolo`, and `plan`/`deny` are accepted and normalized; invalid values fail closed. See [permissions.md](permissions.md).
- `sandbox` selects the model shell command sandbox level: `on` (default), `offline`, or `off`; invalid values fail closed. Project config cannot set it. See [permissions.md](permissions.md).
- An `api_key` (config or provider-specific environment variable) beginning with `!` is run as a secret command through `/bin/sh -c` with a 10-second timeout and bounded 8 KiB capture; its trimmed stdout must be one non-empty line ≤4096 bytes. Nonzero exit, empty output, multiline output, timeout, truncation, or non-UTF-8 output fails closed with an actionable diagnostic. The stored config keeps the `!` command; the resolved key goes only to the mode-0600 provider header file, and TUI/launcher processes resolve at provider load (reloading only on explicit credential changes).
- `base_url` ≤2048 bytes and validated as **HTTPS or exact loopback HTTP** (`localhost`, `::1`, `127.0.0.1`) with no userinfo, backslash, query, or fragment. Remote plaintext HTTP is rejected. Exact loopback plain-HTTP provider URLs use the in-process loopback HTTP transport; HTTPS, non-loopback hosts, cloud wires, signing files, extra headers, and extension streams use fixed `/usr/bin/curl`.
- `theme` is TUI-only and defaults to `system`; user config may set any valid theme name (built-in `dark`, `light`, `system`, a custom JSON theme, or an arbitrary `<light>/<dark>` pair of valid theme names), project config cannot. Custom themes live in `$XDG_CONFIG_HOME/harness/themes/<name>.json` (fallback `$HOME/.config/harness/themes/<name>.json`) and `<workspace>/.harness/themes/<name>.json`; workspace files override user files. Theme JSON uses `name`, optional `appearance` (`dark`/`light`), optional `vars`, required `colors`, and optional `export`; values accept empty terminal default, 256-color indices, `#rgb`/`#rrggbb`, `oklch()`, `okhsl()`, and variable references. Invalid files are ignored by the picker and rejected at startup. Press `/reload` to reload changed theme files.
- The provider API key is written to `$XDG_CONFIG_HOME/harness/providers/<provider>.header` (mode 0600, directory 0700) as `Authorization: Bearer …` (OpenAI) or `x-api-key: …` (Anthropic). The in-process loopback transport reads the header file directly without spawning a child; the curl fallback receives `--header @<file>` and the body on stdin. The key itself is never passed in child argv or environment. Redaction uses the header value (`ProviderConfig.secrets`).

## Project configuration

File: `<workspace>/.harness/config.json` (optional). Only these keys are writable at project scope:

- `model`
- `timeout_ms` (may only *lower* the user/environment value)

`.harness` must be a real directory (symlinks refused). Project config cannot set provider, `base_url`, `api_key`, theme, `permission_mode`/approval, `sandbox`, or unknown keys.

## Environment overrides

Environment is applied after user + project configuration:

| Variable | Effect |
|---|---|
| `HARNESS_PROVIDER` | `openai` or `anthropic`; switching provider clears inherited base_url/model/api_key before applying the new provider's variables |
| `HARNESS_OPENAI_BASE_URL`, `HARNESS_ANTHROPIC_BASE_URL` | Provider endpoint (same HTTPS/loopback validation) |
| `HARNESS_OPENAI_API_KEY`, `HARNESS_ANTHROPIC_API_KEY` | API key (single line, nonempty) |
| `HARNESS_OPENAI_MODEL`, `HARNESS_ANTHROPIC_MODEL` | Model name |
| `HARNESS_TIMEOUT_MS` | Provider timeout in ms (1..300000) |
| `HARNESS_PERMISSION_MODE` | Tool permission mode: `ask` (default), `auto-edit`, `auto`, or `read-only` (aliases accepted; invalid fails closed) |
| `HARNESS_SANDBOX` | Command sandbox level: `on` (default), `offline`, or `off` (invalid fails closed) |
| `HARNESS_BRANCH_SUMMARY_SKIP` | `1`/`true` skips branch-summary provider calls while still tracking touched files (`0`/`false`/empty disables skipping) |
| `HARNESS_BRANCH_SUMMARY_RESERVE_TOKENS` | Branch-summary byte budget in tokens (64..1000000, ×4 bytes, capped at 32 KiB; default 2048) |
| `HARNESS_THEME` | Startup TUI theme (`dark`/`light`/`system`/custom); also accepted in user config |
| `HARNESS_GLYPHS` | TUI glyph mode environment knob (see `app/ui/run.blood`) |
| `HARNESS_NOTIFICATIONS` | TUI desktop notifications for approval/input prompts and turn completion; `0`/`false`/`off`/`none` disables |
| `HARNESS_NOTIFICATION_PROTOCOL` | Optional notification override: `osc9`, `osc777`, `osc99`, or disabled values |
| `HARNESS_MANAGER`, `HARNESS_RUNTIME`, `HARNESS_ACP` | Trusted absolute launcher/delegate overrides used by the launcher; relative paths, invalid UTF-8, missing/non-executable files fail closed |
| `HARNESS_WEB_SEARCH_BASE_URL`, `HARNESS_WEB_SEARCH_AUTH_FILE`, `HARNESS_WEB_SEARCH_TIMEOUT_MS` | Trusted web-search runtime configuration; only validated values cross into the scrubbed web-search sidecar |

Internal `HARNESS_*_DELEGATING` markers prevent delegation recursion. Do not set them manually; launcher/manager/runtime refuse re-entry when markers are malformed or forged.

## Installer, extension, content, and session state

| Path | Purpose |
|---|---|
| `$XDG_CONFIG_HOME/harness/installer/config.json` (0600) | Installer profile, capability selections, plugin pins |
| `$XDG_CONFIG_HOME/harness/extensions/lock.json` (0600) | Locked extensions (enabled/trusted + manifests), immutable version dirs under `extensions/<id>/<version>/` (entry 0700, manifest 0600) |
| `$XDG_CONFIG_HOME/harness/extensions/guard.lock` | Stable flock guard for shared calls/exclusive mutations |
| `$XDG_CONFIG_HOME/harness/content/lock.json`, `$XDG_CONFIG_HOME/harness/content/<id>/<version>/...` | Versioned skill/theme/prompt/agent content |
| `$XDG_CONFIG_HOME/harness/themes/<name>.json` (fallback `$HOME/.config/harness/themes/<name>.json`), `<workspace>/.harness/themes/<name>.json` | Custom TUI theme files (`dark`/`light`/`system` are built in) |
| `$XDG_CONFIG_HOME/harness/tui.json` (0600) | Persisted TUI settings, last selected theme, `scoped_models`, `shell_path`/`shell_command_prefix`, `show_hardware_cursor`, `markdown`, `images_enabled`, `tui_mode`, and canonical `scrollbar` (`auto`/`always`/`hidden`) and `quiet_startup` (`full`/`header`/`none`) strings; legacy boolean scrollbar/quiet_startup values are accepted on read (`version: 1`; strict schema, new fields optional for older files, invalid files ignored fail-closed); the permission mode is session-local and is not persisted here |
| `$XDG_CONFIG_HOME/harness/trust.json` | Exact normalized workspace trust roots for project content/AGENTS injection |
| `$XDG_CONFIG_HOME/harness/providers/<provider>.header` (0600) | Provider auth header file (read in-process by the loopback transport; `--header @<file>` for the curl fallback) |
| `$XDG_STATE_HOME/harness/sessions/<name>/session.log`, `snapshot.bin` | Durable sessions (name `[A-Za-z0-9_-]{1,64}`) |

Web-search auth files are administrator-provided, absolute, traversal-free, non-symlink regular files with mode 0600 (parents checked for symlinks). `HARNESS_WEB_SEARCH_BASE_URL` must be HTTPS or exact loopback HTTP and is validated both in the app/runtime gate and inside the sidecar.

## Fake, offline, and fail-closed modes

`--fake` injects a scripted provider with no network calls for deterministic testing/TUI/ACP flows. `--fake` still exercises the real agent, permission, session, and tool paths. Invalid configuration, unknown settings, invalid `permission_mode`, missing HOME/XDG, weak file modes, or symlinked paths fail closed rather than silently falling back to defaults. Malformed or unreadable model catalog sources fail closed. See [troubleshooting.md](troubleshooting.md).
