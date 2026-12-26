# Phase 14 MCP foundation evidence

Implemented `manager/mcp.blood` and routed `harness mcp` through the manager:

- Strict user config `$XDG_CONFIG_HOME/harness/mcp.json` with mode 0600, no
  symlinks, version 1, allowed keys only, duplicate-name rejection, transport
  validation (stdio/http only; legacy SSE rejected), HTTPS-or-loopback URL
  validation, timeout bounds, and no shell command strings.
- Trusted project config `<workspace>/.harness/mcp.json` (workspace must be in
  the content trust roots) merged over user servers; project entries reject
  literal `env` and `headers` and symlink/non-file paths fail closed.
- Bounded stdio JSON-RPC client with fixed `/usr/bin/env -i` environment,
  initialize handshake, `notifications/initialized`, notification skipping while
  matching response IDs, `tools/list`, `tools/call`, per-request timeout, and
  child cleanup.
- Streamable HTTP via `/usr/bin/curl`: initialize handshake, session ID header
  capture/propagation, `notifications/initialized`, bounded POST, status
  validation, and SSE/JSON response parsing.
- Commands: `mcp list [--json]`, `mcp tools SERVER [--json]`,
  `mcp call SERVER TOOL JSON_ARGS [--yes] [--json]`,
  `mcp resources SERVER [--json]`, `mcp prompts SERVER [--json]`,
  `mcp read-resource SERVER URI [--json]`, `mcp add NAME --transport
  stdio|http ...`, `mcp remove NAME`, `mcp enable NAME`, `mcp disable NAME`;
  writes are mode 0600 atomic.

Fixtures: `tests/mcp_fixture.py` (stdio server that sends a notification before
the initialize response and exposes `echo`/`fail` tools) and an in-process
HTTP session/SSE fixture plus project trust/secret fixtures inside
`tests/mcp_integration.py` (52 offline checks).

Verified:

```sh
blood test manager/mcp.blood
python3 tests/mcp_integration.py ./harness
```

Remaining: runtime-exposed MCP tools (`mcp__server__tool`) with the single
permission path, project configs/trust/interpolation, persistent background
connections and shared residents, OAuth and credential storage,
resources/prompts/instructions, exposure modes, elicitation, process-group
shutdown, logs/stderr tails, `/mcp` TUI manager, installer component, and
doctor diagnostics.
