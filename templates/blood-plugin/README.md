# Blood plugin template

Copy this directory into your plugin package, rename the namespace/id, and keep
the framed stdin/stdout loop intact.

1. Build the entry binary with the pinned toolchain:

   ```sh
   blood build --lto thin --opt 3 harness.plugin_template.main -o template-plugin-entry
   ```

2. Create an API version 3 manifest pinned to the exact entry binary bytes:

   ```sh
   harness extension manifest \
     --entry template-plugin-entry --id template-plugin --api-version 3 \
     --capabilities tools,commands,hooks --commands echo --hooks input \
     --out manifest.json
   ```

   `manifest.json` is a valid skeleton with a placeholder `sha256`; regenerate
   it with the command above (or replace the placeholder with
   `sha256sum template-plugin-entry`) before installing. The installer
   independently verifies the hash.
3. Install and exercise it:

   ```sh
   harness extension install manifest.json template-plugin-entry --json
   harness extension call template-plugin tools list '{}' --json
   harness extension call template-plugin tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
   harness extension call template-plugin commands call '{"name":"echo","arguments":"hi"}' --json
   harness extension hooks dispatch input '{"text":"hi"}' --json
   ```

The template advertises protocol v3 via `harness.extension.serve_v3`, answers
`hello`, `tools/list`, `tools/call`, `commands/call`, and `hooks`, and dogfoods
the lightweight `harness.sdk.ext` helpers (`sdk/ext/`) for tool descriptors,
result envelopes, and command results. For stateful handlers and v3 host
callbacks (`action` and `registry`), use `harness.extension.Session.start_v3`
with `Session.action`, `Session.register`, and `Session.unregister`; see
`docs/plugin-authoring.md` and `docs/extensions.md`.
