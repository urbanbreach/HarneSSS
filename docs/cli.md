# CLI and RPC

Top-level commands: `ask`, `resume`, `tui`, `rpc`, `json-v2`, `acp`, `each`,
`race`, `tool`, `bgrep`/`bfind`/`bjson`/`bpick`/`bdiff`/`bweb`, `providers`,
`auth`, `mcp`, `export`, `status [--json]`, `version`, `changelog`, `catalog`,
`install`, `doctor`, `content`, `package`, `extension`, and legacy aliases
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
default `ask`; `--yes` approves gated prompts while `auto` suppresses them),
`--sandbox LEVEL` (or `--sandbox=LEVEL`; `on|offline|off`; default from user
config `"sandbox"` (`on`) or `HARNESS_SANDBOX`; fences model shell commands),
`--provider NAME`, `--model NAME`, `--session NAME`, `--resume`,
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
`diff`, `web_search`, `codemode`, `tool_search`, `task`, `mcp__<server>__<tool>`,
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

## Command sandbox

`--sandbox LEVEL` (and `--sandbox=LEVEL`) selects the Linux kernel command
sandbox for model shell commands: `on` (default), `offline` (also blocks IP
sockets from shell commands while allowing local Unix sockets), or `off`.
Precedence for one process is user config `"sandbox"` (default `"on"`),
`HARNESS_SANDBOX`, then CLI. `ask`, `resume`, the top-level ask shorthand,
`acp`, `each`, and `race` accept the flag; the TUI exposes `/sandbox [LEVEL]`
at runtime. Invalid levels fail closed at config/CLI validation. `harness
doctor` prints a `sandbox:` readiness note. If the fence cannot be applied the
wrapper exits 126 and the command does not run; selecting `off` or obtaining
approval for an `Open` shell action (including `outside: true`) is the only way
to run unfenced (see [permissions.md](permissions.md) and
[security.md](security.md)).
`--offline` is the separate provider/network flag and does not change the
sandbox level.

## Cooperative fleets: each and race

```sh
harness each [OPTIONS] <prompt>
harness race [OPTIONS] <prompt>
```

`each` reads work items from stdin (NUL-separated if stdin contains a NUL byte,
otherwise one item per line; trailing CR is stripped and empty items skipped;
UTF-8 input up to 64 MiB; a TTY stdin is refused) and runs the prompt once per
item. `race` runs multiple isolated tries of the same prompt and keeps a
passing result; it requires `--check` and a prompt (the prompt is optional for
`race --replay PATCH`).

Both use the cooperative `Agent.poll` fleet loop: workers never prompt, so any
permission prompt is auto-denied; select an active permission mode that
auto-approves needed actions (for example `--permission-mode auto`) and use
`-y/--yes` for race patch application. Extension hooks are not dispatched on
fleet/race paths (see [extensions.md](extensions.md)).

Options:

- `-j, --jobs N`: parallel workers (default 8 for `each`, 3 for `race`; max
  300). `-n, --tries N` is an alias for the same worker/try count.
- `--isolated`: for `each`, run every item in an isolated project copy and
  collect patches. `race`, `--apply`, and `--prove` imply isolation.
- `--check CMD`: shell command that must exit 0; required for `race` and
  optional for `each`. Checks run as non-prompting shell actions under the
  active sandbox level (Work profile when fenced; 60 s timeout, 256 KiB output
  bound). On failure, `--retries N` (default 1, i.e. one repair attempt; `0`
  disables) re-prompts the worker with the check output to repair the failure.
- `--smallest`: in `race`, wait for every try and pick the passing patch with
  the smallest added+removed line count.
- `--prove`: require the base copy to fail `--check` with exit code 1 before
  workers start; after changes, verify with two passing checks.
- `--replay PATCH`: replay an existing patch in an isolated copy against
  `--check` (check required; prompt optional for `race --replay`). Returns a
  `replay` row/outcome and exits 0 if the check passes, 1 on failure.
- `--timeout DURATION`: per-attempt timeout (plain milliseconds or `ms`/`s`/
  `m`/`h`, e.g. `90s`, `15m`; default 600s; `0` disables).
- `--max-time DURATION`: overall time limit in the same format (`0`
  disables); reaching it aborts the run with exit 5.
- `--max-cost USD`: overall cost limit in dollars (e.g. `0.50`, optional `$`;
  `0` disables); reaching it aborts with exit 4.
- `--json`: emit one JSON row per worker (`item`, `ok`, `tries`, `steps`,
  `output`, `error`, `patch`, `files_changed`, `added`, `removed`) followed by
  one outcome object (`ok`, `code`, `winner`, `winner_patch`, `message`,
  `rows` as a row count).
- `-y, --yes`: approve race patch application without asking (also applies in
  `--json` mode).
