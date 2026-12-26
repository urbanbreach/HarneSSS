#!/usr/bin/env python3
"""Verify the release bootstrap against a locally served pinned archive.

The archive is the real release bundle built from the release binaries; the
test serves it over exact loopback HTTP only and verifies checksum rejection,
archive traversal rejection, clean-HOME installation, idempotence, rollback
when the installer command fails, and local/offline pinned-archive and
local-catalog installs.
"""
import argparse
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

from harness_support import (
    isolated_env,
    sha256_hex as sha256,
    snapshot_tree as tree_snapshot,
    write_release_lock as write_lock,
)

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent


class ArchiveHandler(BaseHTTPRequestHandler):
    archive: bytes = b""
    requests: list = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        ArchiveHandler.requests.append(self.path)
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
    return isolated_env(root, extra={
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "TMPDIR": str(root / "tmp"),
    })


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
    "harness-web-search", "harness-echo", "harness-bimg", "components.json",
    "catalog/SHA256SUMS", "LICENSE",
)


def fake_manifest(version: str = "0.1.0", channel: str = "stable") -> bytes:
    return (
        "{\n"
        "  \"format_version\": 1,\n"
        f"  \"version\": \"{version}\",\n"
        f"  \"channel\": \"{channel}\",\n"
        "  \"platform\": \"linux-x86_64-v3\",\n"
        "  \"components\": []\n"
        "}\n"
    ).encode()


def entry_data(name: str) -> bytes:
    if name == "components.json":
        return fake_manifest()
    return b"x\n"


def write_bad_archive(path: Path, info: tarfile.TarInfo, payload: bytes = b"") -> None:
    with tarfile.open(path, "w:gz") as tar:
        for name in REQUIRED_ARCHIVE_NAMES:
            data = entry_data(name)
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o755 if "/" not in name and name not in ("LICENSE", "components.json") else 0o644
            tar.addfile(entry, io.BytesIO(data))
        if payload:
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
        else:
            tar.addfile(info)


def write_slow_archive(path: Path, marker: Path) -> None:
    script = f"#!/bin/sh\necho installing > {shlex.quote(str(marker))}\nsleep 30\n".encode()
    catalog_data = b"dummy\n"
    catalog_sums = f"{sha256(catalog_data)}  dummy.txt\n".encode()
    with tarfile.open(path, "w:gz") as tar:
        for name in REQUIRED_ARCHIVE_NAMES:
            if name == "catalog/SHA256SUMS":
                data, mode = catalog_sums, 0o644
            elif name == "harness":
                data, mode = script, 0o755
            elif name == "components.json":
                data, mode = fake_manifest(), 0o644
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


def rewrite_archive(source: Path, dest: Path, drop=(), manifest_override=None) -> None:
    with tarfile.open(source, "r:gz") as src, tarfile.open(dest, "w:gz") as out:
        for member in src.getmembers():
            if member.name in drop:
                continue
            data = None
            if member.isfile():
                stream = src.extractfile(member)
                data = stream.read() if stream is not None else b""
            if member.name == "components.json" and manifest_override is not None and data is not None:
                data = manifest_override
            info = tarfile.TarInfo(member.name)
            info.mode = member.mode
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            if data is not None:
                info.size = len(data)
                out.addfile(info, io.BytesIO(data))
            else:
                out.addfile(info)


