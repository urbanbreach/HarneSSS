# MCP normalized tool exposure evidence

Scope: `mcp.tool-exposure-naming` (manager naming/exposure slice) and
`mcp.manager-cli-ui`.

Implementation:

- `manager/mcp.blood` adds per-server `exposure`
  (`direct|deferred|codemode|hidden`, default `direct`) and `tool_overrides`
  (pattern -> mode) configuration. Both are validated, persisted, and accepted
  by `mcp add --exposure MODE --tool-override PATTERN=MODE`.
- `mcp tools SERVER --exposed [--json]` fetches `tools/list` and prints a
  descriptor document containing:
  - normalized `mcp__<sanitized-server>__<sanitized-tool>` names;
  - deterministic collision suffixes (`_2`, `_3`, ...) preserving order;
  - effective exposure with precedence: exact tool match, then longest
    matching `*`/`?` glob, then server exposure;
  - annotation hints (`readOnly` / `destructive`) presented as permission hints
    only, never as permission grants.
- Existing raw `mcp tools SERVER [--json]` output is unchanged.

Verification run on 2026-12-26:

```sh
python3 tests/mcp_integration.py ./harness
# 94 checks passed (including normalized collision names, exact/glob/server
# exposure precedence, annotation hints, invalid exposure/override refusal,
# existing stdio/HTTP lifecycle/negotiation/resource/prompt/instruction checks)
```

Remaining scope: runtime model exposure, Code Mode structured namespaces,
deferred `tool_search`, direct/indirect wait targets, and permission routing.
