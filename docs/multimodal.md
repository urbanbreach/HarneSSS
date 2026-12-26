# Multimodal content blocks

Messages carry text plus optional validated image blocks:

```json
{"type":"image","data":"aGVsbG8=","mimeType":"image/png"}
```

- `Message.images` is omitted from JSON when empty, preserving existing session
  and RPC message shapes.
- Limits: at most 16 images per message, 6,000,000 base64 bytes per image, and
  12,000,000 aggregate base64 bytes per message. MIME types are `image/png`,
  `image/jpeg`, `image/gif`, and `image/webp`; base64 must be canonical.
- Provider requests encode images as OpenAI `image_url` data URLs, Anthropic
  base64 image sources, and Responses `input_image` data URLs. Live provider
  starts reject images when the selected model lacks `imageInput`.
- Durable messages, tree entries, snapshots, and redaction preserve image
  blocks.
- RPC `prompt` accepts `images` in reference-compatible ImageContent form; invalid
  images fail with `invalid image content block`. `get_messages` round-trips
  persisted image blocks.
- ACP v1 advertises `promptCapabilities.image=true`, accepts validated image
  prompt blocks, emits `user_message_chunk` image updates, and replays image
  blocks during `session/load`. Audio, embedded resources, and unknown blocks
  remain rejected.

- `@file` image attachments in headless `ask`/JSON v2 are detected by magic bytes
  (`bimg.detect_mime`), resized/compressed within `inputLimits.images.resize`
  and the 6 MB base64 per-image bound, and attached as image blocks; text
  attachments keep the 1 MiB UTF-8 path.
- The first-party `bimg` helper bounds source bytes (20 MiB), pixels (32M),
  and output bytes, preserving small compact PNGs and transparency, and
  honoring `maxWidth`, `maxHeight`, `maxBytes`, and `jpegQuality`.
- `read_file` on a raster image returns a `Read image file [...]` summary plus
  a validated image block; agent tool results and all provider wires
  (OpenAI chat, Responses, Anthropic, Google, Bedrock) carry tool result images,
  while unsupported models reject image-bearing tool results. Redaction applies
  to image metadata (`type`/`mimeType`) while preserving payload bytes.
