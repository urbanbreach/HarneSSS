# Blood plugin template

Copy this directory into your plugin package, rename the namespace/id, and keep
the framed stdin/stdout loop intact.

1. Build the entry binary with the pinned toolchain:

   ```sh
   blood build --lto thin --opt 3 harness.plugin_template.main -o template-plugin-entry
   ```

2. Replace the placeholder `sha256` in `manifest.json` with the lowercase hex
   SHA-256 of the exact entry binary bytes (`sha256sum template-plugin-entry`).
   The installer independently verifies this hash before installation.
3. Install and exercise it:

   ```sh
   harness extension install manifest.json template-plugin-entry --json
   harness extension call template-plugin tools list '{}' --json
   harness extension call template-plugin tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
   ```

The template answers `hello`, `tools/list`, and `tools/call` for `echo_text`
and dogfoods the lightweight `harness.sdk.ext` helpers (`sdk/ext/`) for tool
descriptors and result envelopes. Use `harness.sdk.ext` for framing/tool/
command/UI/conformance helpers and `harness.sdk.extension_manifest_json` to
build and validate manifests in authoring tests; the runtime sidecar format is
unchanged.
