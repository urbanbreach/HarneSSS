#!/usr/bin/env python3
"""Deterministic mock OAuth 2.1 authorization/resource server for MCP tests.

The fixture is loopback-only and uses only the Python standard library. It
implements protected-resource metadata (RFC 9728), authorization-server metadata
(RFC 8414), S256 PKCE verification, pre-registered and dynamic clients, Client
ID Metadata Document client ids, refresh/scope escalation, revocation, and a
bearer-protected probe endpoint. It records only non-secret counters and
metadata for assertions.
"""
from __future__ import annotations

import base64
import hmac
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from harness_support import pkce_challenge

PREREGISTERED = {
    "public-client": None,
    "secret-client": "s3cr3t-value",
    "loopback-client": None,
    "bearer-client": None,
    "flow-client": None,
}


class OAuthFixtureState:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.lock = threading.Lock()
        self.authorize_calls = 0
        self.token_calls = 0
        self.register_calls = 0
        self.revocations: list[dict[str, str]] = []
        self.pkce_failures = 0
        self.auth_failures = 0
        self.challenges: dict[str, str] = {}
        self.auth_scopes: dict[str, str] = {}
        self.clients: dict[str, dict[str, object]] = {}
        self.valid_access: set[str] = set()
        self.refresh_tokens: dict[str, dict[str, str]] = {}
        self.revoked: set[str] = set()
        self.token_counter = 0
        self.last_authorize_client = ""
        self.errors: list[str] = []
        self.prm_root_mode = "origin"
        self.prm_root_fallback_404s = 0
        self.prm_root_mismatch_served = 0

    def issue(self, client_id: str, scope: str) -> dict[str, object]:
        self.token_counter += 1
        access = f"access-{self.token_counter}"
        refresh = f"refresh-{self.token_counter}"
        self.valid_access.add(access)
        self.refresh_tokens[refresh] = {"client_id": client_id, "scope": scope}
        return {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": scope,
        }

    def authenticate(self, client_id: str, secret: str) -> bool:
        if not client_id:
            return False
        if client_id in self.clients:
            expected = self.clients[client_id].get("secret")
        elif client_id in PREREGISTERED:
            expected = PREREGISTERED[client_id]
        elif client_id.startswith("https://"):
            expected = None
        else:
            return False
        if expected is None:
            return secret == ""
        return hmac.compare_digest(str(expected), secret)

    def summary(self) -> dict[str, object]:
        return {
            "authorize_calls": self.authorize_calls,
            "token_calls": self.token_calls,
            "register_calls": self.register_calls,
            "revocation_calls": len(self.revocations),
            "pkce_failures": self.pkce_failures,
            "auth_failures": self.auth_failures,
            "revocations": self.revocations,
            "clients": sorted(self.clients.keys()),
            "challenges": len(self.challenges),
            "valid_access": len(self.valid_access),
            "last_authorize_client": self.last_authorize_client,
            "prm_root_mode": self.prm_root_mode,
            "prm_root_fallback_404s": self.prm_root_fallback_404s,
            "prm_root_mismatch_served": self.prm_root_mismatch_served,
            "errors": list(self.errors),
        }


class OAuthFixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:
        return

    @property
    def state(self) -> OAuthFixtureState:
        return self.server.oauth_state  # type: ignore[attr-defined]

    def reply(self, status: int, body: bytes, content_type: str = "application/json",
              headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, status: int, payload: dict, headers: dict[str, str] | None = None) -> None:
        self.reply(status, json.dumps(payload, separators=(",", ":")).encode(), "application/json", headers)

    def prm_payload(self, resource: str, scopes: list[str] | None = None, bearer: bool = True) -> dict:
        payload = {
            "resource": resource,
            "authorization_servers": [self.state.base],
            "scopes_supported": ["read", "write"] if scopes is None else scopes,
        }
        if bearer:
            payload["bearer_methods_supported"] = ["header"]
        return payload

    def bearer_token(self) -> str:
        auth = self.headers.get("Authorization", "")
        return auth[7:] if auth.startswith("Bearer ") else ""

    def reply_unauthorized(self) -> None:
        self.reply_json(401, {"error": "unauthorized"}, {
            "WWW-Authenticate": f'Bearer resource_metadata="{self.state.base}/.well-known/oauth-protected-resource/mcp"',
        })

    def metadata(self) -> dict:
        base = self.state.base
        return {
            "issuer": base,
            "authorization_endpoint": f"{base}/authorize",
            "token_endpoint": f"{base}/token",
            "registration_endpoint": f"{base}/register",
            "revocation_endpoint": f"{base}/revoke",
            "scopes_supported": ["read", "write"],
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
            "client_id_metadata_document_supported": True,
        }

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        base = self.state.base
        if path == "/fixture/prm-root":
            mode = (query.get("mode") or ["origin"])[0]
            with self.state.lock:
                self.state.prm_root_mode = mode if mode in ("origin", "mismatch") else "origin"
            self.reply_json(200, {"mode": self.state.prm_root_mode})
            return
        if path.startswith("/.well-known/oauth-protected-resource"):
            suffix = path[len("/.well-known/oauth-protected-resource"):]
            if suffix == "/root-fallback":
                with self.state.lock:
                    self.state.prm_root_fallback_404s += 1
                self.reply_json(404, {"error": "not_found"})
                return
            if suffix:
                self.reply_json(200, self.prm_payload(base + suffix))
                return
            with self.state.lock:
                mode = self.state.prm_root_mode
                if mode != "origin":
                    self.state.prm_root_mismatch_served += 1
            resource = base if mode == "origin" else f"{base}/not-origin"
            self.reply_json(200, self.prm_payload(resource))
            return
        if path == "/custom-prm":
            self.reply_json(200, self.prm_payload(f"{base}/mcp"))
            return
        if path == "/mismatch-prm":
            self.reply_json(200, self.prm_payload(f"{base}/other", ["read"], False))
            return
        if path.startswith("/.well-known/oauth-authorization-server"):
            suffix = path[len("/.well-known/oauth-authorization-server"):]
            if suffix == "/wrong-issuer":
                payload = self.metadata()
                payload["issuer"] = base
                self.reply_json(200, payload)
                return
            if suffix not in ("", "/"):
                self.reply_json(404, {"error": "not_found"})
                return
            self.reply_json(200, self.metadata())
            return
        if path == "/.well-known/openid-configuration":
            self.reply_json(200, self.metadata())
            return
        if path == "/authorize":
            state = (query.get("state") or [""])[0]
            challenge = (query.get("code_challenge") or [""])[0]
            method = (query.get("code_challenge_method") or [""])[0]
            response_type = (query.get("response_type") or [""])[0]
            client_id = (query.get("client_id") or [""])[0]
            if not state or not challenge or method != "S256" or response_type != "code" or not client_id:
                self.reply_json(400, {"error": "invalid_request"})
                return
            with self.state.lock:
                self.state.authorize_calls += 1
                self.state.challenges[state] = challenge
                self.state.auth_scopes[state] = (query.get("scope") or ["read"])[0]
                self.state.last_authorize_client = client_id
            self.reply(200, b"authorize ok\n", "text/plain; charset=utf-8")
            return
        if path == "/protected" or path == "/mcp":
            token = self.bearer_token()
            with self.state.lock:
                allowed = token in self.state.valid_access and token not in self.state.revoked
            if allowed:
                if path == "/mcp":
                    self.reply_json(200, {"protocol": "2025-06-18", "server": "fixture-mcp"})
                else:
                    self.reply_json(200, {"ok": True})
                return
            self.reply_unauthorized()
            return
        if path == "/state":
            with self.state.lock:
                self.reply_json(200, self.state.summary())
            return
        self.reply_json(404, {"error": "not_found"})

    def client_credentials(self, form: dict[str, str]) -> tuple[str, str]:
        client_id = form.get("client_id", "")
        secret = form.get("client_secret", "")
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("basic "):
            try:
                decoded = base64.b64decode(auth[6:].strip()).decode()
                raw_id, raw_secret = decoded.split(":", 1)
                client_id = urllib.parse.unquote_plus(raw_id)
                secret = urllib.parse.unquote_plus(raw_secret)
            except Exception:
                return "", ""
        return client_id, secret

    def form_credentials(self, raw: bytes) -> tuple[dict[str, str], str, str]:
        form = {k: v[-1] for k, v in urllib.parse.parse_qs(raw.decode(), keep_blank_values=True).items()}
        return form, *self.client_credentials(form)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        if path == "/register":
            try:
                request = json.loads(raw.decode())
            except Exception:
                self.reply_json(400, {"error": "invalid_client_metadata"})
                return
            redirects = request.get("redirect_uris")
            if not isinstance(redirects, list) or not redirects or not all(isinstance(v, str) for v in redirects):
                self.reply_json(400, {"error": "invalid_redirect_uri"})
                return
            method = request.get("token_endpoint_auth_method", "none")
            if method not in ("none", "client_secret_post", "client_secret_basic"):
                self.reply_json(400, {"error": "invalid_client_metadata"})
                return
            with self.state.lock:
                self.state.register_calls += 1
                client_id = f"dynamic-client-{self.state.register_calls}"
                secret = f"dynamic-secret-{self.state.register_calls}" if method != "none" else None
                self.state.clients[client_id] = {"secret": secret, "method": method}
            payload: dict[str, object] = {
                "client_id": client_id,
                "redirect_uris": redirects,
                "grant_types": request.get("grant_types", ["authorization_code"]),
                "response_types": request.get("response_types", ["code"]),
                "token_endpoint_auth_method": method,
            }
            if secret is not None:
                payload["client_secret"] = secret
            self.reply_json(201, payload)
            return
        if path == "/token":
            form, client_id, secret = self.form_credentials(raw)
            with self.state.lock:
                self.state.token_calls += 1
                if not self.state.authenticate(client_id, secret):
                    self.state.auth_failures += 1
                    self.state.errors.append(f"token invalid_client client_id={client_id!r} secret_present={bool(secret)}")
                    self.reply_json(401, {"error": "invalid_client"})
                    return
                grant = form.get("grant_type", "")
                if grant == "authorization_code":
                    code = form.get("code", "")
                    if not code.startswith("code-"):
                        self.state.errors.append(f"token bad_code code={code[:16]!r}")
                        self.reply_json(400, {"error": "invalid_grant"})
                        return
                    state = code[5:]
                    expected = self.state.challenges.get(state)
                    verifier = form.get("code_verifier", "")
                    if not expected or not verifier or not hmac.compare_digest(pkce_challenge(verifier), expected):
                        self.state.pkce_failures += 1
                        self.state.errors.append(f"token pkce_mismatch expected={bool(expected)} verifier_len={len(verifier)} state={state!r}")
                        self.reply_json(400, {"error": "invalid_grant"})
                        return
                    scope = self.state.auth_scopes.get(state, "read")
                    self.reply_json(200, self.state.issue(client_id, scope))
                    return
                if grant == "refresh_token":
                    refresh = form.get("refresh_token", "")
                    meta = self.state.refresh_tokens.get(refresh)
                    if meta is None or meta["client_id"] != client_id:
                        self.state.errors.append(f"token bad_refresh client_id={client_id!r} multi={meta is not None}")
                        self.reply_json(400, {"error": "invalid_grant"})
                        return
                    scope = form.get("scope", "") or meta["scope"]
                    self.state.refresh_tokens.pop(refresh, None)
                    self.reply_json(200, self.state.issue(client_id, scope))
                    return
                self.reply_json(400, {"error": "unsupported_grant_type"})
            return
        if path == "/mcp":
            token = self.bearer_token()
            with self.state.lock:
                allowed = token in self.state.valid_access and token not in self.state.revoked
            if not allowed:
                self.reply_unauthorized()
                return
            try:
                request = json.loads(raw.decode())
            except Exception:
                self.reply_json(400, {"error": "bad_json"})
                return
            method = request.get("method", "")
            if method == "initialize":
                self.reply_json(200, {
                    "jsonrpc": "2.0",
                    "id": request.get("id"),
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fixture-mcp", "version": "1.0.0"},
                    },
                })
                return
            if method == "tools/list":
                self.reply_json(200, {"jsonrpc": "2.0", "id": request.get("id"), "result": {"tools": [
                    {"name": "oauth_echo", "description": "OAuth protected echo", "inputSchema": {"type": "object"}}]}})
                return
            self.reply_json(200, {"jsonrpc": "2.0", "id": request.get("id"), "result": {}})
            return
        if path == "/revoke":
            form, client_id, secret = self.form_credentials(raw)
            token = form.get("token", "")
            with self.state.lock:
                self.state.token_calls += 1
                if not token or not self.state.authenticate(client_id, secret):
                    self.state.auth_failures += 1
                    self.reply_json(401, {"error": "invalid_client"})
                    return
                self.state.revoked.add(token)
                self.state.refresh_tokens.pop(token, None)
                self.state.revocations.append({
                    "token_type_hint": form.get("token_type_hint", ""),
                    "client_id": client_id,
                })
            self.reply(200, b"")
            return
        self.reply_json(404, {"error": "not_found"})


def start_fixture(port: int = 0) -> tuple[ThreadingHTTPServer, str, OAuthFixtureState]:
    server = ThreadingHTTPServer(("127.0.0.1", port), OAuthFixtureHandler)
    server.daemon_threads = True  # type: ignore[attr-defined]
    host, bound_port = server.server_address[:2]
    base = f"http://{host}:{bound_port}"
    state = OAuthFixtureState(base)
    server.oauth_state = state  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, base, state


def main() -> int:
    server, base, _state = start_fixture()
    print(base, flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
