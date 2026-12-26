#!/usr/bin/env python3
"""Naming audit: tracked text, commit messages, help/version, and TUI branding.

Forbidden product tokens are represented only by SHA-256 digests so this gate
contains no third-party names. Historical external captures in evidence
phases 1-7 are excluded; all new source, fixtures, docs, tests, and commit
messages are scanned.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN = {
    "00d7db78ea92db6430e44f4c925706d022d4decfd0a87c78139c9f2bf79f4bd3",
    "28e174396028f226b3bead259d19749205378d9204ce12fd9b1918ab6032a15d",
    "57de4cf40144bdf7d00010f2f5557a7d642c2b9705309bfade167dd313e2ca93",
    "5d0c0ab127fdea24d94e7e3326b6ceb965ab82ad897f9de1bd6b1a9a23f87578",
    "62f8e1ec095e1857446d403d1431007de8813aea9553a56ccd4552a131b1f297",
    "6956e1dffd6851cfa0b5461772d12f1dd7d22676f5eee2aad3ae7c0b630d5c80",
    "734e3a94257ac4327d7072887ba208f529b6522c544cdc946e84c952d3eef83b",
    "85b42e1702877c851eb7412fe958c8fb447c3207b4798fadab42ea8539046ce1",
    "96a4bc2602655473120fcc571ee3d8cfe5f8801f8038ccc06323d305e323331c",
    "a625159d18da57180b7215e56c4ca20cabf8bcd9b7030c8c460aeed7b5588c6c",
    "d1c012d2c1f4e8ec31a393a3c34ca5ec663e15e5cf51e6fae6c38de2006db471",
    "ebde709e306badca2f843f1ef91c7fb216a99aa4417b32fe911e15acfff8bedd",
}
TOKEN = re.compile(r"[A-Za-z0-9_]+")
BIGRAM_WORDS = re.compile(r"[a-z0-9_-]+")
TEXT_SUFFIXES = {".md", ".txt", ".json", ".jsonl", ".blood", ".py", ".sh", ".c", ".h",
                 ".yml", ".yaml", ".toml", ".lock", ".cfg", ".ini", ".xml", ""}
HISTORICAL = {"phase1", "phase2", "phase3", "phase4", "phase5", "phase6", "phase7"}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def is_binary(data: bytes) -> bool:
    return b"\0" in data[:4096]


def scan_text(label: str, text: str, hits: list[str]) -> None:
    low = text.lower()
    for match in TOKEN.finditer(low):
        start, _end = match.span()
        if start > 0 and low[start - 1] in "._":
            continue
        if digest(match.group(0)) in FORBIDDEN:
            line = text.count("\n", 0, start) + 1
            hits.append(f"{label}:{line}: forbidden token")
    words = BIGRAM_WORDS.findall(low)
    for index in range(len(words) - 1):
        pair = words[index] + " " + words[index + 1]
        if digest(pair) in FORBIDDEN:
            hits.append(f"{label}: forbidden phrase")


def main() -> int:
    project = Path(__file__).resolve().parent.parent
    binary = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else project / "harness"
    hits: list[str] = []
    files = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=project, capture_output=True, check=True).stdout.split(b"\0")
    scanned = 0
    for raw in files:
        if not raw:
            continue
        path = Path(raw.decode())
        if path.name.startswith("harness") or path.suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bin", ".o", ".so", ".a", ".gz", ".tar", ".zip"}:
            continue
        if path.parts and path.parts[0] == "vendor":
            continue
        if path.is_relative_to("evidence") and any(part in HISTORICAL for part in path.parts):
            continue
        # Live reference-tool captures intentionally contain the tools' own
        # help/version output and host-local reference binary paths; they are
        # external benchmark inputs, not HarneSSS source, fixtures, docs, or
        # branding.
        if path.is_relative_to("evidence/phase17/performance/scorecard"):
            continue
        if path.is_relative_to("evidence/phase17/release-gate/startup"):
            continue
        if path.suffix not in TEXT_SUFFIXES and path.name not in {"release.lock", "package.lock", "toolchain.lock"}:
            continue
        full_path = project / path
        if not full_path.is_file():
            continue
        data = full_path.read_bytes()
        if is_binary(data):
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        scanned += 1
        scan_text(str(path), text, hits)

    log = subprocess.run(["git", "log", "--format=%s%n%b"], cwd=project, capture_output=True, text=True)
    scanned += 1
    scan_text("commit-messages", log.stdout, hits)

    version = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=10)
    help_out = subprocess.run([str(binary), "--help"], capture_output=True, text=True, timeout=10)
    for label, out in (("version", version.stdout), ("help", help_out.stdout)):
        scanned += 1
        scan_text(label, out, hits)
    assert version.returncode == 0 and version.stdout.strip() == "harness 0.1.0", version
    assert help_out.returncode == 0 and help_out.stdout.startswith("HarneSSS"), help_out
    draw = (project / "app/ui/draw.blood").read_text()
    run = (project / "app/ui/run.blood").read_text()
    assert "HarneSSS" in draw and "title: \"HarneSSS\"" in run

    if hits:
        for hit in hits[:50]:
            print(f"FAIL: {hit}")
        print(f"naming audit failed: {len(hits)} hit(s) over {scanned} inputs")
        return 1
    print(f"ok: naming audit clean over {scanned} tracked text/commit/CLI inputs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