- `--apply`: for `each`, apply passing isolated row patches to the workspace
  with `git apply` after rows finish; an apply failure exits 1. Implies
  isolation.
- `-c, --continue`: for `each`, read and update a per-run journal keyed by
  workspace/prompt/check under the state directory `fleet/journals/`; items
  already recorded as done are skipped (all-done input emits an
  `all items already recorded` outcome and exits 0) and successful items are
  appended.
- `--fake`: use the local fake provider. `--provider NAME`, `--model NAME`,
  `--base-url URL`, and `--api-key KEY` override the provider, model, endpoint,
  and credential as on `ask`.
- `--permission-mode MODE`: `ask|auto-edit|auto|read-only` (see above; workers
  never prompt, so `ask` auto-denies gated actions).
- `--sandbox LEVEL`: `on|offline|off` (see Command sandbox).
- `-h, --help`: show help; `--` ends option parsing and remaining words form
  the prompt.

Placeholders in `each` prompts and `--check` commands are rendered from each
item: `{}` full item, `{#}` 1-based index, `{/}` basename, `{.}` item without
final extension, `{/.}` basename without final extension, `{//}` parent
directory (`.` when absent). If the prompt has no placeholder, the item is
appended to the prompt after a blank line. `race` does not render item
placeholders.

Isolation and race results:

- `each` without isolation lets workers operate in the workspace concurrently
  (use a permission mode that permits writes); with isolation each item gets a
  project copy under the harness state directory (non-Git projects are
  supported) and a collected patch is recorded in its row. Passing isolated
  row patches are applied only with `--apply`.
- `race` always runs isolated tries and collects each try's patch. Without
  `--smallest`, the first passing check wins and other tries are cancelled;
  with `--smallest`, all tries finish and the smallest passing patch wins. Text
  output prints `winner patch: <path>` and the patch contents (up to 64 KiB);
  `--json` reports the winner index and patch path in the outcome. `-y/--yes`
  applies the winning patch with `git apply` automatically; otherwise text
  mode prompts `[y/N]` only when stdin is a TTY, and non-TTY or `--json` runs
  leave it unapplied. An apply failure exits 1.

Exit codes: 0 success (all rows passed for `each`; a winner or passing replay
for `race`), 1 worker/check/apply failure or no passing race try, 2
usage/validation error (including missing prompt, missing `race --check`, bad
options/limits, or TTY stdin for `each`), 4 cost limit reached, 5 time limit
reached.

## Subagent tool (`task`)

The model-facing `task` tool runs cooperative parallel subagents through
`Agent.poll` (no extension hook dispatch; see [extensions.md](extensions.md)).
Arguments are `{"tasks":[{"title","prompt","write"?}],"model"?}`: at most 8
tasks per call, 6 running concurrently, 60 tool results per subagent, a
600000 ms (10-minute) per-subagent limit, and reports bounded to 8192 bytes.
`write` defaults to false, which forces the child to `read-only`; `write: true`
inherits the parent permission mode and sandbox configuration. Children never
prompt (approval requests are auto-denied), cannot spawn nested subagents, and
return titled markdown sections; a failed child makes the completion
`uncertain`. The tool is subject to normal tool filters (`task` in
`--tools`/`--exclude-tools`/`--no-tools`).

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
- Fleet and subagent workers use the cooperative `Agent.poll` path: they never
  prompt (approval requests are auto-denied) and do not dispatch synchronous
  extension hooks, so a slow hook cannot stall cooperative workers; there is no
  async extension-hook bridge, and interactive surfaces retain bounded
  synchronous hook dispatch. Fleet runs are exposed through `harness each|race`,
  the TUI `/race [N] CHECK -- PROMPT` command (worker-executed, winner patch not
  auto-applied), the RPC `fleet` command (`fleet_start`/`fleet_result` events),
  and the ACP custom method `harness/fleet` (see [rpc.md](rpc.md)). TUI sandbox
  changes use `/sandbox [LEVEL]`; `--sandbox` is accepted by
  `ask`/`resume`/`acp`/`each`/`race` and the top-level ask shorthand.
- Channel variants and future event types remain additive under the frozen v2
  contract in [`docs/json-events-v2.md`](json-events-v2.md).

## Share/export

`harness share --session NAME|PATH [--format md|jsonl|html] [--output FILE | --destination URL] [--theme NAME] [--yes] [--json]`
`harness --export FILE --session NAME|PATH [--format md|jsonl|html] [--theme NAME]`
- `share` writes a mode-0600 local bundle or PUTs to an HTTPS/loopback destination only with explicit `--yes`; provider secrets are redacted, secret markers and >2 MiB bundles fail closed, and optional `HARNESS_SHARE_TOKEN` is staged in a mode-0600 header file.
- `--export` is a CLI alias for `export`.
