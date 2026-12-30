# Blood plugin template

Copy this directory into your plugin package, rename the namespace/id, and keep
the framed stdin/stdout loop intact. `main.blood` calls
`harness.extension.serve_main_v3` (protocol v3) and answers `hello`,
`tools/list`, `tools/call`, `commands/call`, and `hooks` through the
lightweight `harness.sdk.ext` helpers (`sdk/ext/`). `package.blood` resolves
`frame`, `extension`, and `sdk/ext` relative to this checkout.

The shipped `manifest.json` pins the prebuilt `bin/template-plugin` binary with
its real SHA-256, so the template can be installed and exercised as shipped.

1. Rebuild the entry binary after changing `main.blood`:

   ```sh
   blood build --lto thin --opt 3 harness.plugin_template.main -o bin/template-plugin
   ```

2. Regenerate the API version 3 manifest pinned to the exact entry binary bytes:

   ```sh
   harness extension manifest \
     --entry bin/template-plugin --id template-plugin --api-version 3 \
     --capabilities tools,commands,hooks --commands echo --hooks input \
     --out manifest.json
   ```

   `harness extension manifest` hashes `--entry` and validates the result; the
   installer independently verifies the hash.
3. Install and exercise it:

   ```sh
   harness extension install manifest.json bin/template-plugin --json
   harness extension call template-plugin tools list '{}' --json
   harness extension call template-plugin tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
   harness extension call template-plugin commands call '{"name":"echo","arguments":"hi"}' --json
   harness extension hooks dispatch input '{"text":"hi"}' --json
   ```

The template advertises protocol v3 via `harness.extension.serve_main_v3` and
dogfoods `harness.sdk.ext` tool descriptors (including
`tool_descriptor_with_metadata` label/exposure/namespace/annotation metadata),
result envelopes (`tool_result_with_metadata` with
`structuredContent`/`details`/`usage`/`terminate`/`isError`), and command
results. Stateless protocol-v2 sidecars can use `serve_v2`; protocol v1
starters can keep `serve`/`serve_main`.

For stateful handlers and v3 host callbacks (`action`, `registry`, `events`,
host reads, and rich UI), use `harness.extension.Session.start_v3`. New helpers
cover dialog options (`timeout_ms`/`blocked_kind` via `ui_select_with_options`
and siblings), UI state/themes/editor/autocomplete/terminal-input operations
(`ui_get_editor_text`, `ui_get_tools_expanded`, `ui_set_tools_expanded`,
`ui_set_working_message`/`visible`/`indicator`, `ui_set_hidden_thinking_label`,
`ui_get_all_themes`/`get_theme`/`set_theme`, `ui_get_editor_component`/
`set_editor_component`, `ui_add_autocomplete_provider`, `ui_on_terminal_input`,
`ui_custom`), host reads (`context`, `session`, `model`, `tools`,
`process_exec`, `settings_get`, `flag`), `action_wait`, `events_emit`/
`events_poll`, `providers_*`/`virtual_model_*`/`mcp_*`, `tools_update`, and
tool callback responses (`prepare_arguments`, `loadout`, `reaches`,
`direct_call_error`). See `docs/plugin-authoring.md` and
`docs/extensions.md`.
