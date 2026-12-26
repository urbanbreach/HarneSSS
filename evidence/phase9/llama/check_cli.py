#!/usr/bin/env python3
"""Verify `harness local ...` manager CLI routes against the offline fixture."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

MANAGER = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/p9bin/harness-manager").resolve()
FIXTURE = Path(__file__).resolve().parent / "fixture_server.py"


def check(label: str, condition: bool, detail: object = "") -> None:
    if not condition:
        raise AssertionError(f"{label}: {detail!r}")
    print(f"ok: {label}")


def run(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(MANAGER), "local", *args], env=env, capture_output=True, text=True, timeout=20)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="bllama-cli-") as raw:
        tmp = Path(raw)
        reqs = tmp / "requests.json"
        proc = subprocess.Popen([sys.executable, str(FIXTURE), "levels", str(reqs)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            port = int(proc.stdout.readline().strip())
            url = f"http://127.0.0.1:{port}"
            listed = run(["list", "--url", url, "--json"])
            check("local list exits 0", listed.returncode == 0, listed.stderr)
            rows = json.loads(listed.stdout)
            ids = [row["id"] for row in rows["models"]]
            check("local list includes loaded and autoloadable entries", "qwen3-8b" in ids and "llama-3" in ids, rows)
            qwen = next(row for row in rows["models"] if row["id"] == "qwen3-8b")
            check("local list labels source and context", qwen["kind"] == "preset" and qwen["label"] == "preset"
                  and qwen["contextWindow"] == 8192, qwen)
            props = run(["props", "qwen3-8b", "--url", url, "--json"])
            check("local props exits 0", props.returncode == 0, props.stderr)
            thinking = json.loads(props.stdout)["thinking"]
            check("local props reports thinking support", thinking["reasoning"] and thinking["format"] == "chat-template"
                  and thinking["levels"] == ["off", "minimal", "low", "high"], thinking)
            selected = run(["select", "gemma-4", "--url", url, "--json"])
            check("local select loads and selects model", selected.returncode == 0
                  and json.loads(selected.stdout)["model"] == "gemma-4", (selected.stdout, selected.stderr))
            search = run(["search", "--registry", url, "qwen", "--json"])
            check("local search lists registry GGUF models", search.returncode == 0
                  and json.loads(search.stdout)[0]["id"] == "acme/qwen3-8b-GGUF", search)
            details = run(["details", "--registry", url, "acme/qwen3-8b-GGUF", "--json"])
            check("local details reports quantizations", details.returncode == 0
                  and json.loads(details.stdout)["quantizations"][0] == {"name": "Q4_K_M", "size": 1200}, details)
            keyed = run(["list", "--url", url, "--json"], env={**os.environ, "LLAMA_API_KEY": "testkey"})
            check("local list with API key exits 0", keyed.returncode == 0, keyed.stderr)
            recorded = json.loads(reqs.read_text(encoding="utf-8"))
            keyed_requests = [row for row in recorded if row["authorization"] == "Bearer testkey"]
            check("local API key uses private header transport", len(keyed_requests) >= 2
                  and all("testkey" not in json.dumps(row.get("body", "")) for row in recorded), recorded)
            bad = run(["bogus"])
            check("local unknown command exits 2", bad.returncode == 2, bad.stderr)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        print("llama.cpp local CLI: all checks passed")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
