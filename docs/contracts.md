# Frozen contracts (release 0.1.0 / contract v1)

This document freezes the public HarneSSS contracts after P5.10 and before the final release gate (P5.12). The machine-readable freeze manifest is `evidence/phase5/p5-11-contract-freeze/contracts.sha256`; `verify-contracts.py` in the same directory verifies those hashes, version constants, and the key CLI/status/ACP handshake behavior. Any breaking change requires a contract version bump, migration notes, and an updated freeze record; additive changes that preserve documented behavior may land with regression tests.

| Contract | Version | Runtime version marker / source of truth |
|---|---|---|
| Core agent/tool/provider boundary | v1 | Agent `Message`/`Event`/permission/tool action types; `core/agent/agent.blood`, `core/provider/provider.blood`, `core/tools/action.blood` |
| TUI | v1 | Slash-command/key/theme contract in `app/ui/run.blood`, `app/ui/draw.blood` |
| Configuration | v1 | User/project keys + `installer` format_version 1; `catalog` format_version 1; `status_version` 1; content format/trust/API version 1 |
| Session | v1 | `harness.session.FORMAT_VERSION = 1`; frame `HNS1` version 1 |
| Extension | v1 | `harness.extension.API_VERSION = 1`; lock `EXTENSION_FORMAT_VERSION = 1`; frame `HNS1` version 1 |
| CLI | v1 | `harness 0.1.0`; command/flag/exit/NDJSON/JSON contract below |
| ACP | v1 | JSON-RPC 2.0 stdio; `initialize` response `protocolVersion: 1`; agentInfo `harness 0.1.0` |

## Core contract v1

- One agent state machine drives CLI, TUI, and ACP. Messages have roles `system`, `user`, `assistant` (with optional tool call identity/name/arguments), and `tool`; events are `pending`, `text`, `permission`, `tool_result`, `done`, `error`, `cancelled` as projected by each surface.
- Tools are `read_file`, `list_files`, `write_file`, `shell` plus installer-gated optional capabilities (`search`, `find`, `json`, `pick`, `diff`, `web_search`). Every action passes the single permission path; approval is explicit, idempotent, and handles uncertainty without replay. Model/malicious content cannot approve itself or expand capabilities.
- Provider boundary supports `openai` and `anthropic` streaming adapters plus a deterministic fake provider. Wire requests use `POST` OpenAI `/chat/completions` or Anthropic `/messages` semantics via fixed host `/usr/bin/curl`; SSE events are bounded per event (1 MiB) and per turn (8 MiB, including early-stop close drain). Provider step: user prompt → streamed text/tool calls → ordered tool results → final response; turn limit is bounded (default 4, max 16).
- The embeddable boundary is ACP; GUI clients must drive the core through ACP/CLI without TUI internals. No GUI code is part of this release.

## TUI contract v1

- `harness tui [--fake] [--session NAME] [--resume]` uses the same core, session store, permission machine, and fake provider as headless `ask`/`resume`.
- Slash commands: `/help`, `/clear`, `/quit` (and `/q`), `/pick`, `/plugins`, `/model NAME`, `/search TEXT`, `/next`, `/prev`, `/copy [ROW]`, `/paste`, `/content [list|select ID|deselect ID]`. Unknown or malformed commands print the documented usage; `/plugins` and `/content` selection are read-only/manager operations as documented; `/model NAME` is process-local and applies between turns.
- Input keys: Enter sends, Shift-Enter inserts a newline, Tab completes, Up/Down navigates history, PageUp/PageDown scrolls; pending permission decisions accept `y`/`n` and cannot be hidden by `/clear`.
- Rendering: full-screen differential cells, bounded visible transcript virtualization (max 2,048 logical rows), Unicode width/wrapping, resize handling, and untrusted model/tool/file text sanitized/rendered as data. Themes: `dark`/`light` via `HARNESS_THEME` or user config `theme`; invalid themes fail closed. `HARNESS_GLYPHS` is the documented glyph knob. Terminal matrix notes and mux boundaries remain as recorded in Phase 4 evidence.

## Configuration contract v1

