#!/usr/bin/env python3
"""PTY byte fixtures for host-mediated terminal image emission and grid restoration."""
from __future__ import annotations

import argparse, base64, json, os, re, select, shutil, time
from pathlib import Path

from pty_support import TuiProcess

PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGP4z8AAR0jM/wxDSwIA6TA/wRjsoYgAAAAASUVORK5CYII="
ANSI = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)|\x1b_[^\x1b]*\x1b\\|\x1bP[^\x1b]*\x1b\\")

class Session(TuiProcess):
    def __init__(self, binary: str, protocol: str, regular: bool = False):
        self.root = Path(f"/tmp/harnes-tui-image-{protocol}-{'regular' if regular else 'full'}-{os.getpid()}")
        shutil.rmtree(self.root, ignore_errors=True)
        self.ws = self.root / "workspace"
        self.ws.mkdir(parents=True)
        (self.ws / "pic.png").write_bytes(base64.b64decode(PNG_B64))
        for sub in ("home", "config", "state", "data", "runtime"):
            (self.root / sub).mkdir()
        env = os.environ.copy()
        env.update(
            HOME=str(self.root / "home"),
            XDG_CONFIG_HOME=str(self.root / "config"),
            XDG_STATE_HOME=str(self.root / "state"),
            XDG_DATA_HOME=str(self.root / "data"),
            XDG_RUNTIME_DIR=str(self.root / "runtime"),
            HARNESS_AGENT_DIR=str(self.root / "agent"),
            HARNESS_IMAGE_PROTOCOL=protocol,
            TERM="xterm-256color",
            COLORTERM="truecolor",
        )
        args = [binary, "tui", "--fake"] + (["--regular"] if regular else [])
        super().__init__(args, self.ws, env, cols=100, rows=30)

    def read(self, seconds: float = 0.25) -> bytes:
        start = len(self.out)
        end = time.time() + seconds
        while time.time() < end:
            if select.select([self.fd], [], [], 0.02)[0]:
                try:
                    chunk = os.read(self.fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                self.out.extend(chunk)
        return bytes(self.out[start:])

    def wait_for(self, marker: bytes, timeout: float = 4.0) -> bytes:
        start = len(self.out)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.read(0.05)
            if marker in self.out[start:]:
                return bytes(self.out[start:])
        raise AssertionError(f"marker {marker!r} not observed; tail={bytes(self.out[start:])[-300:]!r}")

    def close(self) -> None:
        self.send(b"/quit\r")
        try:
            self.read(0.15)
        except OSError:
            pass
        super().close()

def run_case(binary: str, protocol: str, out_dir: Path, regular: bool = False) -> dict:
    s = Session(binary, protocol, regular)
    try:
        startup = s.wait_for(b"HarneSSS")
        s.read(0.2)
        command = b"/image --crop pic.png\r" if protocol in ("apc", "sixel") else b"/image pic.png\r"
        s.send(command)
        expect = {
            "apc": b"_Ga=T,f=100",
            "inline": b"]1337;File=inline=1;",
            "sixel": b'\x1bPq"1;1;',
        }[protocol]
        if regular:
            emission = s.read(0.7)
        else:
            emission = s.wait_for(expect)
            s.read(0.25)
        plain_emission = ANSI.sub(b"", emission).decode("utf-8", "replace")
        stem = f"{protocol}{'-regular' if regular else ''}"
        (out_dir / f"{stem}-emission.ansi").write_bytes(emission)
        (out_dir / f"{stem}-emission.txt").write_text(plain_emission, encoding="utf-8")
        s.send(b"/image clear\r")
        clear = s.wait_for(b"image preview cleared", timeout=4.0)
        clear += s.read(0.3)
        (out_dir / f"{stem}-clear.ansi").write_bytes(clear)
        (out_dir / f"{stem}-clear.txt").write_text(ANSI.sub(b"", clear).decode("utf-8", "replace"), encoding="utf-8")
        s.send(b"/quit\r")
        s.close()
        result: dict[str, object] = {
            "protocol": protocol,
            "mode": "regular" if regular else "fullscreen",
            "startup_has_brand": b"HarneSSS" in startup,
            "emission_bytes": len(emission),
            "clear_bytes": len(clear),
        }
        if regular:
            result["checks"] = {
                "suppressed_in_regular": expect not in emission and b"\x1b_Ga=T" not in emission and b"\x1bPq\"1;1;" not in emission,
                "error_notice": "unavailable in regular inline mode" in plain_emission or "unavailable in regular inline mode" in ANSI.sub(b"", clear).decode("utf-8", "replace"),
            }
            return result
        clear_plain = ANSI.sub(b"", clear)
        checks: dict[str, bool] = {
            "protocol_emitted": expect in emission,
            "cursor_save_move": b"\x1b7" in emission and b"\x1b8" in emission,
            "no_unsafe_payload_bytes": (
                (lambda tail: all(byte in (0x07, 0x1B) or 0x20 <= byte <= 0x7E for byte in tail)
                 and b"\x1b]" not in tail and b"\x1b[" not in tail
                 and b"\x00" not in tail and b"\r" not in tail and b"\n" not in tail)
                (emission.split(expect, 1)[1][:4096])
            ),
        }
        if protocol == "apc":
            checks["crop_geometry"] = b"x=0,y=2,w=8,h=4" in emission
            checks["clear_deletes_graphics"] = b"\x1b_Ga=d,d=A\x1b\\" in clear
            checks["clear_restores_grid"] = b"HarneSSS" in clear
            checks["no_remaining_image_emit_after_clear"] = b"_Ga=T,f=100" not in clear
        elif protocol == "inline":
            checks["inline_size"] = b"width=" in emission and b"size=77:" in emission
            checks["clear_line_erase"] = b"\x1b[2K" in clear
            checks["clear_restores_grid"] = b"HarneSSS" in clear
            checks["no_remaining_image_emit_after_clear"] = b"1337;File=inline=1" not in clear
        else:
            checks["sixel_crop"] = b'"1;1;480;240' in emission
            checks["sixel_raster"] = b"#0;2;" in emission and b"\x1b\\" in emission
            checks["clear_line_erase"] = b"\x1b[2K" in clear
            checks["clear_restores_grid"] = b"HarneSSS" in clear
            checks["no_remaining_image_emit_after_clear"] = b'\x1bPq"1;1;' not in clear
        result["checks"] = checks
        return result
    finally:
        try:
            s.close()
        except Exception:
            pass

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("harness")
    ap.add_argument("--out", default="evidence/phase15/tui-image-frames")
    args = ap.parse_args()
    binary = str(Path(args.harness).resolve())
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for protocol in ("apc", "inline", "sixel"):
        results.append(run_case(binary, protocol, out_dir))
    results.append(run_case(binary, "apc", out_dir, regular=True))
    ok = all(all(v for k, v in r["checks"].items()) for r in results)
    summary = {"ok": ok, "frames": results}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
