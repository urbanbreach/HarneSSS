#!/usr/bin/env python3
"""Exercise the model catalog CLI and models.json validation."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from harness_support import check, clean_environment, json_lines, run_process, running_http_server

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()


def cli_env(home: Path, extra: dict[str, str] | None = None,
            remove: tuple[str, ...] = ()) -> dict[str, str]:
    overrides = {"HOME": str(home), "XDG_CONFIG_HOME": str(home), **(extra or {})}
    return clean_environment(remove=remove, overrides=overrides)


def run(args: list[str], home: Path, extra_env: dict[str, str] | None = None, *,
        launcher: bool = False) -> subprocess.CompletedProcess[str]:
    argv = [BIN, *([] if launcher else ["models"]), *args]
    return run_process(argv, env=cli_env(home, extra_env), timeout=20, text=True)


class CatalogHandler(BaseHTTPRequestHandler):
    body = b'{"providers":{"cached":{"models":[{"id":"remote-model","contextWindow":64000,"maxTokens":8000,"reasoning":true}]}}}'
    serve_path = "/catalog.json"
    authorizations: list[str] = []

    def log_message(self, *_args) -> None:
        return

    def do_GET(self) -> None:
        self.authorizations.append(self.headers.get("Authorization", ""))
        self.send_response(200 if self.path == self.serve_path else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-models-") as tmp:
        home = Path(tmp)
        (home / "harness").mkdir()
        config = home / "harness" / "models.json"
        config.write_text(json.dumps({
            "providers": {
                "local": {
                    "baseUrl": "http://127.0.0.1:1234/v1",
                    "api": "openai-completions",
                    "apiKey": "must-not-appear",
                    "models": [
                        {"id": "my-local", "name": "My Local", "contextWindow": 32768,
                         "maxTokens": 4096, "reasoning": True, "input": ["text", "image"],
                         "thinkingLevelMap": {"minimal": None, "xhigh": "hi"},
                         "samplingParams": {"temperature": 0.5},
                         "samplingParamsByThinkingLevel": {"high": {"top_p": 0.9}},
                         "inputLimits": {"maxRequestBytes": 1000000,
                                         "images": {"maxPerMessage": 2, "maxPerRequest": 4,
                                                    "resize": {"maxWidth": 1568, "maxHeight": 1568,
                                                               "maxBytes": 524288, "jpegQuality": 75}}},
                         "promptCache": {"short": 300, "long": 3600},
                         "compat": {"supportsDeveloperRole": False, "supportsStrictMode": True},
                         "cost": {"input": 0.5, "output": 1.5, "cacheRead": 0.1,
                                  "cacheWrite": 0.2}},
                        {"id": "local-image", "type": "image", "contextWindow": 8192,
                         "maxTokens": 4096},
                        {"id": "local-classifier", "type": "classifier", "contextWindow": 8192,
                         "maxTokens": 1024},
                    ],
                },
                "openai": {
                    "models": [{"id": "gpt-5.2", "contextWindow": 200000,
                                "maxTokens": 32000}],
                },
            }
        }) + "\n")

        result = run(["--json"], home)
        check("models --json exits 0", result.returncode == 0, result.stderr)
        rows = json.loads(result.stdout)
        local = [row for row in rows if row["provider"] == "local" and row["id"] == "my-local"]
        check("custom model is listed", len(local) == 1, rows)
        entry = local[0]
        check("custom metadata fields", entry["contextWindow"] == 32768 and entry["maxTokens"] == 4096
              and entry["reasoning"] and entry["imageInput"] and entry["source"] == "models.json", entry)
        check("thinking and sampling metadata exposed", entry.get("thinkingLevelMap") == {"minimal": None, "xhigh": "hi"}
              and entry.get("samplingParams") == {"temperature": 0.5}
              and entry.get("samplingParamsByThinkingLevel") == {"high": {"top_p": 0.9}}, entry)
        check("limits cache lifetime and compat exposed", entry.get("inputLimits") == {
            "maxRequestBytes": 1000000,
            "images": {"maxPerMessage": 2, "maxPerRequest": 4,
                       "resize": {"maxWidth": 1568, "maxHeight": 1568,
                                  "maxBytes": 524288, "jpegQuality": 75}}}
              and entry.get("promptCache") == {"short": 300, "long": 3600}
              and entry.get("compat") == {"supportsDeveloperRole": False, "supportsStrictMode": True}, entry)
        check("custom pricing in micros", entry["cost"] == {
            "inputMicrosPerMillion": 500000, "outputMicrosPerMillion": 1500000,
            "cacheReadMicrosPerMillion": 100000, "cacheWriteMicrosPerMillion": 200000}, entry["cost"])
        check("apiKey never exposed", "must-not-appear" not in result.stdout and "must-not-appear" not in result.stderr)
        image = [row for row in rows if row["provider"] == "local" and row["id"] == "local-image"]
        check("image model type preserved", len(image) == 1 and image[0]["type"] == "image")
        classifier = [row for row in rows if row["provider"] == "local" and row["id"] == "local-classifier"]
        check("classifier model type preserved", len(classifier) == 1 and classifier[0]["type"] == "classifier")
        override = [row for row in rows if row["provider"] == "openai" and row["id"] == "gpt-5.2"]
        check("bundled model overridden", len(override) == 1
              and override[0]["contextWindow"] == 200000 and override[0]["source"] == "models.json")

        listed = run(["--list-models", "--json"], home, launcher=True)
        listed_rows = json.loads(listed.stdout) if listed.returncode == 0 else []
        check("--list-models exits 0 with catalog JSON", listed.returncode == 0
              and any(row["id"] == "my-local" for row in listed_rows), (listed.returncode, listed.stderr))
        ask_listed = run(["ask", "--list-models", "--provider", "deepseek", "--json"], home, launcher=True)
        ask_rows = json.loads(ask_listed.stdout) if ask_listed.returncode == 0 else []
        check("ask --list-models filters provider", ask_listed.returncode == 0 and len(ask_rows) >= 1
              and all(row["provider"] == "deepseek" for row in ask_rows), ask_rows)
        text_listed = run(["--list-models"], home, launcher=True)
        check("--list-models text output", text_listed.returncode == 0
              and "anthropic/claude-opus-5-6" in text_listed.stdout, text_listed.stdout)
        searched = run(["--list-models", "sonnet", "--json"], home, launcher=True)
        searched_rows = json.loads(searched.stdout) if searched.returncode == 0 else []
        check("--list-models fuzzy search", searched.returncode == 0 and len(searched_rows) >= 1
              and any(row["provider"] == "anthropic" and row["id"] == "claude-sonnet-5-6"
                      for row in searched_rows), searched_rows)
        no_match = run(["--list-models", "no-such-model", "--json"], home, launcher=True)
        check("--list-models search no match", no_match.returncode == 0
              and json.loads(no_match.stdout) == [], no_match.stdout)
        plain = run(["--provider", "local"], home)
        check("provider filter text output", plain.returncode == 0
              and "local/my-local" in plain.stdout and "openai/gpt-5.2" not in plain.stdout, plain.stdout)
        check("plain output omits secrets", "must-not-appear" not in plain.stdout)
        check("plain output includes pricing cache compat and limits",
              "cost=500000/1500000/100000/200000uUSD/M" in plain.stdout
              and "cache=300/3600s" in plain.stdout
              and "compat={\"supportsDeveloperRole\": false" in plain.stdout
              and "limits={\"maxRequestBytes\": 1000000" in plain.stdout, plain.stdout)

        bad = run(["--bogus"], home)
        check("unknown flag exits 2", bad.returncode == 2)

        config.write_text("{")
        broken = run(["--json"], home)
        check("invalid JSON fails closed", broken.returncode == 1 and "models catalog error" in broken.stderr, broken.stderr)

        config.unlink()
        config.symlink_to(home / "missing.json")
        linked = run(["--json"], home)
        check("symlink refused", linked.returncode == 1 and "models catalog error" in linked.stderr, linked.stderr)

        config.unlink()
        config.write_text(json.dumps({
            "providers": {
                "local": {
                    "baseUrl": "http://127.0.0.1:1234/v1",
                    "api": "openai-completions",
                    "models": [{"id": "my-local", "contextWindow": 32768, "maxTokens": 4096, "input": ["text", "image"], "inputLimits": {"maxRequestBytes": 1000000}, "promptCache": {"short": 300, "long": 3600}, "cost": {"input": 0.5, "output": 1.5}}],
                }
            }
        }))
        user_config = home / "harness" / "config.json"
        user_config.write_text(json.dumps({"provider": "local", "model": "my-local"}))
        user_config.chmod(0o600)
        ws = home / "ws"
        ws.mkdir()
        env = cli_env(home, remove=("HARNESS_PROVIDER",))
        rpc = run_process([BIN, "rpc", "--no-session"], cwd=ws, env=env,
                          input=json.dumps({"id": "s", "type": "get_state"}) + "\n",
                          timeout=30, text=True)
        rows = json_lines(rpc.stdout)
        check("custom provider starts through RPC", rpc.returncode == 0 and rows
              and rows[0]["success"] and rows[0]["data"]["model"]["id"] == "my-local",
              (rpc.returncode, rpc.stdout, rpc.stderr))
        models_rpc = run_process([BIN, "rpc", "--no-session"], cwd=ws, env=env,
                                 input=json.dumps({"id": "m", "type": "get_available_models"}) + "\n",
                                 timeout=30, text=True)
        model_rows = json_lines(models_rpc.stdout)
        available = model_rows[0]["data"]["models"] if model_rows and model_rows[0].get("success") else []
        local_meta = [row for row in available if row["id"] == "my-local"]
        check("RPC available models include capability metadata", len(local_meta) == 1
              and local_meta[0]["source"] == "models.json"
              and local_meta[0]["maxRequestBytes"] == 1000000
              and local_meta[0]["promptCache"] == {"short": 300, "long": 3600}
              and local_meta[0]["imageInput"], local_meta)
        header = home / "harness" / "providers" / "local.header"
        check("custom provider header is private", header.exists()
              and (header.stat().st_mode & 0o777) == 0o600
              and header.read_text() == "Authorization: Bearer local\n")

        # Explicit online catalog refresh, offline use, validation, and clear.
        with running_http_server(CatalogHandler) as server:
            url = f"http://127.0.0.1:{server.server_address[1]}/catalog.json"
            refreshed = run(["--refresh", url], home)
            check("explicit catalog refresh", refreshed.returncode == 0
                  and refreshed.stdout.strip() == "models cache refreshed", (refreshed.stdout, refreshed.stderr))
            cache = home / "harness" / "models-cache.json"
            check("cache file private", cache.exists() and (cache.stat().st_mode & 0o777) == 0o600)
            listed = run(["--provider", "cached", "--json"], home)
            rows = json.loads(listed.stdout) if listed.returncode == 0 else []
            check("refreshed catalog available", any(row["id"] == "remote-model" and row["contextWindow"] == 64000
                                                      and row["reasoning"] for row in rows), listed)
            CatalogHandler.body = b'{"providers":{"cached":{"models":[{"id":"broken","maxTokens":0}]}}}'
            bad = run(["--refresh", url], home)
            check("invalid refresh fails closed and keeps cache", bad.returncode == 1
                  and "refresh failed" in bad.stderr and cache.exists()
                  and "remote-model" in cache.read_text(), bad)
            CatalogHandler.body = b'{"providers":{"cached":{"models":[{"id":"remote-model","contextWindow":64000,"maxTokens":8000,"reasoning":true}]}}}'
        offline = run(["--provider", "cached", "--json"], home)
        rows = json.loads(offline.stdout) if offline.returncode == 0 else []
        check("refreshed catalog works offline", any(row["id"] == "remote-model" for row in rows), offline)
        # Cache precedence: bundled < cache < user models.json.
        config.write_text(json.dumps({"providers": {"cached": {"models": [
            {"id": "remote-model", "contextWindow": 32000, "maxTokens": 4000}]}}}))
        merged = run(["--provider", "cached", "--json"], home)
        rows = json.loads(merged.stdout)
        check("user models.json overrides cache", rows[0]["contextWindow"] == 32000
              and rows[0]["source"] == "models.json", rows)
        config.unlink()
        cleared = run(["--clear-cache"], home)
        check("cache clears", cleared.returncode == 0 and cleared.stdout.strip() == "models cache cleared"
              and not cache.exists(), cleared)
        gone = run(["--provider", "cached", "--json"], home)
        check("cleared cache no longer listed", gone.returncode == 1
              and gone.stdout == "" and "unknown provider 'cached'" in gone.stderr, gone)

        # Key-scoped OpenRouter model listing refresh.
        openrouter_body = json.dumps({"data": [
            {"id": "openai/gpt-test", "name": "GPT Test", "context_length": 128000,
             "top_provider": {"max_completion_tokens": 8192},
             "supported_parameters": ["temperature", "reasoning"],
             "architecture": {"input_modalities": ["text", "image"]},
             "pricing": {"prompt": "0.000001", "completion": "0.000002",
                         "input_cache_read": "0.0000005",
                         "input_cache_write": "0.0000007"}},
            {"id": "plain-model", "context_length": 32000},
        ]}).encode()
        CatalogHandler.serve_path = "/openrouter/models"
        CatalogHandler.body = openrouter_body
        CatalogHandler.authorizations.clear()
        with running_http_server(CatalogHandler) as or_server:
            or_url = f"http://127.0.0.1:{or_server.server_address[1]}/openrouter/models"
            or_env = {"OPENROUTER_API_KEY": "or-secret-key", "HARNESS_OPENROUTER_MODELS_URL": or_url}
            refreshed = run(["--refresh-openrouter"], home, or_env)
            check("openrouter refresh exits 0", refreshed.returncode == 0
                  and refreshed.stdout.strip() == "openrouter models cache refreshed", (refreshed.stdout, refreshed.stderr))
            check("openrouter request is key scoped",
                  CatalogHandler.authorizations == ["Bearer or-secret-key"], CatalogHandler.authorizations)
            cache = home / "harness" / "models-cache.json"
            check("openrouter cache private", cache.exists() and (cache.stat().st_mode & 0o777) == 0o600)
            check("openrouter temporary header removed",
                  not (home / "harness" / ".openrouter-refresh.header").exists())
            listed = run(["--provider", "openrouter", "--json"], home)
            rows = {row["id"]: row for row in json.loads(listed.stdout)} if listed.returncode == 0 else {}
            first = rows.get("openai/gpt-test")
            check("openrouter metadata mapped", first is not None
                  and first["contextWindow"] == 128000 and first["maxTokens"] == 8192
                  and first["reasoning"] and first["imageInput"]
                  and first["cost"] == {"inputMicrosPerMillion": 1000000,
                                        "outputMicrosPerMillion": 2000000,
                                        "cacheReadMicrosPerMillion": 500000,
                                        "cacheWriteMicrosPerMillion": 700000}, first)
            check("openrouter optional top_provider handled",
                  rows.get("plain-model", {}).get("contextWindow") == 32000
                  and rows.get("plain-model", {}).get("maxTokens") == 16384, rows.get("plain-model"))
            check("openrouter key not exposed", "or-secret-key" not in listed.stdout and "or-secret-key" not in listed.stderr)
            missing = run(["--refresh-openrouter"], home, {"HARNESS_OPENROUTER_MODELS_URL": or_url})
            check("openrouter refresh requires key", missing.returncode == 1
                  and "openrouter models refresh failed" in missing.stderr
                  and "openai/gpt-test" in cache.read_text(), missing)
            CatalogHandler.body = b'{"data":[{"id":"broken","context_length":10}]}'
            malformed = run(["--refresh-openrouter"], home, or_env)
            check("openrouter malformed refresh keeps cache", malformed.returncode == 1
                  and "openai/gpt-test" in cache.read_text(), malformed)
            conflict = run(["--refresh-openrouter", "--clear-cache"], home, or_env)
            check("openrouter conflicting flags exit 2", conflict.returncode == 2, conflict)

    print("models integration: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
