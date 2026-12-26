# Messages-style provider adapter

The Anthropic Messages wire now covers thinking-content round trips in addition
to the existing tool, cache, image, and stop-reason support:

- **Thinking capture:** `thinking` content blocks accumulate display-only
  thinking deltas and `signature_delta` values in stream state; redacted
  thinking blocks capture their opaque `data` payload. Visible reasoning stays
  out of user prompts but is persisted on assistant messages for replay.
- **Agent persistence:** assistant messages (final or first tool-call message)
  store `thinking`, `thinkingSignature`, and `redactedThinking`; session
  serialize/decode and redaction preserve/redact these fields while keeping
  empty fields omitted from JSON.
- **Request replay:** Anthropic request encoding emits thinking blocks with
  signatures, redacted thinking payloads, text, and tool_use blocks in order
  for final assistant messages and grouped tool-call assistant turns.
- **Remaining existing behavior:** cache read/write token parsing, tool_use and
  tool_result blocks, image sources, stop reason normalization
  (`end_turn`/`stop_sequence`/`sensitive`/`tool_use`/`max_tokens`), and
  malformed-sequence rejection.

Verification: `core/provider/provider_tests.blood` Anthropic thinking/stream
and encoder tests plus full provider suite; `core/agent/agent_tests.blood`
thinking persistence; `core/session/session_tests.blood` message codec
round-trip.
