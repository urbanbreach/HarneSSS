#!/usr/bin/env python3
"""Verify the Phase 8 contract-v2 draft and required implementation markers."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[3]
MANIFEST = Path(__file__).with_name("contracts-v2.sha256")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require(condition: bool, label: str, failures: list[str]) -> None:
    if condition:
        print(f"ok: {label}")
    else:
        failures.append(label)
        print(f"FAIL: {label}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=PROJECT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    failures: list[str] = []
    manifest_rows = [
        line.strip().split(None, 1)
        for line in MANIFEST.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    for expected, rel in manifest_rows:
        target = project / rel
        require(target.is_file(), f"exists {rel}", failures)
        if target.is_file():
            require(sha256(target) == expected, f"digest {rel}", failures)
    require(len(manifest_rows) >= 1, "manifest entries", failures)

    contracts = (project / "docs/contracts-v2.md").read_text()
    for marker in [
        "# Contract v2",
        "## Core agent v2",
        "## Provider v2",
        "## Session v2",
        "## CLI v2",
        "## ACP v1 compatibility",
        "## Tools v2",
        "## Extension v2 and Code Mode",
        "## MCP v2",
        "## Migration from v1",
        "Retry",
        "Usage",
        "context_summary",
        "summary_upto",
        "--fork",
        "--session-dir",
        "--thinking",
    ]:
        require(marker in contracts, f"contract marker {marker}", failures)

    source_checks = {
        "core/agent/agent.blood": [
            "Retry { attempt",
            "Usage { input",
            "compact_now",
            "context_summary",
            "MAX_PROVIDER_RETRIES",
        ],
        "core/provider/provider.blood": [
            "encode_request_for_thinking",
            "summarize_messages",
            "MAX_TOOL_CALLS_PER_TURN",
            "reasoning_effort",
            "budget_tokens",
        ],
        "core/session/session.blood": ["context_summary", "summary_upto", "model", "thinking", "cwd"],
        "app/ask.blood": [
            "--print",
            "--mode",
            "--fork",
            "--name",
            "--session-dir",
            "--no-session",
            "--continue",
            "assemble_prompt",
        ],
        "app/ui/run.blood": ["Thinking { level", "Compact { instructions", "context_window", "Usage"],
    }
    for rel, markers in source_checks.items():
        text = (project / rel).read_text()
        for marker in markers:
            require(marker in text, f"{rel}: {marker}", failures)

    parity = json.loads((project / "docs/parity.json").read_text())
    require(parity.get("schema_version") == 1, "parity schema_version", failures)
    rows = parity.get("rows", [])
    require(len(rows) >= 60, "parity row count >= 60", failures)
    require(all(row.get("status") in {"pending", "in_progress", "complete", "external"} for row in rows), "parity statuses", failures)

    print(f"summary: {len(manifest_rows)} manifest files, {len(rows)} parity rows, failures={len(failures)}")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps({
            "ok": not failures,
            "manifest_files": len(manifest_rows),
            "parity_rows": len(rows),
            "failures": failures,
        }, indent=2) + "\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
