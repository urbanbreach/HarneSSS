# MCP client

MCP servers are configured in strict JSON at
`$XDG_CONFIG_HOME/harness/mcp.json` (mode 0600, no symlink) and optionally in
trusted workspaces at `<workspace>/.harness/mcp.json`. Config supports
`format_version: 1`, stdio (`command`, `args`, optional `env`) and Streamable
HTTP (`url`, optional `headers`) transports, `enabled`, `timeout_ms`,
`protocol_version` (`auto`/empty defaults to the `2025-06-18` handshake,
`legacy` selects `2024-11-05`, `newest` selects `2026-07-28`, and explicit
version tokens are sent as given), HTTP-only `stateless`, `exposure`
(`direct|deferred|codemode|hidden`), and `tool_overrides` (pattern to mode).
Project configs reject literal
env/headers and unknown fields; they may also be override-only entries
(`name`, `enabled`, `timeout_ms`) targeting an existing user server. User and
trusted-project values interpolate `${env:NAME}` and `${cmd:COMMAND}` at launch
without rewriting stored templates; failures fail closed.

CLI:

```sh
harness mcp list [--json]
harness mcp rows
harness mcp tools SERVER [--json]
harness mcp tools SERVER --exposed [--json]
harness mcp call SERVER TOOL JSON_ARGS [--yes] [--json] [--tui-elicitation]
harness mcp resources SERVER [--json]
harness mcp templates SERVER [--json]
harness mcp prompts SERVER [--json]
harness mcp read-resource SERVER URI [--json]
harness mcp instructions SERVER [--json]
harness mcp add NAME --from-stdin
harness mcp add NAME --transport stdio --command CMD [--arg A]... [--env K=V]... | --transport http --url URL [--header K:V]... [--timeout-ms N] [--protocol-version V] [--stateless] [--exposure MODE] [--tool-override PATTERN=MODE]...
harness mcp remove|enable|disable|reconnect NAME
```

`mcp add NAME --from-stdin` reads one strict JSON server object (maximum 64 KiB)
from stdin using the user-level server schema (`transport`, `command`, `args`,
`env`, `url`, `headers`, `enabled`, `timeout_ms`, `protocol_version`,
`stateless`, `exposure`, `tool_overrides`, and OAuth fields), rejecting unknown
or duplicate keys and never echoing secret values in diagnostics. It cannot be
combined with other add flags. The legacy `--env`/`--header` flags remain
supported but warn on stderr that their values are visible in process argv and
advise `--from-stdin`.

Transport behavior: bounded newline-framed stdio via fixed `/usr/bin/env`
with configured env values passed through the child environment (not argv);
HTTP initialization/session header propagation; server-initiated `roots/list` answers, fail-closed sampling/elicitation errors, unknown server-request errors, and `list_changed` notifications ignored without mutating declarations; protocol negotiation via
`MCP-Protocol-Version`; stateless fallback on initialize failure or HTTP
400/404/405; JSON/SSE response parsing with event-ID tracking and one `Last-Event-ID` resume retry when an SSE stream lacks the matching response. For
`2026-07-28` modern servers, initialize/initialized is skipped; every request
carries `params._meta` with `io.modelcontextprotocol/protocolVersion`
(`2026-07-28`), `io.modelcontextprotocol/clientCapabilities`, and
`io.modelcontextprotocol/clientInfo`, HTTP requests send
`MCP-Protocol-Version: 2026-07-28`, inbound server-initiated requests are
ignored, and instructions come from `server/discover`. `tools`,
`resources`, `templates`, and `prompts` follow `nextCursor` across bounded
pages (64 pages / 4096 items / 4 MiB; repeated cursors and oversized pages
fail closed) and print the complete merged list without `nextCursor`. HTTP headers and negotiated session /
protocol tokens are staged in a mode-0600 temporary header file inside a unique
mode-0700 directory under `TMPDIR`, passed to
`/usr/bin/curl --header @path`; curl runs through `/usr/bin/env -i` with
fixed environment, `--disable`, `--globoff`, `--noproxy`, `--max-redirs 0`,
`--proto =https,http`, and bounded (8 MiB) response capture. Negotiated
`protocolVersion` and `Mcp-Session-Id` values must be single-line printable
ASCII tokens; invalid values fail closed or fall back without reuse.
`doctor --json` reports malformed or unsafe MCP config. Resource lists omit
`ui://` app resources (and `read-resource` refuses them); non-JSON
`read-resource` prints text content or bounded image/binary summaries while
`--json` preserves the raw result. Non-JSON `prompts` renders normalized slash
commands such as `/review <target> - Description`; `--json` preserves prompt
descriptors. `mcp instructions` fetches the server's initialize (handshake) or
`server/discover` (modern) instructions (normalized and bounded to 16 KiB) and
the runtime injects them as bounded system-prompt blocks alongside exposed MCP
tool declarations.

