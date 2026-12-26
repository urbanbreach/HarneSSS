# Image models

Implemented in `core/provider/model_tasks.blood` with catalog-aware wrappers in
`app/model_catalog.blood`:

- **Request contract:** strict JSON `prompt` (1..32 KiB), optional `size`
  (`WIDTHxHEIGHT`, 64..4096 per side, <= 16M pixels), optional `aspectRatio`
  (`1:1`, `4:3`, `3:4`, `3:2`, `2:3`, `16:9`, `9:16`, `21:9`), optional
  `outputFormat` (`png` | `jpeg` | `webp`, default `png`), `count` 1..4, and
  optional validated input `images`. When both size and aspect ratio are
  supplied they must agree within 2%; unknown keys, malformed fields,
  unsupported ratios/formats, invalid image blocks, and input images for a
  model without image input fail closed.
- **Sizing/encoding:** `image_effective_size` computes deterministic default
  sizes per aspect ratio (`16:9 -> 1536x864`, `1:1 -> 1024x1024`, `21:9 ->
  1680x720`, ...) and `encode_image_request_for` emits a bounded
  adapter-neutral request JSON carrying model, prompt, effective size, aspect
  ratio, output format, count, and validated image blocks.
- **Response contract:** strict bounded JSON `data` array with exact request
  count; each entry accepts `b64_json` or a matching base64 data URL (not both),
  is validated through the canonical image block rules (MIME/canonical base64/
  per-image and aggregate caps), and optional `revised_prompt`. Optional `usage`
  maps OpenAI/Anthropic-style input/output/cache/reasoning token fields with
  conflict/unknown-key rejection; returns `ImageGenerationResult` with image
  blocks, usage, and catalog-priced `cost_micros`.
- **Catalog integration:** `catalog_image_request` requires a known `image`
  model entry and enforces its `imageInput` capability; `encode_catalog_image_request`
  does the same plus encoding. Unknown image models and input-image requests on
  text-only image models fail closed with actionable diagnostics.

- **HTTP transport:** `generate_image` posts an OpenAI-compatible
  `/images/generations` request (model, prompt, effective size, `n`,
  `response_format`, optional aspect/output format and input images) through the
  bounded fixed-host/header-file transport; it enforces `imageInput`, request
  byte limits, and per-request image counts, then leaves response validation,
  usage, and catalog-priced cost to the existing strict parser.
  `run_catalog_image` validates model type/capability via `catalog_image_request`
  and executes the transport. Loopback fixture: `fixture_server.py`.

Fixtures: `evidence/phase9/image-models/fixtures.json`, `fixture_server.py`.

Verified:

```sh
blood test core/provider/provider_tests.blood --timeout 120   # 37 passed, includes image HTTP transport/capability/cost
blood test app/model_catalog_tests.blood --timeout 120        # 19 passed, includes catalog image execution/capability/unknown model
python3 tests/provider_cloud_integration.py ./harness         # all checks passed
```
