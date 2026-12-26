#!/usr/bin/env python3
"""Scoped self-update transaction, rollback, and offline failure tests.

Usage: python3 tests/update_rollback_integration.py ./harness-manager

Builds synthetic pinned release archives/checksum locks in a temporary tree and
runs the real manager binary from inside a scratch installation prefix. No
network access is used; each case uses its own XDG config/home/prefix.
"""
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

from harness_support import (
    check as support_check,
    isolated_env,
    run_checked,
    sha256_hex as sha,
    snapshot_tree,
    write_release_lock,
)

MANAGER = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness-manager").resolve()
REPO = Path(__file__).resolve().parent.parent
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
TMP = tempfile.TemporaryDirectory(prefix="harness update rollback ", dir="/tmp")
ROOT = Path(TMP.name)
CHECKS = []

REQUIRED = (
    "harness", "harness-runtime", "harness-manager", "harness-acp", "harness-native",
    "harness-find", "harness-find-fd", "harness-json", "harness-json-jq",
    "harness-pick", "harness-pick-fzf", "harness-diff", "harness-web-search",
    "harness-echo", "harness-bimg",
)
ARCHIVE_NAME = "harness-0.2.0-linux-x86_64-v3.tar.gz"


def check(name, condition, detail=None):
    support_check(name, condition, detail, checks=CHECKS, flush=True)


class Fixture:
    def __init__(self, label):
        self.root = ROOT / f"{label} with spaces"
        self.home = self.root / "home"
        self.config = self.root / "config"
        self.state = self.root / "state"
        self.prefix = self.root / "install prefix"
        self.lock = self.root / "release.lock"
        self.archive = self.root / ARCHIVE_NAME
        for directory in (self.root, self.home, self.config, self.state):
            directory.mkdir(parents=True, exist_ok=True)
        self.prefix.mkdir()
        shutil.copy2(MANAGER, self.prefix / "harness-manager")
        os.chmod(self.prefix / "harness-manager", 0o755)
        self.env = isolated_env(self.root, config="config",
                                extra={"HARNESS_RELEASE_LOCK": str(self.lock)})
        self.seed_old_state()

    def leftovers(self):
        return sorted(p.name for p in self.root.iterdir()
                      if p.name.startswith((self.prefix.name + ".stage.", self.prefix.name + ".backup.")))

    def prepare(self, files, manifest, *, digest=None, channel="stable", extra_members=()):
        build_archive(self.archive, files, manifest, extra_members)
        write_lock(self.lock, self.archive, digest or sha(self.archive.read_bytes()), channel=channel)

    def seed_old_state(self, version="0.1.0"):
        old_harness = f"old harness {version}\n".encode()
        old_runtime = f"old runtime {version}\n".encode()
        (self.prefix / "harness").write_bytes(old_harness)
        (self.prefix / "harness").chmod(0o755)
        (self.prefix / "harness-runtime").write_bytes(old_runtime)
        (self.prefix / "legacy-file").write_text("legacy-only\n")
        (self.prefix / "catalog").mkdir()
        (self.prefix / "catalog/demo.txt").write_text("old catalog\n")
        manifest = {
            "format_version": 1,
            "version": version,
            "channel": "stable",
            "platform": "linux-x86_64-v3",
            "components": [
                {"id": "core", "kind": "core", "required": True, "files": [
                    {"path": "harness", "sha256": sha(old_harness), "bytes": len(old_harness)},
                    {"path": "harness-runtime", "sha256": sha(old_runtime), "bytes": len(old_runtime)},
                ]},
                {"id": "legacy", "kind": "optional-component", "required": False, "files": [
                    {"path": "legacy-file", "sha256": sha("legacy-only\n"), "bytes": len("legacy-only\n")},
                ]},
            ],
        }
        (self.prefix / "components.json").write_text(json.dumps(manifest, indent=2) + "\n")
        package_dir = self.config / "harness/packages/demo/prompts"
        package_dir.mkdir(parents=True, exist_ok=True)
        (package_dir / "demo.md").write_text("package state must survive\n")
        (self.config / "harness/packages/lock.json").write_text(
            json.dumps({"format_version": 1, "packages": [{"id": "demo", "version": "1.0.0"}]}, separators=(",", ":")))
        (self.config / "harness/config.json").write_text('{"provider":"openai","theme":"dark"}')
        (self.config / "harness/config.json").chmod(0o600)
        installer_dir = self.config / "harness/installer"
        installer_dir.mkdir(parents=True, exist_ok=True)
        (installer_dir / "config.json").write_text(
            json.dumps({"format_version": 1, "profile": "minimal", "selections": [], "plugins": []}, separators=(",", ":")))
        (installer_dir / "config.json").chmod(0o600)


def release_files(version="0.2.0"):
    files = {}
    for name in REQUIRED:
        files[name] = f"{name} {version}\n".encode()
    files["LICENSE"] = f"license {version}\n".encode()
    files["catalog/plugins/demo.txt"] = f"catalog {version}\n".encode()
    sums = f"{sha(files['catalog/plugins/demo.txt'])}  plugins/demo.txt\n"
    files["catalog/SHA256SUMS"] = sums.encode()
    return files


