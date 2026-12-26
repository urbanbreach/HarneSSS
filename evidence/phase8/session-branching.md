# Session branching and metadata

- `SessionMeta` persists `cwd`, display `name`, active `model`, and `thinking`
  level alongside each durable session; older metadata without the new fields
  decodes with empty defaults. Session pickers show persisted model/thinking.
- `/fork` and `/clone` create named durable branch directories with lineage in
  `branch.json`; `/resume` lists sessions with filter/search/sort/rename/delete.
- `/tree` now includes in-file branch leaves for the current durable session
  (`leaf:<node>`), marking the active leaf and showing a bounded first-line
  preview. Selecting a leaf restarts the TUI cycle at
  `state_at_leaf`, updates `SessionStore.leaf` and the incremental message
  cursor, and subsequent turns create sibling branches from that node.
- Unknown/malformed leaves fail closed and leave the current state unchanged.
- Session metadata is written on CLI and TUI startup paths with mode 0600
  atomic replacement; TUI writes preserve existing cwd/display name.

## Verification

- `blood test app/session_store_tests.blood app/ui/sessions_tests.blood --timeout 60`
- `python3 tests/ask_integration.py ./harness`
- `python3 tests/json_v2_integration.py ./harness`
- `python3 tests/rpc_integration.py ./harness`
