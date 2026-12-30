#!/usr/bin/env python3
"""OAuth device/PKCE login, refresh, revocation, and multi-account checks."""
from __future__ import annotations

import base64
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


def jwt_with_claims(claims: dict) -> str:
    def enc(value: dict) -> str:
        raw = json.dumps(value, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return f"{enc({'alg': 'none', 'typ': 'JWT'})}.{enc(claims)}.sig"


def token_payload(access: str, *, refresh: str | None = None, expires_in: int = 3600,
                  scope: str | None = None) -> dict:
    payload: dict[str, object] = {"access_token": access}
    if refresh is not None:
        payload["refresh_token"] = refresh
    payload["token_type"] = "Bearer"
    payload["expires_in"] = expires_in
    if scope is not None:
        payload["scope"] = scope
    return payload


class OAuthHandler(BaseHTTPRequestHandler):
    base = ""
    forms: list[dict[str, list[str]]] = []
    revocations: list[dict[str, list[str]]] = []
    token_calls: list[dict[str, list[str]]] = []
    refresh_calls = 0
    device_polls = 0
    exchange_calls = 0
    userinfo_calls = 0
    workload_calls: list[dict[str, list[str]]] = []
    refresh_delay = 0.0

    def log_message(self, *_args) -> None:
        return

    def reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/.well-known/oauth-authorization-server":
            self.reply(200, {
                "issuer": self.base,
                "authorization_endpoint": f"{self.base}/authorize",
                "token_endpoint": f"{self.base}/token",
                "device_authorization_endpoint": f"{self.base}/device",
                "revocation_endpoint": f"{self.base}/revoke",
            })
            return
        if self.path == "/oauth/userinfo":
            OAuthHandler.userinfo_calls += 1
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer access-"):
                self.reply(200, {
                    "sub": "user-sub-1",
                    "email": "stencil.user@example.com",
                    "preferred_username": "stencil-user",
                })
            else:
                self.reply(401, {"error": "invalid_token"})
            return
        self.reply(404, {"error": "not_found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode(),
                                     keep_blank_values=True)
        path = self.path[6:] if self.path.startswith("/oauth/") else self.path
        if path == "/device":
            OAuthHandler.forms.append(form)
            self.reply(200, {
                "device_code": "dev-code-1",
                "user_code": "ABCD-EFGH",
                "verification_uri": f"{self.base}/verify",
                "interval": 0,
                "expires_in": 60,
            })
            return
        if path == "/token":
            OAuthHandler.forms.append(form)
            OAuthHandler.token_calls.append(form)
            grant = form.get("grant_type", [""])[0]
            if grant == "authorization_code":
                code = form.get("code", [""])[0]
                payload = token_payload(
                    f"access-{code}",
                    refresh="refresh-revoked" if "revoked" in code else f"refresh-{code}",
                    expires_in=0 if "expired" in code or "revoked" in code else 3600,
                    scope=form.get("scope", ["granted-scope"])[0] if form.get("scope") else "granted-scope",
                )
                if code == "subscription-code":
                    payload["access_token"] = jwt_with_claims(
                        {"https://api.openai.com/auth": {"chatgpt_account_id": "acct-subscription-1"}})
                    payload["id_token"] = jwt_with_claims({"email": "subscription.user@example.com"})
                    payload["refresh_token"] = "refresh-subscription"
                    payload["scope"] = "openid profile email offline_access"
                self.reply(200, payload)
                return
            if grant == "refresh_token":
                OAuthHandler.refresh_calls += 1
                if OAuthHandler.refresh_delay > 0:
                    time.sleep(OAuthHandler.refresh_delay)
                refresh = form.get("refresh_token", [""])[0]
                if refresh == "refresh-revoked":
                    self.reply(400, {"error": "invalid_grant"})
                    return
                if refresh == "refresh-subscription":
                    self.reply(200, token_payload(
                        jwt_with_claims({"https://api.openai.com/auth": {"chatgpt_account_id": "acct-subscription-1"},
                                         "nonce": OAuthHandler.refresh_calls}),
                        refresh="refresh-subscription-2"))
                    return
                self.reply(200, token_payload(f"access-refreshed-{OAuthHandler.refresh_calls}", refresh=refresh))
                return
            if grant == "urn:ietf:params:oauth:grant-type:token-exchange":
                OAuthHandler.exchange_calls += 1
                OAuthHandler.workload_calls.append(form)
                subject = form.get("subject_token", [""])[0]
                if not subject.startswith("id-token-"):
                    self.reply(400, {"error": "invalid_grant"})
                    return
                self.reply(200, token_payload(
                    f"access-workload-{OAuthHandler.exchange_calls}", expires_in=0, scope="workload-scope"))
                return
            if grant == "urn:ietf:params:oauth:grant-type:device_code":
                OAuthHandler.device_polls += 1
                if OAuthHandler.device_polls == 1:
                    self.reply(400, {"error": "authorization_pending"})
                    return
                self.reply(200, token_payload(
                    "access-device-1", refresh="refresh-device-1", scope="device-scope"))
                return
            self.reply(400, {"error": "unsupported_grant_type"})
            return
        if path == "/revoke":
            OAuthHandler.revocations.append(form)
            token = form.get("token", [""])[0]
            self.reply(400 if "revoked" in token else 200, {})
            return
        self.reply(404, {"error": "not_found"})


def run_auth(args: list[str], ws: Path, env: dict[str, str],
             stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(BIN), "auth", *args], cwd=ws, env=env,
                          input=stdin,
                          capture_output=True, text=True, timeout=45)


def main() -> int:
    handler = OAuthHandler
    with running_http_server(handler) as server:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        handler.base = base
        with tempfile.TemporaryDirectory(prefix="harness-oauth-") as temporary:
            root = Path(temporary)
            ws = root / "ws"
            ws.mkdir()
            env = os.environ.copy()
            for key, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
                             ("XDG_STATE_HOME", "state"), ("XDG_DATA_HOME", "data")):
                env[key] = str(root / sub)
                (root / sub).mkdir()
            for key in list(env):
                if key.startswith("HARNESS_") or key.endswith("_API_KEY"):
                    env.pop(key, None)
            config_home = root / "config" / "harness"
            config_home.mkdir(parents=True, exist_ok=True)
            config_path = config_home / "config.json"
            config_path.write_text(json.dumps({"provider": "deepseek", "model": "deepseek-chat"}))
            config_path.chmod(0o600)
            auth_path = config_home / "auth.json"
            header_path = config_home / "providers" / "deepseek.header"

            def code_login(account: str, code: str, issuer: str | None = None,
                           redirect_uri: str = "http://127.0.0.1/callback") -> subprocess.CompletedProcess[str]:
                proc = subprocess.Popen(
                    [str(BIN), "auth", "oauth", "login", "deepseek",
                     "--issuer", base if issuer is None else issuer,
                     "--client-id", "client-1", "--scope", "read write",
                     "--redirect-uri", redirect_uri, "--account", account, "--json"],
                    cwd=ws, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True,
                )
                assert proc.stderr is not None and proc.stdin is not None and proc.stdout is not None
                open_line = proc.stderr.readline()
                prompt_line = proc.stderr.readline()
                assert open_line.startswith("Open "), (open_line, prompt_line)
                assert "Paste the redirect URL" in prompt_line, (open_line, prompt_line)
                auth_url = open_line[len("Open "):].strip()
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_url).query)
                assert urllib.parse.urlsplit(auth_url).path == "/authorize", auth_url
                assert query["response_type"] == ["code"] and query["client_id"] == ["client-1"]
                assert query["redirect_uri"] == [redirect_uri] and query["scope"] == ["read write"]
                assert query["code_challenge_method"] == ["S256"] and len(query["code_challenge"][0]) == 43
                state = query["state"][0]
                proc.stdin.write(f"{redirect_uri}?code={code}&state={state}\n")
                proc.stdin.close()
                stdout = proc.stdout.read()
                stderr_rest = proc.stderr.read()
                rc = proc.wait(timeout=30)
                # The token exchange verifier must match the authorize challenge.
                code_calls = [f for f in OAuthHandler.token_calls if f.get("code") == [code]]
                assert code_calls, OAuthHandler.token_calls
                verifier = code_calls[-1].get("code_verifier", [""])[0]
                assert len(verifier) >= 43 and pkce_challenge(verifier) == query["code_challenge"][0]
                assert code_calls[-1].get("redirect_uri") == [redirect_uri]
                return subprocess.CompletedProcess(proc.args, rc, stdout, open_line + prompt_line + stderr_rest)

            def check_auth() -> subprocess.CompletedProcess[str]:
                checked = run_auth(["check"], ws, env)
                assert checked.returncode == 0, checked.stderr
                return checked

            def deepseek_row() -> dict:
                accounts = run_auth(["accounts", "--json"], ws, env)
                return [p for p in json.loads(accounts.stdout)["providers"] if p["provider"] == "deepseek"][0]

            def deepseek_oauth(action: str, *args: str) -> subprocess.CompletedProcess[str]:
                return run_auth(["oauth", action, "deepseek", *args], ws, env)

            def workload_login(token_path: Path, account: str) -> subprocess.CompletedProcess[str]:
                return deepseek_oauth("login", "--workload", "--token-file", str(token_path),
                                      "--audience", "aud-1", "--token-url", base + "/token",
                                      "--account", account, "--json")

            # Server metadata discovers the loopback endpoints; PKCE round-trip stores auth.json.
            login = code_login("acct-a", "code-a", issuer=base + "/")
            assert login.returncode == 0, (login.stdout, login.stderr)
            assert "access-code-a" not in login.stdout and "access-code-a" not in login.stderr
            assert "refresh-code-a" not in login.stdout and "refresh-code-a" not in login.stderr
            summary = json.loads(login.stdout)
            assert summary["ok"] and summary["provider"] == "deepseek" and summary["account"] == "acct-a"
            assert auth_path.exists() and (auth_path.stat().st_mode & 0o777) == 0o600
            assert "access-code-a" in auth_path.read_text()

            checked = check_auth()
            assert checked.stdout.strip() == "ok provider=openai model=deepseek-chat", checked.stdout
            assert header_path.read_text() == "Authorization: Bearer access-code-a\n"
            assert (header_path.stat().st_mode & 0o777) == 0o600
            for extra, expected in (
                ({}, "access-code-a"),
                ({"DEEPSEEK_API_KEY": "env-key"}, "access-code-a"),
                ({"HARNESS_RUNTIME_API_KEY": "runtime-key"}, "runtime-key"),
            ):
                env.update(extra)
                printed = run_auth(["print-api-key"], ws, env)
                assert printed.returncode == 0 and printed.stdout.strip() == expected, printed.stdout
            env.pop("HARNESS_RUNTIME_API_KEY", None)
            env.pop("DEEPSEEK_API_KEY", None)

            # Device flow: pending once, then token; active account switches.
            device = deepseek_oauth("login", "--device", "--client-id", "client-1",
                                    "--issuer", base, "--account", "acct-b", "--json")
            assert device.returncode == 0, (device.stdout, device.stderr)
            assert handler.device_polls == 2
            assert "ABCD-EFGH" in device.stderr and "/verify" in device.stderr
            accounts = run_auth(["accounts", "--json"], ws, env)
            assert accounts.returncode == 0, accounts.stderr
            deepseek = [p for p in json.loads(accounts.stdout)["providers"] if p["provider"] == "deepseek"][0]
            assert deepseek["active"] == "acct-b"
            assert [a["id"] for a in deepseek["accounts"]] == ["acct-a", "acct-b"]
            assert "access-" not in accounts.stdout and "refresh-" not in accounts.stdout
            checked = run_auth(["check"], ws, env)
            assert checked.returncode == 0 and header_path.read_text() == "Authorization: Bearer access-device-1\n"

            used = deepseek_oauth("use", "acct-a")
            assert used.returncode == 0, used.stderr
            checked = run_auth(["check"], ws, env)
            assert checked.returncode == 0 and header_path.read_text() == "Authorization: Bearer access-code-a\n"
            removed = deepseek_oauth("remove", "acct-b")
            assert removed.returncode == 0, removed.stderr
            deepseek = deepseek_row()
            assert [a["id"] for a in deepseek["accounts"]] == ["acct-a"]

            # Expired token refreshes automatically under the auth lock; concurrent
            # checks share one refresh call.
            expired = code_login("acct-expired", "code-expired")
            assert expired.returncode == 0, (expired.stdout, expired.stderr)
            handler.refresh_calls = 0
            before = handler.refresh_calls
            checked = check_auth()
            assert handler.refresh_calls - before == 1
            assert header_path.read_text() == "Authorization: Bearer access-refreshed-1\n"

            expired2 = code_login("acct-expired-2", "code-expired-2")
            assert expired2.returncode == 0, (expired2.stdout, expired2.stderr)
            handler.refresh_calls = 0
            handler.refresh_delay = 0.4
            procs = [
                subprocess.Popen([str(BIN), "auth", "check"], cwd=ws, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(2)
            ]
            results = [proc.communicate(timeout=45) + (proc.returncode,) for proc in procs]
            assert all(rc == 0 for _out, _err, rc in results), results
            assert handler.refresh_calls == 1, handler.refresh_calls
            handler.refresh_delay = 0.0

            # Explicit refresh and revocation hit the server; revocation removes local tokens.
            refreshed = deepseek_oauth("refresh", "--account", "acct-expired-2", "--json")
            assert refreshed.returncode == 0, refreshed.stderr
            assert handler.refresh_calls == 2
            before_revoke = len(handler.revocations)
            revoked = deepseek_oauth("revoke", "--account", "acct-expired-2", "--json")
            assert revoked.returncode == 0, revoked.stderr
            assert len(handler.revocations) == before_revoke + 1
            assert handler.revocations[-1]["token"] == ["refresh-code-expired-2"]
            deepseek = deepseek_row()
            assert "acct-expired-2" not in [a["id"] for a in deepseek["accounts"]]

            # Expired token whose refresh is rejected fails closed without echoing tokens.
            bad = code_login("acct-revoked", "code-revoked")
            assert bad.returncode == 0, (bad.stdout, bad.stderr)
            failed = run_auth(["check"], ws, env)
            assert failed.returncode == 1 and "refresh failed" in failed.stderr
            assert "access-code-revoked" not in failed.stdout + failed.stderr
            assert "refresh-revoked" not in failed.stdout + failed.stderr

            # Workload identity exchanges a re-read identity token file and
            # refreshes without a refresh token.
            token_file = root / "identity.jwt"
            token_file.write_text("id-token-1\n")
            token_file.chmod(0o600)
            workload = workload_login(token_file, "acct-work")
            assert workload.returncode == 0, (workload.stdout, workload.stderr)
            assert json.loads(workload.stdout)["flow"] == "workload"
            assert handler.workload_calls[-1]["subject_token"] == ["id-token-1"]
            assert handler.workload_calls[-1]["audience"] == ["aud-1"]
            checked = check_auth()
            assert handler.workload_calls[-1]["subject_token"] == ["id-token-1"]
            assert header_path.read_text() == "Authorization: Bearer access-workload-2\n"
            token_file.write_text("id-token-2\n")
            checked = check_auth()
            assert handler.workload_calls[-1]["subject_token"] == ["id-token-2"]
            assert header_path.read_text() == "Authorization: Bearer access-workload-3\n"
            refreshed = deepseek_oauth("refresh", "--account", "acct-work", "--json")
            assert refreshed.returncode == 0, refreshed.stderr
            assert handler.workload_calls[-1]["subject_token"] == ["id-token-2"]
            token_file.chmod(0o660)
            unsafe = workload_login(token_file, "acct-bad")
            assert unsafe.returncode == 1 and "identity token file is missing or unsafe" in unsafe.stderr
            token_file.chmod(0o600)
            missing_file = workload_login(root / "missing.jwt", "acct-bad")
            assert missing_file.returncode == 1
            link = root / "link.jwt"
            link.symlink_to(token_file)
            linked = workload_login(link, "acct-bad")
            assert linked.returncode == 1

            # Stencil (OMP Pass) uses built-in preset defaults: public client
            # `omp`, auth.stencil.so endpoints, PKCE, and loopback paste-back.
            stencil_env = env.copy()
            stencil_env["STENCIL_AUTH_URL"] = base
            stencil_header_path = config_home / "providers" / "stencil.header"

            def write_stencil_config(model: str) -> None:
                config_path.write_text(json.dumps({"provider": "stencil", "model": model}))
                config_path.chmod(0o600)

            def stencil_login(code: str, extra_args: list[str] | None = None,
                              json_output: bool = True) -> subprocess.CompletedProcess[str]:
                args = [str(BIN), "auth", "oauth", "login", "stencil"]
                if extra_args:
                    args.extend(extra_args)
                if json_output:
                    args.append("--json")
                proc = subprocess.Popen(
                    args, cwd=ws, env=stencil_env, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                assert proc.stderr is not None and proc.stdin is not None and proc.stdout is not None
                open_line = proc.stderr.readline()
                prompt_line = proc.stderr.readline()
                assert open_line.startswith("Open "), (open_line, prompt_line)
                assert "Paste the redirect URL" in prompt_line, (open_line, prompt_line)
                auth_url = open_line[len("Open "):].strip()
                parts = urllib.parse.urlsplit(auth_url)
                query = urllib.parse.parse_qs(parts.query)
                assert parts.path == "/oauth/authorize", auth_url
                assert query["response_type"] == ["code"] and query["client_id"] == ["omp"]
                assert query["redirect_uri"] == ["http://127.0.0.1:54547/callback"]
                assert query["scope"] == ["openid profile email offline_access"]
                assert query["code_challenge_method"] == ["S256"]
                assert len(query["code_challenge"][0]) == 43
                state = query["state"][0]
                redirect_uri = query["redirect_uri"][0]
                proc.stdin.write(f"{redirect_uri}?code={code}&state={state}\n")
                proc.stdin.close()
                stdout = proc.stdout.read()
                stderr_rest = proc.stderr.read()
                rc = proc.wait(timeout=30)
                calls = [f for f in OAuthHandler.token_calls
                         if f.get("code") == [code] and f.get("client_id") == ["omp"]]
                assert calls, OAuthHandler.token_calls
                verifier = calls[-1].get("code_verifier", [""])[0]
                assert len(verifier) >= 43 and pkce_challenge(verifier) == query["code_challenge"][0]
                assert calls[-1].get("redirect_uri") == [redirect_uri]
                return subprocess.CompletedProcess(
                    proc.args, rc, stdout, open_line + prompt_line + stderr_rest)

            write_stencil_config("deepseek/deepseek-v4.1-flash")
            # No flags after the provider name: preset defaults must be enough.
            stencil = stencil_login("code-stencil", json_output=False)
            assert stencil.returncode == 0, (stencil.stdout, stencil.stderr)
            assert "access-code-stencil" not in stencil.stdout + stencil.stderr
            assert "refresh-code-stencil" not in stencil.stdout + stencil.stderr
            assert stencil.stdout.strip() == "logged in stencil stencil.user@example.com"
            stored = json.loads(auth_path.read_text())["providers"]["stencil"]
            stored_account = stored["accounts"][0]
            assert stored_account["id"] == "stencil.user@example.com"
            assert stored_account["client_id"] == "omp"
            assert stored_account["issuer"] == base
            assert stored_account["token_endpoint"] == base + "/oauth/token"
            assert stored_account["revocation_endpoint"] == base + "/oauth/revoke"
            checked = run_auth(["check"], ws, env)
            assert checked.returncode == 0, checked.stderr
            assert checked.stdout.strip() == "ok provider=openai model=deepseek/deepseek-v4.1-flash"
            assert stencil_header_path.read_text() == "Authorization: Bearer access-code-stencil\n"

            # Vendor-prefixed Stencil ids stay on the stencil provider; Messages
            # and Responses models use their native wires with bearer auth.
            write_stencil_config("anthropic/claude-opus-5-6")
            checked = run_auth(["check"], ws, env)
            assert checked.returncode == 0, checked.stderr
            assert checked.stdout.strip() == "ok provider=anthropic model=anthropic/claude-opus-5-6"
            assert stencil_header_path.read_text() == "Authorization: Bearer access-code-stencil\n"
            write_stencil_config("openai/gpt-6.3-astra")
            checked = run_auth(["check"], ws, env)
            assert checked.returncode == 0, checked.stderr
            assert checked.stdout.strip() == "ok provider=openai model=openai/gpt-6.3-astra"
            assert stencil_header_path.read_text() == "Authorization: Bearer access-code-stencil\n"

            # Expired Stencil tokens refresh with client_id=omp and rotate the
            # stored credentials; explicit --account skips userinfo labeling.
            expired_stencil = stencil_login("code-stencil-expired")
            assert expired_stencil.returncode == 0, (expired_stencil.stdout, expired_stencil.stderr)
            handler.refresh_calls = 0
            checked = run_auth(["check"], ws, env)
            assert checked.returncode == 0, checked.stderr
            assert handler.refresh_calls == 1
            refresh_form = [f for f in OAuthHandler.token_calls
                            if f.get("grant_type") == ["refresh_token"]][-1]
            assert refresh_form["client_id"] == ["omp"]
            assert refresh_form["refresh_token"] == ["refresh-code-stencil-expired"]
            assert stencil_header_path.read_text() == "Authorization: Bearer access-refreshed-1\n"

            before_userinfo = handler.userinfo_calls
            explicit = stencil_login("code-stencil-explicit", ["--account", "work"])
            assert explicit.returncode == 0, (explicit.stdout, explicit.stderr)
            assert json.loads(explicit.stdout)["account"] == "work"
            assert handler.userinfo_calls == before_userinfo
            revoked_stencil = run_auth(["oauth", "revoke", "stencil", "--account", "work", "--json"], ws, env)
            assert revoked_stencil.returncode == 0, revoked_stencil.stderr
            assert handler.revocations[-1]["token"] == ["refresh-code-stencil-explicit"]
            assert handler.revocations[-1]["client_id"] == ["omp"]

            # OpenAI subscription subscription login uses the preset client, stores
            # the account label from id_token, and derives the request account
            # header from the access-token claims (including after refresh).
            subscription_env = env.copy()
            subscription_env["OPENAI_SUBSCRIPTION_AUTH_URL"] = base
            subscription_proc = subprocess.Popen(
                [str(BIN), "auth", "oauth", "login", "openai-subscription", "--json"],
                cwd=ws, env=subscription_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
            )
            assert subscription_proc.stderr is not None and subscription_proc.stdin is not None and subscription_proc.stdout is not None
            subscription_open = subscription_proc.stderr.readline()
            subscription_prompt = subscription_proc.stderr.readline()
            assert subscription_open.startswith("Open "), (subscription_open, subscription_prompt)
            assert "Paste the redirect URL" in subscription_prompt, (subscription_open, subscription_prompt)
            subscription_auth_url = subscription_open[len("Open "):].strip()
            subscription_query = urllib.parse.parse_qs(urllib.parse.urlsplit(subscription_auth_url).query)
            assert urllib.parse.urlsplit(subscription_auth_url).path == "/oauth/authorize", subscription_auth_url
            assert subscription_query["client_id"] == ["app_EMoamEEZ73f0CkXaXp7hrann"]
            assert subscription_query["redirect_uri"] == ["http://localhost:1455/auth/callback"]
            assert subscription_query["scope"] == ["openid profile email offline_access"]
            assert subscription_query["id_token_add_organizations"] == ["true"]
            assert subscription_query["codex_cli_simplified_flow"] == ["true"]
            assert subscription_query["originator"] == ["harness"]
            assert subscription_query["code_challenge_method"] == ["S256"]
            subscription_state = subscription_query["state"][0]
            subscription_proc.stdin.write(
                f"http://localhost:1455/auth/callback?code=subscription-code&state={subscription_state}\n")
            subscription_proc.stdin.close()
            subscription_stdout, subscription_stderr = subscription_proc.communicate(timeout=45)
            assert subscription_proc.returncode == 0, (subscription_stdout, subscription_stderr)
            subscription_result = json.loads(subscription_stdout)
            assert subscription_result["provider"] == "openai-subscription"
            assert subscription_result["account"] == "subscription.user@example.com"
            subscription_exchange = [f for f in OAuthHandler.token_calls if f.get("code") == ["subscription-code"]][-1]
            assert subscription_exchange["client_id"] == ["app_EMoamEEZ73f0CkXaXp7hrann"]
            assert subscription_exchange["redirect_uri"] == ["http://localhost:1455/auth/callback"]
            assert "scope" not in subscription_exchange and "state" not in subscription_exchange
            assert len(subscription_exchange["code_verifier"][0]) == 43
            accounts = run_auth(["accounts", "--json"], ws, subscription_env)
            subscription_rows = [p for p in json.loads(accounts.stdout)["providers"]
                          if p["provider"] == "openai-subscription"]
            assert len(subscription_rows) == 1 and subscription_rows[0]["active"] == "subscription.user@example.com"
            assert "access_token" not in accounts.stdout and "refresh-subscription" not in accounts.stdout
            config_path.write_text(json.dumps({"provider": "openai-subscription", "model": "gpt-6.3-astra"}))
            config_path.chmod(0o600)
            subscription_header_path = config_home / "providers" / "openai-subscription.header"
            checked = run_auth(["check"], ws, subscription_env)
            assert checked.returncode == 0, checked.stderr
            assert checked.stdout.strip() == "ok provider=openai model=gpt-6.3-astra"
            first_subscription_token = jwt_with_claims(
                {"https://api.openai.com/auth": {"chatgpt_account_id": "acct-subscription-1"}})
            first_subscription_header = subscription_header_path.read_text()
            assert first_subscription_header == (
                f"Authorization: Bearer {first_subscription_token}\nchatgpt-account-id: acct-subscription-1\n")
            refreshed_subscription = run_auth(["oauth", "refresh", "openai-subscription", "--json"], ws, subscription_env)
            assert refreshed_subscription.returncode == 0, refreshed_subscription.stderr
            subscription_refresh = [f for f in OAuthHandler.token_calls
                             if f.get("grant_type") == ["refresh_token"]][-1]
            assert subscription_refresh["client_id"] == ["app_EMoamEEZ73f0CkXaXp7hrann"]
            assert subscription_refresh["refresh_token"] == ["refresh-subscription"]
            assert "scope" not in subscription_refresh
            checked = run_auth(["check"], ws, subscription_env)
            assert checked.returncode == 0, checked.stderr
            refreshed_subscription_header = subscription_header_path.read_text()
            assert refreshed_subscription_header != first_subscription_header
            assert refreshed_subscription_header.endswith("chatgpt-account-id: acct-subscription-1\n")

            # API-key login clears OAuth store; logout also clears it locally.
            key_login = run_auth(["login", "deepseek", "deepseek-chat"], ws, env, stdin="sk-api-key\n")
            assert key_login.returncode == 0 and not auth_path.exists(), key_login
            code_login("acct-a", "code-a")
            out = run_auth(["logout"], ws, env)
            assert out.returncode == 0 and not auth_path.exists(), out
    print("ok: oauth integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
