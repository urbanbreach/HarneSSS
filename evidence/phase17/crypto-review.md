# Crypto and transport review record (Phase 17)

Scope: production primitives and transport after Phases 8-14.

- Production source scan (`app/ core/ manager/ native/ runtime/ acp/ rpcbox/
  toolbox/ codemode/ sdk/ extension/ plugin/`, excluding tests) found **no**
  `std.crypto`, `std.tls`, `pkg/tls`, or HTTP/TLS library calls. Blood
  cryptography/TLS remains unused and unaudited.
- Integrity hashing uses the approved minimal helper path
  `core/tools/hash.blood::sha256_bytes` -> fixed `/usr/bin/sha256sum` with
  bounded output and strict 64-hex validation; extension install/update and
  manager fetch paths route through it (`app/extensions.blood`,
  `manager/fetch.blood`). CRC32C remains accident detection only.
- Network transport remains on the fixed host path: provider SSE/requests use
  `/usr/bin/curl` (`core/provider/provider.blood`) with 0600/unlinked header
  snapshots; web search uses `/usr/bin/curl` through
  `plugin/web_search/curl.blood`; no unaudited Blood TLS substitute exists.
- Catalog integrity re-verified now: `cd catalog && sha256sum -c SHA256SUMS`
  -> 4/4 OK (echo and web-search manifests/binaries).
- Historical decision and independent review chain: `docs/decisions.md`
  (fixed host curl/sha256sum, no std.crypto/TLS; F-1 replaced unaudited
  hashing with the fixed helper) and
  `evidence/phase5/p5-9-security-review/reviews/independent-review.md`.
- Current test evidence: `blood test app/extensions_tests.blood` covers
  extension hash/manifest verification; full suite 493 tests passes.

Boundary: checksums are not signatures; plugins are trusted user code without
an OS sandbox; exact-substring redaction is not a cryptographic guarantee.
