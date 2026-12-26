# MCP manager CLI/TUI progress

- Manager additive `mcp rows` emits bounded tab-separated server rows:
  `name\ttransport\tenabled(0/1)\texposure\ttimeout_ms\tprotocol(default|pin)`
  with no argv/env/header secrets, capped at 64 rows / 64 KiB.
- Managed `/mcp` in the TUI now requests those rows from the fixed sibling
  manager and renders configured servers (enabled/disabled, transport,
  exposure, timeout, protocol override) plus the ACP mcpServers refusal and
  explicit no-servers/unavailable states. Malformed rows are skipped and
  manager failure is shown fail-closed.
- Existing `mcp list/tools/call/resources/templates/prompts/read-resource/add/
  remove/enable/disable/reconnect` commands remain unchanged.

Remaining for `mcp.manager-cli-ui`: OAuth auth/login/logout, full interactive
in-menu actions (tools/exposure/sign-in/reconnect/log tails), installer MCP
component, and connection health persistence.
