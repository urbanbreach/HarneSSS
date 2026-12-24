#!/usr/bin/env python3
"""Built-binary checks for the thin launcher and exec agent runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("core", type=Path)
parser.add_argument("runtime", type=Path)
parser.add_argument("--output", type=Path)
args = parser.parse_args()
CORE = args.core.resolve()
RUNTIME = args.runtime.resolve()
ACP = CORE.parent / "harness-acp"
FLAG = "--harness-internal-runtime-delegate"
MARKER = "HARNESS_RUNTIME_DELEGATING"
ACP_FLAG = "--harness-internal-acp-delegate"
ACP_MARKER = "HARNESS_ACP_DELEGATING"
CHECKS = []


def check(name, condition, detail=None):
    if not condition:
        raise AssertionError(f"{name}: {detail!r}")
    CHECKS.append(name)
    print(f"ok: {name}")


def expected(result):
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    return result.returncode == 0 and not result.stderr and rows == [
        {"event": "text", "delta": "Reading"},
        {"event": "tool_result", "name": "read_file", "content": "MIT\n"},
        {"event": "text", "delta": "Done"},
        {"event": "done", "text": "Done"},
    ]


with tempfile.TemporaryDirectory(prefix="harness runtime integration ") as temporary:
    root = Path(temporary)
    workspace = root / "workspace with spaces"
    home = root / "home"
    config = root / "config"
    state = root / "state"
    for directory in (workspace, home, config, state):
        directory.mkdir()
    (workspace / "LICENSE").write_text("MIT\n")
    base = {key: value for key, value in os.environ.items() if not key.startswith("HARNESS_")}
    base.update({"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home),
                 "XDG_CONFIG_HOME": str(config), "XDG_STATE_HOME": str(state),
                 "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})

    def environment(**updates):
        env = base.copy()
        env.update({key: str(value) for key, value in updates.items()})
        return env

    def raw_environment(**updates):
        env = {os.fsencode(key): os.fsencode(value) for key, value in base.items()}
        env.update({os.fsencode(key): value if isinstance(value, bytes) else os.fsencode(str(value))
                    for key, value in updates.items()})
        return env

    def run(binary, arguments, env=None):
        return subprocess.run([str(binary), *map(str, arguments)], cwd=workspace,
                              env=env or base, capture_output=True, timeout=10)

    def run_with_input(binary, arguments, data, env=None):
        return subprocess.run([str(binary), *map(str, arguments)], cwd=workspace,
                              env=env or base, input=data, capture_output=True, timeout=10)

    def write_json(path, row, mode=0o600):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(row, separators=(",", ":")))
        path.chmod(mode)

    def curated_manifest(plugin):
        path = CORE.parent / "catalog" / "plugins" / plugin / "1.0.0" / "manifest.json"
        return json.loads(path.read_text())

    def plugin_pin(plugin):
        directory = CORE.parent / "catalog" / "plugins" / plugin / "1.0.0"
        manifest = directory / "manifest.json"
        entry = directory / "bin" / f"harness-{plugin}"
        return {"id": plugin, "version": "1.0.0",
                "sha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
                "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest()}

    def status(binary=CORE, env=None):
        return run(binary, ["status", "--json"], env)

    empty = status()
    check("empty status is real versioned JSON", empty.returncode == 0 and not empty.stderr and json.loads(empty.stdout) == {
        "name": "harness", "version": "0.1.0", "runtime": "blood", "status_version": 1,
        "installer": {"present": False, "profile": "", "capabilities": {}, "plugins": []},
        "extensions": [],
    })

    ask = ["ask", "--json", "--fake", "inspect"]
    core_ask = run(CORE, ask)
    check("launcher execs the real ask runtime", expected(core_ask),
          (core_ask.returncode, core_ask.stdout, core_ask.stderr))
    direct = run(RUNTIME, ask)
    check("runtime also supports direct unmarked invocation", expected(direct) and direct.stdout == core_ask.stdout)
    marked = run(RUNTIME, [FLAG, *ask], environment(**{MARKER: "1"}))
    check("runtime accepts exactly the legitimate marker pair", expected(marked) and marked.stdout == core_ask.stdout)

    for label, arguments, env in [
        ("environment marker", ["--version"], environment(**{MARKER: "1"})),
        ("argv marker", [FLAG, "--version"], base),
    ]:
        result = run(CORE, arguments, env)
        check(f"core refuses runtime {label}", result.returncode == 2 and b"recursive runtime delegate refused" in result.stderr)
    for label, arguments, env in [
        ("environment marker", ask, environment(**{MARKER: "1"})),
        ("argv marker", [FLAG, *ask], base),
    ]:
        result = run(RUNTIME, arguments, env)
        check(f"runtime refuses unpaired {label}", result.returncode == 2 and b"recursive runtime delegate refused" in result.stderr)

    for label, arguments, env in [
        ("environment marker", ["acp", "--fake"], environment(**{ACP_MARKER: "1"})),
        ("argv marker", [ACP_FLAG, "acp", "--fake"], base),
    ]:
        result = run(CORE, arguments, env)
        check(f"core refuses acp {label}", result.returncode == 2
              and result.stderr == b"harness: recursive acp delegate refused\n",
              (result.returncode, result.stderr))
    for label, arguments, env in [
        ("environment marker", ["acp", "--fake"], environment(**{ACP_MARKER: "1"})),
        ("argv marker", [ACP_FLAG, "acp", "--fake"], base),
    ]:
        result = run(ACP, arguments, env)
        check(f"acp adapter refuses unpaired {label}", result.returncode == 2
              and result.stderr == b"harness: recursive acp delegate refused\n",
              (result.returncode, result.stderr))

    initialize_line = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1}}\n'
    for label, binary in [("direct unmarked adapter", ACP), ("launcher acp hop", CORE)]:
        result = run_with_input(binary, ["acp", "--fake"], initialize_line)
        rows = result.stdout.splitlines()
        check(f"{label} initialize works over stdio",
              result.returncode == 0 and not result.stderr and len(rows) == 1
              and json.loads(rows[0]).get("jsonrpc") == "2.0"
              and json.loads(rows[0]).get("result", {}).get("protocolVersion") == 1
              and json.loads(rows[0]).get("result", {}).get("agentInfo") == {"name": "harness", "version": "0.1.0"},
              (result.returncode, result.stdout, result.stderr))

    hostile = run(CORE, ask, environment(HARNESS_RUNTIME=CORE))
    check("hostile core sibling cannot recurse", hostile.returncode == 2 and b"recursive runtime delegate refused" in hostile.stderr)
    missing = run(CORE, ask, environment(HARNESS_RUNTIME=root / "missing runtime"))
    check("missing absolute runtime has stable exit one", missing.returncode == 1 and missing.stderr == b"harness-runtime is unavailable\n")
    relative = run(CORE, ask, environment(HARNESS_RUNTIME="harness-runtime"))
    check("bare runtime override is refused", relative.returncode == 1 and relative.stderr == b"harness-runtime is unavailable\n")
    nonexecutable = root / "not executable"
    nonexecutable.write_text("not an executable")
    nonexecutable.chmod(0o600)
    denied = run(CORE, ask, environment(HARNESS_RUNTIME=nonexecutable))
    check("non-executable runtime is refused", denied.returncode == 1)

    bare_acp = run(CORE, ["acp", "--fake"], environment(HARNESS_ACP="harness-acp"))
    check("bare acp override is refused", bare_acp.returncode == 1
          and bare_acp.stderr == b"harness-acp is unavailable\n", (bare_acp.returncode, bare_acp.stderr))
    relative_acp = run(CORE, ["acp", "--fake"], environment(HARNESS_ACP="relative/harness-acp"))
    check("non-absolute acp override is refused", relative_acp.returncode == 1
          and relative_acp.stderr == b"harness-acp is unavailable\n", (relative_acp.returncode, relative_acp.stderr))
    denied_acp = run(CORE, ["acp", "--fake"], environment(HARNESS_ACP=nonexecutable))
    check("non-executable acp override is refused", denied_acp.returncode == 1
          and denied_acp.stderr == b"harness-acp is unavailable\n", (denied_acp.returncode, denied_acp.stderr))

    odd_runtime = root / "runtime = café"
    shutil.copy2(RUNTIME, odd_runtime)
    odd = run(CORE, ask, environment(HARNESS_RUNTIME=odd_runtime))
    check("absolute runtime path with spaces equals and Unicode works", expected(odd) and odd.stdout == core_ask.stdout)

    solo_dir = root / "core only"
    solo_dir.mkdir()
    solo = solo_dir / "harness"
    shutil.copy2(CORE, solo)
    version = run(solo, ["--version"])
    check("version is lazy and needs no runtime", version.returncode == 0 and version.stdout == b"harness 0.1.0\n")
    unavailable = run(solo, ask)
    check("ask without its runtime fails closed", unavailable.returncode == 1 and unavailable.stderr == b"harness-runtime is unavailable\n")
    acp_unavailable = run(solo, ["acp", "--fake"])
    check("acp without its adapter fails closed", acp_unavailable.returncode == 1
          and acp_unavailable.stderr == b"harness-acp is unavailable\n",
          (acp_unavailable.returncode, acp_unavailable.stderr))

    prompt_parts = ["prompt with spaces", "=", "café"]
    prompted = run(CORE, ["ask", "--json", "--fake", "--session", "args", *prompt_parts])
    prompt = " ".join(prompt_parts)
    log = state / "harness" / "sessions" / "args" / "session.log"
    found = log.exists() and prompt.encode() in log.read_bytes()
    check("exec preserves exact argument boundaries and UTF-8", expected(prompted) and found, prompt)

    for label, arguments in [
        ("duplicate JSON", ["resume", "--json", "--session", "args", "follow"]),
        ("duplicate resume", ["resume", "--resume", "--session", "args", "follow"]),
        ("missing prompt", ["resume", "--fake", "--session", "args"]),
        ("missing session", ["resume", "--fake", "follow"]),
    ]:
        result = run(CORE, arguments)
        check(f"resume rejects {label}", result.returncode == 2 and result.stderr.startswith(b"usage: harness "))

    for label, arguments in [
        ("option-like session value", ["resume", "--fake", "--session", "--json", "follow"]),
        ("option-like trailing prompt", ["resume", "--fake", "--session", "missing-trailing", "follow", "--json"]),
        ("option-like literal prompt", ["resume", "--fake", "--session", "missing-literal", "--", "--json"]),
    ]:
        result = run(CORE, arguments)
        check(f"resume accepts {label}", result.returncode == 1
              and result.stderr == b"session open failed or session state does not match --resume\n",
              (result.returncode, result.stdout, result.stderr))

    config_path = config / "harness" / "installer" / "config.json"
    selections = [{"capability": capability, "backend": backend} for capability, backend in [
        ("web-search", "off"), ("search", "ripgrep"), ("pick", "native"),
        ("json", "native"), ("find", "native"), ("diff", "native"),
    ]]
    write_json(config_path, {"format_version": 1, "profile": "custom", "selections": selections,
                             "plugins": [plugin_pin("web-search"), plugin_pin("echo")]})
    requested_result = status()
    requested = json.loads(requested_result.stdout)
    check("status separates requested plugins from an empty actual lock",
          requested_result.returncode == 0 and requested["installer"]["present"] is True
          and requested["installer"]["profile"] == "custom"
          and list(requested["installer"]["capabilities"]) == ["diff", "find", "json", "pick", "search", "web-search"]
          and [row["id"] for row in requested["installer"]["plugins"]] == ["echo", "web-search"]
          and requested["extensions"] == [])

    echo = curated_manifest("echo")
    echo["capabilities"] = ["z", "a"]
    echo["permissions"] = ["process", "fs.read"]
    web = curated_manifest("web-search")
    lock_path = config / "harness" / "extensions" / "lock.json"
    write_json(lock_path, {"format_version": 1, "extensions": [
        {"manifest": web, "enabled": False, "trusted": True},
        {"manifest": echo, "enabled": True, "trusted": False},
    ]})
    actual_result = status()
    actual = json.loads(actual_result.stdout)
    check("status canonically sorts actual state and string arrays",
          actual_result.returncode == 0 and not actual_result.stderr
          and [row["id"] for row in actual["extensions"]] == ["echo", "web-search"]
          and actual["extensions"][0]["capabilities"] == ["a", "z"]
          and actual["extensions"][0]["permissions"] == ["fs.read", "process"]
          and actual["extensions"][0]["enabled"] is True and actual["extensions"][0]["trusted"] is False
          and actual["extensions"][1]["enabled"] is False and actual["extensions"][1]["trusted"] is True)
    solo_status = status(solo, environment(HARNESS_RUNTIME=root / "missing runtime", HARNESS_MANAGER=root / "missing manager"))
    check("status needs neither runtime nor manager IPC", solo_status.returncode == 0 and solo_status.stdout == actual_result.stdout)

    config_path.chmod(0o644)
    bad_config = status()
    check("status rejects non-private installer config",
          bad_config.returncode == 1 and not bad_config.stdout
          and bad_config.stderr == b"harness: status state is invalid; run harness doctor\n")
    config_path.chmod(0o600)
    write_json(lock_path, {"format_version": 1, "extensions": [], "unknown": True})
    bad_lock = status()
    check("status rejects an invalid actual lock",
          bad_lock.returncode == 1 and not bad_lock.stdout
          and bad_lock.stderr == b"harness: status state is invalid; run harness doctor\n")

    capture = root / "exec-capture.json"
    script = root / "capture runtime = π"
    script.write_text(f"#!{sys.executable}\n" + """import json, os, sys
