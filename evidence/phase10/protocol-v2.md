# Extension protocol v2 (`extension.protocol-v2`)

Transport remains framed HNS1 over stdin/stdout. Version 2 is negotiated through
the existing v1 hello request/response (`Response.protocol = 2`), so v1 sidecars
keep receiving only v1 frames and v1 manifests remain compatible.

Implemented in `extension/protocol.blood`, `extension/hooks.blood`,
`core/extension/client.blood`, and `app/extension_runtime.blood`:

- Bidirectional callbacks: `CallbackRequest`/`CallbackResponse` frames (`kind`
  `callback`/`callback_response`) interleaved with an in-flight request; callers
  receive the request through `call_with_callback`.
- Notifications: fire-and-forget `Notification` frames with bounded topics and
  payloads; buffered up to 64 per resident and collected via
  `take_notifications`/`Resident.call_capture`.
- Streaming responses: `StreamChunk` frames with monotonic `seq`, bounded
  per-frame payload, bounded total stream bytes (4 MiB) and bounded chunks
  (4096); `call_stream` reconstructs the final payload and reports chunk count
  and remote errors.
- Concurrent request IDs: multiple `begin_call` requests on one persistent
  sidecar; out-of-order responses are matched by ID and buffered; v1 remains
  single in-flight and returns a protocol error for a second concurrent call.
- Cancellation: `Cancel` frames with bounded timeout; timeout/deadline aborts the
  resident and increments failure state; pending calls are dropped on
  crash/restart and a later call restarts a fresh resident.
- Deadlines, bounded frames, backpressure: sends drain stdout under the shared
  monotonic deadline; receive enforces `MAX_MESSAGE_BYTES + 4096`; oversized,
  malformed, mismatched-version and mismatch-ID frames fail closed.
- Hostile-plugin handling: callback count limit (64), stream sequence/payload/
  chunk limits, notification buffer limits, unknown message kinds and illegal
  error/ok combination rejection.

Verification:

```sh
blood test extension/protocol_tests.blood
blood test extension/hooks_tests.blood
blood test core/extension/client_tests.blood
python3 tests/extension_phase10_integration.py ./harness   # after parent root rebuild
```

The `protocol_tests` suite includes seeded fuzz/property coverage of request,
response, stream, notification and callback decoders; `client_tests` exercises
the v2 fixture (`tests/fixtures/sidecar_plugin.py v2`) for streaming, callbacks,
notifications, out-of-order concurrent IDs, cancellation, and the v1 single
in-flight compatibility path. `tests/fixtures/hang_plugin.py` and
`core/extension/sidecar_tests.blood` continue to cover slow/stuck/killed
residents and bounded frame failures.
