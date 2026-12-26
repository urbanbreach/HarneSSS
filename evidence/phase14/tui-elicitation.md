# MCP protocol negotiation, roots, elicitation, and list-changed handling

Verified by `python3 tests/mcp_integration.py ./harness`.

- stdio and Streamable HTTP initialize handshakes negotiate `protocolVersion`,
  propagate `Mcp-Session-Id`, send `notifications/initialized`, and reject
  malformed negotiated tokens.
- HTTP falls back to stateless server discovery after initialize rejection or
  unsupported/rejected initialized notifications; forced stateless works.
- `protocol_version` and HTTP-only `stateless` overrides are validated and
  persisted.
- SSE responses match request IDs and event IDs and retry once with
  `Last-Event-ID` when the response is absent.
- `roots/list` receives an empty roots array.
- `sampling/createMessage` always fails closed with `-32001`.
- `fixture/unknown` fails closed with `-32601`.
- `list_changed` notifications are ignored without mutating cached declarations.
- stdio uses process-group cleanup and sends `notifications/cancelled` on
  deadline.

## TUI elicitation

The TUI marks MCP tool capability requests with `tui_elicitation`, emitted only
as `mcp call ... --tui-elicitation`. Headless ask, JSON modes, RPC, ACP, and
Code Mode leave the flag false and answer `elicitation/create` with `-32001`.

For TUI-flagged stdio calls, `manager/mcp.blood` stages a mode-0600 request in
`$XDG_STATE_HOME/harness/mcp/elicitation/req-*.json` containing the server
message, requested schema, and a manager-derived `rep-*.json` reply path, then
waits up to five seconds. The TUI busy-loop polls the directory, renders an
elicitation modal, accepts a JSON object for `accept` (empty input means `{}`),
declines on Escape, and cancels on Ctrl-C; replies are written atomically with
mode 0600. Request and reply files are removed after handling. Malformed or
out-of-directory reply paths are ignored fail-closed.

The integration test runs a fixture MCP server that emits
`elicitation/create` during `tools/call`, verifies the staged request shape,
writes an accept reply `{"action":"accept","content":{"ok":true}}`, and checks
that the fixture receives it and the tool result returns normally.

Unit coverage in `app/ui/mcpui_tests.blood` verifies request validation, reply
writing, ignore-path behavior, invalid action/content rejection, and refusal of
out-of-directory reply paths. HTTP transports do not provide interactive
server-initiated elicitation and fail closed.

## Headless/ACP behavior

Existing callback fixtures verify that without `--tui-elicitation` the manager
answers `elicitation/create` with `-32001`, preserving fail-closed behavior for
headless, RPC, and ACP contexts.

## Parity row

`mcp.protocol-negotiation` is complete. Runtime MCP tool exposure and server
instruction injection are covered by `mcp.tool-exposure-naming` and
`mcp.resources-prompts-instructions`.
