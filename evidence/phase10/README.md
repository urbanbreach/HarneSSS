# Phase 10 extension API v2 evidence

- `ExtensionManifest.api_version` accepts API version 2 in addition to v1 while
  preserving all existing strict field, capability-token, permission,
  dependency, config-schema, and SHA-256 validation.
- `plugin/tool_echo/` is a working pure-Blood API v2 tool-provider example over
  the existing framed sidecar transport. It advertises the `tools` capability
  with `hello`, returns a JSON tool schema list for `operation: "list"`, and
  executes `echo_text` for `operation: "call"` with structured text results and
  remote errors for invalid payloads/tools.
- `docs/plugin-authoring.md` documents the API v2 tool-provider protocol.

Verified:

```sh
blood build --lto thin --opt 3 harness.plugin_tools.main -o harness-tool-echo
python3 tests/extension_v2_integration.py ./harness ./harness-tool-echo
blood test app/extensions_tests.blood
```

Observed: extension v2 install, tools list, tools call, and unknown-tool error
checks passed; 8/8 extension validation tests passed.

Manifest command metadata, manager command listing, TUI name/argument
completion, and framed prompt/message injection are covered by
`extension-commands.md` and `tests/extension_commands_integration.py`.

Remaining: runtime model-schema registration and permission routing for plugin
tools, dynamic command registration/interactive network-command approval,
hooks/provider/UI/session-state/MCP registration, streaming and
bidirectional callbacks, and package management.

## Extension shortcuts and keybindings

`evidence/phase10/shortcuts-keybindings.md` covers API v2 manifest shortcut
validation, reserved-chord protection, conflict rejection and rows, manager
`extension shortcuts [--rows|--json]` plus additive `commands --rows` rows, and
TUI startup/reload key dispatch (`blood test app/extensions_tests.blood`,
`blood test app/extension_commands.blood`, `blood test app/ui/run_tests.blood`,
`python3 tests/extension_shortcuts_integration.py ./harness ./harness-command-echo`).

## Lazy Agent Skills

`evidence/phase10/lazy-skills.md` and the `evidence/phase10/skills/` fixtures
cover metadata-only Agent Skills discovery (user, project, and package scopes),
trust gating, frontmatter invocation controls, `/skill:<name>` on-demand
loading, prompt-injection folding, and symlink/malformed rejection
(`python3 tests/skills_integration.py ./harness`).

## Strict plugin config schemas

`evidence/phase10/config-schema.json` fixtures and
`evidence/phase10/extension-config.md` cover strict schema validation, mode-0600
per-plugin storage, CLI rendering/validation/reset, and manager-mediated
settings UI rows (`blood test app/extension_config_tests.blood`,
`blood test app/ui/run_tests.blood -k "plugin config"`,
`python3 tests/extension_integration.py ./harness`).

## Theme discovery and package themes

`evidence/phase10/themes.md` and `evidence/phase10/theme-fixtures/` cover
built-in, user, workspace, and package JSON theme resolution, strict validation,
precedence, fail-closed invalid files, `/reload` hot reload, and HTML export
application (`blood test app/ui/theme_tests.blood -k "theme"`,
`python3 tests/export_integration.py ./harness`).
