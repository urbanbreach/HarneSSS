#!/usr/bin/env python3
"""Positive and negative reachability evidence for the optimized core binary."""
import argparse
import hashlib
import json
from pathlib import Path

CORE_LIMIT = 2_097_152
REQUIRED = (
    b"harness/installer/config.json",
    b"--harness-internal-manager-delegate",
    b"HARNESS_MANAGER_DELEGATING=1",
    b"harness-manager output exceeds the delegate limit",
    b"harness.app:harness.app.extension_delegate",
)
FORBIDDEN = (
    b"harness.app:harness.app.installer_defaulted_args",
    b"harness.app:harness.app.parse_installer_default",
    b"harness.app:harness.app.installer_default_error",
    b"harness.app:harness.app.default_backend_kind",
    b"harness.app:harness.app.install_extension_bytes",
    b"harness.manager:harness.manager.catalog_main",
    b"harness.manager:harness.manager.decode_config",
    b"harness.manager:harness.manager.doctor_main",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raw = args.binary.read_bytes()
    missing = [marker.decode() for marker in REQUIRED if marker not in raw]
    linked = [marker.decode() for marker in FORBIDDEN if marker in raw]
    report = {
        "path": str(args.binary),
        "size_bytes": len(raw),
        "size_limit": CORE_LIMIT,
        "size_ok": len(raw) <= CORE_LIMIT,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "required_markers": [marker.decode() for marker in REQUIRED],
        "missing_required_markers": missing,
        "forbidden_markers": [marker.decode() for marker in FORBIDDEN],
        "linked_forbidden_markers": linked,
        "ok": not missing and not linked and len(raw) <= CORE_LIMIT,
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if not report["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
