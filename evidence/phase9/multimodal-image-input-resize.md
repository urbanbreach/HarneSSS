# Image input resize and MIME detection

Implemented the first-party `bimg` package (`bimg/bimg.blood`,
`bimg/bimg_tests.blood`) over `pkg/image`:

- Magic-byte MIME detection for PNG/JPEG/GIF/WebP (`detect_mime`).
- Bounded `prepare(bytes, Limits)`: 20 MiB source cap, 32M pixel cap,
  `maxWidth`/`maxHeight` aspect-preserving resize, `maxBytes` compression
  budget, and configurable `jpegQuality`; small compact PNGs stay unchanged,
  transparent images encode PNG, opaque large images encode JPEG.
- `ProviderConfig.image_limits` clamps `inputLimits.images.resize` to the 6 MB
  per-image base64 transport cap; `load_provider` parses `inputLimits.images`
  (`maxPerMessage`, `maxPerRequest`, resize fields) into `ProviderConfig`.
- `ProviderSession.start` enforces configured per-message/per-request image
  counts, validates the existing 16-image / 6 MB / 12 MB bounds, and retries
  tighter resize/compression when the encoded body exceeds `maxRequestBytes`.
- Headless `ask` and JSON v2 `@file` image attachments now read bounded bytes,
  detect raster MIME, resize/compress through `bimg`, and pass image blocks to
  `Agent.new_with_images`/`follow_up_with_images`; text attachments keep the
  1 MiB UTF-8 path and `<file>` wrapper.
- `core/tools/read_file` classifies raster files after the no-follow open,
  reads up to 20 MiB for images (64 KiB for text), returns a bounded image
  block plus `Read image file [mime] (WxH, N bytes)` summary. Non-image
  oversized reads keep their previous `Invalid` error.

Verification run:

```sh
blood test bimg/bimg_tests.blood core/tools/read_file_tests.blood
# ok picked=16 executed=15 passed=16 failed=0 skipped=0 refused=0 cached=1
blood test core/provider/provider_tests.blood -k "image"
# ok picked=6 executed=5 passed=6
blood test app/ask_tests.blood
# ok picked=3 executed=2 passed=3
blood check --all-errors core
# ok: check
blood check app/json_v2.blood app/config.blood
# ok: check
```

Residual: TUI clipboard paste/drag image entry lives in `app/ui/run.blood`
(explicitly out of scope for this change) and is not part of this evidence.