def leftover_names(prefix: Path, *extra) -> list:
    starts = (prefix.name + ".stage", prefix.name + ".backup", *extra)
    return sorted(p.name for p in prefix.parent.iterdir() if p.name.startswith(starts))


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

        def boot(name, *args, expected=0, cmd_env=None):
            return run(name, [bootstrap, *args], env if cmd_env is None else cmd_env,
                       room / "workspace", expected=expected)

        def prepared(name, *, drop=(), manifest_override=None):
            dest = room / f"{name}.tar.gz"
            rewrite_archive(archive, dest, drop=drop, manifest_override=manifest_override)
            lock_path = room / f"{name}.lock"
            write_lock(lock_path, dest.name, sha256(dest), url)
            return dest, lock_path

        def interrupt_install(archive_name, prefix, marker, reached, exited):
            slow = room / f"{archive_name}.tar.gz"
            write_slow_archive(slow, marker)
            slow_lock = room / f"{archive_name}.lock"
            slow_server, slow_url = serve_archive(slow.read_bytes())
            write_lock(slow_lock, slow.name, sha256(slow), slow_url)
            proc = None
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
                check(reached, marker.exists() and proc.poll() is None, (marker.exists(), proc.poll()))
                os.killpg(proc.pid, signal.SIGTERM)
                proc.communicate(timeout=10)
                check(exited, proc.returncode != 0, proc.returncode)
            finally:
                if proc is not None and proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=5)
                slow_server.shutdown()
                slow_server.server_close()

        # 1. Dry-run through the real pinned archive: no config written.
        dry = boot(
            "bootstrap-dry-run", "--url", url, "--lock", lock, "--prefix", prefix,
            "--dry-run", "--json", "--profile", "minimal")
        dry_plan = json.loads(dry.stdout)
        check("bootstrap dry-run plan is ok/minimal", dry_plan.get("ok") is True and dry_plan.get("profile") == "minimal", dry_plan)
        check("bootstrap dry-run installs binaries but writes no installer config",
              (prefix / "harness").is_file()
              and not (room / "config/harness/installer/config.json").exists())

        # 2. Actual apply, idempotence, doctor/status through installed prefix.
        applied = boot(
            "bootstrap-apply", "--url", url, "--lock", lock, "--prefix", prefix,
            "--yes", "--json", "--profile", "recommended")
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
        boot(
            "bootstrap-idempotent", "--url", url, "--lock", lock, "--prefix", prefix,
            "--yes", "--json", "--profile", "recommended")
        check("idempotent bootstrap preserves config bytes and inode",
              config.read_bytes() == config_bytes and config.stat().st_ino == config_inode)
        leftovers = leftover_names(prefix)
        check("bootstrap leaves no stage/backup directories", leftovers == [], leftovers)

        # 3. Wrong checksum fails before extraction/install; fixed tools ignore
        # environment overrides.
        bad_lock = room / "bad.lock"
        bad_digest = "0" * 64
        write_lock(bad_lock, archive.name, bad_digest, url)
        bad_prefix = room / "bad-install"
        overridden_env = dict(env, HARNESS_SHA256SUM="/bin/true", HARNESS_CURL="/bin/true", HARNESS_TAR="/bin/true")
        bad = boot(
            "bootstrap-bad-checksum", "--url", url, "--lock", bad_lock, "--prefix", bad_prefix,
            "--yes", "--json", "--profile", "minimal", expected=1, cmd_env=overridden_env)
        check("checksum failure names verification", "SHA-256 verification failed" in bad.stderr, bad.stderr)
        check("checksum failure installs nothing", not bad_prefix.exists())

        # 3b. Loopback URL with userinfo spoof is rejected before download.
        spoof = boot(
            "bootstrap-loopback-userinfo",
            "--url", f"http://127.0.0.1:{server.server_port}@evil.example/release.tar.gz",
            "--lock", lock, "--prefix", room / "spoof-install", "--yes", "--json", "--profile", "minimal",
            expected=1)
        check("loopback userinfo URL is rejected", "invalid authority" in spoof.stderr, spoof.stderr)
        check("loopback userinfo rejects before install", not (room / "spoof-install").exists())

        # 3c. Absolute prefix with trailing slash is normalized.
        trailing = room / "trailing-prefix"
        trailing_run = boot(
            "bootstrap-trailing-slash-prefix", "--url", url, "--lock", lock,
            "--prefix", f"{trailing}/", "--dry-run", "--json", "--profile", "minimal")
        check("trailing slash prefix installs normally",
              json.loads(trailing_run.stdout).get("ok") is True and (trailing / "harness").is_file())

        # 3d. Local and offline modes use a pinned local archive without any
        # network access and still verify checksums, members, and manifest.
        ArchiveHandler.requests.clear()
        local_prefix = room / "local-install"
        local = boot(
            "bootstrap-local-archive", "--archive", archive, "--lock", lock,
            "--prefix", local_prefix, "--dry-run", "--json", "--profile", "minimal")
        check("local archive dry-run succeeds",
              json.loads(local.stdout).get("ok") is True and (local_prefix / "harness").is_file(),
              local.stdout)
        check("local archive mode makes no HTTP request", ArchiveHandler.requests == [], ArchiveHandler.requests)

        lock_values = {}
        for line in lock_text.splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                lock_values[key] = value
        offline_dir = room / "offline-bundle"
        offline_dir.mkdir()
        shutil.copyfile(archive, offline_dir / archive.name)
        offline_lock = write_lock(
            offline_dir / "release.lock", archive.name, sha256(archive),
            f"https://example.invalid/{archive.name}",
            version=lock_values.get("version", "0.1.0"),
            platform=lock_values.get("platform", "linux-x86_64-v3"),
            channel=lock_values.get("channel", "stable"))
        offline_prefix = room / "offline-install"
        offline = boot(
            "bootstrap-offline-apply", "--offline", "--lock", offline_lock,
            "--prefix", offline_prefix, "--yes", "--json", "--profile", "minimal")
        check("offline apply succeeds from lock-adjacent archive",
              json.loads(offline.stdout).get("ok") is True and (offline_prefix / "harness").is_file(),
              offline.stdout)
        check("offline apply makes no HTTP request", ArchiveHandler.requests == [], ArchiveHandler.requests)

        default_offline = boot(
            "bootstrap-offline-default-prefix", "--offline", "--lock", offline_lock,
            "--dry-run", "--json", "--profile", "minimal")
        check("offline bootstrap uses clean-HOME default prefix",
              json.loads(default_offline.stdout).get("ok") is True
              and (room / "data/harness/harness").is_file(), default_offline.stdout)
        check("offline default-prefix run makes no HTTP request",
              ArchiveHandler.requests == [], ArchiveHandler.requests)

        catalog_dir = room / "local-catalog"
        shutil.copytree(project / "catalog", catalog_dir)
        catalog_json = run(
            "catalog-json-source",
            [offline_prefix / "harness", "catalog", "--json"],
            env, room / "workspace",
        ).stdout.strip()
        (catalog_dir / "catalog.json").write_text(catalog_json)
        plugin_prefix = room / "offline-plugin-install"
        offline_plugin = boot(
            "bootstrap-offline-local-catalog-plugin", "--offline", "--lock", offline_lock,
            "--prefix", plugin_prefix, "--yes", "--json", "--profile", "full-parity",
            "--plugin", "echo@1.0.0", "--catalog", catalog_dir / "catalog.json")
        plugin_plan = json.loads(offline_plugin.stdout)
        check("offline local catalog plugin installs",
              plugin_plan.get("ok") is True
              and any(row.get("id") == "echo"
                      and row.get("status") in ("verified", "already-installed")
                      for row in plugin_plan.get("plugins", [])),
              plugin_plan)

        # 3e. Offline/local source validation failures stay fail-closed.
        offline_missing_dir = room / "offline-missing"
        offline_missing_dir.mkdir()
        offline_missing_lock = offline_missing_dir / "release.lock"
        shutil.copyfile(lock, offline_missing_lock)
        missing_offline_prefix = room / "offline-missing-install"
        missing_offline = boot(
            "bootstrap-offline-missing-archive", "--offline", "--lock", offline_missing_lock,
            "--prefix", missing_offline_prefix, "--dry-run", "--json", "--profile", "minimal", expected=1)
        check("offline mode requires an adjacent archive",
              "offline mode requires --archive or" in missing_offline.stderr
              and not missing_offline_prefix.exists(), missing_offline.stderr)

        conflict_prefix = room / "conflict-install"
        conflict_archive = boot(
            "bootstrap-url-archive-conflict", "--url", url, "--archive", archive, "--lock", lock,
            "--prefix", conflict_prefix, "--dry-run", "--json", "--profile", "minimal", expected=1)
        check("url and archive flags are mutually exclusive",
              "mutually exclusive" in conflict_archive.stderr and not conflict_prefix.exists(),
              conflict_archive.stderr)
        conflict_offline = boot(
            "bootstrap-url-offline-conflict", "--url", url, "--offline", "--lock", lock,
            "--prefix", conflict_prefix, "--dry-run", "--json", "--profile", "minimal", expected=1)
        check("url and offline flags are mutually exclusive",
              "cannot be combined with --offline" in conflict_offline.stderr
              and not conflict_prefix.exists(), conflict_offline.stderr)

        linked_archive = room / "linked-archive.tar.gz"
        os.symlink(archive, linked_archive)
        linked_prefix = room / "linked-install"
        linked = boot(
            "bootstrap-local-archive-symlink", "--archive", linked_archive, "--lock", lock,
            "--prefix", linked_prefix, "--dry-run", "--json", "--profile", "minimal", expected=1)
        check("local archive symlink is rejected",
              "must not be a symlink" in linked.stderr and not linked_prefix.exists(), linked.stderr)

        local_bad_lock = room / "local-bad.lock"
        write_lock(local_bad_lock, archive.name, "0" * 64, url)
        local_bad_prefix = room / "local-bad-install"
        local_bad = boot(
            "bootstrap-local-bad-checksum", "--archive", archive, "--lock", local_bad_lock,
            "--prefix", local_bad_prefix, "--dry-run", "--json", "--profile", "minimal", expected=1)
        check("local archive checksum failure rejected",
              "SHA-256 verification failed" in local_bad.stderr and not local_bad_prefix.exists(),
              local_bad.stderr)

        channel_lock = room / "channel.lock"
        write_lock(channel_lock, archive.name, sha256(archive), url, channel="beta")
        channel_prefix = room / "channel-install"
        channel_run = boot(
            "bootstrap-nonstable-channel", "--archive", archive, "--lock", channel_lock,
            "--prefix", channel_prefix, "--dry-run", "--json", "--profile", "minimal", expected=1)
        check("non-stable release channel is rejected",
              "channel is not stable" in channel_run.stderr and not channel_prefix.exists(),
              channel_run.stderr)

        no_manifest, no_manifest_lock = prepared("no-manifest", drop=("components.json",))
        no_manifest_prefix = room / "no-manifest-install"
        no_manifest_run = boot(
            "bootstrap-missing-manifest", "--archive", no_manifest, "--lock", no_manifest_lock,
            "--prefix", no_manifest_prefix, "--dry-run", "--json", "--profile", "minimal", expected=1)
        check("archive without component manifest rejected",
              "missing components.json" in no_manifest_run.stderr and not no_manifest_prefix.exists(),
              no_manifest_run.stderr)

        wrong_manifest, wrong_manifest_lock = prepared(
            "wrong-manifest", manifest_override=fake_manifest(version="9.9.9"))
        wrong_manifest_prefix = room / "wrong-manifest-install"
        wrong_manifest_run = boot(
            "bootstrap-manifest-version-mismatch", "--archive", wrong_manifest,
            "--lock", wrong_manifest_lock, "--prefix", wrong_manifest_prefix,
            "--dry-run", "--json", "--profile", "minimal", expected=1)
        check("manifest version mismatch rejected",
              "release manifest version mismatch" in wrong_manifest_run.stderr
              and not wrong_manifest_prefix.exists(), wrong_manifest_run.stderr)

        no_url_lock = room / "local-no-url.lock"
        no_url_lock.write_text(
            "version=0.1.0\nplatform=linux-x86_64-v3\nchannel=stable\n"
            f"archive={archive.name}\nsha256={sha256(archive)}\n"
        )
        no_url_prefix = room / "local-no-url-install"
        no_url = boot(
            "bootstrap-local-lock-without-url", "--archive", archive, "--lock", no_url_lock,
            "--prefix", no_url_prefix, "--dry-run", "--json", "--profile", "minimal")
        check("local archive works from lock without url",
              json.loads(no_url.stdout).get("ok") is True and (no_url_prefix / "harness").is_file(),
              no_url.stdout)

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
                rejected = boot(
                    f"bootstrap-{case_name}", "--url", evil_url, "--lock", evil_lock,
                    "--prefix", evil_prefix, "--yes", "--json", "--profile", "minimal", expected=1)
            finally:
                bad_server.shutdown()
                bad_server.server_close()
            check(f"unsafe archive {case_name} rejected",
                  expected_error in rejected.stderr and not evil_prefix.exists(), rejected.stderr)

        # 5. Installer failure rolls back the previously installed prefix,
        # preserving file contents and modes.
        before_files = tree_snapshot(prefix)
        failing = boot(
            "bootstrap-installer-failure", "--url", url, "--lock", lock, "--prefix", prefix,
            "--yes", "--json", "--profile", "bogus-profile", expected=2)
        after_files = tree_snapshot(prefix)
        check("installer failure leaves previous prefix intact",
              failing.returncode != 0 and after_files == before_files,
              (sorted(before_files.items()), sorted(after_files.items())))
        leftovers = leftover_names(prefix, "trailing-prefix.stage", "trailing-prefix.backup")
        check("rollback leaves no stage or backup directories", leftovers == [], leftovers)

        # 6. Interruption during install restores the previous prefix.
        marker = room / "slow-install-started"
        before_sig = tree_snapshot(prefix)
        interrupt_install("slow", prefix, marker,
                          "interrupt test reached installer execution", "interrupted bootstrap exits nonzero")
        check("interruption restores previous prefix contents and modes", tree_snapshot(prefix) == before_sig)
        leftovers = leftover_names(prefix)
        check("interruption leaves no stage or backup directories", leftovers == [], leftovers)

        # 6b. Interruption of a fresh install removes the partial prefix.
        fresh_marker = room / "fresh-install-started"
        fresh_prefix = room / "fresh-interrupt-install"
        interrupt_install("fresh-slow", fresh_prefix, fresh_marker,
                          "fresh interrupt test reached installer execution",
                          "interrupted fresh bootstrap exits nonzero")
        check("interrupted fresh install removes the partial prefix",
              not fresh_prefix.exists(), sorted(p.name for p in fresh_prefix.parent.iterdir()))
        fresh_leftovers = leftover_names(fresh_prefix)
        check("fresh interruption leaves no stage or backup directories", fresh_leftovers == [], fresh_leftovers)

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
