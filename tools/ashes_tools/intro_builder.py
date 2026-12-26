#!/usr/bin/env python3
"""Generate Fallout-1-style CRT intro slideshow (/ASHES/INTRO.DAT, INT1 format).

4 atmospheric 160x80 slides (rendered 2x2 with subtle scanlines into 320x160):
  1. Bunker Sector-7 blast door & amber beacon
  2. Scorched wasteland sunset, ruined skyline & glowing rad crater
  3. Substation Beacon silhouette & pulsing green radio tower
  4. Title card: "ПЕПЕЛ-7" emblem

Format (INT1):
  Header (60 bytes):
    magic    4s  b"INT1"
    w, h     BB  160, 80
    count    B   4
    pal_cnt  B   16
    rsv      I   0
    palette  48B (16 * RGB, 6-bit VGA 0..63)
  Slide table (count * 4 bytes):
    data_off u16 (relative to start of file)
    data_len u16 (RLE byte length)
  RLE stream per slide:
    pairs (run_len u8 [1..255], color_idx u8 [0..15]) decoding to 160*80=12800 bytes.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path
from typing import List, Tuple

IW, IH = 160, 80
OUT_INTRO = Path(__file__).resolve().parents[2] / "lama_os" / "disk_root" / "ASHES" / "INTRO.DAT"

# 16-color 6-bit VGA palette: wasteland / bunker / CRT phosphor aesthetic
PALETTE: List[Tuple[int, int, int]] = [
    (0,  0,  0),   # 0: pure black
    (4,  6,  5),   # 1: deep bunker shadow
    (10, 12, 11),  # 2: dark steel
    (20, 22, 20),  # 3: concrete mid
    (34, 36, 32),  # 4: concrete light
    (54, 56, 50),  # 5: off-white / highlight
    (5,  22, 8),   # 6: CRT green dark
    (14, 52, 18),  # 7: CRT green bright
    (26, 62, 20),  # 8: radiation lime glow
    (20, 10, 4),   # 9: dark rust / sunset low
    (42, 18, 6),   # 10: burnt orange sky
    (58, 36, 10),  # 11: amber bright / beacon
    (62, 52, 24),  # 12: pale yellow sun / spark
    (48, 12, 10),  # 13: danger crimson
    (18, 14, 10),  # 14: scorched earth / silhouette
    (30, 22, 12),  # 15: dusty sand / haze
]


def _blank(c: int = 0) -> List[List[int]]:
    return [[c for _ in range(IW)] for _ in range(IH)]


def _px(buf: List[List[int]], x: int, y: int, c: int) -> None:
    if 0 <= x < IW and 0 <= y < IH:
        buf[y][x] = c


def _rect(buf: List[List[int]], x: int, y: int, w: int, h: int, c: int) -> None:
    for yy in range(max(0, y), min(IH, y + h)):
        for xx in range(max(0, x), min(IW, x + w)):
            buf[yy][xx] = c


def _disc(buf: List[List[int]], cx: int, cy: int, r: int, c: int) -> None:
    r2 = r * r
    for yy in range(max(0, cy - r), min(IH, cy + r + 1)):
        for xx in range(max(0, cx - r), min(IW, cx + r + 1)):
            if (xx - cx) ** 2 + (yy - cy) ** 2 <= r2:
                buf[yy][xx] = c


def _ring(buf: List[List[int]], cx: int, cy: int, r0: int, r1: int, c: int) -> None:
    r02, r12 = r0 * r0, r1 * r1
    for yy in range(max(0, cy - r1), min(IH, cy + r1 + 1)):
        for xx in range(max(0, cx - r1), min(IW, cx + r1 + 1)):
            d2 = (xx - cx) ** 2 + (yy - cy) ** 2
            if r02 <= d2 <= r12:
                buf[yy][xx] = c


def _line(buf: List[List[int]], x0: int, y0: int, x1: int, y1: int, c: int) -> None:
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    while True:
        _px(buf, x0, y0, c)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x0 += sx
        if e2 < dx:
            err += dx
            y0 += sy


def _hash(x: int, y: int) -> int:
    v = (x * 374761393 + y * 668265263) ^ 0x5BF03635
    v = ((v ^ (v >> 13)) * 1274126177) & 0xFFFFFFFF
    return v ^ (v >> 16)


def _draw_digit_7(buf: List[List[int]], ox: int, oy: int, scale: int, col: int) -> None:
    art = [
        "#####",
        "   ##",
        "  ## ",
        "  ## ",
        " ##  ",
        " ##  ",
        " ##  ",
    ]
    for ry, row in enumerate(art):
        for rx, ch in enumerate(row):
            if ch == "#":
                _rect(buf, ox + rx * scale, oy + ry * scale, scale, scale, col)


def _apply_vignette_and_grain(buf: List[List[int]], seed: int = 0) -> None:
    for y in range(IH):
        for x in range(IW):
            if x < 2 or x >= IW - 2 or y < 2 or y >= IH - 2:
                buf[y][x] = 0
            elif x < 4 or x >= IW - 4 or y < 4 or y >= IH - 4:
                if buf[y][x] > 2 and ((x + y) & 1) == 0:
                    buf[y][x] = 1
            elif (_hash(x + seed, y + seed * 3) & 127) == 0 and buf[y][x] == 0:
                buf[y][x] = 1


def slide_bunker() -> List[List[int]]:
    """Slide 1: Massive Vault Sector-7 gear blast door."""
    b = _blank(1)
    # Concrete tunnel ribs receding inward
    for i in range(6):
        t = i * 6
        c = 3 if i % 2 == 0 else 2
        _rect(b, t, t // 2, IW - t * 2, IH - t, c)
        _rect(b, t + 2, t // 2 + 2, IW - t * 2 - 4, IH - t - 4, 1)
    # Heavy bulkhead surround
    _rect(b, 26, 6, 108, 68, 2)
    _rect(b, 28, 8, 104, 64, 3)
    _rect(b, 32, 12, 96, 56, 1)

    # Amber emergency beacon glow above door
    _disc(b, 80, 10, 12, 9)
    _disc(b, 80, 10, 7, 10)
    _disc(b, 80, 10, 3, 11)
    _px(b, 80, 10, 12)

    # Gear teeth around blast door
    cx, cy = 80, 42
    for ang_i in range(12):
        a = ang_i * (math.pi / 6.0)
        tx = int(cx + math.cos(a) * 28)
        ty = int(cy + math.sin(a) * 24)
        _rect(b, tx - 3, ty - 3, 6, 6, 4)
        _rect(b, tx - 2, ty - 2, 4, 4, 2)

    # Round steel door
    _disc(b, cx, cy, 26, 2)
    _ring(b, cx, cy, 23, 26, 4)
    _disc(b, cx, cy, 22, 3)
    _ring(b, cx, cy, 17, 20, 2)
    _disc(b, cx, cy, 16, 2)

    # Big yellow "7" painted on the door
    _draw_digit_7(b, cx - 7, cy - 10, 3, 11)
    _draw_digit_7(b, cx - 8, cy - 11, 3, 12)

    # Hazard stripe floor at bottom
    _rect(b, 0, 68, IW, 12, 2)
    for x in range(0, IW, 12):
        _rect(b, x, 70, 6, 4, 11 if (x // 12) % 2 == 0 else 1)

    # Side CRT console with glowing green pixels
    _rect(b, 12, 36, 12, 26, 2)
    _rect(b, 14, 39, 8, 9, 6)
    _rect(b, 15, 41, 6, 1, 7)
    _rect(b, 15, 43, 4, 1, 7)
    _px(b, 16, 54, 13)
    _px(b, 20, 54, 7)

    _apply_vignette_and_grain(b, 1)
    return b


def slide_wasteland() -> List[List[int]]:
    """Slide 2: Scorched wasteland sunset, ruined skyline & glowing crater."""
    b = _blank(0)
    # Sunset sky bands
    for y in range(44):
        if y < 10:
            c = 0
        elif y < 18:
            c = 9 if (y & 1) == 0 else 0
        elif y < 26:
            c = 9
        elif y < 34:
            c = 10
        elif y < 40:
            c = 11
        else:
            c = 12 if y == 42 else 11
        _rect(b, 0, y, IW, 1, c)

    # Sun disc low on horizon
    _disc(b, 108, 36, 13, 11)
    _disc(b, 108, 36, 9, 12)
    _disc(b, 108, 36, 5, 5)

    # Ruined city skyline silhouettes
    buildings = [
        (4, 24, 10), (16, 18, 12), (30, 28, 9), (41, 14, 14),
        (58, 26, 11), (72, 32, 8), (122, 22, 13), (138, 16, 12), (151, 29, 8),
    ]
    for bx, by, bw in buildings:
        _rect(b, bx, by, bw, 44 - by, 14)
        # Broken top notches
        _rect(b, bx + bw // 2, by, bw // 3, 4, 9 if by < 26 else 10)
        # Dim lit window embers
        if bw >= 12:
            _px(b, bx + 3, by + 8, 11)
            _px(b, bx + 7, by + 12, 10)

    # Ground plane
    for y in range(44, IH):
        c = 14 if y < 52 else (15 if y < 60 else 14)
        _rect(b, 0, y, IW, 1, c)

    # Cracked highway leading into horizon
    for y in range(44, IH):
        t = (y - 44) / 36.0
        half = int(2 + t * 28)
        cx = int(80 - t * 14)
        _rect(b, cx - half, y, half * 2, 1, 2)
        if y % 6 < 3:
            _px(b, cx, y, 12)

    # Radioactive glowing crater on right
    for yy in range(52, 74):
        for xx in range(96, 150):
            dx = (xx - 122) / 22.0
            dy = (yy - 62) / 9.0
            d = dx * dx + dy * dy
            if d < 0.25:
                b[yy][xx] = 8
            elif d < 0.55:
                b[yy][xx] = 7
            elif d < 0.85:
                b[yy][xx] = 6
            elif d < 1.05:
                b[yy][xx] = 1

    # Dead gnarled signpost
    _line(b, 26, 42, 26, 68, 1)
    _line(b, 27, 42, 27, 68, 1)
    _rect(b, 16, 44, 22, 6, 10)
    _rect(b, 18, 46, 16, 1, 1)

    _apply_vignette_and_grain(b, 2)
    return b


def slide_beacon() -> List[List[int]]:
    """Slide 3: Substation Beacon silhouette & green pulsing radio tower."""
    b = _blank(0)
    # Dark green stormy night sky
    for y in range(48):
        if y < 14:
            c = 0
        elif y < 30:
            c = 1 if (y & 1) == 0 else 0
        else:
            c = 6 if y > 40 else 1
        _rect(b, 0, y, IW, 1, c)

    # Pulsing concentric radio waves from tower top
    tx, ty = 92, 18
    for r in (10, 18, 28, 38):
        _ring(b, tx, ty, r, r, 6 if r > 20 else 7)
    _disc(b, tx, ty, 3, 8)
    _px(b, tx, ty, 5)

    # Ground ridge
    for x in range(IW):
        hy = 48 + int(math.sin(x * 0.05) * 4 + math.cos(x * 0.13) * 2)
        _rect(b, x, hy, 1, IH - hy, 1)

    # Distant mountain silhouette
    for x in range(IW):
        my = 42 - int(abs(math.sin(x * 0.035 + 0.8)) * 12)
        _rect(b, x, my, 1, 48 - my, 2 if x > 60 else 1)

    # Radio tower lattice
    _line(b, tx, ty, tx - 14, 54, 4)
    _line(b, tx, ty, tx + 14, 54, 4)
    for step in range(4):
        y0 = 24 + step * 8
        hw = 2 + step * 3
        _line(b, tx - hw, y0, tx + hw, y0, 3)
        _line(b, tx - hw, y0, tx + hw + 2, y0 + 7, 2)
        _line(b, tx + hw, y0, tx - hw - 2, y0 + 7, 2)

    # Substation concrete blockhouse
    _rect(b, 48, 48, 66, 22, 2)
    _rect(b, 50, 50, 62, 18, 1)
    # Lit green CRT windows
    for wx in (56, 68, 80, 96):
        _rect(b, wx, 54, 8, 5, 6)
        _rect(b, wx + 1, 55, 6, 3, 7)
    _rect(b, 60, 62, 12, 8, 3)  # heavy door

    # Glowing wire leading across foreground
    _line(b, 0, 66, 48, 58, 7)
    _line(b, 0, 67, 48, 59, 6)

    # Stars
    for i in range(28):
        sx = _hash(i, 11) % IW
        sy = _hash(i, 29) % 34
        if b[sy][sx] == 0:
            b[sy][sx] = 4 if (i % 4 == 0) else 3

    _apply_vignette_and_grain(b, 3)
    return b


def slide_title() -> List[List[int]]:
    """Slide 4: Bold 'ПЕПЕЛ-7' title card with radiation emblem."""
    b = _blank(1)
    # Subtle horizontal CRT grid backdrop
    for y in range(6, IH - 6, 6):
        _rect(b, 6, y, IW - 12, 1, 6)
    for x in range(6, IW - 6, 12):
        _rect(b, x, 6, 1, IH - 12, 2)

    # Outer double frame
    _rect(b, 4, 4, IW - 8, 1, 7)
    _rect(b, 4, IH - 5, IW - 8, 1, 7)
    _rect(b, 4, 4, 1, IH - 8, 7)
    _rect(b, IW - 5, 4, 1, IH - 8, 7)
    _rect(b, 7, 7, IW - 14, 1, 11)
    _rect(b, 7, IH - 8, IW - 14, 1, 11)

    # Small glowing radiation trefoil emblem centered at top
    ecx, ecy = 80, 22
    _ring(b, ecx, ecy, 10, 11, 11)
    for a_deg in (30, 150, 270):
        for r in range(4, 10):
            for da in range(-22, 23, 4):
                ang = math.radians(a_deg + da)
                _px(b, int(ecx + math.cos(ang) * r), int(ecy + math.sin(ang) * r), 11)
    _disc(b, ecx, ecy, 2, 1)
    _px(b, ecx, ecy, 12)

    # Blocky title banner "ПЕПЕЛ-7" rendered at 3x scale using simple 5x5 shapes
    letters = {
        "П": ["#####", "#   #", "#   #", "#   #", "#   #"],
        "Е": ["#####", "#    ", "#### ", "#    ", "#####"],
        "Л": [" ####", " #  #", " #  #", "#   #", "#   #"],
        "-": ["     ", "     ", "#####", "     ", "     "],
        "7": ["#####", "   ##", "  ## ", " ##  ", " ##  "],
    }
    word = "ПЕПЕЛ-7"
    sc = 3
    total_w = len(word) * (5 * sc + 2) - 2
    ox = (IW - total_w) // 2
    oy = 40
    for ch in word:
        pat = letters[ch]
        for ry, row in enumerate(pat):
            for rx, p in enumerate(row):
                if p == "#":
                    _rect(b, ox + rx * sc + 1, oy + ry * sc + 1, sc, sc, 9)
                    _rect(b, ox + rx * sc, oy + ry * sc, sc, sc, 11)
                    _rect(b, ox + rx * sc, oy + ry * sc, sc, 1, 12)
        ox += 5 * sc + 2

    # Accent phosphor bar under logo
    _rect(b, 26, 61, 108, 2, 7)
    _rect(b, 40, 65, 80, 1, 6)

    _apply_vignette_and_grain(b, 4)
    return b


def rle_encode(buf: List[List[int]]) -> bytes:
    flat = [p for row in buf for p in row]
    out = bytearray()
    i = 0
    n = len(flat)
    while i < n:
        c = flat[i] & 0x0F
        run = 1
        while i + run < n and run < 255 and (flat[i + run] & 0x0F) == c:
            run += 1
        out.append(run)
        out.append(c)
        i += run
    return bytes(out)


def build_intro() -> bytes:
    slides = [slide_bunker(), slide_wasteland(), slide_beacon(), slide_title()]
    encoded = [rle_encode(s) for s in slides]

    hdr_sz = 60
    tbl_sz = len(encoded) * 4
    cur_off = hdr_sz + tbl_sz

    tbl = bytearray()
    blob = bytearray()
    for data in encoded:
        tbl.extend(struct.pack("<HH", cur_off, len(data)))
        blob.extend(data)
        cur_off += len(data)

    pal_bytes = bytearray()
    for r, g, b in PALETTE:
        pal_bytes.extend((r & 63, g & 63, b & 63))

    header = struct.pack("<4sBBBBI", b"INT1", IW, IH, len(encoded), len(PALETTE), 0) + bytes(pal_bytes)
    assert len(header) == hdr_sz
    return header + bytes(tbl) + bytes(blob)


def write_initial_intro(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "INTRO.DAT").write_bytes(build_intro())


def main() -> int:
    data = build_intro()
    OUT_INTRO.parent.mkdir(parents=True, exist_ok=True)
    OUT_INTRO.write_bytes(data)
    print(f"[OK] Built INT1 intro slideshow -> {OUT_INTRO} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
