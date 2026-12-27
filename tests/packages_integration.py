#!/usr/bin/env python3
"""End-to-end tests for harness package management.

Usage: python3 tests/packages_integration.py ./harness
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer

from harness_support import check as support_check, isolated_env, run_checked, sha256_hex as sha

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
MANAGER = BIN.with_name(BIN.name + "-manager")
REPO = Path(__file__).resolve().parent.parent
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
TMP = tempfile.TemporaryDirectory(prefix="harness packages ", dir="/tmp")
ROOT = Path(TMP.name)
CHECKS = []

ECHO_ARTIFACT = REPO / "catalog/plugins/echo/1.0.0/bin/harness-echo"
THEME_FIXTURE = REPO / "evidence/phase10/theme-fixtures/package-theme.json"
if not ECHO_ARTIFACT.is_file() or not THEME_FIXTURE.is_file():
    raise SystemExit("packages integration requires the repository catalog and phase10 theme fixture")


def check(name, condition, detail=""):
    support_check(name, condition, detail, checks=CHECKS, flush=True)


def decode_frame(data):
    if len(data) < 20 or data[:4] != b"HNS1" or data[4] != 1 or data[5:8] != b"\0\0\0":
        raise AssertionError(f"bad frame header: {data[:24]!r}")
    length = struct.unpack("<Q", data[8:16])[0]
    payload = data[20:]
    if length != len(payload):
        raise AssertionError(f"frame length mismatch {length} != {len(payload)}")
    blocks = []
    index = 0
    while index < len(payload):
        kind = payload[index]
        size = struct.unpack("<Q", payload[index + 1:index + 9])[0]
        index += 9
        body = payload[index:index + size]
        index += size
        blocks.append((kind, body.decode("utf-8")))
    return blocks


class Case:
    def __init__(self, label):
        self.root = ROOT / f"{label} with spaces"
        self.config = self.root / "config home"
        self.home = self.root / "home"
        self.workspace = self.root / "workspace"
        self.state = self.root / "state"
        for directory in (self.config, self.home, self.workspace, self.state):
            directory.mkdir(parents=True)
        self.env = isolated_env(self.root, config="config home",
                                extra={"HARNESS_MANAGER": str(MANAGER)})

    def run(self, *args, code=0, binary=None, timeout=30):
        return run_checked([binary or BIN, *args], cwd=self.root, env=self.env,
                           timeout=timeout, code=code, limit=1000)

    def manager(self, *args, code=0, timeout=30):
        return self.run(*args, code=code, binary=MANAGER, timeout=timeout)

    def lock(self):
        path = self.config / "harness/packages/lock.json"
        return json.loads(path.read_text()) if path.exists() else {"format_version": 1, "packages": []}

    def row(self, pid):
        return next((row for row in self.lock()["packages"] if row["id"] == pid), None)

    def extension_lock(self):
        path = self.config / "harness/extensions/lock.json"
        return json.loads(path.read_text()) if path.exists() else {"format_version": 1, "extensions": []}

    def extension_row(self, eid):
        return next((row for row in self.extension_lock()["extensions"] if row["manifest"]["id"] == eid), None)


def package_file(source, target, data):
    path = source / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"source": target, "target": target, "sha256": sha(data)}


def write_extension(root, eid, version, capability="echo", dependencies=None, artifact=None):
    ext_dir = root / "extensions" / eid
    (ext_dir / "bin").mkdir(parents=True, exist_ok=True)
    data = artifact if artifact is not None else ECHO_ARTIFACT.read_bytes()
    entry = ext_dir / "bin" / ("harness-echo" if eid == "pkg-echo" else "entry")
    entry.write_bytes(data)
    row = {
        "id": eid,
        "version": version,
        "api_version": 1,
        "entry_point": "bin/" + entry.name,
        "capabilities": [capability],
        "permissions": [],
        "dependencies": dependencies or [],
        "sha256": sha(data),
        "config_schema": {"type": "object", "properties": {}},
    }
    manifest = ext_dir / "manifest.json"
    manifest.write_bytes(json.dumps(row, separators=(",", ":")).encode())
    return {
        "id": eid,
        "version": version,
        "manifest": f"extensions/{eid}/manifest.json",
        "manifest_sha256": sha(manifest),
        "artifact": f"extensions/{eid}/bin/{entry.name}",
        "sha256": sha(data),
        "project": False,
    }


DEFAULT_SCHEMA = {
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


def make_package(
    source,
    pid="demo",
    version="1.0.0",
    *,
    prompt_body=None,
    skill_body=None,
    skill_asset=False,
    extension=True,
    bad_extension=False,
    dependency=None,
    config_schema=DEFAULT_SCHEMA,
    provider=True,
    model=True,
    theme=True,
    prompt_invalid=False,
    theme_invalid=False,
    provider_secret=False,
    skill_name=None,
    extra_resource=None,
):
    if source.exists():
        shutil.rmtree(source)
    source.mkdir(parents=True)
    resources = []

    def add(kind, rid, *files):
        resources.append({"kind": kind, "id": rid, "files": list(files)})

    if skill_body is not None:
        files = [package_file(source, "skills/alpha/SKILL.md", skill_body.encode())]
        if skill_asset:
            files.append(package_file(source, "skills/alpha/references/guide.md", b"Bundled reference asset\n"))
        add("skill", "alpha", *files)
    if prompt_body is not None:
        add("prompt", "note", package_file(source, "prompts/note.md", prompt_body.encode()))
    if theme:
        body = b"{bad json" if theme_invalid else THEME_FIXTURE.read_bytes()
        add("theme", "pkg-theme", package_file(source, "themes/pkg-theme.json", body))
    if provider:
        payload = {"providers": {"acme": {"baseUrl": "http://127.0.0.1:9/v1", "api": "openai-completions", "models": [{"id": "m1"}]}}}
        if provider_secret:
            payload["providers"]["acme"]["apiKey"] = "sk-not-allowed"
        body = json.dumps(payload, separators=(",", ":")).encode()
        add("provider", "acme", package_file(source, "providers/acme.json", body))
    if model:
        body = json.dumps({"models": [{"provider": "acme", "id": "m1"}]}, separators=(",", ":")).encode()
        add("model", "acme", package_file(source, "models/acme.json", body))
    if extra_resource is not None:
        resources.append(extra_resource)
    extensions = []
    if extension:
        extensions.append(write_extension(source, "pkg-echo", "1.0.0"))
    if bad_extension:
        extensions.append(write_extension(source, "bad-ext", "1.0.0", dependencies=["missing@1.0.0"], artifact=b"bad entry bytes\n"))
    manifest = {
        "format_version": 1,
        "id": pid,
        "version": version,
        "api_version": 1,
        "description": f"{pid} {version}",
        "dependencies": [dependency] if dependency else [],
        "extensions": extensions,
        "resources": resources,
    }
    if config_schema is not None:
        manifest["config_schema"] = config_schema
    (source / "harness-package.json").write_text(json.dumps(manifest, separators=(",", ":")))
    return manifest


def write_reference_source(source, *, name, version, harness=None, extra=None, files=None, description="Reference fixture"):
    if source.exists():
        shutil.rmtree(source)
    source.mkdir(parents=True)
    for rel, data in (files or {}).items():
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
    package = {
        "name": name,
        "version": version,
        "description": description,
        "harness": harness if harness is not None else {
            "skills": ["./resources/skills"],
            "prompts": ["./resources/prompts/*.md"],
            "themes": ["./resources/themes/*.json"],
        },
    }
    if extra:
        package.update(extra)
    (source / "package.json").write_text(json.dumps(package, separators=(",", ":")))
    return source


def snapshot_files(root):
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[path.relative_to(root).as_posix()] = path.read_bytes()
    return out


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=20)
    if result.returncode != 0:
        raise AssertionError(f"git {args}: {result.stderr}")
    return result.stdout.strip()


def init_repo(repo, message):
    for args in (("init", "-q"), ("add", "."),
                 ("-c", "user.email=a@b.invalid", "-c", "user.name=Fixture", "commit", "-qm", message)):
        git(repo, *args)


def write_catalog(path, rows):
    path.write_text(json.dumps({"format_version": 1, "packages": rows}, separators=(",", ":")))
    return path


class StaticHttpServer:
    def __init__(self, root):
        directory = str(root)

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=directory, **kwargs)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def port(self):
        return self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class RegistryHttpServer:
    def __init__(self, routes):
        self.routes = routes
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                path = urllib.parse.unquote(self.path.split("?", 1)[0]).lstrip("/")
                owner.requests.append(path)
                entry = owner.routes.get(path)
                if entry is None:
                    body = b"not found"
                    self.send_response(404)
                else:
                    status, content_type, body = entry
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def tar_bytes(entries):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name, payload in entries.items():
            if callable(payload):
                info = payload()
                archive.addfile(info)
            else:
                data, mode = payload if isinstance(payload, tuple) else (payload, 0o644)
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = mode
                info.mtime = 0
                archive.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def npm_archive(files):
    entries = {}

    def dir_info(name):
        info = tarfile.TarInfo(name)
        info.type = tarfile.DIRTYPE
        info.mode = 0o755
        info.mtime = 0
        return info

    entries["package/"] = lambda: dir_info("package/")
    directories = set()
    for rel in files:
        parts = rel.split("/")
        for index in range(1, len(parts)):
            directories.add("/".join(parts[:index]))
    for directory in sorted(directories):
        entries[f"package/{directory}/"] = lambda directory=directory: dir_info(f"package/{directory}/")
    for rel, data in files.items():
        entries[f"package/{rel}"] = data
    return tar_bytes(entries)


def make_registry():
    routes = {}
    server = RegistryHttpServer(routes)

    def publish(name, version, archive, integrity=None, *, tag="latest", omit_integrity=False, tamper_integrity=False):
        digest = hashlib.sha512(archive).digest()
        sri = integrity if integrity is not None else "sha512-" + base64.b64encode(digest).decode()
        if tamper_integrity:
            sri = "sha512-" + base64.b64encode(hashlib.sha512(archive + b"x").digest()).decode()
        if omit_integrity:
            sri = ""
        tarball_path = f"tarballs/{name.replace('@', '').replace('/', '-')}-{version}.tgz"
        server.routes[f"tarballs/{tarball_path.split('/', 1)[1]}"] = (200, "application/octet-stream", archive)
        metadata = {
            "name": name,
            "dist-tags": {tag: version},
            "versions": {
                version: {
                    "name": name,
                    "version": version,
                    "dist": {
                        "tarball": f"{server.url}/{tarball_path}",
                        **({"integrity": sri} if sri else {}),
                    },
                }
            },
        }
        server.routes[name] = (200, "application/json", json.dumps(metadata, separators=(",", ":")).encode())

    return server, publish


def npm_case(label, registry):
    case = Case(label)
    case.env["HARNESS_PACKAGE_NPM_REGISTRY_URL"] = registry.url
    return case


try:
    # ---- local install, bundled content, extension, config, idempotence ---
    case = Case("local")
    empty = json.loads(case.run("package", "list", "--json").stdout)
    check("fresh package list is empty", empty == {"format_version": 1, "packages": []}, empty)
    direct_empty = json.loads(case.manager("package", "list", "--json").stdout)
    check("direct manager list agrees with core route", direct_empty == empty, direct_empty)

    source = case.root / "demo source"
    make_package(
        source,
        "demo",
        "1.0.0",
        prompt_body="---\ndescription: Package note\nargument-hint: \"[focus]\"\n---\nPACKAGE_NOTE_BODY $1\n",
        skill_body="---\nname: alpha\ndescription: Alpha package skill\n---\nALPHA_BODY_MARKER\n",
        skill_asset=True,
    )
    installed = json.loads(case.run("package", "install", str(source), "--json").stdout)
    row = installed["packages"][0]
    check(
        "local install records exact pins and scope",
        row["id"] == "demo" and row["version"] == "1.0.0" and row["source_kind"] == "local"
        and row["scope"] == "user" and row["workspace"] == "" and row["trusted"] is True
        and len(row["manifest_sha256"]) == 64 and len(row["tree_sha256"]) == 64
        and row["extensions"][0]["id"] == "pkg-echo" and row["extensions"][0]["preexisting"] is False
        and len(row["resources"]) == 6,
        row,
    )
    package_dir = case.config / "harness/packages/demo"
    manifest_copy = package_dir / "harness-package.json"
    lock_path = case.config / "harness/packages/lock.json"
    check(
        "package store files are private and immutable-mode copies",
        stat.S_IMODE(lock_path.stat().st_mode) == 0o600
        and stat.S_IMODE((case.config / "harness/packages").stat().st_mode) == 0o700
        and stat.S_IMODE(package_dir.stat().st_mode) == 0o700
        and stat.S_IMODE(manifest_copy.stat().st_mode) == 0o600
        and sha(manifest_copy) == row["manifest_sha256"]
        and all(stat.S_IMODE((package_dir / item["target"]).stat().st_mode) == 0o600 for item in row["resources"]),
        [(item["target"], oct(stat.S_IMODE((package_dir / item["target"]).stat().st_mode))) for item in row["resources"]],
    )
    check(
        "bundled resources are materialized with exact bytes",
        (package_dir / "skills/alpha/SKILL.md").read_text() == "---\nname: alpha\ndescription: Alpha package skill\n---\nALPHA_BODY_MARKER\n"
        and (package_dir / "skills/alpha/references/guide.md").read_bytes() == b"Bundled reference asset\n"
        and (package_dir / "prompts/note.md").read_text().endswith("PACKAGE_NOTE_BODY $1\n")
        and (package_dir / "themes/pkg-theme.json").read_bytes() == THEME_FIXTURE.read_bytes()
        and json.loads((package_dir / "providers/acme.json").read_text())["providers"]["acme"]["api"] == "openai-completions",
    )
    ext_row = case.extension_row("pkg-echo")
    installed_entry = case.config / "harness/extensions/pkg-echo/1.0.0/bin/harness-echo"
    check(
        "bundled extension reuses immutable extension lock",
        ext_row is not None and ext_row["enabled"] is True and ext_row["trusted"] is True
        and installed_entry.read_bytes() == ECHO_ARTIFACT.read_bytes()
        and stat.S_IMODE(installed_entry.stat().st_mode) == 0o700,
        ext_row,
    )
    echoed = json.loads(case.run("extension", "call", "pkg-echo", "echo", "echo", "package hello", "--json").stdout)
    check("bundled extension is callable", echoed["ok"] is True and echoed["payload"] == "package hello", echoed)

    snapshot = decode_frame(case.manager("content", "runtime", "--workspace", case.workspace, "--frames").stdout)
    skill_index = "\n".join(body for kind, body in snapshot if kind == 7)
    check(
        "bundled skill is advertised lazily to runtime content",
        "Alpha package skill" in skill_index and "ALPHA_BODY_MARKER" not in skill_index
        and str(package_dir / "skills/alpha/SKILL.md") in skill_index,
        skill_index,
    )
    fetched = decode_frame(case.manager("content", "runtime", "--workspace", case.workspace, "--skill", "alpha", "--frames").stdout)
    check("bundled skill body loads on demand", "ALPHA_BODY_MARKER" in "".join(body for _, body in fetched), fetched)
    commands = case.manager("content", "commands", "--workspace", case.workspace, "--rows").stdout.decode()
    check("bundled prompt is listed as a command", json.loads(commands.splitlines()[0])["id"] == "note", commands)
    expanded = decode_frame(case.manager("content", "runtime", "--workspace", case.workspace, "--prompt", "note", "--frames").stdout)
    check("bundled prompt expands", "PACKAGE_NOTE_BODY" in "".join(body for _, body in expanded), expanded)

    schema = case.manager("package", "config", "demo", "--schema").stdout.decode()
    check("package config schema renders", "base_url string 1..128 required" in schema and "mode enum: a|b" in schema, schema)
    unset = case.manager("package", "config", "demo").stdout.decode()
    check("package config starts unset", "base_url=(unset)" in unset and "mode=(unset)" in unset, unset)
    case.run("package", "config", "demo", "base_url=http://127.0.0.1:9", "timeout_ms=50", "mode=b", "enabled=true")
    config_path = case.config / "harness/package-config/demo.json"
    cfg = json.loads(case.manager("package", "config", "demo", "--json").stdout)
    check(
        "package config saves private values and reports fields",
        cfg["values"] == {"base_url": "http://127.0.0.1:9", "timeout_ms": 50, "mode": "b", "enabled": True}
        and cfg["fields"][0]["required"] is True
        and stat.S_IMODE(config_path.stat().st_mode) == 0o600
        and stat.S_IMODE(config_path.parent.stat().st_mode) == 0o700,
        cfg,
    )
    rejected = case.run("package", "config", "demo", "timeout_ms=999999", code=2)
    check("package config rejects out-of-range values", b"rejected" in rejected.stderr or b"above maximum" in rejected.stderr, rejected.stderr)
    case.run("package", "config", "demo", "--reset")
    check("package config reset removes stored values", not config_path.exists())
    case.run("package", "config", "demo", "base_url=http://127.0.0.1:9")
    check("package config requires required keys when saving", config_path.exists() and json.loads(config_path.read_text())["base_url"] == "http://127.0.0.1:9")

    before = (lock_path.stat().st_ino, lock_path.read_bytes())
    again = json.loads(case.run("package", "install", str(source), "--json").stdout)
    check("identical reinstall is an idempotent no-op", again == installed and before == (lock_path.stat().st_ino, lock_path.read_bytes()))
    listed = json.loads(case.run("package", "list", "--json").stdout)
    plain = case.run("package", "list").stdout.decode()
    check("package list reports installed rows", listed == again and "demo@1.0.0 scope=user" in plain and "extensions=1" in plain, plain)

    # ---- update, reconcile, rollback --------------------------------------
    v2 = case.root / "demo v2"
    make_package(
        v2,
        "demo",
        "2.0.0",
        prompt_body="---\ndescription: Package note v2\n---\nPACKAGE_NOTE_V2\n",
        skill_body="---\nname: alpha\ndescription: Alpha package skill v2\n---\nALPHA_V2_BODY\n",
        skill_asset=False,
    )
    updated = json.loads(case.manager("package", "update", "demo", str(v2), "--json").stdout)
    row2 = updated["packages"][0]
    check(
        "update replaces immutable payload and preserves config",
        row2["version"] == "2.0.0" and row2["tree_sha256"] != row["tree_sha256"]
        and (package_dir / "prompts/note.md").read_text().endswith("PACKAGE_NOTE_V2\n")
        and not (package_dir / "skills/alpha/references/guide.md").exists()
        and json.loads(config_path.read_text())["base_url"] == "http://127.0.0.1:9",
        row2,
    )
    stale_install = case.run("package", "install", str(source), "--json", code=1)
    check("install rejects a different installed version without update", b"use harness package update" in stale_install.stderr, stale_install.stderr)
    v3_bad = case.root / "demo v3 bad extension"
    make_package(
        v3_bad,
        "demo",
        "3.0.0",
        prompt_body="---\ndescription: Package note v3\n---\nPACKAGE_NOTE_V3\n",
        skill_body="---\nname: alpha\ndescription: Alpha package skill v3\n---\nALPHA_V3_BODY\n",
        bad_extension=True,
    )
    lock_before_failed_update = lock_path.read_bytes()
    failed_update = case.manager("package", "update", "demo", str(v3_bad), "--json", code=1)
    check(
        "failed update rolls back extension changes and keeps prior payload",
        b"extension dependency" in failed_update.stderr
        and case.lock() == json.loads(lock_before_failed_update)
        and row2["version"] == case.row("demo")["version"]
        and (package_dir / "prompts/note.md").read_text().endswith("PACKAGE_NOTE_V2\n")
        and case.extension_row("bad-ext") is None
        and case.extension_row("pkg-echo") is not None
        and not (case.config / "harness/package-staging/demo.stage").exists(),
        failed_update.stderr,
    )

    # ---- removal and uninstall alias --------------------------------------
    removed = json.loads(case.run("package", "remove", "demo", "--json").stdout)
    check(
        "remove clears lock, payload, extension, and config",
        removed["packages"] == [] and not package_dir.exists()
        and case.extension_row("pkg-echo") is None
        and not config_path.exists(),
    )
    case.run("package", "remove", "missing", "--json", code=1)
    make_package(source, "demo", "1.0.0", prompt_body="---\ndescription: note\n---\nBody\n")
    case.run("package", "install", str(source), "--json")
    uninstalled = json.loads(case.run("package", "uninstall", "demo", "--json").stdout)
    check("uninstall alias removes package", uninstalled["packages"] == [] and not (case.config / "harness/packages/demo").exists())

    # ---- dependencies and reverse-dependency conflicts --------------------
    dep_case = Case("dependencies")
    base_src = dep_case.root / "base"
    make_package(base_src, "base", "1.0.0", prompt_body="---\ndescription: base\n---\nBASE\n", extension=False)
    base_lock = json.loads(dep_case.run("package", "install", str(base_src), "--json").stdout)
    base_row = base_lock["packages"][0]
    dep_case.run("package", "remove", "base", "--json")
    dep = {"id": "base", "version": "1.0.0", "tree_sha256": base_row["tree_sha256"]}
    app_src = dep_case.root / "app"
    make_package(app_src, "app", "1.0.0", prompt_body="---\ndescription: app\n---\nAPP\n", extension=False, dependency=dep)
    missing_dep = dep_case.run("package", "install", str(app_src), "--json", code=1)
    check("missing exact dependency is rejected", b"dependency" in missing_dep.stderr and dep_case.row("app") is None, missing_dep.stderr)
    dep_case.run("package", "install", str(base_src), "--json")
    dep_case.run("package", "install", str(app_src), "--json")
    remove_blocked = dep_case.run("package", "remove", "base", "--json", code=1)
    check("reverse dependency blocks removal", b"depends on package" in remove_blocked.stderr and dep_case.row("base") is not None, remove_blocked.stderr)
    base_v2_src = dep_case.root / "base v2"
    make_package(base_v2_src, "base", "2.0.0", prompt_body="---\ndescription: base\n---\nBASE2\n", extension=False)
    update_blocked = dep_case.run("package", "update", "base", str(base_v2_src), "--json", code=1)
    check("reverse dependency blocks incompatible update", b"depends on package" in update_blocked.stderr and dep_case.row("base")["version"] == "1.0.0", update_blocked.stderr)
    dep_case.run("package", "remove", "app", "--json")
    dep_case.run("package", "remove", "base", "--json")

    # ---- project scope, trust, and cross-scope conflicts ------------------
    proj_case = Case("project")
    make_package(proj_case.root / "proj", "proj", "1.0.0",
                 prompt_body="---\ndescription: proj\n---\nPROJ\n",
                 skill_body="---\nname: alpha\ndescription: Project package skill\n---\nPROJECT_SKILL\n")
    no_trust = proj_case.run("package", "install", str(proj_case.root / "proj"), "--project", str(proj_case.workspace), "--json", code=2)
    check("project install requires --trust-project", b"usage" in no_trust.stderr.lower() or no_trust.returncode == 2)
    proj_case.run("package", "install", str(proj_case.root / "proj"), "--project", str(proj_case.workspace), "--trust-project", "--json")
    prow = proj_case.row("proj")
    trust = json.loads((proj_case.config / "harness/trust.json").read_text())
    check(
        "project install materializes under workspace and records trust",
        prow["scope"] == "project" and prow["workspace"] == str(proj_case.workspace.resolve())
        and (proj_case.workspace / ".harness/packages/proj/skills/alpha/SKILL.md").exists()
        and str(proj_case.workspace.resolve()) in trust["roots"],
        (prow, trust),
    )
    project_snapshot = decode_frame(proj_case.manager("content", "runtime", "--workspace", proj_case.workspace, "--frames").stdout)
    project_index = "\n".join(body for kind, body in project_snapshot if kind == 7)
    check("trusted project package skill is advertised", "Project package skill" in project_index, project_index)
    proj_case.run("package", "remove", "proj", "--json")
    check("project package removal deletes workspace payload", not (proj_case.workspace / ".harness/packages/proj").exists())
    user_src = proj_case.root / "user conflict"
    make_package(user_src, "both", "1.0.0", prompt_body="---\ndescription: x\n---\nX\n", extension=False)
    proj_case.run("package", "install", str(user_src), "--json")
    proj_conflict = proj_case.run("package", "install", str(user_src), "--project", str(proj_case.workspace), "--trust-project", "--json", code=1)
    check("one package id cannot span scopes", b"different scope" in proj_conflict.stderr, proj_conflict.stderr)

    # ---- git ref, commit, and repository validation ------------------------
    git_case = Case("git")
    repo = git_case.root / "package repo"
    make_package(repo, "gitpkg", "1.0.0", prompt_body="---\ndescription: git\n---\nGIT_BODY\n", extension=False)
    init_repo(repo, "initial")
    commit = git(repo, "rev-parse", "HEAD")
    git(repo, "tag", "v1")
    git_installed = json.loads(git_case.run("package", "install", f"git+file://{repo}@HEAD", "--json").stdout)
    grow = git_installed["packages"][0]
    check(
        "git install resolves a ref to a pinned commit",
        grow["source_kind"] == "git" and grow["git_commit"] == commit
        and (git_case.config / "harness/packages/gitpkg/prompts/note.md").read_text().endswith("GIT_BODY\n"),
        grow,
    )
    git_case.run("package", "remove", "gitpkg", "--json")
    commit_installed = json.loads(git_case.run("package", "install", f"git+file://{repo}@{commit}", "--json").stdout)
    check("git install accepts an exact commit", commit_installed["packages"][0]["git_commit"] == commit)
    bad_ref = git_case.run("package", "install", f"git+file://{repo}@does-not-exist", "--json", code=1)
    check("invalid git ref fails closed", git_case.row("gitpkg") is not None and b"git" in bad_ref.stderr, bad_ref.stderr)
    bad_scheme = git_case.run("package", "install", "git+ftp://example.invalid/repo@HEAD", "--json", code=1)
    check("unsupported git network scheme is denied", b"unsupported package source" in bad_scheme.stderr, bad_scheme.stderr)
    bad_credentials = git_case.run("package", "install", "git+https://user:secret@example.invalid/repo@HEAD", "--json", code=1)
    check("remote git credentials are rejected before fetch", b"invalid remote git" in bad_credentials.stderr and b"fetch" not in bad_credentials.stderr, bad_credentials.stderr)
    bad_http = git_case.run("package", "install", "git+http://example.invalid/repo@HEAD", "--json", code=1)
    check("plaintext remote git is loopback-only", b"loopback" in bad_http.stderr and b"fetch" not in bad_http.stderr, bad_http.stderr)
    bad_ssh_user = git_case.run("package", "install", "git+ssh://root@example.invalid/repo@HEAD", "--json", code=1)
    check("remote git ssh requires the git user", b"git@host" in bad_ssh_user.stderr and b"fetch" not in bad_ssh_user.stderr, bad_ssh_user.stderr)
    bad_ssh_path = git_case.run("package", "install", "git+ssh://git@example.invalid/../repo@HEAD", "--json", code=1)
    check("remote git ssh path traversal is rejected before fetch", b"invalid remote git package path" in bad_ssh_path.stderr and b"fetch" not in bad_ssh_path.stderr, bad_ssh_path.stderr)
    symlink_repo = git_case.root / "symlink repo"
    make_package(symlink_repo, "symlinkpkg", "1.0.0", prompt_body="---\ndescription: sym\n---\nSYM\n", extension=False)
    (symlink_repo / "prompts/extra.md").symlink_to("note.md")
    init_repo(symlink_repo, "symlink")
    rejected_git = git_case.run("package", "install", f"git+file://{symlink_repo}@HEAD", "--json", code=1)
    check("git source rejects symlink entries", git_case.row("symlinkpkg") is None and b"symlink" in rejected_git.stderr, rejected_git.stderr)

    # ---- remote git over loopback dumb HTTP --------------------------------
    remote_case = Case("git remote")
    http_root = remote_case.root / "git http root"
    http_root.mkdir()
    work = remote_case.root / "remote work"
    make_package(work, "remotepkg", "1.0.0", prompt_body="---\ndescription: remote\n---\nREMOTE_GIT_BODY\n", extension=False)
    init_repo(work, "remote initial")
    remote_commit = git(work, "rev-parse", "HEAD")
    git(work, "tag", "v1")
    bare = http_root / "repo.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(bare)], check=True, capture_output=True, timeout=20)
    git(bare, "update-server-info")
    bad_work = remote_case.root / "remote symlink work"
    make_package(bad_work, "badremotepkg", "1.0.0", prompt_body="---\ndescription: bad\n---\nBAD\n", extension=False)
    (bad_work / "prompts/extra.md").symlink_to("note.md")
    init_repo(bad_work, "remote symlink")
    bad_bare = http_root / "bad.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(bad_work), str(bad_bare)], check=True, capture_output=True, timeout=20)
    git(bad_bare, "update-server-info")
    git_server = StaticHttpServer(http_root)
    try:
        base_url = f"http://127.0.0.1:{git_server.port}"
        git_remote = json.loads(remote_case.run("package", "install", f"git+http://127.0.0.1:{git_server.port}/repo.git@HEAD", "--json").stdout)["packages"][0]
        check(
            "remote git install resolves HEAD to a pinned commit",
            git_remote["source_kind"] == "git" and git_remote["git_commit"] == remote_commit
            and git_remote["source_origin"] == f"{base_url}/repo.git"
            and (remote_case.config / "harness/packages/remotepkg/prompts/note.md").read_text().endswith("REMOTE_GIT_BODY\n"),
            git_remote,
        )
        remote_case.run("package", "remove", "remotepkg", "--json")
        tag_remote = json.loads(remote_case.run("package", "install", f"git+http://127.0.0.1:{git_server.port}/repo.git@v1", "--json").stdout)["packages"][0]
        check("remote git tag resolves to the same pinned commit", tag_remote["git_commit"] == remote_commit, tag_remote)
        remote_case.run("package", "remove", "remotepkg", "--json")
        commit_remote = json.loads(remote_case.run("package", "install", f"git+http://127.0.0.1:{git_server.port}/repo.git@{remote_commit}", "--json").stdout)["packages"][0]
        check("remote git commit resolves from the remote", commit_remote["git_commit"] == remote_commit, commit_remote)
        remote_case.run("package", "remove", "remotepkg", "--json")
        bad_remote_ref = remote_case.run("package", "install", f"git+http://127.0.0.1:{git_server.port}/repo.git@missing-ref", "--json", code=1)
        check("remote git invalid ref fails closed", b"git" in bad_remote_ref.stderr and remote_case.row("remotepkg") is None, bad_remote_ref.stderr)
        bad_remote_symlink = remote_case.run("package", "install", f"git+http://127.0.0.1:{git_server.port}/bad.git@HEAD", "--json", code=1)
        check("remote git rejects symlink entries", b"symlink" in bad_remote_symlink.stderr and remote_case.row("badremotepkg") is None, bad_remote_symlink.stderr)
        check("remote git staging is cleaned up", not any(p.name.startswith(("git-", "npm-")) for p in (remote_case.config / "harness/package-staging").glob("*")) if (remote_case.config / "harness/package-staging").exists() else True)
    finally:
        git_server.close()

    # ---- reference package manifest import adapter -------------------------
    ref_case = Case("reference import")
    ref_source = write_reference_source(
        ref_case.root / "reference source",
        name="@acme/reference-kit",
        version="2.1.0",
        harness={
            "skills": ["./resources/skills"],
            "prompts": ["./resources/prompts/*.md", "!./resources/prompts/skip.md"],
            "themes": ["./resources/themes/*.json"],
        },
        files={
            "resources/skills/review/SKILL.md": "---\nname: review\ndescription: Reference review skill\n---\nREF_SKILL_BODY\n",
            "resources/skills/review/references/check.md": "REF_SKILL_ASSET\n",
            "resources/prompts/review-note.md": "---\ndescription: Reference note\nargument-hint: \"[focus]\"\n---\nREF_PROMPT_BODY $1\n",
            "resources/prompts/skip.md": "---\ndescription: skip\n---\nSKIP_BODY\n",
            "resources/themes/ref-theme.json": THEME_FIXTURE.read_bytes(),
        },
    )
    ref_installed = json.loads(ref_case.run("package", "install", str(ref_source), "--json").stdout)
    ref_row = ref_installed["packages"][0]
    ref_dir = ref_case.config / "harness/packages/acme.reference-kit"
    ref_manifest = json.loads((ref_dir / "harness-package.json").read_text())
    check(
        "reference manifest import maps resources and hashes without executing",
        ref_row["id"] == "acme.reference-kit" and ref_row["version"] == "2.1.0"
        and ref_row["source_kind"] == "local" and len(ref_row["resources"]) == 4
        and ref_manifest["format_version"] == 1 and len(ref_manifest["resources"]) == 3
        and (ref_dir / "skills/review/SKILL.md").read_text().endswith("REF_SKILL_BODY\n")
        and (ref_dir / "skills/review/references/check.md").read_text() == "REF_SKILL_ASSET\n"
        and (ref_dir / "prompts/review-note.md").read_text().endswith("REF_PROMPT_BODY $1\n")
        and not (ref_dir / "prompts/skip.md").exists()
        and (ref_dir / "themes/ref-theme.json").read_bytes() == THEME_FIXTURE.read_bytes()
        and not (ref_dir / "package.json").exists(),
        ref_row,
    )
    before_ref = ref_case.lock()
    ref_again = json.loads(ref_case.run("package", "install", str(ref_source), "--json").stdout)
    check("reference manifest reinstall is an idempotent no-op", ref_again == ref_installed and ref_case.lock() == before_ref)
    ref_snapshot = decode_frame(ref_case.manager("content", "runtime", "--workspace", ref_case.workspace, "--frames").stdout)
    ref_index = "\n".join(body for kind, body in ref_snapshot if kind == 7)
    check("imported reference skill is advertised to runtime content", "Reference review skill" in ref_index and "REF_SKILL_BODY" not in ref_index, ref_index)
    ref_commands = ref_case.manager("content", "commands", "--workspace", ref_case.workspace, "--rows").stdout.decode()
    check("imported reference prompt is listed as a command", "review-note" in ref_commands, ref_commands)
    ref_case.run("package", "remove", "acme.reference-kit", "--json")
    ref_file_install = json.loads(ref_case.run("package", "install", str(ref_source / "package.json"), "--json").stdout)["packages"][0]
    check("direct package.json path is imported as a reference manifest", ref_file_install["id"] == "acme.reference-kit")
    ref_git_case = Case("reference git")
    ref_git_repo = write_reference_source(
        ref_git_case.root / "reference git repo",
        name="acme.reference-git",
        version="1.0.0",
        harness={"skills": ["./resources/skills"], "prompts": ["./resources/prompts/*.md"]},
        files={
            "resources/skills/git-review/SKILL.md": "---\nname: git-review\ndescription: Git reference skill\n---\nGIT_REF_SKILL\n",
            "resources/prompts/git-note.md": "---\ndescription: Git note\n---\nGIT_REF_PROMPT\n",
        },
    )
    init_repo(ref_git_repo, "reference manifest")
    ref_git_commit = git(ref_git_repo, "rev-parse", "HEAD")
    ref_git_row = json.loads(ref_git_case.run("package", "install", f"git+file://{ref_git_repo}@HEAD", "--json").stdout)["packages"][0]
    ref_git_dir = ref_git_case.config / "harness/packages/acme.reference-git"
    check(
        "git package with a reference manifest imports without executing",
        ref_git_row["id"] == "acme.reference-git" and ref_git_row["source_kind"] == "git"
        and ref_git_row["git_commit"] == ref_git_commit
        and (ref_git_dir / "skills/git-review/SKILL.md").read_text().endswith("GIT_REF_SKILL\n")
        and (ref_git_dir / "prompts/git-note.md").read_text().endswith("GIT_REF_PROMPT\n"),
        ref_git_row,
    )

    ref_ext = write_reference_source(
        ref_case.root / "reference extensions",
        name="acme.reference-ext",
        version="1.0.0",
        harness={"extensions": ["./src/extension.ts"]},
        files={"src/extension.ts": "export default function () {}\n"},
    )
    ref_ext_res = ref_case.run("package", "install", str(ref_ext), "--json", code=1)
    check("reference extension resources fail closed without execution", b"extension resources cannot be imported" in ref_ext_res.stderr and ref_case.row("acme.reference-ext") is None, ref_ext_res.stderr)
    ref_script = write_reference_source(
        ref_case.root / "reference scripts",
        name="acme.reference-script",
        version="1.0.0",
        harness={"prompts": ["./resources/prompts/*.md"]},
        extra={"scripts": {"postinstall": "touch /tmp/should-not-run"}},
        files={"resources/prompts/p.md": "---\ndescription: p\n---\nP\n"},
    )
    ref_script_res = ref_case.run("package", "install", str(ref_script), "--json", code=1)
    check("reference package lifecycle scripts are rejected", b"unknown package key scripts" in ref_script_res.stderr, ref_script_res.stderr)
    ref_dep = write_reference_source(
        ref_case.root / "reference deps",
        name="acme.reference-dep",
        version="1.0.0",
        harness={"prompts": ["./resources/prompts/*.md"]},
        extra={"dependencies": {"left-pad": "1.0.0"}},
        files={"resources/prompts/p.md": "---\ndescription: p\n---\nP\n"},
    )
    ref_dep_res = ref_case.run("package", "install", str(ref_dep), "--json", code=1)
    check("reference package runtime dependencies are rejected", b"unknown package key dependencies" in ref_dep_res.stderr, ref_dep_res.stderr)
    ref_glob = write_reference_source(
        ref_case.root / "reference unmatched",
        name="acme.reference-glob",
        version="1.0.0",
        harness={"prompts": ["./resources/prompts/missing/*.md"]},
        files={"resources/prompts/p.md": "---\ndescription: p\n---\nP\n"},
    )
    ref_glob_res = ref_case.run("package", "install", str(ref_glob), "--json", code=1)
    check("reference manifest unmatched glob fails closed", b"matched no files" in ref_glob_res.stderr, ref_glob_res.stderr)
    ref_escape = write_reference_source(
        ref_case.root / "reference escape",
        name="acme.reference-escape",
        version="1.0.0",
        harness={"prompts": ["../outside.md"]},
        files={"resources/prompts/p.md": "---\ndescription: p\n---\nP\n"},
    )
    ref_escape_res = ref_case.run("package", "install", str(ref_escape), "--json", code=1)
    check("reference manifest traversal pattern is rejected", b"pattern is invalid" in ref_escape_res.stderr, ref_escape_res.stderr)
    ref_link = write_reference_source(
        ref_case.root / "reference link",
        name="acme.reference-link",
        version="1.0.0",
        files={
            "resources/skills/review/SKILL.md": "---\nname: review\ndescription: symlink check\n---\nBODY\n",
            "resources/skills/review/references/check.md": "CHECK\n",
        },
    )
    (ref_link / "resources/skills/review/references/link.md").symlink_to("check.md")
    ref_link_res = ref_case.run("package", "install", str(ref_link), "--json", code=1)
    check("reference manifest symlink in package tree is rejected", b"symlink" in ref_link_res.stderr, ref_link_res.stderr)
    ref_missing = ref_case.root / "reference missing mapping"
    ref_missing.mkdir()
    (ref_missing / "package.json").write_text(json.dumps({"name": "acme.reference-missing", "version": "1.0.0"}, separators=(",", ":")))
    ref_missing_res = ref_case.run("package", "install", str(ref_missing), "--json", code=1)
    check("reference package manifest requires neutral resources mapping", b"harness resources mapping" in ref_missing_res.stderr, ref_missing_res.stderr)
    ref_duplicate = write_reference_source(
        ref_case.root / "reference duplicate",
        name="acme.reference-duplicate",
        version="1.0.0",
        files={"resources/prompts/p.md": "---\ndescription: p\n---\nP\n"},
    )
    duplicate_time = ref_duplicate / "package.json"
    duplicate_time.write_text(duplicate_time.read_text().replace('"version":"1.0.0"', '"version":"1.0.0","version":"1.0.0"', 1))
    ref_duplicate_res = ref_case.run("package", "install", str(ref_duplicate), "--json", code=1)
    check("reference package manifest duplicate keys fail closed", b"duplicate package key" in ref_duplicate_res.stderr, ref_duplicate_res.stderr)

    # ---- npm registry sources over a loopback HTTP fixture -----------------
    registry, publish = make_registry()
    try:
        npm_src = ROOT / "npm fixture source"
        make_package(
            npm_src, "fixture-pack", "1.0.0",
            prompt_body="---\ndescription: npm prompt\n---\nNPM_PROMPT_BODY\n",
            skill_body="---\nname: alpha\ndescription: npm skill\n---\nNPM_SKILL_BODY\n",
            extension=False, provider=False, model=False, config_schema=None,
        )
        (npm_src / "package.json").write_text(json.dumps({"name": "fixture-pack", "version": "1.0.0", "description": "npm fixture"}, separators=(",", ":")))
        npm_archive_bytes = npm_archive(snapshot_files(npm_src))
        publish("fixture-pack", "1.0.0", npm_archive_bytes)

        ref_tools_source = write_reference_source(
            ROOT / "registry ref tools",
            name="@example/ref-tools",
            version="2.1.0",
            files={
                "resources/skills/review/SKILL.md": "---\nname: review\ndescription: Registry reference skill\n---\nREG_SKILL_BODY\n",
                "resources/prompts/registry-note.md": "---\ndescription: Registry note\n---\nREG_PROMPT_BODY\n",
                "resources/themes/registry-theme.json": THEME_FIXTURE.read_bytes(),
            },
        )
        ref_tools_archive = npm_archive(snapshot_files(ref_tools_source))
        ref_tools_sha256 = "sha256-" + base64.b64encode(hashlib.sha256(ref_tools_archive).digest()).decode()
        publish("@example/ref-tools", "2.1.0", ref_tools_archive, integrity=ref_tools_sha256)

        npm_ext_files = {
            "package.json": json.dumps({"name": "ext-bad", "version": "1.0.0", "harness": {"extensions": ["./src/extension.ts"]}}, separators=(",", ":")).encode(),
            "src/extension.ts": b"export default function () {}\n",
        }
        publish("ext-bad", "1.0.0", npm_archive(npm_ext_files))
        npm_script_files = {
            "package.json": json.dumps({"name": "script-bad", "version": "1.0.0", "scripts": {"postinstall": "touch /tmp/no"}, "harness": {"prompts": ["./p.md"]}}, separators=(",", ":")).encode(),
            "p.md": b"---\ndescription: p\n---\nP\n",
        }
        publish("script-bad", "1.0.0", npm_archive(npm_script_files))
        npm_traversal_bytes = tar_bytes({
            "package/package.json": json.dumps({"name": "traversal-bad", "version": "1.0.0", "harness": {"prompts": ["./p.md"]}}, separators=(",", ":")).encode(),
            "package/p.md": b"---\ndescription: p\n---\nP\n",
            "package/../escape.txt": b"ESCAPED\n",
        })
        publish("traversal-bad", "1.0.0", npm_traversal_bytes)
        outside_package_bytes = tar_bytes({
            "outside.txt": b"OUTSIDE\n",
            "package/package.json": json.dumps({"name": "outside-bad", "version": "1.0.0", "harness": {"prompts": ["./p.md"]}}, separators=(",", ":")).encode(),
            "package/p.md": b"---\ndescription: p\n---\nP\n",
        })
        publish("outside-bad", "1.0.0", outside_package_bytes)

        def symlink_entry():
            info = tarfile.TarInfo("package/link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            info.mtime = 0
            return info

        npm_symlink_bytes = tar_bytes({
            "package/package.json": json.dumps({"name": "symlink-bad", "version": "1.0.0", "harness": {"prompts": ["./p.md"]}}, separators=(",", ":")).encode(),
            "package/p.md": b"---\ndescription: p\n---\nP\n",
            "package/link": symlink_entry,
        })
        publish("symlink-bad", "1.0.0", npm_symlink_bytes)
        publish("tamper-bad", "1.0.0", npm_archive({
            "package.json": json.dumps({"name": "tamper-bad", "version": "1.0.0", "harness": {"prompts": ["./p.md"]}}, separators=(",", ":")).encode(),
            "p.md": b"---\ndescription: p\n---\nP\n",
        }), tamper_integrity=True)
        publish("integrity-missing", "1.0.0", npm_archive({
            "package.json": json.dumps({"name": "integrity-missing", "version": "1.0.0", "harness": {"prompts": ["./p.md"]}}, separators=(",", ":")).encode(),
            "p.md": b"---\ndescription: p\n---\nP\n",
        }), omit_integrity=True)

        npm_install_case = npm_case("npm install", registry)
        npm_installed = json.loads(npm_install_case.run("package", "install", "npm:fixture-pack@1.0.0", "--json").stdout)
        npm_row = npm_installed["packages"][0]
        npm_dir = npm_install_case.config / "harness/packages/fixture-pack"
        check(
            "npm install verifies SHA-512 integrity and records source pins",
            npm_row["source_kind"] == "npm" and npm_row["git_commit"] == ""
            and npm_row["source_origin"] == f"{registry.url}/tarballs/fixture-pack-1.0.0.tgz"
            and npm_row["source_integrity"] == "sha512:" + hashlib.sha512(npm_archive_bytes).hexdigest()
            and (npm_dir / "prompts/note.md").read_text().endswith("NPM_PROMPT_BODY\n")
            and (npm_dir / "skills/alpha/SKILL.md").read_text().endswith("NPM_SKILL_BODY\n"),
            npm_row,
        )
        npm_latest = json.loads(npm_case("npm latest", registry).run("package", "install", "npm:fixture-pack", "--json").stdout)["packages"][0]
        check("npm source resolves the latest dist-tag when version is omitted", npm_latest["version"] == "1.0.0" and npm_latest["id"] == "fixture-pack", npm_latest)
        scoped_case = npm_case("npm scoped", registry)
        scoped = json.loads(scoped_case.run("package", "install", "npm:@example/ref-tools@2.1.0", "--json").stdout)["packages"][0]
        scoped_dir = scoped_case.config / "harness/packages/example.ref-tools"
        check(
            "scoped npm package verifies SHA-256 integrity and imports its reference manifest",
            scoped["id"] == "example.ref-tools" and scoped["version"] == "2.1.0"
            and scoped["source_kind"] == "npm" and scoped["source_integrity"] == "sha256:" + hashlib.sha256(ref_tools_archive).hexdigest()
            and scoped["source_origin"] == f"{registry.url}/tarballs/example-ref-tools-2.1.0.tgz"
            and (scoped_dir / "skills/review/SKILL.md").read_text().endswith("REG_SKILL_BODY\n")
            and (scoped_dir / "prompts/registry-note.md").read_text().endswith("REG_PROMPT_BODY\n")
            and (scoped_dir / "themes/registry-theme.json").read_bytes() == THEME_FIXTURE.read_bytes(),
            scoped,
        )
        scoped_latest = json.loads(npm_case("npm scoped latest", registry).run("package", "install", "npm:@example/ref-tools", "--json").stdout)["packages"][0]
        check("scoped npm source resolves latest without explicit version", scoped_latest["version"] == "2.1.0", scoped_latest)

        npm_v2_src = ROOT / "npm fixture source v2"
        make_package(
            npm_v2_src, "fixture-pack", "1.1.0",
            prompt_body="---\ndescription: npm prompt v2\n---\nNPM_PROMPT_V2\n",
            skill_body="---\nname: alpha\ndescription: npm skill\n---\nNPM_SKILL_BODY\n",
            extension=False, provider=False, model=False, config_schema=None,
        )
        (npm_v2_src / "package.json").write_text(json.dumps({"name": "fixture-pack", "version": "1.1.0"}, separators=(",", ":")))
        npm_v2_archive = npm_archive(snapshot_files(npm_v2_src))
        publish("fixture-pack", "1.1.0", npm_v2_archive)
        npm_updated = json.loads(npm_install_case.run("package", "update", "fixture-pack", "npm:fixture-pack@1.1.0", "--json").stdout)["packages"][0]
        check(
            "npm update replaces the package with a new pinned tarball",
            npm_updated["id"] == "fixture-pack" and npm_updated["version"] == "1.1.0"
            and npm_updated["source_kind"] == "npm"
            and npm_updated["source_integrity"] == "sha512:" + hashlib.sha512(npm_v2_archive).hexdigest()
            and npm_updated["source_origin"] == f"{registry.url}/tarballs/fixture-pack-1.1.0.tgz"
            and (npm_dir / "prompts/note.md").read_text().endswith("NPM_PROMPT_V2\n"),
            npm_updated,
        )

        bad_npm = npm_case("npm bad", registry)
        for label, spec, needle in [
            ("npm package with reference extensions fails closed", "npm:ext-bad@1.0.0", b"extension resources cannot be imported"),
            ("npm package lifecycle scripts fail closed", "npm:script-bad@1.0.0", b"unknown package key scripts"),
            ("npm archive path traversal is rejected before extraction", "npm:traversal-bad@1.0.0", b"unsafe path"),
            ("npm archive entries outside package root are rejected", "npm:outside-bad@1.0.0", b"package directory"),
            ("npm archive symlink entry is rejected", "npm:symlink-bad@1.0.0", b"symlink"),
            ("npm tarball integrity mismatch fails closed", "npm:tamper-bad@1.0.0", b"integrity mismatch"),
            ("npm metadata without supported integrity fails closed", "npm:integrity-missing@1.0.0", b"integrity"),
            ("npm missing version fails closed", "npm:fixture-pack@9.9.9", b"version or tag was not found"),
            ("npm HTTP 404 metadata fails closed", "npm:missing-pack@1.0.0", b"download failed"),
        ]:
            res = bad_npm.run("package", "install", spec, "--json", code=1)
            check(label, needle in res.stderr and bad_npm.row(spec.split(":")[1].split("@")[0].lstrip("@").split("/")[-1]) is None, res.stderr)
        check("failed npm installs never escape package staging", not (bad_npm.root / "escape.txt").exists() and not (bad_npm.config / "escape.txt").exists())
        check(
            "npm staging temporary directories are cleaned up",
            not (bad_npm.config / "harness/package-staging").exists()
            or not any(p.name.startswith(("npm-", "git-")) for p in (bad_npm.config / "harness/package-staging").glob("*")),
        )
        insecure_case = Case("npm insecure registry")
        insecure_case.env["HARNESS_PACKAGE_NPM_REGISTRY_URL"] = "http://example.invalid"
        insecure_res = insecure_case.run("package", "install", "npm:fixture-pack@1.0.0", "--json", code=1)
        check("npm registry override rejects non-loopback plaintext HTTP before fetch", b"HTTPS or loopback HTTP" in insecure_res.stderr, insecure_res.stderr)
        check("npm fixture traffic stayed on loopback", all(not path.startswith("http") for path in registry.requests), registry.requests)
    finally:
        registry.close()

    # ---- verified catalog sources and pin failures -------------------------
    cat_case = Case("catalog")
    cat_source = cat_case.root / "catalog source"
    make_package(cat_source, "catpkg", "1.0.0", prompt_body="---\ndescription: cat\n---\nCAT\n", extension=False)
    cat_local = json.loads(cat_case.run("package", "install", str(cat_source), "--json").stdout)["packages"][0]
    shutil.copytree(cat_source, cat_case.root / "store")
    catalog = write_catalog(cat_case.root / "package-catalog.json", [{
        "id": "catpkg", "version": "1.0.0", "source": "store",
        "manifest_sha256": cat_local["manifest_sha256"], "tree_sha256": cat_local["tree_sha256"],
    }])

    def catalog_case(label):
        case = Case(label)
        shutil.copytree(cat_source, case.root / "store")
        return case

    verify_case = catalog_case("catalog verify")
    verify_catalog = verify_case.root / "package-catalog.json"
    verify_catalog.write_bytes(catalog.read_bytes())
    cat_installed = json.loads(verify_case.run("package", "install", "--catalog", str(verify_catalog), "catpkg@1.0.0", "--json").stdout)
    check(
        "verified catalog installs pinned local source",
        cat_installed["packages"][0]["source_kind"] == "catalog"
        and cat_installed["packages"][0]["manifest_sha256"] == cat_local["manifest_sha256"]
        and cat_installed["packages"][0]["tree_sha256"] == cat_local["tree_sha256"],
        cat_installed,
    )
    tamper_case = catalog_case("catalog tamper")
    tamper_store = tamper_case.root / "store"
    (tamper_store / "prompts/note.md").write_text("---\ndescription: tampered\n---\nTAMPERED\n")
    tamper_catalog = tamper_case.root / "package-catalog.json"
    tamper_catalog.write_bytes(catalog.read_bytes())
    tampered = tamper_case.run("package", "install", "--catalog", str(tamper_catalog), "catpkg@1.0.0", "--json", code=1)
    check("catalog source tamper fails before install", b"SHA-256 mismatch" in tampered.stderr and tamper_case.row("catpkg") is None, tampered.stderr)
    wrong_catalog = write_catalog(tamper_case.root / "wrong-pin-catalog.json", [{
        "id": "catpkg", "version": "1.0.0", "source": str(cat_source),
        "manifest_sha256": cat_local["manifest_sha256"], "tree_sha256": "0" * 64,
    }])
    wrong_pin = tamper_case.run("package", "install", "--catalog", str(wrong_catalog), "catpkg@1.0.0", "--json", code=1)
    check("catalog tree pin mismatch fails closed", b"tree SHA-256" in wrong_pin.stderr, wrong_pin.stderr)
    remote_cat = tamper_case.run("package", "install", "--catalog", "https://example.invalid/catalog.json", "catpkg@1.0.0", "--json", code=1)
    check("network package catalog is denied", b"default-denied" in remote_cat.stderr, remote_cat.stderr)
    bad_source_catalog = write_catalog(tamper_case.root / "bad-source-catalog.json", [{
        "id": "bad", "version": "1.0.0", "source": "https://example.invalid/pkg",
        "manifest_sha256": "1" * 64, "tree_sha256": "2" * 64,
    }])
    bad_cat = tamper_case.run("package", "install", "--catalog", str(bad_source_catalog), "bad@1.0.0", "--json", code=1)
    check("catalog rejects network package source", b"default-denied" in bad_cat.stderr or b"must be a local" in bad_cat.stderr or b"catalog is invalid" in bad_cat.stderr, bad_cat.stderr)

    # ---- symlink, mode, unknown-key, and content validation failures ------
    sec = Case("security")
    sec_src = sec.root / "sec source"
    make_package(sec_src, "sec", "1.0.0", prompt_body="---\ndescription: sec\n---\nSEC\n", extension=False)
    link = sec.root / "linked source"
    link.symlink_to(sec_src)
    symlink_dir = sec.run("package", "install", str(link), "--json", code=1)
    check("symlink package source directory is rejected", b"symlink" in symlink_dir.stderr, symlink_dir.stderr)
    outside = sec.root / "outside.txt"
    outside.write_text("outside")
    (sec_src / "prompts/note.md").unlink()
    (sec_src / "prompts/note.md").symlink_to(outside)
    symlink_file = sec.run("package", "install", str(sec_src), "--json", code=1)
    check("symlink source file is rejected", b"symlink" in symlink_file.stderr and sec.row("sec") is None, symlink_file.stderr)
    (sec_src / "prompts/note.md").unlink()
    (sec_src / "prompts/note.md").write_text("---\ndescription: sec\n---\nSEC\n")
    (sec_src / "prompts/note.md").chmod(0o666)
    bad_mode = sec.run("package", "install", str(sec_src), "--json", code=1)
    check("group/other-writable source mode is rejected", b"mode" in bad_mode.stderr and sec.row("sec") is None, bad_mode.stderr)
    (sec_src / "prompts/note.md").chmod(0o644)
    manifest_path = sec_src / "harness-package.json"
    original_manifest = manifest_path.read_text()
    manifest = json.loads(original_manifest)
    manifest["scripts"] = {"postinstall": "touch /tmp/should-not-run"}
    manifest_path.write_text(json.dumps(manifest, separators=(",", ":")))
    lifecycle = sec.run("package", "install", str(sec_src), "--json", code=1)
    check("unknown lifecycle keys fail closed", b"unknown package key scripts" in lifecycle.stderr, lifecycle.stderr)
    manifest_path.write_text(original_manifest.replace('"format_version":1', '"format_version":1,"format_version":1', 1))
    duplicate = sec.run("package", "install", str(sec_src), "--json", code=1)
    check("duplicate manifest keys fail closed", b"duplicate package key" in duplicate.stderr, duplicate.stderr)
    manifest_path.write_text(original_manifest)

    bad_skill = sec.root / "bad skill"
    make_package(bad_skill, "badskill", "1.0.0", skill_body="---\nname: other\ndescription: wrong\n---\nBODY\n", extension=False)
    bad_skill_res = sec.run("package", "install", str(bad_skill), "--json", code=1)
    check("skill name mismatch is rejected before install", b"skill name" in bad_skill_res.stderr, bad_skill_res.stderr)
    bad_prompt = sec.root / "bad prompt"
    make_package(bad_prompt, "badprompt", "1.0.0", prompt_body="---\ndescription: broken\n", extension=False)
    bad_theme = sec.root / "bad theme"
    make_package(bad_theme, "badtheme", "1.0.0", theme_invalid=True, extension=False)
    bad_secret = sec.root / "bad secret"
    make_package(bad_secret, "badsecret", "1.0.0", provider_secret=True, extension=False)
    check("invalid theme JSON is rejected", b"theme JSON is invalid" in sec.run("package", "install", str(bad_theme), "--json", code=1).stderr)
    check("provider data with embedded secret key is rejected", b"credentials" in sec.run("package", "install", str(bad_secret), "--json", code=1).stderr)
    bad_prompt_res = sec.run("package", "install", str(bad_prompt), "--json", code=1)
    check("prompt frontmatter failure is rejected", b"prompt" in bad_prompt_res.stderr, bad_prompt_res.stderr)

    # stored state tamper: lock mode, guard symlink/mode, destination symlink, config symlink/mode
    lock_file = sec.config / "harness/packages/lock.json"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file.write_bytes(b'{"format_version":1,"packages":[]}')
    lock_file.chmod(0o644)
    tampered_lock = sec.run("package", "list", "--json", code=1)
    check("lock file with unsafe mode fails closed", b"mode 0600" in tampered_lock.stderr, tampered_lock.stderr)
    lock_file.chmod(0o600)
    guard_file = sec.config / "harness/packages/guard.lock"
    if guard_file.exists():
        guard_file.unlink()
    guard_file.symlink_to(outside)
    guard_symlink = sec.run("package", "install", str(sec_src), "--json", code=1)
    check("guard symlink fails closed", b"guard" in guard_symlink.stderr, guard_symlink.stderr)
    guard_file.unlink()
    guard_file.write_bytes(b"")
    guard_file.chmod(0o644)
    guard_mode = sec.run("package", "install", str(sec_src), "--json", code=1)
    check("guard unsafe mode fails closed", b"guard must have mode 0600" in guard_mode.stderr, guard_mode.stderr)
    guard_file.chmod(0o600)
    dest = sec.config / "harness/packages/sec"
    dest.mkdir(parents=True)
    dest.rmdir()
    dest.symlink_to(outside.parent)
    dest_symlink = sec.run("package", "install", str(sec_src), "--json", code=1)
    check("symlink install destination fails closed", (b"symlink" in dest_symlink.stderr or b"non-symlink" in dest_symlink.stderr) and outside.exists(), dest_symlink.stderr)
    dest.unlink()
    sec.run("package", "install", str(sec_src), "--json")
    cfg = sec.config / "harness/package-config/sec.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.symlink_to(outside)
    cfg_symlink = sec.manager("package", "config", "sec", code=1)
    check("symlink package config fails closed", b"unsafe" in cfg_symlink.stderr or b"symlink" in cfg_symlink.stderr or b"not a regular" in cfg_symlink.stderr, cfg_symlink.stderr)
    cfg.unlink()
    cfg.write_text("{}")
    cfg.chmod(0o644)
    cfg_mode = sec.manager("package", "config", "sec", code=1)
    check("package config wrong mode fails closed", b"unsafe" in cfg_mode.stderr or b"mode" in cfg_mode.stderr, cfg_mode.stderr)
    cfg.chmod(0o600)

    # ---- top-level route preservation -------------------------------------
    help_text = sec.run("--help").stdout.decode()
    check("help lists package commands", "harness package install|remove|uninstall|list|update|config" in help_text)
    legacy_list = json.loads(sec.run("list", "--json").stdout)
    extension_list = json.loads(sec.run("extension", "discover", "--json").stdout)
    check("legacy top-level list remains extension discover", legacy_list == extension_list and "packages" not in legacy_list, legacy_list)
    alias_usage = sec.run("config", code=2)
    canonical_usage = sec.run("extension", "config", code=2)
    check("legacy top-level config alias unchanged", alias_usage.stderr == canonical_usage.stderr)
    check("direct manager and core package list agree",
          json.loads(sec.manager("package", "list", "--json").stdout) == sec.lock())

    if EVIDENCE:
        path = Path(EVIDENCE)
        path.mkdir(parents=True, exist_ok=True)
        (path / "packages-integration.json").write_text(json.dumps({"ok": True, "checks": CHECKS}, indent=2) + "\n")
    print(f"ok: {len(CHECKS)} package management checks")
finally:
    TMP.cleanup()