with open(os.environ["CAPTURE"], "w") as out:
    json.dump({"pid": os.getpid(), "argv": [os.fsencode(a).hex() for a in sys.argv],
               "raw": os.environb.get(b"RAW_ENTRY", b"").hex(),
               "marker": os.environ.get("HARNESS_RUNTIME_DELEGATING")}, out)
""")
    script.chmod(0o755)
    raw_env = raw_environment(HARNESS_RUNTIME=os.fsencode(script), CAPTURE=os.fsencode(capture), RAW_ENTRY=b"\xffraw")
    process = subprocess.Popen([os.fsencode(CORE), *map(os.fsencode, ask)], cwd=os.fsencode(workspace),
                               env=raw_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = process.communicate(timeout=10)
    record = json.loads(capture.read_text()) if capture.exists() else {}
    check("exec preserves PID UTF-8 argv and non-UTF-8 environment bytes",
          process.returncode == 0 and not out and not err and record.get("pid") == process.pid
          and [bytes.fromhex(value).decode() for value in record.get("argv", [])[1:]] == [FLAG, *ask]
          and record.get("raw") == b"\xffraw".hex() and record.get("marker") == "1", record)

    invalid_capture = root / "invalid-argv-capture.json"
    invalid_argv_env = raw_environment(HARNESS_RUNTIME=os.fsencode(script), CAPTURE=os.fsencode(invalid_capture))
    invalid_argv = subprocess.run([os.fsencode(CORE), b"ask", b"--json", b"--fake", b"\xff"],
                                  cwd=os.fsencode(workspace), env=invalid_argv_env,
                                  capture_output=True, timeout=10)
    check("launcher rejects non-UTF-8 argv instead of rewriting it",
          invalid_argv.returncode == 2 and not invalid_argv.stdout
          and invalid_argv.stderr == b"harness: arguments are not valid UTF-8\n"
          and not invalid_capture.exists(),
          (invalid_argv.returncode, invalid_argv.stdout, invalid_argv.stderr))
    direct_invalid = subprocess.run([os.fsencode(RUNTIME), b"ask", b"\xff"],
                                    cwd=os.fsencode(workspace), env=raw_environment(),
                                    capture_output=True, timeout=10)
    check("direct runtime also rejects non-UTF-8 argv",
          direct_invalid.returncode == 2 and not direct_invalid.stdout
          and direct_invalid.stderr == b"harness: arguments are not valid UTF-8\n",
          (direct_invalid.returncode, direct_invalid.stdout, direct_invalid.stderr))

    acp_invalid = subprocess.run([os.fsencode(CORE), b"acp", b"\xff"],
                                 cwd=os.fsencode(workspace), env=raw_environment(),
                                 capture_output=True, timeout=10)
    check("launcher rejects non-UTF-8 argv on the acp path",
          acp_invalid.returncode == 2 and not acp_invalid.stdout
          and acp_invalid.stderr == b"harness: arguments are not valid UTF-8\n",
          (acp_invalid.returncode, acp_invalid.stdout, acp_invalid.stderr))
    direct_acp_invalid = subprocess.run([os.fsencode(ACP), b"acp", b"\xff"],
                                        cwd=os.fsencode(workspace), env=raw_environment(),
                                        capture_output=True, timeout=10)
    check("direct acp adapter rejects non-UTF-8 argv",
          direct_acp_invalid.returncode == 2 and not direct_acp_invalid.stdout
          and direct_acp_invalid.stderr == b"harness: arguments are not valid UTF-8\n",
          (direct_acp_invalid.returncode, direct_acp_invalid.stdout, direct_acp_invalid.stderr))

    invalid_env = raw_environment(HARNESS_RUNTIME=b"/tmp/\xff")
    invalid = subprocess.run([os.fsencode(CORE), *map(os.fsencode, ask)], cwd=os.fsencode(workspace),
                             env=invalid_env, capture_output=True, timeout=10)
    check("non-UTF-8 runtime override is refused rather than ignored", invalid.returncode == 1)

report = {"ok": True, "checks": CHECKS}
if args.output:
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
print(f"ok: {len(CHECKS)} runtime launcher checks")
