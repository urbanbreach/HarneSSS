# Security

HarneSSS is a local, single-user coding harness for **Linux x86-64-v3 only**. Its security model is fail-closed permission/trust checks, protected credential files, exact-byte artifact verification, and an explicit trust boundary for plugins. It is **not** a multi-tenant sandbox or a cloud service.

The independent P5.9 security review, finding dispositions, audit logs, and final **SHIP-READY** verdict are recorded in [../evidence/phase5/p5-9-security-review/README.md](../evidence/phase5/p5-9-security-review/README.md) and its `reviews/` directory. Phase 6 keeps the same boundaries and adds the pinned release bootstrap and standalone ACP client; its evidence is indexed under [../evidence/phase6/](../evidence/phase6/).

## Transport, TLS, and cryptography

- Production HTTPS uses fixed host `/usr/bin/curl` with system libcurl/OpenSSL defaults. Curl is invoked through `/usr/bin/env -i` with fixed non-secret environment, argv arrays (no shell), `--disable`, `--globoff`, `--noproxy`, `--max-redirs 0`, `--proto =https,http`, timeouts, and no `--insecure`/`-k`. Redirects are refused; provider streams are bounded per event (1 MiB) and per turn (8 MiB, including bounded close drain after early stop).
- **Blood TLS and cryptography are unaudited and not used for production transport or authentication.** No `std.crypto`, `std.tls`, `pkg/tls`, `pkg/bls`, `pkg/jwt`, `pkg/kzg`, `pkg/merkle`, or `pkg/secp256k1` reference exists in production code. Extension/content/catalog SHA-256 checks use the external audited `/usr/bin/sha256sum` over exact in-memory bytes (shared `core/tools/hash.blood`). `std.hash.crc32c` is used only for accident detection in frames/session/display, never authenticity/security.
- **TLS verification is the host curl default.** No live external HTTPS endpoint is exercised by tests (loopback HTTP/fake providers only); a custom verifier is not implemented.

## Artifact verification and network gating

- Catalog artifacts and manifests are pinned by compiled-in SHA-256 constants matching `catalog/SHA256SUMS` (`sha256sum -c` 4/4 in the gate). Verification reads each input once, checks its exact bytes through external `sha256sum` stdin, rejects symlinks/group-or-other-writable sources, and re-verifies snapshots at apply. Installed extension entries are verified from the held descriptor and executed via `/proc/self/fd/N`.
- **Checksums, not signatures:** there is no signing key/certificate/signature verification; a custom `--catalog PATH` is a trusted administrator anchor. No publisher-authenticity claim is made.
- **Release bootstrap is SHA-256 pinned and narrow.** `bootstrap.sh` downloads only the release archive named by `release.lock` over HTTPS (or strict exact loopback HTTP with a numeric port and no userinfo for local verification), using fixed host `/usr/bin/curl` with timeouts and no HTTP redirect downgrade; it verifies the exact archive SHA-256 with fixed `/usr/bin/sha256sum` (no environment overrides), rejects absolute/parent-traversal/symlink/hardlink/special members before extraction, stages and replaces the install prefix with backup restoration on installer failure or interruption (two renames, not an atomic directory exchange), and restores the previous prefix if the launched installer fails. Catalog manifest/artifact network locations remain denied (`network-denied`); no other downloader exists. Production egress is limited to this release bootstrap, user/env-configured provider curl, and default-off web-search curl (Custom profile, validated HTTPS/loopback-HTTP base URL, 0600 auth file, explicit `--yes` and capability approval).

## Credentials and redaction

- Provider API keys are provided via environment or a mode-0600 user config; they are persisted to a 0600 header file in a 0700 directory and passed to curl as `--header @file` with body on stdin, never as argv. The key is redacted from outgoing history, sessions, NDJSON, ACP, and TUI output.
- Web-search auth files must be absolute, traversal-free, non-symlink regular files with mode 0600 (parent symlinks refused). The sidecar reads/validates bytes once and snapshots them to an unlinked `/proc/self/fd/N` header file for curl; error messages are category-only.
- Redaction is exact-secret substring replacement, not general DLP; encoded/transformed secrets are not guaranteed to be caught. Same-user access to 0600 files is outside the boundary. No OS keyring integration is implemented.

