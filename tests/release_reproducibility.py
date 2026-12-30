#!/usr/bin/env python3
"""Deterministic release archive, lock, manifest, and installer checks.

Builds the release archive twice with bench/release_bundle.sh, verifies both
builds are byte-identical and match release.lock, validates the archive layout
and components.json manifest, and statically validates the POSIX/PowerShell
bootstrap scripts, package-manager templates, and release workflow.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent

CORE_BINARIES = (
    "harness", "harness-runtime", "harness-manager", "harness-acp", "harness-native",
)
HELPER_BINARIES = (
    "harness-find", "harness-find-fd", "harness-json", "harness-json-jq",
    "harness-pick", "harness-pick-fzf", "harness-diff", "harness-web-search",
    "harness-echo", "harness-bimg",
)
OPTIONAL_COMPONENTS = {
    "rpc": "harness-rpc",
    "tool": "harness-tool",
    "codemode": "harness-codemode",
    "tool-echo": "harness-tool-echo",
    "sdk-demo": "harness-sdk-demo",
}
BOOTSTRAP_REQUIRED = (
    "harness", "harness-runtime", "harness-manager", "harness-acp", "harness-native",
    "harness-find", "harness-find-fd", "harness-json", "harness-json-jq",
    "harness-pick", "harness-pick-fzf", "harness-diff", "harness-web-search",
    "harness-echo", "harness-bimg", "components.json", "catalog/SHA256SUMS", "LICENSE",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_lock(path: Path) -> dict:
    values = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "=" not in line:
            raise AssertionError(f"invalid release.lock line: {line!r}")
        key, value = line.split("=", 1)
        if key in values:
            raise AssertionError(f"duplicate release.lock key: {key}")
        values[key] = value
    return values


def run(argv, cwd: Path, timeout: int = 120):
    return subprocess.run(
        [str(part) for part in argv], cwd=str(cwd), capture_output=True, text=True,
        timeout=timeout,
    )


def check_powershell_balance(text: str) -> None:
    """Static delimiter/string/comment balance check for a PowerShell script."""
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if text.startswith("<#", index):
            end = text.find("#>", index + 2)
            if end < 0:
                raise AssertionError("unterminated PowerShell block comment")
            index = end + 2
            continue
        if char == "#":
            end = text.find("\n", index)
            index = length if end < 0 else end + 1
            continue
        if char == "'":
            index += 1
            while index < length:
                if text[index] == "'":
                    if index + 1 < length and text[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            else:
                raise AssertionError("unterminated PowerShell single-quoted string")
            continue
        if char == '"':
            index += 1
            while index < length:
                if text[index] == "`":
                    index += 2
                    continue
                if text[index] == '"':
                    index += 1
                    break
                index += 1
            else:
                raise AssertionError("unterminated PowerShell double-quoted string")
            continue
        if char in "([{":
            stack.append((char, index))
        elif char in ")]}":
            if not stack or stack[-1][0] != pairs[char]:
                raise AssertionError(f"unbalanced PowerShell delimiter {char!r} at offset {index}")
            stack.pop()
        index += 1
    if stack:
        raise AssertionError(f"unclosed PowerShell delimiters: {stack}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    lock_path = project / "release.lock"
    bundle = project / "bench/release_bundle.sh"
    if not lock_path.is_file():
        raise SystemExit(f"missing release lock: {lock_path}")
    if not bundle.is_file():
        raise SystemExit(f"missing release bundle script: {bundle}")

    checks = []
    notes = {}

    def check(name, condition, detail=None):
        if not condition:
            raise AssertionError(f"{name}: {detail!r}")
        checks.append(name)

    lock = read_lock(lock_path)
    for key in ("version", "platform", "channel", "archive", "sha256", "url"):
        check(f"release.lock pins {key}", bool(lock.get(key)), lock)
    version = lock["version"]
    platform = lock["platform"]
    channel = lock["channel"]
    archive_name = lock["archive"]
    expected_sha = lock["sha256"]
    check("release.lock channel is stable", channel == "stable", channel)
    check("release.lock platform is linux-x86_64-v3", platform == "linux-x86_64-v3", platform)
    check("release.lock archive name is conventional",
          archive_name == f"harness-{version}-{platform}.tar.gz", archive_name)
    check("release.lock sha256 is lowercase 64 hex",
          bool(re.fullmatch(r"[0-9a-f]{64}", expected_sha)), expected_sha)
    check("release.lock url names the pinned archive",
          lock["url"].endswith("/" + archive_name) and f"/v{version}/" in lock["url"],
          lock["url"])

    room = Path(tempfile.mkdtemp(prefix="harness-release-repro-"))
    try:
        first = room / archive_name
        second = room / "second" / archive_name
        second.parent.mkdir()
        for label, out in (("first", first), ("second", second)):
            built = run(["sh", bundle, out], project, timeout=240)
            check(f"release bundle build ({label}) exits 0", built.returncode == 0, built.stderr[-1000:])
            check(f"release bundle build ({label}) prints output path",
                  built.stdout.strip() == str(out), built.stdout)
        first_bytes = first.read_bytes()
        second_bytes = second.read_bytes()
        actual_sha = hashlib.sha256(first_bytes).hexdigest()
        check("two release bundle builds are byte-identical", first_bytes == second_bytes,
              (actual_sha, hashlib.sha256(second_bytes).hexdigest()))
        check("release archive digest matches release.lock", actual_sha == expected_sha,
              (actual_sha, expected_sha))

        # Fixed gzip header: no mtime, no embedded filename.
        check("gzip header is fixed (magic, deflate, mtime 0, no filename)",
              first_bytes[:2] == b"\x1f\x8b" and first_bytes[2] == 0x08
              and first_bytes[4:8] == b"\x00\x00\x00\x00"
              and (first_bytes[3] & 0x08) == 0, first_bytes[:10].hex())

        catalog_files = sorted(
            str(path.relative_to(project)).replace(os.sep, "/")
            for path in (project / "catalog").rglob("*") if path.is_file()
        )
        expected_members = sorted([
            *CORE_BINARIES, *HELPER_BINARIES, *OPTIONAL_COMPONENTS.values(),
            "LICENSE", *catalog_files,
        ]) + ["components.json"]
        archive_members = {}
        with tarfile.open(first, "r:gz") as tar:
            members = tar.getmembers()
            names = [member.name for member in members]
            check("archive members follow the deterministic sorted list order",
                  names == expected_members and len(names) == len(set(names)), names)
            check("archive contains exactly the expected release members",
                  sorted(names) == sorted(expected_members), (names, expected_members))
            for member in members:
                check(f"archive member is a regular file: {member.name}",
                      member.isfile() and not member.issym() and not member.islnk(), member.type)
                check(f"archive member metadata fixed: {member.name}",
                      member.mtime == 0 and member.uid == 0 and member.gid == 0,
                      (member.mtime, member.uid, member.gid))
                check(f"archive member mode has no group/other write: {member.name}",
                      (member.mode & 0o022) == 0, oct(member.mode))
                extracted = tar.extractfile(member)
                archive_members[member.name] = extracted.read() if extracted else b""
            for binary in (*CORE_BINARIES, *HELPER_BINARIES, *OPTIONAL_COMPONENTS.values()):
                member = next(m for m in members if m.name == binary)
                check(f"binary member is executable: {binary}", (member.mode & 0o111) != 0, oct(member.mode))
            for metadata in ("LICENSE", "components.json", "catalog/SHA256SUMS"):
                member = next(m for m in members if m.name == metadata)
                check(f"metadata member is non-executable: {metadata}", (member.mode & 0o111) == 0, oct(member.mode))

        manifest = json.loads(archive_members["components.json"])
        check("component manifest format_version is 1", manifest.get("format_version") == 1, manifest)
        check("component manifest version matches lock", manifest.get("version") == version, manifest)
        check("component manifest channel matches lock", manifest.get("channel") == channel, manifest)
        check("component manifest platform matches lock", manifest.get("platform") == platform, manifest)

        components = manifest.get("components", [])
        by_id = {component["id"]: component for component in components}
        expected_component_ids = ["core", "helpers", *OPTIONAL_COMPONENTS.keys(), "catalog", "license"]
        check("component manifest ids and order are deterministic",
              [component["id"] for component in components] == expected_component_ids,
              [component.get("id") for component in components])
        check("core component is required and complete",
              by_id["core"]["kind"] == "core" and by_id["core"]["required"] is True
              and [row["path"] for row in by_id["core"]["files"]] == list(CORE_BINARIES),
              by_id["core"])
        check("helpers component is required and complete",
              by_id["helpers"]["kind"] == "helpers" and by_id["helpers"]["required"] is True
              and [row["path"] for row in by_id["helpers"]["files"]] == list(HELPER_BINARIES),
              by_id["helpers"])
        for component_id, binary in OPTIONAL_COMPONENTS.items():
            component = by_id[component_id]
            check(f"optional component is selectable: {component_id}",
                  component["kind"] == "optional-component" and component["required"] is False
                  and [row["path"] for row in component["files"]] == [binary], component)
        check("catalog component is required and complete",
              by_id["catalog"]["kind"] == "catalog" and by_id["catalog"]["required"] is True
              and [row["path"] for row in by_id["catalog"]["files"]] == catalog_files,
              by_id["catalog"])
        check("license component is required",
              by_id["license"]["kind"] == "license" and by_id["license"]["required"] is True
              and [row["path"] for row in by_id["license"]["files"]] == ["LICENSE"],
              by_id["license"])

        manifest_paths = []
        for component in components:
            for row in component["files"]:
                path = row["path"]
                manifest_paths.append(path)
                check(f"manifest path is safe and present: {path}",
                      isinstance(path, str) and not path.startswith("/")
                      and ".." not in path.split("/") and path in archive_members, path)
                check(f"manifest checksum matches archive: {path}",
                      hashlib.sha256(archive_members[path]).hexdigest() == row["sha256"], row)
                check(f"manifest byte size matches archive: {path}",
                      len(archive_members[path]) == row["bytes"], (len(archive_members[path]), row["bytes"]))
        check("manifest lists every archive file exactly once",
              sorted(manifest_paths) == sorted(name for name in archive_members if name != "components.json"),
              manifest_paths)

        bootstrap_text = (project / "bootstrap.sh").read_text()
        for required in BOOTSTRAP_REQUIRED:
            check(f"bootstrap requires {required}", required in bootstrap_text, required)
        for optional_binary in OPTIONAL_COMPONENTS.values():
            check(f"bootstrap does not require optional component {optional_binary}",
                  optional_binary not in bootstrap_text, optional_binary)

        # Static script syntax/review checks.
        for script in (
            project / "bootstrap.sh",
            project / "bench/release_bundle.sh",
            project / "scripts/packaging/debian/build-deb.sh",
        ):
            syntax = run(["sh", "-n", script], project)
            check(f"POSIX shell syntax: {script.relative_to(project)}",
                  syntax.returncode == 0, syntax.stderr)
        bash = shutil.which("bash")
        if bash:
            pkgbuild = run([bash, "-n", project / "scripts/packaging/aur/PKGBUILD"], project)
            check("PKGBUILD bash syntax", pkgbuild.returncode == 0, pkgbuild.stderr)
        ruby = shutil.which("ruby")
        if ruby:
            formula = run([ruby, "-c", project / "scripts/packaging/homebrew/harness.rb"], project)
            check("Homebrew formula Ruby syntax", formula.returncode == 0, formula.stderr)

        ps1 = (project / "install.ps1").read_text()
        check("install.ps1 requires PowerShell 7", ps1.startswith("#Requires -Version 7.0"))
        check_powershell_balance(ps1)
        checks.append("install.ps1 delimiter/string balance (static review)")
        ps1_required = (
            "Get-FileHash", "SHA256", "SHA-256 verification failed",
            "Assert-AllowedUrl", "127\\.0\\.0\\.1", "MaximumRedirection 0", "-NoProxy",
            "parent traversal", "symlinks, hardlinks, or special files",
            "components.json", "SHA256SUMS", "--no-same-owner",
            "$placed", "$backup", "$installing", "-Offline", "-Archive", "-Lock", "-Prefix",
            "InstallArgs", "$IsLinux", "Architecture]::X64", "channel is not stable",
            "/usr/bin/test", "'-x'", "[StringComparison]::Ordinal",
            "unsupported host platform; only linux-x86_64-v3 release archives are published",
        )
        for token in ps1_required:
            check(f"install.ps1 static review contains {token}", token in ps1, token)
        for forbidden in (
            "Invoke-Expression", "DownloadString", "WebClient", "Start-Process",
            "-SkipCertificateCheck", "-Insecure", "ExecutionPolicy Bypass",
        ):
            check(f"install.ps1 avoids {forbidden}", forbidden not in ps1, forbidden)
        pwsh = shutil.which("pwsh") or shutil.which("powershell")
        notes["powershell_runtime"] = pwsh or "unavailable"
        notes["powershell_verification"] = (
            "runtime available; static review only in this test" if pwsh
            else "unavailable; syntax manually reviewed and statically checked only"
        )

        formula_text = (project / "scripts/packaging/homebrew/harness.rb").read_text()
        check("Homebrew formula pins lock url", f'url "{lock["url"]}"' in formula_text)
        check("Homebrew formula pins lock sha256", f'sha256 "{expected_sha}"' in formula_text)
        check("Homebrew formula pins version", f'version "{version}"' in formula_text)
        check("Homebrew formula is Linux x86_64 with MIT license",
              "depends_on :linux" in formula_text and "depends_on arch: :x86_64" in formula_text
              and 'license "MIT"' in formula_text)
        check("Homebrew formula installs siblings and verifies version",
              'libexec.install Dir["*"]' in formula_text
              and f'assert_match "harness {version}"' in formula_text)
        pkgbuild = (project / "scripts/packaging/aur/PKGBUILD").read_text()
        check("PKGBUILD pins version, archive, url, and sha256",
              f"pkgver={version}" in pkgbuild and f"harness-{version}-{platform}.tar.gz" in pkgbuild
              and lock["url"] in pkgbuild and f"sha256sums=('{expected_sha}')" in pkgbuild)
        check("PKGBUILD only targets x86_64 glibc",
              "arch=('x86_64')" in pkgbuild and "depends=('glibc')" in pkgbuild)
        deb = (project / "scripts/packaging/debian/build-deb.sh").read_text()
        check("Debian build template verifies lock checksum before staging",
              "release.lock" in deb and "SHA-256 verification failed" in deb
              and "dpkg-deb" in deb and "SOURCE_DATE_EPOCH=0" in deb)
        check("Debian build template downloads nothing",
              "curl" not in deb and "wget" not in deb and "Invoke-WebRequest" not in deb)

        workflow_path = project / ".github/workflows/release.yml"
        check("published release workflow exists", workflow_path.is_file(), workflow_path)
        workflow = workflow_path.read_text()
        for token in (
            "'v*'", "startsWith(github.ref, 'refs/tags/v')", "release.lock", "tests/release_reproducibility.py",
            "tests/bootstrap_integration.py", "components.json", "SHA256SUMS",
            "gh release create", "contents: write", "sha256sum -c",
            "id-token: write", "attestations: write", "actions/attest-build-provenance@",
            "subject-path: dist/harness-*.tar.gz", "Require tag ref for workflow_dispatch",
            "workflow_dispatch requires a v* tag ref",
            'sha256sum "$archive" release.lock release-bundle.json components.json > SHA256SUMS',
        ):
            check(f"release workflow contains {token}", token in workflow, token)
        check("release workflow verifies archive digest against release.lock",
              "expected=\"$(sed -n 's/^sha256=//p' release.lock)\"" in workflow
              and 'test "$actual" = "$expected"' in workflow)
        try:
            import yaml  # optional static parse when PyYAML is installed
            parsed = yaml.safe_load(workflow)
            check("release workflow YAML parses", isinstance(parsed, dict) and "jobs" in parsed, parsed)
        except ImportError:
            notes["yaml_parse"] = "PyYAML unavailable; text checks only"

        report = {
            "ok": True,
            "archive": archive_name,
            "archive_sha256": actual_sha,
            "archive_bytes": len(first_bytes),
            "lock_sha256": sha256_file(lock_path),
            "version": version,
            "channel": channel,
            "platform": platform,
            "reproducible": first_bytes == second_bytes,
            "components": [
                {"id": c["id"], "kind": c["kind"], "required": c["required"],
                 "files": [row["path"] for row in c["files"]]}
                for c in components
            ],
            "checks": checks,
            "notes": notes,
        }
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(f"ok: {len(checks)} release reproducibility checks")
        if notes:
            print(f"notes: {json.dumps(notes, sort_keys=True)}")
        return 0
    finally:
        shutil.rmtree(room, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        sys.exit(1)
