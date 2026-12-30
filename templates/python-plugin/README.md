# Python plugin template

Copy this directory, rename the extension id, and keep the framed stdio loop
intact. The sidecar uses the dependency-free Python SDK in `sdk/python`
(`harness_ext`) and speaks protocol v3 while keeping the v1 hello envelope.

1. Update the SDK path in `index.py` if you move the starter outside this
   checkout: the host copies the entry into its immutable extension directory,
   so the installed entry must import `sdk/python` by absolute path (or vendor
   `harness_ext.py` next to the entry). Rename `py-plugin-template` in
   `index.py` and `manifest.json`.
2. Make the entry executable and regenerate the manifest hash:

   ```sh
   chmod +x index.py
   harness extension manifest \
     --entry index.py --id py-plugin-template --api-version 3 \
     --capabilities tools,commands,hooks --commands echo --hooks input \
     --out manifest.json
   ```

3. Install and exercise it (the host runs sidecars with a scrubbed environment
   whose `PATH` is `/usr/bin:/bin`; the `#!/usr/bin/env python3` shebang
   resolves `/usr/bin/python3`):

   ```sh
   harness extension install manifest.json index.py --json
   harness extension call py-plugin-template tools list '{}' --json
   harness extension call py-plugin-template tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
   harness extension call py-plugin-template commands call '{"name":"echo","arguments":"hi"}' --json
   harness extension hooks dispatch input '{"text":"deny"}' --json
   ```

`harness extension init` currently scaffolds `ts` and `blood` starters; Python
plugins start from this template and `sdk/python`. The starter implements an
`echo_text` tool (using the current `(tool_call_id, params, signal, on_update,
ctx)` execute signature and tool metadata), an `echo` command with static
argument completions, and an `input` hook. Add `action` and `registry` to
`capabilities` when calling `ctx.action.*`, `api.send_message(...)`,
`api.exec(...)`, or `ctx.register_tool/register_command/register_provider/
register_mcp_server/register_renderer/register_shortcut` (camelCase aliases
also exist). Context helpers include `ctx.session_manager`,
`ctx.model_registry`, `ctx.tools`, `ctx.execute_tool()`, dialog options
(`timeout_ms`/`blocked_kind`), and the newer UI/theme/autocomplete/terminal
input helpers.
See `sdk/python/README.md` and `docs/plugin-authoring.md` for the complete
protocol v3 context, callback, and registry API.
