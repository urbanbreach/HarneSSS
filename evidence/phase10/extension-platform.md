# Phase 10 extension platform evidence summary

New evidence files in this directory cover the remaining phase 10 rows:

- `protocol-v2.md` + `hook-latency.json` (`extension.protocol-v2`)
- `extension-tools.md` (`extension.tools`)
- `hooks-events.md` (`extension.hooks-events`)
- `providers-models.md` (`extension.providers-models`, `provider.extension-seam`)
- `mcp-registrations.md` (`extension.mcp-registrations`, with the exact
  `manager/mcp.blood` integration hook needed; that file is owned elsewhere)
- `session-state.md` (`extension.session-state`)
- `ui-components.md` (`extension.ui-components`, with the exact TUI adapter hook
  for `app/ui/extui.blood`; `app/ui` is owned elsewhere)
- `package-management.md` updated for catalog auto-fetch and runtime model
  catalog merge (`packages.management`)

Focused tests added/updated:

- `extension/hooks_tests.blood`, `extension/protocol_tests.blood`
- `core/extension/client_tests.blood` (v2 fixture modes in
  `tests/fixtures/sidecar_plugin.py`)
- `core/session/session_tests.blood` (branch-scoped extension state)
- `core/agent/agent_tests.blood` (agent hook modify/deny semantics)
- `app/extensions_tests.blood` (hook/renderer manifest validation)
- `app/extension_phase10_tests.blood` (UI component and tool-result protocol)
- `tests/extension_phase10_integration.py` (tools/hooks/providers/MCP/UI CLI)
- `tests/packages_phase10_integration.py` (catalog auto-fetch + model merge)

`tests/extension_phase10_integration.py` (37 checks) and
`tests/packages_phase10_integration.py` (7 checks) passed against temporary
dev builds of `harness`, `harness-manager`, and `harness-tool` written outside
the repository; the root binaries still need the parent's rebuild. The existing
root binaries were used earlier to verify `extension_integration.py`,
`extension_v2_integration.py`, `extension_commands_integration.py`,
`extension_shortcuts_integration.py`, `packages_integration.py`,
`content_integration.py`, and `content_runtime_integration.py`.