## TUI elicitation

Interactive TUI-started MCP stdio calls pass `--tui-elicitation`. When a server
sends `elicitation/create`, the manager stages a mode-0600 request file in
`$XDG_STATE_HOME/harness/mcp/elicitation/` and waits up to five seconds for a
mode-0600 reply. The TUI polls that directory while a turn is busy, shows the
server message and requested schema, accepts a JSON object for `accept`
(empty input means `{}`), declines on Escape, or cancels on Ctrl-C. Headless,
RPC, ACP, and non-TUI calls never pass the flag and continue to answer
elicitation with JSON-RPC error `-32001` (fail-closed). HTTP transports do not
support interactive server-initiated elicitation and fail closed.

## Current coverage and residuals

Runtime-exposed MCP tools/resources/instructions (including system-prompt
injection of fetched instructions), Code Mode structured namespaces and
deferred `tool_search`, resident connections/reconnect/backoff, process-group
shutdown, full `/mcp` management actions, and installer MCP component are
implemented and covered by fixtures in `evidence/phase14/`. `harness mcp rows`
feeds the `/mcp` TUI menu with configured server name, transport, enabled
state, effective exposure, timeout, protocol override, and source attribution
(no secrets); the menu mirrors `/mcp` status rows and shows the ACP
mcpServers refusal.
Server launch passes stdio environment secrets through the child process
environment and HTTP headers/session values through a mode-0600 temporary file,
never argv. `mcp add --from-stdin` keeps server secrets off argv; the legacy
`mcp add --env/--header` flags still accept values on the invoking process argv
as a documented residual (shell/history exposure) and warn on stderr. Put
secrets in the mode-0600 user config or managed APIs when that matters.
Temporary HTTP headers, OAuth bodies/headers, cloud auth/signing inputs, and
truncated full MCP results use cryptographically random names in a unique
mode-0700 directory under `TMPDIR` with mode-0600 files and fail closed on
RNG/mkdir failure. Transient temp directories are removed on structured return
(leaving same-user crash-residue windows); truncated full MCP results are
explicitly retained so the truncation marker remains resolvable. Stdio servers
run as trusted user executables outside the shell command fence.

Exposure: server `exposure` defaults to `direct`; `tool_overrides` maps exact
tool names or `*`/`?` globs to a mode. Exact matches win, otherwise the longest
matching glob wins, otherwise the server mode applies. `mcp tools SERVER
--exposed [--json]` prints normalized `mcp__<server>__<tool>` names,
collision-safe suffixes (`_2`, `_3`, ...), effective exposure, and annotation
hints (`readOnly` / `destructive`) for callers that surface permission
guidance; annotations never grant permissions.

## OAuth and credentials

Remote Streamable HTTP servers in user-level configuration may authenticate with
OAuth 2.1. The core implementation is `harness.manager` (`manager/mcp_oauth.blood`);
tokens are never printed, logged, or passed on process argv.

User-level server entries support these OAuth fields (project configs reject
them because project servers cannot hold or inject credentials):

- `oauth`: boolean, default `true` when the server uses HTTP(S), no explicit
  `Authorization` header is configured, and no project-level credential
  injection is requested. `oauth: false` disables OAuth; an explicit
  `Authorization` header in `headers` always takes precedence and disables
  OAuth bearer injection.
- `oauth_resource_metadata_url`: explicit protected-resource metadata URL
  overriding RFC 9728 well-known discovery.
- `oauth_authorization_server`: explicit issuer URL; when set with no resource
  metadata override, protected-resource discovery is skipped.
- `oauth_client_mode`: `auto` (default), `pre_registered`, `dynamic`, or
  `client_metadata_document`.
- `oauth_client_id`, `oauth_client_secret`: pre-registered client credentials
  or an HTTPS Client ID Metadata Document URL. Secrets are user-level only,
  kept in the mode-0600 credential/config files, and never placed on argv.
