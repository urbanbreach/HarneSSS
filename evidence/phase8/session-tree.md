# Session format v2 tree entries

`core/session/session.blood` now persists the session tree alongside the existing
message history:

- `AgentState.tree` holds ordered `TreeEntry { id, parent, message }` nodes.
- `AgentState.leaf` identifies the active node.
- New nodes receive deterministic chronological IDs (`n1`, `n2`, ...) and parent
  links through `tree_node_for`.
- `tree_path`, `branch_messages`, and `state_at_leaf` reconstruct any branch and
  reject missing nodes.
- Validation enforces unique valid IDs, existing parents, acyclic parent chains,
  a valid leaf in the tree, and the bounded tree size (`65,536` entries).
- Legacy snapshots without `tree`/`leaf` normalize through `ensure_agent_tree`.
- Existing snapshot/tail resume, CRC32C checks, side payloads, locks, and
  fail-closed recovery remain unchanged.

## Migration fixture

`evidence/phase8/session-v1-agent-state.json` is a minimal legacy snapshot
payload without tree fields. The test in `core/session/session_tests.blood`
prepends the legacy format byte (`1`), decodes it, verifies default fields, and
normalizes it into a single-node v2 tree at leaf `n1`.

## Verification

- `blood test core/session/session_tests.blood app/session_store_tests.blood --timeout 60`
  passed (`47` picked, `0` failed).
- `blood test --release core/session/session_tests.blood --timeout 90` passed
  (`36` executed, `1` VM-only fuzz refused, `0` failed).
- The fixture-backed migration test passed via
  `blood test core/session/session_tests.blood -k "v1 fixture"`.
