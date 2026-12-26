# Multimodal content blocks

Implemented `harness.provider.ImageBlock` and `Message.images` with exact
ImageContent JSON keys (`type`, `data`, `mimeType`) and `omit_empty` so empty
image vectors do not change prior session or RPC JSON.

## Coverage

- **Validation:** canonical base64, PNG/JPEG/GIF/WebP MIME allowlist, 16 images
  per message, 6 MB per image, 12 MB aggregate per message.
- **Provider requests:** OpenAI chat-completions data-URL content arrays,
  Anthropic base64 image sources, Responses `input_image` arrays.
- **Capability rejection:** live provider starts reject image-bearing messages
  when model metadata has `imageInput=false`; fake provider remains available
  for deterministic tests.
- **Sessions:** `encode_message`/`decode_message` and `AgentState` serialization
  preserve images; redaction retains image blocks while redacting text fields.
- **RPC:** `prompt.images` validation and error path; prompt creation and
  follow-up use image-aware agent constructors; `get_messages` returns persisted
  image blocks.
- **ACP:** capability advertises image support; prompt parser accepts validated
  image blocks alongside text/resource links; dispatch emits image chunks;
  session load replay emits image blocks.

## Verification

- `blood test core/provider/provider_tests.blood -k "image"` (valid/invalid
  blocks, JSON omission/round-trip, OpenAI/Anthropic/Responses encoding,
  unsupported-model rejection).
- `blood test core/session/session_tests.blood -k "message agent state"`
  (durable message image round-trip).
- `blood test app/acp_tests.blood -k "acp prompt blocks"` and full ACP suite.
- `python3 tests/rpc_integration.py ./harness` (invalid image rejection,
  accepted prompt images, `get_messages` round-trip).
- `python3 tests/acp_integration.py ./harness ./harness-acp` (**180 checks**).