- `oauth_client_metadata_url`: HTTPS Client ID Metadata Document URL used when
  the authorization server advertises `client_id_metadata_document_supported`.
- `oauth_scope`: space-delimited requested scopes.
- `oauth_redirect_uri`, `oauth_callback_port`, `oauth_paste`: loopback redirect
  configuration; `oauth_callback_port` `0` chooses an ephemeral loopback port,
  and `oauth_paste: true` (default headless flow) prompts for the pasted
  redirect URL instead of listening.

Discovery and validation are fail closed:

- Protected-resource metadata follows RFC 9728 path insertion first
  (`<origin>/.well-known/oauth-protected-resource<resource-path>`, matching the
  server URL) and then the MCP `2026-07-28` origin root fallback
  (`<origin>/.well-known/oauth-protected-resource`, matching the canonical
  origin with no path or trailing slash). Each candidate's `resource` must
  exactly match its expected canonical value; a mismatched HTTP 200 fails
  closed without trying another candidate. Requires HTTPS authorization servers
  (or exact loopback HTTP for local fixtures) and rejects
  `bearer_methods_supported` values that omit `header`. An explicit
  `oauth_resource_metadata_url` replaces only the metadata URL, not resource
  validation (it stays bound to the configured server URL).
- Authorization-server metadata tries, in order, RFC 8414
  (`<origin>/.well-known/oauth-authorization-server<issuer-path>`), OIDC
  path-inserted (`<origin>/.well-known/openid-configuration<issuer-path>`), and
  issuer-suffixed OIDC (`<issuer>/.well-known/openid-configuration`; root
  issuers only try the first two). The returned `issuer` must exactly match the
  resolved issuer; a metadata document with a mismatched issuer is rejected
  without falling through to another document. Authorize/token/registration/
  revocation endpoints must be HTTPS or exact loopback HTTP, and when
  `code_challenge_methods_supported` is present it must include `S256`.
- All remote plaintext `http://` URLs outside exact loopback hosts
  (`127.0.0.1`, `localhost`, `::1`) are refused.

Client selection uses PKCE `S256` for every flow. `pre_registered` requires
`oauth_client_id` (with optional user-level secret using `client_secret_post`
or `client_secret_basic` according to server metadata); `dynamic` performs RFC
7591 registration at `registration_endpoint`; `client_metadata_document` (or
an HTTPS `oauth_client_id` when the server advertises support) uses the HTTPS
metadata-document URL as the public client id without registration. `auto`
prefers a configured pre-registered/CIMD client, otherwise dynamic
registration when available.

The interactive flow opens an authorization URL with `response_type=code`,
`code_challenge_method=S256`, `resource`, `scope`, and a random constant-time
checked `state`. Loopback mode binds `127.0.0.1` with a bounded callback wait;
paste mode accepts the redirected URL from stdin. The PKCE verifier, client
secret, and authorization code travel only in the mode-0600 request body file
passed to curl via `@path` (never argv). Credentials are stored per server name
and exact server URL at
  `$XDG_CONFIG_HOME/harness/mcp-oauth/<sha256>.json` (directory 0700, file 0600,
  regular non-symlink, strict JSON, bounded reads); refresh/logout serialize on
  a per-server 0600 `.json.lock` guard. Credential issuer/resource must still
  match current discovery; changing the URL or issuer does not reuse old
  credentials.

Access tokens are refreshed automatically when within 60 seconds of expiry (or
when a scope escalation requests scopes outside the current grant); refresh
tokens rotate when the server returns a new one, and expanded scopes are
persisted. `logout`/revocation posts the refresh token (or access token) to
`revocation_endpoint` when present and deletes the local credential file;
remote revocation failure still clears local credentials. Bearer injection is
allowed only for user-level configs whose URL is HTTPS or exact loopback HTTP,
never for project-level configs, non-loopback plaintext HTTP, explicit
`Authorization` header configs, or `oauth: false`. Error messages and redaction
helpers omit access tokens, refresh tokens, and client secrets.

## Runtime injection

Enabled MCP server `initialize.instructions` values are fetched at runtime snapshot
resolution in deterministic server-name order (at most 8 servers, 3 s each, 32 KiB
total). They are framed as a separate bounded instruction block, labeled as
server-provided untrusted guidance, and injected as a redacted System message in
the provider-bound request copy. Failed, disabled, or empty servers are skipped;
healthy-server ordering remains byte-stable across restarts.
