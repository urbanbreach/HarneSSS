#!/usr/bin/env python3
"""Verify the release bootstrap against a locally served pinned archive.

The archive is the real release bundle built from the release binaries; the
test serves it over exact loopback HTTP only and verifies checksum rejection,
archive traversal rejection, clean-HOME installation, idempotence, and rollback
when the installer command fails.
"""
import argparse
import hashlib
import io
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ArchiveHandler(BaseHTTPRequestHandler):
    archive: bytes = b""

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/release.tar.gz":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/gzip")
        self.send_header("Content-Length", str(len(self.archive)))
        self.end_headers()
        self.wfile.write(self.archive)
        self.close_connection = True


def clean_env(root: Path) -> dict:
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "TMPDIR": str(root / "tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }


def write_lock(path: Path, archive_name: str, digest: str, url: str) -> None:
    path.write_text(
        "version=0.1.0\n"
        "platform=linux-x86_64-v3\n"
        f"archive={archive_name}\n"
        f"sha256={digest}\n"
        f"url={url}\n"
    )


def serve_archive(data: bytes):
    handler = type("ServedArchiveHandler", (ArchiveHandler,), {"archive": data})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/release.tar.gz"


REQUIRED_ARCHIVE_NAMES = (
    "harness", "harness-runtime", "harness-manager", "harness-acp",
    "harness-native", "harness-find", "harness-find-fd", "harness-json",
    "harness-json-jq", "harness-pick", "harness-pick-fzf", "harness-diff",
    "harness-web-search", "harness-echo", "catalog/SHA256SUMS", "LICENSE",
)


def write_bad_archive(path: Path, info: tarfile.TarInfo, payload: bytes = b"") -> None:
    with tarfile.open(path, "w:gz") as tar:
        for name in REQUIRED_ARCHIVE_NAMES:
            data = b"x\n"
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o755 if "/" not in name and name != "LICENSE" else 0o644
            tar.addfile(entry, io.BytesIO(data))
        if payload:
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
        else:
            tar.addfile(info)


def tree_snapshot(root: Path) -> dict:
    return {
        str(path.relative_to(root)): (path.stat().st_mode & 0o777, sha256(path))
        for path in root.rglob("*") if path.is_file()
    }


def write_slow_archive(path: Path, marker: Path) -> None:
    script = f"#!/bin/sh\necho installing > {shlex.quote(str(marker))}\nsleep 30\n".encode()
    catalog_data = b"dummy\n"
    catalog_sums = f"{hashlib.sha256(catalog_data).hexdigest()}  dummy.txt\n".encode()
    with tarfile.open(path, "w:gz") as tar:
        for name in REQUIRED_ARCHIVE_NAMES:
            if name == "catalog/SHA256SUMS":
                data, mode = catalog_sums, 0o644
            elif name == "harness":
                data, mode = script, 0o755
            else:
                data, mode = b"x\n", (0o755 if "/" not in name and name != "LICENSE" else 0o644)
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = mode
            tar.addfile(entry, io.BytesIO(data))
        entry = tarfile.TarInfo("catalog/dummy.txt")
        entry.size = len(catalog_data)
        entry.mode = 0o644
        tar.addfile(entry, io.BytesIO(catalog_data))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    archive = args.archive.resolve()
    lock = args.lock.resolve()
    bootstrap = project / "bootstrap.sh"
    if not bootstrap.is_file():
        raise SystemExit(f"missing bootstrap: {bootstrap}")
    if not archive.is_file():
        raise SystemExit(f"missing release archive: {archive}")

    archive_bytes = archive.read_bytes()
    ArchiveHandler.archive = archive_bytes
    server = ThreadingHTTPServer(("127.0.0.1", 0), ArchiveHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/release.tar.gz"

    checks = []
    steps = []

    def check(name, condition, detail=None):
        if not condition:
            raise AssertionError(f"{name}: {detail!r}")
        checks.append(name)

    def run(name, argv, env, cwd, expected=0, timeout=90):
        proc = subprocess.run(
            [str(part) for part in argv], cwd=str(cwd), env=env,
            capture_output=True, text=True, timeout=timeout,
        )
        steps.append({"name": name, "argv": [str(p) for p in argv], "rc": proc.returncode})
        check(f"{name} exit status", proc.returncode == expected, (proc.returncode, proc.stdout[-500:], proc.stderr[-500:]))
        return proc

    room = Path(tempfile.mkdtemp(prefix="harness-bootstrap-test-"))
    try:
        for name in ("home", "config", "state", "data", "cache", "tmp", "workspace"):
            (room / name).mkdir()
        env = clean_env(room)
        prefix = room / "install"
        lock_text = lock.read_text()

        # 1. Dry-run through the real pinned archive: no config written.
        dry = run(
            "bootstrap-dry-run",
            [bootstrap, "--url", url, "--lock", lock, "--prefix", prefix,
             "--dry-run", "--json", "--profile", "minimal"],
            env, room / "workspace",
        )
        dry_plan = json.loads(dry.stdout)
        check("bootstrap dry-run plan is ok/minimal", dry_plan.get("ok") is True and dry_plan.get("profile") == "minimal", dry_plan)
        check("bootstrap dry-run installs binaries but writes no installer config",
              (prefix / "harness").is_file()
              and not (room / "config/harness/installer/config.json").exists())

        # 2. Actual apply, idempotence, doctor/status through installed prefix.
        applied = run(
            "bootstrap-apply",
            [bootstrap, "--url", url, "--lock", lock, "--prefix", prefix,
             "--yes", "--json", "--profile", "recommended"],
            env, room / "workspace",
        )
        plan = json.loads(applied.stdout)
        check("bootstrap apply plan is ok/recommended", plan.get("ok") is True and plan.get("profile") == "recommended", plan)
        config = room / "config/harness/installer/config.json"
        check("bootstrap wrote private installer config", config.is_file() and (config.stat().st_mode & 0o777) == 0o600)
        version = run("installed-harness-version", [prefix / "harness", "--version"], env, room / "workspace")
        check("installed harness reports release version", version.stdout == "harness 0.1.0\n" and version.stderr == "", version.stdout)
        doctor = run("installed-harness-doctor", [prefix / "harness", "doctor", "--json"], env, room / "workspace")
        check("installed harness doctor passes", json.loads(doctor.stdout).get("ok") is True, doctor.stdout)
        status = run("installed-harness-status", [prefix / "harness", "status", "--json"], env, room / "workspace")
        parsed_status = json.loads(status.stdout)
        check("installed harness status has recommended selection",
              parsed_status["installer"]["present"] is True
              and parsed_status["installer"]["capabilities"]["search"] == "ripgrep"
              and parsed_status["installer"]["capabilities"]["web-search"] == "off", parsed_status)
        config_bytes = config.read_bytes()
        config_inode = config.stat().st_ino
        run(
            "bootstrap-idempotent",
            [bootstrap, "--url", url, "--lock", lock, "--prefix", prefix,
             "--yes", "--json", "--profile", "recommended"],
            env, room / "workspace",
        )
        check("idempotent bootstrap preserves config bytes and inode",
              config.read_bytes() == config_bytes and config.stat().st_ino == config_inode)
        leftovers = sorted(p.name for p in prefix.parent.iterdir() if p.name.startswith(("install.stage", "install.backup")))
        check("bootstrap leaves no stage/backup directories", leftovers == [], leftovers)

        # 3. Wrong checksum fails before extraction/install; fixed tools ignore
        # environment overrides.
        bad_lock = room / "bad.lock"
        bad_digest = "0" * 64
        write_lock(bad_lock, archive.name, bad_digest, url)
        bad_prefix = room / "bad-install"
        overridden_env = dict(env, HARNESS_SHA256SUM="/bin/true", HARNESS_CURL="/bin/true", HARNESS_TAR="/bin/true")
        bad = run(
            "bootstrap-bad-checksum",
            [bootstrap, "--url", url, "--lock", bad_lock, "--prefix", bad_prefix,
             "--yes", "--json", "--profile", "minimal"],
            overridden_env, room / "workspace", expected=1,
        )
        check("checksum failure names verification", "SHA-256 verification failed" in bad.stderr, bad.stderr)
        check("checksum failure installs nothing", not bad_prefix.exists())

        # 3b. Loopback URL with userinfo spoof is rejected before download.
        spoof = run(
            "bootstrap-loopback-userinfo",
            [bootstrap, "--url", f"http://127.0.0.1:{server.server_port}@evil.example/release.tar.gz",
             "--lock", lock, "--prefix", room / "spoof-install", "--yes", "--json", "--profile", "minimal"],
            env, room / "workspace", expected=1,
        )
        check("loopback userinfo URL is rejected", "invalid authority" in spoof.stderr, spoof.stderr)
        check("loopback userinfo rejects before install", not (room / "spoof-install").exists())

        # 3c. Absolute prefix with trailing slash is normalized.
        trailing = room / "trailing-prefix"
        trailing_run = run(
            "bootstrap-trailing-slash-prefix",
            [bootstrap, "--url", url, "--lock", lock, "--prefix", f"{trailing}/",
             "--dry-run", "--json", "--profile", "minimal"],
            env, room / "workspace",
        )
        check("trailing slash prefix installs normally",
              json.loads(trailing_run.stdout).get("ok") is True and (trailing / "harness").is_file())

        # 4. Unsafe archives are rejected before extraction: parent traversal,
        # absolute path, symlink, hardlink, and special (FIFO) members.
        bad_cases = [
            ("traversal", "parent traversal", "../escape.txt", tarfile.REGTYPE, b"escape\n"),
            ("absolute", "absolute path", "/escape.txt", tarfile.REGTYPE, b"escape\n"),
            ("symlink", "symlinks, hardlinks, or special files", "link", tarfile.SYMTYPE, b""),
            ("hardlink", "symlinks, hardlinks, or special files", "hard", tarfile.LNKTYPE, b""),
            ("fifo", "symlinks, hardlinks, or special files", "fifo", tarfile.FIFOTYPE, b""),
        ]
        for case_name, expected_error, member_name, member_type, payload in bad_cases:
            evil = room / f"evil-{case_name}.tar.gz"
            info = tarfile.TarInfo(member_name)
            info.type = member_type
            if member_type == tarfile.SYMTYPE:
                info.linkname = "/etc/passwd"
            elif member_type == tarfile.LNKTYPE:
                info.linkname = "LICENSE"
            write_bad_archive(evil, info, payload)
            evil_lock = room / f"evil-{case_name}.lock"
            bad_server, evil_url = serve_archive(evil.read_bytes())
            write_lock(evil_lock, evil.name, sha256(evil), evil_url)
            evil_prefix = room / f"evil-{case_name}-install"
            try:
                rejected = run(
                    f"bootstrap-{case_name}",
                    [bootstrap, "--url", evil_url, "--lock", evil_lock, "--prefix", evil_prefix,
                     "--yes", "--json", "--profile", "minimal"],
                    env, room / "workspace", expected=1,
                )
            finally:
                bad_server.shutdown()
                bad_server.server_close()
            check(f"unsafe archive {case_name} rejected",
                  expected_error in rejected.stderr and not evil_prefix.exists(), rejected.stderr)

        # 5. Installer failure rolls back the previously installed prefix,
        # preserving file contents and modes.
        before_files = tree_snapshot(prefix)
        failing = run(
            "bootstrap-installer-failure",
            [bootstrap, "--url", url, "--lock", lock, "--prefix", prefix,
             "--yes", "--json", "--profile", "bogus-profile"],
            env, room / "workspace", expected=2,
        )
        after_files = tree_snapshot(prefix)
        check("installer failure leaves previous prefix intact",
              failing.returncode != 0 and after_files == before_files,
              (sorted(before_files.items()), sorted(after_files.items())))
        leftovers = sorted(p.name for p in prefix.parent.iterdir() if p.name.startswith(("install.stage", "install.backup", "trailing-prefix.stage", "trailing-prefix.backup")))
        check("rollback leaves no stage or backup directories", leftovers == [], leftovers)

        # 6. Interruption during install restores the previous prefix.
        marker = room / "slow-install-started"
        slow = room / "slow.tar.gz"
        write_slow_archive(slow, marker)
        slow_lock = room / "slow.lock"
        slow_server, slow_url = serve_archive(slow.read_bytes())
        write_lock(slow_lock, slow.name, sha256(slow), slow_url)
        before_sig = tree_snapshot(prefix)
        try:
            proc = subprocess.Popen(
                [str(bootstrap), "--url", slow_url, "--lock", str(slow_lock), "--prefix", str(prefix),
                 "--yes", "--json", "--profile", "minimal"],
                cwd=str(room / "workspace"), env=env, start_new_session=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            deadline = time.monotonic() + 10.0
            while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            check("interrupt test reached installer execution", marker.exists() and proc.poll() is None, (marker.exists(), proc.poll()))
            os.killpg(proc.pid, signal.SIGTERM)
            proc.communicate(timeout=10)
            check("interrupted bootstrap exits nonzero", proc.returncode != 0, proc.returncode)
        finally:
            if "proc" in locals() and proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
            slow_server.shutdown()
            slow_server.server_close()
        after_sig = tree_snapshot(prefix)
        check("interruption restores previous prefix contents and modes", after_sig == before_sig)
        leftovers = sorted(p.name for p in prefix.parent.iterdir() if p.name.startswith(("install.stage", "install.backup")))
        check("interruption leaves no stage or backup directories", leftovers == [], leftovers)

        report = {
            "ok": True,
            "archive": str(archive),
            "archive_sha256": sha256(archive),
            "archive_bytes": archive.stat().st_size,
            "lock_sha256": sha256(lock),
            "checks": checks,
            "steps": steps,
        }
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(f"ok: {len(checks)} bootstrap checks")
        return 0
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(room, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        sys.exit(1)
