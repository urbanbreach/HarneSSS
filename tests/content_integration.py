#!/usr/bin/env python3
"""Focused end-to-end tests for the manager-only versioned content store.

Usage: python3 tests/content_integration.py ./harness

All state is isolated below /tmp. No network or real credentials are used.
"""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import stat
import struct
import subprocess
import sys
import tempfile
import time

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
MANAGER = BIN + "-manager"
TMP = tempfile.TemporaryDirectory(prefix="harnes-content-integration-", dir="/tmp")
ROOT = Path(TMP.name)
CASE_ID = 0
FIXTURE_ID = 0


def expect(result, code=0):
    codes = (code,) if isinstance(code, int) else tuple(code)
    assert result.returncode in codes, (
        result.args,
        result.returncode,
        result.stdout[:1000],
        result.stderr[:1000],
    )
    return result


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def passed(label):
    print(f"ok: {label}", flush=True)


class Case:
    def __init__(self, label):
        global CASE_ID
        CASE_ID += 1
        self.label = label
        self.root = ROOT / f"{CASE_ID} {label} with spaces"
        self.config = self.root / "config home"
        self.home = self.root / "home"
        self.workspace = self.root / "workspace"
        self.config.mkdir(parents=True)
        self.home.mkdir()
        self.workspace.mkdir()
        self.content = self.config / "harness/content"
        self.lock_path = self.content / "lock.json"
        self.guard_path = self.content / "guard.lock"
        self.trust_path = self.config / "harness/trust.json"
        self.extension_lock_path = self.config / "harness/extensions/lock.json"
        self.env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.config),
            "XDG_STATE_HOME": str(self.root / "state"),
            "HARNESS_MANAGER": MANAGER,
        }

    def run(self, *args, env=None, timeout=15):
        return subprocess.run(
            [BIN, *map(str, args)],
            cwd=self.root,
            env=env or self.env,
            capture_output=True,
            timeout=timeout,
        )

    def start_manager(self, *args):
        return subprocess.Popen(
            [MANAGER, *map(str, args)],
            cwd=self.root,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def manager(self, *args, code=0):
        result = subprocess.run([MANAGER, *map(str, args)], cwd=self.root, env=self.env,
                                capture_output=True, timeout=15)
        return expect(result, code)

    def lock(self):
        return json.loads(self.lock_path.read_text())

    def row(self, content_id):
        return next(row for row in self.lock()["contents"] if row["manifest"]["id"] == content_id)

    def write_lock(self, value):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        data = value if isinstance(value, bytes) else json.dumps(value, separators=(",", ":")).encode()
        self.lock_path.write_bytes(data)
        self.lock_path.chmod(0o600)

    def trust(self):
        return json.loads(self.trust_path.read_text())

    def write_trust(self, value):
        self.trust_path.parent.mkdir(parents=True, exist_ok=True)
        data = value if isinstance(value, bytes) else json.dumps(value, separators=(",", ":")).encode()
        self.trust_path.write_bytes(data)
        self.trust_path.chmod(0o600)

    def install(self, fixture, *flags, code=0):
        result = self.run("content", "install", fixture["manifest"], fixture["body"], *flags)
        return expect(result, code)

    def resolve(self, workspace=None, select=None, code=0):
        args = ["content", "resolve", "--workspace", workspace or self.workspace]
        if select is not None:
            args += ["--select", select]
        args += ["--frames"]
        return expect(self.run(*args), code)

    def stored_body(self, fixture):
        row = fixture["row"]
        return self.content / row["id"] / row["version"] / row["entry_point"]

    def stored_manifest(self, fixture):
        row = fixture["row"]
        return self.content / row["id"] / row["version"] / "content.json"


def fixture(case, content_id, body, kind="skill", version="1.0.0", entry_point="body.txt", name=None, description=None):
    global FIXTURE_ID
    FIXTURE_ID += 1
    source = case.root / f"source {FIXTURE_ID} {content_id} with spaces"
    source.mkdir(parents=True)
    body_path = source / "body input.txt"
    body_path.write_bytes(body)
    row = {
        "id": content_id,
        "version": version,
        "api_version": 1,
        "kind": kind,
        "name": name or f"Name {content_id}",
        "description": description if description is not None else f"Description {content_id}",
        "entry_point": entry_point,
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    manifest_path = source / "manifest input.json"
    manifest_path.write_text(json.dumps(row, separators=(",", ":")))
    return {"row": row, "body": body_path, "manifest": manifest_path}


def rewrite_fixture(item, body=None, **changes):
    if body is not None:
        item["body"].write_bytes(body)
        item["row"]["sha256"] = hashlib.sha256(body).hexdigest()
    item["row"].update(changes)
    item["manifest"].write_text(json.dumps(item["row"], separators=(",", ":")))


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def snapshot(path):
    st = path.stat()
    return path.read_bytes(), st.st_mtime_ns, mode(path)


CRC_TABLE = []
for value in range(256):
    crc = value
    for _ in range(8):
        crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    CRC_TABLE.append(crc)


def crc32c(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc = CRC_TABLE[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def parse_frame(data):
    require(len(data) >= 20, ("short frame", data))
    magic, version, reserved, payload_len, checksum = struct.unpack("<4sB3sQI", data[:20])
    require(magic == b"HNS1" and version == 1 and reserved == b"\0\0\0", "bad frame header")
    payload = data[20:]
    require(len(payload) == payload_len, ("trailing or truncated frame", len(payload), payload_len))
    require(crc32c(payload) == checksum, "frame checksum mismatch")
    blocks = []
    offset = 0
    while offset < len(payload):
        require(offset + 9 <= len(payload), "truncated block header")
        kind = payload[offset]
        length = struct.unpack_from("<Q", payload, offset + 1)[0]
        offset += 9
        require(kind in (1, 2, 3, 4), ("bad block kind", kind))
        require(length <= 65536 and offset + length <= len(payload), ("bad block length", length))
        body = payload[offset:offset + length]
        offset += length
        body.decode("utf-8")
        require(b"\0" not in body, "NUL in frame body")
        blocks.append((kind, body))
    require(offset == len(payload), "trailing payload bytes")
    require(sum(len(body) for _, body in blocks) <= 262144, "aggregate body cap")
    require(sum(kind != 3 for kind, _ in blocks) <= 16, "content block cap")
    require(sum(kind == 3 for kind, _ in blocks) <= 32, "AGENTS block cap")
    return blocks


def resolved(case, workspace=None, select=None):
    return parse_frame(case.resolve(workspace, select).stdout)


def doctor(case, code=0):
    result = expect(case.run("doctor", "--json"), code)
    return json.loads(result.stdout), result


def test_install_lazy_idempotent_and_immutable():
    case = Case("install lazy idempotent")
    empty = expect(case.run("content", "list", "--json"))
    require(json.loads(empty.stdout) == {"format_version": 1, "contents": []}, empty.stdout)
    direct = subprocess.run([MANAGER, "content", "list", "--json"], cwd=case.root, env=case.env, capture_output=True, timeout=10)
    expect(direct)
    require(direct.stdout == empty.stdout, "direct manager and delegate disagree")
    help_result = expect(case.run("--help"))
    require(b"harness content resolve --workspace PATH" in help_result.stdout, "content resolve missing from HELP")
    require(resolved(case) == [], "empty resolve did not return an empty frame")
    require(not case.content.exists() and not case.trust_path.exists(), "empty resolve created content state")

    # A valid extension lock is a canary: no content operation may rewrite it.
    case.extension_lock_path.parent.mkdir(parents=True)
    extension_bytes = b'{"format_version":1,"extensions":[]}'
    case.extension_lock_path.write_bytes(extension_bytes)
    case.extension_lock_path.chmod(0o600)
    status_before = expect(case.run("status", "--json")).stdout

    item = fixture(case, "lazy", "skill \u2603\n".encode(), entry_point="nested/body.txt")
    installed = case.install(item, "--json")
    lock = json.loads(installed.stdout)
    require(lock["format_version"] == 1 and len(lock["contents"]) == 1, lock)
    row = lock["contents"][0]
    require(row["enabled"] is True and row["trusted"] is True and row["selected"] is False, row)
    require(row["origin"] == "user" and row["manifest"]["api_version"] == 1, row)
    stored_body = case.stored_body(item)
    stored_manifest = case.stored_manifest(item)
    require(stored_body.read_bytes() == item["body"].read_bytes(), "body bytes changed")
    require(stored_manifest.read_bytes() == item["manifest"].read_bytes(), "manifest was not stored verbatim")
    for path in (stored_body, stored_manifest, case.lock_path, case.guard_path):
        require(mode(path) == 0o600, (path, oct(mode(path))))
    require(not case.trust_path.exists(), "user install created project trust")

    tracked = (stored_body, stored_manifest, case.lock_path)
    before = {path: snapshot(path) for path in tracked}
    case.install(item, "--json")
    after = {path: snapshot(path) for path in tracked}
    require(before == after, ("idempotent install rewrote state", before, after))

    # List reads lock metadata only. The atime canary makes any body read
    # observable under relatime; missing counterparts prove independence too.
    os.utime(stored_body, ns=(1_000_000_000, 2_000_000_000))
    listed = expect(case.run("content", "list"))
    require(b"lazy@1.0.0 skill Name lazy Description lazy" in listed.stdout, listed.stdout)
    require(b"enabled=true trusted=true selected=false origin=user" in listed.stdout, listed.stdout)
    expect(case.run("content", "list", "--json"))
    require(stored_body.stat().st_atime_ns == 1_000_000_000, "content list read the body")
    stored_body.unlink()
    listed = expect(case.run("content", "list"))
    require(b"lazy@1.0.0" in listed.stdout, listed.stdout)
    expect(case.run("content", "list", "--json"))
    missing = case.resolve(select="lazy", code=1)
    require(missing.stdout == b"" and b"missing or unreadable" in missing.stderr, missing.stderr)
    case.install(item, "--json")
    require(stored_body.read_bytes() == item["body"].read_bytes() and mode(stored_body) == 0o600, "body was not healed")
    stored_manifest.unlink()
    expect(case.run("content", "list", "--json"))
    case.install(item, "--json")
    require(stored_manifest.read_bytes() == item["manifest"].read_bytes(), "manifest was not healed")

    # Existing differing bytes are never overwritten.
    stored_body.write_bytes(b"tampered\n")
    stored_body.chmod(0o600)
    mismatch = case.install(item, "--json", code=1)
    require(b"different bytes" in mismatch.stderr, mismatch.stderr)
    require(stored_body.read_bytes() == b"tampered\n", "immutable mismatch was overwritten")
    require(case.extension_lock_path.read_bytes() == extension_bytes, "extension lock changed")
    require(expect(case.run("status", "--json")).stdout == status_before, "status output changed")
    passed("install, lazy list, idempotence, counterpart healing, immutability, and extension isolation")


def test_install_rejections():
    case = Case("install rejections")
    bad_hash = fixture(case, "badhash", b"body\n")
    bad_hash["row"]["sha256"] = "0" * 64
    bad_hash["manifest"].write_text(json.dumps(bad_hash["row"], separators=(",", ":")))
    result = case.install(bad_hash, "--json", code=1)
    require(b"SHA-256 mismatch" in result.stderr, result.stderr)
    require(not (case.content / "badhash").exists(), "hash mismatch left a content directory")

    for content_id, body, kind in (
        ("nul", b"a\0b", "prompt"),
        ("utf8", b"\xff", "prompt"),
        ("oversized", b"x" * 65537, "prompt"),
        ("badtheme", b"dark", "theme"),
    ):
        item = fixture(case, content_id, body, kind=kind)
        case.install(item, "--json", code=1)
        require(not (case.content / content_id).exists(), content_id)

    for content_id, name in (("csi", "escape\u009b31m"), ("bidi", "bidi\u202eoverride")):
        item = fixture(case, content_id, b"x\n", name=name)
        case.install(item, "--json", code=1)
        require(not (case.content / content_id).exists(), content_id)

    for index, (content_id, entry_point) in enumerate((("escape", "../escape"), ("absolute", "/tmp/escape"), ("collision", "content.json"))):
        item = fixture(case, content_id, b"x\n", entry_point=entry_point)
        case.install(item, "--json", code=1)
        require(not (case.content / content_id).exists(), (content_id, entry_point))
    traversal = fixture(case, "../escape", b"x\n")
    case.install(traversal, "--json", code=1)
    require(not (case.root / "escape").exists(), "identity traversal escaped the store")

    source = fixture(case, "source-link", b"linked\n")
    target = case.root / "linked target.txt"
    target.write_bytes(source["body"].read_bytes())
    source["body"].unlink()
    source["body"].symlink_to(target)
    case.install(source, "--json", code=1)

    manifest_link = fixture(case, "manifest-link", b"manifest link\n")
    real_manifest = manifest_link["manifest"].read_bytes()
    target_manifest = case.root / "manifest target.json"
    target_manifest.write_bytes(real_manifest)
    manifest_link["manifest"].unlink()
    manifest_link["manifest"].symlink_to(target_manifest)
    case.install(manifest_link, "--json", code=1)

    destination = fixture(case, "destination-link", b"destination\n")
    destination_body = case.stored_body(destination)
    destination_body.parent.mkdir(parents=True)
    destination_body.symlink_to(destination["body"])
    case.install(destination, "--json", code=1)
    require(destination_body.is_symlink(), "destination symlink was replaced")

    original = fixture(case, "immutable", b"original\n")
    case.install(original, "--json")
    stored = case.stored_body(original)
    original_bytes = stored.read_bytes()
    rewrite_fixture(original, body=b"replacement\n", description="changed")
    case.install(original, "--json", code=1)
    require(stored.read_bytes() == original_bytes, "changed source replaced immutable bytes")
    other_version = fixture(case, "immutable", b"version two\n", version="2.0.0")
    case.install(other_version, "--json", code=1)
    require(case.row("immutable")["manifest"]["version"] == "1.0.0", "ambiguous version replacement was accepted")

    # The sanctioned upgrade flow is explicit remove + reinstall, not an
    # ambiguous in-place version replacement. Prove the complete round trip.
    expect(case.run("content", "remove", "immutable"))
    require(not (case.content / "immutable").exists(), "remove left the old version directory")
    case.install(other_version, "--json")
    expect(case.run("content", "select", "immutable"))
    require(case.row("immutable")["manifest"]["version"] == "2.0.0", "reinstall did not pin version two")
    require(resolved(case, select="immutable") == [(1, b"version two\n")], "version two did not resolve")
    require(not (case.content / "immutable" / "1.0.0").exists(), "old version returned after reinstall")
    passed("hash, body, traversal, symlink, immutable identity, and remove/reinstall upgrade round trip")


def test_metadata_mutations_and_frames():
    case = Case("metadata and frames")
    skill = fixture(case, "skill", b"SKILL\n", kind="skill")
    prompt = fixture(case, "prompt", b"PROMPT\n", kind="prompt")
    theme = fixture(case, "theme", b"dark\n", kind="theme")
    for item in (skill, prompt, theme):
        case.install(item, "--json")
    require(resolved(case) == [], "default selection was not false")
    require(resolved(case, select="skill") == [(1, b"SKILL\n")], "one-process --select failed")

    expect(case.run("content", "select", "skill"))
    expect(case.run("content", "select", "theme"))
    require(case.row("skill")["selected"] is True and case.row("prompt")["selected"] is False, "select mutated the wrong row")
    require(resolved(case) == [(1, b"SKILL\n"), (4, b"dark\n")], "selected frame order or kinds differ")
    require(resolved(case, select="prompt") == [(2, b"PROMPT\n")], "--select did not isolate one ID")

    expect(case.run("content", "deselect", "skill"))
    require(resolved(case) == [(4, b"dark\n")], "deselect failed")
    expect(case.run("content", "select", "skill"))
    expect(case.run("content", "disable", "skill"))
    disabled = case.resolve(code=1)
    require(disabled.stdout == b"" and b"disabled" in disabled.stderr, disabled.stderr)
    expect(case.run("content", "enable", "skill"))
    require(resolved(case) == [(1, b"SKILL\n"), (4, b"dark\n")], "enable failed")

    lock = case.lock()
    lock["contents"][0]["trusted"] = False
    case.write_lock(lock)
    case.resolve(code=1)
    lock["contents"][0]["trusted"] = True
    case.write_lock(lock)

    body_path = case.stored_body(skill)
    body_path.write_bytes(b"TAMPER\n")
    body_path.chmod(0o600)
    mismatch = case.resolve(code=1)
    require(mismatch.stdout == b"" and b"SHA-256 mismatch" in mismatch.stderr, mismatch.stderr)
    body_path.write_bytes(b"SKILL\n")
    body_path.chmod(0o600)
    require(resolved(case)[0] == (1, b"SKILL\n"), "restored body did not resolve")

    expect(case.run("content", "deselect", "theme"))
    expect(case.run("content", "disable", "theme"))
    require(resolved(case) == [(1, b"SKILL\n")], "unselected disabled content was not ignored")
    expect(case.run("content", "remove", "prompt"))
    require(not (case.content / "prompt").exists(), "remove left the prompt directory")
    require((case.content / "skill").is_dir() and (case.content / "theme").is_dir(), "remove deleted another ID")
    require(all(row["manifest"]["id"] != "prompt" for row in case.lock()["contents"]), "remove left a lock row")
    expect(case.run("content", "remove", "../escape"), 1)
    expect(case.run("content", "select", "missing"), 1)
    passed("select/deselect/enable/disable/remove, trust flags, hash checks, and exact frames")


def test_project_trust_and_revoke():
    case = Case("project trust")
    item = fixture(case, "project", b"PROJECT\n")
    case.install(item, "--project", case.workspace, "--json", code=2)
    case.install(item, "--trust-project", "--json", code=2)
    spelled = f"{case.workspace}/./"
    case.install(item, "--project", spelled, "--trust-project", "--json")
    require(case.row("project")["origin"] == str(case.workspace), case.row("project"))
    require(case.trust() == {"format_version": 1, "roots": [str(case.workspace)]}, case.trust())
    require(mode(case.trust_path) == 0o600, oct(mode(case.trust_path)))
    expect(case.run("content", "select", "project"))
    require(resolved(case) == [(1, b"PROJECT\n")], "trusted project did not resolve")

    before = snapshot(case.trust_path)
    expect(case.run("content", "trust", "add", spelled))
    require(snapshot(case.trust_path) == before, "duplicate trust grant rewrote trust.json")
    expect(case.run("content", "trust", "remove", spelled))
    require(case.trust()["roots"] == [], "trust revocation failed")
    revoked = case.resolve(code=1)
    require(revoked.stdout == b"" and b"origin is not trusted" in revoked.stderr, revoked.stderr)
    expect(case.run("content", "trust", "add", case.workspace))
    require(resolved(case) == [(1, b"PROJECT\n")], "re-grant did not restore resolve")
    expect(case.run("content", "trust", "remove", case.workspace))
    case.install(item, "--project", case.workspace, "--trust-project", "--json")
    require(case.trust()["roots"] == [str(case.workspace)], "project reinstall did not restore its explicit grant")
    require(resolved(case) == [(1, b"PROJECT\n")], "project reinstall did not heal trust")
    passed("project origin normalization, explicit grant, idempotence, revocation, and re-grant")


def write_agents(root, relative, body):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def test_agents_precedence_trust_and_bounds():
    case = Case("nested AGENTS")
    selected = fixture(case, "selected", b"SELECTED\n")
    case.install(selected, "--json")
    expect(case.run("content", "select", "selected"))
    workspace = case.workspace
    write_agents(workspace, "AGENTS.md", b"ROOT\n")
    write_agents(workspace, "a/AGENTS.md", b"A\n")
    write_agents(workspace, "a/nested/AGENTS.md", b"NESTED\n")
    write_agents(workspace, "b/AGENTS.md", b"B\n")
    write_agents(workspace, ".git/AGENTS.md", b"GIT\n")
    outside = case.root / "outside"
    write_agents(outside, "AGENTS.md", b"OUTSIDE\n")
    (workspace / "linked").symlink_to(outside, target_is_directory=True)
    (workspace / "c").mkdir()
    (workspace / "c/AGENTS.md").symlink_to(outside / "AGENTS.md")

    refused = case.resolve(code=1)
    require(refused.stdout == b"" and b"exact trust grant" in refused.stderr, refused.stderr)
    other = case.root / "other"
    other.mkdir()
    expect(case.run("content", "trust", "add", other))
    case.resolve(code=1)
    expect(case.run("content", "trust", "add", f"{workspace}/./"))
    blocks = resolved(case)
    require(blocks == [
        (1, b"SELECTED\n"),
        (3, b"ROOT\n"),
        (3, b"A\n"),
        (3, b"NESTED\n"),
        (3, b"B\n"),
    ], blocks)
    expect(case.run("content", "trust", "remove", workspace))
    case.resolve(code=1)

    many = case.root / "many agents"
    for index in range(33):
        write_agents(many, f"d{index:02d}/AGENTS.md", b"x\n")
    expect(case.run("content", "trust", "add", many))
    case.resolve(many, code=1)

    large = case.root / "large agents"
    for index in range(5):
        write_agents(large, f"d{index}/AGENTS.md", b"x" * 65536)
    expect(case.run("content", "trust", "add", large))
    case.resolve(large, code=1)

    entries = case.root / "bounded entries"
    entries.mkdir()
    for index in range(4097):
        (entries / f"f{index:04d}").touch()
    case.resolve(entries, code=1)

    invalid = case.root / "invalid agents"
    write_agents(invalid, "AGENTS.md", b"\xff")
    expect(case.run("content", "trust", "add", invalid))
    case.resolve(invalid, code=1)
    passed("nested AGENTS precedence, symlink/.git skipping, exact trust, revocation, and walk/frame bounds")


def test_content_count_and_aggregate_caps():
    case = Case("content caps")
    items = [fixture(case, f"c{index:02d}", b"x\n") for index in range(17)]
    for item in items:
        case.install(item, "--json")
        expect(case.run("content", "select", item["row"]["id"]))
    case.resolve(code=1)
    expect(case.run("content", "deselect", "c16"))
    require(len(resolved(case)) == 16, "16 selected content blocks were not accepted")

    large_case = Case("aggregate cap")
    for index in range(5):
        item = fixture(large_case, f"large{index}", b"x" * 65536)
        large_case.install(item, "--json")
        expect(large_case.run("content", "select", item["row"]["id"]))
    large_case.resolve(code=1)
    passed("16-content-block limit and 262144-byte aggregate limit")


def test_empty_state_select_is_read_only():
    case = Case("empty state select")
    result = case.resolve(select="missing", code=1)
    require(result.stdout == b"" and b"content is not installed" in result.stderr, result.stderr)
    require(not case.content.exists() and not case.trust_path.exists(), "empty --select created content state")
    passed("empty-state --select fails without creating lock, guard, or trust state")


def test_malformed_modes_doctor_and_status():
    case = Case("doctor and malformed state")
    baseline, _ = doctor(case)
    require(baseline["ok"] is True, baseline)
    require(not case.content.exists() and not case.trust_path.exists(), "read-only doctor created content state")
    status_before = expect(case.run("status", "--json")).stdout
    require(json.loads(status_before)["status_version"] == 1, "status_version changed")

    item = fixture(case, "doctored", b"DOCTOR\n")
    case.install(item, "--json")
    expect(case.run("content", "select", "doctored"))
    expect(case.run("content", "trust", "add", case.workspace))
    valid_lock = case.lock_path.read_bytes()
    valid_trust = case.trust_path.read_bytes()
    body_path = case.stored_body(item)
    manifest_path = case.stored_manifest(item)
    valid_body = body_path.read_bytes()
    valid_manifest = manifest_path.read_bytes()
    require(expect(case.run("status", "--json")).stdout == status_before, "content changed status bytes")

    for malformed in (b"{", b" " * (1024 * 1024 + 1)):
        case.write_lock(malformed)
        expect(case.run("content", "list", "--json"), 1)
        case.resolve(code=1)
        report, _ = doctor(case, 1)
        require(any(issue.startswith("content:") and "lock" in issue for issue in report["issues"]), report)
    duplicate = json.loads(valid_lock)
    duplicate["contents"].append(duplicate["contents"][0])
    case.write_lock(duplicate)
    expect(case.run("content", "list"), 1)
    case.write_lock(valid_lock)

    case.lock_path.chmod(0o644)
    expect(case.run("content", "list"), 1)
    report, _ = doctor(case, 1)
    require(any("content lock" in issue and "0600" in issue for issue in report["issues"]), report)
    case.lock_path.chmod(0o600)

    body_path.chmod(0o644)
    expect(case.run("content", "list", "--json"))
    case.resolve(code=1)
    report, _ = doctor(case, 1)
    require(any("body" in issue and "0600" in issue for issue in report["issues"]), report)
    body_path.chmod(0o600)

    body_path.write_bytes(b"TAMPER\n")
    body_path.chmod(0o600)
    case.resolve(code=1)
    report, _ = doctor(case, 1)
    require(any("SHA-256 mismatch" in issue for issue in report["issues"]), report)
    body_path.write_bytes(valid_body)
    body_path.chmod(0o600)

    manifest_path.chmod(0o644)
    report, _ = doctor(case, 1)
    require(any("content.json" in issue and "0600" in issue for issue in report["issues"]), report)
    manifest_path.chmod(0o600)
    require(manifest_path.read_bytes() == valid_manifest, "doctor modified content.json")

    case.trust_path.chmod(0o644)
    case.resolve(code=1)
    report, _ = doctor(case, 1)
    require(any("content trust" in issue and "0600" in issue for issue in report["issues"]), report)
    case.trust_path.chmod(0o600)
    case.write_trust(b"{")
    case.resolve(code=1)
    report, _ = doctor(case, 1)
    require(any("content trust" in issue for issue in report["issues"]), report)
    case.write_trust(valid_trust)

    case.guard_path.chmod(0o644)
    report, _ = doctor(case, 1)
    require(any("content guard" in issue and "0600" in issue for issue in report["issues"]), report)
    case.guard_path.chmod(0o600)

    text = expect(case.run("doctor"), 0)
    # The current state is healthy, so create one final read-only finding for text output.
    require(text.returncode == 0, "unexpected healthy doctor result")
    body_path.write_bytes(b"BAD\n")
    body_path.chmod(0o600)
    text = expect(case.run("doctor"), 1)
    require(b"content:" in text.stderr and b"SHA-256 mismatch" in text.stderr, (text.stdout, text.stderr))
    body_path.write_bytes(valid_body)
    body_path.chmod(0o600)
    report, _ = doctor(case)
    require(report["ok"] is True, report)
    require(expect(case.run("status", "--json")).stdout == status_before, "status_version output changed")
    passed("malformed/oversized locks, wrong modes, hash/doctor text+JSON, read-only doctor, and stable status")


def guard(case, operation):
    fd = os.open(case.guard_path, os.O_RDWR)
    fcntl.flock(fd, operation)
    return fd


def release_guard(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def wait_for_flock(process):
    deadline = time.monotonic() + 8
    machine = platform.machine()
    flock_syscalls = {"73"} if machine == "x86_64" else {"32"}
    details = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            out, err = process.communicate()
            raise AssertionError(("process exited before flock", process.args, process.returncode, out, err))
        try:
            fields = Path(f"/proc/{process.pid}/syscall").read_text().split()
            wchan = Path(f"/proc/{process.pid}/wchan").read_text()
            details = f"syscall={fields[:1]} wchan={wchan}"
            if fields and fields[0] in flock_syscalls:
                return
            if "flock" in wchan or "locks_lock" in wchan:
                return
        except (FileNotFoundError, ProcessLookupError):
            pass
        time.sleep(0.01)
    raise AssertionError(("process did not block in flock", process.args, details))


def finish(process, code=0):
    try:
        out, err = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        out, err = process.communicate()
        raise AssertionError(("child did not exit", process.args, out, err))
    result = subprocess.CompletedProcess(process.args, process.returncode, out, err)
    return expect(result, code)


def stop(process):
    if process.poll() is None:
        process.kill()
    process.communicate()


def test_guarded_resolve_and_recheck():
    case = Case("guard recheck")
    item = fixture(case, "guarded", b"GUARDED\n")
    case.install(item, "--json")
    expect(case.run("content", "select", "guarded"))

    shared = guard(case, fcntl.LOCK_SH)
    try:
        # A resolver takes the same shared lock and therefore makes progress.
        require(resolved(case) == [(1, b"GUARDED\n")], "shared resolve did not progress")
    finally:
        release_guard(shared)

    # An exclusive writer waits until the external shared holder releases it.
    shared = guard(case, fcntl.LOCK_SH)
    process = case.start_manager("content", "disable", "guarded")
    try:
        try:
            wait_for_flock(process)
            require(case.row("guarded")["enabled"] is True, "writer mutated before acquiring the guard")
        finally:
            release_guard(shared)
        finish(process)
    finally:
        stop(process)
    require(case.row("guarded")["enabled"] is False, "writer did not mutate after guard release")
    expect(case.run("content", "enable", "guarded"))

    # Block a resolver before its first lock read, change the lock while the
    # exclusive guard is held, and prove the post-acquisition read sees it.
    valid_lock = case.lock_path.read_bytes()
    exclusive = guard(case, fcntl.LOCK_EX)
    process = case.start_manager("content", "resolve", "--workspace", case.workspace, "--frames")
    try:
        try:
            wait_for_flock(process)
            changed = json.loads(valid_lock)
            changed["contents"][0]["enabled"] = False
            case.write_lock(changed)
        finally:
            release_guard(exclusive)
        result = finish(process, 1)
        require(result.stdout == b"" and b"disabled" in result.stderr, result.stderr)
    finally:
        stop(process)
    case.write_lock(valid_lock)

    project_case = Case("guard trust recheck")
    project = fixture(project_case, "project-guard", b"PROJECT GUARD\n")
    project_case.install(project, "--project", project_case.workspace, "--trust-project", "--json")
    expect(project_case.run("content", "select", "project-guard"))
    exclusive = guard(project_case, fcntl.LOCK_EX)
    process = project_case.start_manager("content", "resolve", "--workspace", project_case.workspace, "--frames")
    try:
        try:
            wait_for_flock(process)
            project_case.write_trust({"format_version": 1, "roots": []})
        finally:
            release_guard(exclusive)
        result = finish(process, 1)
        require(result.stdout == b"" and b"origin is not trusted" in result.stderr, result.stderr)
    finally:
        stop(process)
    passed("shared resolve, exclusive mutation, and post-guard lock/trust re-reads")


def test_workspace_confinement_and_runtime_operations():
    case = Case("workspace confinement")
    workspace_a = case.workspace
    workspace_b = case.root / "workspace B"
    workspace_b.mkdir()

    def snapshot_blocks(workspace, code=0):
        result = case.manager("content", "runtime", "--workspace", workspace, "--frames", code=code)
        return parse_frame(result.stdout) if code == 0 else result

    def prompt_fetch(content_id, workspace, code=0):
        return case.manager("content", "runtime", "--workspace", workspace,
                            "--prompt", content_id, "--frames", code=code)

    # Project rows are installed for workspace A; the user row is global.
    project_skill = fixture(case, "proj-skill", b"PROJECT-A\n", kind="skill")
    case.install(project_skill, "--project", workspace_a, "--trust-project", "--json")
    project_prompt = fixture(case, "proj-prompt", b"PROMPT-A\n", kind="prompt")
    case.install(project_prompt, "--project", workspace_a, "--trust-project", "--json")
    project_theme = fixture(case, "proj-theme", b"dark\n", kind="theme")
    case.install(project_theme, "--project", workspace_a, "--trust-project", "--json")
    user_skill = fixture(case, "user-skill", b"USER\n", kind="skill")
    case.install(user_skill, "--json")
    for content_id in ("proj-skill", "proj-prompt", "proj-theme", "user-skill"):
        expect(case.run("content", "select", content_id))

    # Workspace A: public resolve returns every selected in-scope kind, while
    # the runtime snapshot never reads or frames the kind-2 prompt body.
    require(resolved(case, workspace_a) == [(1, b"PROJECT-A\n"), (2, b"PROMPT-A\n"), (4, b"dark\n"), (1, b"USER\n")],
            "A public resolve differed")
    require(snapshot_blocks(workspace_a) == [(1, b"PROJECT-A\n"), (4, b"dark\n"), (1, b"USER\n")],
            "A runtime snapshot differed")

    # Workspace B: default public and runtime resolution skip out-of-scope
    # project rows before any body read; user content remains usable in both.
    require(resolved(case, workspace_b) == [(1, b"USER\n")], "B public resolve leaked project content")
    require(snapshot_blocks(workspace_b) == [(1, b"USER\n")], "B runtime snapshot leaked project content")

    # Explicit selection/fetch of an out-of-scope row fails closed in B.
    explicit = case.resolve(workspace_b, select="proj-skill", code=1)
    require(explicit.stdout == b"" and b"outside this workspace" in explicit.stderr, explicit.stderr)
    fetched = prompt_fetch("proj-prompt", workspace_b, code=1)
    require(fetched.stdout == b"" and b"outside this workspace" in fetched.stderr, fetched.stderr)

    # The public delegate route forwards the additive operation intact.
    delegated = case.run("content", "runtime", "--workspace", workspace_a, "--frames")
    require(parse_frame(expect(delegated).stdout) == [(1, b"PROJECT-A\n"), (4, b"dark\n"), (1, b"USER\n")],
            "delegated runtime snapshot differed")

    # Prompt fetch in A returns exactly one verified kind-2 block; an unknown
    # ID returns a valid empty frame sentinel; a known wrong-kind row is an
    # error, never the sentinel.
    require(parse_frame(prompt_fetch("proj-prompt", workspace_a).stdout) == [(2, b"PROMPT-A\n")], "A prompt fetch differed")
    require(parse_frame(prompt_fetch("missing", workspace_a).stdout) == [], "unknown prompt ID was not the empty sentinel")
    wrong_kind = prompt_fetch("proj-skill", workspace_a, code=1)
    require(wrong_kind.stdout == b"" and b"not a prompt" in wrong_kind.stderr, wrong_kind.stderr)
    wrong_kind_user = prompt_fetch("user-skill", workspace_a, code=1)
    require(wrong_kind_user.stdout == b"" and b"not a prompt" in wrong_kind_user.stderr, wrong_kind_user.stderr)

    # Deselected, disabled, and untrusted prompt rows are errors, never the
    # sentinel; none of them breaks the snapshot, which never reads the body.
    expect(case.run("content", "deselect", "proj-prompt"))
    deselected = prompt_fetch("proj-prompt", workspace_a, code=1)
    require(deselected.stdout == b"" and b"deselected" in deselected.stderr, deselected.stderr)
    require(snapshot_blocks(workspace_a) == [(1, b"PROJECT-A\n"), (4, b"dark\n"), (1, b"USER\n")],
            "snapshot changed while the prompt was deselected")
    expect(case.run("content", "select", "proj-prompt"))

    expect(case.run("content", "disable", "proj-prompt"))
    disabled = prompt_fetch("proj-prompt", workspace_a, code=1)
    require(disabled.stdout == b"" and b"disabled" in disabled.stderr, disabled.stderr)
    require(snapshot_blocks(workspace_a) == [(1, b"PROJECT-A\n"), (4, b"dark\n"), (1, b"USER\n")],
            "snapshot broke on a disabled prompt")
    expect(case.run("content", "enable", "proj-prompt"))

    lock = case.lock()
    for row in lock["contents"]:
        if row["manifest"]["id"] == "proj-prompt":
            row["trusted"] = False
    case.write_lock(lock)
    untrusted = prompt_fetch("proj-prompt", workspace_a, code=1)
    require(untrusted.stdout == b"" and b"untrusted" in untrusted.stderr, untrusted.stderr)
    lock = case.lock()
    for row in lock["contents"]:
        if row["manifest"]["id"] == "proj-prompt":
            row["trusted"] = True
    case.write_lock(lock)
    require(parse_frame(prompt_fetch("proj-prompt", workspace_a).stdout) == [(2, b"PROMPT-A\n")],
            "re-trusted prompt did not fetch")

    # A tampered selected prompt body does not break the runtime snapshot (the
    # body is never read), but public resolve and the prompt fetch fail closed.
    prompt_body_path = case.stored_body(project_prompt)
    valid_prompt_body = prompt_body_path.read_bytes()
    prompt_body_path.write_bytes(b"TAMPERED\n")
    prompt_body_path.chmod(0o600)
    require(snapshot_blocks(workspace_a) == [(1, b"PROJECT-A\n"), (4, b"dark\n"), (1, b"USER\n")],
            "snapshot read the tampered prompt body")
    tampered_public = case.resolve(workspace_a, code=1)
    require(tampered_public.stdout == b"" and b"SHA-256 mismatch" in tampered_public.stderr, tampered_public.stderr)
    tampered_fetch = prompt_fetch("proj-prompt", workspace_a, code=1)
    require(tampered_fetch.stdout == b"" and b"SHA-256 mismatch" in tampered_fetch.stderr, tampered_fetch.stderr)

    # A missing selected prompt body likewise never breaks the snapshot.
    prompt_body_path.unlink()
    require(snapshot_blocks(workspace_a) == [(1, b"PROJECT-A\n"), (4, b"dark\n"), (1, b"USER\n")],
            "snapshot read the missing prompt body")
    missing_fetch = prompt_fetch("proj-prompt", workspace_a, code=1)
    require(missing_fetch.stdout == b"" and b"missing or unreadable" in missing_fetch.stderr, missing_fetch.stderr)
    prompt_body_path.write_bytes(valid_prompt_body)
    prompt_body_path.chmod(0o600)
    require(parse_frame(prompt_fetch("proj-prompt", workspace_a).stdout) == [(2, b"PROMPT-A\n")],
            "restored prompt body did not fetch")

    # Revocation in A fails A's project rows closed but never permits
    # cross-workspace use in B; user content remains usable in both.
    expect(case.run("content", "trust", "remove", workspace_a))
    revoked_a = case.resolve(workspace_a, code=1)
    require(revoked_a.stdout == b"" and b"origin is not trusted" in revoked_a.stderr, revoked_a.stderr)
    revoked_snapshot_a = case.manager("content", "runtime", "--workspace", workspace_a, "--frames", code=1)
    require(revoked_snapshot_a.stdout == b"" and b"origin is not trusted" in revoked_snapshot_a.stderr, revoked_snapshot_a.stderr)
    revoked_prompt_a = prompt_fetch("proj-prompt", workspace_a, code=1)
    require(revoked_prompt_a.stdout == b"" and b"origin is not trusted" in revoked_prompt_a.stderr, revoked_prompt_a.stderr)
    require(resolved(case, workspace_b) == [(1, b"USER\n")], "B resolve changed after A revocation")
    require(snapshot_blocks(workspace_b) == [(1, b"USER\n")], "B snapshot changed after A revocation")
    still_denied = case.resolve(workspace_b, select="proj-skill", code=1)
    require(still_denied.stdout == b"" and b"outside this workspace" in still_denied.stderr, still_denied.stderr)
    revoked_fetch_b = prompt_fetch("proj-prompt", workspace_b, code=1)
    require(revoked_fetch_b.stdout == b"" and b"outside this workspace" in revoked_fetch_b.stderr, revoked_fetch_b.stderr)
    expect(case.run("content", "trust", "add", workspace_a))
    require(resolved(case, workspace_a) == [(1, b"PROJECT-A\n"), (2, b"PROMPT-A\n"), (4, b"dark\n"), (1, b"USER\n")],
            "A re-grant did not restore resolve")

    # Exact argv shapes only; every other shape is rejected with usage.
    for args in (
        ("content", "runtime", "--workspace", workspace_a),
        ("content", "runtime", "--workspace", workspace_a, "--frames", "extra"),
        ("content", "runtime", "--frames", "--workspace", workspace_a),
        ("content", "runtime", "--prompt", "proj-prompt", "--workspace", workspace_a, "--frames"),
        ("content", "runtime", "--workspace", workspace_a, "--prompt", "proj-prompt"),
        ("content", "runtime", "--workspace", workspace_a, "--select", "proj-skill", "--frames"),
        ("content", "runtime", "--workspace", workspace_a, "--prompt", "proj-prompt", "--frames", "extra"),
    ):
        result = expect(case.run(*args), 2)
        require(result.stdout == b"", args)
    passed("workspace A/B confinement, runtime snapshot prompt exclusion, prompt fetch gates, revocation, and exact argv")


def test_runtime_empty_state_and_agents():
    case = Case("runtime empty state")
    # Empty-state snapshot is read-only and returns a valid empty frame.
    require(parse_frame(case.manager("content", "runtime", "--workspace", case.workspace, "--frames").stdout) == [],
            "empty runtime snapshot was not an empty frame")
    require(not case.content.exists() and not case.trust_path.exists(), "empty runtime snapshot created content state")
    # Unknown prompt ID in the empty state returns the sentinel read-only.
    require(parse_frame(case.manager("content", "runtime", "--workspace", case.workspace,
                                     "--prompt", "missing", "--frames").stdout) == [],
            "empty-state unknown prompt was not the sentinel")
    require(not case.content.exists() and not case.trust_path.exists(), "empty-state prompt fetch created content state")

    # AGENTS.md is discovered like public resolve and fails closed without a
    # grant; the prompt-only operation never discovers AGENTS at all.
    write_agents(case.workspace, "AGENTS.md", b"ROOT\n")
    refused = case.manager("content", "runtime", "--workspace", case.workspace, "--frames", code=1)
    require(refused.stdout == b"" and b"exact trust grant" in refused.stderr, refused.stderr)
    require(not case.content.exists() and not case.trust_path.exists(), "refused snapshot created content state")
    require(parse_frame(case.manager("content", "runtime", "--workspace", case.workspace,
                                     "--prompt", "missing", "--frames").stdout) == [],
            "prompt-only fetch discovered AGENTS")
    expect(case.run("content", "trust", "add", case.workspace))
    require(parse_frame(case.manager("content", "runtime", "--workspace", case.workspace, "--frames").stdout) == [(3, b"ROOT\n")],
            "trusted AGENTS missing from the runtime snapshot")
    # With state present, an unknown prompt ID is still the sentinel and still
    # returns no AGENTS blocks.
    require(parse_frame(case.manager("content", "runtime", "--workspace", case.workspace,
                                     "--prompt", "missing", "--frames").stdout) == [],
            "unknown prompt with state was not the sentinel")
    passed("runtime empty state, read-only sentinel, AGENTS discovery parity, and prompt-only AGENTS exclusion")


def test_prompt_fetch_empty_and_invalid_ids():
    case = Case("prompt fetch empty and invalid")
    # Direct invalid prompt IDs are errors, never the empty sentinel, and
    # create no state even when the store is empty.
    for bad_id in ("", ".", "..", "Bad", "with space", "a" * 65, "../escape", "a/b"):
        result = case.manager("content", "runtime", "--workspace", case.workspace,
                              "--prompt", bad_id, "--frames", code=1)
        require(result.stdout == b"" and b"invalid content id" in result.stderr, (bad_id, result.stderr))
    require(not case.content.exists() and not case.trust_path.exists(), "invalid prompt ID created content state")

    # A selected empty prompt returns exactly one (2, b"") block from the
    # prompt fetch and from public resolve, while the runtime snapshot still
    # never reads or frames the kind-2 body.
    empty_prompt = fixture(case, "empty-prompt", b"", kind="prompt")
    case.install(empty_prompt, "--json")
    expect(case.run("content", "select", "empty-prompt"))
    fetched = case.manager("content", "runtime", "--workspace", case.workspace,
                           "--prompt", "empty-prompt", "--frames")
    require(parse_frame(fetched.stdout) == [(2, b"")], fetched.stdout)
    require(resolved(case) == [(2, b"")], "public resolve differed for the empty prompt")
    snapshot = case.manager("content", "runtime", "--workspace", case.workspace, "--frames")
    require(parse_frame(snapshot.stdout) == [], "runtime snapshot framed the empty prompt")

    # An unknown valid ID returns the valid empty frame sentinel.
    unknown = case.manager("content", "runtime", "--workspace", case.workspace,
                           "--prompt", "missing-prompt", "--frames")
    require(parse_frame(unknown.stdout) == [], "unknown valid ID was not the sentinel")

    # In a fresh empty state the unknown-ID sentinel is read-only and creates
    # no lock, guard, or trust state.
    fresh = Case("prompt fetch unknown no state")
    unknown_fresh = fresh.manager("content", "runtime", "--workspace", fresh.workspace,
                                  "--prompt", "missing-prompt", "--frames")
    require(parse_frame(unknown_fresh.stdout) == [], "empty-state unknown ID was not the sentinel")
    require(not fresh.content.exists() and not fresh.trust_path.exists(), "unknown prompt fetch created state")
    passed("direct invalid prompt ID errors, selected empty prompt (2, b\"\") block, and read-only unknown-ID sentinel")


def test_content_rows_empty_scope_and_confidentiality():
    case = Case("rows empty scope confidentiality")
    spelled = f"{case.workspace}/./"
    for direct in (False, True):
        result = (case.manager if direct else case.run)("content", "list", "--rows", "--workspace", spelled)
        expect(result)
        require(result.stdout == b"" and result.stderr == b"", (direct, result.stdout, result.stderr))
    require(not case.content.exists() and not case.trust_path.exists(), "empty rows created content state")
    invalid = case.manager("content", "list", "--rows", "--workspace", "relative", code=1)
    require(invalid.stdout == b"" and not case.content.exists() and not case.trust_path.exists(), "invalid workspace created state")
    for args in (
        ("content", "list", "--rows"),
        ("content", "list", "--workspace", case.workspace, "--rows"),
        ("content", "list", "--rows", "--workspace"),
        ("content", "list", "--rows", "--workspace", case.workspace, "extra"),
        ("content", "list", "--rows", "--workspace", case.workspace, "--json"),
    ):
        result = expect(case.run(*args), 2)
        require(result.stdout == b"", args)

    workspace_b = case.root / "workspace B"
    workspace_b.mkdir()
    user = fixture(case, "user-row", b"USER-BODY-CANARY\n", kind="skill", version="1.2.3",
                   name="User Name Canary", description="User Description Canary")
    project_a = fixture(case, "project-a", b"PROJECT-A-BODY-CANARY\n", kind="prompt", version="4.5.6",
                        name="Project A Name Canary", description="Project A Description Canary")
    project_b = fixture(case, "project-b", b"PROJECT-B-BODY-CANARY\n", kind="skill", version="9.8.7",
                        name="Project B Name Canary", description="Project B Description Canary")
    case.install(user)
    case.install(project_a, "--project", case.workspace, "--trust-project")
    case.install(project_b, "--project", workspace_b, "--trust-project")
    lock = case.lock()
    for row in lock["contents"]:
        content_id = row["manifest"]["id"]
        if content_id == "user-row":
            row.update(enabled=True, trusted=False, selected=True)
        elif content_id == "project-a":
            row.update(enabled=False, trusted=True, selected=True)
        else:
            row.update(enabled=True, trusted=False, selected=False)
    case.write_lock(lock)

    expected_a = (
        b"user-row@1.2.3 skill enabled=true trusted=false selected=true origin=user origin-trusted=true\n"
        b"project-a@4.5.6 prompt enabled=false trusted=true selected=true origin=project origin-trusted=true\n"
    )
    listed_a = case.manager("content", "list", "--rows", "--workspace", spelled)
    require(listed_a.stdout == expected_a and listed_a.stderr == b"", listed_a.stdout)
    require(case.run("content", "list", "--rows", "--workspace", case.workspace).stdout == expected_a,
            "delegate and direct manager rows differ")
    listed_b = case.manager("content", "list", "--rows", "--workspace", workspace_b)
    require(listed_b.stdout == (
        b"user-row@1.2.3 skill enabled=true trusted=false selected=true origin=user origin-trusted=true\n"
        b"project-b@9.8.7 skill enabled=true trusted=false selected=false origin=project origin-trusted=true\n"
    ), listed_b.stdout)
    for confidential in (
        b"project-b", b"9.8.7", b"Project B Name Canary", b"Project B Description Canary",
        b"PROJECT-B-BODY-CANARY", str(workspace_b).encode(), project_b["row"]["sha256"].encode(),
    ):
        require(confidential not in listed_a.stdout, (confidential, listed_a.stdout))
    for metadata in (
        b"User Name Canary", b"User Description Canary", b"Project A Name Canary",
        b"Project A Description Canary", b"USER-BODY-CANARY", b"PROJECT-A-BODY-CANARY",
        b"body.txt", str(case.workspace).encode(), user["row"]["sha256"].encode(),
    ):
        require(metadata not in listed_a.stdout, (metadata, listed_a.stdout))
    require(b"project-a" not in listed_b.stdout and b"4.5.6" not in listed_b.stdout
            and str(case.workspace).encode() not in listed_b.stdout, listed_b.stdout)

    tracked = []
    for item in (user, project_a, project_b):
        for path in (case.stored_body(item), case.stored_manifest(item)):
            os.utime(path, ns=(1_000_000_000, 2_000_000_000))
            tracked.append(path)
    case.manager("content", "list", "--rows", "--workspace", case.workspace)
    case.manager("content", "list", "--rows", "--workspace", workspace_b)
    for path in tracked:
        require(path.stat().st_atime_ns == 1_000_000_000, f"rows read body/manifest: {path}")
    for path in tracked:
        path.unlink()
    require(case.manager("content", "list", "--rows", "--workspace", case.workspace).stdout == expected_a,
            "rows required a body or manifest")

    expect(case.run("content", "trust", "remove", case.workspace))
    revoked = case.manager("content", "list", "--rows", "--workspace", case.workspace)
    require(revoked.stdout == (
        b"user-row@1.2.3 skill enabled=true trusted=false selected=true origin=user origin-trusted=true\n"
        b"project-a@4.5.6 prompt enabled=false trusted=true selected=true origin=project origin-trusted=false\n"
    ), revoked.stdout)
    passed("content rows empty no-create, exact scope/flags/origin trust, confidentiality, and body/manifest independence")


def test_content_rows_64_65_and_byte_bounds():
    case = Case("rows count and byte bounds")

    def write_rows(count, origin=None):
        contents = []
        for index in range(count):
            prefix = str(index)
            content_id = prefix + "a" * (64 - len(prefix))
            contents.append({
                "manifest": {
                    "id": content_id, "version": "v" * 64, "api_version": 1, "kind": "prompt",
                    "name": "Name must not be emitted", "description": "Description must not be emitted",
                    "entry_point": "missing-body.txt", "sha256": "0" * 64,
                },
                "enabled": False, "trusted": False, "selected": False,
                "origin": origin or str(case.workspace),
            })
        case.write_lock({"format_version": 1, "contents": contents})

    write_rows(65)
    result = case.manager("content", "list", "--rows", "--workspace", f"{case.workspace}/./")
    lines = result.stdout.splitlines(keepends=True)
    require(len(lines) == 65 and lines[-1] == b"content list truncated; harness content list shows all\n", lines[-2:])
    require(all(line.endswith(b"\n") and len(line) <= 256 for line in lines), "partial or oversized row")
    require(len(result.stdout) == 13_879 and len(result.stdout) <= 16_384, len(result.stdout))
    first_id = "0" + "a" * 63
    require(lines[0] == (f"{first_id}@{'v' * 64} prompt enabled=false trusted=false selected=false "
                         "origin=project origin-trusted=false\n").encode(), lines[0])
    require(len(lines[0]) == 216, len(lines[0]))
    require(("64" + "a" * 62).encode() not in result.stdout, "65th row was emitted")
    require(b"Name must not be emitted" not in result.stdout and b"missing-body.txt" not in result.stdout,
            "rows emitted confidential metadata")

    write_rows(64)
    exact = case.manager("content", "list", "--rows", "--workspace", case.workspace)
    require(len(exact.stdout) == 13_824 and len(exact.stdout.splitlines()) == 64, len(exact.stdout))
    require(b"content list truncated" not in exact.stdout, "exact 64 rows was marked truncated")
    write_rows(65, origin=str(case.root / "another workspace"))
    scoped = case.manager("content", "list", "--rows", "--workspace", case.workspace)
    require(scoped.stdout == b"" and scoped.stderr == b"", scoped.stdout)
    passed("content rows emit 64 complete maximum-size rows, notice only at 65, and enforce scope/byte bounds")


def test_content_rows_coherent_guard_snapshot():
    case = Case("rows coherent guard")
    item = fixture(case, "guarded-row", b"GUARDED ROW\n")
    case.install(item, "--project", case.workspace, "--trust-project")
    exclusive = guard(case, fcntl.LOCK_EX)
    process = case.start_manager("content", "list", "--rows", "--workspace", case.workspace)
    try:
        try:
            wait_for_flock(process)
            changed = case.lock()
            changed["contents"][0].update(enabled=False, trusted=False, selected=True)
            case.write_lock(changed)
            case.write_trust({"format_version": 1, "roots": []})
        finally:
            release_guard(exclusive)
        result = finish(process)
        require(result.stdout == b"guarded-row@1.0.0 skill enabled=false trusted=false selected=true origin=project origin-trusted=false\n",
                result.stdout)
        require(result.stderr == b"", result.stderr)
    finally:
        stop(process)
    shared = guard(case, fcntl.LOCK_SH)
    try:
        require(case.manager("content", "list", "--rows", "--workspace", case.workspace).stdout == result.stdout,
                "shared rows did not make progress or changed snapshot")
    finally:
        release_guard(shared)
    passed("content rows read lock and trust coherently after the same shared guard as resolve")


def test_scoped_select_and_deselect():
    case = Case("scoped select deselect")
    workspace_b = case.root / "workspace B"
    workspace_b.mkdir()
    project = fixture(case, "project", b"PROJECT\n")
    user = fixture(case, "user", b"USER\n")
    case.install(project, "--project", case.workspace, "--trust-project")
    case.install(user)

    selected = case.manager("content", "select", "--workspace", f"{case.workspace}/./", "project")
    require(selected.stdout == b"select project\n" and selected.stderr == b"", selected)
    require(case.row("project")["selected"] is True, "scoped select did not commit")
    repeated = case.manager("content", "select", "--workspace", case.workspace, "project")
    require(repeated.stdout == b"select project\n" and repeated.stderr == b"", repeated)
    rejected = case.manager("content", "select", "--workspace", workspace_b, "project", code=1)
    require(rejected.stdout == b"" and b"outside this workspace" in rejected.stderr, rejected)
    require(case.row("project")["selected"] is True, "out-of-scope select no-op changed state")

    deselected = case.manager("content", "deselect", "--workspace", case.workspace, "project")
    require(deselected.stdout == b"deselect project\n" and deselected.stderr == b"", deselected)
    require(case.row("project")["selected"] is False, "scoped deselect did not commit")
    repeated = case.manager("content", "deselect", "--workspace", case.workspace, "project")
    require(repeated.stdout == b"deselect project\n" and repeated.stderr == b"", repeated)
    rejected = case.manager("content", "deselect", "--workspace", workspace_b, "project", code=1)
    require(rejected.stdout == b"" and b"outside this workspace" in rejected.stderr, rejected)
    require(case.row("project")["selected"] is False, "out-of-scope deselect no-op changed state")

    for content_id in ("project", "user"):
        workspace = workspace_b if content_id == "user" else case.workspace
        result = case.manager("content", "select", "--workspace", workspace, content_id)
        require(result.stdout == f"select {content_id}\n".encode() and result.stderr == b"", result)
        result = case.manager("content", "deselect", "--workspace", workspace, content_id)
        require(result.stdout == f"deselect {content_id}\n".encode() and result.stderr == b"", result)
    unscoped = case.manager("content", "select", "project")
    require(unscoped.stdout == b"select project\n" and case.row("project")["selected"] is True, unscoped)
    unscoped = case.manager("content", "deselect", "project")
    require(unscoped.stdout == b"deselect project\n" and case.row("project")["selected"] is False, unscoped)

    invalid = case.manager("content", "select", "--workspace", "relative", "project", code=1)
    require(invalid.stdout == b"" and case.row("project")["selected"] is False, invalid)
    invalid = case.manager("content", "deselect", "--workspace", case.workspace, "../escape", code=1)
    require(invalid.stdout == b"", invalid)
    for args in (
        ("content", "select", "--workspace", case.workspace),
        ("content", "select", "--workspace", case.workspace, "project", "extra"),
        ("content", "deselect", "project", "--workspace", case.workspace),
        ("content", "enable", "--workspace", case.workspace, "project"),
    ):
        require(expect(case.run(*args), 2).stdout == b"", args)

    expect(case.run("content", "select", "--workspace", case.workspace, "project"))
    expect(case.run("content", "trust", "remove", case.workspace))
    revoked = case.resolve(case.workspace, code=1)
    require(b"origin is not trusted" in revoked.stderr, revoked.stderr)
    expect(case.run("content", "trust", "add", case.workspace))
    expect(case.run("content", "disable", "project"))
    disabled = case.resolve(case.workspace, code=1)
    require(b"disabled" in disabled.stderr, disabled.stderr)
    expect(case.run("content", "enable", "project"))
    expect(case.run("content", "deselect", "--workspace", case.workspace, "project"))

    shared = guard(case, fcntl.LOCK_SH)
    process = case.start_manager("content", "select", "--workspace", case.workspace, "project")
    try:
        try:
            wait_for_flock(process)
            require(case.row("project")["selected"] is False, "scoped mutation bypassed exclusive guard")
        finally:
            release_guard(shared)
        result = finish(process)
        require(result.stdout == b"select project\n" and result.stderr == b"", result)
    finally:
        stop(process)
    require(case.row("project")["selected"] is True, "scoped mutation did not commit after guard release")
    passed("direct manager A/B scoped select and deselect, no-op rejection, exact output, gates, and guard behavior")


def main():
    require(Path(BIN).is_file() and Path(MANAGER).is_file(), (BIN, MANAGER))
    test_install_lazy_idempotent_and_immutable()
    test_install_rejections()
    test_metadata_mutations_and_frames()
    test_project_trust_and_revoke()
    test_agents_precedence_trust_and_bounds()
    test_content_count_and_aggregate_caps()
    test_empty_state_select_is_read_only()
    test_malformed_modes_doctor_and_status()
    test_guarded_resolve_and_recheck()
    test_workspace_confinement_and_runtime_operations()
    test_runtime_empty_state_and_agents()
    test_prompt_fetch_empty_and_invalid_ids()
    test_content_rows_empty_scope_and_confidentiality()
    test_content_rows_64_65_and_byte_bounds()
    test_content_rows_coherent_guard_snapshot()
    test_scoped_select_and_deselect()
    print(f"ok: all content integration cases passed ({CASE_ID} isolated cases)", flush=True)


if __name__ == "__main__":
    main()
