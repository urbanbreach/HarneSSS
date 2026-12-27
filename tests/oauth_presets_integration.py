#!/usr/bin/env python3
"""Built-in OAuth provider preset flows with loopback fixture endpoints."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from harness_support import pkce_challenge, running_http_server

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
ANTHROPIC_CLIENT = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
KIMI_CLIENT = "17e5f671-d194-4dfb-9706-5516cb48c098"
XAI_CLIENT = "b1a00492-073a-47ea-816f-4c329264a828"
META_CLIENT = "1031625952748946"
COPILOT_CLIENT = "Iv1.b507a08c87ecfe98"
RADIUS_CLIENT = "radius-test-client"


def token_payload(access: str, refresh: str | None = None, expires_in: int = 3600) -> dict:
    payload: dict[str, object] = {"access_token": access, "token_type": "Bearer", "expires_in": expires_in}
    if refresh is not None:
        payload["refresh_token"] = refresh
    return payload


class PresetHandler(BaseHTTPRequestHandler):
    base = ""
    calls: list[tuple[str, dict, dict]] = []
    refresh_counts: dict[str, int] = {}
    exchange_counts = 0
    mint_counts = 0

    def log_message(self, *_args) -> None:
        return

    def reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def record(self, body: dict) -> None:
        PresetHandler.calls.append((self.path, dict(self.headers), body))

    def read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        ctype = self.headers.get("Content-Type", "")
        if ctype.startswith("application/json"):
            text = raw.decode() if raw else "{}"
            return json.loads(text)
        return urllib.parse.parse_qs(raw.decode(), keep_blank_values=True)

    def do_GET(self) -> None:
        if self.path == "/google/userinfo":
            auth = self.headers.get("Authorization", "")
            if auth == "Bearer access-google-1":
                self.reply(200, {"email": "google.user@example.com"})
            else:
                self.reply(401, {"error": "invalid_token"})
            return
        if self.path == "/copilot/exchange":
            PresetHandler.exchange_counts += 1
            if self.headers.get("Authorization") != "Bearer gh-token-1":
                self.reply(401, {"error": "bad_token"})
                return
            self.reply(200, {
                "token": f"copilot-token-{PresetHandler.exchange_counts}",
                "expires_at": int(time.time()) + 7200,
            })
            return
        self.reply(404, {"error": "not_found"})

    def do_POST(self) -> None:
        body = self.read_body()
        self.record(body)
        path = self.path
        if path == "/anthropic/token":
            grant = body.get("grant_type", "")
            if grant == "authorization_code":
                if body.get("client_id") != ANTHROPIC_CLIENT:
                    self.reply(400, {"error": "invalid_client"})
                    return
                if body.get("state") != body.get("code_verifier") or not body.get("code_verifier"):
                    self.reply(400, {"error": "invalid_state"})
                    return
                self.reply(200, token_payload("access-anth-1", "refresh-anth-1"))
                return
            if grant == "refresh_token":
                if body.get("client_id") != ANTHROPIC_CLIENT or body.get("refresh_token") != "refresh-anth-1":
                    self.reply(400, {"error": "invalid_grant"})
                    return
                self.reply(200, token_payload("access-anth-2", "refresh-anth-2"))
                return
            self.reply(400, {"error": "unsupported_grant_type"})
            return
        if path in ("/kimi/api/oauth/device_authorization", "/xai/device", "/meta/device", "/copilot/device", "/radius/device"):
            client = body.get("client_id", [""])[0]
            expected = {
                "/kimi/api/oauth/device_authorization": KIMI_CLIENT,
                "/xai/device": XAI_CLIENT,
                "/meta/device": META_CLIENT,
                "/copilot/device": COPILOT_CLIENT,
                "/radius/device": RADIUS_CLIENT,
            }[path]
            if client != expected:
                self.reply(400, {"error": "invalid_client"})
                return
            if path == "/xai/device" and body.get("referrer", [""])[0] != "harness":
                self.reply(400, {"error": "invalid_referrer"})
                return
            self.reply(200, {
                "device_code": "device-1",
                "user_code": "ABCD-EFGH",
                "verification_uri": f"{self.base}/verify",
                "interval": 0,
                "expires_in": 60,
            })
            return
        if path == "/kimi/api/oauth/token":
            grant = body.get("grant_type", [""])[0]
            if grant == "urn:ietf:params:oauth:grant-type:device_code":
                if body.get("client_id", [""])[0] != KIMI_CLIENT:
                    self.reply(400, {"error": "invalid_client"})
                    return
                self.reply(200, token_payload("access-kimi-1", "refresh-kimi-1"))
                return
            if grant == "refresh_token":
                if body.get("client_id", [""])[0] != KIMI_CLIENT or body.get("refresh_token", [""])[0] != "refresh-kimi-1":
                    self.reply(400, {"error": "invalid_grant"})
                    return
                self.reply(200, token_payload("access-kimi-2", "refresh-kimi-2"))
                return
            self.reply(400, {"error": "unsupported_grant_type"})
            return
        if path == "/xai/token":
            grant = body.get("grant_type", [""])[0]
            if grant == "urn:ietf:params:oauth:grant-type:device_code":
                self.reply(200, token_payload("access-xai-1", "refresh-xai-1"))
                return
            if grant == "refresh_token":
                self.reply(200, token_payload("access-xai-2", "refresh-xai-2"))
                return
            self.reply(400, {"error": "unsupported_grant_type"})
            return
        if path == "/radius/token":
            grant = body.get("grant_type", [""])[0]
            if grant == "urn:ietf:params:oauth:grant-type:device_code":
                if body.get("client_id", [""])[0] != RADIUS_CLIENT:
                    self.reply(400, {"error": "invalid_client"})
                    return
                self.reply(200, token_payload("access-radius-1", "refresh-radius-1"))
                return
            if grant == "refresh_token":
                self.reply(200, token_payload("access-radius-2", "refresh-radius-2"))
                return
            self.reply(400, {"error": "unsupported_grant_type"})
            return
        if path == "/meta/token":
            if body.get("client_id", [""])[0] != META_CLIENT:
                self.reply(400, {"error": "invalid_client"})
                return
            self.reply(200, {"access_token": "meta-identity-1", "token_type": "Bearer", "expires_in": 3600})
            return
        if path == "/meta/mint":
            PresetHandler.mint_counts += 1
            if self.headers.get("Authorization") != "Bearer meta-identity-1":
                self.reply(401, {"error": "bad_identity"})
                return
            self.reply(200, {"api_key": f"meta-key-{PresetHandler.mint_counts}"})
            return
        if path == "/copilot/token":
            if body.get("client_id", [""])[0] != COPILOT_CLIENT:
                self.reply(400, {"error": "invalid_client"})
                return
            self.reply(200, {"access_token": "gh-token-1", "token_type": "Bearer", "scope": "read:user"})
            return
        if path == "/or/token":
            if body.get("code_challenge_method") != "S256" or not body.get("code_verifier"):
                self.reply(400, {"error": "invalid_request"})
                return
            self.reply(200, {"key": "or-key-1"})
            return
        if path == "/google/token":
            grant = body.get("grant_type", [""])[0]
            if body.get("client_id", [""])[0] != "google-client-1" or body.get("client_secret", [""])[0] != "google-secret-1":
                self.reply(400, {"error": "invalid_client"})
                return
            if grant == "authorization_code":
                self.reply(200, token_payload("access-google-1", "refresh-google-1"))
                return
            if grant == "refresh_token":
                self.reply(200, token_payload("access-google-2", "refresh-google-2"))
                return
            self.reply(400, {"error": "unsupported_grant_type"})
            return
        self.reply(404, {"error": "not_found"})


def run_auth(base_env: dict[str, str], ws: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(BIN), "auth", *args], cwd=ws, env=base_env, input=stdin,
                          capture_output=True, text=True, timeout=45)


def pkce_login(base_env: dict[str, str], ws: Path, provider: str, *flags: str,
               expect_client: str | None = None) -> tuple[subprocess.CompletedProcess[str], dict[str, list[str]]]:
    proc = subprocess.Popen(
        [str(BIN), "auth", "oauth", "login", provider, *flags, "--json"],
        cwd=ws, env=base_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    open_line = proc.stderr.readline()
    prompt_line = proc.stderr.readline()
    assert open_line.startswith("Open "), (provider, open_line, prompt_line)
    assert "Paste the redirect URL" in prompt_line, (provider, open_line, prompt_line)
    auth_url = open_line[len("Open "):].strip()
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_url).query)
    if expect_client is not None:
        assert query.get("client_id") == [expect_client], (provider, query)
    callback = "http://127.0.0.1/callback"
    if provider == "openrouter":
        assert "callback_url" in query and "client_id" not in query
        pasted = f"{base_env['OPENROUTER_OAUTH_CALLBACK']}?code=or-code-1"
    else:
        state = query["state"][0]
        pasted = f"{callback}?code=code-{provider}&state={state}"
    proc.stdin.write(pasted + "\n")
    proc.stdin.close()
    stdout = proc.stdout.read()
    stderr_rest = proc.stderr.read()
    rc = proc.wait(timeout=30)
    result = subprocess.CompletedProcess(proc.args, rc, stdout, open_line + prompt_line + stderr_rest)
    return result, query


def main() -> int:
    handler = PresetHandler
    with running_http_server(handler) as server:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        handler.base = base
        with tempfile.TemporaryDirectory(prefix="harness-oauth-presets-") as temporary:
            root = Path(temporary)
            ws = root / "ws"
            ws.mkdir()
            env = os.environ.copy()
            for key, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
                             ("XDG_STATE_HOME", "state"), ("XDG_DATA_HOME", "data")):
                env[key] = str(root / sub)
                (root / sub).mkdir()
            for key in list(env):
                if key.startswith("HARNESS_") or key.endswith("_API_KEY") or key.endswith("_TOKEN"):
                    env.pop(key, None)
            env.update({
                "ANTHROPIC_OAUTH_AUTHORIZE_URL": base + "/anthropic/authorize",
                "ANTHROPIC_OAUTH_TOKEN_URL": base + "/anthropic/token",
                "KIMI_CODE_OAUTH_HOST": base + "/kimi",
                "XAI_OAUTH_DEVICE_URL": base + "/xai/device",
                "XAI_OAUTH_TOKEN_URL": base + "/xai/token",
                "META_OAUTH_DEVICE_URL": base + "/meta/device",
                "META_OAUTH_TOKEN_URL": base + "/meta/token",
                "META_OAUTH_MINT_URL": base + "/meta/mint",
                "GITHUB_COPILOT_DEVICE_URL": base + "/copilot/device",
                "GITHUB_COPILOT_TOKEN_URL": base + "/copilot/token",
                "HARNESS_GITHUB_COPILOT_EXCHANGE_URL": base + "/copilot/exchange",
                "RADIUS_OAUTH_CLIENT_ID": RADIUS_CLIENT,
                "RADIUS_OAUTH_DEVICE_URL": base + "/radius/device",
                "RADIUS_OAUTH_TOKEN_URL": base + "/radius/token",
                "OPENROUTER_OAUTH_AUTHORIZE_URL": base + "/or/authorize",
                "OPENROUTER_OAUTH_TOKEN_URL": base + "/or/token",
                "OPENROUTER_OAUTH_CALLBACK": base + "/or/callback",
                "GOOGLE_AI_ULTRA_CLIENT_ID": "google-client-1",
                "GOOGLE_AI_ULTRA_CLIENT_SECRET": "google-secret-1",
                "GOOGLE_AI_ULTRA_OAUTH_AUTHORIZE_URL": base + "/google/authorize",
                "GOOGLE_AI_ULTRA_OAUTH_TOKEN_URL": base + "/google/token",
                "GOOGLE_AI_ULTRA_OAUTH_USERINFO_URL": base + "/google/userinfo",
                "GOOGLE_AI_ULTRA_OAUTH_REVOKE_URL": base + "/google/revoke",
            })
            auth_path = root / "config" / "harness" / "auth.json"

            # Anthropic: JSON token exchange and refresh, state equals verifier.
            login, query = pkce_login(env, ws, "anthropic", "--json", expect_client=ANTHROPIC_CLIENT)
            assert login.returncode == 0, (login.stdout, login.stderr)
            assert query.get("code") == ["true"] and query["scope"][0].startswith("org:create_api_key")
            assert "access-anth-1" not in login.stdout and "access-anth-1" not in login.stderr
            anth_call = [body for path, _h, body in handler.calls if path == "/anthropic/token" and body.get("grant_type") == "authorization_code"]
            assert anth_call and anth_call[-1]["state"] == anth_call[-1]["code_verifier"]
            assert pkce_challenge(anth_call[-1]["code_verifier"]) == query["code_challenge"][0]
            refreshed = run_auth(env, ws, "oauth", "refresh", "anthropic", "--json")
            assert refreshed.returncode == 0, refreshed.stderr
            assert json.loads(refreshed.stdout)["ok"] is True
            auth = json.loads(auth_path.read_text())
            assert auth["providers"]["anthropic"]["accounts"][0]["access_token"] == "access-anth-2"

            # Kimi device flow: preset defaults to device without --device.
            login = run_auth(env, ws, "oauth", "login", "kimi-coding", "--json")
            assert login.returncode == 0, (login.stdout, login.stderr)
            assert "access-kimi-1" not in login.stdout and "access-kimi-1" not in login.stderr
            assert "Open " in login.stderr and "ABCD-EFGH" in login.stderr
            assert json.loads(login.stdout)["flow"] == "device"
            refreshed = run_auth(env, ws, "oauth", "refresh", "kimi-coding", "--json")
            assert refreshed.returncode == 0, refreshed.stderr
            auth = json.loads(auth_path.read_text())
            assert auth["providers"]["kimi-coding"]["accounts"][0]["access_token"] == "access-kimi-2"

            # xAI device flow sends referrer and refreshes with form data.
            login = run_auth(env, ws, "oauth", "login", "xai", "--json")
            assert login.returncode == 0, (login.stdout, login.stderr)
            assert "access-xai-1" not in login.stdout
            refreshed = run_auth(env, ws, "oauth", "refresh", "xai", "--json")
            assert refreshed.returncode == 0, refreshed.stderr
            auth = json.loads(auth_path.read_text())
            assert auth["providers"]["xai"]["accounts"][0]["access_token"] == "access-xai-2"

            # Meta device identity token is minted into an API key and re-minted on refresh.
            login = run_auth(env, ws, "oauth", "login", "meta", "--json")
            assert login.returncode == 0, (login.stdout, login.stderr)
            assert "meta-identity-1" not in login.stdout and "meta-key-1" not in login.stdout
            auth = json.loads(auth_path.read_text())
            meta_account = auth["providers"]["meta"]["accounts"][0]
            assert meta_account["access_token"] == "meta-key-1" and meta_account["refresh_token"] == "meta-identity-1"
            refreshed = run_auth(env, ws, "oauth", "refresh", "meta", "--json")
            assert refreshed.returncode == 0, refreshed.stderr
            auth = json.loads(auth_path.read_text())
            assert auth["providers"]["meta"]["accounts"][0]["access_token"] == "meta-key-2"

            # GitHub Copilot device flow exchanges the GitHub token for a Copilot token.
            login = run_auth(env, ws, "oauth", "login", "github-copilot", "--json")
            assert login.returncode == 0, (login.stdout, login.stderr)
            assert "gh-token-1" not in login.stdout and "copilot-token-1" not in login.stdout
            auth = json.loads(auth_path.read_text())
            copilot_account = auth["providers"]["github-copilot"]["accounts"][0]
            assert copilot_account["access_token"] == "copilot-token-1" and copilot_account["refresh_token"] == "gh-token-1"
            assert copilot_account["token_endpoint"] == base + "/copilot/exchange"
            refreshed = run_auth(env, ws, "oauth", "refresh", "github-copilot", "--json")
            assert refreshed.returncode == 0, refreshed.stderr
            auth = json.loads(auth_path.read_text())
            assert auth["providers"]["github-copilot"]["accounts"][0]["access_token"] == "copilot-token-2"

            # Radius device flow requires configured client id.
            missing_radius = {k: v for k, v in env.items() if k != "RADIUS_OAUTH_CLIENT_ID"}
            missing = run_auth(missing_radius, ws, "oauth", "login", "radius", "--json")
            assert missing.returncode == 2 and "RADIUS_OAUTH_CLIENT_ID" in missing.stderr, missing
            login = run_auth(env, ws, "oauth", "login", "radius", "--json")
            assert login.returncode == 0, (login.stdout, login.stderr)
            refreshed = run_auth(env, ws, "oauth", "refresh", "radius", "--json")
            assert refreshed.returncode == 0, refreshed.stderr
            auth = json.loads(auth_path.read_text())
            assert auth["providers"]["radius"]["accounts"][0]["access_token"] == "access-radius-2"

            # OpenRouter key exchange returns a non-expiring API key.
            login, query = pkce_login(env, ws, "openrouter", "--json")
            assert login.returncode == 0, (login.stdout, login.stderr)
            assert json.loads(login.stdout)["ok"] is True
            auth = json.loads(auth_path.read_text())
            or_account = auth["providers"]["openrouter"]["accounts"][0]
            assert or_account["access_token"] == "or-key-1" and or_account["refresh_token"] == "" and or_account["expires_at"] == 0
            refreshed = run_auth(env, ws, "oauth", "refresh", "openrouter", "--json")
            assert refreshed.returncode == 0, refreshed.stderr

            # Google AI Ultra requires configured client credentials.
            missing_env = {k: v for k, v in env.items() if k not in ("GOOGLE_AI_ULTRA_CLIENT_ID", "GOOGLE_AI_ULTRA_CLIENT_SECRET")}
            missing = run_auth(missing_env, ws, "oauth", "login", "google-ai-ultra", "--json")
            assert missing.returncode == 2 and "GOOGLE_AI_ULTRA_CLIENT_ID" in missing.stderr, missing
            login, query = pkce_login(env, ws, "google-ai-ultra", "--json", expect_client="google-client-1")
            assert login.returncode == 0, (login.stdout, login.stderr)
            google_call = [body for path, _h, body in handler.calls if path == "/google/token" and body.get("grant_type") == ["authorization_code"]]
            assert google_call and google_call[-1]["client_secret"] == ["google-secret-1"]
            auth = json.loads(auth_path.read_text())
            google_account = auth["providers"]["google-ai-ultra"]["accounts"][0]
            assert google_account["id"] == "google.user@example.com" and google_account["access_token"] == "access-google-1"
            refreshed = run_auth(env, ws, "oauth", "refresh", "google-ai-ultra", "--json")
            assert refreshed.returncode == 0, refreshed.stderr

            assert (auth_path.stat().st_mode & 0o777) == 0o600
            assert "gh-token-1" not in "".join(path.read_text() for path in root.glob("state/**/*") if path.is_file())
    print("ok: oauth preset integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
