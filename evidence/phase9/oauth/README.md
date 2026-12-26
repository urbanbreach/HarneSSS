# OAuth flows and multi-account store

Implemented in `app/oauth.blood` + `app/auth_cli.blood` + `app/config.blood`:

- Strict mode-0600 `auth.json` (`version:1`) provider/account store with up to
  32 accounts per provider, exclusive `auth.lock` for concurrent refresh, atomic
  writes, symlink/mode rejection, and no token output from list/error paths.
- Authorization-code + PKCE S256 login with issuer metadata discovery
  (`/.well-known/oauth-authorization-server`, fallback openid-configuration),
  explicit endpoint overrides, printed authorize URL, optional fixed-host
  `xdg-open`, pasted redirect URL, constant-time state validation, and bounded
  code/token lengths.
- Device authorization login with `authorization_pending` / `slow_down`
  polling, bounded interval/deadline, and verified token storage.
- Token refresh (explicit and automatic when expired) with concurrent refresh
  sharing one refresh via the lock; rejected refresh/revoked tokens fail closed.
- Revocation endpoint call + local credential removal on success.
- Multi-account `accounts` (masked), `use`, and `remove` commands; API-key login
  and logout clear local OAuth accounts.
- Credential precedence: runtime `HARNESS_RUNTIME_API_KEY` > stored auth.json
  active account > custom-provider `models.json` apiKey > env/config fallback.
  Runtime override is env-only to avoid secrets in argv.

Verified by `python3 tests/oauth_integration.py ./harness` against a loopback
OAuth server: PKCE challenge/verifier match, sparse/no token leakage, device
pending→token, multi-account switch/remove, expired auto-refresh, two concurrent
`auth check` processes producing exactly one refresh call, explicit refresh,
revocation call/removal, revoked-refresh fail-closed, auth.json/header mode 0600,
API-key login clearing auth.json, logout clearing auth.json, and precedence
(auth.json over `DEEPSEEK_API_KEY`; `HARNESS_RUNTIME_API_KEY` override).
