# Crypto primitives decision and vectors

## Decision

- Implement required primitives in Blood: `std.crypto.sha256`, `std.crypto.HmacSha256`,
  pure-Blood base64url encode/decode with strict padding-bit checks, PKCE S256,
  constant-time comparison, HS256 JWT verification with expiration/not-before and
  issuer/audience validation, and `/dev/urandom` randomness bounded by size.
- Keep the fixed-host `/usr/bin/curl` transport until a Blood TLS implementation is
  independently audited and approved. No credentials or keys are placed in argv;
  HTTP headers stay in mode-0600 files.
- `std.crypto` is documented by the toolchain as pre-alpha/unaudited; this module is
  confined to SHA-256/HMAC-SHA-256 primitives with published test vectors, never TLS.

## Published vectors verified

- SHA-256("abc") = `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`
- HMAC-SHA-256("Jefe", "what do ya want for nothing?") =
  `5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843` (RFC 4231 case 2)
- Base64url RFC 4648 vectors: `f`→`Zg`, `fo`→`Zm8`, `foo`→`Zm9v`, `foob`→`Zm9vYg`,
  `fooba`→`Zm9vYmE`, `foobar`→`Zm9vYmFy`; invalid characters and non-zero padding
  bits fail with `CryptoError.InvalidEncoding`.
- PKCE S256 RFC 7636 Appendix B: verifier
  `dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk` → challenge
  `E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM`.
- HS256 JWT fixture with `exp=2000000000`, `nbf=1000000000`, `iss`, `aud` array,
  `sub`, `iat`, `jti`; verified claims, leeway, wrong key, tampered signature,
  expired, not-yet-valid, `alg=none`, and malformed token rejection.
- Randomness: `random_bytes(32)` and `random_token(24)` from `/dev/urandom` with
  bounded reads; test checks length and base64url round-trip.

## Verification

- `blood test core/crypto/crypto_tests.blood --timeout 30` → 5 passed, 0 failed.
- `blood check --all-errors` → ok.
- No TLS claim: transport remains fixed-host curl; OAuth/JWT consumers must reject
  unsupported algorithms and pass `validate_claims` with expected issuer/audience.
