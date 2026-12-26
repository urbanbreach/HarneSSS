#!/usr/bin/env python3
"""Verify the vendored pure-Blood Psychoscript pin and package.lock dependency."""
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "vendor", "psychoscript", "src")
MANIFEST = os.path.join(ROOT, "evidence", "phase13", "psychoscript-pin.json")
VENDOR_PACKAGE = os.path.join(ROOT, "vendor", "psychoscript", "package.blood")
LOCK = os.path.join(ROOT, "package.lock")

failures = []
checks = 0


def check(name, condition, detail=""):
    global checks
    checks += 1
    if not condition:
        failures.append((name, detail))


def tree_digest(only_tests):
    digest = hashlib.sha256()
    files = 0
    total = 0
    for dirpath, _, names in os.walk(SRC):
        for name in sorted(names):
            is_test = name.endswith("_tests.blood")
            if only_tests != is_test:
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, SRC)
            with open(path, "rb") as handle:
                data = handle.read()
            files += 1
            total += len(data)
            digest.update(rel.encode())
            digest.update(b"\0")
            digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest(), files, total


with open(MANIFEST, encoding="utf-8") as handle:
    manifest = json.load(handle)

source_sha, source_files, source_bytes = tree_digest(False)
test_sha, test_files, test_bytes = tree_digest(True)

check("source digest", source_sha == manifest["source"]["sha256"], source_sha)
check("source file count", source_files == manifest["source"]["files"], str(source_files))
check("source bytes", source_bytes == manifest["source"]["bytes"], str(source_bytes))
check("test digest", test_sha == manifest["tests"]["sha256"], test_sha)
check("test file count", test_files == manifest["tests"]["files"], str(test_files))
check("test bytes", test_bytes == manifest["tests"]["bytes"], str(test_bytes))

with open(VENDOR_PACKAGE, encoding="utf-8") as handle:
    vendor_package = handle.read()
check("vendor caps empty", "caps: []" in vendor_package, vendor_package)
check("vendor no FFI allowance", "allow_ffi" not in vendor_package, vendor_package)
check("vendor regex dependency", 'name: "regex"' in vendor_package, vendor_package)

with open(LOCK, encoding="utf-8") as handle:
    lock_text = handle.read()
lock_match = re.search(
    r'LockedDep\s*\{\s*name:\s*"regex"(.*?)\n\s*\}', lock_text, re.DOTALL
)
lock_block = lock_match.group(1) if lock_match else ""
expected = manifest["package_lock"]
check("lock regex present", bool(lock_match))
check("lock ref", f'ref: "{expected["ref"]}"' in lock_block, lock_block)
check("lock commit", f'commit: "{expected["commit"]}"' in lock_block, lock_block)
check("lock hash", f'hash: "{expected["hash"]}"' in lock_block, lock_block)
check("lock path", f'path: "{expected["path"]}"' in lock_block, lock_block)

ffi_markers = []
for dirpath, _, names in os.walk(SRC):
    for name in sorted(names):
        if name.endswith("_tests.blood") or not name.endswith(".blood"):
            continue
        path = os.path.join(dirpath, name)
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        for marker in ("@ffi", "extern fn"):
            if marker in text:
                ffi_markers.append((os.path.relpath(path, ROOT), marker))
check("source has no FFI markers", not ffi_markers, str(ffi_markers))

print(json.dumps({
    "ok": not failures,
    "checks": checks,
    "failures": [{"name": name, "detail": detail} for name, detail in failures],
    "source": {"sha256": source_sha, "files": source_files, "bytes": source_bytes},
    "tests": {"sha256": test_sha, "files": test_files, "bytes": test_bytes},
    "commit": manifest["upstream"]["commit"],
}, indent=2))
sys.exit(1 if failures else 0)
