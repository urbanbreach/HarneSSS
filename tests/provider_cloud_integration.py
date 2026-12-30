#!/usr/bin/env python3
"""End-to-end loopback checks for Google Generative/Vertex and AWS Bedrock Converse."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "provider_cloud_server.py"
TEST_KEY = HERE / "fixtures" / "google_test_key.pem"
FAILURES: list[str] = []


def check(label: str, condition: bool, detail: object = "") -> None:
    if not condition:
        FAILURES.append(f"{label}: {detail}")
        print(f"FAIL: {label}: {detail}")


def start_fixture(temp: Path, mode: str, name: str):
    out = temp / f"log-{name}-{mode}"
    process = subprocess.Popen(
        [sys.executable, str(FIXTURE), mode, str(out)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    line = process.stdout.readline().strip() if process.stdout else ""
    if not line.isdigit():
        process.terminate()
        raise RuntimeError(f"fixture did not report a port: {line!r}")
    return process, int(line), out


@contextmanager
def fixture_server(temp: Path, mode: str, name: str):
    process, port, out = start_fixture(temp, mode, name)
    try:
        yield port, out
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def requests(out: Path) -> list[dict]:
    rows = []
    if not out.is_dir():
        return rows
    indexed = []
    for path in out.glob("req*.json"):
        try:
            indexed.append((int(path.stem[3:]), path))
        except ValueError:
            continue
    for _, path in sorted(indexed):
        rows.append(json.loads(path.read_text()))
    return rows


def workspace(temp: Path, name: str) -> Path:
    ws = temp / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "LICENSE").write_text("MIT\n")
    return ws


def base_env(temp: Path, extra: dict[str, str]) -> dict[str, str]:
    home = temp / "home"
    xdg = temp / "xdg"
    home.mkdir(parents=True, exist_ok=True)
    xdg.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "XDG_DATA_HOME": str(temp / "data"),
        "XDG_CACHE_HOME": str(temp / "cache"),
        "XDG_STATE_HOME": str(temp / "state"),
    }
    env.update(extra)
    return env


def google_env(port, **extra: str) -> dict[str, str]:
    return {
        "HARNESS_PROVIDER": "google",
        "HARNESS_GOOGLE_BASE_URL": f"http://127.0.0.1:{port}/v1beta",
        "HARNESS_GOOGLE_MODEL": "gemini-2.5-flash",
        **extra,
    }


def bedrock_env(port, model: str, **extra: str) -> dict[str, str]:
    return {
        "HARNESS_PROVIDER": "bedrock",
        "HARNESS_BEDROCK_BASE_URL": f"http://127.0.0.1:{port}/bedrock",
        "HARNESS_BEDROCK_MODEL": model,
        **extra,
    }


def ask(ws: Path, env: dict[str, str]):
    return subprocess.run(
        [str(BIN), "ask", "--json", "--no-session", "inspect"],
        cwd=ws,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def ask_combined(ws: Path, env: dict[str, str]):
    result = ask(ws, env)
    return result, result.stdout + result.stderr


def check_failure(label: str, result: subprocess.CompletedProcess[str], combined: str,
                  *markers: str) -> None:
    check(label, result.returncode != 0 and all(marker in combined for marker in markers),
          (result.returncode, combined))


def events(result: subprocess.CompletedProcess[str]) -> list[dict]:
    rows = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def event_text(rows: list[dict]) -> str:
    return "".join(str(row.get("delta", "")) for row in rows if row.get("event") == "text")


@contextmanager
def fixture_ask(label: str, mode: str, ws_name: str, extra: dict[str, str]):
    with tempfile.TemporaryDirectory(prefix=f"harness-cloud-int-{label} ") as raw_temp:
        temp = Path(raw_temp)
        ws = workspace(temp, ws_name)
        with fixture_server(temp, mode, label) as (port, out):
            env = base_env(temp, {k: v.replace("{PORT}", str(port)) for k, v in extra.items()})
            result = ask(ws, env)
            yield out, result, events(result)


def run_ask_roundtrip(label: str, mode: str, ws_name: str, extra: dict[str, str], expected_auth, expected_path: str, tool_key: str, tool_marker: str):
    with fixture_ask(label, mode, ws_name, extra) as (out, result, rows):
        check(f"{label} ask exits 0", result.returncode == 0, (result.returncode, result.stdout, result.stderr))
        check(f"{label} streams text", event_text(rows) == "ReadingDone", rows)
        check(f"{label} reports usage", any(row.get("event") == "usage" and row.get("input", 0) > 0 and row.get("output", 0) > 0 for row in rows), rows)
        check(f"{label} executes tool result", any(row.get("event") == "tool_result" and row.get("content") == "MIT\n" for row in rows), rows)
        check(f"{label} done event", any(row.get("event") == "done" and row.get("text") == "Done" for row in rows), rows)
        records = requests(out)
        paths = [r["path"] for r in records]
        check(f"{label} static credentials make no token calls",
              not any(any(marker in path for marker in ("/token", "/sts", "/creds", "computeMetadata")) for path in paths),
              paths)
        provider_reqs = [r for r in records if expected_path in r["path"]]
        check(f"{label} provider request count", len(provider_reqs) == 2, paths)
        check(f"{label} provider count", len(provider_reqs) == 2, paths)
        if provider_reqs:
            first, second = provider_reqs[0], provider_reqs[1]
            check(f"{label} path", first["path"].split("?")[0].endswith(expected_path), first["path"])
            if callable(expected_auth):
                expected_auth(label, first, records)
            else:
                check(f"{label} auth header", first["headers"][expected_auth[0]] == expected_auth[1], first["headers"])
            check(f"{label} request tools", tool_key in first["body"], first["body"][:500])
            check(f"{label} tool result returns", tool_marker in second["body"], second["body"][:500])
            check(f"{label} no secret leak in bodies", "PRIVATE KEY" not in first["body"] + second["body"])


def check_sigv4(label: str, first: dict, records: list[dict]):
    auth = first["headers"]["authorization"]
    check(f"{label} sigv4 prefix", auth.startswith("AWS4-HMAC-SHA256 Credential=AKPROFILE/"), auth)
    check(f"{label} sigv4 scope", "/us-west-2/bedrock/aws4_request" in auth, auth)
    check(f"{label} session token header", first["headers"]["x_amz_security_token"] == "profile-session", first["headers"])


def run_thinking_mode(label: str, mode: str, ws_name: str, extra: dict[str, str], expected_path: str, expected_config_marker: str) -> None:
    with fixture_ask(label, mode, ws_name, extra) as (out, result, rows):
        check(f"{label} exits 0", result.returncode == 0, (result.returncode, result.stdout, result.stderr))
        check(f"{label} emits thinking", any(row.get("event") == "thinking" and row.get("delta") == "plan " for row in rows), rows)
        check(f"{label} emits final text", event_text(rows) == "Answer", rows)
        check(f"{label} done event", any(row.get("event") == "done" and row.get("text") == "Answer" for row in rows), rows)
        records = [r for r in requests(out) if expected_path in r["path"]]
        check(f"{label} one provider request", len(records) == 1, len(records))
        if records:
            check(f"{label} thinking request field", expected_config_marker in records[0]["body"], records[0]["body"][:500])


def write_google_adc(path: Path, port: int, kind: str) -> None:
    if kind == "service_account":
        payload = {
            "type": "service_account",
            "client_email": "svc@example.invalid",
            "private_key": TEST_KEY.read_text(),
            "token_uri": f"http://127.0.0.1:{port}/token",
            "project_id": "proj-adc",
        }
    else:
        payload = {
            "type": "authorized_user",
            "client_id": "cid",
            "client_secret": "csecret",
            "refresh_token": "rtoken",
            "token_uri": f"http://127.0.0.1:{port}/token",
        }
    path.write_text(json.dumps(payload))


def run_rotating_google(label: str, kind: str) -> None:
    with tempfile.TemporaryDirectory(prefix=f"harness-cloud-int-{label} ") as raw_temp:
        temp = Path(raw_temp)
        ws = workspace(temp, f"ws-{label}")
        with fixture_server(temp, "rotating", label) as (port, out):
            adc = temp / "adc.json"
            write_google_adc(adc, port, kind)
            env = base_env(temp, google_env(port, GOOGLE_APPLICATION_CREDENTIALS=str(adc)))
            result = ask(ws, env)
            rows = events(result)
            check(f"{label} exits 0", result.returncode == 0, (result.returncode, result.stdout, result.stderr))
            check(f"{label} streams done", event_text(rows) == "ReadingDone", rows)
            records = requests(out)
            token_reqs = [r for r in records if r["path"] == "/token"]
            provider_reqs = [r for r in records if ":streamGenerateContent" in r["path"]]
            check(f"{label} token refresh calls", len(token_reqs) == 3, len(token_reqs))
            check(f"{label} provider requests", len(provider_reqs) == 2, len(provider_reqs))
            headers = [r["headers"]["authorization"] for r in provider_reqs]
            check(f"{label} rotates tokens across requests",
                  headers == ["Bearer ya29.test-token-2", "Bearer ya29.test-token-3"], headers)


def run_rotating_metadata() -> None:
    label = "google-metadata-rotating"
    with tempfile.TemporaryDirectory(prefix=f"harness-cloud-int-{label} ") as raw_temp:
        temp = Path(raw_temp)
        ws = workspace(temp, f"ws-{label}")
        with fixture_server(temp, "rotating", label) as (port, out):
            env = base_env(temp, google_env(port, GCE_METADATA_HOST=f"127.0.0.1:{port}"))
            result = ask(ws, env)
            rows = events(result)
            check(f"{label} exits 0", result.returncode == 0, (result.returncode, result.stdout, result.stderr))
            check(f"{label} streams done", event_text(rows) == "ReadingDone", rows)
            records = requests(out)
            metadata_reqs = [r for r in records if "computeMetadata" in r["path"]]
            provider_reqs = [r for r in records if ":streamGenerateContent" in r["path"]]
            check(f"{label} metadata refresh calls", len(metadata_reqs) == 3, len(metadata_reqs))
            check(f"{label} provider requests", len(provider_reqs) == 2, len(provider_reqs))
            headers = [r["headers"]["authorization"] for r in provider_reqs]
            check(f"{label} rotates tokens across requests",
                  headers == ["Bearer ya29.metadata-token-2", "Bearer ya29.metadata-token-3"], headers)


def run_rotating_bedrock(label: str, kind: str) -> None:
    with tempfile.TemporaryDirectory(prefix=f"harness-cloud-int-{label} ") as raw_temp:
        temp = Path(raw_temp)
        ws = workspace(temp, f"ws-{label}")
        with fixture_server(temp, "rotating", label) as (port, out):
            extra = {"AWS_REGION": "us-east-1"}
            if kind == "ecs":
                extra["AWS_CONTAINER_CREDENTIALS_FULL_URI"] = f"http://127.0.0.1:{port}/creds"
                extra["AWS_CONTAINER_AUTHORIZATION_TOKEN"] = "container-token"
                cred_path = "/creds"
                access_prefix = "ASIAECS"
                token_prefix = "ecs-session-token"
            else:
                identity = temp / "identity.token"
                identity.write_text("web-identity-token\n")
                extra["AWS_WEB_IDENTITY_TOKEN_FILE"] = str(identity)
                extra["AWS_ROLE_ARN"] = "arn:aws:iam::123456789012:role/test"
                extra["AWS_STS_ENDPOINT"] = f"http://127.0.0.1:{port}/sts"
                cred_path = "/sts"
                access_prefix = "ASIASTS"
                token_prefix = "sts-session-token"
            env = base_env(temp, bedrock_env(port, "anthropic.claude-3-5-sonnet", **extra))
            result = ask(ws, env)
            rows = events(result)
            check(f"{label} exits 0", result.returncode == 0, (result.returncode, result.stdout, result.stderr))
            check(f"{label} streams done", event_text(rows) == "ReadingDone", rows)
            records = requests(out)
            cred_reqs = [r for r in records if r["path"] == cred_path]
            provider_reqs = [r for r in records if "/converse-stream" in r["path"]]
            check(f"{label} credential refresh calls", len(cred_reqs) == 3, len(cred_reqs))
            check(f"{label} provider requests", len(provider_reqs) == 2, len(provider_reqs))
            if len(provider_reqs) == 2:
                first, second = provider_reqs
                check(f"{label} rotates signing credentials across requests",
                      f"Credential={access_prefix}2/" in first["headers"]["authorization"]
                      and f"Credential={access_prefix}3/" in second["headers"]["authorization"],
                      (first["headers"]["authorization"], second["headers"]["authorization"]))
                check(f"{label} rotates session tokens across requests",
                      first["headers"]["x_amz_security_token"] == f"{token_prefix}-2"
                      and second["headers"]["x_amz_security_token"] == f"{token_prefix}-3",
                      (first["headers"]["x_amz_security_token"], second["headers"]["x_amz_security_token"]))


def run_refresh_fail(label: str, kind: str) -> None:
    with tempfile.TemporaryDirectory(prefix=f"harness-cloud-int-{label} ") as raw_temp:
        temp = Path(raw_temp)
        ws = workspace(temp, f"ws-{label}")
        with fixture_server(temp, "refreshfail", label) as (port, out):
            if kind == "google":
                adc = temp / "adc.json"
                write_google_adc(adc, port, "service_account")
                env = base_env(temp, google_env(port, GOOGLE_APPLICATION_CREDENTIALS=str(adc)))
                token_path = "/token"
                provider_marker = ":streamGenerateContent"
            else:
                env = base_env(temp, bedrock_env(
                    port, "anthropic.claude-3-5-sonnet", AWS_REGION="us-east-1",
                    AWS_CONTAINER_CREDENTIALS_FULL_URI=f"http://127.0.0.1:{port}/creds",
                    AWS_CONTAINER_AUTHORIZATION_TOKEN="container-token"))
                token_path = "/creds"
                provider_marker = "/converse-stream"
            result, combined = ask_combined(ws, env)
            check_failure(f"{label} refresh failure fails closed", result, combined, "cloud credential refresh failed")
            records = requests(out)
            token_reqs = [r for r in records if r["path"] == token_path]
            provider_reqs = [r for r in records if provider_marker in r["path"]]
            check(f"{label} attempted one refresh", len(token_reqs) == 2, len(token_reqs))
            check(f"{label} made no provider request", len(provider_reqs) == 0, len(provider_reqs))


def main() -> int:
    if not BIN.exists():
        print(f"missing harness binary: {BIN}")
        return 1
    with tempfile.TemporaryDirectory(prefix="harness-cloud-providers ") as raw_temp:
        temp = Path(raw_temp)
        env = base_env(temp, {})
        providers = subprocess.run([str(BIN), "providers", "--json"], env=env, capture_output=True, text=True, timeout=20)
        check("providers --json exits 0", providers.returncode == 0, providers.stderr)
        try:
            rows = {row["id"]: row for row in json.loads(providers.stdout)}
        except json.JSONDecodeError:
            rows = {}
        check("google native profile", rows.get("google", {}).get("wire") == "google" and "service_account" in rows.get("google", {}).get("auth_modes", ""), rows.get("google"))
        check("google-vertex profile", rows.get("google-vertex", {}).get("wire") == "vertex" and "adc" in rows.get("google-vertex", {}).get("auth_modes", ""), rows.get("google-vertex"))
        check("bedrock profile", rows.get("bedrock", {}).get("wire") == "bedrock" and "irsa" in rows.get("bedrock", {}).get("auth_modes", ""), rows.get("bedrock"))

    run_ask_roundtrip(
        "google",
        "success",
        "ws-google",
        google_env("{PORT}", GEMINI_API_KEY="fixture-google-key"),
        ("x_goog_api_key", "fixture-google-key"),
        "/v1beta/models/gemini-2.5-flash:streamGenerateContent",
        "functionDeclarations",
        "functionResponse",
    )
    run_ask_roundtrip(
        "bedrock-bearer",
        "success",
        "ws-bedrock-bearer",
        bedrock_env("{PORT}", "anthropic.claude-3-5-sonnet",
                    AWS_REGION="us-east-1", AWS_BEARER_TOKEN_BEDROCK="fixture-bedrock-bearer"),
        ("authorization", "Bearer fixture-bedrock-bearer"),
        "/bedrock/model/anthropic.claude-3-5-sonnet/converse-stream",
        "toolConfig",
        "toolResult",
    )
    run_ask_roundtrip(
        "bedrock-sigv4",
        "success",
        "ws-bedrock-sigv4",
        bedrock_env("{PORT}", "anthropic.claude-3-5-sonnet",
                    AWS_REGION="us-west-2", AWS_ACCESS_KEY_ID="AKPROFILE",
                    AWS_SECRET_ACCESS_KEY="profile-secret", AWS_SESSION_TOKEN="profile-session"),
        check_sigv4,
        "/bedrock/model/anthropic.claude-3-5-sonnet/converse-stream",
        "toolConfig",
        "toolResult",
    )

    with tempfile.TemporaryDirectory(prefix="harness-cloud-int-google-adc ") as raw_temp:
        temp = Path(raw_temp)
        ws = workspace(temp, "ws-google-adc")
        with fixture_server(temp, "success", "google-adc") as (port, out):
            adc = temp / "adc.json"
            adc.write_text(json.dumps({
                "type": "service_account",
                "client_email": "svc@example.invalid",
                "private_key": TEST_KEY.read_text(),
                "token_uri": f"http://127.0.0.1:{port}/token",
                "project_id": "proj-adc",
            }))
            env = base_env(temp, google_env(port, GOOGLE_APPLICATION_CREDENTIALS=str(adc)))
            result = ask(ws, env)
            rows = events(result)
            check("google adc exits 0", result.returncode == 0, (result.returncode, result.stdout, result.stderr))
            check("google adc streams done", event_text(rows) == "ReadingDone", rows)
            records = requests(out)
            token_reqs = [r for r in records if r["path"] == "/token"]
            provider_reqs = [r for r in records if ":streamGenerateContent" in r["path"]]
            check("google adc exchanged token", len(token_reqs) == 1 and "grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer" in token_reqs[0]["body"], token_reqs)
            check("google adc signed assertion", "assertion=" in token_reqs[0]["body"] and token_reqs[0]["body"].count(".") >= 2, token_reqs[0]["body"][:200])
            check("google adc provider requests", len(provider_reqs) == 2, len(provider_reqs))
            if provider_reqs:
                check("google adc bearer header", provider_reqs[0]["headers"]["authorization"] == "Bearer ya29.test-token", provider_reqs[0]["headers"])
                check("google adc no api key", provider_reqs[0]["headers"]["x_goog_api_key"] == "", provider_reqs[0]["headers"])

    run_rotating_google("google-sa-rotating", "service_account")
    run_rotating_google("google-user-rotating", "authorized_user")
    run_rotating_metadata()

    with tempfile.TemporaryDirectory(prefix="harness-cloud-int-bedrock-ecs ") as raw_temp:
        temp = Path(raw_temp)
        ws = workspace(temp, "ws-bedrock-ecs")
        with fixture_server(temp, "success", "bedrock-ecs") as (port, out):
            env = base_env(temp, bedrock_env(
                port, "model-one", AWS_REGION="eu-west-1",
                AWS_CONTAINER_CREDENTIALS_FULL_URI=f"http://127.0.0.1:{port}/creds",
                AWS_CONTAINER_AUTHORIZATION_TOKEN="container-token"))
            result = ask(ws, env)
            rows = events(result)
            check("bedrock ecs exits 0", result.returncode == 0, (result.returncode, result.stdout, result.stderr))
            check("bedrock ecs streams done", event_text(rows) == "ReadingDone", rows)
            records = requests(out)
            cred_reqs = [r for r in records if r["path"] == "/creds"]
            provider_reqs = [r for r in records if "/converse-stream" in r["path"]]
            check("bedrock ecs fetched creds", len(cred_reqs) == 1 and cred_reqs[0]["headers"]["authorization"] in ("container-token", "Bearer container-token"), cred_reqs)
            check("bedrock ecs provider requests", len(provider_reqs) == 2, len(provider_reqs))
            if provider_reqs:
                first = provider_reqs[0]
                check("bedrock ecs sigv4 credential", first["headers"]["authorization"].startswith("AWS4-HMAC-SHA256 Credential=ASIAECS/"), first["headers"])
                check("bedrock ecs sigv4 region", "/eu-west-1/bedrock/aws4_request" in first["headers"]["authorization"], first["headers"])
                check("bedrock ecs session token", first["headers"]["x_amz_security_token"] == "ecs-session-token", first["headers"])

    run_rotating_bedrock("bedrock-sts-rotating", "sts")
    run_rotating_bedrock("bedrock-ecs-rotating", "ecs")

    run_thinking_mode(
        "google-thinking",
        "thinking",
        "ws-google-thinking",
        google_env("{PORT}", HARNESS_THINKING="high", GEMINI_API_KEY="fixture-google-key"),
        ":streamGenerateContent",
        "thinkingConfig",
    )
    run_thinking_mode(
        "bedrock-thinking",
        "thinking",
        "ws-bedrock-thinking",
        bedrock_env("{PORT}", "anthropic.claude-3-5-sonnet", HARNESS_THINKING="medium",
                    AWS_REGION="us-east-1", AWS_BEARER_TOKEN_BEDROCK="fixture-key"),
        "/converse-stream",
        "additionalModelRequestFields",
    )

    with tempfile.TemporaryDirectory(prefix="harness-cloud-int-fail ") as raw_temp:
        temp = Path(raw_temp)
        ws = workspace(temp, "ws-fail")
        env = base_env(temp, bedrock_env(9, "model-one"))
        missing, combined = ask_combined(ws, env)
        check_failure("bedrock missing credentials fail closed", missing, combined,
                      "missing AWS Bedrock credentials")
        check("bedrock missing credentials no secret echo", "AWS_SECRET" not in combined)

        env = base_env(temp, google_env(9))
        missing_google, combined = ask_combined(ws, env)
        check_failure("google missing credentials fail closed", missing_google, combined,
                      "missing Google credentials")

        for fixture_name, label, extra, marker in [
            ("google-error", "google stream error fails closed",
             google_env("{PORT}", GEMINI_API_KEY="fixture-key"), "Google stream error"),
            ("bedrock-error", "bedrock stream error fails closed",
             bedrock_env("{PORT}", "model-one", AWS_REGION="us-east-1",
                         AWS_BEARER_TOKEN_BEDROCK="fixture-key"), "Bedrock stream error"),
        ]:
            with fixture_server(temp, "streamerror", fixture_name) as (port, _out):
                env = base_env(temp, {k: v.replace("{PORT}", str(port)) for k, v in extra.items()})
                errored, combined = ask_combined(ws, env)
                check_failure(label, errored, combined, marker, "fixture exploded")

        with fixture_server(temp, "authfail", "google-authfail") as (port, _out):
            env = base_env(temp, google_env(port, GEMINI_API_KEY="fixture-key"))
            unauth, combined = ask_combined(ws, env)
            check_failure("google HTTP auth failure preserved", unauth, combined, "401")

        env = base_env(temp, bedrock_env(9, "model-one", AWS_REGION="bad;region",
                                        AWS_BEARER_TOKEN_BEDROCK="fixture-key"))
        bad_region, combined = ask_combined(ws, env)
        check_failure("bedrock invalid region fails closed", bad_region, combined, "invalid AWS region")

    run_refresh_fail("google-refreshfail", "google")
    run_refresh_fail("bedrock-refreshfail", "ecs")

    if FAILURES:
        for failure in FAILURES:
            print(f"FAILED: {failure}")
        print(f"provider cloud integration failed: {len(FAILURES)} check(s)")
        return 1
    print("ok: provider cloud integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
