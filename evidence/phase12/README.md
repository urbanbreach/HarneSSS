# Phase 12 automation evidence

Implemented:

- `app/rpc.blood`: long-lived strict-LF JSONL `harness rpc` / `--mode rpc` mode
  with prompt, state/message/model/thinking/session-name/commands inspection,
  steering/follow-up mode toggles, auto-compaction/retry toggles, abort_retry,
  available models, cycle_model, session stats, session file/tree, compact,
  clear_queue, abort, last assistant text, available thinking levels, shutdown,
  request IDs, parse errors, responses, and session events.
- `app/auth_cli.blood`: headless auth credential commands.
- `app/provider_catalog.blood`: provider listing (`harness providers [--json]`).
- `app/tool_cli.blood`: direct `harness tool NAME JSON [--workspace PATH]
  [--yes] [--json]` execution through the shared parse/start tool path.
- `examples/sdk/` and `docs/sdk.md`: in-process Blood SDK example
  (`harness-sdk-demo`) with `run_prompt` over the core agent loop plus the
  public Agent/tool/session APIs.

Verified after the final edits:

```sh
blood test app/ask_tests.blood app/config_tests.blood
python3 tests/rpc_integration.py ./harness
 python3 tests/auth_integration.py ./harness
 python3 tests/sdk_integration.py ./harness-sdk-demo
 tests/ask_integration.sh ./harness
```

Observed: expanded RPC integration checks passed, including both `--mode rpc`
aliases, steering/auto toggles, model/state queries, permission refusal, event
lifecycle, streaming deltas, tool execution, persistent session accumulation,
metadata, and shutdown; 17/17 auth checks passed; SDK checks passed; ask
integration passed with print/stdin/@file/session/fork/path/resume checks.

RPC and tool execution live in standalone optional binaries (`harness-rpc`
1,419,480 B, `harness-tool` 874,472 B) exec-delegated by the launcher so the
core runtime stays under its 2,818,048-byte cap (2,817,664 B final).

- `app/main.blood`, `manager/diagnostics.blood`, and package/doctor/config
  helpers: `version`/`changelog`, `--agent-dir`, top-level install source
  separation, package-aware `remove`/`uninstall`/`list --packages`, self/catalog
  `update`, redacted `config --inspect`, and doctor `package_issues` (see
  `cli-subcommands-update.md`, `cli-subcommands-update-goldens.json`,
  `update-diagnostics-integration.json`).

Remaining: asynchronous/concurrent in-run commands and steering, extension UI
subprotocol, resource/template/custom-model SDK helpers, ACP v2
negotiation/images, share destinations/HTML export, and atomic self-update
rollback (`distribution.self-update-rollback`).
