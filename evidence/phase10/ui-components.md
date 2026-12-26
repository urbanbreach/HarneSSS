# Host-mediated extension UI components (`extension.ui-components`)

Implemented in `app/extension_ui.blood`; no `app/ui` edits and no raw terminal
writes from extensions.

Protocol document (one bounded JSON object, strict deny-unknown-fields):

```json
{"version":1,"kind":"dialog|picker|notification|widget|header|footer|editor|renderer",
 "id":"tok","title":"plain","text":"plain","focus":"node-id",
 "theme":["fg","accent"],"children":[node...],"renderer":null,
 "bounds":null,"action":""}
```

Each node has `kind` (`text`,`box`,`row`,`column`,`list`,`list_item`,`input`,
`button`,`spacer`,`divider`), optional token `id`, safe text fields, `theme`
tokens, `focusable`/`selected`/`disabled`, and bounded `children`.

Safety/host mediation:

- Safe text rejects NUL/C0 except newline/tab, DEL/C1, ESC and bidi controls;
  no ANSI/terminal escape passthrough.
- Bounds: 32 KiB document, 64 nodes, depth 8, 32 children per node, 2 KiB text,
  4 KiB requested bounds; focus must reference an existing focusable node;
  duplicate/empty-id focusables and unknown themes are rejected.
- Theme tokens are validated host tokens (`bg,fg,accent,muted,error,warning,
  success,border,selection`) and rendered into `UiLine.theme`; raw colors/ANSI
  are never accepted.
- Layout/key routing: `ui_layout(document, cols, rows)` clamps bounds to the
  host viewport and returns `UiLine`s with focus/select metadata;
  `ui_route_key` implements up/down/tab cycling, enter submit/select, escape
  cancel and input text routing with handled/action/id/value/focus.
- Renderer descriptors: manifest `renderers: [{target:"tool"|"message", name,
  capability="ui", operation="render"}]` (API v2, capability declared, unique
  target/name, max 32); `ui_renderer_rows` sorts by target/name/extension and
  flags conflicts deterministically.

CLI/host API:

- `harness extension ui descriptors [--json|--rows]` → `{"renderers":[...]}`
  with `extension,target,name,capability,operation,active,conflict`.
- `harness extension ui render EXTENSION KIND [--yes] [--json]` calls capability
  `ui` operation `render` payload `{"kind":KIND,"context":""}` via the shared
  extension resident/permission path, validates kind match, and prints the
  normalized document (or layout text).
- `harness extension ui validate FILE|- [--json]` validates a document (`-`
  reads stdin when the manager binary is invoked directly; the `harness`
  launcher delegate does not forward stdin, so file paths are preferred).
- Public Blood API for TUI consumption (`app/extension_ui.blood`):
  `parse_ui_document`, `validate_ui_document`, `encode_ui_document`,
  `ui_layout`, `ui_focus_order`, `ui_route_key`, plus structs `UiBounds`,
  `UiRenderer`, `UiNode`, `UiDocument`, `UiLine`, `UiFrame`, `UiRoute`.

Exact TUI hook needed (later, by UI owner): call `harness extension ui
descriptors` on `/reload`, resolve active target/name, call `ui render
<extension> <kind> --json` with approval/timeout, parse with
`harness.app.parse_ui_document`, then render `ui_layout`/route keys through
`ui_route_key`; map `UiLine.theme` to palette roles. No terminal bytes from the
extension are ever written by the host.

TUI adapter integration (verified by the `app/ui` owner): `app/ui/extui.blood`
consumes `parse_ui_document`/`ui_layout`/`ui_route_key`, `UiDocument`/`UiFrame`/
`UiRenderer`, `{"renderers":[...]}` descriptor rows, and `harness extension ui
render EXTENSION KIND --json`; scoped `blood check app/ui` is `ok: check` and
`blood test app/ui/input_tests.blood` is `9 passed`.

Verification:

```sh
blood test app/extensions_tests.blood
python3 tests/extension_phase10_integration.py ./harness   # after parent root rebuild
```

Fixture: `tests/fixtures/extension_v2_plugin.py` (`ui render` dialog/renderer
documents and a hostile ESC-containing editor document that the host rejects).
