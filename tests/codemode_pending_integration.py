#!/usr/bin/env python3
"""Code Mode pending namespace catalog, prelude, and routing checks."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODEMODE = Path(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "harness-codemode")).resolve()

PENDING_MESSAGE = "pending namespace {name} is connecting; retry after extension tools register"


def run(ws: Path, runtime: Path, code: str, *extra: str, timeout: int = 60) -> subprocess.CompletedProcess:
    env = {**os.environ, "PWD": str(ws)}
    return subprocess.run(
        [str(CODEMODE), "--workspace", str(ws), "--code", code, "--runtime", str(runtime), "--json", *extra],
        env=env, capture_output=True, text=True, timeout=timeout,
    )


def value(proc: subprocess.CompletedProcess):
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    payload = json.loads(proc.stdout)
    assert payload.get("ok") is True, payload
    return payload["value"]


def pending_row(name: str, description: str = "Lab extension namespace") -> dict:
    return {"name": name, "description": description, "parameters": "{}", "exposure": "codemode", "pending": True}


def real_row(name: str, description: str) -> dict:
    return {
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": {"x": {"type": "string"}}},
        "idempotent": False,
    }


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-codemode-pending-") as temporary:
        ws = Path(temporary)
        runtime = ws / "fake-runtime"
        catalog_path = ws / "catalog.json"
        calls_path = ws / "calls.jsonl"
        runtime.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "args = sys.argv[1:]\n"
            f"catalog_path = {str(catalog_path)!r}\n"
            f"calls_path = {str(calls_path)!r}\n"
            "if args and args[0] == 'list':\n"
            "    sys.stdout.write(open(catalog_path).read())\n"
            "    raise SystemExit(0)\n"
            "if len(args) >= 2 and args[0] == 'tool':\n"
            "    name = args[1]\n"
            "    payload = json.loads(args[2]) if len(args) > 2 else {}\n"
            "    with open(calls_path, 'a') as handle:\n"
            "        handle.write(json.dumps({'tool': name, 'args': payload}) + '\\n')\n"
            "    if name == 'ext__lab__run':\n"
            "        print(json.dumps({'content': 'ran:' + payload.get('x', ''), 'uncertain': False}))\n"
            "        raise SystemExit(0)\n"
            "    print(json.dumps({'error': 'unsupported tool ' + name}))\n"
            "    raise SystemExit(0)\n"
            "raise SystemExit(2)\n"
        )
        runtime.chmod(runtime.stat().st_mode | stat.S_IXUSR)
        calls_path.write_text("")

        def recorded_calls() -> list[dict]:
            text = calls_path.read_text().strip()
            return [json.loads(line) for line in text.splitlines()] if text else []

        def set_catalog(rows: list[dict]) -> None:
            catalog_path.write_text(json.dumps(rows))

        # ---- pending namespace catalog behavior -------------------------
        set_catalog([pending_row("lab")])
        found = value(run(ws, runtime, "return searchTools('lab');"))
        assert len(found) == 1, found
        assert found[0]["name"] == "lab" and found[0]["namespace"] == "lab", found
        assert found[0]["pending"] is True and found[0].get("status") == "connecting", found
        assert "parameters" not in found[0], found
        connecting = value(run(ws, runtime, "return searchTools('connecting');"))
        assert [row["name"] for row in connecting] == ["lab"], connecting

        namespace = value(run(ws, runtime, "return describeNamespace('lab');"))
        assert namespace == {
            "name": "lab",
            "description": "Lab extension namespace",
            "pending": True,
            "status": "connecting",
            "tools": [],
        }, namespace
        assert value(run(ws, runtime, "return describeNamespace('missing') === null;")) is True

        described = value(run(ws, runtime, "return describeTool('lab');"))
        assert described["name"] == "lab" and described["namespace"] == "lab", described
        assert described["pending"] is True and described["status"] == "connecting", described
        assert described["parameters"] == {}, described
        assert described["idempotent"] is False, described
        assert value(run(ws, runtime, "return ALL_TOOLS.map(t => t.name);")) == []

        # Dotted pending namespace keeps its raw token namespace.
        set_catalog([pending_row("scripts.lab", "Scripts lab helper")])
        dotted = value(run(ws, runtime, "return [searchTools('scripts.lab')[0].namespace, describeNamespace('scripts.lab').pending];"))
        assert dotted == ["scripts.lab", True], dotted

        # ---- prelude and host routing retryable errors ------------------
        set_catalog([pending_row("lab")])
        calls_path.write_text("")
        wrapper = value(run(
            ws, runtime,
            "const kind = typeof tools.lab;\n"
            "const meta = [tools.lab.pending, tools.lab.status, tools.lab.namespace];\n"
            "let direct = null;\n"
            "try { tools.lab(); } catch (e) { direct = String(e && e.message ? e.message : e); }\n"
            "try { tools['lab'](); } catch (e) { /* expected */ }\n"
            "return {kind, meta, direct};",
        ))
        assert wrapper == {
            "kind": "function",
            "meta": [True, "connecting", "lab"],
            "direct": PENDING_MESSAGE.format(name="lab"),
        }, wrapper

        calls_path.write_text("")
        tool_error = value(run(
            ws, runtime,
            "let msg = null; try { tool('lab', {}); } catch (e) { msg = String(e && e.message ? e.message : e); } return msg;",
        ))
        assert tool_error == PENDING_MESSAGE.format(name="lab"), tool_error
        assert recorded_calls() == [], recorded_calls()

        calls_path.write_text("")
        result = value(run(ws, runtime, "return toolResult('lab', {});"))
        assert result["ok"] is False and result["isError"] is True, result
        assert result["error"] == PENDING_MESSAGE.format(name="lab"), result
        assert recorded_calls() == [], recorded_calls()

        calls_path.write_text("")
        ext_error = value(run(
            ws, runtime,
            "let msg = null; try { tool('ext__lab__run', {x:'a'}); } catch (e) { msg = String(e && e.message ? e.message : e); } return msg;",
        ))
        assert ext_error == PENDING_MESSAGE.format(name="lab"), ext_error
        assert recorded_calls() == [], recorded_calls()

        # ---- strict pending validation failures fall back to empty catalog
        invalid_catalogs = [
            ([{"name": "lab", "description": "x", "parameters": "{}", "pending": "yes"}], "non-bool pending"),
            ([{"name": "has space", "description": "x", "parameters": "{}", "pending": True}], "whitespace name"),
            ([pending_row(".")], "dot name"),
            ([pending_row("a" * 129)], "oversized name"),
            ([pending_row("lab", "")], "empty description"),
            ([pending_row("lab", "   \t")], "whitespace description"),
            ([pending_row("lab", "x" * 4097)], "oversized description"),
        ]
        for rows, label in invalid_catalogs:
            set_catalog(rows)
            rejected = value(run(ws, runtime, "return [searchTools('lab').length, describeNamespace('lab') === null, ALL_TOOLS.length];"))
            assert rejected == [0, True, 0], (label, rejected)

        # ---- real tools shadow pending namespace ------------------------
        set_catalog([pending_row("lab"), real_row("ext__lab__run", "Run lab")])
        searched = value(run(ws, runtime, "return searchTools('lab');"))
        assert len(searched) == 1, searched
        assert searched[0]["name"] == "ext__lab__run" and searched[0]["namespace"] == "ext.lab", searched
        assert searched[0]["pending"] is False, searched

        ext_ns = value(run(ws, runtime, "return describeNamespace('ext.lab');"))
        assert ext_ns["name"] == "ext.lab" and ext_ns["pending"] is False, ext_ns
        assert [tool["name"] for tool in ext_ns["tools"]] == ["ext__lab__run"], ext_ns
        lab_ns = value(run(ws, runtime, "return describeNamespace('lab');"))
        assert lab_ns["name"] == "lab" and lab_ns["pending"] is False, lab_ns
        assert [tool["name"] for tool in lab_ns["tools"]] == ["ext__lab__run"], lab_ns

        assert value(run(ws, runtime, "return describeTool('lab') === null;")) is True
        real_tool = value(run(ws, runtime, "return describeTool('ext__lab__run');"))
        assert real_tool["pending"] is False and real_tool["namespace"] == "ext.lab", real_tool
        assert real_tool["parameters"]["properties"]["x"]["type"] == "string", real_tool
        assert value(run(ws, runtime, "return ALL_TOOLS.map(t => t.name);")) == ["ext__lab__run"]

        calls_path.write_text("")
        shadowed = value(run(
            ws, runtime,
            "const called = ext.lab.run({x:'hi'});\n"
            "return {called, toolKind: typeof tools.lab, all: ALL_TOOLS.map(t => t.name)};",
        ))
        assert shadowed == {"called": "ran:hi", "toolKind": "undefined", "all": ["ext__lab__run"]}, shadowed
        assert [call["tool"] for call in recorded_calls()] == ["ext__lab__run"], recorded_calls()

        # Pending row named like the real namespace is also shadowed.
        set_catalog([pending_row("ext.lab"), real_row("ext__lab__run", "Run lab")])
        shadowed_named = value(run(ws, runtime, "return [searchTools('lab').map(t => t.name), describeNamespace('ext.lab').pending];"))
        assert shadowed_named == [["ext__lab__run"], False], shadowed_named

        # Dotted real extension names normalize to the same ext namespace.
        set_catalog([pending_row("lab"), real_row("ext.lab__run", "Run lab")])
        dotted_shadow = value(run(ws, runtime, "return [searchTools('lab').map(t => [t.name, t.namespace]), describeNamespace('ext.lab').pending];"))
        assert dotted_shadow == [[["ext.lab__run", "ext.lab"]], False], dotted_shadow

        # ---- durable async pending call surfaces retryable HostFailure --
        set_catalog([pending_row("lab")])
        calls_path.write_text("")
        session = "pending-session"
        suspended = run(ws, runtime, "return await toolResultAsync('lab', {});", "--session", session, "--yes")
        assert suspended.returncode == 0, (suspended.stdout, suspended.stderr)
        suspended_payload = json.loads(suspended.stdout)
        assert suspended_payload.get("suspended") is True, suspended_payload
        resumed = subprocess.run(
            [str(CODEMODE), "--workspace", str(ws), "--resume", session, "--runtime", str(runtime), "--json", "--yes"],
            env={**os.environ, "PWD": str(ws)}, capture_output=True, text=True, timeout=60,
        )
        resumed_value = value(resumed)
        assert resumed_value["ok"] is False and resumed_value["isError"] is True, resumed_value
        assert resumed_value["error"] == PENDING_MESSAGE.format(name="lab"), resumed_value
        assert recorded_calls() == [], recorded_calls()

    print("ok: codemode pending namespace checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
