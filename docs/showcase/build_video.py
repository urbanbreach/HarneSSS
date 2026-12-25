#!/usr/bin/env python3
"""Render the 1080p HarneSSS showcase film from real captured behavior.

Requires: ffmpeg, tmux, Pillow, JetBrains Mono Nerd Font (plus the existing
showcase `build.py` helpers), and numpy-free Python audio synthesis.

Outputs:
  docs/showcase/harness-showcase.mp4         H.264/AAC, 1920x1080, 30 fps
  docs/showcase/harness-showcase-poster.png  1920x1080 poster frame

The film never calls a model or the network: every command and TUI frame is
captured in an isolated demo environment with HarneSSS's deterministic
`--fake` provider. The ACP trace rows are a compact projection of a real
JSON-RPC stdio exchange and are labeled as such on screen.
"""
from __future__ import annotations

import bisect
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from array import array
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build import FONT_BOLD, FONT_REGULAR, line_runs  # noqa: E402
from video_capture import CaptureBundle, capture_all  # noqa: E402

ROOT = SCRIPT_DIR.parents[1]
OUT_DIR = SCRIPT_DIR
VIDEO_PATH = OUT_DIR / "harness-showcase.mp4"
POSTER_PATH = OUT_DIR / "harness-showcase-poster.png"

W, H = 1920, 1080
FPS = 30
FADE = 0.50
SHADOW_L, SHADOW_T, SHADOW_R, SHADOW_B = 60, 52, 60, 68

# ---- palette ---------------------------------------------------------------

BG_BASE = (7, 10, 15)
BG_TOP = (10, 14, 20)
BG_BOTTOM = (5, 8, 12)
TEXT = (231, 237, 244)
TEXT_SOFT = (192, 203, 216)
MUTED = (143, 157, 173)
FAINT = (94, 108, 124)
DIM = (65, 78, 92)
RULE = (25, 34, 45)
CORAL = (242, 111, 98)
AMBER = (242, 196, 109)
GREEN = (124, 211, 146)
BLUE = (108, 183, 255)
CYAN = (98, 213, 229)
VIOLET = (197, 146, 245)
RED = (255, 122, 114)
JSON_PUNC = (124, 139, 156)
TERM_BG = (15, 18, 22)
TERM_BAR = (21, 27, 34)
CARD_BORDER = (43, 56, 70)
ROW_BG = (20, 27, 35)
ROW_BORDER = (35, 48, 62)

# ---- geometry --------------------------------------------------------------

LEFT_X = 84
LEFT_Y = 166
LEFT_W = 380
PANEL_X = 512
PANEL_Y = 162
CLI_COLS = 110
CLI_ROWS = 20
CLI_FONT = 19
CLI_LINE_H = 28
TUI_COLS = 100
TUI_ROWS = 24
TUI_FONT = 21
TUI_LINE_H = 30
CARD_CHROME_H = 46
CARD_PAD_X = 26
CARD_PAD_TOP = 18
CARD_PAD_BOTTOM = 20

# ---- shared TUI + ACP timing ----------------------------------------------

TUI_TIMING = {
    "duration": 14.5,
    "type_inspect": (0.80, 0.075, 7),
    "enter_inspect": 1.38,
    "show_inspect": 1.52,
    "type_help": (4.60, 0.055, 5),
    "enter_help": 4.94,
    "show_help": 5.08,
    "type_plugins": (7.25, 0.055, 8),
    "enter_plugins": 7.75,
    "show_plugins": 7.90,
    "type_pick": (10.30, 0.055, 5),
    "enter_pick": 10.64,
    "show_picker": 10.78,
    "show_gr_1": 11.75,
    "show_gr_2": 11.87,
    "show_filtered": 12.02,
}
ACP_ROW_TIMES = [0.55, 0.95, 1.90, 2.35, 3.25, 3.50, 4.00, 4.70, 5.40, 6.10, 6.80]
ACP_DURATION = 9.5

# ---- small math/text helpers ----------------------------------------------


def clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if value < lo else hi if value > hi else value


def mix(a: tuple[int, ...], b: tuple[int, ...], t: float) -> tuple[int, ...]:
    t = clamp(t)
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def ease_out(x: float) -> float:
    x = clamp(x)
    return 1.0 - (1.0 - x) ** 3


def ease_in_out(x: float) -> float:
    x = clamp(x)
    return x * x * (3.0 - 2.0 * x)


@lru_cache(maxsize=128)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REGULAR, size)


def visual_bbox(text: str, fnt: ImageFont.FreeTypeFont):
    return fnt.getbbox(text)


def draw_text_top(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, fnt, fill) -> None:
    b = fnt.getbbox(text)
    draw.text((x - b[0], y - b[1]), text, font=fnt, fill=fill)


def draw_text_centered(draw: ImageDraw.ImageDraw, cx: float, y: float, text: str, fnt, fill) -> None:
    b = fnt.getbbox(text)
    x = cx - (b[2] - b[0]) / 2 - b[0]
    draw.text((x, y - b[1]), text, font=fnt, fill=fill)


def draw_text_left_center(draw: ImageDraw.ImageDraw, x: float, cy: float, text: str, fnt, fill) -> None:
    b = fnt.getbbox(text)
    draw.text((x - b[0], cy - (b[3] - b[1]) / 2 - b[1]), text, font=fnt, fill=fill)


def draw_text_centered_box(draw: ImageDraw.ImageDraw, cx: float, cy: float, text: str, fnt, fill) -> None:
    b = fnt.getbbox(text)
    draw.text((cx - (b[2] - b[0]) / 2 - b[0], cy - (b[3] - b[1]) / 2 - b[1]), text, font=fnt, fill=fill)


def tracked_width(text: str, fnt, tracking: float) -> float:
    if not text:
        return 0.0
    return sum(fnt.getlength(ch) for ch in text) + tracking * (len(text) - 1)


def draw_tracked(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, fnt, fill, tracking: float = 1.6) -> float:
    if not text:
        return 0.0
    b = fnt.getbbox(text)
    base_y = y - b[1]
    cx = x
    for ch in text:
        if ch != " ":
            draw.text((cx, base_y), ch, font=fnt, fill=fill)
        cx += fnt.getlength(ch) + tracking
    return tracked_width(text, fnt, tracking)


def draw_tracked_left_center(
    draw: ImageDraw.ImageDraw, x: float, cy: float, text: str, fnt, fill, tracking: float = 1.6
) -> float:
    if not text:
        return 0.0
    b = fnt.getbbox(text)
    top = cy - (b[3] - b[1]) / 2
    return draw_tracked(draw, x, top, text, fnt, fill, tracking)


def draw_tracked_centered(
    draw: ImageDraw.ImageDraw, cx: float, y: float, text: str, fnt, fill, tracking: float = 1.6
) -> None:
    w = tracked_width(text, fnt, tracking)
    draw_tracked(draw, cx - w / 2, y, text, fnt, fill, tracking)


def draw_tracked_right(
    draw: ImageDraw.ImageDraw, right: float, y: float, text: str, fnt, fill, tracking: float = 1.6
) -> float:
    w = tracked_width(text, fnt, tracking)
    draw_tracked(draw, right - w, y, text, fnt, fill, tracking)
    return w


