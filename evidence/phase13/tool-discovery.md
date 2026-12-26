# Code Mode tool discovery

`harness-tool list [--workspace PATH] [--json]` emits the schema catalog for
built-in tools plus installer-enabled capabilities. Code Mode consumes it
through the configured runtime helper.

## Script globals and host functions

- `ALL_TOOLS` — array of full tool descriptors (`name`, `namespace`,
  `description`, `parameters`). The catalog is fetched only if the script
  references `ALL_TOOLS`, so scripts that do not discover tools pay no extra
  process cost.
- `searchTools(query, {limit?})` — token-substring match over name, namespace,
  and description; default limit 20, maximum 100; returns summaries.
- `describeTool(name)` — full descriptor or `null` when unknown.
- `describeNamespace(name)` — `{name, tools:[summary...]}` or `null`.
- `api(name)` — full descriptor; `api(name, args)` — structured tool result
  (`ok/content/isError/uncertain/error`), sharing the existing permission and
  tool-call-limit path.
- `tool(name, args)` / `toolResult(name, args)` remain available.

Namespaces are derived from tool names: `mcp__<server>__<tool>` maps to
`mcp.<server>`; other tools map to `tools`. The catalog fetch is bounded to
1 MiB, 10 seconds, and 1024 entries, and schema JSON is parsed with a 32-level
nesting bound.

## Verification

```sh
blood build --lto thin --opt 3 harness.toolbox.main -o harness-tool
blood build --lto thin --opt 3 harness.codemode.main -o harness-codemode
python3 tests/codemode_integration.py ./harness-codemode ./harness-tool
```

`tests/codemode_integration.py` covers `ALL_TOOLS`, `searchTools`,
`describeTool`, `describeNamespace`, unknown-tool `null`, and both `api`
forms (59 checks total).

Extension and MCP catalogs, deferred namespace routing, and model-facing
exposure remain open under this parity row.