- **User config:** `$XDG_CONFIG_HOME/harness/config.json` (or `$HOME/.config/harness/config.json`), regular non-symlink, mode 0600, exactly one JSON object. Keys: `provider` (`openai`/`anthropic`), `base_url` (HTTPS or exact loopback HTTP; no userinfo/backslash/query/fragment; ≤2048 bytes), `model` (≤256 non-empty single-line without CR/LF; TUI `/model` additionally requires 1–256 printable ASCII `0x21..0x7e`), `api_key` (≤4096, single line), `theme` (TUI only), `max_turns` (1..16), `timeout_ms` (1..300000). Unknown keys are rejected.
- **Project config:** `<workspace>/.harness/config.json`, `.harness` must be a real directory; only `model`, `max_turns`, `timeout_ms` may be set, and limits can only be lowered. Credentials, provider, base_url, theme, and approval keys are refused.
- **Precedence:** defaults → user config → project config → environment. `HARNESS_PROVIDER`, `HARNESS_{OPENAI,ANTHROPIC}_{BASE_URL,API_KEY,MODEL}`, `HARNESS_MAX_TURNS`, `HARNESS_TIMEOUT_MS`, `HARNESS_THEME`, and `HARNESS_GLYPHS` are as documented in [configuration.md](configuration.md). Switching provider clears inherited provider URL/model/key values.
- **Installer config:** `$XDG_CONFIG_HOME/harness/installer/config.json`, mode 0600, `format_version: 1`, `profile` in `minimal|recommended|blood-only|classic|custom`, sorted/validated capability selections and plugin pins; runtime revalidates it.
- **Status:** `harness status --json` emits `{"name":"harness","version":"0.1.0","runtime":"blood","status_version":1,"installer":{...},"extensions":[...]}` with canonical sorting; invalid config/lock yields no stdout and non-zero exit.
- **Other versioned stores:** catalog `format_version: 1`, content `CONTENT_FORMAT_VERSION=1`/`TRUST_FORMAT_VERSION=1`/`CONTENT_API_VERSION=1`, extension lock `format_version: 1`; paths under `$XDG_CONFIG_HOME/harness/` as documented in [configuration.md](configuration.md).

## Session contract v1

- Session state: `$XDG_STATE_HOME/harness/sessions/<name>/session.log` and `snapshot.bin`; name is `[A-Za-z0-9_-]{1,64}`. `FORMAT_VERSION = 1`, frame format `HNS1` version 1 with CRC32C accident checks, snapshot header 32 bytes (offset/sequence/boundary frame length/prefix CRC32C), append records sequence/length framed. Side files for payloads above 64 KiB (≤64 MiB); tail resume reads at most 4 MiB; full-prefix verification available.
- Shared by `harness ask --session/--resume`, `harness resume --session`, TUI `--session/--resume`, and ACP `session/new`/`session/load` (`acp-<n>` store names). `--resume` requires `--session`; state mismatch/corruption fails closed.
- Redaction exact-substring redacts provider secrets before snapshots/deltas/history/NDJSON/ACP/TUI output; injected content blocks never enter session state. Permission and tool-result flushes are durable at boundaries; uncertain interrupted operations are recorded and never replayed; resume applies the current configured turn budget.

## Extension contract v1

- Extension manifest/lock JSON (`deny_unknown_fields`): `id`, `version`, `api_version: 1`, relative `entry_point`, `capabilities`, `permissions` (`fs.read|fs.write|process|network`, unique), `dependencies` (`id@version`, unique, no self), `sha256` (64 lowercase hex exact entry bytes), `config_schema` object without credential markers. Lock `format_version: 1`, `extensions` unique by id with `enabled`/`trusted`.
- Wire protocol: `HNS1` 20-byte frame header (magic, version 1, 3 reserved zero bytes, little-endian u64 payload length, little-endian u32 CRC32C), UTF-8 JSON payload. Request `{version:1,id,capability,operation,payload}`; handshake `id=0, operation="hello", capability="", payload=""` returns capability array; regular calls `id>0` with token capability/operation; response `{version:1,id,ok,payload,error}` (payload/error ≤1 MiB/4096). Unknown capability/operation returns a structured error.
- Lifecycle/runtime: install/update/enable/disable/remove/call/doctor CLI; immutable per-version dirs, atomic 0600 lock, 0700 entry, guard flock; enable/trust/capability checks; exact-fd SHA-256 via external `/usr/bin/sha256sum`; exec via `/proc/self/fd/N`; network/web-search approval; all sidecars run under fixed scrubbed env; dependent-breaking updates blocked. Project plugins require `--trust-project`.
- Boundary: installed extensions are trusted user code, not an OS sandbox; `fs.read`/`fs.write`/`process` permissions are declarative (see [permissions.md](permissions.md)). Checksums are not signatures.

