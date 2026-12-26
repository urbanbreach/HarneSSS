# Phase 13 parity implementation status

Changed owned files: `codemode/main.blood`, `codemode/host.blood`,
`codemode/prelude.blood`, `codemode/engine.blood`, `app/tool_cli.blood`.

## Implemented in this slice

- `codemode.tool-namespaces`: lazy JS namespace preludes for `tools.*`,
  `mcp.<server>.*`, `ext.<extension>.*`, and `models.*`; `api`, `ALL_TOOLS`,
  `searchTools`, `describeTool`, `describeNamespace`; extension tool catalog
  entries from the shared `harness-tool list --json`; `tool_search` remains in
  the same catalog and can be called through `tool()`/`tools.tool_search`.
- `codemode.store-models`: existing branch store preserved, `store(key,
  undefined)` and `store(key, null)` now work through the runtime host ABI;
  `store(key, null)` pending parsing fixed to read explicit JSON null values.
  Added `models.decide`/`models.classify`/`models.decision` and
  `models.image`/`models.generate` wrappers backed by
  `harness-tool tool --models decide|image`, using
  `run_catalog_decision`/`run_catalog_image`.
  Extension-provided host functions/namespaces come from enabled API v2
  extensions exposing the `codemode` capability (`list` descriptors, `call`
  dispatch) and are installed lazily in the prelude.
- `codemode.suspension-durable-calls`: Psychoscript `Runtime` snapshots/sessions
  now run through `rt_eval_resumable_batch`, `rt_resume_call`,
  `rt_snapshot_to_bytes`, and `rt_snapshot_from_bytes`; async durable host
  functions `toolAsync`, `toolResultAsync`, `apiAsync` suspend into
  branch-scoped side files under
  `.harness/codemode-sessions/<branch>/<session>.json` with mode 0600, side-file
  format/build/source-hash checks, snapshot magic/version checks, pending-call
  states (`pending`, `inflight`, `resolved`), stable per-session idempotency
  keys, idempotent retry on resume, and uncertain non-replay for in-flight
  non-idempotent calls.
- `codemode.hooks-integration`: `harness-tool` now uses the shared
  `harness.extension` hook contracts and `harness.app.run_extension_hooks` for
  `before_tool_call`, `after_tool_call`, and `tool_result`, matching the direct
  agent hook sequence; accepts `--call-id`/`--idempotency-key` and passes them
  through hook payloads; delegation errors/permission denials stay on the
  existing exit-code paths. Extension tools use the shared
  `app/extension_tools.blood` catalog/call path.

## Verification performed

- `blood check codemode --all-errors` -> `ok: check`.
- `blood build --dev harness.codemode.main -o /tmp/harness-codemode-final` -> built.
- Manual dev-helper checks: final expression, structured JSON, `text()`, logs,
  hostile escapes, `globalThis` empty-property count (0), `Object.getOwnPropertyNames`,
  `Promise.resolve` await, `--max-steps`, store persistence, `store(key,
  undefined)` delete, `store(key, null)`, session suspend via `apiAsync`,
  snapshot resume to completion, mode-0600 side file, and terminal `done` side
  file.

## Gaps / blockers

- Shared `harness-tool` rebuild and `tests/codemode_integration.py` execution
  could not be completed because the shared worktree still has four compile
  errors in files outside this slice:
  `app/model_catalog.blood:759`, `:1328`, `:1341`, and
  `core/provider/model_tasks.blood:738`. `app/tool_cli.blood` itself had no
  reported diagnostics.
- The extension fixture / MCP deferred / model HTTP integration checks were not
  added to `tests/codemode_integration.py` or executed, so those paths remain
  unverified end to end. The new durable session mechanism was exercised only
  with descriptor-only `apiAsync` suspension, not with a rebuilt tool helper.
- Parallel `Promise.all` pending calls are batched and resumed correctly but
  currently execute pending helper calls sequentially in the runner.
