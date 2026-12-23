#!/usr/bin/env python3
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
TMP = tempfile.TemporaryDirectory(prefix="harnes-extension-cli-", dir="/tmp")
ROOT = Path(TMP.name)
CONFIG = ROOT / "config home with spaces"
ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "HOME": str(ROOT / "home"),
    "XDG_CONFIG_HOME": str(CONFIG),
    "XDG_STATE_HOME": str(ROOT / "state"),
}
CHECKS = []


def run(*args, env=None):
    return subprocess.run([BIN, *args], cwd=ROOT, env=env or ENV, capture_output=True, timeout=10)


def save(name, data):
    if EVIDENCE:
        path = Path(EVIDENCE)
        path.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)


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


def ok(result, code=0):
    assert result.returncode == code, (result.args, result.returncode, result.stdout, result.stderr)
    return result


try:
    missing = ok(run("extension", "discover", "--json", env=dict(ENV, HARNESS_MANAGER=str(ROOT / "missing-manager"))), 1)
    assert b"harness-manager is unavailable" in missing.stderr
    empty = ok(run("extension", "discover", "--json"))
    assert json.loads(empty.stdout) == {"format_version": 1, "extensions": []}
    direct = subprocess.run([BIN + "-manager", "discover", "--json"], cwd=ROOT, env=ENV, capture_output=True, timeout=10)
    assert direct.returncode == 0 and json.loads(direct.stdout) == json.loads(empty.stdout)
    CHECKS.append("delegate failure and direct manager agree with empty discover")

    entry_v1, manifest_v1, row_v1 = fixture("echo", "1.0.0", b"version-one")
    installed = ok(run("extension", "install", str(manifest_v1), str(entry_v1), "--json"))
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
    ok(run("extension", "install", str(manifest_v1), str(entry_v1), "--json"))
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
    ok(run("extension", "update", str(manifest_v2), str(entry_v2), "--json"), 1)
    assert lock()["extensions"][0]["manifest"]["version"] == "1.0.0"
    assert entry_path.read_bytes() == b"version-one"
    manifest_v2.write_text(json.dumps(row_v2))
    ok(run("extension", "update", str(manifest_v2), str(entry_v2), "--json"))
    assert lock()["extensions"][0]["manifest"]["version"] == "2.0.0"
    assert entry_path.read_bytes() == b"version-one"
    save("extension-lock-v2.json", lock_path.read_bytes())
    CHECKS.append("bad update rolls back and good update preserves old version")

    entry_conflict, manifest_conflict, _ = fixture("echo", "2.0.0", b"conflict")
    ok(run("extension", "update", str(manifest_conflict), str(entry_conflict), "--json"), 1)
    current_entry = CONFIG / "harness/extensions/echo/2.0.0/bin/plugin binary"
    assert current_entry.read_bytes() == b"version-two"
    missing_entry, missing_manifest, _ = fixture("missing", "1.0.0", b"missing")
    ok(run("extension", "update", str(missing_manifest), str(missing_entry), "--json"), 1)
    CHECKS.append("immutable conflict and missing update are rejected")

    project_entry, project_manifest, _ = fixture("project", "1.0.0", b"project", project=True)
    ok(run("extension", "install", str(project_manifest), str(project_entry), "--project", "--json"), 1)
    assert all(row["manifest"]["id"] != "project" for row in lock()["extensions"])
    ok(run("extension", "install", str(project_manifest), str(project_entry), "--project", "--trust-project", "--json"))
    project_row = next(row for row in lock()["extensions"] if row["manifest"]["id"] == "project")
    assert project_row["trusted"] is True
    CHECKS.append("project install requires explicit trust")

    echo_plugin = os.environ.get("HARNES_ECHO_PLUGIN")
    if echo_plugin:
        plugin_bytes = Path(echo_plugin).read_bytes()
        blood_entry, blood_manifest, _ = fixture("bloodecho", "1.0.0", plugin_bytes)
        ok(run("extension", "install", str(blood_manifest), str(blood_entry), "--json"))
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
    rejected = ok(run("extension", "install", str(secret_manifest), str(secret_entry), "--json"), 1)
    assert b"do-not-store" not in rejected.stdout + rejected.stderr + lock_path.read_bytes()
    traversal_entry, traversal_manifest, traversal_row = fixture("traversal", "1.0.0", b"traversal")
    traversal_row["entry_point"] = "../escape"
    traversal_manifest.write_text(json.dumps(traversal_row))
    ok(run("extension", "install", str(traversal_manifest), str(traversal_entry), "--json"), 1)
    CHECKS.append("credential schemas and traversal are rejected without leakage")

    if echo_plugin:
        ok(run("extension", "remove", "bloodecho", "--json"))
    ok(run("extension", "remove", "project", "--json"))
    assert not (CONFIG / "harness/extensions/project").exists()
    ok(run("extension", "remove", "echo", "--json"))
    assert json.loads(ok(run("extension", "discover", "--json")).stdout)["extensions"] == []
    CHECKS.append("remove and final discover")

    save("extension-integration.json", json.dumps({"ok": True, "checks": CHECKS}, indent=2).encode() + b"\n")
    print(f"ok: {len(CHECKS)} extension CLI checks")
finally:
    TMP.cleanup()
