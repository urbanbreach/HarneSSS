# Phase 12 CLI, RPC, extension UI, and update diagnostics

Rows covered: `cli.surface-parity`, `cli.subcommands`, `rpc.protocol`,
`rpc.extension-ui`, `update.diagnostics`.

## Implemented

- **CLI surface parity (`app/main.blood`, `app/ask.blood`, `app/json_v2.blood`,
  `app/runtime_launcher.blood`, `core/tools/*`)**
  - Model/provider/thinking flags (including `--thinking=`), tool include and
    exclude flags (`--tools`/`--include-tools`, `--exclude-tools`/
    `--deny-tools`, `--no-tools`), resource flags (`--no-skills`,
    `--no-prompts`/`--no-prompt-templates`, `--no-extensions`, `--no-themes`,
    `--no-resources`), `--offline`, and `--verbose`.
  - `--mode text|json|json-v2|rpc` with `=` forms, top-level routing,
    `--print`, `--export=FILE`, `--list-models=SEARCH`, existing session flags,
    `--`, piped stdin, `@file` handling, and TUI-mode help/options.
  - Tool filters are validated against the shared canonical registry, applied
    to provider schemas and action parsing, and fail closed on unknown entries,
    conflicting `--no-tools`/include use, and invalid values.
  - Stdout stays clean for JSON/RPC/text modes; verbose diagnostics, offline
    refusals, and usage errors stay on stderr with exit 0/1/2 hygiene.
- **CLI subcommands (`app/main.blood`, `manager/main.blood`,
  `manager/diagnostics.blood`, `app/extension_delegate.blood`)**
  - Top-level `status` text summary plus frozen `status --json`, `version`,
    `changelog`, installer/package/auth/list/config/remove/uninstall/update
    consistency, and `--agent-dir` behavior preserved.
- **RPC protocol (`app/rpc.blood`, `rpcbox/main.blood`)**
  - Forked strict-LF reader feeding a bounded 64-line channel; 4 MiB line
    bound; invalid UTF-8/oversized parse errors keep serving; clean EOF.
  - Existing commands preserved and extended with `steer`, `follow_up`,
    `set_tools`, `get_tools`, `get_extension_ui`,
    `set_extension_ui_interactive`, and strict `extension_ui_response`.
  - In-run `abort`, `steer`, `follow_up`, `clear_queue`, and `shutdown` are
    handled at provider poll boundaries while other commands remain ordered
    behind the active prompt; steering drains before follow-ups on `Done`.
- **RPC extension UI (`app/rpc.blood`, shared `app/extension_ui.blood`)**
  - Host-mediated descriptors/render documents are reused without raw terminal
    output. Requests carry unique `ui-<n>` ids and method/kind/document fields.
  - Dialog/picker/notification/editor requests wait for strict responses;
    malformed, contradictory, mismatched-id, unsafe, or non-option replies
    fail closed; orphan responses report `extension_ui_error`.
  - TUI-only `widget`/`header`/`footer`/`renderer` degrade by default and can
    emit requests when `set_extension_ui_interactive` is enabled. The exact
    TUI hook is documented in `docs/rpc.md`.
- **Update diagnostics (`manager/diagnostics.blood`, `manager/doctor.blood`)**
  - `update --offline` marks local metadata mode, refuses network-only
    `--models`, reports release summary and component changes, and fails closed
    without a verified pinned local archive.
  - `status` text, `doctor`, `config --inspect`, and update JSON share the
    redacted release summary (`present`, `version`, `platform`, `channel`,
    `archive`, `sha256_present`, `update_available`) with no release URL or
    credentials; package/installer state stays consistent across views.

## Verified

All checks ran against dev binaries built in `/tmp/harness-phase12-bin`
(`harness`, `harness-manager`, `harness-runtime`, `harness-rpc`) because root
binaries are parent-owned; a root rebuild is required before rerunning the
same commands without overrides.

- Scoped Blood check: `ok: check` for all changed `.blood` files.
- Scoped Blood tests: 37/37 passed (`app/rpc.blood app/main.blood
  app/config_tests.blood app/status.blood manager/diagnostics_tests.blood
  manager/update_tests.blood`); core tool tests 25/25 passed.
- `python3 tests/rpc_integration.py`: 58 checks passed (framing, commands, tool
  filters, extension UI protocol, oversized lines, EOF, aliases/help).
- `python3 tests/update_diagnostics_integration.py`: 48 checks passed.
- `python3 tests/json_v2_integration.py`: 35 checks, 0 failures.
- `python3 tests/error_semantics_integration.py`: 29 checks passed.
- `sh tests/ask_integration.sh`: 2 check groups passed.
- `python3 tests/phase12_cli_rpc_matrix.py`: 41 checks passed (CLI matrix,
  held-stream async steer/abort/shutdown, offline update metadata).
- Regression: `tests/installer_integration.py` 167 checks passed;
  `tests/packages_integration.py` 61 checks passed; `tests/auth_integration.py`
  passed; `tests/models_integration.py` passed; `tests/json_events_v2.py`
  validated 26 event types/37 fixture lines; `tests/harness_integration.py`
  passed with the dev binaries.

Evidence fixtures: `evidence/phase12/rpc-extension-ui.json`,
`evidence/phase12/rpc-conformance.jsonl`,
`evidence/phase12/cli-surface-goldens.json`,
`evidence/phase12/phase12-cli-rpc-matrix.json`,
`evidence/phase12/update-diagnostics-integration.json`, and
`evidence/phase12/cli-subcommands-update-goldens.json`.

## Residual notes

- Non-control RPC commands issued mid-stream are ordered behind the active
  prompt; live controls act at provider poll boundaries (~50 ms). State
  snapshots reflect committed session state between prompts.
- Native TUI drawing/input for RPC-originated extension UI requests remains TUI
  work; `docs/rpc.md` documents the exact `app/ui/extui.blood` hook and the
  shared host route (`app/extension_ui.blood`) is already used by TUI.
- `status --json` remains frozen at status_version 1; text status, doctor,
  config inspection, and update JSON expose package/release metadata.
- `--offline`/`--verbose` apply to ask/resume/RPC/JSON v2/update; `harness tui`
  keeps its own documented option set.
