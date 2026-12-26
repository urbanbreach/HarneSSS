#!/usr/bin/env python3
"""Offline Code Mode helper checks against the vendored Psychoscript runtime."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import time
from pathlib import Path

from harness_support import check, isolated_env, run_process

ROOT = Path(__file__).resolve().parent.parent
CODEMODE = Path(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "harness-codemode")).resolve()
RUNTIME = Path(sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "harness-tool")).resolve()


def run(ws: Path, *args: str, timeout: int = 60, extra_env: dict | None = None):
    env = {**os.environ, "PWD": str(ws), **(extra_env or {})}
    return run_process([CODEMODE, "--workspace", str(ws), *args], env=env, timeout=timeout)


def payload_of(result, default=None):
    return json.loads(result.stdout) if result.returncode == 0 else default


def value_of(result, default=None):
    return payload_of(result, default)["value"] if result.returncode == 0 else default


def runtime(*args, env, timeout=60):
    return run_process([RUNTIME, *args], env=env, timeout=timeout)


def write_model_config(path, selections):
    path.write_text(json.dumps({"format_version": 1, "profile": "recommended",
                                "selections": selections, "plugins": []}, separators=(",", ":")))
    path.chmod(0o600)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-codemode-") as temporary:
        ws = Path(temporary)
        (ws / "LICENSE").write_text("MIT\n")
        result = run(ws, "--code", "return 42;", "--json")
        check("basic return", result.returncode == 0 and json.loads(result.stdout)["ok"] is True
              and json.loads(result.stdout)["value"] == 42.0, result)
        result = run(ws, "--code", "1 + 2", "--json")
        check("final expression result", result.returncode == 0
              and json.loads(result.stdout)["value"] == 3.0, result)
        result = run(ws, "--code", "return await Promise.resolve(42);", "--json")
        check("top-level await", result.returncode == 0
              and json.loads(result.stdout)["value"] == 42.0, result)
        language_cases = [
            ("async function promise", "async function f(){ return await Promise.resolve(9); } return await f();", 9.0),
            ("classes inheritance static getter", "class A { constructor(){this.x=1} get y(){return this.x+1} static s(){return 5} } class B extends A { constructor(){super(); this.x=4} } return new B().y + A.s();", 10.0),
            ("generator yield resume", "function* g(){ const x = yield 1; yield x+1; } const it=g(); const a=it.next().value; const b=it.next(10).value; return a*100+b;", 111.0),
            ("promise all", "const [a,b]=await Promise.all([Promise.resolve(1), Promise.resolve(2)]); return a+b;", 3.0),
            ("map iteration", "const m=new Map([['a',1],['b',2]]); let s=0; for (const [k,v] of m) s+=v; return s;", 3.0),
            ("set dedup iteration", "const s=new Set([1,2,2,3]); return [...s].length;", 3.0),
            ("typed arrays and dataview", "const i=new Int16Array([-1,300]); const d=new DataView(new ArrayBuffer(4)); d.setUint16(0, 0x1234); return i[1] + d.getUint16(0);", 4960.0),
            ("buffer encoding", "return Buffer.from('hello').toString('base64');", "aGVsbG8="),
            ("json parse and stringify", "const o=JSON.parse('{\"a\":[1,2]}'); return JSON.stringify(o.a);", "[1,2]"),
            ("regex flags replace", "return 'AbC'.replace(/b/i, 'x');", "AxC"),
            ("error values and finally", "let x=0; try { x=1; throw new Error('x'); } catch(e) { x+=e instanceof Error ? 2 : 99; } finally { x+=4; } return x;", 7.0),
            ("thrown object catch", "try { throw {code: 7}; } catch (e) { return e.code; }", 7.0),
        ]
        hostile_cases = [
            ("no fetch", "return typeof fetch;", "undefined"),
            ("no process", "return typeof process;", "undefined"),
            ("no timers", "return typeof setTimeout + ':' + typeof setInterval;", "undefined:undefined"),
            ("no DOM", "return typeof window + ':' + typeof document;", "undefined:undefined"),
            ("no WebAssembly", "return typeof WebAssembly;", "undefined"),
            ("no ambient globals", "return Object.getOwnPropertyNames(globalThis).length;", 0.0),
            ("require fs blocked", "try { require('fs'); return 'loaded'; } catch (e) { return 'blocked'; }", "blocked"),
            ("require http blocked", "try { require('http'); return 'loaded'; } catch (e) { return 'blocked'; }", "blocked"),
            ("require child_process blocked", "try { require('child_process'); return 'loaded'; } catch (e) { return 'blocked'; }", "blocked"),
            ("dynamic import blocked", "try { await import('fs'); return 'loaded'; } catch (e) { return 'blocked'; }", "blocked"),
            ("eval undefined", "return typeof eval;", "undefined"),
            ("Function constructor blocked", "try { return Function('return 1')(); } catch (e) { return 'blocked'; }", "blocked"),
            ("prototype constructor escape blocked", "try { return ({}).constructor.constructor('return typeof process')(); } catch (e) { return 'blocked'; }", "blocked"),
        ]
        for prefix, cases in (("language", language_cases), ("hostile", hostile_cases)):
            for label, code, expected in cases:
                result = run(ws, "--code", code, "--json")
                payload = payload_of(result, {})
                check(f"{prefix}: {label}", result.returncode == 0 and payload.get("value") == expected, result)
        check("hostile probes created no workspace files",
              sorted(path.name for path in ws.iterdir()) == [".harness", "LICENSE"]
              and list((ws / ".harness").iterdir()) == [], sorted(path.name for path in ws.iterdir()))
        result = run(ws, "--code", "log('hello'); return {a: 1, b: [true, null, 'x']};", "--json")
        payload = json.loads(result.stdout)
        check("structured value and log hygiene", result.returncode == 0 and payload["value"] == {"a": 1.0, "b": [True, None, "x"]}
              and b"[codemode] hello\n" in result.stderr, result)
        result = run(ws, "--code", "return tool('bread', {path:'LICENSE'});", "--runtime", str(RUNTIME))
        check("tool bread round trip", result.returncode == 0 and result.stdout == b"MIT\n", result)
        result = run(ws, "--code", "return tool('bwrite', {path:'out.txt',content:'hi'});", "--runtime", str(RUNTIME))
        check("tool write denied without --yes", result.returncode == 1 and not (ws / "out.txt").exists(), result)
        result = run(ws, "--code", "return tool('bwrite', {path:'out.txt',content:'hi'});", "--runtime", str(RUNTIME), "--yes")
        check("tool write approved with --yes", result.returncode == 0 and (ws / "out.txt").read_text() == "hi", result)
        result = run(ws, "--script", str(ws / "missing.js"), "--json")
        check("missing script error", result.returncode == 1 and result.stdout == b"")
        script = ws / "script.js"
        script.write_text("const x = 2; return tool('bread', {path: 'LICENSE'}) + x;\n")
        result = run(ws, "--script", str(script), "--runtime", str(RUNTIME))
        check("script file", result.returncode == 0 and result.stdout == b"MIT\n2\n", result)
        result = run(ws, "--code", "return missingGlobal;", "--json")
        check("syntax/runtime error structured", result.returncode == 1 and json.loads(result.stderr)["ok"] is False, result)
        result = run(ws, "--code", "return tool('bread', {path:'../outside'});", "--runtime", str(RUNTIME))
        check("tool permission path enforced", result.returncode != 0, result)
        result = run(ws, "--code", "while (true) {}", "--timeout-ms", "100", "--json", timeout=15)
        check("bounded infinite loop", result.returncode == 1 and json.loads(result.stderr)["ok"] is False, result)
        result = run(ws, "--code", "let i=0; while (true) { i++; }", "--max-steps", "1000", "--json", timeout=15)
        check("explicit step budget", result.returncode == 1 and json.loads(result.stderr)["ok"] is False, result)
        result = run(ws, "--code", "return tool('bread', {path:'LICENSE'}) + tool('bread', {path:'LICENSE'});",
                     "--runtime", str(RUNTIME), "--max-tool-calls", "1", "--json")
        check("tool-call cap enforced", result.returncode == 1
              and b"tool call limit exceeded" in result.stderr, result)
        leftovers = list((ws / ".harness").glob("codemode-counter-*"))
        check("tool-call counter cleaned", leftovers == [], leftovers)
        result = run(ws, "--code", "return toolResult('bread', {path:'LICENSE'});", "--runtime", str(RUNTIME), "--json")
        tr = value_of(result, {})
        check("structured toolResult full result access", result.returncode == 0
              and tr.get("ok") is True and tr.get("isError") is False
              and tr.get("content") == [{"type": "text", "text": "MIT\n"}]
              and "uncertain" in tr and "error" in tr, result)
        result = run(ws, "--code", "return toolResult('bwrite', {path:'denied.txt',content:'x'});",
                     "--runtime", str(RUNTIME), "--json")
        denied = value_of(result, {})
        check("structured toolResult captures denial", result.returncode == 0
              and denied.get("ok") is False and denied.get("isError") is True, result)
        result = run(ws, "--code", "return image('LICENSE', 'text/plain');", "--json")
        img = value_of(result, {})
        check("image helper returns structured image marker", result.returncode == 0
              and img == {"type": "image", "mimeType": "text/plain", "source": "LICENSE"}, result)
        result = run(ws, "--code", "return text({a: 1});", "--json")
        check("text helper stringifies structured value", result.returncode == 0
              and value_of(result) == '{"a":1.0}', result)
        result = run(ws, "--code", "return ALL_TOOLS.map(t => t.name).sort();",
                     "--runtime", str(RUNTIME), "--json")
        names = value_of(result, [])
        check("ALL_TOOLS exposes built-in catalog", result.returncode == 0
              and {"bread", "blist", "bwrite", "bshell"}.issubset(names), names)
        result = run(ws, "--code", "return searchTools('read');", "--runtime", str(RUNTIME), "--json")
        found = value_of(result, [])
        check("searchTools finds matching tool metadata", result.returncode == 0
              and len(found) == 1 and found[0]["name"] == "bread"
              and found[0]["namespace"] == "tools", found)
        result = run(ws, "--code", "return describeTool('bread');", "--runtime", str(RUNTIME), "--json")
        described = value_of(result, {})
        check("describeTool returns full schema", result.returncode == 0
              and described["name"] == "bread" and described["namespace"] == "tools"
              and described["parameters"]["properties"]["path"]["type"] == "string", described)
        result = run(ws, "--code", "return describeNamespace('tools');", "--runtime", str(RUNTIME), "--json")
        namespace_meta = value_of(result, {})
        check("describeNamespace groups tools", result.returncode == 0
              and namespace_meta["name"] == "tools"
              and {"bread", "bshell"}.issubset({t["name"] for t in namespace_meta["tools"]}),
              namespace_meta)
        result = run(ws, "--code", "return describeTool('missing') === null;",
                     "--runtime", str(RUNTIME), "--json")
        check("unknown tool resolves null", result.returncode == 0
              and value_of(result) is True, result)
        result = run(ws, "--code", "return api('bread', {path:'LICENSE'});",
                     "--runtime", str(RUNTIME), "--json")
        api_result = value_of(result, {})
        check("api(name, args) returns structured result", result.returncode == 0
              and api_result.get("ok") is True
              and api_result.get("content") == [{"type": "text", "text": "MIT\n"}], api_result)
        result = run(ws, "--code", "return api('bread').name;", "--runtime", str(RUNTIME), "--json")
        check("api(name) returns tool descriptor", result.returncode == 0
              and value_of(result) == "bread", result)
        result = run(ws, "--code", "console.log('captured'); return 1;")
        check("console capture surfaced", result.returncode == 0 and b"captured" in result.stderr
              and result.stdout == b"1.0\n", result)
        large = run(ws, "--code", 'let s=""; for (let i=0;i<100000;i++) s+="x"; return s;')
        marker = b"[output truncated:"
        check("large output bounded", large.returncode == 0 and len(large.stdout) < 60000
              and marker in large.stdout, (large.returncode, len(large.stdout), large.stderr))
        prefix = b"full output: "
        path_start = large.stdout.find(prefix)
        if path_start >= 0:
            path_end = large.stdout.find(b"]", path_start)
            full_path = Path(large.stdout[path_start + len(prefix):path_end].decode())
            check("full large output file exists",
                  full_path.is_file() and len(full_path.read_text()) >= 100000, full_path)
            check("full output file mode 0600",
                  (full_path.stat().st_mode & 0o777) == 0o600, oct(full_path.stat().st_mode))
        else:
            check("full large output file exists", False, "marker missing")
        linked = ws / "linked"
        linked.mkdir()
        outside = ws / "outside"
        outside.mkdir()
        (linked / ".harness").symlink_to(outside, target_is_directory=True)
        result = run(linked, "--code", "return 1;", "--json")
        check("symlinked .harness rejected", result.returncode == 1 and list(outside.iterdir()) == [], result)
        result = run(ws, "--code", "store('alpha', {n: 1}); return load('alpha');", "--json")
        stored = value_of(result, {})
        store_file = ws / ".harness" / "codemode-store" / "default.json"
        check("store/load within a run", result.returncode == 0 and stored == {"n": 1.0}
              and store_file.is_file() and json.loads(store_file.read_text()) == {"alpha": {"n": 1.0}}, result)
        check("branch store file mode 0600",
              (store_file.stat().st_mode & 0o777) == 0o600, oct(store_file.stat().st_mode))
        result = run(ws, "--code", "return load('alpha').n;", "--json")
        check("store persists across runs", result.returncode == 0
              and value_of(result) == 1.0, result)
        result = run(ws, "--code", "store('featureOnly', 'yes'); return load('featureOnly');",
                     "--branch", "feature", "--json")
        check("store writes non-default branch", result.returncode == 0
              and value_of(result) == "yes"
              and (ws / ".harness" / "codemode-store" / "feature.json").is_file(), result)
        result = run(ws, "--code", "return load('featureOnly') === undefined;", "--json")
        check("branches are isolated", result.returncode == 0
              and value_of(result) is True, result)
        result = run(ws, "--code", "return load('featureOnly');", "--branch", "feature", "--json")
        check("non-default branch reloads", result.returncode == 0
              and value_of(result) == "yes", result)
        result = run(ws, "--code",
                     "store('alpha', 9); const seen = load('alpha'); store('alpha', undefined);"
                     " return [seen, load('alpha') === undefined];", "--json")
        payload = value_of(result, [])
        check("pending store overrides and deletes", result.returncode == 0
              and payload == [9.0, True]
              and "alpha" not in json.loads(store_file.read_text()), payload)
        result = run(ws, "--json", "--code", "try { store('', 1); return 'no'; } catch (e) { return 'blocked'; }")
        check("empty store key rejected", result.returncode == 0
              and value_of(result) == "blocked", result)
        result = run(ws, "--json", "--code", "try { store('ok', 1); return 'no'; } catch (e) { return 'blocked'; }",
                     "--branch", "../escape")
        check("invalid branch rejected", result.returncode == 2 and result.stdout == b"", result)
        result = run(ws, "--code", "store('rollback', 1); throw new Error('boom');", "--json")
        after_failure = run(ws, "--code", "return load('rollback') === undefined;", "--json")
        check("failed run discards pending store", result.returncode == 1
              and after_failure.returncode == 0 and value_of(after_failure) is True
              and list((ws / ".harness").glob("codemode-pending-*")) == [], (result, after_failure))
        result = run(ws, "--code",
                     "try { store('fn', function(){}); return 'no'; } catch (e) { return 'blocked'; }",
                     "--json")
        check("non-JSON store value rejected", result.returncode == 0
              and value_of(result) == "blocked", result)
        corrupt = ws / ".harness" / "codemode-store" / "corrupt.json"
        corrupt.write_text("{bad")
        result = run(ws, "--code", "return load('alpha');", "--branch", "corrupt", "--json")
        check("corrupt branch store fails closed", result.returncode == 1
              and b"branch store file is invalid" in result.stderr, result)
        outside = ws / "outside-store"
        outside.mkdir()
        (outside / "branch.json").write_text('{"alpha": "outside"}')
        link_branch = ws / ".harness" / "codemode-store" / "linked.json"
        link_branch.symlink_to(outside / "branch.json")
        result = run(ws, "--code", "return load('alpha');", "--branch", "linked", "--json")
        check("symlinked branch store fails closed", result.returncode == 1
              and b"branch store file is invalid" in result.stderr, result)
        linked_store = ws / "linked-store"
        linked_store.symlink_to(outside, target_is_directory=True)
        result = run(ws, "--code", "return load('alpha');", "--store-dir", "linked-store", "--json")
        check("symlinked store directory fails closed", result.returncode == 1
              and b"store directory is unsafe or unavailable" in result.stderr, result)

        result = run(ws, "--code", "return 1;", "--workspace", "relative", "--json")
        check("relative workspace rejected", result.returncode == 2 and result.stdout == b"")

        sibling_env = {"PATH": "/usr/bin:/bin", "HOME": str(ws / "sibling-home"),
                       "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
        sibling = run_process([CODEMODE, "--workspace", str(ws), "--code",
                               "return tool('bread', {path:'LICENSE'});", "--json"],
                              cwd=ws, env=sibling_env, timeout=60)
        check("default runtime resolves fixed sibling outside PATH",
              sibling.returncode == 0 and value_of(sibling) == "MIT\n", sibling)
        secret = "codemode-secret-value-987"
        result = run(ws, "--yes", "--code",
                     f"api('bwrite',{{path:'secret.txt',content:{json.dumps(secret)}}}); "
                     "return tool('bread',{path:'secret.txt'});", "--json",
                     extra_env={"HARNESS_TEST_API_KEY": secret})
        audit = ws / ".harness" / "codemode-audit.ndjson"
        audit_text = audit.read_text() if audit.is_file() else ""
        check("tool output and audit redact environment secrets",
              result.returncode == 0
              and value_of(result) == "[REDACTED]"
              and secret.encode() not in result.stdout + result.stderr
              and secret not in audit_text
              and audit.is_file() and stat.S_IMODE(audit.stat().st_mode) == 0o600,
              (result, audit_text))
        check("audit records safe tool metadata",
              '"tool":"bread"' in audit_text and '"status":"ok"' in audit_text, audit_text)
        timeout_run = run(ws, "--yes", "--timeout-ms", "500", "--code",
                          "return toolResult('bshell',{command:'sleep 10 & echo $! > child.pid; wait'});",
                          "--runtime", str(RUNTIME), "--json", timeout=20)
        pid_file = ws / "child.pid"
        child_alive = False
        child_pid = 0
        if pid_file.is_file():
            child_pid = int(pid_file.read_text().strip())
            time.sleep(0.1)
            child_alive = Path(f"/proc/{child_pid}").exists()
            if child_alive:
                try:
                    os.kill(child_pid, 9)
                except OSError:
                    pass
        timeout_payload = payload_of(timeout_run, {})
        timeout_value = timeout_payload.get("value", {})
        check("timeout aborts host tool and cleans process tree",
              timeout_run.returncode == 0 and timeout_value.get("isError") is True
              and timeout_value.get("uncertain") is True
              and "timed out" in str(timeout_value.get("error", ""))
              and not child_alive, (timeout_run, child_pid, child_alive))

        model_root = ws / "model-tool-home"
        model_home = model_root / "home"
        model_config = model_root / "config"
        model_state = model_root / "state"
        model_workspace = model_root / "workspace"
        for path in (model_home, model_config / "harness/installer", model_state, model_workspace):
            path.mkdir(parents=True, exist_ok=True)
        model_env = isolated_env(model_root)
        selections = [
            {"capability": "search", "backend": "native"},
            {"capability": "find", "backend": "native"},
            {"capability": "json", "backend": "native"},
            {"capability": "pick", "backend": "native"},
            {"capability": "diff", "backend": "native"},
            {"capability": "codemode", "backend": "native"},
            {"capability": "web-search", "backend": "off"},
        ]
        config_path = model_config / "harness/installer/config.json"
        write_model_config(config_path, selections)
        listed = runtime("list", "--workspace", str(model_workspace), "--json", env=model_env, timeout=30)
        catalog = payload_of(listed, [])
        check("codemode model schema appears when installer enables it",
              listed.returncode == 0 and any(item.get("name") == "codemode" for item in catalog), listed)
        called = runtime("tool", "codemode", json.dumps({"code": "1+1"}),
                         "--workspace", str(model_workspace), "--yes", "--json", env=model_env)
        payload = payload_of(called, {})
        check("codemode model tool runs confined script through helper sibling",
              called.returncode == 0 and payload.get("ok") is True and payload.get("value") == 2.0,
              (called.returncode, called.stdout, called.stderr))
        denied = runtime("tool", "codemode", json.dumps({"code": "1+1"}),
                         "--workspace", str(model_workspace), "--json", env=model_env)
        check("codemode model tool requires approval",
              denied.returncode == 3 and b"permission denied" in denied.stdout,
              (denied.returncode, denied.stdout, denied.stderr))
        selections[5]["backend"] = "off"
        write_model_config(config_path, selections)
        disabled_list = runtime("list", "--workspace", str(model_workspace), "--json", env=model_env, timeout=30)
        disabled_catalog = payload_of(disabled_list, [])
        check("codemode model schema is gated off by installer selection",
              disabled_list.returncode == 0 and not any(item.get("name") == "codemode" for item in disabled_catalog),
              disabled_list)
        disabled = runtime("tool", "codemode", json.dumps({"code": "1+1"}),
                           "--workspace", str(model_workspace), "--yes", "--json", env=model_env)
        check("disabled codemode tool fails closed",
              disabled.returncode == 2 and b"disabled by configuration" in disabled.stdout,
              (disabled.returncode, disabled.stdout, disabled.stderr))
        durable = ws / "durable"
        durable.mkdir()
        (durable / "LICENSE").write_text("durable-ok\n")
        suspended = run(durable, "--code", "return await apiAsync('bread', {path:'LICENSE'});", "--runtime", str(RUNTIME), "--json", "--yes", "--session", "s1")
        suspended_payload = payload_of(suspended, {})
        side_path = durable / ".harness" / "codemode-sessions" / "default" / "s1.json"
        check("durable async host call suspends with session side file",
              suspended_payload.get("suspended") is True and suspended_payload.get("pending", [{}])[0].get("path") == "apiAsync"
              and side_path.exists() and (side_path.stat().st_mode & 0o777) == 0o600, (suspended, side_path))
        resumed = run(durable, "--resume", "s1", "--runtime", str(RUNTIME), "--json", "--yes")
        resumed_payload = payload_of(resumed, {})
        side_done = json.loads(side_path.read_text())
        check("durable async call resumes idempotently to completion",
              resumed.returncode == 0 and resumed_payload.get("value", {}).get("ok") is True
              and "durable-ok" in json.dumps(resumed_payload.get("value"))
              and side_done.get("status") == "done" and side_done.get("pending") == [], (resumed, side_done))
        parallel = run(durable, "--code", "return await Promise.all([apiAsync('bread', {path:'LICENSE'}), apiAsync('bread', {path:'LICENSE'})]);", "--runtime", str(RUNTIME), "--json", "--yes", "--session", "s2")
        parallel_payload = payload_of(parallel, {})
        parallel_resumed = run(durable, "--resume", "s2", "--runtime", str(RUNTIME), "--json", "--yes")
        parallel_resumed_payload = payload_of(parallel_resumed, {})
        check("parallel async host calls batch into one suspension and resume",
              parallel.returncode == 0 and parallel_payload.get("suspended") is True
              and len(parallel_payload.get("pending", [])) == 2
              and parallel_resumed.returncode == 0 and parallel_resumed_payload.get("ok") is True
              and len(parallel_resumed_payload.get("value", [])) == 2, (parallel, parallel_resumed))
        side_path.write_text(json.dumps({**side_done, "source_hash": "tampered"}))
        tampered = run(durable, "--resume", "s1", "--runtime", str(RUNTIME), "--json", "--yes")
        check("durable resume rejects tampered side-file hash", tampered.returncode != 0, tampered)
    print("ok: codemode integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
