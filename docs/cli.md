# CLI and RPC

Top-level commands: `ask`, `resume`, `tui`, `rpc`, `json-v2`, `acp`, `tool`,
`bgrep`/`bfind`/`bjson`/`bpick`/`bdiff`/`bweb`, `providers`, `auth`, `mcp`,
`export`, `status [--json]`, `version`, `changelog`, `catalog`, `install`,
`doctor`, `content`, `package`, `extension`, and legacy aliases
(`search`/`find`/`json`/`pick`/`diff`/`web-search`).

## Version, changelog, update, and config inspection

- `harness --version`, `harness -v`, and `harness version [--json]` agree on
  `harness 0.1.0`; the JSON form is
  `{"name":"harness","version":"0.1.0","runtime":"blood"}`.
- `harness changelog [--json]` prints the bundled `CHANGELOG.md` (falling back
  to built-in release notes when no file is beside the binaries).
- `--agent-dir DIR` (also accepted after a subcommand) sets
  `HARNESS_AGENT_DIR` and places configuration, installer state, extensions,
  packages, content, MCP state, and sessions directly under `DIR`; it
  overrides `XDG_CONFIG_HOME`/`XDG_STATE_HOME` without touching them.
- `harness status` prints a text summary of version, agent directory,
  installer profile/capabilities, extensions, package count, and local release
  metadata; `harness status --json` keeps the frozen version-1 installer and
  extension schema. `harness status --help` documents both forms.
- `harness update --self|self [--check] [--force] [--offline] [--json]` reads
  the pinned `release.lock` metadata and reports the release summary and any
  component file changes (`components`) from the transactional self-update.
  `--offline` states the local-metadata mode and refuses the network-only
  `--models` refresh. Up-to-date installs report success; a newer release is
  reported by `--check`, and replacement uses only a verified pinned local
  archive (otherwise it fails closed). Bare `harness update` and
  `harness update MANIFEST ENTRY` preserve the extension update alias.
- `harness update --extensions [SOURCE]`, `--extension SOURCE`,
  `--catalog PATH [ID[@VERSION]] [--version VERSION]`, and `--all` reconcile
  installed packages from their recorded source or verified catalog pins and
  emit one JSON document with `offline`, `updated`, `failures`, and the
  package lock.
- `harness config --inspect [--json] [--workspace PATH]` reports redacted user
  and project configuration, installer selections/plugin pins, extension lock
  rows, package rows, MCP server metadata, and local release metadata
  (`present`, `version`, `platform`, `channel`, `archive`, `sha256_present`,
  `update_available`). Release URLs and credentials are never printed; invalid
  or unsafe state fails closed with exit 1 and never prints the API key.
- `harness doctor [--json]` includes the same redacted release summary and
  reports package, installer, extension, content, MCP, and user-config state;
  doctor and status text output agree on release and installer fields.
- `harness list --packages [--json]` prints package state; plain `harness list`
  and `harness config` keep their extension aliases. Top-level `remove` and
  `uninstall` remove an installed package when the ID matches package state and
  otherwise preserve extension removal output and exit codes.
- Top-level `harness install SOURCE [--json] [--project WORKSPACE --trust-project]`
  routes source installs to `harness package install`; installer flags
  (`--dry-run`, `--profile`, `--set`/`--feature`/`--tool`, `--plugin`, `--yes`)
  remain the composition wizard and mixed source/installer invocations exit 2.

## Ask/resume

`harness ask` accepts `--json`, `--print`, `--mode text|json|json-v2|rpc`
(with `=` forms for `--mode` and `--thinking`), `--fake`, `--yes`,
`--permission-mode MODE` (or `--permission-mode=MODE`; `ask|auto-edit|auto|read-only`,
default `ask`; `--yes` approves gated prompts while `auto` suppresses them), `--provider NAME`, `--model NAME`, `--session NAME`, `--resume`,
`--continue`/`-c`, `--session-id ID`, `--fork SOURCE`, `--session-dir DIR`,
`--no-session`, `--name NAME`, `--thinking LEVEL`, `--models PATTERNS`,
`--tools LIST`, `--exclude-tools LIST`, `--no-tools`, `--no-skills`,
`--no-prompts`/`--no-prompt-templates`, `--no-extensions`, `--no-themes`,
`--no-resources`, `--skill PATH`, `--prompt-template PATH`, `--offline`,
`--verbose`, `--system-prompt TEXT`, `--append-system-prompt TEXT`,
`--no-context-files`, and `--`. `--skill` and `--prompt-template` are
repeatable (`--skill=PATH`/`--prompt-template=PATH` also accepted): `--skill`
accepts a skill directory containing `SKILL.md` or a `SKILL.md` file, and
`--prompt-template` accepts a Markdown `<name>.md` prompt file. Relative paths
resolve against the working directory; NUL/control bytes, paths over 4096
bytes, symlinks, non-regular files, unreadable/missing files, malformed
frontmatter, and oversized files fail closed with an actionable diagnostic.
Explicit resources load even when `--no-skills`/`--no-prompt-templates`
disable discovery (`--no-resources` implies both), and they never mutate the
persistent content store.
`--list-models [SEARCH] [--provider NAME] [--json]` (and the
`--list-models=SEARCH` form) lists the catalog with optional fuzzy search.
`--provider`/`--model` are resolved by the launcher (including
provider-specific model env selection for the effective provider) and apply to
ask, resume, TUI, RPC, and JSON v2 delegation; `=` forms are accepted.

