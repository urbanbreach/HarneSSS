# Psychoscript pin and conformance

Vendored pure-Blood Psychoscript source lives at `vendor/psychoscript/src/` and
is pinned by `evidence/phase13/psychoscript-pin.json`.

- Upstream: `https://github.com/anomalyco/psychoscript.git`
- Commit: `336a8a58be83523a3045b5095ba48cc81cdfa249`
- Vendored source: `43` files, `3,724,113` bytes, tree SHA-256
  `675e7d11bee535255f85e612fbdf8a0bcde37880acbaad811ac1cf77d17c0d50`
- Vendored upstream core tests: `12` files, `308,495` bytes, tree SHA-256
  `84efd5c1e4bfc90824f99131edd2c87d67740221ab97fe63806149166b9c7601`
- Package manifest: `caps: []`, no `allow_ffi`, no FFI markers
- Dependency: `regex` pinned in `package.lock` to `refs/tags/v0.0.23`
  (`f3fc22cb0beab5bef698feaf274a7d472deb61af`) with its lock hash.

## Verification

- `python3 tests/psychoscript_pin.py` verifies both vendored tree digests, file
  counts, bytes, package purity, and the `package.lock` regex pin.
- `blood test vendor/psychoscript/src --timeout 120` passed all `202` upstream
  core tests in the pinned corpus.
- `blood test --release vendor/psychoscript/src --timeout 120` passed all
  release-built upstream core tests.
- `blood check --all-errors` accepts the vendored package and tests under the
  pinned Blood toolchain (`0.0.23`).
- `harness-codemode` builds without FFI from the pinned source.
