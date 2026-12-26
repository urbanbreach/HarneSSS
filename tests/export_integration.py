#!/usr/bin/env python3
"""Headless session export checks (Markdown, JSONL, HTML)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
SOURCE = Path(__file__).resolve().parent.parent


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-export-") as temporary:
        root = Path(temporary)
        ws = root / "ws"
        ws.mkdir()
        (ws / "LICENSE").write_text("MIT\n")
        env = os.environ.copy()
        for key, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
                         ("XDG_STATE_HOME", "state"), ("XDG_DATA_HOME", "data")):
            env[key] = str(root / sub)
            (root / sub).mkdir()
        ask = subprocess.run([str(BIN), "ask", "--json", "--fake", "--session", "demo", "inspect"], cwd=ws, env=env,
                             capture_output=True, timeout=30)
        assert ask.returncode == 0, (ask.returncode, ask.stdout, ask.stderr)
        for fmt, path, needle in (
            ("md", root / "out.md", b"# HarneSSS session export"),
            ("jsonl", root / "out.jsonl", b'"type":"session"'),
            ("html", root / "out.html", b"<!doctype html>"),
        ):
            path.write_text("preexisting")
            result = subprocess.run([str(BIN), "export", "--session", "demo", "--format", fmt, "--output", str(path)],
                                    cwd=ws, env=env, capture_output=True, timeout=30)
            assert result.returncode == 0, (fmt, result.returncode, result.stderr)
            assert result.stderr == b""
            assert (path.stat().st_mode & 0o777) == 0o600
            data = path.read_bytes()
            assert needle in data and b"Done" in data, (fmt, data[:200])
            if fmt == "jsonl":
                rows = [json.loads(line) for line in data.decode().splitlines()]
                assert rows[0]["type"] == "session" and rows[0]["id"] == "demo"
                assert any(row["type"] == "message" and row["role"] == "user" for row in rows)
                assert any(row["type"] == "state" and "pending" in row and "uncertain" in row
                           and "context_summary" in row for row in rows)
        # theme-aware HTML: light and dark palettes differ
        dark_html = (root / "out.html").read_text()
        light_path = root / "light.html"
        result = subprocess.run([str(BIN), "export", "--session", "demo", "--format", "html",
                                 "--theme", "light", "--output", str(light_path)],
                                cwd=ws, env=env, capture_output=True, timeout=30)
        assert result.returncode == 0 and result.stderr == b"", (result.returncode, result.stderr)
        light_html = light_path.read_text()
        assert "background:" in dark_html and "background:" in light_html and dark_html != light_html
        dark_bg = dark_html.split("background:", 1)[1].split(";", 1)[0]
        light_bg = light_html.split("background:", 1)[1].split(";", 1)[0]
        assert dark_bg != light_bg, (dark_bg, light_bg)
        package_theme = SOURCE / "evidence/phase10/theme-fixtures/package-theme.json"
        package_dir = root / "config" / "harness" / "packages" / "theme-pack" / "themes"
        package_dir.mkdir(parents=True)
        (package_dir / "pkg-theme.json").write_bytes(package_theme.read_bytes())
        pkg_path = root / "pkg.html"
        result = subprocess.run([str(BIN), "export", "--session", "demo", "--format", "html",
                                 "--theme", "pkg-theme", "--output", str(pkg_path)],
                                cwd=ws, env=env, capture_output=True, timeout=30)
        assert result.returncode == 0 and result.stderr == b"", (result.returncode, result.stderr)
        pkg_html = pkg_path.read_text()
        pkg_bg = pkg_html.split("background:", 1)[1].split(";", 1)[0]
        assert pkg_bg != dark_bg and pkg_bg != light_bg, (pkg_bg, dark_bg, light_bg)
        # top-level --export CLI path
        flag_out = root / "flag.html"
        result = subprocess.run([str(BIN), "--export", str(flag_out), "--session", "demo",
                                 "--format", "html"], cwd=ws, env=env, capture_output=True, timeout=30)
        assert result.returncode == 0 and result.stderr == b"", (result.returncode, result.stderr)
        assert (flag_out.stat().st_mode & 0o777) == 0o600 and b"<!doctype html>" in flag_out.read_bytes()
        flag_jsonl = root / "flag.jsonl"
        result = subprocess.run([str(BIN), "--export", str(flag_jsonl), "--session", "demo",
                                 "--format", "jsonl"], cwd=ws, env=env, capture_output=True, timeout=30)
        assert result.returncode == 0 and b'"type":"session"' in flag_jsonl.read_bytes()
        missing_session = subprocess.run([str(BIN), "--export", str(root / "bad"), "--format", "md"],
                                         cwd=ws, env=env, capture_output=True, timeout=30)
        assert missing_session.returncode == 2
        # session path form
        session_path = root / "state" / "harness" / "sessions" / "demo"
        out_path = root / "path.html"
        result = subprocess.run([str(BIN), "export", "--session", str(session_path), "--format", "html",
                                 "--output", str(out_path)], cwd=ws, env=env, capture_output=True, timeout=30)
        assert result.returncode == 0 and b"<!doctype html>" in out_path.read_bytes(), (result.returncode, result.stderr)
        # errors
        for args in (["export"], ["export", "--session", "missing", "--format", "md", "--output", str(root / "x")],
                     ["export", "--session", "demo", "--format", "pdf", "--output", str(root / "x")],
                     ["export", "--session", "demo", "--format", "html", "--theme", "does-not-exist",
                      "--output", str(root / "x")],
                     ["export", "--session", "demo", "--format", "html", "--output", str(root / "missing" / "x")]):
            result = subprocess.run([str(BIN), *args], cwd=ws, env=env, capture_output=True, timeout=30)
            assert result.returncode != 0, (args, result.returncode, result.stdout, result.stderr)
    print("ok: export integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
