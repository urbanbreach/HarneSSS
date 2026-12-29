#!/usr/bin/env python3
"""Resolve, verify, and unpack a pinned Blood toolchain for a platform lane.

The platform matrix pins the compiler version and archive name. A non-empty
SHA-256 digest from the matrix or the lane's *_SHA256 environment variable is
mandatory: this script never accepts an unverified download. Use
--toolchain-archive for an already-downloaded archive on an offline host.
"""
import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path


def load_lane(project: Path, name: str) -> dict:
    data = json.loads((project / "scripts/packaging/platform-matrix.json").read_text())
    for lane in data["lanes"]:
        if lane["name"] == name:
            return {"version": data["toolchain_version"], "source": data["source"], "lane": lane}
    raise SystemExit(f"unknown platform lane: {name}")


def normalize_arch(value: str) -> str:
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(value.lower(), value.lower())


def host_matches(lane: dict) -> bool:
    machine = normalize_arch(platform.machine())
    arch_ok = normalize_arch(lane["runtime_arch"]) == machine
    os_ok = (platform.system().lower() == lane["runtime_os"])
    if not (arch_ok and os_ok):
        return False
    termux = bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in os.environ.get("PREFIX", "")
    return termux == bool(lane["termux"])


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def unpack(archive: Path, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                name = member.filename
                if name.startswith("/") or ".." in Path(name).parts:
                    raise SystemExit(f"unsafe toolchain archive member: {name}")
            zf.extractall(dest)
    else:
        with tarfile.open(archive, "r:*") as tf:
            for member in tf.getmembers():
                if member.name.startswith("/") or ".." in Path(member.name).parts:
                    raise SystemExit(f"unsafe toolchain archive member: {member.name}")
                if not (member.isfile() or member.isdir()):
                    raise SystemExit(f"unsafe toolchain archive member type: {member.name}")
            try:
                tf.extractall(dest, filter="data")
            except TypeError:
                tf.extractall(dest)
    binaries = list(dest.rglob("blood")) + list(dest.rglob("blood.exe"))
    binaries = [path for path in binaries if path.is_file()]
    if not binaries:
        raise SystemExit("toolchain archive did not contain a blood executable")
    root = binaries[0].parent
    stores = [path for path in dest.rglob("std-store") if path.is_dir()]
    if not stores:
        raise SystemExit("toolchain archive did not contain std-store")
    # If the executable and std-store are in sibling directories, use the
    # directory that contains both; otherwise return the binary directory.
    for candidate in [root, *root.parents]:
        if (candidate / "std-store").is_dir() and any(
            (candidate / name).exists() for name in ("blood", "blood.exe")
        ):
            return candidate
    return root


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--lane", required=True)
    parser.add_argument("--toolchain-archive", type=Path)
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--print-plan", action="store_true")
    parser.add_argument("--require-host", action="store_true")
    args = parser.parse_args()
    project = args.project.resolve()
    resolved = load_lane(project, args.lane)
    lane = resolved["lane"]
    expected = os.environ.get(lane["toolchain_sha256_env"], "").strip() or lane["toolchain_sha256"].strip()
    plan = {
        "lane": lane["name"],
        "runner": lane["runner"],
        "toolchain_version": resolved["version"],
        "toolchain_archive": lane["toolchain_archive"],
        "pinned_sha256": bool(expected),
        "status": lane["status"],
        "limitation": lane["limitation"],
    }
    if args.print_plan:
        print(json.dumps(plan, indent=2, sort_keys=True))
        return 0
    if args.require_host and not host_matches(lane):
        raise SystemExit(f"lane {lane['name']} does not match this host ({platform.system()} {platform.machine()})")
    if not expected:
        raise SystemExit(
            f"{lane['name']}: pinned toolchain SHA-256 is missing; set {lane['toolchain_sha256_env']} "
            "or fill toolchain_sha256 in scripts/packaging/platform-matrix.json"
        )
    archive_name = lane["toolchain_archive"]
    if not archive_name:
        raise SystemExit(f"{lane['name']}: no toolchain archive is defined for this lane")
    temp = Path(tempfile.mkdtemp(prefix="harness-toolchain-"))
    try:
        if args.toolchain_archive:
            archive = args.toolchain_archive.resolve()
        else:
            archive = temp / archive_name
            url = f"{resolved['source']}/{archive_name}"
            print(f"downloading {url}", file=sys.stderr)
            with urllib.request.urlopen(url, timeout=120) as response, open(archive, "wb") as out:
                shutil.copyfileobj(response, out)
        actual = sha256_file(archive)
        if actual != expected:
            raise SystemExit(f"{lane['name']}: toolchain SHA-256 mismatch: {actual} != {expected}")
        dest = args.dest.resolve() if args.dest else temp / "unpacked"
        root = unpack(archive, dest)
        print(json.dumps({**plan, "toolchain_sha256": actual, "toolchain_root": str(root)}, sort_keys=True))
        github_path = os.environ.get("GITHUB_PATH")
        if github_path:
            with open(github_path, "a", encoding="utf-8") as path_file:
                path_file.write(str(root) + "\n")
        return 0
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
