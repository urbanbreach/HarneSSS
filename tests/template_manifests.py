#!/usr/bin/env python3
"""Template and SDK packaging checks.

Verifies that the shipped extension templates:
- reject zero-hash placeholder manifests,
- pin the exact entry bytes with matching SHA-256 digests,
- are self-contained (no repo-relative SDK imports) and carry runnability
  markers, and
- actually complete a protocol v3 hello/tools/commands/hooks exchange as shipped.

Also checks the TypeScript and Python SDK packaging metadata (npm pack dry-run
and pyproject/wheel import surface when the build tools are available).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates"
ZERO_HASH = "0" * 64
CHECKS: list[str] = []


def check(name: str, condition: bool, detail: object = "") -> None:
    if not condition:
        raise AssertionError(f"check failed: {name}: {detail}")
    CHECKS.append(name)


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def make_frame(row: dict) -> bytes:
    payload = json.dumps(row, separators=(",", ":")).encode("utf-8")
    header = b"HNS1" + bytes([1, 0, 0, 0]) + struct.pack("<Q", len(payload)) + struct.pack("<I", crc32c(payload))
    return header + payload


def read_exact(stream, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = stream.read(count - len(data))
        if not chunk:
            raise AssertionError("unexpected EOF from template sidecar")
        data += chunk
    return data


def recv_frame(stream) -> dict:
    header = read_exact(stream, 20)
    check("template frame magic", header[0:4] == b"HNS1", header[0:4])
    check("template frame version", header[4] == 1, header[4])
    length = struct.unpack("<Q", header[8:16])[0]
    payload = read_exact(stream, length)
    check("template frame crc", crc32c(payload) == struct.unpack("<I", header[16:20])[0])
    return json.loads(payload.decode("utf-8"))


def validate_manifest_pin(manifest: dict, entry_path: Path) -> None:
    pin = manifest.get("sha256")
    if not isinstance(pin, str) or pin == ZERO_HASH or len(pin) != 64:
        raise AssertionError(f"template manifest uses a zero or invalid sha256 placeholder: {pin!r}")
    actual = hashlib.sha256(entry_path.read_bytes()).hexdigest()
    if pin != actual:
        raise AssertionError(f"template manifest sha256 mismatch for {entry_path}: {pin} != {actual}")


def exercise_sidecar(name: str, entry: Path) -> None:
    proc = subprocess.Popen(
        [str(entry)],
        cwd=str(entry.parent),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        def send(row: dict) -> None:
            assert proc.stdin is not None
            proc.stdin.write(make_frame(row))
            proc.stdin.flush()

        send({"version": 1, "id": 0, "capability": "", "operation": "hello", "payload": ""})
        hello = recv_frame(proc.stdout)
        check(f"{name} hello ok", hello.get("ok") is True and hello.get("protocol") == 3, hello)
        capabilities = json.loads(hello["payload"])
        for capability in ("tools", "commands", "hooks"):
            check(f"{name} hello capability {capability}", capability in capabilities, capabilities)

        send({"version": 3, "id": 1, "capability": "tools", "operation": "list", "payload": ""})
        listed = recv_frame(proc.stdout)
        check(f"{name} tools/list ok", listed.get("ok") is True and listed.get("protocol") == 3, listed)
        tools = json.loads(listed["payload"])
        check(f"{name} tools/list echo_text", len(tools) == 1 and tools[0]["name"] == "echo_text", tools)

        send({
            "version": 3,
            "id": 2,
            "capability": "tools",
            "operation": "call",
            "payload": json.dumps({"name": "echo_text", "arguments": {"text": "hi"}}),
        })
        called = recv_frame(proc.stdout)
        check(f"{name} tools/call ok", called.get("ok") is True and called.get("protocol") == 3, called)
        result = json.loads(called["payload"])
        check(f"{name} tools/call text", result["content"][0]["text"] == "template:hi", result)

        send({
            "version": 3,
            "id": 3,
            "capability": "commands",
            "operation": "call",
            "payload": json.dumps({"name": "echo", "arguments": "hi"}),
        })
        command = recv_frame(proc.stdout)
        check(f"{name} commands/call ok", command.get("ok") is True, command)
        handled = json.loads(command["payload"])
        check(
            f"{name} commands/call prompt",
            handled.get("action") == "prompt" and handled.get("text") == "template prompt: hi",
            handled,
        )

        send({
            "version": 3,
            "id": 4,
            "capability": "hooks",
            "operation": "input",
            "payload": json.dumps({"text": "deny"}),
        })
        hook = recv_frame(proc.stdout)
        check(f"{name} hooks ok", hook.get("ok") is True, hook)
        hook_result = json.loads(hook["payload"])
        expected_action = "allow" if name == "blood" else "deny"
        check(f"{name} hooks action", hook_result.get("action") == expected_action, hook_result)

        assert proc.stdin is not None
        proc.stdin.close()
        status = proc.wait(timeout=5)
        check(f"{name} clean exit", status == 0, status)
    except Exception:
        proc.kill()
        try:
            _out, err = proc.communicate(timeout=2)
        except Exception:
            err = b""
        raise AssertionError(f"{name} sidecar exchange failed; stderr={err[-2000:]!r}") from None


def check_templates() -> None:
    # Zero-hash placeholders must be rejected by the pin validator itself.
    with tempfile.TemporaryDirectory(prefix="harness-template-pin") as temp_dir:
        fake_entry = Path(temp_dir) / "entry"
        fake_entry.write_bytes(b"#!/bin/sh\necho hi\n")
        try:
            validate_manifest_pin({"sha256": ZERO_HASH}, fake_entry)
        except AssertionError:
            CHECKS.append("zero-hash manifest rejected")
        else:
            raise AssertionError("zero-hash manifest was accepted")

    ts_dir = TEMPLATES / "ts-plugin"
    py_dir = TEMPLATES / "python-plugin"
    blood_dir = TEMPLATES / "blood-plugin"

    for name, directory in (("ts", ts_dir), ("python", py_dir), ("blood", blood_dir)):
        manifest_path = directory / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        entry = directory / manifest["entry_point"]
        check(f"{name} manifest api_version 3", manifest.get("api_version") == 3, manifest)
        check(f"{name} manifest entry exists", entry.is_file(), entry)
        validate_manifest_pin(manifest, entry)
        CHECKS.append(f"{name} manifest hash matches entry")
        check(f"{name} manifest commands", [c["name"] for c in manifest.get("commands", [])] == ["echo"], manifest)
        check(f"{name} manifest hooks", [h["event"] for h in manifest.get("hooks", [])] == ["input"], manifest)
        check(f"{name} entry executable", os.access(entry, os.X_OK), entry)

    ts_text = (ts_dir / "index.mjs").read_text()
    check("ts template node shebang", ts_text.startswith("#!/usr/bin/env node"))
    check("ts template inline framing", "HNS1" in ts_text and "crc32c" in ts_text and "PROTOCOL_V3 = 3" in ts_text)
    check("ts template self-contained", "sdk/typescript" not in ts_text and "import " not in ts_text)

    py_text = (py_dir / "index.py").read_text()
    check("python template python shebang", py_text.startswith("#!/usr/bin/env python3"))
    check("python template inline framing", "HNS1" in py_text and "crc32c" in py_text and "PROTOCOL_V3 = 3" in py_text)
    check(
        "python template self-contained",
        "harness_ext" not in py_text and "sdk/python" not in py_text and "sys.path" not in py_text,
    )

    blood_text = (blood_dir / "main.blood").read_text()
    blood_pkg = (blood_dir / "package.blood").read_text()
    check("blood template serve_main_v3", "harness.extension.serve_main_v3(" in blood_text)
    check(
        "blood template checkout deps",
        '"../../frame"' in blood_pkg and '"../../extension"' in blood_pkg and '"../../sdk/ext"' in blood_pkg,
        blood_pkg,
    )
    blood_entry = blood_dir / "bin/template-plugin"
    check(
        "blood template binary runnable",
        blood_entry.is_file() and os.access(blood_entry, os.X_OK) and blood_entry.stat().st_size > 0,
    )

    exercise_sidecar("ts", ts_dir / "index.mjs")
    exercise_sidecar("python", py_dir / "index.py")
    exercise_sidecar("blood", blood_entry)


def check_typescript_package() -> None:
    package_dir = ROOT / "sdk/typescript"
    package = json.loads((package_dir / "package.json").read_text())
    check("ts package name", package.get("name") == "@harness/extension-sdk", package)
    check("ts package publishConfig", package.get("publishConfig") == {"access": "public"}, package)
    repository = package.get("repository", {})
    check(
        "ts package repository",
        repository.get("type") == "git"
        and repository.get("url", "").endswith("HarneSSS.git")
        and repository.get("directory") == "sdk/typescript",
        repository,
    )
    check("ts package files cleanup", package.get("files") == ["index.js", "index.d.ts", "README.md"], package)
    check("ts package self-test excluded from files", "self-test.mjs" not in package.get("files", []))

    npm = shutil.which("npm")
    if not npm:
        CHECKS.append("ts npm pack skipped (npm unavailable)")
        return
    result = subprocess.run(
        [npm, "pack", "--dry-run", "--json", "--ignore-scripts"],
        cwd=str(package_dir),
        capture_output=True,
        text=True,
        timeout=60,
    )
    check("ts npm pack dry-run", result.returncode == 0, result.stderr[-1000:])
    packed = json.loads(result.stdout)
    check("ts npm pack single entry", isinstance(packed, list) and len(packed) == 1, packed)
    packed_paths = {item["path"] for item in packed[0]["files"]}
    for expected in ("package.json", "index.js", "index.d.ts", "README.md"):
        check(f"ts npm pack includes {expected}", expected in packed_paths, sorted(packed_paths))
    check("ts npm pack excludes self-test", "self-test.mjs" not in packed_paths, sorted(packed_paths))


def check_python_package() -> None:
    package_dir = ROOT / "sdk/python"
    pyproject_path = package_dir / "pyproject.toml"
    try:
        import tomllib
    except ImportError:  # pragma: no cover - Python < 3.11 fallback
        try:
            import tomli as tomllib  # type: ignore[no-redef]
        except ImportError:
            CHECKS.append("python pyproject check skipped (no TOML parser)")
            return
    pyproject = tomllib.loads(pyproject_path.read_text())
    project = pyproject.get("project", {})
    check("python project name", project.get("name") == "harness-extension-sdk", project)
    check("python project version", project.get("version") == "0.1.0", project)
    check("python project readme", project.get("readme") == "README.md" and (package_dir / "README.md").is_file())
    check("python project license", project.get("license") == {"text": "MIT"}, project.get("license"))
    check("python project requires-python", project.get("requires-python") == ">=3.8", project)
    check("python project authors", bool(project.get("authors")), project.get("authors"))
    check("python project keywords", bool(project.get("keywords")), project.get("keywords"))
    check("python project classifiers", any("MIT" in c for c in project.get("classifiers", [])), project.get("classifiers"))
    urls = project.get("urls", {})
    check("python project urls", "Repository" in urls and "Homepage" in urls, urls)
    check("python project dependencies", project.get("dependencies") == [], project.get("dependencies"))
    setuptools_config = pyproject.get("tool", {}).get("setuptools", {})
    check("python py-modules surface", setuptools_config.get("py-modules") == ["harness_ext"], setuptools_config)

    init_text = (package_dir / "__init__.py").read_text()
    check("python init exports __all__", "__all__" in init_text and "harness_ext" in init_text)
    init_result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sdk.python as sdk, sdk.python.harness_ext as mod, json; "
            "assert sdk.define_extension is mod.define_extension; "
            "assert sdk.serve is mod.serve; "
            "assert list(sdk.__all__) == list(mod.__all__); "
            "assert sdk.__version__ == '0.1.0'; "
            "print('ok')",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    check("python repo import surface", init_result.returncode == 0 and init_result.stdout.strip() == "ok", init_result.stderr[-1000:])

    pip = shutil.which("pip") or shutil.which("pip3")
    if not pip:
        CHECKS.append("python wheel build skipped (pip unavailable)")
        return
    with tempfile.TemporaryDirectory(prefix="harness-sdk-wheel") as wheel_dir:
        wheel_root = Path(wheel_dir)
        source_copy = wheel_root / "source"
        shutil.copytree(
            package_dir,
            source_copy,
            ignore=shutil.ignore_patterns("__pycache__", "build", "dist", "*.egg-info"),
        )
        build = subprocess.run(
            [pip, "wheel", str(source_copy), "--no-deps", "-w", wheel_dir],
            capture_output=True,
            text=True,
            timeout=180,
        )
        check("python wheel build", build.returncode == 0, build.stderr[-1500:])
        wheels = list(Path(wheel_dir).glob("*.whl"))
        check("python wheel created", len(wheels) == 1, wheels)
        import zipfile

        with zipfile.ZipFile(wheels[0]) as archive:
            names = archive.namelist()
            check("python wheel contains harness_ext", "harness_ext.py" in names or "harness_ext/__init__.py" in names, names)
            metadata_names = [name for name in names if name.endswith(".dist-info/METADATA")]
            check("python wheel metadata present", len(metadata_names) == 1, names)
            metadata = archive.read(metadata_names[0]).decode("utf-8")
            check("python wheel metadata name", "Name: harness-extension-sdk" in metadata, metadata[:1000])
            check("python wheel metadata version", "Version: 0.1.0" in metadata, metadata[:1000])
            check("python wheel metadata author", "Author: HarneSSS contributors" in metadata or "Author-email" in metadata, metadata[:1000])
            check("python wheel metadata keywords", "Keywords:" in metadata, metadata[:1000])
            check("python wheel metadata classifier", "License :: OSI Approved :: MIT License" in metadata, metadata[:1000])
            check("python wheel metadata url", "Project-URL: Repository, https://github.com/urbanbreach/HarneSSS" in metadata, metadata[:1000])
            extracted = Path(wheel_dir) / "extracted"
            archive.extractall(extracted)
        wheel_import = subprocess.run(
            [
                sys.executable,
                "-c",
                "import harness_ext; assert callable(harness_ext.define_extension); "
                "assert callable(harness_ext.serve); assert 'define_extension' in harness_ext.__all__; print('ok')",
            ],
            cwd=str(extracted),
            capture_output=True,
            text=True,
            timeout=30,
        )
        check("python wheel import surface", wheel_import.returncode == 0 and wheel_import.stdout.strip() == "ok", wheel_import.stderr[-1000:])


def main() -> int:
    check_templates()
    check_typescript_package()
    check_python_package()
    print(f"ok: {len(CHECKS)} template/SDK packaging checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