Tool filters are comma-separated canonical names or aliases (`read`,
`read_file`, `list`, `write`, `shell`, `search`, `find`, `json`, `pick`,
`diff`, `web_search`, `codemode`, `tool_search`, `mcp__<server>__<tool>`,
`mcp`, `all`/`*`, or `none`). An include list constrains exposed schemas and
callable actions; an exclude entry wins over an include entry; `--no-tools`
excludes everything; unknown entries and mixing `--no-tools` with an include
list fail closed with exit 2. Resource flags drop matching startup instruction
blocks and disable prompt-template expansion; `--no-resources` implies all of
them plus `--no-context-files`. `--offline` accepts only fake or loopback
providers and exits 1 on stderr for remote providers. `--verbose` writes a
redacted startup line (provider, model, thinking, session, mode) to stderr
without changing stdout.

Piped stdin is prepended to the first prompt; `@path` includes bounded UTF-8
text or image files. Text mode writes only final redacted assistant text to
stdout; diagnostics go to stderr. Exit codes: 0 success, 1 error/config/provider,
2 usage/attachment, 3 permission denied, 130 cancelled. Top-level flags
(`harness --print`, `--mode json`, etc.) route to the same ask surface.
`--models` accepts comma-separated exact/fuzzy IDs or names, case-insensitive
globs, optional `provider/` prefixes, and optional `:thinking` suffixes; TUI
startup and `/scoped-models` resolve patterns into concrete cycling entries.
`harness tui` keeps its own TUI-mode options (`--regular`/`--inline`,
`--fullscreen`, `--fake`, session flags, system-prompt/context flags) and
prints help on stdout with exit 0.

## JSON streams and RPC

- Legacy `ask --json` remains the frozen v1 NDJSON stream.
- `--mode json-v2` / `harness json-v2` starts with a version-2 session header
  and emits message/thinking/tool/usage/retry/permission/end events; it accepts
  the same `--permission-mode MODE` flag as `ask`/`resume`/`rpc`/`tui`/`acp`.
- `harness rpc` is a long-lived strict-LF JSONL server on stdin/stdout with
  command IDs, `prompt`, `steer`, `follow_up`, `get_state`, `get_messages`,
  `set_model`, `set_thinking_level`, `set_session_name`,
  `get_last_assistant_text`, `clear_queue`, `abort`, `get_commands`,
  `get_available_thinking_levels`, `set_steering_mode`, `set_follow_up_mode`,
  `set_auto_compaction`, `set_auto_retry`, `abort_retry`,
  `get_available_models`, `cycle_model`, `get_session_stats`, `get_tree`,
  `compact`, `set_tools`, `get_tools`, `get_extension_ui`,
  `set_extension_ui_interactive`, `extension_ui_render`,
  `extension_ui_response`, `set_permission_mode`, `get_permission_mode`, and
  `shutdown`, plus session events and `permission_request` when an approval
  prompt is reached without `--yes`. `get_state` includes `permissionMode`;
  mode changes emit `permission_mode_changed`. See [RPC](rpc.md) for framing,
  asynchronous control rules, backpressure, tool filters, and the extension UI
  request-response subprotocol.
- `harness extension commands [--rows|--json]` lists enabled API v2 extension
  slash commands from manifests without spawning sidecars; invocation through
  shared slash input uses the manager stdin path and takes precedence over
  prompt templates.

## Export

`harness export --session NAME|PATH [--format md|jsonl|html] --output FILE
[--theme NAME]` reads the durable session, redacts content, writes mode-0600
atomic output, and supports theme-aware HTML via the validated theme loader.

## Current boundaries

- RPC control commands (`abort`, `steer`, `follow_up`, `clear_queue`,
  `shutdown`) are handled during a run at provider poll boundaries; other
  commands issued mid-stream keep their order and run after the active prompt
  completes. State snapshots reflect committed session state between prompts.
- Extension UI documents are validated and rendered through the shared host
  route; native TUI drawing/input for RPC-originated requests remains TUI work
  (the existing hook is documented in [RPC](rpc.md)).
- `--offline`/`--verbose` apply to ask, resume, RPC, JSON v2, and update;
  `harness tui` keeps its own documented option set.
- Channel variants and future event types remain additive under the frozen v2
  contract in [`docs/json-events-v2.md`](json-events-v2.md).

## Share/export

`harness share --session NAME|PATH [--format md|jsonl|html] [--output FILE | --destination URL] [--theme NAME] [--yes] [--json]`
`harness --export FILE --session NAME|PATH [--format md|jsonl|html] [--theme NAME]`
- `share` writes a mode-0600 local bundle or PUTs to an HTTPS/loopback destination only with explicit `--yes`; provider secrets are redacted, secret markers and >2 MiB bundles fail closed, and optional `HARNESS_SHARE_TOKEN` is staged in a mode-0600 header file.
- `--export` is a CLI alias for `export`.