## Permissions, plugin trust, and project trust

- Model tool actions (write/shell/optional capabilities) go through one permission path; headless approval requires `--yes` and TUI shows the exact action. Permission denial/cancellation never executes; uncertain interrupted operations are never replayed.
- ACP `allow-always`/`reject-always` are **per-session, in-memory, keyed by tool name only** (all later calls of the same tool name are auto-decided; not durable across processes). Documented limitation, not an action-hash approval.
- Installed extensions are **explicitly trusted user executables, not a sandbox**. Enforced: install-time explicit trust, enabled+trusted+capability checks, exact-fd SHA-256 verification, network/web-search approval, fixed minimal environment scrubbing for every sidecar, immutable version content, dependency protection (including blocking dependent-breaking updates), shared/exclusive flock guard. Declarative only: `fs.read`, `fs.write`, `process` manifest permissions; no seccomp/namespace isolation.
- Project config is restricted to `model`, `max_turns`, `timeout_ms` (limits only lower); `.harness` and config symlinks are refused. Project plugins require `--trust-project`; project content/AGENTS injection requires exact normalized workspace trust grants and rechecks scope/trust immediately before every body read. Prompt-injected content cannot change capabilities/permissions/approval and never enters session logs/snapshots.

## Known limitations and non-claims

- **Toolchain pinning (M-4, inspected and pinned at P5.12):** source dependencies are lock-pinned by commit/BLAKE3 hash (`package.lock`); `toolchain.lock` records the Blood `0.0.23` `linux-x86_64` release archive SHA-256 (`22bc7b4896607dfc0d69dab91db54416b94367b81646e77d12054f682866ec9a`) and CI verifies both `SHA256SUMS.txt` and `toolchain.lock` before extracting and checking `blood --version`. The compiler/std-store remains unvendored (legacy `.blood/` directories are gitignored; `0.0.23` workspace caches live in the user cache) and `bench/gates.sh` invokes `blood` from PATH; the final acceptance record captures the local toolchain binary/archive provenance. Repository files alone still cannot attest an arbitrary local compiler, and fully offline rebuilds require the pinned archive; this residual boundary is accepted for release `0.1.0`.
- **Provider plaintext HTTP/URL validation (M-2):** fixed — provider `base_url` is HTTPS or exact loopback HTTP with no credentials/backslash/query/fragment. Loopback HTTP is still plaintext by design for local mocks.
- **Provider stream bound (M-3/N-1):** fixed — 8 MiB per turn including early-stop trailing drain; failing closed aborts the child.
- **Plugin environment/permissions (M-1):** fixed env scrub and web-search approval; declarative fs/process permissions remain an accepted trust boundary (no OS sandbox).
- **No external pentest or live-provider/TLS verification**, Linux x86-64 only; non-Linux paths are source-inspected only. CRC32C/session integrity retains P5.5 non-cooperating-writer/TOCTOU residuals.
- **Cold-page-cache and idle RSS:** Phase 6 measures interactive idle RSS and a clearly labeled file-scoped cold startup (`POSIX_FADV_DONTNEED` on release binaries). A true system-wide cold run requires root to write `/proc/sys/vm/drop_caches`; `bench/cold_cache.py` performs it automatically when permitted and otherwise records the exact skip reason. Fresh HOME is never labeled cold. See [benchmarking.md](benchmarking.md).

## Reporting

Report suspected vulnerabilities privately to the project maintainers with a minimal reproduction and affected commit. Do not include live credentials; use `--fake` or loopback fixtures where possible. Include `harness doctor --json`, commit hash, and relevant gate/audit output with secrets redacted.