def release_manifest(files, version="0.2.0", tamper_hash=False):
    core_files = [name for name in REQUIRED if name in ("harness", "harness-runtime", "harness-manager", "harness-acp", "harness-native")]
    helper_files = [name for name in REQUIRED if name not in core_files]
    components = []

    def add(cid, kind, required, paths):
        rows = []
        for path in paths:
            data = files[path]
            digest = sha(data)
            if tamper_hash and path == "harness":
                digest = "0" * 64
            rows.append({"path": path, "sha256": digest, "bytes": len(data)})
        components.append({"id": cid, "kind": kind, "required": required, "files": rows})

    add("core", "core", True, core_files)
    add("helpers", "helpers", True, helper_files)
    add("catalog", "catalog", True, ["catalog/SHA256SUMS", "catalog/plugins/demo.txt"])
    add("license", "license", True, ["LICENSE"])
    return {
        "format_version": 1,
        "version": version,
        "channel": "stable",
        "platform": "linux-x86_64-v3",
        "components": components,
    }


def build_archive(path, files, manifest, extra_members=()):
    with tarfile.open(path, "w:gz") as archive:
        names = sorted(set(files) | {"components.json"})
        for name in names:
            data = files.get(name, b"")
            if name == "components.json":
                data = (json.dumps(manifest, indent=2) + "\n").encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name in ("harness", "harness-manager") else 0o644
            info.mtime = 0
            archive.addfile(info, io.BytesIO(data))
        for info, data in extra_members:
            archive.addfile(info, io.BytesIO(data))
    return path


def write_lock(path, archive, digest, version="0.2.0", channel="stable", platform="linux-x86_64-v3"):
    write_release_lock(path, archive.name, digest, f"https://example.invalid/{archive.name}",
                       version=version, platform=platform, channel=channel)


def run_update(case, *args, env=None, code=0, timeout=60):
    return run_checked([case.prefix / "harness-manager", *args], cwd=case.root,
                       env=env or case.env, timeout=timeout, code=code, limit=1500)


def run_update_json(case, *args, env=None, code=0):
    result = run_update(case, *args, "--json", env=env, code=code)
    return json.loads(result.stdout), result