def wrap_lines(text: str, fnt, max_width: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            trial = current + " " + word
            if fnt.getlength(trial) <= max_width:
                current = trial
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


# ---- syntax + output styling ----------------------------------------------


@dataclass(frozen=True)
class Seg:
    text: str
    color: tuple[int, int, int]
    bold: bool = False


def segs_text(segs: list[Seg]) -> str:
    return "".join(seg.text for seg in segs)


COMMAND_WORDS = {"harness", "jq", "ls"}


def highlight_shell(text: str) -> list[Seg]:
    segs: list[Seg] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            segs.append(Seg("".join(buf), TEXT))
            buf.clear()

    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            quote = ch
            j = i + 1
            while j < n:
                if quote == '"' and text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == quote:
                    j += 1
                    break
                j += 1
            flush()
            segs.append(Seg(text[i:j], AMBER))
            i = j
            continue
        if text.startswith("&&", i) or text.startswith("||", i):
            flush()
            segs.append(Seg(text[i : i + 2], CORAL, True))
            i += 2
            continue
        if ch in "|\\<>":
            flush()
            segs.append(Seg(ch, CORAL, True))
            i += 1
            continue
        if ch == "$" and i + 1 < n and (text[i + 1].isalnum() or text[i + 1] == "_"):
            flush()
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            segs.append(Seg(text[i:j], CYAN))
            i = j
            continue
        if text.startswith("--", i):
            flush()
            j = i + 2
            while j < n and (text[j].isalnum() or text[j] in "-_"):
                j += 1
            segs.append(Seg(text[i:j], VIOLET))
            i = j
            continue
        if ch.isalnum() or ch in "./_-":
            flush()
            j = i
            while j < n and (text[j].isalnum() or text[j] in "./_-"):
                j += 1
            word = text[i:j]
            if word in COMMAND_WORDS or word.endswith("/harness"):
                segs.append(Seg(word, BLUE, True))
            else:
                buf.append(word)
            i = j
            continue
        buf.append(ch)
        i += 1
    flush()
    assert segs_text(segs) == text
    return segs


NUMBER_RE = __import__("re").compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def highlight_json(text: str) -> list[Seg]:
    segs: list[Seg] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            segs.append(Seg("".join(buf), TEXT))
            buf.clear()

    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                j += 1
            token = text[i:j]
            k = j
            while k < n and text[k] in " \t":
                k += 1
            is_key = k < n and text[k] == ":"
            flush()
            segs.append(Seg(token, BLUE if is_key else AMBER))
            i = j
            continue
        match = NUMBER_RE.match(text, i)
        if match:
            flush()
            segs.append(Seg(match.group(0), VIOLET))
            i = match.end()
            continue
        for word, color, bold in (("true", GREEN, True), ("false", CORAL, True), ("null", MUTED, False)):
            if text.startswith(word, i) and (i + len(word) == n or not (text[i + len(word)].isalnum() or text[i + len(word)] == "_")):
                flush()
                segs.append(Seg(word, color, bold))
                i += len(word)
                break
        else:
            if ch in "{}[],:":
                flush()
                segs.append(Seg(ch, JSON_PUNC))
                i += 1
            else:
                buf.append(ch)
                i += 1
            continue
    flush()
    assert segs_text(segs) == text
    return segs


def highlight_code_strings(text: str, base_color=TEXT_SOFT) -> list[Seg]:
    segs: list[Seg] = []
    buf: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == '"':
            if buf:
                segs.append(Seg("".join(buf), base_color))
                buf.clear()
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                j += 1
            segs.append(Seg(text[i:j], AMBER))
            i = j
        else:
            buf.append(text[i])
            i += 1
    if buf:
        segs.append(Seg("".join(buf), base_color))
    assert segs_text(segs) == text
    return segs


def highlight_diff(line: str) -> list[Seg]:
    if line[:1] in "+-":
        color = GREEN if line[0] == "+" else RED
        return [Seg(line[0], color, True)] + highlight_code_strings(line[1:])
    return highlight_code_strings(line)


def highlight_doctor(line: str) -> list[Seg]:
    if line.startswith("  tool ") and ":" in line:
        name, value = line[len("  tool ") :].split(":", 1)
        segs = [
            Seg("  tool ", FAINT),
            Seg(name, AMBER),
            Seg(":", JSON_PUNC),
            Seg(value, GREEN),
        ]
    elif ": " in line:
        label, value = line.rsplit(": ", 1)
        if label == "doctor":
            segs = [Seg("doctor", BLUE, True), Seg(": ", JSON_PUNC), Seg(value, GREEN, True)]
        elif label == "config profile":
            segs = [Seg(label, MUTED), Seg(": ", JSON_PUNC), Seg(value, TEXT)]
        elif "health" in label:
            segs = [Seg(label, MUTED), Seg(": ", JSON_PUNC), Seg(value, GREEN, True)]
        else:
            segs = [Seg(label, MUTED), Seg(": ", JSON_PUNC), Seg(value, TEXT)]
    else:
        segs = [Seg(line, TEXT)]
    assert segs_text(segs) == line, (line, segs)
    return segs


DISCOVER_RE = __import__("re").compile(r"^(\S+) enabled=(true|false) trusted=(true|false)$")


def highlight_discover(line: str) -> list[Seg]:
    match = DISCOVER_RE.match(line)
    if match:
        name, enabled, trusted = match.groups()
        segs = [
            Seg(name, AMBER),
            Seg(" enabled=", MUTED),
            Seg(enabled, GREEN if enabled == "true" else CORAL, True),
            Seg(" trusted=", MUTED),
            Seg(trusted, GREEN if trusted == "true" else CORAL, True),
        ]
    elif line.startswith(("disable ", "enable ")):
        word, rest = line.split(" ", 1)
        segs = [Seg(word, MUTED, True), Seg(" ", TEXT), Seg(rest, AMBER)]
    else:
        segs = [Seg(line, TEXT)]
    assert segs_text(segs) == line
    return segs


def style_output_line(style: str, line: str) -> list[Seg]:
    if style == "json":
        return highlight_json(line)
    if style == "diff":
        return highlight_diff(line)
    if style == "doctor":
        return highlight_doctor(line)
    if style == "discover":
        return highlight_discover(line)
    if style == "files":
        return [Seg(line, GREEN if line.endswith(".log") else TEXT_SOFT)]
    return [Seg(line, TEXT)]


def highlight_trace_detail(detail: str) -> list[Seg]:
    if detail.startswith(("{", "[")):
        return highlight_json(detail)
    parts = detail.split("  ")
    colors = {
        "user_message_chunk": MUTED,
        "agent_message_chunk": CYAN,
        "tool_call": VIOLET,
        "tool_call_update": GREEN,
    }
    segs = [Seg(parts[0], colors.get(parts[0], BLUE), True)]
    for part in parts[1:]:
        segs.append(Seg("  ", FAINT))
        if part in ("completed", "read_file"):
            segs.append(Seg(part, GREEN if part == "completed" else AMBER, True))
        elif part.startswith(("{", "[", '"')):
            segs.extend(highlight_json(part))
        else:
            segs.append(Seg(part, TEXT))
    assert segs_text(segs) == detail
    return segs


# ---- background, glows, chrome --------------------------------------------


def make_glow(color: tuple[int, int, int], size: int, max_alpha: int, power: float = 2.0) -> Image.Image:
    n = 160
    small = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    pixels = small.load()
    c = (n - 1) / 2
    for y in range(n):
        for x in range(n):
            r = math.hypot((x - c) / c, (y - c) / c)
            if r < 1.0:
                alpha = int(round(max_alpha * (1.0 - r) ** power))
                if alpha > 0:
                    pixels[x, y] = (color[0], color[1], color[2], alpha)
    return small.resize((size, size), Image.Resampling.BICUBIC)


class Backdrop:
    def __init__(self) -> None:
        base = Image.new("RGB", (W, H), BG_BASE)
        draw = ImageDraw.Draw(base)
        for y in range(H):
            t = y / (H - 1)
            draw.line((0, y, W, y), fill=mix(BG_TOP, BG_BOTTOM, t))
        for gy in range(48, H, 48):
            for gx in range(48, W, 48):
                draw.point((gx, gy), fill=(19, 27, 37))
        # A pair of barely-there concentric arcs in the upper-right adds depth
        # without competing with the terminal text.
        arc = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ad = ImageDraw.Draw(arc)
        ad.arc((1180, -520, 2380, 680), 90, 250, fill=(96, 140, 185, 16), width=1)
        ad.arc((1040, -660, 2520, 820), 90, 250, fill=(96, 140, 185, 11), width=1)
        base.paste(arc, (0, 0), arc)
        self.base = base
        self.glow_warm = make_glow(CORAL, 900, 64, 2.2)
        self.glow_cool = make_glow((70, 132, 255), 1020, 54, 2.3)
        self.glow_mint = make_glow((72, 190, 155), 760, 30, 2.4)

    def render(self, t: float) -> Image.Image:
        frame = self.base.copy()
        frame.paste(self.glow_warm, (-260 + int(150 * math.sin(t * 0.085) + 70 * math.sin(t * 0.031 + 1.0)), -300 + int(80 * math.cos(t * 0.073))), self.glow_warm)
        frame.paste(self.glow_cool, (1010 + int(120 * math.cos(t * 0.061 + 0.7)), 310 + int(90 * math.sin(t * 0.077 + 1.1))), self.glow_cool)
        frame.paste(self.glow_mint, (380 + int(170 * math.sin(t * 0.05 + 2.0)), 610 + int(55 * math.sin(t * 0.065))), self.glow_mint)
        return frame


def draw_logo(draw: ImageDraw.ImageDraw, x: int, y: int, size: int = 34, alpha: float = 1.0) -> None:
    """Draw the HarneSSS mark: three dot-matrix S glyphs in its brand signals."""
    x1, y1 = x + size, y + size
    draw.rounded_rectangle(
        (x, y, x1, y1), radius=max(7, size // 4),
        fill=mix(BG_BASE, (17, 24, 33), alpha),
        outline=mix(BG_BASE, (50, 64, 80), alpha), width=1,
    )
    colors = [
        mix(BG_BASE, (111, 208, 140), alpha),
        mix(BG_BASE, (167, 139, 250), alpha),
        mix(BG_BASE, (229, 192, 123), alpha),
    ]
    glyph = (
        "011110",
        "110000",
        "110000",
        "011110",
        "000011",
        "000011",
        "011110",
    )
    step = size * 0.046
    dot = size * 0.034
    total_cols = 20
    start_x = x + (size - (total_cols - 1) * step - dot) / 2
    start_y = y + (size - (len(glyph) - 1) * step - dot) / 2
    for index, color in enumerate(colors):
        origin = index * 7
        for row_index, row in enumerate(glyph):
            for col_index, bit in enumerate(row):
                if bit != "1":
                    continue
                col = origin + col_index
                cx = start_x + col * step
                cy = start_y + row_index * step
                draw.ellipse((cx, cy, cx + dot, cy + dot), fill=color)


def make_backdrop_cached() -> Backdrop:
    return Backdrop()


def draw_header(frame: Image.Image, right_label: str, accent: tuple[int, int, int]) -> None:
    d = ImageDraw.Draw(frame)
    draw_logo(d, 64, 38, 34)
    f_brand = font(20, True)
    b = f_brand.getbbox("HarneSSS")
    d.text((110 - b[0], 56 - (b[3] - b[1]) / 2 - b[1]), "HarneSSS", font=f_brand, fill=TEXT)
    brand_w = f_brand.getlength("HarneSSS")
    f_sub = font(14)
    b2 = f_sub.getbbox("showcase")
    d.text((110 + brand_w + 16 - b2[0], 56 - (b2[3] - b2[1]) / 2 - b2[1]), "showcase", font=f_sub, fill=FAINT)
    f_chip = font(13, True)
    label = right_label.upper()
    tw = tracked_width(label, f_chip, 1.7)
    dot_x = 1856 - tw - 18
    d.ellipse((dot_x - 4, 52, dot_x + 4, 60), fill=accent)
    draw_tracked_right(d, 1856, 50, label, f_chip, (171, 184, 199), 1.7)
    d.line((64, 92, 1856, 92), fill=RULE, width=1)


def make_progress_gradient() -> Image.Image:
    tw = 1792
    img = Image.new("RGB", (tw, 3))
    d = ImageDraw.Draw(img)
    for x in range(tw):
        t = x / (tw - 1)
        if t < 0.55:
            color = mix(CORAL, AMBER, t / 0.55)
        else:
            color = mix(AMBER, (105, 178, 255), (t - 0.55) / 0.45)
        d.line((x, 0, x, 3), fill=color)
    return img


def draw_footer(frame: Image.Image, progress: float, gradient: Image.Image) -> None:
    d = ImageDraw.Draw(frame)
    f = font(13)
    b = f.getbbox("Real captures")
    left = "Real captures · isolated HOME/XDG · deterministic --fake provider · no network"
    d.text((64 - b[0], 1028 - b[1]), left, font=f, fill=FAINT)
    right = "harness 0.1.0 · Linux x86-64"
    br = f.getbbox(right)
    d.text((1856 - (br[2] - br[0]) - br[0], 1028 - br[1]), right, font=f, fill=FAINT)
    tw = 1792
    d.rounded_rectangle((64, 1061, 64 + tw, 1064), radius=1, fill=(27, 36, 48))
    fw = int(round(tw * clamp(progress)))
    if fw > 0:
        frame.paste(gradient.crop((0, 0, fw, 3)), (64, 1061))


# ---- terminal cards, strips, and TUI pane rendering ----------------------


@dataclass
class Card:
    image: Image.Image
    x: int
    y: int
    w: int
    h: int
    content_x: int
    content_y: int
    content_w: int
    content_h: int
    cols: int
    rows: int
    font_size: int
    line_h: int
    cell_w: float

    def paste(self, frame: Image.Image) -> None:
        frame.paste(self.image, (self.x - SHADOW_L, self.y - SHADOW_T), self.image)


def make_card(cols: int, rows: int, font_size: int, line_h: int, title: str, badge: str) -> Card:
    cell_w = font(font_size).getlength("M")
    content_w = int(round(cols * cell_w))
    content_h = rows * line_h
    card_w = content_w + CARD_PAD_X * 2
    card_h = CARD_CHROME_H + CARD_PAD_TOP + content_h + CARD_PAD_BOTTOM
    canvas = Image.new("RGBA", (card_w + SHADOW_L + SHADOW_R, card_h + SHADOW_T + SHADOW_B), (0, 0, 0, 0))
    x0, y0 = SHADOW_L, SHADOW_T
    x1, y1 = x0 + card_w, y0 + card_h
    # Soft drop shadow.
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle((x0, y0 + 18, x1, y1 + 22), radius=24, fill=(0, 0, 0, 185))
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    canvas = Image.alpha_composite(canvas, shadow)
    d = ImageDraw.Draw(canvas)
    radius = 18
    d.rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=TERM_BG)
    d.rounded_rectangle((x0, y0, x1, y0 + radius * 2), radius=radius, fill=TERM_BAR)
    d.rectangle((x0, y0 + radius, x1, y0 + CARD_CHROME_H), fill=TERM_BAR)
    d.line((x0 + 1, y0 + CARD_CHROME_H, x1 - 1, y0 + CARD_CHROME_H), fill=(33, 44, 57), width=1)
    d.rounded_rectangle((x0, y0, x1, y1), radius=radius, outline=CARD_BORDER, width=1)
    for i, color in enumerate((CORAL, AMBER, GREEN)):
        cx, cy = x0 + 25 + i * 20, y0 + CARD_CHROME_H // 2
        d.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=color)
    f_title = font(15)
    draw_text_left_center(d, x0 + 92, y0 + CARD_CHROME_H / 2, title, f_title, (167, 180, 196))
    f_badge = font(13)
    bw = f_badge.getlength(badge)
    pill_w = bw + 26
    bx0 = x1 - 16 - pill_w
    by0 = y0 + 10
    by1 = y0 + CARD_CHROME_H - 10
    d.rounded_rectangle((bx0, by0, x1 - 16, by1), radius=9, fill=(29, 39, 50), outline=(45, 59, 74), width=1)
    draw_text_centered_box(d, bx0 + pill_w / 2, (by0 + by1) / 2, badge, f_badge, (148, 163, 181))
    card_x, card_y = PANEL_X, PANEL_Y
    return Card(
        image=canvas, x=card_x, y=card_y, w=card_w, h=card_h,
        content_x=card_x + CARD_PAD_X, content_y=card_y + CARD_CHROME_H + CARD_PAD_TOP,
        content_w=content_w, content_h=content_h,
        cols=cols, rows=rows, font_size=font_size, line_h=line_h, cell_w=cell_w,
    )


