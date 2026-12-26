# Session MCP registrations (`extension.mcp-registrations`)

Implemented in `app/extension_mcp.blood` and the extension CLI (manager-side,
no `app/ui` edits, no `manager/mcp.blood` edits):

- Extensions declare the `mcp` capability and answer operation `servers` with an
  array (or `{"servers":[...]}`) of strict server declarations (name, transport
  stdio/http, command/args/env or url/headers, enabled, timeout_ms,
  protocol_version, exposure). v2 notifications
  `mcp.register` (declaration JSON) and `mcp.unregister` (`{"name":...}` or
  string) dynamically update the current session's extension set.
- Session registrations persist under the state root
  `extension-mcp/<session>.json` (mode 0600); `extension mcp-register` /
  `mcp-unregister` provide explicit registration/unregistration and
  `mcp-rows` refreshes extension lists (or `--no-refresh`). `mcp-register`
  accepts the declaration JSON as an argument
  (`mcp-register EXT DECL [--session NAME]`) or from stdin when invoked directly
  through the manager binary; the `harness` launcher's byte-capture delegate
  does not forward stdin, so argument form is required through `harness`.
- Precedence: project `mcp.json` overrides user `mcp.json` by name; both file
  sources take precedence over extension registrations; first extension
  registration wins on duplicate names.
- Source attribution: `harness extension mcp-rows --json` emits
  `{"format_version":1,"servers":[{"name","transport","enabled","exposure",
  "timeout_ms","protocol_version","source"}]}` with `source` values
  `file:user`, `file:project`, `extension:<id>`. Default tab rows append the
  same source as column 7; `--legacy` preserves the legacy 6 columns.

Minimal hook needed in `manager/mcp.blood` when its owner lands the change:

1. In `mcp_main` after loading merged file config, call
   `harness.app.mcp_session_rows(cwd, session_name, approved, false)` (session
   from `HARNESS_SESSION_NAME` or held session id) and merge rows that are not
   already present by name.
2. For `mcp rows`, emit the existing 6 tab columns and append `\t<source>` as
   column 7 (or keep 6 columns when source is empty); update the TUI parser to
   accept 7 columns when the UI owner adds source display.
3. For `mcp list --json`, add `"source"` to each server object and append
   extension-only servers. Runtime tool loading (`runtime-tools`) should consume
   full declarations from `app/extension_mcp.blood` (stored in the session
   registry) rather than rows that omit env/headers.

Verification:

```sh
blood test app/extensions_tests.blood
python3 tests/extension_phase10_integration.py ./harness   # after parent root rebuild
```

Fixture: `tests/fixtures/extension_v2_plugin.py` (`mcp` capability with a
static server, a dynamic `mcp.register` notification and a dynamic
`mcp.unregister` notification; user/project `mcp.json` precedence is exercised
by the integration script).
