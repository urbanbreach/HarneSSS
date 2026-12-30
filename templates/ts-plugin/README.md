# TypeScript plugin template

Copy this directory, rename the extension id, and keep the framed stdio loop
intact. The sidecar uses the dependency-free Node ESM SDK in
`sdk/typescript/index.js` (package name `@harness/extension-sdk`) and speaks
protocol v3 while keeping the v1 hello envelope.

1. Adjust the `../../sdk/typescript/index.js` import if you move the starter
   outside this checkout (or depend on `@harness/extension-sdk`), and rename
   `ts-plugin-template` in `index.mjs` and `manifest.json`.
2. Regenerate the manifest hash and validate the manifest:

   ```sh
   harness extension manifest \
     --entry index.mjs --id ts-plugin-template --api-version 3 \
     --capabilities tools,commands,hooks --commands echo --hooks input \
     --out manifest.json
   ```

3. Install and exercise it (Node.js must be available at `/usr/bin/node` in
   the scrubbed sidecar environment):

   ```sh
   harness extension install manifest.json index.mjs --json
   harness extension call ts-plugin-template tools list '{}' --json
   harness extension call ts-plugin-template tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
   harness extension call ts-plugin-template commands call '{"name":"echo","arguments":"hi"}' --json
   harness extension hooks dispatch input '{"text":"deny"}' --json
   ```

The starter uses `defineTool` with descriptor metadata and the new
`execute(toolCallId, params, signal, onUpdate, ctx)` signature; legacy
`execute(args, ctx, meta)` handlers remain supported. The SDK also exposes the
full context API (`ctx.sessionManager`, `ctx.modelRegistry`, `ctx.tools`,
`ctx.executeTool`, `ctx.ui` dialogs/themes/custom/autocomplete, `ctx.action`
and `ctx.exec`), provider auth/login/stream, virtual models, MCP notifications,
tool renderers, and command argument completions. Add `action` and `registry`
to `capabilities` when calling `ctx.action.*` or
`ctx.registerTool/Command/Provider/McpServer/Renderer/Shortcut`. See
`sdk/typescript/README.md` and `docs/plugin-authoring.md` for the complete
protocol v3 context, callback, and registry API.
