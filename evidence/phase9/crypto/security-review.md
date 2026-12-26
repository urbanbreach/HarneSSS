# Crypto security review record

Scope: `core/crypto/crypto.blood` (randomness, SHA-256, HMAC-SHA-256, base64url,
PKCE S256, constant-time compare, HS256 JWT verification).

- Secret handling: no key material is logged or included in error values; errors
  are fixed enum variants.
- JWT: requires three parts, `alg == "HS256"` (rejects `none` and other algorithms),
  verifies HMAC over the exact encoded header/payload, requires 32-byte signature
  with constant-time comparison, requires `exp`, enforces `exp`/`nbf` with explicit
  leeway, and supports issuer/audience validation. It does not trust `kid`, fetch
  JWKS, or accept unverified claims.
- Base64url: rejects non-alphabet characters, impossible lengths, and non-zero
  trailing bits; accepts unpadded base64url as used by PKCE/JWT.
- Randomness: `/dev/urandom` reads are bounded to 1 MiB per request and fail closed
  on early EOF; no fallback PRNG is used.
- Boundaries: `std.crypto` is marked unaudited by the toolchain; only SHA-256 and
  HMAC-SHA-256 are used, with RFC 4231 and FIPS 180-4 vectors. TLS is not implemented
  here and fixed-host curl remains the transport until an independent TLS audit.
- Residual: external cryptographic audit of the compiler std-store primitives has
  not been performed on this workstation.
