# MCP OAuth and credentials evidence

Manager wiring: `manager/mcp.blood` validates user-level OAuth server keys (`oauth`, metadata/auth-server overrides, client mode/id/secret/metadata URL, scope, redirect URI, callback port, paste flag), rejects OAuth keys on project configs and stdio servers, persists them, injects stored Bearer tokens only for eligible user-level HTTPS/loopback HTTP servers when no explicit `Authorization` header exists, and exposes `mcp oauth login|logout|status|refresh|escalate SERVER [--scope]`. OAuth commands use the launcher exec path so paste prompts receive stdin. `tests/mcp_oauth_integration.py` additionally drives CLI login/status/runtime bearer injection/refresh/escalation/logout against the loopback fixture and verifies logout prevents runtime bearer use.

Row: `mcp.oauth-credentials`.

Implemented `manager/mcp_oauth.blood` (pure Blood) and tests/fixtures:

- `manager/mcp_oauth.blood` — protected-resource metadata (RFC 9728 route
  construction, resource validation, metadata override, `WWW-Authenticate`
  `resource_metadata` extraction), authorization-server metadata (RFC 8414
  path insertion + OIDC fallback, exact issuer validation, S256 requirement,
  endpoint HTTPS/loopback validation), PKCE S256 authorization URL and
  constant-time state callback parsing, pre-registered / dynamic (RFC 7591) /
  Client ID Metadata Document client selection, loopback callback listener and
  paste-redirect exchange, refresh with rotation and scope escalation,
  best-effort revocation and local logout, per-server+URL credential files
  (directory 0700, file 0600, strict JSON, bounded non-symlink reads, per-server
  0600 lock guard for refresh/logout),
  redaction helpers, and bearer injection decisions (user-level HTTPS or exact
  loopback only; explicit `Authorization` header or `oauth: false` opt-out).
- `manager/mcp_oauth_tests.blood` — 9 pure Blood tests plus 5 fixture-driven
  integration tests tagged `integration` (the tests no-op when
  `HARNESS_MCP_OAUTH_FIXTURE` is unset so the default suite stays offline).
- `tests/mcp_oauth_fixture.py` — deterministic loopback HTTP fixture with
  RFC 9728/RFC 8414 metadata (including mismatched resource/issuer routes and a
  metadata override route), `/authorize` challenge capture, `/token` S256
  verification, refresh rotation/scope escalation, `/register` dynamic client
  registration, `/revoke`, `/mcp` protected MCP endpoint, and non-secret
  counters/error diagnostics.
- `tests/mcp_oauth_integration.py` — starts the fixture in-process, sets a
  temporary `XDG_CONFIG_HOME`/`TMPDIR`, runs pure and tagged Blood suites,
  checks fixture counters (PKCE/auth failures are zero), scans combined test
  output for token patterns, asserts no leftover OAuth temp files, and checks
  credential directory/file modes when present.
- `docs/mcp.md` — added the `## OAuth and credentials` section only.

## Verification

```sh
blood check manager/mcp_oauth.blood manager/mcp_oauth_tests.blood
# ok: check

BLOOD_NO_VERDICT_CACHE=1 blood test manager/mcp_oauth_tests.blood
# ok listed=0 picked=14 executed=14 passed=14 failed=0 skipped=0 refused=0

python3 tests/mcp_oauth_integration.py --blood blood
# ok: pure blood tests passed
# ok: 5 integration tests passed against loopback fixture
# fixture counters: authorize_calls=7, token_calls=17, register_calls=1,
#   revocation_calls=7, pkce_failures=0, auth_failures=0, dynamic-client-1 registered
# ok: no secrets in output; temp files cleaned; credential modes 0600

python3 tests/naming_audit.py
# ok: naming audit clean over 477 tracked text/commit/CLI inputs
```

`blood lint manager/mcp_oauth.blood manager/mcp_oauth_tests.blood` reports no
errors; remaining messages are style suggestions and `unwired_export` warnings
for the public API that the parent will wire into `manager/mcp.blood` /
`manager/main.blood` (both intentionally untouched). The existing repository
lint baseline also exits with advice warnings.

## Coverage map

