# Virtual models and branch router state

Implemented in `app/model_catalog.blood`, `core/session/session.blood`, and
`app/config.blood`:

- **Catalog schema:** `models.json` model entries accept `type: "virtual"` with
  a strict `router` object:
  - `strategy`: `priority` (default), `sticky`, or `round-robin`;
  - `routes`: 1..32 entries `{provider?, id, thinking?, when?}`;
  - `when` is a bounded object of scalar string/bool/finite-number constraints
    matched against request context JSON; route `thinking` is a validated
    thinking level.
  Invalid types, strategies, empty routes, missing ids, invalid thinking
  levels, non-scalar `when` values, unknown keys, and `router` on non-virtual
  models fail catalog loading closed.
- **Catalog/CLI selection:** virtual models are selectable by exact/fuzzy/name
  or `provider/id` matching, appear in `harness models --type virtual --json`
  with their router metadata, and `harness models --route MODEL [--provider P]
  [--context JSON] [--router-state JSON] [--thinking LEVEL] [--json]` resolves a
  route and prints the physical provider/model, effective thinking, provider
  thinking value/sampling params, updated JSON router state, and route index.
  `load_provider` resolves a selected virtual model through the same router
  (using `HARNESS_ROUTER_CONTEXT` and optional `HARNESS_ROUTER_STATE`), switches
  provider credentials/endpoint metadata to the physical target, and applies
  the route thinking level when no explicit level was selected.
- **Thinking selection:** route thinking (or explicit request thinking) is
  clamped through the physical target's `thinkingLevelMap` and
  `samplingParams` resolution.
- **Per-branch router state:** `core/session` adds a validated JSON object
  (`<= 16 KiB`, exactly one JSON object) to `TreeEntry` and `AgentState`.
  `set_branch_router_state`, `router_state_for_leaf`, `active_router_state`,
  `state_at_leaf`, encode/decode, and tree validation keep state isolated per
  branch leaf; `app/model_catalog.blood` provides
  `route_virtual_model_in_session` to route against and store updated state on
  the active branch. Malformed/oversized/mismatched state fails closed.

Fixtures: `evidence/phase9/virtual-models/fixtures.json`.

- **Turn-loop persistence:** `load_provider_for_turn` routes a virtual model
  from an explicit branch state and returns the updated state;
  `SessionStore.set_router_state`/`router_state` persist state through
  snapshot and delta nodes (with redaction-preserving restore). `ask`,
  `json-v2`, `rpc`, and `acp` all reload routed provider config per user turn
  and persist the updated branch state before/within their turn loops.
  `evidence/phase9/virtual-models/check_persistence.py` exercises all four
  against a loopback OpenAI-compatible fixture and confirms round-robin
  progression survives resume (first turn `local-a`, next `local-b`, resumed
  RPC process `local-a`).
- Verification:
```sh
blood test app/model_catalog_tests.blood --timeout 120   # 19 passed
blood test app/config_tests.blood --timeout 120          # 18 passed, includes SessionStore router persistence and per-turn routing
blood test app/ask_tests.blood app/acp_tests.blood app/session_store_tests.blood --timeout 150 # 40 passed
blood test core/session/session_tests.blood --timeout 60 # branch router state round-trip/validation
python3 evidence/phase9/virtual-models/check_persistence.py /tmp/p9bin # all checks passed
```

Residual boundary: the interactive TUI loop lives in `app/ui/run.blood`
(outside this change's ownership); it needs the same call pattern already used
by `ask`/`json-v2`/`rpc`/`acp`: resolve branch state from the active session,
call `load_provider_for_turn(workspace, context, branch_state)`, then
`store.set_router_state(new_state)` before running the turn.
