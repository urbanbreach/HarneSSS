# Extension tools (`extension.tools`)

API v2 plugins declare the `tools` capability and answer `list`/`call` over the
framed sidecar transport. `plugin/tool_echo` remains the canonical text tool
example; `tests/fixtures/extension_v2_plugin.py` adds structured, text, image,
and error results plus the xref hook/provider/MCP/UI fixture surface.

Implemented/verified behavior:

- `app/extension_tools.blood` validates tool descriptors (names, descriptions,
  object JSON schemas, idempotent/annotations hints, bounds), assigns stable
  namespaced exposed names `ext__<extension>__<tool>`, and rejects duplicates or
  malformed schemas fail closed.
- Results accept `content` text/image blocks, `structuredContent`, and
  `isError`; image blocks require an allowlisted MIME type and bounded base64
  data; results convert to `harness.provider.Message` with images preserved.
  The host `ExtensionToolResult` struct exposes JSON fields `content`,
  `structured` (serialized structuredContent JSON string), `images`, and
  `is_error`; `extension tool --json` exits 1 for `isError` results while still
  emitting the JSON body.
- Permission routing uses the single shared extension resident path
  (`open_extension_resident`): manifest permissions/network approval and env
  scrubbing are identical to `harness extension call`. The CLI `extension tool`
  requires `--yes`; the existing direct `harness tool ext__...` route in
  `app/tool_cli.blood` also gates `--yes`.
- Direct and Code Mode exposure: `app/tool_cli.blood` lists extension tools in
  the canonical JSON tool catalog consumed by Code Mode's lazy
  `searchTools`/`describeTool`/namespaced calls and dispatches `ext__*` names to
  the extension tools capability. `extension_tool_catalog_json` exposes the same
  catalog rows for `harness extension tools --json`.
- Hook interaction: the direct tool route invokes `before-tool`/`after-tool`
  hooks using the same capability and payload shape documented in
  `evidence/phase10/hooks-events.md`.

Verification:

```sh
blood test app/extensions_tests.blood
blood test core/extension/client_tests.blood
python3 tests/extension_v2_integration.py ./harness ./harness-tool-echo
python3 tests/extension_phase10_integration.py ./harness   # after parent root rebuild
```

`tests/extension_v2_integration.py` covers install, `tools/list`, `tools/call`,
and unknown-tool remote errors for `plugin/tool_echo`. The phase 10 integration
test covers namespacing, structured/text/image/error results, approval denial,
direct tool dispatch, and hook modification/denial on the same tool route.
