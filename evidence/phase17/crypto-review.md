# Crypto and transport review record (Phase 17)

Scope: production primitives and transport after Phases 8-14.

- Production source scan (`app/ core/ manager/ native/ runtime/ acp/ rpcbox/
  toolbox/ codemode/ sdk/ extension/ plugin/`, excluding tests) found **no**
  `std.crypto`, `std.tls`, `pkg/tls`, or external HTTP/TLS library calls.
  Blood cryptography/TLS remains unused and unaudited; the in-process
  pure-Blood loopback HTTP client uses direct `std.os` loopback sockets with no
  TLS or cryptographic operations.
- Integrity hashing uses the approved minimal helper path
  `core/tools/hash.blood::sha256_bytes` -> fixed `/usr/bin/sha256sum` with
  bounded output and strict 64-hex validation; extension install/update and
  manager fetch paths route through it (`app/extensions.blood`,
  `manager/fetch.blood`). CRC32C remains accident detection only.
- Network transport: provider SSE/requests for exact loopback plain-HTTP URLs
  (`http://127.0.0.1`, `http://localhost`, `http://[::1]`) use the in-process
  pure-Blood loopback HTTP/1.1 client (`core/provider/native_http.blood`,
  `core/provider/provider.blood`) with loopback-only host validation, bounded
  credential-header/request/response parsing (≤16 credential headers; 16 KiB
  framing line, 64 KiB headers, 256 headers; 1 MiB event and 8 MiB turn caps),
  and one timeout budget across connect, send, and read; malformed framing/EOF
  errors route to retryable `ClosedSession`. HTTPS, non-loopback hosts, cloud
  wires (Google/Vertex/Bedrock), signing files, extra headers, and extension
  streams use the fixed host `/usr/bin/curl` fallback with 0600 header
  snapshots (`--header @file`, secret never in child argv/env; PTY curl fallback
  credential protection regression-tested). Web search uses `/usr/bin/curl`
  through `plugin/web_search/curl.blood`; no unaudited Blood TLS substitute
  exists.
- Catalog integrity check: `cd catalog && sha256sum -c SHA256SUMS` -> 4/4 OK
  (echo and web-search manifests/binaries).
- Historical decision and independent review chain: `docs/decisions.md`
  (fixed host curl/sha256sum, no std.crypto/TLS; F-1 replaced unaudited
  hashing with the fixed helper) and
  `evidence/phase5/p5-9-security-review/reviews/independent-review.md`.
- Test evidence: `blood test app/extensions_tests.blood` covers extension
  hash/manifest verification; final release gate passed all 87 records (debug
  1107/1107: 1,038 executed, 69 cached; release 1098/1098).
- Verifier hardening: launcher returns the resolved executable path via the
  `/proc/self/fd/N` link with final-symlink fallback; malformed or unreadable
  model catalog sources fail closed; late extension-lock appearance during
  extension-free asks aborts fail-closed; curl fallback credential protection
  is regression-tested.

Boundary: checksums are not signatures; plugins are trusted user code without
an OS sandbox; exact-substring redaction is not a cryptographic guarantee.