## CLI contract v1

- Binary `harness` reports `harness 0.1.0` for `--version`; `--help`/`-h` lists the routes. Fixed sibling binaries (`harness-runtime`, `harness-manager`, `harness-acp`, `harness-native`, backend/plugin helpers) are resolved by the launcher; missing siblings fail closed.
- Commands: `status --json`; `ask --json [--fake] [--yes] [--session NAME] [--resume] PROMPT...`; `resume [--fake] [--yes] --session NAME PROMPT...`; `tui [--fake] [--session NAME] [--resume]`; `acp [--fake] [--yes]`; `search --workspace PATH --pattern REGEX [--backend native|ripgrep] [--yes] [--json]`; `find --workspace PATH [...] [--backend native|fd] [--yes] [--json]`; `json --workspace PATH --file PATH [...] [--backend native|jq] [--yes] [--json]`; `pick --workspace PATH --file PATH [...] [--backend native|fzf] [--yes] [--json]`; `diff --workspace PATH --old PATH --new PATH [...] [--backend native|git] [--timeout-ms N] [--yes] [--json]`; `web-search --query TEXT [--limit N] --yes [--json]`; `catalog [--json] [--catalog PATH]`; `install [--dry-run] [--json] [--yes] [--profile ...] [--set CAP=BACKEND] [--plugin ID@VERSION] [--catalog PATH] [--trust-project]`; `doctor [--json] [--catalog PATH]`; `content ...`; `extension discover|install|update|enable|disable|remove|call|doctor [--json] [ARGS]`.
- `ask --json` emits one JSON object per line with event names `pending`, `text`, `permission`, `tool_result`, `done`, `error`, `cancelled` and their documented payload fields; diagnostics go to stderr. Exit `0` success; `1` runtime/state/provider/doctor/tamper errors; `2` usage/argument errors; `3` permission/approval denial or disabled capability (headless/web-search approval paths). `--yes` approves write/shell/capability actions in headless mode; unattended `install` also requires `--yes`; interactive install prompts and declines on EOF.
- `install --json`, `doctor --json`, `status --json`, `extension call --json`, and backend JSON commands emit machine-parseable outputs as exercised by the conformance suites; human-readable modes retain the same exit semantics.

## ACP contract v1

- `harness-acp acp [--fake] [--yes]` (or launcher `harness acp`) speaks newline-delimited JSON-RPC 2.0 on stdio. Every stdout line is a JSON object with `jsonrpc:"2.0"`; stdout hygiene is strict and diagnostics stay on stderr. Maximum input line size is 1 MiB; oversized/malformed lines fail with standard JSON-RPC errors (`-32700`/`-32600`/`-32602`, unknown method `-32601`).
- `initialize` requires an integer `protocolVersion` and always responds with `protocolVersion: 1`, `agentCapabilities: {loadSession: true, promptCapabilities: {image:false, audio:false, embeddedContext:false}, mcpCapabilities: {http:false, sse:false}}`, empty `authMethods`, and `agentInfo: {name:"harness", version:"0.1.0"}`. Requests before initialize are refused; a second initialize is an invalid request.
- Supported session scope: `session/new` (absolute cwd, empty MCP servers, rejected unsupported fields), `session/prompt` with streamed `session/update`, `session/request_permission` (`allow_once`, `reject_once`, `allow_always`, `reject_always`; nested `outcome`/`optionId` required and malformed shapes fail closed), `session/cancel`, and `session/load` with history replay before result. Unsupported methods/capabilities are answered honestly (`-32601` or omitted capabilities).
- Permission `allow_always`/`reject_always` are per-session, in-memory, keyed by tool name only (documented limitation); allow-once/reject-once apply to one call. ACP sessions share the session store and redaction path; fake-provider ACP traces match CLI `ask --json` traces 1:1. External test client: `tests/acp_integration.py` drives both launcher and direct ACP paths without TUI internals.

## Compatibility policy

Within contract v1 for release `0.1.0`: preserve documented fields, event names, exit classes, version markers, formats, file modes, and security decisions; additive fields/methods are allowed when old clients remain correct and tests cover them. Any removal/rename/semantic break or new required field requires a bumped contract/version marker, migration documentation, and an updated freeze manifest. The P5.12 release gate re-verifies this freeze and the clean-room proof before acceptance.
