#!/usr/bin/env python3
"""Focused end-to-end tests for the manager-only versioned content store.

Usage: python3 tests/content_integration.py ./harness

All state is isolated below /tmp. No network or real credentials are used.
"""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile
import time

from harness_support import expect, isolated_env, parse_frame, require, run_process

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
MANAGER = BIN + "-manager"
TMP = tempfile.TemporaryDirectory(prefix="harnes-content-integration-", dir="/tmp")
ROOT = Path(TMP.name)
CASE_ID = 0
FIXTURE_ID = 0


def passed(label):
    print(f"ok: {label}", flush=True)


def write_private(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value if isinstance(value, bytes) else json.dumps(value, separators=(",", ":")).encode())
    path.chmod(0o600)


def require_error(result, message, detail=None):
    require(result.stdout == b"" and message in result.stderr,
            result.stderr if detail is None else detail)
    return result


def require_issue(case, *needles, prefix=None):
    report, _ = doctor(case, 1)
    require(any((prefix is None or issue.startswith(prefix)) and all(needle in issue for needle in needles)
                for issue in report["issues"]), report)


class Case:
    def __init__(self, label):
        global CASE_ID
        CASE_ID += 1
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
        self.env = isolated_env(self.root, config="config home", extra={"HARNESS_MANAGER": MANAGER})
    def run(self, *args, env=None, timeout=15):
        return run_process([BIN, *args], cwd=self.root, env=env or self.env, timeout=timeout)
    def start_manager(self, *args):
        return subprocess.Popen(
            [MANAGER, *map(str, args)],
            cwd=self.root,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    def manager(self, *args, code=0):
        return expect(run_process([MANAGER, *args], cwd=self.root, env=self.env, timeout=15), code)
    def op(self, *args, code=0): return expect(self.run("content", *args), code)
    def select(self, content_id, code=0): return self.op("select", content_id, code=code)
    def deselect(self, content_id, code=0): return self.op("deselect", content_id, code=code)
    def enable(self, content_id, code=0): return self.op("enable", content_id, code=code)
    def disable(self, content_id, code=0): return self.op("disable", content_id, code=code)
    def remove(self, content_id, code=0): return self.op("remove", content_id, code=code)
    def trust_add(self, root): return self.op("trust", "add", root)
    def trust_remove(self, root): return self.op("trust", "remove", root)
    def status(self): return expect(self.run("status", "--json")).stdout
    def lock(self): return json.loads(self.lock_path.read_text())
    def row(self, content_id):
        return next(row for row in self.lock()["contents"] if row["manifest"]["id"] == content_id)
    def set_row(self, content_id, **fields):
        lock = self.lock()
        next(row for row in lock["contents"] if row["manifest"]["id"] == content_id).update(fields)
        self.write_lock(lock)
    def write_lock(self, value): write_private(self.lock_path, value)
    def trust(self): return json.loads(self.trust_path.read_text())
    def write_trust(self, value): write_private(self.trust_path, value)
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
    row = {"id": content_id, "version": version, "api_version": 1, "kind": kind,
           "name": name or f"Name {content_id}",
           "description": description if description is not None else f"Description {content_id}",
           "entry_point": entry_point, "sha256": hashlib.sha256(body).hexdigest()}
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


def resolved(case, workspace=None, select=None):
    return parse_frame(case.resolve(workspace, select).stdout)


def doctor(case, code=0):
    result = expect(case.run("doctor", "--json"), code)
    return json.loads(result.stdout), result


def runtime_result(case, workspace=None, prompt=None, code=0):
    args = ["content", "runtime", "--workspace", workspace or case.workspace]
    if prompt is not None:
        args += ["--prompt", prompt]
    return case.manager(*args, "--frames", code=code)


def runtime_blocks(case, workspace=None, prompt=None, code=0):
    result = runtime_result(case, workspace, prompt, code)
    return parse_frame(result.stdout) if code == 0 else result


def test_install_lazy_idempotent_and_immutable():
    case = Case("install lazy idempotent")
    empty = case.op("list", "--json")
    require(json.loads(empty.stdout) == {"format_version": 1, "contents": []}, empty.stdout)
    direct = expect(run_process([MANAGER, "content", "list", "--json"], cwd=case.root, env=case.env, timeout=10))
    require(direct.stdout == empty.stdout, "direct manager and delegate disagree")
    help_result = expect(case.run("--help"))
    require(b"harness content resolve --workspace PATH" in help_result.stdout, "content resolve missing from HELP")
    require(resolved(case) == [], "empty resolve did not return an empty frame")
    require(not case.content.exists() and not case.trust_path.exists(), "empty resolve created content state")
    # A valid extension lock is a canary: no content operation may rewrite it.
    extension_bytes = b'{"format_version":1,"extensions":[]}'
    write_private(case.extension_lock_path, extension_bytes)
    status_before = case.status()
    item = fixture(case, "lazy", "skill \u2603\n".encode(), entry_point="nested/body.txt")
    lock = json.loads(case.install(item, "--json").stdout)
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
    listed = case.op("list")
    require(b"lazy@1.0.0 skill Name lazy Description lazy" in listed.stdout, listed.stdout)
    require(b"enabled=true trusted=true selected=false origin=user" in listed.stdout, listed.stdout)
    case.op("list", "--json")
    require(stored_body.stat().st_atime_ns == 1_000_000_000, "content list read the body")
    stored_body.unlink()
    listed = case.op("list")
    require(b"lazy@1.0.0" in listed.stdout, listed.stdout)
    case.op("list", "--json")
    require_error(case.resolve(select="lazy", code=1), b"missing or unreadable")
    case.install(item, "--json")
    require(stored_body.read_bytes() == item["body"].read_bytes() and mode(stored_body) == 0o600, "body was not healed")
    stored_manifest.unlink()
    case.op("list", "--json")
    case.install(item, "--json")
    require(stored_manifest.read_bytes() == item["manifest"].read_bytes(), "manifest was not healed")
    # Existing differing bytes are never overwritten.
    stored_body.write_bytes(b"tampered\n")
    stored_body.chmod(0o600)
    mismatch = case.install(item, "--json", code=1)
    require(b"different bytes" in mismatch.stderr, mismatch.stderr)
    require(stored_body.read_bytes() == b"tampered\n", "immutable mismatch was overwritten")
    require(case.extension_lock_path.read_bytes() == extension_bytes, "extension lock changed")
    require(case.status() == status_before, "status output changed")
    passed("install, lazy list, idempotence, counterpart healing, immutability, and extension isolation")


def test_install_rejections():
    case = Case("install rejections")
    bad_hash = fixture(case, "badhash", b"body\n")
    rewrite_fixture(bad_hash, sha256="0" * 64)
    result = case.install(bad_hash, "--json", code=1)
    require(b"SHA-256 mismatch" in result.stderr, result.stderr)
    require(not (case.content / "badhash").exists(), "hash mismatch left a content directory")
    def reject_install(item, detail):
        case.install(item, "--json", code=1)
        require(not (case.content / item["row"]["id"]).exists(), detail)
    def reject_link(content_id, body, field, target_name):
        item = fixture(case, content_id, body)
        target = case.root / target_name
        target.write_bytes(item[field].read_bytes())
        item[field].unlink(); item[field].symlink_to(target)
        case.install(item, "--json", code=1)
    for content_id, body, kind in (
        ("nul", b"a\0b", "prompt"), ("utf8", b"\xff", "prompt"),
        ("oversized", b"x" * 65537, "prompt"), ("badtheme", b"dark", "theme"),
    ):
        reject_install(fixture(case, content_id, body, kind=kind), content_id)
    for content_id, name in (("csi", "escape\u009b31m"), ("bidi", "bidi\u202eoverride")):
        reject_install(fixture(case, content_id, b"x\n", name=name), content_id)
    for content_id, entry_point in (("escape", "../escape"), ("absolute", "/tmp/escape"), ("collision", "content.json")):
        reject_install(fixture(case, content_id, b"x\n", entry_point=entry_point), (content_id, entry_point))
    reject_install(fixture(case, "../escape", b"x\n"), "../escape")
    require(not (case.root / "escape").exists(), "identity traversal escaped the store")
    reject_link("source-link", b"linked\n", "body", "linked target.txt")
    reject_link("manifest-link", b"manifest link\n", "manifest", "manifest target.json")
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
    case.remove("immutable")
    require(not (case.content / "immutable").exists(), "remove left the old version directory")
    case.install(other_version, "--json")
    case.select("immutable")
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
    case.select("skill")
    case.select("theme")
    require(case.row("skill")["selected"] is True and case.row("prompt")["selected"] is False, "select mutated the wrong row")
    require(resolved(case) == [(1, b"SKILL\n"), (4, b"dark\n")], "selected frame order or kinds differ")
    require(resolved(case, select="prompt") == [(2, b"PROMPT\n")], "--select did not isolate one ID")
    case.deselect("skill")
    require(resolved(case) == [(4, b"dark\n")], "deselect failed")
    case.select("skill")
    case.disable("skill")
    require_error(case.resolve(code=1), b"disabled")
    case.enable("skill")
    require(resolved(case) == [(1, b"SKILL\n"), (4, b"dark\n")], "enable failed")
    case.set_row("skill", trusted=False)
    case.resolve(code=1)
    case.set_row("skill", trusted=True)
    body_path = case.stored_body(skill)
    body_path.write_bytes(b"TAMPER\n")
    body_path.chmod(0o600)
    require_error(case.resolve(code=1), b"SHA-256 mismatch")
    body_path.write_bytes(b"SKILL\n")
    body_path.chmod(0o600)
    require(resolved(case)[0] == (1, b"SKILL\n"), "restored body did not resolve")
    case.deselect("theme")
    case.disable("theme")
    require(resolved(case) == [(1, b"SKILL\n")], "unselected disabled content was not ignored")
    case.remove("prompt")
    require(not (case.content / "prompt").exists(), "remove left the prompt directory")
    require((case.content / "skill").is_dir() and (case.content / "theme").is_dir(), "remove deleted another ID")
    require(all(row["manifest"]["id"] != "prompt" for row in case.lock()["contents"]), "remove left a lock row")
    case.remove("../escape", code=1)
    case.select("missing", code=1)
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
    case.select("project")
    require(resolved(case) == [(1, b"PROJECT\n")], "trusted project did not resolve")
    before = snapshot(case.trust_path)
    case.trust_add(spelled)
    require(snapshot(case.trust_path) == before, "duplicate trust grant rewrote trust.json")
    case.trust_remove(spelled)
    require(case.trust()["roots"] == [], "trust revocation failed")
    require_error(case.resolve(code=1), b"origin is not trusted")
    case.trust_add(case.workspace)
    require(resolved(case) == [(1, b"PROJECT\n")], "re-grant did not restore resolve")
    case.trust_remove(case.workspace)
    case.install(item, "--project", case.workspace, "--trust-project", "--json")
    require(case.trust()["roots"] == [str(case.workspace)], "project reinstall did not restore its explicit grant")
    require(resolved(case) == [(1, b"PROJECT\n")], "project reinstall did not heal trust")
    passed("project origin normalization, explicit grant, idempotence, revocation, and re-grant")


def write_agents(root, relative, body):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def test_agents_precedence_trust_and_bounds():
    case = Case("agent context discovery")
    selected = fixture(case, "selected", b"SELECTED\n")
    case.install(selected, "--json")
    case.select("selected")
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
    require_error(case.resolve(code=1), b"exact trust grant")
    other = case.root / "other"
    other.mkdir()
    case.trust_add(other)
    case.resolve(code=1)
    case.trust_add(f"{workspace}/./")
    blocks = resolved(case)
    require(blocks == [(1, b"SELECTED\n"), (3, b"ROOT\n")], blocks)
    # Running in a nested directory loads ancestor plus working-directory files.
    case.trust_add(workspace / "a")
    nested = resolved(case, workspace / "a")
    require(nested == [(1, b"SELECTED\n"), (3, b"ROOT\n"), (3, b"A\n")], nested)
    case.trust_remove(workspace / "a")
    case.trust_remove(workspace)
    case.resolve(code=1)
    # Nested files are not scanned at all, regardless of count or size.
    for name, count, pattern, body in (
        ("many agents", 33, "d{index:02d}", b"x\n"),
        ("large agents", 5, "d{index}", b"x" * 65536),
    ):
        root = case.root / name
        for index in range(count):
            write_agents(root, f"{pattern.format(index=index)}/AGENTS.md", body)
        require(resolved(case, root) == [(1, b"SELECTED\n")], f"nested files leaked from {name}")
    # A huge workspace root is never listed; only named candidates are probed.
    entries = case.root / "bounded entries"
    entries.mkdir()
    for index in range(4097):
        (entries / f"f{index:04d}").touch()
    write_agents(entries, "AGENTS.md", b"BOUND\n")
    case.trust_add(entries)
    require(resolved(case, entries) == [(1, b"SELECTED\n"), (3, b"BOUND\n")], "bounded root context")
    invalid = case.root / "invalid agents"
    write_agents(invalid, "AGENTS.md", b"\xff")
    case.trust_add(invalid)
    case.resolve(invalid, code=1)
    passed("agent-directory/workspace/ancestor context precedence, exact trust, revocation, and unbounded sibling trees")


def test_content_count_and_aggregate_caps():
    case = Case("content caps")
    items = [fixture(case, f"c{index:02d}", b"x\n") for index in range(17)]
    for item in items:
        case.install(item, "--json")
        case.select(item["row"]["id"])
    case.resolve(code=1)
    case.deselect("c16")
    require(len(resolved(case)) == 16, "16 selected content blocks were not accepted")
    large_case = Case("aggregate cap")
    for index in range(5):
        item = fixture(large_case, f"large{index}", b"x" * 65536)
        large_case.install(item, "--json")
        large_case.select(item["row"]["id"])
    large_case.resolve(code=1)
    passed("16-content-block limit and 262144-byte aggregate limit")


def test_empty_state_select_is_read_only():
    case = Case("empty state select")
    require_error(case.resolve(select="missing", code=1), b"content is not installed")
    require(not case.content.exists() and not case.trust_path.exists(), "empty --select created content state")
    passed("empty-state --select fails without creating lock, guard, or trust state")


def test_malformed_modes_doctor_and_status():
    case = Case("doctor and malformed state")
    baseline, _ = doctor(case)
    require(baseline["ok"] is True, baseline)
    require(not case.content.exists() and not case.trust_path.exists(), "read-only doctor created content state")
    status_before = case.status()
    require(json.loads(status_before)["status_version"] == 1, "status_version changed")
    item = fixture(case, "doctored", b"DOCTOR\n")
    case.install(item, "--json")
    case.select("doctored")
    case.trust_add(case.workspace)
    valid_lock = case.lock_path.read_bytes()
    valid_trust = case.trust_path.read_bytes()
    body_path = case.stored_body(item)
    manifest_path = case.stored_manifest(item)
    valid_body = body_path.read_bytes()
    valid_manifest = manifest_path.read_bytes()
    require(case.status() == status_before, "content changed status bytes")
    for malformed in (b"{", b" " * (1024 * 1024 + 1)):
        case.write_lock(malformed)
        case.op("list", "--json", code=1)
        case.resolve(code=1)
        require_issue(case, "lock", prefix="content:")
    duplicate = json.loads(valid_lock)
    duplicate["contents"].append(duplicate["contents"][0])
    case.write_lock(duplicate)
    case.op("list", code=1)
    case.write_lock(valid_lock)
    def broken(path, *needles, command=None):
        path.chmod(0o644)
        if command is not None:
            command()
        require_issue(case, *needles)
        path.chmod(0o600)
    broken(case.lock_path, "content lock", "0600", command=lambda: case.op("list", code=1))
    broken(body_path, "body", "0600", command=lambda: (case.op("list", "--json"), case.resolve(code=1)))
    body_path.write_bytes(b"TAMPER\n")
    body_path.chmod(0o600)
    case.resolve(code=1)
    require_issue(case, "SHA-256 mismatch")
    body_path.write_bytes(valid_body)
    body_path.chmod(0o600)
    broken(manifest_path, "content.json", "0600")
    require(manifest_path.read_bytes() == valid_manifest, "doctor modified content.json")
    broken(case.trust_path, "content trust", "0600", command=lambda: case.resolve(code=1))
    case.write_trust(b"{")
    case.resolve(code=1)
    require_issue(case, "content trust")
    case.write_trust(valid_trust)
    broken(case.guard_path, "content guard", "0600")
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
    require(case.status() == status_before, "status_version output changed")
    passed("malformed/oversized locks, wrong modes, hash/doctor text+JSON, read-only doctor, and stable status")


@contextmanager
def locked_guard(case, operation):
    fd = os.open(case.guard_path, os.O_RDWR)
    fcntl.flock(fd, operation)
    try:
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def wait_for_flock(process):
    deadline = time.monotonic() + 8
    flock_syscalls = {"73"} if platform.machine() == "x86_64" else {"32"}
    details = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            out, err = process.communicate()
            raise AssertionError(("process exited before flock", process.args, process.returncode, out, err))
        try:
            fields = Path(f"/proc/{process.pid}/syscall").read_text().split()
            wchan = Path(f"/proc/{process.pid}/wchan").read_text()
            details = f"syscall={fields[:1]} wchan={wchan}"
            if (fields and fields[0] in flock_syscalls) or "flock" in wchan or "locks_lock" in wchan:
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


def run_guarded(case, operation, args, while_held, code=0):
    process = None
    try:
        with locked_guard(case, operation):
            process = case.start_manager(*args)
            wait_for_flock(process)
            while_held()
        return finish(process, code)
    finally:
        if process is not None:
            stop(process)


def test_guarded_resolve_and_recheck():
    case = Case("guard recheck")
    item = fixture(case, "guarded", b"GUARDED\n")
    case.install(item, "--json")
    case.select("guarded")

    # A resolver takes the same shared lock and therefore makes progress.
    with locked_guard(case, fcntl.LOCK_SH):
        require(resolved(case) == [(1, b"GUARDED\n")], "shared resolve did not progress")

    # An exclusive writer waits until the external shared holder releases it.
    run_guarded(case, fcntl.LOCK_SH, ("content", "disable", "guarded"),
                lambda: require(case.row("guarded")["enabled"] is True,
                                "writer mutated before acquiring the guard"))
    require(case.row("guarded")["enabled"] is False, "writer did not mutate after guard release")
    case.enable("guarded")

    # Block a resolver before its first lock read, change the lock while the
    # exclusive guard is held, and prove the post-acquisition read sees it.
    valid_lock = case.lock_path.read_bytes()
    require_error(run_guarded(case, fcntl.LOCK_EX, ("content", "resolve", "--workspace", case.workspace, "--frames"),
                              lambda: case.set_row("guarded", enabled=False), code=1), b"disabled")
    case.write_lock(valid_lock)
    project_case = Case("guard trust recheck")
    project = fixture(project_case, "project-guard", b"PROJECT GUARD\n")
    project_case.install(project, "--project", project_case.workspace, "--trust-project", "--json")
    project_case.select("project-guard")
    require_error(run_guarded(project_case, fcntl.LOCK_EX,
                              ("content", "resolve", "--workspace", project_case.workspace, "--frames"),
                              lambda: project_case.write_trust({"format_version": 1, "roots": []}), code=1),
                  b"origin is not trusted")
    passed("shared resolve, exclusive mutation, and post-guard lock/trust re-reads")


def test_workspace_confinement_and_runtime_operations():
    case = Case("workspace confinement")
    workspace_a = case.workspace
    workspace_b = case.root / "workspace B"
    workspace_b.mkdir()

    # Project rows are installed for workspace A; the user row is global.
    for content_id, body, kind, flags in (
        ("proj-skill", b"PROJECT-A\n", "skill", ("--project", workspace_a, "--trust-project", "--json")),
        ("proj-prompt", b"PROMPT-A\n", "prompt", ("--project", workspace_a, "--trust-project", "--json")),
        ("proj-theme", b"dark\n", "theme", ("--project", workspace_a, "--trust-project", "--json")),
        ("user-skill", b"USER\n", "skill", ("--json",)),
    ):
        item = fixture(case, content_id, body, kind=kind)
        if content_id == "proj-prompt":
            project_prompt = item
        case.install(item, *flags)
    expected_snapshot = [(1, b"PROJECT-A\n"), (4, b"dark\n"), (1, b"USER\n")]
    for content_id in ("proj-skill", "proj-prompt", "proj-theme", "user-skill"):
        case.select(content_id)

    # Workspace A: public resolve returns every selected in-scope kind, while
    # the runtime snapshot never reads or frames the kind-2 prompt body.
    expected_resolved = [(1, b"PROJECT-A\n"), (2, b"PROMPT-A\n"), (4, b"dark\n"), (1, b"USER\n")]
    require(resolved(case, workspace_a) == expected_resolved, "A public resolve differed")
    require(runtime_blocks(case, workspace_a) == expected_snapshot, "A runtime snapshot differed")

    # Workspace B: default public and runtime resolution skip out-of-scope
    # project rows before any body read; user content remains usable in both.
    require(resolved(case, workspace_b) == [(1, b"USER\n")], "B public resolve leaked project content")
    require(runtime_blocks(case, workspace_b) == [(1, b"USER\n")], "B runtime snapshot leaked project content")

    # Explicit selection/fetch of an out-of-scope row fails closed in B.
    require_error(case.resolve(workspace_b, select="proj-skill", code=1), b"outside this workspace")
    require_error(runtime_result(case, workspace_b, "proj-prompt", code=1), b"outside this workspace")

    # The public delegate route forwards the additive operation intact.
    delegated = case.run("content", "runtime", "--workspace", workspace_a, "--frames")
    require(parse_frame(expect(delegated).stdout) == expected_snapshot, "delegated runtime snapshot differed")

    # Prompt fetch in A returns exactly one verified kind-2 block; an unknown
    # ID returns a valid empty frame sentinel; a known wrong-kind row is an
    # error, never the sentinel.
    require(runtime_blocks(case, workspace_a, "proj-prompt") == [(2, b"PROMPT-A\n")], "A prompt fetch differed")
    require(runtime_blocks(case, workspace_a, "missing") == [], "unknown prompt ID was not the empty sentinel")
    require_error(runtime_result(case, workspace_a, "proj-skill", code=1), b"not a prompt")
    require_error(runtime_result(case, workspace_a, "user-skill", code=1), b"not a prompt")

    # Deselected, disabled, and untrusted prompt rows are errors, never the
    # sentinel; none of them breaks the snapshot, which never reads the body.
    case.deselect("proj-prompt")
    require_error(runtime_result(case, workspace_a, "proj-prompt", code=1), b"deselected")
    require(runtime_blocks(case, workspace_a) == expected_snapshot, "snapshot changed while the prompt was deselected")
    case.select("proj-prompt")
    case.disable("proj-prompt")
    require_error(runtime_result(case, workspace_a, "proj-prompt", code=1), b"disabled")
    require(runtime_blocks(case, workspace_a) == expected_snapshot, "snapshot broke on a disabled prompt")
    case.enable("proj-prompt")
    case.set_row("proj-prompt", trusted=False)
    require_error(runtime_result(case, workspace_a, "proj-prompt", code=1), b"untrusted")
    case.set_row("proj-prompt", trusted=True)
    require(runtime_blocks(case, workspace_a, "proj-prompt") == [(2, b"PROMPT-A\n")], "re-trusted prompt did not fetch")

    # A tampered selected prompt body does not break the runtime snapshot (the
    # body is never read), but public resolve and the prompt fetch fail closed.
    prompt_body_path = case.stored_body(project_prompt)
    valid_prompt_body = prompt_body_path.read_bytes()
    prompt_body_path.write_bytes(b"TAMPERED\n")
    prompt_body_path.chmod(0o600)
    require(runtime_blocks(case, workspace_a) == expected_snapshot, "snapshot read the tampered prompt body")
    require_error(case.resolve(workspace_a, code=1), b"SHA-256 mismatch")
    require_error(runtime_result(case, workspace_a, "proj-prompt", code=1), b"SHA-256 mismatch")

    # A missing selected prompt body likewise never breaks the snapshot.
    prompt_body_path.unlink()
    require(runtime_blocks(case, workspace_a) == expected_snapshot, "snapshot read the missing prompt body")
    require_error(runtime_result(case, workspace_a, "proj-prompt", code=1), b"missing or unreadable")
    prompt_body_path.write_bytes(valid_prompt_body)
    prompt_body_path.chmod(0o600)
    require(runtime_blocks(case, workspace_a, "proj-prompt") == [(2, b"PROMPT-A\n")], "restored prompt body did not fetch")

    # Revocation in A fails A's project rows closed but never permits
    # cross-workspace use in B; user content remains usable in both.
    case.trust_remove(workspace_a)
    require_error(case.resolve(workspace_a, code=1), b"origin is not trusted")
    require_error(runtime_result(case, workspace_a, code=1), b"origin is not trusted")
    require_error(runtime_result(case, workspace_a, "proj-prompt", code=1), b"origin is not trusted")
    require(resolved(case, workspace_b) == [(1, b"USER\n")], "B resolve changed after A revocation")
    require(runtime_blocks(case, workspace_b) == [(1, b"USER\n")], "B snapshot changed after A revocation")
    require_error(case.resolve(workspace_b, select="proj-skill", code=1), b"outside this workspace")
    require_error(runtime_result(case, workspace_b, "proj-prompt", code=1), b"outside this workspace")
    case.trust_add(workspace_a)
    require(resolved(case, workspace_a) == expected_resolved, "A re-grant did not restore resolve")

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
    require(runtime_blocks(case) == [], "empty runtime snapshot was not an empty frame")
    require(not case.content.exists() and not case.trust_path.exists(), "empty runtime snapshot created content state")
    # Unknown prompt ID in the empty state returns the sentinel read-only.
    require(runtime_blocks(case, prompt="missing") == [], "empty-state unknown prompt was not the sentinel")
    require(not case.content.exists() and not case.trust_path.exists(), "empty-state prompt fetch created content state")

    # AGENTS.md is discovered like public resolve and fails closed without a
    # grant; the prompt-only operation never discovers AGENTS at all.
    write_agents(case.workspace, "AGENTS.md", b"ROOT\n")
    require_error(runtime_result(case, code=1), b"exact trust grant")
    require(not case.content.exists() and not case.trust_path.exists(), "refused snapshot created content state")
    require(runtime_blocks(case, prompt="missing") == [], "prompt-only fetch discovered AGENTS")
    case.trust_add(case.workspace)
    require(runtime_blocks(case) == [(3, b"ROOT\n")], "trusted AGENTS missing from the runtime snapshot")
    # With state present, an unknown prompt ID is still the sentinel and still
    # returns no AGENTS blocks.
    require(runtime_blocks(case, prompt="missing") == [], "unknown prompt with state was not the sentinel")
    passed("runtime empty state, read-only sentinel, AGENTS discovery parity, and prompt-only AGENTS exclusion")


def test_prompt_fetch_empty_and_invalid_ids():
    case = Case("prompt fetch empty and invalid")
    # Direct invalid prompt IDs are errors, never the empty sentinel, and
    # create no state even when the store is empty.
    for bad_id in ("", ".", "..", "Bad", "with space", "a" * 65, "../escape", "a/b"):
        result = runtime_result(case, prompt=bad_id, code=1)
        require_error(result, b"invalid content id", (bad_id, result.stderr))
    require(not case.content.exists() and not case.trust_path.exists(), "invalid prompt ID created content state")

    # A selected empty prompt returns exactly one (2, b"") block from the
    # prompt fetch and from public resolve, while the runtime snapshot still
    # never reads or frames the kind-2 body.
    empty_prompt = fixture(case, "empty-prompt", b"", kind="prompt")
    case.install(empty_prompt, "--json")
    case.select("empty-prompt")
    require(runtime_blocks(case, prompt="empty-prompt") == [(2, b"")], "empty prompt fetch differed")
    require(resolved(case) == [(2, b"")], "public resolve differed for the empty prompt")
    require(runtime_blocks(case) == [], "runtime snapshot framed the empty prompt")

    # An unknown valid ID returns the valid empty frame sentinel.
    require(runtime_blocks(case, prompt="missing-prompt") == [], "unknown valid ID was not the sentinel")

    # In a fresh empty state the unknown-ID sentinel is read-only and creates
    # no lock, guard, or trust state.
    fresh = Case("prompt fetch unknown no state")
    require(runtime_blocks(fresh, prompt="missing-prompt") == [], "empty-state unknown ID was not the sentinel")
    require(not fresh.content.exists() and not fresh.trust_path.exists(), "unknown prompt fetch created state")
    passed("direct invalid prompt ID errors, selected empty prompt (2, b\"\") block, and read-only unknown-ID sentinel")


def test_content_rows_empty_scope_and_confidentiality():
    case = Case("rows empty scope confidentiality")
    def rows(workspace, code=0):
        return case.manager("content", "list", "--rows", "--workspace", workspace, code=code)
    spelled = f"{case.workspace}/./"
    for direct in (False, True):
        result = (case.manager if direct else case.run)("content", "list", "--rows", "--workspace", spelled)
        expect(result)
        require(result.stdout == b"" and result.stderr == b"", (direct, result.stdout, result.stderr))
    require(not case.content.exists() and not case.trust_path.exists(), "empty rows created content state")
    invalid = rows("relative", code=1)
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
    for content_id, fields in (
        ("user-row", dict(enabled=True, trusted=False, selected=True)),
        ("project-a", dict(enabled=False, trusted=True, selected=True)),
        ("project-b", dict(enabled=True, trusted=False, selected=False)),
    ):
        case.set_row(content_id, **fields)
    user_row = b"user-row@1.2.3 skill enabled=true trusted=false selected=true origin=user origin-trusted=true\n"
    project_a_row = b"project-a@4.5.6 prompt enabled=false trusted=true selected=true origin=project origin-trusted=true\n"
    project_b_row = b"project-b@9.8.7 skill enabled=true trusted=false selected=false origin=project origin-trusted=true\n"
    expected_a = user_row + project_a_row
    listed_a = rows(spelled)
    require(listed_a.stdout == expected_a and listed_a.stderr == b"", listed_a.stdout)
    require(case.run("content", "list", "--rows", "--workspace", case.workspace).stdout == expected_a,
            "delegate and direct manager rows differ")
    listed_b = rows(workspace_b)
    require(listed_b.stdout == user_row + project_b_row, listed_b.stdout)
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
    tracked = [path for item in (user, project_a, project_b)
               for path in (case.stored_body(item), case.stored_manifest(item))]
    for path in tracked:
        os.utime(path, ns=(1_000_000_000, 2_000_000_000))
    rows(case.workspace)
    rows(workspace_b)
    for path in tracked:
        require(path.stat().st_atime_ns == 1_000_000_000, f"rows read body/manifest: {path}")
    for path in tracked:
        path.unlink()
    require(rows(case.workspace).stdout == expected_a, "rows required a body or manifest")
    case.trust_remove(case.workspace)
    revoked = rows(case.workspace)
    revoked_a_row = b"project-a@4.5.6 prompt enabled=false trusted=true selected=true origin=project origin-trusted=false\n"
    require(revoked.stdout == user_row + revoked_a_row, revoked.stdout)
    passed("content rows empty no-create, exact scope/flags/origin trust, confidentiality, and body/manifest independence")


def test_content_rows_64_65_and_byte_bounds():
    case = Case("rows count and byte bounds")
    def write_rows(count, origin=None):
        contents = [{
            "manifest": {"id": str(index) + "a" * (64 - len(str(index))), "version": "v" * 64, "api_version": 1,
                         "kind": "prompt", "name": "Name must not be emitted", "description": "Description must not be emitted",
                         "entry_point": "missing-body.txt", "sha256": "0" * 64},
            "enabled": False, "trusted": False, "selected": False, "origin": origin or str(case.workspace),
        } for index in range(count)]
        case.write_lock({"format_version": 1, "contents": contents})
    def rows(workspace):
        return case.manager("content", "list", "--rows", "--workspace", workspace)
    write_rows(65)
    result = rows(f"{case.workspace}/./")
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
    exact = rows(case.workspace)
    require(len(exact.stdout) == 13_824 and len(exact.stdout.splitlines()) == 64, len(exact.stdout))
    require(b"content list truncated" not in exact.stdout, "exact 64 rows was marked truncated")
    write_rows(65, origin=str(case.root / "another workspace"))
    scoped = rows(case.workspace)
    require(scoped.stdout == b"" and scoped.stderr == b"", scoped.stdout)
    passed("content rows emit 64 complete maximum-size rows, notice only at 65, and enforce scope/byte bounds")


def test_content_rows_coherent_guard_snapshot():
    case = Case("rows coherent guard")
    item = fixture(case, "guarded-row", b"GUARDED ROW\n")
    case.install(item, "--project", case.workspace, "--trust-project")
    def mutate():
        changed = case.lock()
        changed["contents"][0].update(enabled=False, trusted=False, selected=True)
        case.write_lock(changed)
        case.write_trust({"format_version": 1, "roots": []})
    result = run_guarded(case, fcntl.LOCK_EX, ("content", "list", "--rows", "--workspace", case.workspace), mutate)
    require(result.stdout == b"guarded-row@1.0.0 skill enabled=false trusted=false selected=true origin=project origin-trusted=false\n",
            result.stdout)
    require(result.stderr == b"", result.stderr)
    with locked_guard(case, fcntl.LOCK_SH):
        require(case.manager("content", "list", "--rows", "--workspace", case.workspace).stdout == result.stdout,
                "shared rows did not make progress or changed snapshot")
    passed("content rows read lock and trust coherently after the same shared guard as resolve")


def test_scoped_select_and_deselect():
    case = Case("scoped select deselect")
    def scoped(operation, workspace, content_id, code=0):
        return case.manager("content", operation, "--workspace", workspace, content_id, code=code)
    workspace_b = case.root / "workspace B"
    workspace_b.mkdir()
    project = fixture(case, "project", b"PROJECT\n")
    user = fixture(case, "user", b"USER\n")
    case.install(project, "--project", case.workspace, "--trust-project")
    case.install(user)
    def scoped_ok(operation, workspace, content_id):
        result = scoped(operation, workspace, content_id)
        require(result.stdout == f"{operation} {content_id}\n".encode() and result.stderr == b"", result)
        return result
    for operation, expected in (("select", True), ("deselect", False)):
        scoped_ok(operation, f"{case.workspace}/./" if operation == "select" else case.workspace, "project")
        require(case.row("project")["selected"] is expected, f"scoped {operation} did not commit")
        scoped_ok(operation, case.workspace, "project")
        rejected = scoped(operation, workspace_b, "project", code=1)
        require_error(rejected, b"outside this workspace", rejected)
        require(case.row("project")["selected"] is expected, f"out-of-scope {operation} no-op changed state")
    for content_id in ("project", "user"):
        workspace = workspace_b if content_id == "user" else case.workspace
        scoped_ok("select", workspace, content_id)
        scoped_ok("deselect", workspace, content_id)
    unscoped = case.manager("content", "select", "project")
    require(unscoped.stdout == b"select project\n" and case.row("project")["selected"] is True, unscoped)
    unscoped = case.manager("content", "deselect", "project")
    require(unscoped.stdout == b"deselect project\n" and case.row("project")["selected"] is False, unscoped)
    invalid = scoped("select", "relative", "project", code=1)
    require(invalid.stdout == b"" and case.row("project")["selected"] is False, invalid)
    invalid = scoped("deselect", case.workspace, "../escape", code=1)
    require(invalid.stdout == b"", invalid)
    for args in (
        ("content", "select", "--workspace", case.workspace),
        ("content", "select", "--workspace", case.workspace, "project", "extra"),
        ("content", "deselect", "project", "--workspace", case.workspace),
        ("content", "enable", "--workspace", case.workspace, "project"),
    ):
        require(expect(case.run(*args), 2).stdout == b"", args)
    case.op("select", "--workspace", case.workspace, "project")
    case.trust_remove(case.workspace)
    revoked = case.resolve(case.workspace, code=1)
    require(b"origin is not trusted" in revoked.stderr, revoked.stderr)
    case.trust_add(case.workspace)
    case.disable("project")
    disabled = case.resolve(case.workspace, code=1)
    require(b"disabled" in disabled.stderr, disabled.stderr)
    case.enable("project")
    case.op("deselect", "--workspace", case.workspace, "project")
    result = run_guarded(case, fcntl.LOCK_SH, ("content", "select", "--workspace", case.workspace, "project"),
                         lambda: require(case.row("project")["selected"] is False,
                                         "scoped mutation bypassed exclusive guard"))
    require(result.stdout == b"select project\n" and result.stderr == b"", result)
    require(case.row("project")["selected"] is True, "scoped mutation did not commit after guard release")
    passed("direct manager A/B scoped select and deselect, no-op rejection, exact output, gates, and guard behavior")


def main():
    require(Path(BIN).is_file() and Path(MANAGER).is_file(), (BIN, MANAGER))
    tests = (
        test_install_lazy_idempotent_and_immutable, test_install_rejections, test_metadata_mutations_and_frames,
        test_project_trust_and_revoke, test_agents_precedence_trust_and_bounds, test_content_count_and_aggregate_caps,
        test_empty_state_select_is_read_only, test_malformed_modes_doctor_and_status, test_guarded_resolve_and_recheck,
        test_workspace_confinement_and_runtime_operations, test_runtime_empty_state_and_agents,
        test_prompt_fetch_empty_and_invalid_ids, test_content_rows_empty_scope_and_confidentiality,
        test_content_rows_64_65_and_byte_bounds, test_content_rows_coherent_guard_snapshot, test_scoped_select_and_deselect,
    )
    for test in tests:
        test()
    print(f"ok: all content integration cases passed ({CASE_ID} isolated cases)", flush=True)


if __name__ == "__main__":
    main()
