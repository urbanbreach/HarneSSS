#!/usr/bin/env python3
import fcntl
import hashlib
import json
import os
from functools import partial
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time

from harness_support import expect, isolated_env, run_process, save_evidence

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
TMP = tempfile.TemporaryDirectory(prefix="harnes-extension-cli-", dir="/tmp")
ROOT = Path(TMP.name)
CONFIG = ROOT / "config home with spaces"
ENV = isolated_env(ROOT, config="config home with spaces",
                   base={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"})
CHECKS = []
save = partial(save_evidence, EVIDENCE)


def run(*args, env=None):
    return run_process([BIN, *args], cwd=ROOT, env=env or ENV, timeout=10)


def ok(result, code=0):
    return expect(result, code, formatter=lambda detail: detail)


def ext_cmd(action, *args, env=None, code=0):
    return ok(run("extension", action, *args, "--json", env=env), code)


def fixture(extension_id, version, content, project=False, schema=None):
    source = ROOT / ("project sources" if project else "sources") / f"{extension_id} {version} with spaces"
    source.mkdir(parents=True, exist_ok=True)
    entry = source / "plugin binary"
    entry.write_bytes(content)
    manifest = source / "manifest.json"
    row = {
        "id": extension_id,
        "version": version,
        "api_version": 1,
        "entry_point": "bin/plugin binary",
        "capabilities": ["echo"],
        "permissions": [],
        "dependencies": [],
        "sha256": hashlib.sha256(content).hexdigest(),
        "config_schema": schema or {"type": "object", "properties": {"query": {"type": "string"}}},
    }
    manifest.write_text(json.dumps(row, separators=(",", ":")))
    return entry, manifest, row


def lock():
    return json.loads((CONFIG / "harness/extensions/lock.json").read_text())


def start(*args, env=None):
    return subprocess.Popen(
        [BIN, *args], cwd=ROOT, env=env or ENV,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )


def process_details(root_pid):
    rows = {}
    proc = Path("/proc")
    if not proc.exists():
        return []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            text = (entry / "stat").read_text()
            fields = text[text.rfind(")") + 2:].split()
            rows[int(entry.name)] = {"ppid": int(fields[1]), "pgid": int(fields[2])}
        except (FileNotFoundError, ProcessLookupError, IndexError, ValueError):
            continue
    selected = {}
    frontier = [root_pid]
    while frontier:
        pid = frontier.pop()
        if pid in selected or pid not in rows:
            continue
        selected[pid] = rows[pid]
        frontier.extend(child for child, row in rows.items() if row["ppid"] == pid)
    details = []
    for pid, row in selected.items():
        try:
            wchan = Path(f"/proc/{pid}/wchan").read_text().strip()
        except FileNotFoundError:
            wchan = ""
        try:
            syscall = int(Path(f"/proc/{pid}/syscall").read_text().split()[0])
        except (FileNotFoundError, IndexError, ValueError):
            syscall = None
        details.append(dict(row, pid=pid, wchan=wchan, syscall=syscall))
    return details


def stop(process):
    if process is None:
        return
    groups = {row["pgid"] for row in process_details(process.pid)}
    try:
        groups.add(os.getpgid(process.pid))
    except ProcessLookupError:
        pass
    for group in groups:
        if group <= 0 or group == os.getpgrp():
            continue
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=5)


def wait_for_flock(process):
    started = time.monotonic()
    if not sys.platform.startswith("linux"):
        time.sleep(0.25)
        assert process.poll() is None, "mutation did not wait for the active call"
        return {"proof": "observation-window", "observed_seconds": time.monotonic() - started}
    deadline = started + 5
    details = []
    while time.monotonic() < deadline:
        details = process_details(process.pid)
        for row in details:
            if row["syscall"] == 73 or "flock" in row["wchan"]:
                return {
                    "proof": "linux-flock-syscall",
                    "pid": row["pid"],
                    "syscall": row["syscall"],
                    "wchan": row["wchan"],
                    "observed_seconds": time.monotonic() - started,
                }
        if process.poll() is not None:
            break
        time.sleep(0.01)
    raise AssertionError(f"mutation did not block in flock: {details}")


def wait_for_payload(path, expected, process):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.exists() and path.read_text() == expected:
            return
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            raise AssertionError((process.args, process.returncode, stdout, stderr))
        time.sleep(0.01)
    raise AssertionError(f"plugin did not mark active call: {path}")


def guard_probe(exclusive):
    path = CONFIG / "harness/extensions/guard.lock"
    with path.open("rb") as stream:
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(stream, operation | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(stream, fcntl.LOCK_UN)
        return True


def active_mutation(action):
    extension_id = f"hang{action}"
    payload = f"active-{action}"
    marker = ROOT / f"{action} call marker"
    release = ROOT / f"{action} release"
    content = (Path(__file__).parent / "fixtures/hang_plugin.py").read_text()
    content = content.replace('TEST_MARKER = ""', f'TEST_MARKER = "{marker}"').replace('TEST_RELEASE = ""', f'TEST_RELEASE = "{release}"').encode()
    entry, manifest, _ = fixture(extension_id, "1.0.0", content)
    ext_cmd("install", manifest, entry)
    guard_path = CONFIG / "harness/extensions/guard.lock"
    assert stat.S_IMODE(guard_path.stat().st_mode) == 0o600
    call = start("extension", "call", extension_id, "echo", "echo", payload, "--json")
    mutation = None
    try:
        wait_for_payload(marker, payload, call)
        assert guard_probe(exclusive=False), "active call does not hold a shared guard"
        assert not guard_probe(exclusive=True), "active call permits an exclusive mutation"
        mutation = start("extension", action, extension_id, "--json")
        wait_proof = wait_for_flock(mutation)
        assert mutation.poll() is None, f"{action} did not wait for the active call"
        release.write_text("release\n")
        call_stdout, call_stderr = call.communicate(timeout=5)
        assert call.returncode == 0, (call.args, call.returncode, call_stdout, call_stderr)
        assert json.loads(call_stdout)["payload"] == payload
        mutation_stdout, mutation_stderr = mutation.communicate(timeout=5)
        assert mutation.returncode == 0, (mutation.args, mutation.returncode, mutation_stdout, mutation_stderr)
        assert guard_probe(exclusive=True), "guard remained locked after both processes exited"
        rows = lock()["extensions"]
        if action == "disable":
            row = next(row for row in rows if row["manifest"]["id"] == extension_id)
            assert row["enabled"] is False
            blocked = ok(run("extension", "call", extension_id, "echo", "echo", "blocked", "--json"), 1)
            assert b"disabled or untrusted" in blocked.stderr
            ext_cmd("remove", extension_id)
        else:
            assert all(row["manifest"]["id"] != extension_id for row in rows)
            assert not (CONFIG / "harness/extensions" / extension_id).exists()
        save(f"extension-active-{action}.json", json.dumps({
            "action": action,
            "call_payload_verified": payload,
            "shared_guard_held": True,
            "exclusive_guard_refused_during_call": True,
            "mutation_wait": wait_proof,
            "mutation_completed_after_call": True,
            "guard_released_after_processes_exit": True,
        }, indent=2).encode() + b"\n")
        CHECKS.append(f"{action} waits for an active installed call before taking effect")
    finally:
        stop(call)
        stop(mutation)


try:
    missing = ok(run("extension", "discover", "--json", env=dict(ENV, HARNESS_MANAGER=str(ROOT / "missing-manager"))), 1)
    assert b"harness-manager is unavailable" in missing.stderr
    empty = ok(run("extension", "discover", "--json"))
    assert json.loads(empty.stdout) == {"format_version": 1, "extensions": []}
    direct = subprocess.run([BIN + "-manager", "discover", "--json"], cwd=ROOT, env=ENV, capture_output=True, timeout=10)
    assert direct.returncode == 0 and json.loads(direct.stdout) == json.loads(empty.stdout)
    top_list = ok(run("list", "--json"))
    assert json.loads(top_list.stdout) == json.loads(empty.stdout)
    alias_usage = run("config")
    canonical_usage = run("extension", "config")
    assert alias_usage.returncode == canonical_usage.returncode == 2
    assert alias_usage.stderr == canonical_usage.stderr
    alias_missing = run("uninstall", "missing", "--json")
    canonical_missing = run("extension", "remove", "missing", "--json")
    assert alias_missing.returncode == canonical_missing.returncode == 1
    assert alias_missing.stderr == canonical_missing.stderr
    assert run("update").returncode == 2
    CHECKS.append("delegate failure, direct manager, and top-level extension aliases agree")

    # A real manager-spawned non-web entry receives only the fixed minimal
    # environment; inherited provider keys and HARNESS_* paths are scrubbed.
    marker = ROOT / "extension-env-dump"
    script = f"#!/bin/sh\nenv > \"{marker}\"\n".encode()
    entry, manifest, _ = fixture("env-scrub", "1.0.0", script)
    scrub_env = dict(
        ENV,
        HARNESS_MANAGER=BIN + "-manager",
        HARNESS_CORE=BIN,
        OPENAI_API_KEY="scrub-canary",
        HARNESS_RECURSION_MARKER="should-not-leak",
    )
    ext_cmd("install", manifest, entry, env=scrub_env)
    process = start("extension", "call", "env-scrub", "echo", "echo", "x", "--json", env=scrub_env)
    try:
        process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        stop(process)
        raise
    finally:
        stop(process)
    env_text = marker.read_text()
    assert "OPENAI_API_KEY" not in env_text and "HARNESS_MANAGER=" not in env_text, env_text
    assert "HARNESS_CORE" not in env_text and "HARNESS_RECURSION_MARKER" not in env_text, env_text
    assert "PATH=/usr/bin:/bin" in env_text and "HOME=/nonexistent" in env_text, env_text
    marker.unlink()
    ext_cmd("remove", "env-scrub")
    CHECKS.append("non-web manager-spawned entries receive the scrubbed environment")

    entry_v1, manifest_v1, row_v1 = fixture("echo", "1.0.0", b"version-one")
    installed = ext_cmd("install", manifest_v1, entry_v1)
    installed_lock = json.loads(installed.stdout)
    assert installed_lock["extensions"][0]["manifest"]["id"] == "echo"
    assert installed_lock["extensions"][0]["enabled"] is True
    assert installed_lock["extensions"][0]["trusted"] is True
    lock_path = CONFIG / "harness/extensions/lock.json"
    entry_path = CONFIG / "harness/extensions/echo/1.0.0/bin/plugin binary"
    assert entry_path.read_bytes() == b"version-one"
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(entry_path.stat().st_mode) == 0o700
    CHECKS.append("install with spaces and private modes")

    before = (lock_path.stat().st_ino, entry_path.stat().st_ino, lock_path.read_bytes())
    ext_cmd("install", manifest_v1, entry_v1)
    after = (lock_path.stat().st_ino, entry_path.stat().st_ino, lock_path.read_bytes())
    assert before == after
    CHECKS.append("identical reinstall preserves inode and bytes")

    ok(run("extension", "disable", "echo", "--json"))
    assert lock()["extensions"][0]["enabled"] is False
    ok(run("extension", "enable", "echo", "--json"))
    assert lock()["extensions"][0]["enabled"] is True
    doctor = ok(run("extension", "doctor", "--json"))
    assert json.loads(doctor.stdout) == {"ok": True, "issues": []}
    CHECKS.append("enable disable and healthy doctor")

    entry_v2, manifest_v2, row_v2 = fixture("echo", "2.0.0", b"version-two")
    bad_row = dict(row_v2)
    bad_row["sha256"] = "0" * 64
    manifest_v2.write_text(json.dumps(bad_row))
    ext_cmd("update", manifest_v2, entry_v2, code=1)
    assert lock()["extensions"][0]["manifest"]["version"] == "1.0.0"
    assert entry_path.read_bytes() == b"version-one"
    manifest_v2.write_text(json.dumps(row_v2))
    ext_cmd("update", manifest_v2, entry_v2)
    assert lock()["extensions"][0]["manifest"]["version"] == "2.0.0"
    assert entry_path.read_bytes() == b"version-one"
    save("extension-lock-v2.json", lock_path.read_bytes())
    CHECKS.append("bad update rolls back and good update preserves old version")

    entry_conflict, manifest_conflict, _ = fixture("echo", "2.0.0", b"conflict")
    ext_cmd("update", manifest_conflict, entry_conflict, code=1)
    current_entry = CONFIG / "harness/extensions/echo/2.0.0/bin/plugin binary"
    assert current_entry.read_bytes() == b"version-two"
    missing_entry, missing_manifest, _ = fixture("missing", "1.0.0", b"missing")
    ext_cmd("update", missing_manifest, missing_entry, code=1)
    CHECKS.append("immutable conflict and missing update are rejected")

    # Deterministically replace the source manifest immediately after its first
    # close. The update must install the first verified snapshot, not reopen the
    # pathname and install the replacement. The interposer is test-only and is
    # inherited through the real core -> manager delegate boundary.
    swap_v1_entry, swap_v1_manifest, _ = fixture("swap", "1.0.0", b"swap-one")
    ext_cmd("install", swap_v1_manifest, swap_v1_entry)
    swap_v2_entry, swap_v2_manifest, _ = fixture("swap", "2.0.0", b"swap-two")
    _, swap_v3_manifest, _ = fixture("swap", "3.0.0", b"swap-two")
    swap_v3_bytes = swap_v3_manifest.read_bytes()
    with tempfile.TemporaryDirectory(prefix="harnes-swap-", dir="/tmp") as swap_tmp:
        interposer = Path(swap_tmp) / "swap.so"
        compiled = subprocess.run([
            "/usr/bin/clang", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror",
            str(Path(__file__).parent / "fixtures/extension_update_swap.c"),
            "-o", str(interposer), "-ldl",
        ], capture_output=True, timeout=30)
        assert compiled.returncode == 0, compiled.stderr
        swap_env = dict(
            ENV,
            LD_PRELOAD=str(interposer),
            HARNESS_SWAP_TARGET=str(swap_v2_manifest),
            HARNESS_SWAP_REPLACEMENT=str(swap_v3_manifest),
        )
        updated = ext_cmd("update", swap_v2_manifest, swap_v2_entry, env=swap_env)
        swap_row = next(row for row in lock()["extensions"] if row["manifest"]["id"] == "swap")
        installed_v2_manifest = CONFIG / "harness/extensions/swap/2.0.0/manifest.json"
        installed_v2_entry = CONFIG / "harness/extensions/swap/2.0.0/bin/plugin binary"
        assert swap_v2_manifest.read_bytes() == swap_v3_bytes and not swap_v3_manifest.exists()
        assert swap_row["manifest"]["version"] == "2.0.0"
        assert json.loads(installed_v2_manifest.read_text())["version"] == "2.0.0"
        assert installed_v2_entry.read_bytes() == b"swap-two"
        assert not (CONFIG / "harness/extensions/swap/3.0.0").exists()
        save("extension-update-snapshot.json", updated.stdout)
    ext_cmd("remove", "swap")
    CHECKS.append("update installs the identity-checked snapshot across a deterministic pathname swap")

    project_entry, project_manifest, _ = fixture("project", "1.0.0", b"project", project=True)
    ext_cmd("install", project_manifest, project_entry, "--project", code=1)
    assert all(row["manifest"]["id"] != "project" for row in lock()["extensions"])
    ext_cmd("install", project_manifest, project_entry, "--project", "--trust-project")
    project_row = next(row for row in lock()["extensions"] if row["manifest"]["id"] == "project")
    assert project_row["trusted"] is True
    CHECKS.append("project install requires explicit trust")

    echo_plugin = os.environ.get("HARNES_ECHO_PLUGIN")
    if echo_plugin:
        plugin_bytes = Path(echo_plugin).read_bytes()
        blood_entry, blood_manifest, _ = fixture("bloodecho", "1.0.0", plugin_bytes)
        ext_cmd("install", blood_manifest, blood_entry)
        called = ok(run("extension", "call", "bloodecho", "echo", "echo", "hello-from-cli", "--json"))
        response = json.loads(called.stdout)
        assert response["version"] == 1 and response["id"] == 1 and response["ok"] is True
        assert response["payload"] == "hello-from-cli" and response["error"] == ""
        save("extension-blood-call.json", called.stdout)
        ok(run("extension", "disable", "bloodecho", "--json"))
        disabled = ok(run("extension", "call", "bloodecho", "echo", "echo", "blocked", "--json"), 1)
        assert b"disabled or untrusted" in disabled.stderr
        ok(run("extension", "enable", "bloodecho", "--json"))
        blood_binary = CONFIG / "harness/extensions/bloodecho/1.0.0/bin/plugin binary"
        blood_binary.write_bytes(b"tampered")
        mismatch = ok(run("extension", "call", "bloodecho", "echo", "echo", "blocked", "--json"), 1)
        assert b"SHA-256 mismatch" in mismatch.stderr
        blood_binary.write_bytes(plugin_bytes)
        ok(run("extension", "call", "bloodecho", "echo", "echo", "restored", "--json"))
        CHECKS.append("installed Blood plugin executes only while enabled, trusted, and hash-pinned")

    active_mutation("disable")
    active_mutation("remove")

    project_binary = CONFIG / "harness/extensions/project/1.0.0/bin/plugin binary"
    project_binary.write_bytes(b"corrupt")
    before_doctor = lock_path.read_bytes()
    corrupted = ok(run("extension", "doctor", "--json"), 1)
    report = json.loads(corrupted.stdout)
    assert report["ok"] is False and any("SHA-256" in issue for issue in report["issues"])
    assert project_binary.read_bytes() == b"corrupt" and lock_path.read_bytes() == before_doctor
    save("extension-doctor-corrupt.json", corrupted.stdout)
    project_binary.write_bytes(b"project")
    ok(run("extension", "doctor", "--json"))
    CHECKS.append("doctor reports without repairing files or lock")

    secret_entry, secret_manifest, _ = fixture("secret", "1.0.0", b"secret", schema={"token": {"default": "do-not-store"}})
    rejected = ext_cmd("install", secret_manifest, secret_entry, code=1)
    assert b"do-not-store" not in rejected.stdout + rejected.stderr + lock_path.read_bytes()
    root_entry, root_manifest, root_row = fixture("rootsecret", "1.0.0", b"root-secret")
    root_row["token"] = "do-not-store"
    root_manifest.write_text(json.dumps(root_row, separators=(",", ":")))
    root_rejected = ext_cmd("install", root_manifest, root_entry, code=1)
    assert b"do-not-store" not in root_rejected.stdout + root_rejected.stderr + lock_path.read_bytes()
    assert all(row["manifest"]["id"] != "rootsecret" for row in lock()["extensions"])
    traversal_entry, traversal_manifest, traversal_row = fixture("traversal", "1.0.0", b"traversal")
    traversal_row["entry_point"] = "../escape"
    traversal_manifest.write_text(json.dumps(traversal_row))
    ext_cmd("install", traversal_manifest, traversal_entry, code=1)
    CHECKS.append("credential schemas and traversal are rejected without leakage")

    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "minLength": 1, "maxLength": 128},
            "timeout_ms": {"type": "integer", "minimum": 1, "maximum": 60000},
            "mode": {"type": "string", "enum": ["a", "b"]},
            "enabled": {"type": "boolean"},
        },
        "required": ["base_url"],
        "additionalProperties": False,
    }
    cfg_entry, cfg_manifest, _ = fixture("cfgtest", "1.0.0", b"cfg-entry", schema=config_schema)
    ext_cmd("install", cfg_manifest, cfg_entry)
    schema_out = ok(run("extension", "config", "cfgtest", "--schema")).stdout.decode()
    assert "base_url string 1..128 required" in schema_out and "mode enum: a|b" in schema_out
    unset_out = ok(run("extension", "config", "cfgtest")).stdout.decode()
    assert "base_url=(unset)" in unset_out and "timeout_ms=(unset)" in unset_out
    set_out = ok(run("extension", "config", "cfgtest", "base_url=http://127.0.0.1:9", "timeout_ms=50", "mode=b", "enabled=true")).stdout.decode()
    assert "base_url=http://127.0.0.1:9" in set_out and "enabled=true" in set_out
    cfg_path = CONFIG / "harness/extension-config/cfgtest.json"
    assert cfg_path.exists() and stat.S_IMODE(cfg_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(cfg_path.parent.stat().st_mode) == 0o700
    saved_cfg = cfg_path.read_bytes()
    cfg_json = json.loads(ok(run("extension", "config", "cfgtest", "--json")).stdout)
    assert cfg_json["values"]["timeout_ms"] == 50 and cfg_json["fields"][0]["required"] is True
    rows = ok(run("extension", "config-rows")).stdout.decode()
    assert "cfgtest\tenabled\tboolean\ttrue\t1\t0\tboolean\t" in rows
    assert ok(run("extension", "config-cycle", "cfgtest", "enabled")).stdout == b"false\n"
    assert ok(run("extension", "config-cycle", "cfgtest", "mode")).stdout == b"a\n"
    assert ok(run("extension", "config-cycle", "cfgtest", "base_url"), 1).stderr
    before_reject = cfg_path.read_bytes()
    rejected_cfg = ok(run("extension", "config", "cfgtest", "timeout_ms=999999"), 2)
    assert rejected_cfg.stderr and cfg_path.read_bytes() == before_reject
    ok(run("extension", "config", "cfgtest", "--reset"))
    assert not cfg_path.exists()
    ok(run("extension", "config", "cfgtest", "timeout_ms=5"), 1)
    assert not cfg_path.exists()
    ok(run("extension", "config", "cfgtest", "base_url=http://127.0.0.1:9"))
    cfg_path.write_text("{bad")
    corrupt = ok(run("extension", "config", "cfgtest"), 1)
    assert corrupt.stderr and b"{bad" not in corrupt.stderr
    rows_invalid = ok(run("extension", "config-rows")).stdout.decode()
    assert "cfgtest\tinvalid\tinvalid\tinvalid config\t0\t0\t" in rows_invalid
    ok(run("extension", "config", "cfgtest", "--reset"))
    ext_cmd("remove", "cfgtest")
    CHECKS.append("strict plugin config CLI renders validates cycles resets and fails closed")

    if echo_plugin:
        ext_cmd("remove", "bloodecho")
    ext_cmd("remove", "project")
    assert not (CONFIG / "harness/extensions/project").exists()
    ext_cmd("remove", "echo")
    assert json.loads(ok(run("extension", "discover", "--json")).stdout)["extensions"] == []
    CHECKS.append("remove and final discover")

    save("extension-integration.json", json.dumps({"ok": True, "checks": CHECKS}, indent=2).encode() + b"\n")
    print(f"ok: {len(CHECKS)} extension CLI checks")
finally:
    TMP.cleanup()
