# TypeScript plugin template

Copy this directory, rename the extension id, and keep the framed stdio loop
intact. `index.mjs` is a self-contained, dependency-free plain Node ESM starter
(Node >= 18, standard library only, no SDK or repository imports) with inline
HNS1 framing/CRC32C. It speaks protocol v3 while keeping the v1 hello envelope.
The optional TypeScript SDK in `sdk/typescript/index.js`
(`@harness/extension-sdk`) remains available if you outgrow the inline starter.

The shipped `manifest.json` pins `index.mjs` with its real SHA-256, so the
template is runnable as shipped.

1. Rename `ts-plugin-template` in `index.mjs` and `manifest.json` and edit
   `index.mjs`; no import path adjustment is needed because the entry has no
   SDK dependency.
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

The starter implements an `echo_text` tool, an `echo` command, and an `input`
hook (denying `{"text":"deny"}`). The TypeScript SDK exposes the full context
API (`ctx.sessionManager`, `ctx.modelRegistry`, `ctx.tools`,
`ctx.executeTool`, `ctx.ui` dialogs/themes/custom/autocomplete, `ctx.action`
and `ctx.exec`), provider auth/login/stream, virtual models, MCP notifications,
tool renderers, and command argument completions. Add `action` and `registry`
to `capabilities` when calling `ctx.action.*` or
`ctx.registerTool/Command/Provider/McpServer/Renderer/Shortcut`. See
`sdk/typescript/README.md` and `docs/plugin-authoring.md` for the complete
protocol v3 context, callback, and registry API.
