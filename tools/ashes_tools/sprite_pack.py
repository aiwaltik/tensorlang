#!/usr/bin/env python3
"""Procedural isometric 2:1 (32x32) sprite & palette generator for Ashes of Sector 7.

Includes:
- 112-color 6-bit VGA DAC palette with tonal ramps
- 128-byte hue-preserving dimming LUT
- Seamless 32x16 isometric floor tiles & extruded 3D bunker objects
- Detailed sculpted characters (Hero N/E/S/W + stride frames, Friendly NPC, Raider)
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import List, Tuple

RGB = Tuple[int, int, int]
SPR_W = 32
SPR_H = 32
PAL_COUNT = 112


def _ramp(dark: RGB, light: RGB, steps: int = 8) -> List[RGB]:
    out: List[RGB] = []
    for i in range(steps):
        t = i / (steps - 1) if steps > 1 else 0.0
        r = max(0, min(63, int(round(dark[0] + (light[0] - dark[0]) * t))))
        g = max(0, min(63, int(round(dark[1] + (light[1] - dark[1]) * t))))
        b = max(0, min(63, int(round(dark[2] + (light[2] - dark[2]) * t))))
        out.append((r, g, b))
    return out


def build_palette() -> List[RGB]:
    """Build 112-color 6-bit (0..63) Fallout wasteland / bunker palette."""
    pal: List[RGB] = [(0, 0, 0)] * PAL_COUNT
    ui: List[RGB] = [
        (0, 0, 0),      # 0: transparent / pure black
        (5, 7, 6),      # 1: panel dark
        (12, 14, 13),   # 2: steel mid
        (24, 26, 24),   # 3: UI gray
        (56, 58, 52),   # 4: off-white
        (16, 56, 20),   # 5: CRT phosphor bright
        (6, 24, 9),     # 6: CRT phosphor dark
        (60, 42, 10),   # 7: amber bright
        (54, 14, 12),   # 8: warning red
        (14, 38, 48),   # 9: cyan-blue
        (36, 52, 16),   # 10: hazard olive
        (46, 28, 12),   # 11: brass
        (18, 20, 18),   # 12: dark slate
        (34, 36, 32),   # 13: light slate
        (62, 54, 24),   # 14: muted yellow (road line)
        (8, 10, 9),     # 15: charcoal shadow
    ]
    for i, c in enumerate(ui):
        pal[i] = c

    ramps: List[Tuple[int, RGB, RGB]] = [
        (16, (16, 12, 7), (46, 37, 22)),   # Desert sand
        (24, (11, 13, 11), (34, 36, 31)),  # Bunker concrete
        (32, (8, 9, 10), (38, 40, 42)),    # Steel bulkhead wall
        (40, (14, 6, 4), (48, 22, 10)),    # Rust / hazard iron
        (48, (8, 8, 9), (24, 24, 26)),     # Cracked asphalt road
        (56, (6, 16, 4), (30, 58, 14)),    # Radiation glow
        (64, (7, 15, 25), (26, 48, 63)),   # Hero blue-steel jumpsuit
        (72, (14, 9, 4), (44, 30, 14)),    # Wood / leather / crate
        (80, (9, 15, 8), (32, 46, 24)),    # Friendly NPC olive coat
        (88, (16, 5, 5), (54, 18, 14)),    # Raider crimson armor
        (96, (26, 16, 11), (58, 44, 32)),  # Warm skin
        (104, (2, 2, 2), (16, 16, 16)),    # Deep soot / outline / shadows
    ]
    for base, c0, c1 in ramps:
        for i, col in enumerate(_ramp(c0, c1, 8)):
            pal[base + i] = col
    return pal


def build_dim_lut(pal: List[RGB]) -> bytes:
    """Create 128-byte LUT dimming each palette entry by ~45% within the palette."""
    lut = bytearray(128)
    for idx in range(PAL_COUNT):
        if idx == 0:
            lut[idx] = 0
            continue
        r, g, b = pal[idx]
        tr, tg, tb = int(r * 0.45), int(g * 0.45), int(b * 0.45)
        best = 1
        best_d = 10**9
        for j in range(1, PAL_COUNT):
            rj, gj, bj = pal[j]
            d = (rj - tr) ** 2 + (gj - tg) ** 2 + (bj - tb) ** 2
            if d < best_d:
                best_d = d
                best = j
        lut[idx] = best
    return bytes(lut)


def _canvas() -> List[List[int]]:
    return [[0 for _ in range(SPR_W)] for _ in range(SPR_H)]


def _px(c: List[List[int]], x: int, y: int, col: int) -> None:
    if 0 <= x < SPR_W and 0 <= y < SPR_H:
        c[y][x] = col


def _rect(c: List[List[int]], x: int, y: int, w: int, h: int, col: int) -> None:
    for yy in range(max(0, y), min(SPR_H, y + h)):
        for xx in range(max(0, x), min(SPR_W, x + w)):
            c[yy][xx] = col


def _flat(c: List[List[int]]) -> bytes:
    out = bytearray()
    for row in c:
        out.extend(row)
    return bytes(out)


def _hash(x: int, y: int, seed: int) -> int:
    return ((x * 73 + y * 151 + seed * 37) ^ (x * y * 17)) & 0xFF


def _in_diamond(x: int, y: int, cy: int = 23) -> bool:
    dx = abs(x - 15.5)
    dy = abs(y - cy)
    return (dx / 16.0 + dy / 8.0) <= 1.0


def _fill_diamond(c: List[List[int]], base_col: int, seed: int, dither_lo: int, dither_hi: int, cy: int = 23) -> None:
    for y in range(max(0, cy - 8), min(SPR_H, cy + 9)):
        for x in range(SPR_W):
            if _in_diamond(x, y, cy):
                h = _hash(x, y, seed)
                col = base_col
                if h < 45:
                    col = dither_lo
                elif h > 220:
                    col = dither_hi
                c[y][x] = col


def _diamond_edge(c: List[List[int]], col_top: int, col_bot: int, cy: int = 23) -> None:
    for y in range(max(0, cy - 8), min(SPR_H, cy + 9)):
        for x in range(SPR_W):
            if not _in_diamond(x, y, cy):
                continue
            on_edge = (
                not _in_diamond(x - 1, y, cy)
                or not _in_diamond(x + 1, y, cy)
                or not _in_diamond(x, y - 1, cy)
                or not _in_diamond(x, y + 1, cy)
            )
            if on_edge:
                c[y][x] = col_top if y <= cy else col_bot


def _iso_box(
    c: List[List[int]],
    height: int,
    top_col: int,
    top_lo: int,
    top_hi: int,
    left_col: int,
    left_dk: int,
    right_col: int,
    right_dk: int,
    base_cy: int = 23,
) -> None:
    top_cy = base_cy - height
    for y in range(top_cy, base_cy + 9):
        for x in range(SPR_W):
            if x < 16:
                edge_top = top_cy + (x // 2)
                edge_bot = base_cy + (x // 2)
                if edge_top <= y <= edge_bot:
                    h = _hash(x, y, 7)
                    c[y][x] = left_dk if (y == edge_bot or h < 26) else left_col
            else:
                rx = 31 - x
                edge_top = top_cy + (rx // 2)
                edge_bot = base_cy + (rx // 2)
                if edge_top <= y <= edge_bot:
                    h = _hash(x, y, 9)
                    c[y][x] = right_dk if (y == edge_bot or h < 26) else right_col

    for y in range(top_cy + 7, base_cy + 8):
        _px(c, 15, y, left_col)
        _px(c, 16, y, right_dk)

    _fill_diamond(c, top_col, 5, top_lo, top_hi, cy=top_cy)
    _diamond_edge(c, top_hi, top_lo, cy=top_cy)


def make_sand() -> bytes:
    c = _canvas()
    _fill_diamond(c, 19, 1, 18, 21)
    _diamond_edge(c, 20, 17)
    for x, y in ((11, 22), (12, 22), (20, 24), (21, 24), (16, 20)):
        _px(c, x, y, 17)
        _px(c, x, y - 1, 22)
    return _flat(c)


def make_concrete() -> bytes:
    c = _canvas()
    _fill_diamond(c, 27, 2, 26, 29)
    _diamond_edge(c, 30, 24)
    for x, y in ((12, 22), (13, 23), (14, 23), (15, 24), (16, 25)):
        _px(c, x, y, 24)
    return _flat(c)


def make_road() -> bytes:
    c = _canvas()
    _fill_diamond(c, 50, 3, 49, 52)
    _diamond_edge(c, 53, 48)
    for i in range(-3, 4):
        _px(c, 15 + i * 2, 23 + i, 14)
        _px(c, 16 + i * 2, 23 + i, 14)
    return _flat(c)


def make_rad() -> bytes:
    c = _canvas()
    _fill_diamond(c, 18, 4, 17, 20)
    for y in range(16, 31):
        for x in range(4, 28):
            if not _in_diamond(x, y):
                continue
            d2 = ((x - 15.5) / 1.5) ** 2 + (y - 23) ** 2
            if d2 < 24:
                c[y][x] = 56
            if d2 < 16:
                c[y][x] = 58
            if d2 < 9:
                c[y][x] = 61
            if d2 < 4:
                c[y][x] = 63
    return _flat(c)


def make_exit() -> bytes:
    c = _canvas()
    _fill_diamond(c, 12, 8, 15, 2)
    _diamond_edge(c, 5, 6)
    for i in range(4):
        _px(c, 11 + i, 20 + i, 5)
        _px(c, 12 + i, 20 + i, 5)
        _px(c, 11 + i, 26 - i, 5)
        _px(c, 12 + i, 26 - i, 5)
    for i in range(3):
        _px(c, 16 + i, 21 + i, 6)
        _px(c, 16 + i, 25 - i, 6)
    _px(c, 15, 23, 5)
    _px(c, 19, 23, 5)
    return _flat(c)


def make_wall() -> bytes:
    c = _canvas()
    _iso_box(c, 13, 36, 35, 38, 35, 33, 34, 32)
    for x in range(1, 15):
        _px(c, x, 16 + (x // 2), 33)
    for x in range(17, 31):
        rx = 31 - x
        _px(c, x, 16 + (rx // 2), 32)
    for rx, ry in ((4, 15), (10, 18), (4, 21), (10, 24)):
        _px(c, rx, ry, 37)
    for rx, ry in ((21, 18), (27, 15), (21, 24), (27, 21)):
        _px(c, rx, ry, 36)
    _px(c, 22, 21, 41)
    _px(c, 22, 22, 40)
    return _flat(c)


def make_door_closed() -> bytes:
    c = _canvas()
    _iso_box(c, 13, 36, 34, 38, 43, 40, 42, 40)
    for x in range(1, 15):
        _px(c, x, 16 + (x // 2), 41)
    for x in range(17, 31):
        rx = 31 - x
        _px(c, x, 16 + (rx // 2), 40)
    for x in range(2, 15):
        _px(c, x, 21 + (x // 2), 7 if ((x // 2) % 2 == 0) else 15)
    for x in range(17, 30):
        rx = 31 - x
        _px(c, x, 21 + (rx // 2), 7 if ((x // 2) % 2 == 0) else 15)
    _rect(c, 20, 17, 3, 3, 36)
    _px(c, 21, 18, 5)
    return _flat(c)


def make_door_open() -> bytes:
    c = _canvas()
    _fill_diamond(c, 27, 2, 26, 29)
    _diamond_edge(c, 30, 24)
    _rect(c, 2, 13, 2, 10, 35)
    _rect(c, 28, 13, 2, 10, 34)
    _px(c, 2, 13, 38)
    _px(c, 3, 13, 37)
    _px(c, 28, 13, 37)
    _px(c, 29, 13, 36)
    return _flat(c)


def make_term() -> bytes:
    c = _canvas()
    _fill_diamond(c, 27, 2, 26, 29)
    _diamond_edge(c, 30, 24)
    _rect(c, 9, 23, 14, 3, 105)
    _rect(c, 10, 7, 12, 17, 34)
    _rect(c, 10, 7, 12, 2, 38)
    _rect(c, 10, 7, 1, 17, 37)
    _rect(c, 21, 7, 1, 17, 32)
    _rect(c, 12, 10, 8, 6, 6)
    _rect(c, 12, 11, 8, 1, 5)
    _rect(c, 13, 13, 5, 1, 5)
    _rect(c, 12, 18, 8, 3, 36)
    _px(c, 13, 18, 8)
    _px(c, 15, 18, 7)
    _px(c, 17, 18, 5)
    return _flat(c)


def make_crate() -> bytes:
    c = _canvas()
    _iso_box(c, 7, 77, 75, 79, 76, 73, 74, 72)
    for y in range(19, 27):
        _px(c, 2, y, 33)
        _px(c, 29, y, 32)
    for y in range(23, 31):
        _px(c, 15, y, 34)
        _px(c, 16, y, 32)
    return _flat(c)


def _outline_sprite(c: List[List[int]], outline_col: int = 104) -> None:
    orig = [row[:] for row in c]
    for y in range(SPR_H):
        for x in range(SPR_W):
            if orig[y][x] != 0:
                continue
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < SPR_W and 0 <= ny < SPR_H and orig[ny][nx] != 0 and orig[ny][nx] != 105:
                    c[y][x] = outline_col
                    break


def _paint_shadow(c: List[List[int]]) -> None:
    for y in range(22, 27):
        for x in range(9, 23):
            if ((x - 15.5) / 6.0) ** 2 + ((y - 24.0) / 2.2) ** 2 <= 1.0:
                if c[y][x] == 0:
                    c[y][x] = 105


def _draw_art(c: List[List[int]], rows: List[str], cmap: dict[str, int], oy: int = 1, ox: int = 0) -> None:
    """Blit clean hand-sculpted ASCII pixel-art onto 32x32 canvas."""
    for ry, line in enumerate(rows):
        for rx, ch in enumerate(line):
            col = cmap.get(ch, 0)
            if col != 0:
                _px(c, ox + rx, oy + ry, col)


# Hand-sculpted anatomical 16x24 pixel-art templates (centered at x=8..23, y=1..24)
# Legend:
#   H/h = hair/helmet dark/light, S/s = skin light/shadow, E = eye/visor
#   A/a/d = armor hi/mid/dark, P/p = pauldron/trim/belt accent
#   L/l = leather/backpack/pouch/strap, B/b = boots/pants dark/shadow
#   G/g = gun metal light/dark, M = respirator mask

ART_FRONT_IDLE = [
    "     HHHHHH     ",
    "    HHHHHHHH    ",
    "    hSSSSSSh    ",
    "    SSESSESS    ",
    "    SSssssSS    ",
    "     sSSSSs     ",
    "   AAdPPPPdAA   ",
    "  AAAaaLLaaAAA  ",
    "  AAaaaaLLaaAA  ",
    "  AaaaallaaagG  ",
    "  sAaaaLLaaagg  ",
    "  ssaaaaaaaag   ",
    "   bbbPPPPbbb   ",
    "   BaaBBBBaaB   ",
    "   BaaBBBBaaB   ",
    "   Baa    aaB   ",
    "   Bbb    bbB   ",
    "   Pbb    bbP   ",
    "   bbb    bbb   ",
    "  BBBB    BBBB  ",
    "  bbbb    bbbb  ",
]

ART_FRONT_STEP = [
    "     HHHHHH     ",
    "    HHHHHHHH    ",
    "    hSSSSSSh    ",
    "    SSESSESS    ",
    "    SSssssSS    ",
    "     sSSSSs     ",
    "   AAdPPPPdAA   ",
    "  AAAaaLLaaAAA  ",
    "  AAaaaaLLaaAA  ",
    "  AaaaallaaagG  ",
    "  sAaaaLLaaagg  ",
    "   saaaaaaaag   ",
    "   bbbPPPPbbb   ",
    "   BaaBBBBaaB   ",
    "  BaaB    aaB   ",
    "  Bbb     bbB   ",
    "  Pbb      bbP  ",
    "  BBBB     bbb  ",
    "  bbbb    BBBB  ",
    "          bbbb  ",
    "                ",
]

ART_BACK_IDLE = [
    "     HHHHHH     ",
    "    HHHHHHHH    ",
    "   HHHHHHHHHH   ",
    "   hhHHHHHHhh   ",
    "    hhHHHHhh    ",
    "     dHHHHd     ",
    "   AAdPPPPdAA   ",
    "  AAALLLLLLLAA  ",
    "  AALlLLLLLlAA  ",
    "  AALlLPPLLlAA  ",
    "  sALlLLLLLlAs  ",
    "  ssLLLLLLLLss  ",
    "   bbbPPPPbbb   ",
    "   BaaBBBBaaB   ",
    "   BaaBBBBaaB   ",
    "   Baa    aaB   ",
    "   Bbb    bbB   ",
    "   Pbb    bbP   ",
    "   bbb    bbb   ",
    "  BBBB    BBBB  ",
    "  bbbb    bbbb  ",
]

ART_BACK_STEP = [
    "     HHHHHH     ",
    "    HHHHHHHH    ",
    "   HHHHHHHHHH   ",
    "   hhHHHHHHhh   ",
    "    hhHHHHhh    ",
    "     dHHHHd     ",
    "   AAdPPPPdAA   ",
    "  AAALLLLLLLAA  ",
    "  AALlLLLLLlAA  ",
    "  AALlLPPLLlAA  ",
    "  sALlLLLLLlAs  ",
    "   sLLLLLLLLs   ",
    "   bbbPPPPbbb   ",
    "   BaaBBBBaaB   ",
    "   Baa    BaaB  ",
    "   Bbb     bbB  ",
    "  Pbb      bbP  ",
    "  bbb     BBBB  ",
    "  BBBB    bbbb  ",
    "  bbbb          ",
    "                ",
]

ART_SIDE_E_IDLE = [
    "     HHHHHH     ",
    "    HHHHHHHH    ",
    "    hhSSSSSS    ",
    "    hhSSSEES    ",
    "     hhSSSSs    ",
    "      sSSss     ",
    "   LLAAAPPPd    ",
    "   LlAAAaaAA    ",
    "   LlAAaaaaAA   ",
    "   LlAAaaaAssgGG",
    "   LlAAaaaaaggGG",
    "    lAAaaaaa    ",
    "    bbbPPPPb    ",
    "    BaaBBaaB    ",
    "    BaaBBaaB    ",
    "    Baa  aaB    ",
    "    Bbb  bbB    ",
    "    Pbb  bbP    ",
    "    bbb  bbb    ",
    "   BBBB  BBBB   ",
    "   bbbb  bbbb   ",
]

ART_SIDE_E_STEP = [
    "     HHHHHH     ",
    "    HHHHHHHH    ",
    "    hhSSSSSS    ",
    "    hhSSSEES    ",
    "     hhSSSSs    ",
    "      sSSss     ",
    "   LLAAAPPPd    ",
    "   LlAAAaaAA    ",
    "   LlAAaaaaAA   ",
    "   LlAAaaaAssgGG",
    "   LlAAaaaaaggGG",
    "    lAAaaaaa    ",
    "    bbbPPPPb    ",
    "   BaaBBBaaB    ",
    "  BaaB    aaB   ",
    "  Bbb      aaB  ",
    "  Pbb      bbP  ",
    "  BBBB     bbb  ",
    "  bbbb    BBBB  ",
    "          bbbb  ",
    "                ",
]

ART_RAIDER_FRONT = [
    "   h HHHHHH h   ",
    "    HHHHHHHH    ",
    "    hSESSESh    ",
    "    MMMMMMMM    ",
    "    gMMggMMg    ",
    "     gMMMMg     ",
    "  gPAAdPPdAAPg  ",
    "  AAAAaaLLAAAA  ",
    "  AAaaaaLLaaAA  ",
    "  AaaaallaaagGG ",
    "  sAaaaLLaaaggg ",
    "  ssaaaaaaaag   ",
    "   bbbPPPPbbb   ",
    "   BaaBBBBaaB   ",
    "   BaaBBBBaaB   ",
    "   Baa    aaB   ",
    "   Pbb    bbP   ",
    "   bbb    bbb   ",
    "   bbb    bbb   ",
    "  BBBB    BBBB  ",
    "  bbbb    bbbb  ",
]


def _flip_rows(rows: List[str]) -> List[str]:
    return [r[::-1] for r in rows]


def _make_char_from_art(rows: List[str], cmap: dict[str, int], oy: int = 3) -> bytes:
    c = _canvas()
    _draw_art(c, rows, cmap, oy=oy, ox=8)
    _outline_sprite(c, outline_col=104)
    _paint_shadow(c)
    return _flat(c)


def write_initial_sprites(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    pal = build_palette()
    dim_lut = build_dim_lut(pal)

    hero_map = {
        "H": 72, "h": 74,     # Dark brown hair
        "S": 101, "s": 98,    # Warm skin / shading
        "E": 15,              # Eyes
        "A": 70, "a": 67, "d": 65,  # Vault-blue jumpsuit ramp
        "P": 7,               # Amber trim / buckle / collar
        "L": 76, "l": 73,     # Leather backpack & strap
        "B": 65, "b": 106,    # Pants & boots
        "G": 38, "g": 34,     # Pistol metal
    }
    npc_map = {
        "H": 81, "h": 84,     # Olive cap
        "S": 101, "s": 98,
        "E": 15,
        "A": 86, "a": 83, "d": 81,  # Olive coat
        "P": 11,              # Brass buckle
        "L": 75, "l": 72,     # Satchel / strap
        "B": 81, "b": 106,
        "G": 37, "g": 33,
    }
    raider_map = {
        "H": 34, "h": 38,     # Iron spiked helmet
        "S": 100, "s": 97,
        "E": 7,               # Glowing amber goggles
        "M": 33,              # Respirator mask
        "A": 94, "a": 91, "d": 89,  # Crimson raider armor
        "P": 8,               # Red hazard trim
        "L": 73, "l": 72,     # Dark leather straps
        "B": 89, "b": 106,
        "G": 38, "g": 33,
    }

    sprites = [
        make_sand(),                                    # 0: T_SAND
        make_concrete(),                                # 1: T_CONCRETE
        make_wall(),                                    # 2: T_WALL
        make_door_closed(),                             # 3: T_DOOR
        make_rad(),                                     # 4: T_RAD
        make_road(),                                    # 5: T_ROAD
        make_term(),                                    # 6: T_TERM
        make_crate(),                                   # 7: T_CRATE
        make_exit(),                                    # 8: T_EXIT
        make_door_open(),                               # 9: T_DOOR_OP
        # Hero idle (10..13: N, E, S, W)
        _make_char_from_art(ART_BACK_IDLE, hero_map),                # 10: Hero N idle
        _make_char_from_art(ART_SIDE_E_IDLE, hero_map),              # 11: Hero E idle
        _make_char_from_art(ART_FRONT_IDLE, hero_map),               # 12: Hero S idle
        _make_char_from_art(_flip_rows(ART_SIDE_E_IDLE), hero_map),  # 13: Hero W idle
        # NPCs (14..15)
        _make_char_from_art(ART_FRONT_IDLE, npc_map),                # 14: Friendly NPC
        _make_char_from_art(ART_RAIDER_FRONT, raider_map),           # 15: Raider
        # Hero walk stride frames (16..19: N, E, S, W)
        _make_char_from_art(ART_BACK_STEP, hero_map, oy=2),          # 16: Hero N step (1px bob)
        _make_char_from_art(ART_SIDE_E_STEP, hero_map, oy=2),        # 17: Hero E step
        _make_char_from_art(ART_FRONT_STEP, hero_map, oy=2),         # 18: Hero S step
        _make_char_from_art(_flip_rows(ART_SIDE_E_STEP), hero_map, oy=2),  # 19: Hero W step
    ]
    data = pack_spr1(pal, dim_lut, sprites)
    (out_dir / "CORE.SPR").write_bytes(data)


def pack_spr1(pal: List[RGB], dim_lut: bytes, sprites: List[bytes]) -> bytes:
    header = struct.pack(
        "<4sHBBBBH",
        b"SPR1",
        len(sprites),
        SPR_W,
        SPR_H,
        0,
        PAL_COUNT,
        0,
    )
    pal_bytes = bytearray()
    for r, g, b in pal:
        pal_bytes.extend((r & 63, g & 63, b & 63))
    offsets = bytearray()
    pixels = bytearray()
    cur = 0
    for s in sprites:
        offsets.extend(struct.pack("<H", cur))
        pixels.extend(s)
        cur += len(s)
    return header + dim_lut + bytes(pal_bytes) + bytes(offsets) + bytes(pixels)


if __name__ == "__main__":
    write_initial_sprites(Path("lama_os/disk_root/ASHES"))
