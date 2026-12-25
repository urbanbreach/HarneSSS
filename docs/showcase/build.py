#!/usr/bin/env python3
"""Build HarneSSS showcase images and video from real PTY captures.

Requires: tmux, Pillow, ffmpeg, and JetBrains Mono Nerd Font.
No network or model call: the TUI uses the deterministic --fake provider; CLI
commands run against a temporary toy workspace and an isolated HOME/XDG.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "showcase"
HARNESS = ROOT / "harness"
FONT_REGULAR = "/usr/share/fonts/TTF/JetBrainsMonoNerdFont-Regular.ttf"
FONT_BOLD = "/usr/share/fonts/TTF/JetBrainsMonoNerdFont-Bold.ttf"
SOCKET = f"harnes-showcase-{__import__('os').getpid()}"

DEFAULT_FG = (222, 226, 231)
DEFAULT_BG = (15, 18, 22)
PALETTE = [
    (20, 22, 27), (232, 96, 91), (111, 191, 115), (229, 192, 123),
    (97, 175, 239), (198, 120, 221), (86, 182, 194), (222, 226, 231),
    (115, 120, 127), (255, 123, 114), (152, 195, 121), (229, 192, 123),
    (97, 175, 239), (198, 120, 221), (86, 182, 194), (255, 255, 255),
]
ANSI_RE = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])|\x1b(?:\([A-Za-z0-9]|.)")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def blend(fg, bg, alpha):
    return tuple(int(round(fg[i] * alpha + bg[i] * (1 - alpha))) for i in range(3))


@dataclass
class Style:
    fg: tuple[int, int, int] | None = None
    bg: tuple[int, int, int] | None = None
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False


def apply_sgr(style: Style, params: list[int]) -> Style:
    s = style
    if not params:
        params = [0]
    i = 0
    while i < len(params):
        p = params[i]
        if p == 0:
            s = Style()
        elif p == 1:
            s.bold = True
        elif p == 2:
            s.dim = True
        elif p == 3:
            s.italic = True
        elif p == 4:
            s.underline = True
        elif p == 7:
            s.reverse = True
        elif p == 22:
            s.bold = False
            s.dim = False
        elif p == 23:
            s.italic = False
        elif p == 24:
            s.underline = False
        elif p == 27:
            s.reverse = False
        elif 30 <= p <= 37:
            s.fg = PALETTE[p - 30]
        elif 90 <= p <= 97:
            s.fg = PALETTE[p - 90 + 8]
        elif 40 <= p <= 47:
            s.bg = PALETTE[p - 40]
        elif 100 <= p <= 107:
            s.bg = PALETTE[p - 100 + 8]
        elif p == 39:
            s.fg = None
        elif p == 49:
            s.bg = None
        elif p in (38, 48) and i + 1 < len(params):
            target_fg = p == 38
            mode = params[i + 1]
            if mode == 2 and i + 4 < len(params):
                rgb = (params[i + 2], params[i + 3], params[i + 4])
                if target_fg:
                    s.fg = rgb
                else:
                    s.bg = rgb
                i += 4
            elif mode == 5 and i + 2 < len(params):
                idx = params[i + 2]
                if idx < 16:
                    rgb = PALETTE[idx]
                else:
                    r, g, b = idx // 36, (idx // 6) % 6, idx % 6
                    rgb = (0 if r == 0 else 55 + r * 40, 0 if g == 0 else 55 + g * 40, 0 if b == 0 else 55 + b * 40)
                if target_fg:
                    s.fg = rgb
                else:
                    s.bg = rgb
                i += 2
        i += 1
    return s


def line_runs(line: str):
    """Yield (column, text, Style) runs from a captured ANSI line."""
    style = Style()
    col = 0
    pos = 0
    for match in ANSI_RE.finditer(line):
        if match.start() > pos:
            text = line[pos:match.start()]
            if text:
                yield col, text, style
                col += len(text)
        token = match.group(0)
        if match.group(2) == "m":
            raw = match.group(1) or ""
            if raw.startswith("?"):
                pass
            else:
                parts = [int(x) if x else 0 for x in raw.split(";")]
                style = apply_sgr(style, parts)
        pos = match.end()
    if pos < len(line):
        text = line[pos:]
        if text:
            yield col, text, style


def make_font(size: int, bold: bool = False):
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REGULAR, size)


def render_terminal(ansi: str, *, title: str, cols: int, rows: int, font_size: int = 18, footer: str | None = None, even: bool = False) -> Image.Image:
    font = make_font(font_size)
    bold = make_font(font_size, bold=True)
    cell_w = font.getlength("M")
    ascent, descent = font.getmetrics()
    line_h = max(1, int(round(font_size * 1.38)))
    pad_x = 26
    pad_top = 18
    pad_bottom = 20
    chrome_h = 46
    margin = 18
    text_w = int(round(cols * cell_w))
    width = margin * 2 + pad_x * 2 + text_w
    height = margin * 2 + chrome_h + pad_top + rows * line_h + pad_bottom + (16 if footer else 0)
    if even:
        width += width % 2
        height += height % 2
    img = Image.new("RGB", (width, height), (8, 11, 15))
    draw = ImageDraw.Draw(img)
    left, top, right, bottom = margin, margin, width - margin, height - margin
    radius = 16
    try:
        draw.rounded_rectangle((left, top, right, top + chrome_h + radius), radius=radius, fill=(23, 29, 36), corners=(True, True, False, False))
        draw.rounded_rectangle((left, top + chrome_h - radius, right, bottom), radius=radius, fill=DEFAULT_BG, corners=(False, False, True, True))
        draw.rectangle((left, top + chrome_h, right, top + chrome_h + radius), fill=DEFAULT_BG)
    except TypeError:
        draw.rounded_rectangle((left, top, right, bottom), radius=radius, fill=DEFAULT_BG)
        draw.rounded_rectangle((left, top, right, top + chrome_h), radius=radius, fill=(23, 29, 36))
    # title bar
    for i, color in enumerate(((232, 96, 91), (229, 192, 123), (111, 191, 115))):
        cx, cy = left + 24 + i * 20, top + chrome_h // 2
        draw.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=color)
    title_font = make_font(max(11, font_size - 4))
    small_font = make_font(max(10, font_size - 5))
    draw.text((left + 92, top + chrome_h // 2), title, font=title_font, fill=(160, 170, 181), anchor="lm")
    badge = "real PTY capture"
    badge_w = draw.textlength(badge, font=small_font)
    bx = right - 22 - badge_w
    draw.rounded_rectangle((bx - 12, top + 11, bx + badge_w + 12, top + chrome_h - 11), radius=9, fill=(31, 39, 48))
    draw.text((bx, top + chrome_h // 2), badge, font=small_font, fill=(137, 148, 160), anchor="lm")
    # subtle border
    draw.rounded_rectangle((left, top, right, bottom), radius=radius, outline=(45, 54, 64), width=1)
    # terminal content
    term_x = left + pad_x
    term_y = top + chrome_h + pad_top
    # Background clip for terminal body
    draw.rectangle((left + 2, top + chrome_h, right - 2, bottom - 2), fill=DEFAULT_BG)
    lines = ansi.rstrip("\n").split("\n")
    # Strip a trailing empty line produced by capture if it exceeds rows.
    if len(lines) > rows:
        lines = lines[:rows]
    lines += [""] * (rows - len(lines))
    for row, line in enumerate(lines):
        y_top = term_y + row * line_h
        baseline_y = y_top + (line_h - (ascent + descent)) // 2
        for col, text, style in line_runs(line):
            if col >= cols or not text:
                continue
            text = text[: max(0, cols - col)]
            fg = style.fg or DEFAULT_FG
            bg = style.bg or DEFAULT_BG
            if style.reverse:
                fg, bg = bg, fg
            if style.dim:
                fg = blend(fg, bg, 0.72)
            x0 = int(round(term_x + col * cell_w))
            x1 = int(round(term_x + (col + len(text)) * cell_w))
            if bg != DEFAULT_BG:
                draw.rectangle((x0, y_top, x1, y_top + line_h), fill=bg)
            if text.strip():
                draw.text((x0, baseline_y), text, font=(bold if style.bold else font), fill=fg)
            if style.underline:
                draw.line((x0, y_top + line_h - 3, x1, y_top + line_h - 3), fill=fg, width=1)
    if footer:
        draw.text((term_x, bottom - 18), footer, font=small_font, fill=(115, 124, 135), anchor="lm")
    return img


def tmux(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["tmux", "-L", SOCKET, *args], capture_output=True, text=True, timeout=30)


def tmux_ok(*args: str) -> str:
    result = tmux(*args)
    if result.returncode != 0:
        raise RuntimeError(f"tmux {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def make_demo_dirs(prefix: str):
    temp = Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))
    ws = temp / "ws"
    ws.mkdir()
    (ws / "LICENSE").write_text("MIT\n")
    (ws / "README.md").write_text("# Demo project\n\nA small Blood project.\n")
    (ws / "greet.blood").write_text('pub fn greet() -> str { "hello" }\n')
    (ws / "notes.md").write_text("# Notes\n\nShowcase workspace.\n")
    for sub in ("home", "config", "state", "cache", "tmp"):
        (temp / sub).mkdir()
    return temp, ws


def env_args(temp: Path, extra: dict[str, str] | None = None) -> list[str]:
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": str(temp / "home"),
        "XDG_CONFIG_HOME": str(temp / "config"),
        "XDG_STATE_HOME": str(temp / "state"),
        "XDG_CACHE_HOME": str(temp / "cache"),
        "TMPDIR": str(temp / "tmp"),
        "HARNESS_THEME": "dark",
    }
    if extra:
        env.update(extra)
    return [f"{k}={v}" for k, v in env.items()]


def capture(session: str, rows: int) -> dict:
    raw = tmux_ok("capture-pane", "-p", "-e", "-t", session)
    plain = strip_ansi(raw)
    return {
        "ansi": raw,
        "plain": plain,
        "hash": hashlib.sha256(plain.encode()).hexdigest(),
    }


def capture_tui(cols: int = 100, rows: int = 24):
    temp, ws = make_demo_dirs("harnes-showcase-tui-")
    session = "tui"
    command = ["/usr/bin/env", "-i", *env_args(temp), str(HARNESS), "tui", "--fake", "--session", "showcase"]
    tmux_ok("-f", "/dev/null", "new-session", "-d", "-s", session, "-x", str(cols), "-y", str(rows), "-c", str(ws), *command)
    frames: dict[str, dict] = {}
    sequence: list[tuple[str, float, str]] = []
    try:
        deadline = time.time() + 5
        while time.time() < deadline:
            frame = capture(session, rows)
            if "HarneSSS" in frame["plain"]:
                frames["initial"] = frame
                break
            time.sleep(0.05)
        if "initial" not in frames:
            raise RuntimeError("TUI did not start")
        sequence.append(("initial", 0.9, "harness tui --fake"))

        typed = ""
        for ch in "inspect":
            tmux_ok("send-keys", "-t", session, "-l", ch)
            typed += ch
            time.sleep(0.06)
            frame = capture(session, rows)
            key = f"typed-{len(typed)}"
            frames[key] = frame
            sequence.append((key, 0.085, "harness tui --fake — typing"))
        tmux_ok("send-keys", "-t", session, "Enter")
        seen = set()
        response_keys: list[str] = []
        deadline = time.time() + 1.4
        while time.time() < deadline:
            frame = capture(session, rows)
            if frame["hash"] not in seen:
                seen.add(frame["hash"])
                key = f"response-{len(response_keys)}"
                frames[key] = frame
                response_keys.append(key)
            if "Done" in frame["plain"] and "MIT" in frame["plain"]:
                time.sleep(0.15)
                final = capture(session, rows)
                if final["hash"] not in seen:
                    key = f"response-{len(response_keys)}"
                    frames[key] = final
                    response_keys.append(key)
                break
            time.sleep(0.015)
        if not response_keys:
            raise RuntimeError("TUI response did not render")
        for key in response_keys:
            sequence.append((key, 0.16 if key != response_keys[-1] else 2.4, "harness tui --fake — inspect"))
        last_response = response_keys[-1]
        frames["response"] = frames[last_response]

        tmux_ok("send-keys", "-t", session, "-l", "/help")
        time.sleep(0.1)
        tmux_ok("send-keys", "-t", session, "Enter")
        time.sleep(0.35)
        frames["help"] = capture(session, rows)
        sequence.append(("help", 2.4, "harness tui --fake — /help"))

        tmux_ok("send-keys", "-t", session, "-l", "/pick")
        time.sleep(0.1)
        tmux_ok("send-keys", "-t", session, "Enter")
        time.sleep(0.35)
        frames["picker"] = capture(session, rows)
        sequence.append(("picker", 1.5, "harness tui --fake — /pick"))
        tmux_ok("send-keys", "-t", session, "-l", "gr")
        time.sleep(0.25)
        frames["picker-filtered"] = capture(session, rows)
        sequence.append(("picker-filtered", 2.5, "harness tui --fake — /pick gr"))
        frames["typing-last"] = frames["typed-7"]
        tmux_ok("send-keys", "-t", session, "Escape")
        time.sleep(0.15)
    finally:
        tmux("kill-session", "-t", session)
        shutil.rmtree(temp, ignore_errors=True)
    return frames, sequence


def capture_cli(cols: int = 110, rows: int = 32):
    temp, ws = make_demo_dirs("harnes-showcase-cli-")
    session = "cli"
    (ws / "harness").symlink_to(HARNESS)
    script = temp / "demo.sh"
    script.write_text(
        "#!/bin/bash\n"
        f"cd {ws}\n"
        "prompt() { printf '\\033[1;38;2;232;96;91m$\\033[0m \\033[1;38;2;222;226;231m%s\\033[0m\\n' \"$1\"; }\n"
        "prompt 'harness install --yes --json --profile recommended >/dev/null'\n"
        "./harness install --yes --json --profile recommended >/dev/null\n"
        "printf '\\033[38;2;111;191;115m# demo setup: isolated HOME/XDG, toy workspace\\033[0m\\n\\n'\n"
        "prompt 'harness --version'\n"
        "./harness --version\n"
        "printf '\\n'\n"
        "prompt \"harness doctor --json | jq -c '{ok, profile, tools: [.tools[].tool]}'\"\n"
        "./harness doctor --json | jq -c '{ok, profile, tools: [.tools[].tool]}'\n"
        "printf '\\n'\n"
        "prompt \"harness status --json | jq '{version, runtime, capabilities: .installer.capabilities}'\"\n"
        "./harness status --json | jq '{version, runtime, capabilities: .installer.capabilities}'\n"
        "printf '\\n'\n"
        "prompt 'harness search --workspace \"$PWD\" --pattern \"fn greet\" --backend native --yes --json | jq -c ...'\n"
        "./harness search --workspace \"$PWD\" --pattern 'fn greet' --backend native --yes --json | jq -c '{matches: [.matches[] | \"\\(.path):\\(.line)  \\(.text)\"]}'\n"
        "printf '\\n'\n"
        "prompt 'harness find --workspace \"$PWD\" --pattern greet --backend native --yes --json'\n"
        "./harness find --workspace \"$PWD\" --pattern greet --backend native --yes --json\n"
        "printf '\\n'\n"
        "prompt 'harness ask --json --fake inspect'\n"
        "./harness ask --json --fake inspect\n"
        "printf '\\033[1;38;2;111;191;115m✓ ok\\033[0m\\n'\n"
    )
    script.chmod(0o755)
    command = ["/usr/bin/env", "-i", *env_args(temp), "/bin/bash", "-c", f"/bin/bash {script}; sleep 20"]
    tmux_ok("-f", "/dev/null", "new-session", "-d", "-s", session, "-x", str(cols), "-y", str(rows), "-c", str(ws), *command)
    try:
        deadline = time.time() + 10
        frame = None
        while time.time() < deadline:
            frame = capture(session, rows)
            if "✓ ok" in frame["plain"]:
                time.sleep(0.15)
                frame = capture(session, rows)
                break
            time.sleep(0.05)
        if frame is None or "✓ ok" not in frame["plain"]:
            frame = capture(session, rows)
            raise RuntimeError(f"CLI demo did not finish:\n{frame['plain']}")
        lines = frame["plain"].rstrip("\n").split("\n")
        while lines and not lines[-1].strip():
            lines.pop()
        (OUT / "cli-transcript.txt").write_text("\n".join(lines) + "\n")
        return frame, len(lines)
    finally:
        tmux("kill-session", "-t", session)
        shutil.rmtree(temp, ignore_errors=True)


def build_gif_and_mp4(frames: dict[str, dict], sequence: list[tuple[str, float, str]], cols: int, rows: int):
    renders: dict[str, Image.Image] = {}
    for key, _, title in sequence:
        if key not in renders:
            renders[key] = render_terminal(frames[key]["ansi"], title=title, cols=cols, rows=rows, font_size=15, even=True)
    gif_frames: list[Image.Image] = []
    durations: list[int] = []
    for key, duration, _ in sequence:
        gif_frames.append(renders[key])
        durations.append(int(round(duration * 1000)))
    gif_path = OUT / "tui-demo.gif"
    gif_frames[0].save(
        gif_path,
        save_all=True,
        append_images=gif_frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    # MP4 via ffmpeg concat of PNG frames with exact durations.
    frame_dir = Path(tempfile.mkdtemp(prefix="harnes-showcase-video-"))
    try:
        lines = []
        total = 0.0
        for i, (key, duration, _) in enumerate(sequence):
            path = frame_dir / f"f{i:03d}.png"
            renders[key].save(path)
            lines.append(f"file '{path}'\nduration {duration:.3f}\n")
            total += duration
        concat = frame_dir / "concat.txt"
        concat.write_text("".join(lines) + f"file '{frame_dir / f'f{len(sequence)-1:03d}.png'}'\n")
        mp4_path = OUT / "tui-demo.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
                "-i", str(concat), "-vf", "fps=15,format=yuv420p", "-c:v", "libx264",
                "-preset", "medium", "-crf", "23", "-movflags", "+faststart", str(mp4_path),
            ],
            check=True,
        )
        # Poster frame: response screen after inspect
        poster_key = [k for k, _, _ in sequence if k.startswith("response-")][-1]
        renders[poster_key].save(OUT / "tui-poster.png")
        return gif_path, mp4_path, total
    finally:
        shutil.rmtree(frame_dir, ignore_errors=True)


def main():
    if not HARNESS.is_file():
        raise SystemExit(f"missing binary: {HARNESS}")
    if OUT.exists():
        for name in ("tui.png", "tui-help.png", "tui-picker.png", "cli-workflow.png", "tui-demo.gif", "tui-demo.mp4", "tui-poster.png"):
            (OUT / name).unlink(missing_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    frames, sequence = capture_tui()
    cols, rows = 100, 24
    # Still images (larger, terminal grid 100x24).
    render_terminal(frames["response"]["ansi"], title="harness tui --fake — inspect", cols=cols, rows=rows, font_size=18).save(OUT / "tui.png")
    render_terminal(frames["help"]["ansi"], title="harness tui --fake — /help", cols=cols, rows=rows, font_size=18).save(OUT / "tui-help.png")
    render_terminal(frames["picker-filtered"]["ansi"], title="harness tui --fake — /pick", cols=cols, rows=rows, font_size=18).save(OUT / "tui-picker.png")

    cli_frame, cli_rows = capture_cli(cols=110, rows=40)
    render_terminal(cli_frame["ansi"], title="harness CLI — isolated demo workspace", cols=110, rows=cli_rows, font_size=16).save(OUT / "cli-workflow.png")

    gif_path, mp4_path, total = build_gif_and_mp4(frames, sequence, cols, rows)
    (OUT / "README.md").write_text(
        "# HarneSSS showcase\n\n"
        "Generated from real PTY captures of `harness` in an isolated temporary HOME/XDG and a toy workspace.\n"
        "- `tui.png` — `harness tui --fake`, response to `inspect` (read_file → `MIT` → Done)\n"
        "- `tui-help.png` — `/help` command list\n"
        "- `tui-picker.png` — native `/pick` fuzzy file picker filtered with `gr`\n"
        "- `cli-workflow.png` + `cli-transcript.txt` — real CLI outputs: installer, doctor, status, search, find, ask `--fake`\n"
        "- `tui-demo.gif` / `tui-demo.mp4` — animated capture of typing, fake provider, `/help`, `/pick`\n\n"
        "The `--fake` provider is deterministic (no network/model call). Re-run `python3 docs/showcase/build.py` "
        "(needs `tmux`, Pillow, `ffmpeg`, JetBrains Mono Nerd Font) to regenerate.\n"
    )
    print(f"generated: tui.png tui-help.png tui-picker.png cli-workflow.png tui-demo.gif tui-demo.mp4 (poster + {total:.1f}s video)")


if __name__ == "__main__":
    main()
