# ACP v2 negotiation, tree/history, permissions, and compatibility

ACP v2 is additive over the frozen v1 protocol.

## Negotiation

`initialize` accepts an integer `protocolVersion`. Offering `2` returns
`protocolVersion: 2` with the same v1 fields plus:

- `agentCapabilities.sessionCapabilities = {"tree": true, "history": true}`
- `agentCapabilities.permissionSources = ["mcp", "extension"]`
- `promptCapabilities = {"image": true, "audio": false, "embeddedContext": false}`
- `loadSession: true`, `mcpCapabilities = {"http": false, "sse": false}`

Any other offered version (including `1` and `99`) negotiates down to `1` and
returns the byte-exact v1 initialize frame, so existing clients are unaffected.
Audio and embedded context remain false because the parser does not claim those
capabilities.

## Session tree and history

v2 clients can request:

- `session/tree {sessionId}` → `{leaf, nodes:[{id,parent,role,preview,images,
  toolName?}]}` from the durable `SessionStore` tree. Previews, tool names, and
  ids are bounded/redacted with session secrets.
- `session/history {sessionId}` → `{messages:[{role,text,images,toolName?,
  toolCallId?,arguments?}]}` redacted from the active branch.

Unknown session ids return `-32002` with `data.sessionId`; v1 clients receive
`-32601 Method not found` for both requests.

## Permissions, cancellation, hygiene

All tool actions—including MCP/extension tools surfaced through the same agent
tool path—emit the existing `session/request_permission` request with
allow-once/reject-once/allow-always/reject-always options. `session/cancel`
notifications cancel an active turn, `session/load` replays history before the
response, malformed/oversized input fails closed, and stdout contains only
strict JSON-RPC frames.

## Verification

`python3 tests/acp_integration.py ./harness ./harness-acp` covers v1 exact
responses, v2 negotiation, tree/history contents, unknown-session errors, v1
method compatibility, images, permission outcomes, cancellation, load replay,
and stdout hygiene. `docs/contracts-v2.md` records the negotiated contract and
migration note.