@dataclass
class Strip:
    image: Image.Image
    chars: int
    width: int


def make_strip(segs: list[Seg], font_size: int, line_h: int, cell_w: float) -> Strip:
    text = segs_text(segs)
    width = int(round(len(text) * cell_w)) + 3
    image = Image.new("RGBA", (max(1, width), line_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    regular = font(font_size)
    bold = font(font_size, True)
    ascent, descent = regular.getmetrics()
    baseline_y = (line_h - (ascent + descent)) // 2
    col = 0
    for seg in segs:
        if not seg.text:
            continue
        x = int(round(col * cell_w))
        draw.text((x, baseline_y), seg.text, font=bold if seg.bold else regular, fill=seg.color)
        col += len(seg.text)
    return Strip(image=image, chars=len(text), width=image.width)


def paste_strip_crop(frame: Image.Image, strip: Strip, x: int, y: int, visible_cols: int, cell_w: float) -> None:
    if visible_cols <= 0:
        return
    if visible_cols >= strip.chars:
        crop = strip.image
    else:
        crop_w = min(strip.width, int(round(visible_cols * cell_w)) + 2)
        if crop_w <= 0:
            return
        crop = strip.image.crop((0, 0, crop_w, strip.image.height))
    frame.paste(crop, (x, y), crop)


def draw_terminal_cursor(
    draw: ImageDraw.ImageDraw, x: float, y: float, col: int, cell_w: float, line_h: int
) -> None:
    cx = int(round(x + col * cell_w))
    cw = int(math.ceil(cell_w)) - 1
    draw.rounded_rectangle((cx + 1, int(y) + 3, cx + cw + 1, int(y) + line_h - 4), radius=2, fill=CORAL)


def render_tui_pane(ansi: str, card: Card) -> Image.Image:
    image = Image.new("RGB", (card.content_w, card.content_h), TERM_BG)
    draw = ImageDraw.Draw(image)
    regular = font(card.font_size)
    bold = font(card.font_size, True)
    ascent, descent = regular.getmetrics()
    lines = ansi.rstrip("\n").split("\n")
    if len(lines) > card.rows:
        lines = lines[: card.rows]
    lines += [""] * (card.rows - len(lines))
    for row, line in enumerate(lines):
        y_top = row * card.line_h
        baseline_y = y_top + (card.line_h - (ascent + descent)) // 2
        for col, text, style in line_runs(line):
            if col >= card.cols or not text:
                continue
            text = text[: max(0, card.cols - col)]
            fg = style.fg or TEXT
            bg = style.bg or TERM_BG
            if style.reverse:
                fg, bg = bg, fg
            if style.dim:
                fg = mix(fg, bg, 0.72)
            x0 = int(round(col * card.cell_w))
            x1 = int(round((col + len(text)) * card.cell_w))
            if bg != TERM_BG:
                draw.rectangle((x0, y_top, x1, y_top + card.line_h), fill=bg)
            if text.strip():
                draw.text((x0, baseline_y), text, font=bold if style.bold else regular, fill=fg)
            if style.underline:
                draw.line((x0, y_top + card.line_h - 3, x1, y_top + card.line_h - 3), fill=fg, width=1)
    return image


# ---- terminal CLI timeline -------------------------------------------------


class TerminalTimeline:
    def __init__(self, cols: int, rows: int, font_size: int, line_h: int, cell_w: float) -> None:
        self.cols = cols
        self.rows = rows
        self.font_size = font_size
        self.line_h = line_h
        self.cell_w = cell_w
        self.row_count = 0
        self.typed_rows: list[dict] = []
        self.out_rows: list[dict] = []
        self.cmds: list[dict] = []
        self.audio: list[tuple[float, str]] = []

    def add_cmd(self, start: float, duration: float, lines: list[str], audio: bool = True) -> dict:
        total_chars = sum(len(line) for line in lines)
        assert total_chars > 0
        cps = total_chars / duration
        cmd = {"start": start, "end": start + duration, "cps": cps, "char_total": total_chars, "cursor_until": start + duration, "rows": []}
        before = 0
        for idx, line in enumerate(lines):
            segs: list[Seg] = []
            prefix_len = 0
            if idx == 0:
                segs.append(Seg("$ ", CORAL, True))
                prefix_len = 2
            segs.extend(highlight_shell(line))
            full = segs_text(segs)
            assert len(full) <= self.cols, f"command line too wide ({len(full)} > {self.cols}): {full}"
            strip = make_strip(segs, self.font_size, self.line_h, self.cell_w)
            row = {
                "kind": "typed", "row": self.row_count, "strip": strip,
                "prefix_len": prefix_len, "body_len": len(line),
                "before": before, "first": idx == 0, "cmd": cmd,
            }
            cmd["rows"].append(row)
            self.typed_rows.append(row)
            before += len(line)
            self.row_count += 1
        self.cmds.append(cmd)
        if audio:
            n_events = max(3, min(int(round(duration * 12)), total_chars))
            for i in range(n_events):
                self.audio.append((start + (i + 0.5) / n_events * duration, "key"))
            self.audio.append((start + duration, "enter"))
        return cmd

    def add_out(self, start: float, lines: list[str], style: str = "plain", stagger: float = 0.07, audio: bool = True) -> None:
        for i, line in enumerate(lines):
            segs = style_output_line(style, line)
            assert segs_text(segs) == line, f"{style} styling changed line: {line!r}"
            assert len(line) <= self.cols, f"output line too wide ({len(line)} > {self.cols}): {line!r}"
            strip = make_strip(segs, self.font_size, self.line_h, self.cell_w)
            self.out_rows.append(
                {"kind": "out", "row": self.row_count, "strip": strip, "at": start + i * stagger, "reveal": 0.085, "text_len": len(line)}
            )
            self.row_count += 1
        if audio:
            self.audio.append((start, "pop"))

    def add_blank(self) -> None:
        self.row_count += 1

    def finalize(self) -> None:
        assert self.row_count <= self.rows, f"terminal needs {self.row_count} rows, card has {self.rows}"
        events = sorted([row["at"] for row in self.out_rows] + [cmd["start"] for cmd in self.cmds])
        for cmd in self.cmds:
            next_time = next((t for t in events if t > cmd["end"] + 0.02), cmd["end"] + 0.35)
            cmd["cursor_until"] = min(cmd["end"] + 0.35, next_time)

    def draw(self, frame: Image.Image, t: float, card: Card) -> None:
        d = ImageDraw.Draw(frame)
        x, y = card.content_x, card.content_y
        # Typed command rows.
        for row in self.typed_rows:
            cmd = row["cmd"]
            if t < cmd["start"]:
                continue
            progress = clamp((t - cmd["start"]) * cmd["cps"], 0.0, float(cmd["char_total"]))
            if row["first"]:
                body_visible = min(row["body_len"], int(progress))
                visible_cols = row["prefix_len"] + body_visible
            else:
                if progress <= row["before"]:
                    continue
                body_visible = min(row["body_len"], int(progress - row["before"]))
                visible_cols = row["prefix_len"] + body_visible
            paste_strip_crop(frame, row["strip"], x, y + row["row"] * self.line_h, visible_cols, self.cell_w)
        # Output rows, wiped in left-to-right over ~85 ms.
        for row in self.out_rows:
            if t < row["at"]:
                continue
            elapsed = t - row["at"]
            if elapsed >= row["reveal"] or row["text_len"] == 0:
                visible = row["text_len"]
            else:
                visible = max(1, int(math.ceil(row["text_len"] * elapsed / row["reveal"])))
            paste_strip_crop(frame, row["strip"], x, y + row["row"] * self.line_h, visible, self.cell_w)
        # Cursor on the active command.
        for cmd in self.cmds:
            if cmd["start"] <= t <= cmd["cursor_until"]:
                progress = clamp((t - cmd["start"]) * cmd["cps"], 0.0, float(cmd["char_total"]))
                chosen = cmd["rows"][-1]
                col = 0
                for row in cmd["rows"]:
                    end = row["before"] + row["body_len"]
                    if progress <= end or row is cmd["rows"][-1]:
                        chosen = row
                        col = row["prefix_len"] + int(clamp(progress - row["before"], 0, row["body_len"]))
                        break
                draw_terminal_cursor(d, x, y + chosen["row"] * self.line_h, col, self.cell_w, self.line_h)
                break


# ---- left panel ------------------------------------------------------------


@dataclass
class Bullet:
    title: str
    detail: str
    at: float | None = None
    warn: bool = False


class LeftPanel:
    def __init__(self, spec: dict) -> None:
        self.spec = spec
        self.accent = spec["accent"]
        self.bullets: list[Bullet] = spec["bullets"]
        self.static = self._render_static()
        self.bullet_y = 300
        self.bullet_step = 72

    def _render_static(self) -> Image.Image:
        layer = Image.new("RGBA", (420, 836), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        # Overline
        draw_tracked(d, 0, 0, self.spec["overline"].upper(), font(13, True), self.accent, 1.6)
        # Headline
        f_head = font(44, True)
        y = 32
        for line in self.spec["headline"]:
            draw_text_top(d, 0, y, line, f_head, TEXT)
            y += 52
        # Accent bar
        d.rounded_rectangle((0, 146, 38, 149), radius=1, fill=self.accent)
        # Body
        f_body = font(18)
        y = 166
        for line in wrap_lines(self.spec["body"], f_body, LEFT_W - 6):
            draw_text_top(d, 0, y, line, f_body, (155, 168, 184))
            y += 27
        # Footnote at the bottom
        f_note = font(14)
        note_lines = wrap_lines(self.spec["footnote"], f_note, LEFT_W - 18)
        ny = 772
        for i, line in enumerate(note_lines[:2]):
            d.ellipse((0, ny + 6, 4, ny + 10), fill=self.accent if i == 0 else (80, 94, 110))
            draw_text_top(d, 14, ny, line, f_note, FAINT)
            ny += 21
        return layer

    def draw(self, frame: Image.Image, t: float) -> None:
        frame.paste(self.static, (LEFT_X, LEFT_Y), self.static)
        d = ImageDraw.Draw(frame)
        f_title = font(18, True)
        f_detail = font(15)
        for index, bullet in enumerate(self.bullets):
            y = self.bullet_y + index * self.bullet_step
            if bullet.at is None:
                progress = 1.0
            else:
                progress = ease_out(clamp((t - bullet.at) / 0.28))
            # Icon
            box = (LEFT_X, LEFT_Y + y + 1, LEFT_X + 20, LEFT_Y + y + 21)
            if bullet.warn:
                fill = mix((20, 27, 36), (48, 38, 18), progress)
                outline = mix((55, 68, 82), AMBER, progress)
                d.rounded_rectangle(box, radius=6, fill=fill, outline=outline, width=1)
                draw_text_centered_box(d, LEFT_X + 10, LEFT_Y + y + 11, "!", font(14, True), mix(FAINT, AMBER, progress))
                title_color = mix((96, 110, 126), TEXT, progress)
                detail_color = mix((70, 83, 97), (150, 163, 179), progress)
            else:
                fill = mix((20, 27, 36), (28, 68, 44), progress)
                outline = mix((55, 68, 82), GREEN, progress)
                d.rounded_rectangle(box, radius=6, fill=fill, outline=outline, width=1)
                if progress < 0.45:
                    dot_color = mix(FAINT, (28, 68, 44), progress / 0.45)
                    d.ellipse((LEFT_X + 7, LEFT_Y + y + 8, LEFT_X + 13, LEFT_Y + y + 14), fill=dot_color)
                if progress >= 0.32:
                    cp = clamp((progress - 0.32) / 0.68)
                    check_color = mix((28, 68, 44), GREEN, cp)
                    d.line(
                        [(LEFT_X + 5, LEFT_Y + y + 11), (LEFT_X + 9, LEFT_Y + y + 15), (LEFT_X + 15, LEFT_Y + y + 7)],
                        fill=check_color, width=2, joint="curve",
                    )
                title_color = mix((96, 110, 126), TEXT, progress)
                detail_color = mix((69, 82, 97), (150, 163, 179), progress)
            draw_text_top(d, LEFT_X + 34, LEFT_Y + y, bullet.title, f_title, title_color)
            draw_text_top(d, LEFT_X + 34, LEFT_Y + y + 26, bullet.detail, f_detail, detail_color)


# ---- scenes ----------------------------------------------------------------


class IntroScene:
    header = "Showcase · v0.1.0"
    accent = CORAL

    def __init__(self) -> None:
        self.duration = 4.8
        self.audio: list[tuple[float, str]] = [(0.05, "whoosh"), (0.95, "chime"), (1.75, "pop")]

    def draw(self, frame: Image.Image, t: float, gt: float) -> None:
        d = ImageDraw.Draw(frame)
        cx = W // 2
        # Icon tile
        a = ease_out((t - 0.12) / 0.55)
        if a > 0:
            s = 86
            x0 = cx - s // 2
            y0 = int(244 + 12 * (1 - a))
            d.rounded_rectangle(
                (x0, y0, x0 + s, y0 + s), radius=22,
                fill=mix(BG_BASE, (17, 24, 34), a), outline=mix(BG_BASE, (57, 73, 92), a), width=2,
            )
            f_icon = font(44, True)
            b = f_icon.getbbox(">")
            d.text(
                (x0 + 33 - (b[2] - b[0]) / 2 - b[0], y0 + 43 - (b[3] - b[1]) / 2 - b[1]),
                ">", font=f_icon, fill=mix(BG_BASE, CORAL, a),
            )
            blink = 1.0 if (t * 2.2) % 1.0 < 0.64 else 0.22
            d.rounded_rectangle(
                (x0 + 53, y0 + 28, x0 + 66, y0 + 58), radius=3,
                fill=mix(BG_BASE, GREEN, a * blink),
            )
        # Overline
        a = ease_out((t - 0.34) / 0.5)
        if a > 0:
            draw_tracked_centered(d, cx, 358, "CODING AGENT HARNESS · V0.1.0", font(14, True), mix(BG_BASE, CORAL, a), 2.8)
        # Wordmark, per-letter rise
        word = "HarneSSS"
        f_word = font(140, True)
        advance = f_word.getlength("H")
        total = advance * len(word)
        start_x = cx - total / 2
        for i, ch in enumerate(word):
            p = ease_out((t - (0.42 + i * 0.045)) / 0.55)
            if p <= 0:
                continue
            b = f_word.getbbox(ch)
            fill = mix(BG_BASE, CORAL if i >= 5 else TEXT, p)
            d.text((start_x + i * advance, 392 + 24 * (1 - p) - b[1]), ch, font=f_word, fill=fill)
        # Accent underline
        up = ease_out((t - 0.95) / 0.5)
        if up > 0:
            width = max(2, int(round(286 * up)))
            y = 538
            d.rounded_rectangle((cx - width / 2, y, cx + width / 2, y + 3), radius=1, fill=mix(BG_BASE, CORAL, up))
        # Tagline
        a = ease_out((t - 1.12) / 0.55)
        if a > 0:
            draw_text_centered(d, cx, 560, "A small native coding harness.", font(30), mix(BG_BASE, TEXT_SOFT, a))
        # Pills
        pills = [("TUI", CORAL), ("HEADLESS CLI", AMBER), ("ACP V1", BLUE), ("PLUGINS", GREEN)]
        f_pill = font(13, True)
        tracking = 1.2
        pill_h = 40
        gap = 14
        widths = [tracked_width(label, f_pill, tracking) + 54 for label, _ in pills]
        x = cx - (sum(widths) + gap * (len(pills) - 1)) / 2
        for i, ((label, color), pw) in enumerate(zip(pills, widths)):
            ta = ease_out((t - (1.58 + i * 0.10)) / 0.42)
            if ta > 0:
                py = 646 + 8 * (1 - ta)
                d.rounded_rectangle(
                    (x, py, x + pw, py + pill_h), radius=20,
                    fill=mix(BG_BASE, (17, 24, 34), ta), outline=mix(BG_BASE, (45, 59, 75), ta), width=1,
                )
                d.ellipse((x + 18, py + 17, x + 24, py + 23), fill=mix(BG_BASE, color, ta))
                draw_tracked_left_center(d, x + 33, py + pill_h / 2, label, f_pill, mix(BG_BASE, TEXT_SOFT, ta), tracking)
            x += pw + gap
        # Microline
        a = ease_out((t - 2.2) / 0.55)
        if a > 0:
            draw_text_centered(d, cx, 734, "One small core for TUI, CLI, ACP, and plugins.", font(18), mix(BG_BASE, (132, 148, 165), a))


class OutroScene:
    header = "Harness 0.1.0"
    accent = CORAL
    duration = 5.2

    def __init__(self) -> None:
        self.audio: list[tuple[float, str]] = [(0.05, "whoosh"), (0.75, "chime"), (1.9, "pop")]

    def draw(self, frame: Image.Image, t: float, gt: float) -> None:
        d = ImageDraw.Draw(frame)
        cx = W // 2
        # Wordmark
        word = "HarneSSS"
        f_word = font(88, True)
        advance = f_word.getlength("H")
        total = advance * len(word)
        start_x = cx - total / 2
        for i, ch in enumerate(word):
            p = ease_out((t - (0.16 + i * 0.03)) / 0.5)
            if p <= 0:
                continue
            b = f_word.getbbox(ch)
            fill = mix(BG_BASE, CORAL if i >= 5 else TEXT, p)
            d.text((start_x + i * advance, 196 + 16 * (1 - p) - b[1]), ch, font=f_word, fill=fill)
        # Tagline
        a = ease_out((t - 0.48) / 0.5)
        if a > 0:
            draw_text_centered(d, cx, 310, "A small native coding harness.", font(27), mix(BG_BASE, TEXT_SOFT, a))
        # Divider
        up = ease_out((t - 0.68) / 0.45)
        if up > 0:
            width = max(2, int(round(190 * up)))
            d.rounded_rectangle((cx - width / 2, 378, cx + width / 2, 380), radius=1, fill=mix(BG_BASE, CORAL, up))
        # Four feature cards
        cards = [
            ("TUI", "Interactive", "Full-screen agent TUI", CORAL),
            ("CLI", "Scriptable", "NDJSON + capability tools", AMBER),
            ("ACP V1", "Embeddable", "JSON-RPC 2.0 over stdio", BLUE),
            ("PLUGINS", "Extensible", "Pinned HNS1 sidecars", GREEN),
        ]
        cw, gap, ch = 328, 20, 156
        total_w = cw * len(cards) + gap * (len(cards) - 1)
        x = cx - total_w / 2
        for i, (eyebrow, title, desc, color) in enumerate(cards):
            p = ease_out((t - (0.88 + i * 0.10)) / 0.46)
            if p > 0:
                cy = 430 + 18 * (1 - p)
                d.rounded_rectangle(
                    (x, cy, x + cw, cy + ch), radius=16,
                    fill=mix(BG_BASE, (15, 22, 32), p), outline=mix(BG_BASE, (39, 52, 67), p), width=1,
                )
                d.rounded_rectangle((x + 22, cy + 22, x + 52, cy + 25), radius=1, fill=mix(BG_BASE, color, p))
                draw_tracked(d, x + 22, cy + 40, eyebrow, font(12, True), mix(BG_BASE, color, p), 1.6)
                draw_text_top(d, x + 22, cy + 64, title, font(24, True), mix(BG_BASE, TEXT, p))
                draw_text_top(d, x + 22, cy + 104, desc, font(15), mix(BG_BASE, MUTED, p))
            x += cw + gap
        # Command pill
        p = ease_out((t - 1.68) / 0.46)
        if p > 0:
            f_cmd = font(20)
            adv = f_cmd.getlength("M")
            text = "./harness --help"
            text_w = adv * (2 + len(text))
            pill_w = 24 + text_w + 10 + 12 + 24
            pill_h = 54
            px0 = cx - pill_w / 2
            py0 = 638 + 10 * (1 - p)
            d.rounded_rectangle(
                (px0, py0, px0 + pill_w, py0 + pill_h), radius=14,
                fill=mix(BG_BASE, (13, 19, 26), p), outline=mix(BG_BASE, (46, 60, 76), p), width=1,
            )
            tx = px0 + 24
            cy = py0 + pill_h / 2
            b = f_cmd.getbbox("$")
            base_y = cy - (b[3] - b[1]) / 2 - b[1]
            d.text((tx - b[0], base_y), "$", font=f_cmd, fill=mix((13, 19, 26), CORAL, p))
            b2 = f_cmd.getbbox(text)
            d.text((tx + adv * 2 - b2[0], base_y if abs(b2[1] - b[1]) < 2 else cy - (b2[3] - b2[1]) / 2 - b2[1]), text, font=f_cmd, fill=mix((13, 19, 26), TEXT, p))
            blink = 1.0 if (t * 2.0) % 1.0 < 0.64 else 0.24
            cur_x = tx + text_w + 10
            d.rounded_rectangle(
                (cur_x, cy - 11, cur_x + 11, cy + 11), radius=2,
                fill=mix((13, 19, 26), GREEN, p * blink),
            )
        # Microline + meta
        a = ease_out((t - 2.02) / 0.52)
        if a > 0:
            draw_text_centered(d, cx, 728, "One small core for TUI, CLI, ACP, and plugins.", font(17), mix(BG_BASE, (136, 151, 168), a))
        a = ease_out((t - 2.22) / 0.52)
        if a > 0:
            draw_tracked_centered(
                d, cx, 790, "HARNESS 0.1.0 · LINUX X86-64 · WRITTEN IN BLOOD",
                font(12, True), mix(BG_BASE, FAINT, a), 1.7,
            )


class CliScene:
    def __init__(self, bundle: CaptureBundle, spec: dict, timeline: TerminalTimeline) -> None:
        self.spec = spec
        self.header = spec["header"]
        self.accent = spec["accent"]
        self.duration = spec["duration"]
        self.left = LeftPanel(spec)
        self.card = make_card(CLI_COLS, CLI_ROWS, CLI_FONT, CLI_LINE_H, spec["title"], spec.get("badge", "real CLI capture"))
        self.timeline = timeline
        timeline.finalize()
        self.audio = list(timeline.audio)

    def draw(self, frame: Image.Image, t: float, gt: float) -> None:
        self.left.draw(frame, t)
        self.card.paste(frame)
        self.timeline.draw(frame, t, self.card)


def build_cli_timelines(bundle: CaptureBundle) -> dict[str, TerminalTimeline]:
    cell_w = font(CLI_FONT).getlength("M")
    cli = bundle.cli
    timelines: dict[str, TerminalTimeline] = {}

    # 01 — install & doctor (8.2 s)
    tl = TerminalTimeline(CLI_COLS, CLI_ROWS, CLI_FONT, CLI_LINE_H, cell_w)
    tl.add_cmd(0.35, 1.90, [
        "harness install --yes --json --profile recommended --plugin echo@1.0.0 \\",
        "    | jq -c '{ok, profile, plugin: (.plugins[0] | {id, version, status})}'",
    ])
    tl.add_out(2.40, [cli["install"]], "json")
    tl.add_blank()
    tl.add_cmd(2.95, 0.90, ["harness doctor"])
    tl.add_out(4.00, cli["doctor"].splitlines(), "doctor", stagger=0.06)
    tl.add_blank()
    tl.add_cmd(5.15, 1.00, ["harness extension discover"])
    tl.add_out(6.30, [cli["discover"]], "discover")
    timelines["install"] = tl

    # 02 — native capability tools (10.5 s)
    tl = TerminalTimeline(CLI_COLS, CLI_ROWS, CLI_FONT, CLI_LINE_H, cell_w)
    tl.add_cmd(0.35, 1.90, [
        "harness search --workspace \"$PWD\" --pattern 'fn greet' --backend native --yes \\",
        "    --json | jq -c '.matches[] | {path, line, text}'",
    ])
    tl.add_out(2.40, [cli["search"]], "json")
    tl.add_blank()
    tl.add_cmd(3.05, 2.00, [
        "harness diff --workspace \"$PWD\" --old old.blood --new new.blood --backend native --yes \\",
        "    --json | jq -r '.operations[] | \"\\(.op) \\(.text)\"'",
    ])
    tl.add_out(5.20, cli["diff"].splitlines(), "diff", stagger=0.08)
    tl.add_blank()
    tl.add_cmd(5.80, 1.15, [
        "harness pick --workspace \"$PWD\" --file items --query alp --backend native --yes --json",
    ])
    tl.add_out(7.10, [cli["pick"]], "json")
    tl.add_blank()
    tl.add_cmd(7.60, 1.20, [
        "harness json --workspace \"$PWD\" --file data.json --filter .name --backend native --yes --json",
    ])
    tl.add_out(8.95, [cli["json"]], "json")
    timelines["tools"] = tl

    # 03 — headless ask (7.0 s)
    tl = TerminalTimeline(CLI_COLS, CLI_ROWS, CLI_FONT, CLI_LINE_H, cell_w)
    tl.add_cmd(0.35, 1.15, ["harness ask --json --fake --yes --session showcase inspect"])
    tl.add_out(1.65, cli["ask"].splitlines(), "json", stagger=0.30)
    tl.add_blank()
    tl.add_cmd(3.45, 0.95, ['ls "$XDG_STATE_HOME/harness/sessions/showcase"'])
    tl.add_out(4.50, cli["sessions"].splitlines(), "files", stagger=0.12)
    timelines["ask"] = tl

    # 05 — plugins (9.0 s)
    tl = TerminalTimeline(CLI_COLS, CLI_ROWS, CLI_FONT, CLI_LINE_H, cell_w)
    tl.add_cmd(0.35, 1.35, ["harness extension call echo echo echo 'hello from HarneSSS' --json"])
    tl.add_out(1.85, [cli["call"]], "json")
    tl.add_blank()
    tl.add_cmd(2.45, 1.15, ["harness extension disable echo && harness extension discover"])
    tl.add_out(3.75, cli["disable"].splitlines(), "discover", stagger=0.10)
    tl.add_blank()
    tl.add_cmd(4.35, 1.15, ["harness extension enable echo && harness extension discover"])
    tl.add_out(5.65, cli["enable"].splitlines(), "discover", stagger=0.10)
    tl.add_blank()
    tl.add_cmd(6.15, 1.35, ["harness status --json | jq -c '.extensions | map({id, enabled, capabilities})'"])
    tl.add_out(7.65, [cli["status_ext"]], "json")
    timelines["plugins"] = tl
    return timelines


class TuiScene:
    def __init__(self, bundle: CaptureBundle, spec: dict) -> None:
        self.spec = spec
        self.header = spec["header"]
        self.accent = spec["accent"]
        self.duration = spec["duration"]
        self.left = LeftPanel(spec)
        self.card = make_card(TUI_COLS, TUI_ROWS, TUI_FONT, TUI_LINE_H, "harness tui --fake", "real PTY capture")
        used_keys = ["initial", "inspect", "help", "plugins", "picker", "picker_filtered"]
        for prefix, count in (("type_inspect_", 7), ("type_help_", 5), ("type_plugins_", 8), ("type_pick_", 5), ("type_gr_", 2)):
            used_keys.extend(f"{prefix}{i}" for i in range(1, count + 1))
        self.panes = {key: render_tui_pane(bundle.tui[key]["ansi"], self.card) for key in used_keys}
        # Build ordered frame changes.
        events: list[tuple[float, str]] = [(0.0, "initial")]
        audio: list[tuple[float, str]] = []
        for i in range(1, 8):
            t = TUI_TIMING["type_inspect"][0] + (i - 1) * TUI_TIMING["type_inspect"][1]
            events.append((t, f"type_inspect_{i}"))
            audio.append((t, "key"))
        audio.append((TUI_TIMING["enter_inspect"], "enter"))
        events.append((TUI_TIMING["show_inspect"], "inspect"))
        audio.append((TUI_TIMING["show_inspect"], "pop"))
        for i in range(1, 6):
            t = TUI_TIMING["type_help"][0] + (i - 1) * TUI_TIMING["type_help"][1]
            events.append((t, f"type_help_{i}"))
            audio.append((t, "key"))
        audio.append((TUI_TIMING["enter_help"], "enter"))
        events.append((TUI_TIMING["show_help"], "help"))
        audio.append((TUI_TIMING["show_help"], "pop"))
        for i in range(1, 9):
            t = TUI_TIMING["type_plugins"][0] + (i - 1) * TUI_TIMING["type_plugins"][1]
            events.append((t, f"type_plugins_{i}"))
            audio.append((t, "key"))
        audio.append((TUI_TIMING["enter_plugins"], "enter"))
        events.append((TUI_TIMING["show_plugins"], "plugins"))
        audio.append((TUI_TIMING["show_plugins"], "pop"))
        for i in range(1, 6):
            t = TUI_TIMING["type_pick"][0] + (i - 1) * TUI_TIMING["type_pick"][1]
            events.append((t, f"type_pick_{i}"))
            audio.append((t, "key"))
        audio.append((TUI_TIMING["enter_pick"], "enter"))
        events.append((TUI_TIMING["show_picker"], "picker"))
        audio.append((TUI_TIMING["show_picker"], "pop"))
        events.append((TUI_TIMING["show_gr_1"], "type_gr_1"))
        audio.append((TUI_TIMING["show_gr_1"], "key"))
        events.append((TUI_TIMING["show_gr_2"], "type_gr_2"))
        audio.append((TUI_TIMING["show_gr_2"], "key"))
        events.append((TUI_TIMING["show_filtered"], "picker_filtered"))
        audio.append((TUI_TIMING["show_filtered"], "pop"))
        self.events = sorted(events, key=lambda item: item[0])
        self.event_times = [item[0] for item in self.events]
        self.audio = sorted(audio)

    def draw(self, frame: Image.Image, t: float, gt: float) -> None:
        self.left.draw(frame, t)
        self.card.paste(frame)
        index = max(0, bisect.bisect_right(self.event_times, t) - 1)
        key = self.events[index][1]
        frame.paste(self.panes[key], (self.card.content_x, self.card.content_y))


class AcpScene:
    def __init__(self, bundle: CaptureBundle, spec: dict) -> None:
        self.spec = spec
        self.header = spec["header"]
        self.accent = spec["accent"]
        self.duration = spec["duration"]
        self.left = LeftPanel(spec)
        self.card = make_card(TUI_COLS, TUI_ROWS, TUI_FONT, TUI_LINE_H, "harness acp --fake — stdio trace", "real trace · compact view")
        self.rows = bundle.acp_rows
        assert len(self.rows) == len(ACP_ROW_TIMES)
        self.row_specs = []
        self.audio: list[tuple[float, str]] = []
        detail_cell = font(15).getlength("M")
        method_max = 0
        for row, at in zip(self.rows, ACP_ROW_TIMES):
            segs = highlight_trace_detail(row["detail"])
            assert segs_text(segs) == row["detail"]
            width = len(row["detail"]) * detail_cell
            available = self.card.content_w - 28 - 234 - 14
            assert width <= available, f"ACP detail too wide ({len(row['detail'])} chars): {row['detail']}"
            method_max = max(method_max, font(16, True).getlength(row["method"]))
            self.row_specs.append({"row": row, "at": at, "segs": segs})
            self.audio.append((at, "tick" if row is not self.rows[-1] else "pop"))
        assert method_max <= 150, method_max

    def draw(self, frame: Image.Image, t: float, gt: float) -> None:
        self.left.draw(frame, t)
        self.card.paste(frame)
        d = ImageDraw.Draw(frame)
        x0 = self.card.content_x + 14
        y0 = self.card.content_y + 12
        row_w = self.card.content_w - 28
        row_h = 54
        gap = 6
        dir_colors = {"req": BLUE, "res": GREEN, "note": CYAN}
        dir_fills = {"req": ((25, 41, 60), (44, 68, 95)), "res": ((23, 42, 36), (42, 69, 58)), "note": ((24, 39, 49), (42, 63, 79))}
        f_badge = font(13, True)
        f_method = font(16, True)
        f_detail = font(15)
        detail_cell = f_detail.getlength("M")
        for index, item in enumerate(self.row_specs):
            p = ease_out((t - item["at"]) / 0.22)
            if p <= 0:
                continue
            row = item["row"]
            ry = y0 + index * (row_h + gap)
            xoff = int(round(12 * (1 - p)))
            rx0 = x0 + xoff
            fill = mix(TERM_BG, ROW_BG, p)
            outline = mix(TERM_BG, ROW_BORDER, p)
            d.rounded_rectangle((rx0, ry, rx0 + row_w, ry + row_h), radius=10, fill=fill, outline=outline, width=1)
            tone = row["tone"]
            badge_bg, badge_border = dir_fills[tone]
            bcol = dir_colors[tone]
            bx0, bx1 = rx0 + 12, rx0 + 62
            by0, by1 = ry + 15, ry + 39
            d.rounded_rectangle(
                (bx0, by0, bx1, by1), radius=7,
                fill=mix(fill, badge_bg, p), outline=mix(fill, badge_border, p), width=1,
            )
            draw_text_centered_box(d, (bx0 + bx1) / 2, (by0 + by1) / 2, row["dir"], f_badge, mix(fill, bcol, p))
            draw_text_left_center(d, rx0 + 80, ry + row_h / 2, row["method"], f_method, mix(ROW_BG, TEXT, p))
            dx = rx0 + 238
            baseline_y = ry + row_h // 2 + 5
            col = 0
            for seg in item["segs"]:
                if seg.text:
                    d.text(
                        (dx + col * detail_cell, baseline_y), seg.text,
                        font=font(15, True) if seg.bold else f_detail,
                        fill=mix(ROW_BG, seg.color, p), anchor="ls",
                    )
                    col += len(seg.text)


# ---- renderer --------------------------------------------------------------


class ShowcaseRenderer:
    def __init__(self, bundle: CaptureBundle) -> None:
        self.bundle = bundle
        self.backdrop = Backdrop()
        self.progress_gradient = make_progress_gradient()
        self.black = Image.new("RGB", (W, H), (0, 0, 0))
        self.scenes: list = []
        self.audio_events: list[tuple[float, str]] = []
        self._build_scenes()
        self.total_duration = sum(scene.duration for scene in self.scenes)
        self.starts: list[float] = []
        cursor = 0.0
        for index, scene in enumerate(self.scenes):
            scene.start = cursor
            self.starts.append(cursor)
            for local_t, kind in scene.audio:
                if -0.01 <= local_t <= scene.duration + 0.01:
                    self.audio_events.append((cursor + local_t, kind))
            if index > 0:
                self.audio_events.append((cursor - 0.05, "whoosh"))
            cursor += scene.duration
        self.outro_start = self.scenes[-1].start
        self.tui_start = next(scene.start for scene in self.scenes if isinstance(scene, TuiScene))
        self.poster_time = self.tui_start + 2.35

    def _build_scenes(self) -> None:
        timelines = build_cli_timelines(self.bundle)
        specs_cli = {
            "install": {
                "duration": 8.2, "header": "01 / Install & verify", "accent": GREEN,
                "title": "harness install & doctor — isolated demo workspace",
                "overline": "01 / Install & verify",
                "headline": ["Ready in", "one command."],
                "body": "A pinned catalog, a clean profile, and a fail-closed doctor check.",
                "bullets": [
                    Bullet("recommended profile", "native core + ripgrep", at=2.48),
                    Bullet("pinned plugin", "echo@1.0.0 · verified", at=2.48),
                    Bullet("isolated environment", "own HOME, config, state, cache", at=None),
                    Bullet("doctor", "tools + config + extensions ok", at=4.66),
                ],
                "footnote": "web-search remains off by default.",
                "timeline": "install",
            },
            "tools": {
                "duration": 10.5, "header": "02 / Capability tools", "accent": BLUE,
                "title": "harness search / diff / pick / json — native backends",
                "overline": "02 / Capability tools",
                "headline": ["Native tools.", "Scriptable."],
                "body": "Five capability tools with native Blood backends or classic CLI adapters.",
                "bullets": [
                    Bullet("search", "regex matches as JSON", at=2.48),
                    Bullet("diff", "structured line operations", at=5.28),
                    Bullet("pick", "fuzzy selection from candidates", at=7.18),
                    Bullet("json", "bounded filter over JSON files", at=9.03),
                ],
                "footnote": "find is included — native or backed by fd.",
                "timeline": "tools",
            },
            "ask": {
                "duration": 7.0, "header": "03 / Headless agent", "accent": VIOLET,
                "title": "harness ask --json --fake — NDJSON event stream",
                "overline": "03 / Headless agent",
                "headline": ["Scriptable", "by default."],
                "body": "harness ask streams NDJSON events on stdout, driven by the same core as the TUI and ACP.",
                "bullets": [
                    Bullet("NDJSON stream", "text · tool_result · done", at=1.65),
                    Bullet("tool call", 'read_file returns "MIT\\n"', at=1.95),
                    Bullet("durable session", "session.log + snapshot.bin", at=4.50),
                    Bullet("deterministic demo", "no network; --fake provider", at=None),
                ],
                "footnote": "One session store across CLI, TUI, and ACP.",
                "timeline": "ask",
            },
            "plugins": {
                "duration": 9.0, "header": "05 / Plugins", "accent": AMBER,
                "title": "harness extension — plugin lifecycle",
                "overline": "05 / Plugins",
                "headline": ["Plug in.", "Stay small."],
                "body": "Sidecar plugins speak a framed HNS1 protocol and are verified before every call.",
                "bullets": [
                    Bullet("pinned catalog", "echo@1.0.0 · SHA-256 verified", at=None),
                    Bullet("framed protocol", "HNS1 request → JSON response", at=1.85),
                    Bullet("lifecycle", "call · disable · enable · inspect", at=3.85),
                    Bullet("trust boundary", "trusted user code, not a sandbox", at=None, warn=True),
                ],
                "footnote": "Checksums verify bytes — not signatures.",
                "timeline": "plugins",
            },
        }
        for key in ("install", "tools", "ask",):
            self.scenes.append(CliScene(self.bundle, specs_cli[key], timelines[key]))
        # TUI scene is placed fourth, before plugins. Build scenes in final order explicitly.
        # (Rebuild order list because plugins was created above.)
        inline_cli = [self.scenes[0], self.scenes[1], self.scenes[2]]
        self.scenes = [IntroScene(), *inline_cli]

        tui_bullets = [
            Bullet("inspect", "type a prompt, get a tool call", at=TUI_TIMING["show_inspect"]),
            Bullet("/help", "every command and key binding", at=TUI_TIMING["show_help"]),
            Bullet("/plugins", "installed extensions from lockfile", at=TUI_TIMING["show_plugins"]),
            Bullet("/pick gr", "fuzzy picker finds greet.blood", at=TUI_TIMING["show_filtered"]),
        ]
        self.scenes.append(TuiScene(self.bundle, {
            "duration": TUI_TIMING["duration"], "header": "04 / Interactive TUI", "accent": CORAL,
            "overline": "04 / Interactive TUI",
            "headline": ["The agent,", "at your prompt."],
            "body": "Full-screen TUI on the same core, permissions, and session store.",
            "bullets": tui_bullets,
            "footnote": "HARNESS_THEME=dark|light · shared sessions",
        }))
        self.scenes.append(CliScene(self.bundle, specs_cli["plugins"], timelines["plugins"]))

        acp_bullets = [
            Bullet("handshake", "initialize → protocolVersion 1", at=ACP_ROW_TIMES[1]),
            Bullet("sessions", "session/new → session/prompt", at=ACP_ROW_TIMES[3]),
            Bullet("streaming", "session/update notifications", at=ACP_ROW_TIMES[6]),
            Bullet("stdout hygiene", "JSON-RPC only; errors on stderr", at=ACP_ROW_TIMES[10]),
        ]
        self.scenes.append(AcpScene(self.bundle, {
            "duration": ACP_DURATION, "header": "06 / ACP v1", "accent": CYAN,
            "overline": "06 / ACP v1",
            "headline": ["Speak ACP.", "Over stdio."],
            "body": "ACP clients drive the same agent over newline-delimited JSON-RPC 2.0.",
            "bullets": acp_bullets,
            "footnote": "Compact view of a real JSON-RPC stdio trace.",
        }))
        self.scenes.append(OutroScene())

    def _render_scene(self, scene, local_t: float, global_t: float) -> Image.Image:
        frame = self.backdrop.render(global_t)
        scene.draw(frame, local_t, global_t)
        draw_header(frame, scene.header, scene.accent)
        draw_footer(frame, global_t / self.total_duration, self.progress_gradient)
        return frame

    def render_frame(self, t: float) -> Image.Image:
        t = clamp(t, 0.0, self.total_duration - 1e-6)
        index = max(0, bisect.bisect_right(self.starts, t) - 1)
        scene = self.scenes[index]
        local_t = t - scene.start
        if index > 0 and local_t < FADE:
            prev = self.scenes[index - 1]
            prev_frame = self._render_scene(prev, prev.duration, t)
            cur_frame = self._render_scene(scene, local_t, t)
            alpha = ease_in_out(local_t / FADE)
            frame = Image.blend(prev_frame, cur_frame, alpha)
        else:
            frame = self._render_scene(scene, local_t, t)
        if t < 0.30:
            frame = Image.blend(self.black, frame, ease_in_out(t / 0.30))
        fade_out = 0.58
        if t > self.total_duration - fade_out:
            frame = Image.blend(frame, self.black, ease_in_out((t - (self.total_duration - fade_out)) / fade_out))
        return frame


# ---- audio synthesis -------------------------------------------------------


SAMPLE_RATE = 44100


def _add_bell(L: array, R: array, start: float, freq: float, amp: float, decay: float, pan: float = 0.5, detune: float = 0.0) -> None:
    n = len(L)
    s0 = int(round(start * SAMPLE_RATE))
    if s0 >= n:
        return
    length = min(n - s0, int(round(decay * 6.0 * SAMPLE_RATE)))
    gl = math.sin(pan * math.pi / 2.0)
    gr = math.cos(pan * math.pi / 2.0)
    f2 = freq * 2.0
    phase = 0.0
    for i in range(length):
        tt = i / SAMPLE_RATE
        env = math.exp(-tt / decay) * min(1.0, i / (0.004 * SAMPLE_RATE))
        val = (math.sin(2.0 * math.pi * freq * tt + phase) + 0.24 * math.sin(2.0 * math.pi * f2 * tt)) * env * amp
        L[s0 + i] += val * gl
        R[s0 + i] += val * gr


def _add_key_click(L: array, R: array, start: float, rng: random.Random, variant: int) -> None:
    n = len(L)
    s0 = int(round(start * SAMPLE_RATE))
    if s0 >= n:
        return
    length = int(0.021 * SAMPLE_RATE)
    pan = 0.42 + 0.12 * (variant % 3)
    gl, gr = math.sin(pan * math.pi / 2.0), math.cos(pan * math.pi / 2.0)
    freq = 720.0 + 140.0 * (variant % 4)
    for i in range(length):
        tt = i / SAMPLE_RATE
        env = math.exp(-tt / 0.0045)
        noise = (rng.random() * 2.0 - 1.0) * 0.020
        tone = math.sin(2.0 * math.pi * freq * tt) * 0.032 + math.sin(2.0 * math.pi * 180.0 * tt) * 0.020
        val = env * (noise + tone)
        L[s0 + i] += val * gl
        R[s0 + i] += val * gr


def _add_enter(L: array, R: array, start: float, rng: random.Random) -> None:
    n = len(L)
    s0 = int(round(start * SAMPLE_RATE))
    if s0 >= n:
        return
    length = int(0.085 * SAMPLE_RATE)
    for i in range(length):
        tt = i / SAMPLE_RATE
        env = math.exp(-tt / 0.018)
        val = env * (math.sin(2.0 * math.pi * 155.0 * tt) * 0.060 + (rng.random() * 2.0 - 1.0) * 0.018)
        L[s0 + i] += val * 0.85
        R[s0 + i] += val * 1.0


def _add_pop(L: array, R: array, start: float, variant: int = 0) -> None:
    n = len(L)
    s0 = int(round(start * SAMPLE_RATE))
    if s0 >= n:
        return
    length = min(n - s0, int(0.32 * SAMPLE_RATE))
    f1 = 587.33 if variant % 2 == 0 else 659.25  # D5 / E5
    f2 = 880.00 if variant % 2 == 0 else 987.77  # A5 / B5
    pan = 0.48 if variant % 2 == 0 else 0.54
    gl, gr = math.sin(pan * math.pi / 2.0), math.cos(pan * math.pi / 2.0)
    for i in range(length):
        tt = i / SAMPLE_RATE
        attack = min(1.0, i / (0.005 * SAMPLE_RATE))
        env = math.exp(-tt / 0.085) * attack
        val = (math.sin(2.0 * math.pi * f1 * tt) * 0.055 + math.sin(2.0 * math.pi * f2 * tt) * 0.030) * env
        L[s0 + i] += val * gl
        R[s0 + i] += val * gr


def _add_tick(L: array, R: array, start: float) -> None:
    n = len(L)
    s0 = int(round(start * SAMPLE_RATE))
    if s0 >= n:
        return
    length = min(n - s0, int(0.11 * SAMPLE_RATE))
    for i in range(length):
        tt = i / SAMPLE_RATE
        env = math.exp(-tt / 0.028) * min(1.0, i / (0.003 * SAMPLE_RATE))
        val = math.sin(2.0 * math.pi * 1046.5 * tt) * 0.022 * env
        L[s0 + i] += val * 0.70
        R[s0 + i] += val * 0.80


def _add_chime(L: array, R: array, start: float, pan: float = 0.5) -> None:
    for offset, freq, amp, decay in ((0.0, 587.33, 0.052, 0.11), (0.11, 880.00, 0.044, 0.16), (0.22, 1174.66, 0.028, 0.19)):
        _add_bell(L, R, start + offset, freq, amp, decay, pan)


def _add_whoosh(L: array, R: array, start: float, rng: random.Random, amp: float = 0.030) -> None:
    n = len(L)
    s0 = int(round(start * SAMPLE_RATE))
    if s0 >= n:
        return
    duration = 0.72
    length = min(n - s0, int(duration * SAMPLE_RATE))
    state_l = 0.0
    state_r = 0.0
    for i in range(length):
        tt = i / SAMPLE_RATE
        u = tt / duration
        env = math.sin(math.pi * u) ** 2
        nl = rng.random() * 2.0 - 1.0
        nr = rng.random() * 2.0 - 1.0
        state_l = state_l * 0.86 + nl * 0.14
        state_r = state_r * 0.86 + nr * 0.14
        L[s0 + i] += state_l * env * amp * 2.0
        R[s0 + i] += state_r * env * amp * 2.0


def synthesize_audio(total_duration: float, events: list[tuple[float, str]], path: Path) -> None:
    rng = random.Random(20261225)
    n = int(math.ceil(total_duration * SAMPLE_RATE))
    L = array("f", [0.0]) * n
    R = array("f", [0.0]) * n

    # Warm pad: Dm7 → Bbmaj7 → Fmaj7 → Cadd9, shifted every 4.5 s.
    progression = [
        (146.83, 174.61, 220.00, 261.63),
        (116.54, 146.83, 174.61, 220.00),
        (87.31, 130.81, 164.81, 220.00),
        (130.81, 196.00, 246.94, 293.66),
    ]
    chord_start_step = 4.5
    chord_len = 5.6
    chord_count = int(math.ceil((total_duration + 0.8) / chord_start_step))
    two_pi = 2.0 * math.pi
    for ci in range(chord_count):
        cstart = ci * chord_start_step
        s0 = int(round(cstart * SAMPLE_RATE))
        if s0 >= n:
            break
        length = min(n - s0, int(chord_len * SAMPLE_RATE))
        notes = progression[(ci // 2) % len(progression)] if ci % 2 else progression[ci % len(progression)]
        # Actually alternate A B C D each chord; add a little lift on alternating cycles.
        notes = progression[ci % len(progression)]
        buf = array("f", [0.0]) * length
        for ni, freq in enumerate(notes):
            amp = 0.30 if ni == 0 else 0.22
            # Slow phase offset prevents pure sine stiffness.
            phi = 0.17 * ni
            for i in range(length):
                tt = i / SAMPLE_RATE
                val = math.sin(two_pi * freq * tt + phi) + 0.20 * math.sin(two_pi * freq * 2.0 * tt + 0.4) + 0.06 * math.sin(two_pi * freq * 3.0 * tt)
                buf[i] += val * amp
        attack = int(1.25 * SAMPLE_RATE)
        release = int(1.45 * SAMPLE_RATE)
        for i in range(length):
            env = 1.0
            if i < attack:
                env = ease_in_out(i / attack)
            if i > length - release:
                env = min(env, ease_in_out((length - i) / release))
            lfo = 1.0 + 0.035 * math.sin(two_pi * 0.11 * (cstart + i / SAMPLE_RATE) + ci)
            # Slight stereo motion: opposite-sign tiny LFO keeps the pad from feeling dead-center.
            pan = 0.5 + 0.045 * math.sin(two_pi * 0.047 * (cstart + i / SAMPLE_RATE) + ci * 0.7)
            val = buf[i] * env * lfo * 0.050
            L[s0 + i] += val * (0.55 + pan * 0.9 - 0.45)
            R[s0 + i] += val * (0.55 + (1.0 - pan) * 0.9 - 0.45)
        # Soft arpeggio pluck for each chord.
        order = (0, 2, 3, 1)
        for k, note_index in enumerate(order):
            ptime = cstart + 0.22 + k * 1.08
            if ptime + 0.5 < total_duration:
                _add_bell(L, R, ptime, notes[note_index] * 2.0, 0.023, 0.22, pan=0.34 if k % 2 == 0 else 0.66)

    # Sound effects from captured UI timing.
    key_variant = 0
    for t, kind in sorted(events, key=lambda item: item[0]):
        if t < 0 or t > total_duration:
            continue
        if kind == "key":
            _add_key_click(L, R, t, rng, key_variant)
            key_variant += 1
        elif kind == "enter":
            _add_enter(L, R, t, rng)
        elif kind == "pop":
            _add_pop(L, R, t, key_variant)
            key_variant += 1
        elif kind == "tick":
            _add_tick(L, R, t)
        elif kind == "chime":
            _add_chime(L, R, t)
        elif kind == "whoosh":
            _add_whoosh(L, R, max(0.0, t), rng)

    # Master fades + normalization.
    fade_in = int(0.25 * SAMPLE_RATE)
    fade_out_n = int(0.9 * SAMPLE_RATE)
    for i in range(n):
        g = 1.0
        if i < fade_in:
            g *= i / fade_in
        if i > n - fade_out_n:
            g *= max(0.0, (n - i) / fade_out_n)
        if g != 1.0:
            L[i] *= g
            R[i] *= g
    # Compute RMS on the mixed stereo signal and normalize to a comfortable bed level.
    total_sq = 0.0
    for i in range(0, n, 4):
        total_sq += L[i] * L[i] + R[i] * R[i]
    rms = math.sqrt(total_sq / (2.0 * ((n + 3) // 4)))
    gain = 0.070 / rms if rms > 1e-9 else 1.0
    peak = 0.0
    for i in range(n):
        L[i] *= gain
        R[i] *= gain
        peak = max(peak, abs(L[i]), abs(R[i]))
    if peak > 0.94:
        limiter = 0.94 / peak
        for i in range(n):
            L[i] *= limiter
            R[i] *= limiter
    # Write 16-bit stereo PCM.
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        frames = bytearray(n * 4)
        o = 0
        for i in range(n):
            l = int(max(-1.0, min(1.0, L[i])) * 32767.0)
            r = int(max(-1.0, min(1.0, R[i])) * 32767.0)
            frames[o] = l & 0xFF
            frames[o + 1] = (l >> 8) & 0xFF if l >= 0 else ((l + 65536) >> 8) & 0xFF
            frames[o + 2] = r & 0xFF
            frames[o + 3] = (r >> 8) & 0xFF if r >= 0 else ((r + 65536) >> 8) & 0xFF
            o += 4
        wav.writeframes(bytes(frames))


# ---- encoding --------------------------------------------------------------


def encode_film(renderer: ShowcaseRenderer, audio_path: Path, final_path: Path, poster_path: Path, log=print) -> None:
    total_frames = int(math.ceil(renderer.total_duration * FPS))
    poster_index = int(round(renderer.poster_time * FPS))
    tmp_dir = Path(tempfile.mkdtemp(prefix="harnes-showcase-encode-"))
    video_only = tmp_dir / "video.mp4"
    encoder = subprocess.Popen(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v", "libx264", "-preset", "medium", "-crf", "17",
            "-profile:v", "high", "-level", "4.1",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-movflags", "+faststart", str(video_only),
        ],
        stdin=subprocess.PIPE,
    )
    assert encoder.stdin is not None
    started = time.monotonic()
    try:
        for index in range(total_frames):
            t = index / FPS
            frame = renderer.render_frame(t)
            if index == poster_index:
                frame.save(poster_path)
            encoder.stdin.write(frame.tobytes())
            if index % 180 == 0 or index == total_frames - 1:
                elapsed = time.monotonic() - started
                log(f"  frame {index + 1:4d}/{total_frames}  t={t:5.1f}s  ({elapsed:5.1f}s elapsed)")
        encoder.stdin.close()
        code = encoder.wait()
        if code != 0:
            raise RuntimeError(f"ffmpeg video encode failed with exit {code}")
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(video_only), "-i", str(audio_path),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-shortest", "-movflags", "+faststart", str(final_path),
            ],
            check=True,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def build(output: Path = VIDEO_PATH, poster: Path = POSTER_PATH, log=print) -> ShowcaseRenderer:
    log("Capturing real CLI, TUI, plugin, and ACP behavior in an isolated demo workspace...")
    bundle = capture_all()
    log("Building motion timeline...")
    renderer = ShowcaseRenderer(bundle)
    log(f"Timeline: {renderer.total_duration:.1f}s, {len(renderer.scenes)} scenes, {round(renderer.total_duration * FPS)} frames at {FPS} fps")
    tmp_dir = Path(tempfile.mkdtemp(prefix="harnes-showcase-audio-"))
    audio_path = tmp_dir / "audio.wav"
    try:
        log("Synthesizing audio bed and UI cues...")
        synth_start = time.monotonic()
        synthesize_audio(renderer.total_duration, renderer.audio_events, audio_path)
        log(f"  audio ready in {time.monotonic() - synth_start:.1f}s ({len(renderer.audio_events)} cue events)")
        log("Rendering frames and encoding video...")
        encode_film(renderer, audio_path, output, poster, log=log)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    log(f"Wrote {output}")
    log(f"Wrote {poster}")
    return renderer


def main() -> None:
    build()


if __name__ == "__main__":
    main()
