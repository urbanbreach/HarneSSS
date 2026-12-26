# MCP protocol negotiation and SSE resumption

- Streamable HTTP initialize negotiates the server protocol version and sends `MCP-Protocol-Version` plus `Mcp-Session-Id` on later calls.
- `protocol_version` and `stateless` overrides are validated, persisted, and CLI-addable.
- Initialize rejection (HTTP 400/404/405, JSON-RPC error, missing protocol version, notification failure) falls back to stateless direct calls; session-bearing 400/404/405 responses also retry stateless.
- JSON and multi-event, multi-line SSE replies are parsed. Events are matched to the expected JSON-RPC request ID, so notifications before or after the response are ignored.
- SSE `id:` fields are validated as header tokens. If a 2xx stream closes without the matching response, the client retries once with `Last-Event-ID` using the last observed event ID. A resumed stream response itself is bounded and matched before returning.
- Fixture coverage: `tests/mcp_integration.py` `SseResumeHttpHandler` verifies a notification-only first stream (`id: resume-1`) is retried with `Last-Event-ID: resume-1`, then returns the matching `tools/list` response (`id: resume-2`).

- Standard input server requests are handled while waiting for responses: `roots/list` returns a JSON root array (empty because no filesystem roots are exposed by the manager), `sampling/createMessage` and `elicitation/create` return JSON-RPC error `-32001`, and unknown methods return `-32601`.
- `notifications/tools/list_changed` notifications are consumed without mutating any cached declaration (the manager has no persistent declaration cache).
- Stdio children spawn in their own process group so abort/timeout cleanup terminates descendants; request deadline expiry sends `notifications/cancelled` with the request ID and reason before teardown.

Open: interactive TUI elicitation and runtime-reachable MCP callbacks.
