# Branch summaries

When `/tree` switches to a different leaf, the TUI summarizes the abandoned branch before resuming the selected leaf:

- `Agent.summarize_branch` redacts the abandoned transcript, includes any prior branch summary, and calls the provider summarizer with a budget from `HARNESS_BRANCH_SUMMARY_RESERVE_TOKENS` (default 2048 tokens, ×4 bytes, capped at 32 KiB).
- `HARNESS_BRANCH_SUMMARY_SKIP=1` skips provider work while still updating file tracking.
- Provider failure or missing scripted summary falls back to a bounded redacted transcript excerpt, so context is never silently dropped.
- Touched files are extracted from `AssistantTool` JSON `path` arguments, merged with prior files, deduplicated, and sorted. They persist in `AgentState.branch_files` (validated on decode) alongside `branch_summary`.
- Outgoing provider context injects a System block labeled as untrusted abandoned-branch context, followed by the summary and cumulative file list.
- Session codec tests validate branch summary/file serialization and legacy compatibility. Agent tests cover provider summary, fallback/skip, cumulative deduplication, and outgoing context injection.
