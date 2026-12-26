# Compaction summarization evidence

Scope: `compaction.summarization` in `docs/parity.json`.

Implementation:

- `core/agent/agent.blood` generates provider-backed summaries through
  `harness.provider.summarize_messages`, carries prior summaries forward when
  the cut advances, redacts provider-bound history before summarization, caps
  summary bytes, and persists summaries in durable session state
  (`context_summary`, `summary_upto`) while preserving complete history.
- Compaction budget and retained suffix are configurable:
  `ProviderConfig.context_window`, `compaction_reserve_tokens`,
  `compaction_keep_tokens`; user config fields and environment overrides are
  validated and parsed in `app/config.blood`.
- Outgoing provider context uses the generated summary plus the retained
  suffix; durable messages are never deleted.

Verification run after final edits on 2026-12-26:

```sh
blood test core/agent/agent_tests.blood app/config_tests.blood --timeout 60
# ok listed=0 picked=50 executed=49 passed=50 failed=0 skipped=0 refused=0 cached=1
```

Relevant tests:

- `compaction replaces older provider context with a provider-generated summary`
- `automatic compaction summarizes only when context exceeds the threshold`
- `compaction reserve and keep thresholds are configurable`
- `config file and environment overrides use validated bounded values`

Known remaining scope (tracked by `compaction.triggers`): overflow retry and
surfaced compaction events.
