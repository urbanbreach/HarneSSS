# Workload identity federation

`harness auth oauth login PROVIDER --workload --token-file /abs/path
--audience AUD --token-url URL [--client-id ID] [--scope S] [--account LABEL]`
implements RFC 8693 token exchange (`token-exchange` grant, JWT subject token).

- Identity token file validation: absolute path, regular non-symlink, <=64 KiB,
  no group/other write bits, single non-empty line.
- Stored auth.json account has `identity_token_file` + `audience` and no refresh
  token; expired access tokens re-read the file and exchange again under the
  auth lock on each refresh, so rotated identity tokens are visible to
  long-running sessions.
- The resulting access token participates in normal credential precedence and
  provider header generation; failures fail closed without leaking token values.

Verified by `python3 tests/oauth_integration.py ./harness`: exchange form contains
`subject_token`/`audience`, auto-refresh re-reads `id-token-1` then rotated
`id-token-2`, explicit refresh re-exchanges, and group-writable/missing/symlink
identity files are rejected.