try:
    check("manager binary exists", MANAGER.is_file() and os.access(MANAGER, os.X_OK), MANAGER)

    # ---- successful verified update, component report, state preservation ----
    good = Fixture("successful update")
    files = release_files()
    manifest = release_manifest(files)
    good.prepare(files, manifest)
    package_before = snapshot_tree(good.config, exclude=("harness/install.lock",))
    report, result = run_update_json(good, "update", "--self")
    check("verified self-update reports updated release",
          report["ok"] is True and report["updated"] is True
          and report["current"] == "0.1.0" and report["latest"] == "0.2.0",
          report)
    check("self-update replaces binaries and catalog from the verified archive",
          (good.prefix / "harness").read_bytes() == files["harness"]
          and (good.prefix / "harness-manager").read_bytes() == files["harness-manager"]
          and (good.prefix / "catalog/plugins/demo.txt").read_bytes() == files["catalog/plugins/demo.txt"]
          and not (good.prefix / "legacy-file").exists(),
          sorted(path.name for path in good.prefix.iterdir()))
    changes = {row["id"]: row for row in report["components"]}
    check("self-update reports component changes",
          changes["core"]["change"] == "updated" and changes["core"]["files_changed"] == 2
          and changes["helpers"]["change"] == "added"
          and changes["catalog"]["change"] == "added"
          and changes["legacy"]["change"] == "removed",
          report["components"])
    leftovers = good.leftovers()
    check("successful update leaves no stage or backup directories", leftovers == [], leftovers)
    package_after = snapshot_tree(good.config, exclude=("harness/install.lock",))
    check("self-update preserves package, user config, and installer state",
          package_after == package_before
          and (good.config / "harness/packages/demo/prompts/demo.md").read_text() == "package state must survive\n",
          (package_before, package_after))
    check("self-update uses the shared installer lock path",
          (good.config / "harness/install.lock").is_file())

    # ---- --check reports availability without replacing files -----------------
    check_case = Fixture("update check")
    check_case.prepare(files, manifest)
    before = snapshot_tree(check_case.prefix)
    checked, _ = run_update_json(check_case, "update", "--check")
    check("update --check reports availability without changing the prefix",
          checked["ok"] is True and checked["available"] is True and checked["updated"] is False
          and snapshot_tree(check_case.prefix) == before, checked)

    # ---- checksum mismatch fails before extraction ----------------------------
    bad_sha = Fixture("checksum mismatch")
    bad_sha.prepare(files, manifest, digest="0" * 64)
    before = snapshot_tree(bad_sha.prefix)
    failed, result = run_update_json(bad_sha, "update", "--self", code=1)
    check("archive checksum mismatch fails closed and preserves the installed prefix",
          failed["ok"] is False and failed["updated"] is False
          and "SHA-256" in failed["message"] and snapshot_tree(bad_sha.prefix) == before,
          failed)
    leftovers = bad_sha.leftovers()
    check("checksum mismatch leaves no stage or backup directories", leftovers == [], leftovers)
    check("checksum mismatch failure keeps diagnostic stderr empty", result.stderr == b"", result.stderr)

    # ---- offline missing archive and invalid metadata -------------------------
    offline = Fixture("offline update")
    write_lock(offline.lock, offline.archive, "1" * 64)
    before = snapshot_tree(offline.prefix)
    failed, _ = run_update_json(offline, "update", "--self", code=1)
    check("offline self-update without a local pinned archive fails closed",
          failed["ok"] is False and "bootstrap.sh" in failed["message"]
          and snapshot_tree(offline.prefix) == before, failed)
    bad_channel = Fixture("nonstable channel")
    bad_channel.prepare(files, manifest, channel="beta")
    before = snapshot_tree(bad_channel.prefix)
    invalid_meta, _ = run_update_json(bad_channel, "update", "--self", code=1)
    check("non-stable release metadata is rejected before any replacement",
          invalid_meta["ok"] is False and "channel" in invalid_meta["message"]
          and snapshot_tree(bad_channel.prefix) == before, invalid_meta)

    # ---- staged manifest hash mismatch fails after extraction before swap -----
    tampered = Fixture("manifest hash mismatch")
    tampered.prepare(files, release_manifest(files, tamper_hash=True))
    before = snapshot_tree(tampered.prefix)
    bad_manifest, _ = run_update_json(tampered, "update", "--self", code=1)
    check("staged component hash mismatch fails closed before swapping the prefix",
          bad_manifest["ok"] is False and "manifest" in bad_manifest["message"]
          and snapshot_tree(tampered.prefix) == before, bad_manifest)

    # ---- unsafe archive members rejected before extraction --------------------
    unsafe = Fixture("unsafe archive")
    info = tarfile.TarInfo("../escape.txt")
    info.size = len(b"escape\n")
    info.mode = 0o644
    info.mtime = 0
    unsafe.prepare(files, manifest, extra_members=[(info, b"escape\n")])
    before = snapshot_tree(unsafe.prefix)
    rejected, _ = run_update_json(unsafe, "update", "--self", code=1)
    check("archive traversal member is rejected before extraction",
          rejected["ok"] is False and "archive" in rejected["message"]
          and snapshot_tree(unsafe.prefix) == before
          and not (unsafe.root / "escape.txt").exists(), rejected)

    symlink = Fixture("symlink archive")
    link = tarfile.TarInfo("evil-link")
    link.type = tarfile.SYMTYPE
    link.linkname = "/etc/passwd"
    link.mode = 0o777
    link.mtime = 0
    symlink.prepare(files, manifest, extra_members=[(link, b"")])
    before = snapshot_tree(symlink.prefix)
    rejected_link, _ = run_update_json(symlink, "update", "--self", code=1)
    check("archive symlink member is rejected before extraction",
          rejected_link["ok"] is False and snapshot_tree(symlink.prefix) == before, rejected_link)

    # ---- stale swap directories are cleaned before the next update -----------
    recovered = Fixture("interrupted swap recovery")
    stale_stage = recovered.root / (recovered.prefix.name + ".stage.99999")
    stale_backup = recovered.root / (recovered.prefix.name + ".backup.99999")
    stale_stage.mkdir()
    stale_backup.mkdir()
    (stale_stage / "partial").write_text("partial\n")
    (stale_backup / "old").write_text("old\n")
    recovered.prepare(files, manifest)
    recovered_report, _ = run_update_json(recovered, "update", "--self")
    check("stale stage and backup directories from an interrupted attempt are cleaned",
          recovered_report["ok"] is True and recovered_report["updated"] is True
          and (recovered.prefix / "harness").read_bytes() == files["harness"]
          and not stale_stage.exists() and not stale_backup.exists(), recovered_report)

    # ---- missing archive flag path and package isolation on failure -----------
    missing_arg = Fixture("missing archive argument")
    missing_arg.prepare(files, manifest)
    before = snapshot_tree(missing_arg.prefix)
    package_before = snapshot_tree(missing_arg.config)
    failed_missing, _ = run_update_json(
        missing_arg, "update", "--self", "--archive", str(missing_arg.root / "absent.tar.gz"), code=1)
    check("missing explicit archive fails closed without touching prefix or package state",
          failed_missing["ok"] is False and snapshot_tree(missing_arg.prefix) == before
          and snapshot_tree(missing_arg.config) == package_before, failed_missing)

    if EVIDENCE:
        path = Path(EVIDENCE)
        path.mkdir(parents=True, exist_ok=True)
        (path / "update-rollback-integration.json").write_text(
            json.dumps({"ok": True, "manager": str(MANAGER), "checks": CHECKS}, indent=2) + "\n")
    print(f"ok: {len(CHECKS)} update rollback checks")
finally:
    TMP.cleanup()
