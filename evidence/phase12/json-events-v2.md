# Phase 12 — JSON event contract v2

- Schema: `evidence/phase12/json-events-v2.schema.json` (`format_version: 2`).
- Golden fixtures: `evidence/phase12/json-events/*.jsonl` covering message streaming, tools, queue updates, retries, compaction, session/model state, extension/MCP/Code Mode activity, errors, and RPC responses.
- Verifier: `tests/json_events_v2.py` checks framing (UTF-8, LF only, no blank lines), required fields and primitive types for 25 event types, fixture coverage of every declared type, and live `--mode json-v2 --fake` output.
- Live schema source: `app/json_v2.blood`; fields are additive within v2.
- Contract documentation: `docs/json-events-v2.md`.