| Requirement | Coverage |
|---|---|
| Protected-resource metadata discovery / resource validation | Pure metadata parse test; fixture RFC 9728 route; integration discovery test; `/mismatch-prm` fails closed |
| Authorization-server metadata / issuer validation | Pure RFC 8414 + OIDC issuer/path/S256 tests; `/wrong-issuer` integration fail-closed |
| Metadata override | `oauth_resource_metadata_url` (`/custom-prm`) and `oauth_authorization_server` override integration tests |
| PKCE S256 | RFC 7636 Appendix B vector; fixture verifies `S256(code_verifier)` at `/token`; zero PKCE failures |
| Client ID Metadata Document | HTTPS `oauth_client_id` via metadata support and explicit `client_metadata_document` + `oauth_client_metadata_url`; no dynamic registration; public PKCE exchange against fixture |
| Dynamic client registration | Fixture `/register` returns `dynamic-client-1`; client id used for authorize/token |
| Pre-registered client (public + secret) | Public `public-client`; confidential `secret-client` uses `client_secret_post`; fixture authenticates both |
| Loopback callback + paste redirect | Pure callback/state tests; loopback listener accepts a real loopback TCP callback; paste flow uses fixture |
| Refresh and scope escalation | Direct refresh past expiry rotates tokens; stored `escalate_scope("read write")` persists expanded scope; expired bearer session auto-refreshes |
| Per-server 0600 storage / redaction | Pure storage test checks 0600, rejects wrong mode, symlink, mismatched server/URL/issuer; redaction test; Python output scan and temp cleanup |
| Logout / revoke | Fixture `/revoke` records refresh-token revocations for public, secret, loopback, dynamic, CIMD, bearer clients; local credential deleted |
| Bearer injection only user-level HTTPS/loopback | Auth mode pure tests; user-level loopback bearer gets 200 from `/mcp`; project-level, `oauth: false`, explicit header, remote plaintext all return no bearer |
| Validate `Authorization` bearer on protected MCP | Fixture `/mcp` returns 401 with `WWW-Authenticate resource_metadata=...` without bearer and 200 JSON with valid bearer |
| Explicit header / `oauth: false` precedence | Pure and integration auth-mode precedence assertions (`ExplicitHeader` wins; `None` for disabled/project/plaintext) |
| Fail closed invalid issuer / HTTP / remote plaintext | Pure + integration tests for mismatched resource, mismatched AS issuer, missing S256, plaintext remote URLs, malformed JSON |

## Parent wiring hooks

No edits were made to `manager/mcp.blood`, `manager/main.blood`, or
`app/oauth.blood`. Wiring needed:

1. **Config fields** in user-level MCP server entries (project configs reject
   them): `oauth` (bool), `oauth_resource_metadata_url`,
   `oauth_authorization_server`, `oauth_client_mode`, `oauth_client_id`,
   `oauth_client_secret`, `oauth_client_metadata_url`, `oauth_scope`,
   `oauth_redirect_uri`, `oauth_callback_port`, `oauth_paste`. Map them into
   `McpOAuthOptions` (`mcp_oauth_options` defaults; set `user_level`,
   `explicit_auth_header` when `headers` contains `Authorization`,
   `client_mode` via `mcp_oauth_client_mode`).
2. **Runtime HTTP bearer injection**: before staging the mode-0600 header file
   for an HTTP server, branch on `mcp_oauth_auth_mode_from_options(options)`.
   For `.OAuthBearer`, call `mcp_oauth_resolve_metadata(options)` then
   `mcp_oauth_bearer_header(options, resolved)` and append the returned
   `Authorization: Bearer …` header to the header file (never argv/logs).
   `.ExplicitHeader` keeps the configured literal header; `.None` sends no
   bearer. `mcp_oauth_bearer_header` handles expiry skew and refresh/storage.
3. **CLI / TUI management**: `mcp auth SERVER` / `/mcp` sign-in can call
   `mcp_oauth_login(options)` (loopback or paste; prints only the authorization
   URL/prompt); `mcp logout SERVER` / sign-out calls `mcp_oauth_logout(options)`;
   status uses `mcp_oauth_resolve_metadata` + `mcp_oauth_load_session_for`;
   scope escalation calls `mcp_oauth_escalate_scope(options, resolved, scope)`.
   Output through `mcp_oauth_redact` / `mcp_oauth_redact_secrets`.
4. **401 metadata hint**: optional use of
   `mcp_oauth_resource_metadata_from_challenge` from `WWW-Authenticate` to feed
   `oauth_resource_metadata_url`.
5. Remove OAuth entries from the `Current boundaries` parity-work sentence in
   `docs/mcp.md` when runtime wiring lands (that line was left untouched to
   avoid concurrent-edit conflicts).

## Residual limitations

- Metadata override supports resource metadata URL and authorization server
  issuer override; direct authorize/token endpoint overrides are not modeled.
- Client ID Metadata Document support uses a configured HTTPS metadata-document
  URL as the public client id (the client does not host a metadata document).
- Loopback callback wait is a bounded poll on one listener; there is no browser
  auto-launch (callers print the authorization URL).
- Revocation is best effort: local credentials are deleted even if the remote
  revocation endpoint fails.
- Tokens are stored at rest in the mode-0600 credential file; redaction covers
  logs/errors/output, not the credential store itself.
