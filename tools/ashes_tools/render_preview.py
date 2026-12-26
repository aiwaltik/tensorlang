#!/usr/bin/env python3
"""Render exact pixel-accurate 320x200 PNG preview of Ashes of Sector 7 scenes & sprite sheet."""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parents[2]
ART_DIR = Path(os.environ.get("ASHES_ART_DIR", Path(__file__).resolve().parent / "art"))
ASHES_DIR = ROOT / "lama_os" / "disk_root" / "ASHES"


def write_png(path: Path, w: int, h: int, rgb_bytes: bytes) -> None:
    """Minimal pure-Python RGB PNG writer (zero external deps)."""
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)
        raw.extend(rgb_bytes[y * stride:(y + 1) * stride])
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


def scale_nearest(src: bytearray, w: int, h: int, scale: int) -> Tuple[int, int, bytes]:
    nw, nh = w * scale, h * scale
    out = bytearray(nw * nh * 3)
    for y in range(h):
        for x in range(w):
            si = (y * w + x) * 3
            r, g, b = src[si], src[si + 1], src[si + 2]
            for dy in range(scale):
                row = ((y * scale + dy) * nw + x * scale) * 3
                for dx in range(scale):
                    di = row + dx * 3
                    out[di] = r
                    out[di + 1] = g
                    out[di + 2] = b
    return nw, nh, bytes(out)


def load_spr1(path: Path):
    data = path.read_bytes()
    magic, cnt, sw, sh, flags, pcnt, _ = struct.unpack_from("<4sHBBBBH", data, 0)
    assert magic == b"SPR1"
    dim_lut = list(data[12:140])
    pal: List[Tuple[int, int, int]] = []
    for i in range(pcnt):
        r, g, b = data[140 + i * 3:140 + i * 3 + 3]
        # VGA 6-bit (0..63) -> 8-bit (0..255)
        pal.append((r * 255 // 63, g * 255 // 63, b * 255 // 63))
    while len(pal) < 256:
        pal.append((0, 0, 0))
    off_tbl = 140 + pcnt * 3
    pix_base = off_tbl + cnt * 2
    sprites: List[bytes] = []
    for i in range(cnt):
        off = struct.unpack_from("<H", data, off_tbl + i * 2)[0]
        sprites.append(data[pix_base + off:pix_base + off + sw * sh])
    return sw, sh, pal, dim_lut, sprites


def load_map1(path: Path):
    data = path.read_bytes()
    magic, w, h, amb, ncnt, ocnt, tcnt, _ = struct.unpack_from("<4sBBBBBBH", data, 0)
    assert magic == b"MAP1"
    tiles = list(data[12:12 + w * h])
    off = 12 + w * h * 2
    npcs = []
    for i in range(ncnt):
        nid, x, y, fac, ai, hp, weap, dlg, flags = struct.unpack_from("<BBBBBBBBH", data, off + i * 10)
        npcs.append((x, y, flags & 1))
    return w, h, tiles, npcs


def put_px(fb: bytearray, w: int, h: int, x: int, y: int, rgb: Tuple[int, int, int]):
    if 0 <= x < w and 0 <= y < h:
        di = (y * w + x) * 3
        fb[di], fb[di + 1], fb[di + 2] = rgb


def blit_spr(fb, w, h, sx, sy, spr, sw, sh, pal, dim_lut, dim=False, floor_only=False):
    y0 = 16 if floor_only else 0
    for y in range(y0, sh):
        py = sy + y
        if not (0 <= py < h):
            continue
        for x in range(sw):
            px = sx + x
            if not (0 <= px < w):
                continue
            c = spr[y * sw + x]
            if c == 0:
                continue
            if dim and c < 128:
                c = dim_lut[c]
            put_px(fb, w, h, px, py, pal[c])


def render_sheet(out_path: Path):
    sw, sh, pal, dim_lut, sprites = load_spr1(ASHES_DIR / "CORE.SPR")
    cols = 5
    rows = (len(sprites) + cols - 1) // cols
    cell = 36
    w, h = cols * cell + 4, rows * cell + 4
    fb = bytearray([18, 22, 20] * (w * h))
    for idx, spr in enumerate(sprites):
        cx = 2 + (idx % cols) * cell + 2
        cy = 2 + (idx // cols) * cell + 2
        # Checkerboard behind transparent pixels
        for y in range(sh):
            for x in range(sw):
                ch = (32, 36, 34) if ((x // 4 + y // 4) % 2 == 0) else (24, 28, 26)
                put_px(fb, w, h, cx + x, cy + y, ch)
        blit_spr(fb, w, h, cx, cy, spr, sw, sh, pal, dim_lut)
    nw, nh, scaled = scale_nearest(fb, w, h, 3)
    write_png(out_path, nw, nh, scaled)


def render_scene(map_name: str, px: int, py: int, floor_base: int, out_path: Path):
    sw, sh, pal, dim_lut, sprites = load_spr1(ASHES_DIR / "CORE.SPR")
    mw, mh, tiles, npcs = load_map1(ASHES_DIR / map_name)
    npc_map = {(nx, ny): host for (nx, ny, host) in npcs}

    w, h = 320, 200
    fb = bytearray([0, 0, 0] * (w * h))
    cam_ox = 144 - (px - py) * 16
    cam_oy = 62 - (px + py) * 8

    tall_set = {2, 3, 6, 7}

    def fog_of(x: int, y: int) -> int:
        d = abs(x - px) + abs(y - py)
        if d <= 8:
            return 3
        if d <= 12:
            return 1
        return 0

    # Pass 1: floor diamonds
    for y in range(mh):
        for x in range(mw):
            fv = fog_of(x, y)
            if fv == 0:
                continue
            t = tiles[y * mw + x]
            sx = (x - y) * 16 + cam_ox
            sy = (x + y) * 8 + cam_oy
            spr_id = floor_base if t in tall_set else t
            blit_spr(fb, w, h, sx, sy, sprites[spr_id], sw, sh, pal, dim_lut, dim=(fv == 1), floor_only=True)

    # Pass 2: tall objects + NPCs + Hero (back-to-front)
    for y in range(mh):
        for x in range(mw):
            fv = fog_of(x, y)
            if fv == 0:
                continue
            t = tiles[y * mw + x]
            sx = (x - y) * 16 + cam_ox
            sy = (x + y) * 8 + cam_oy
            if t in tall_set:
                blit_spr(fb, w, h, sx, sy, sprites[t], sw, sh, pal, dim_lut, dim=(fv == 1))
            elif fv == 3:
                if (x, y) in npc_map:
                    espr = 15 if npc_map[(x, y)] == 1 else 14
                    blit_spr(fb, w, h, sx, sy, sprites[espr], sw, sh, pal, dim_lut)
                if x == px and y == py:
                    blit_spr(fb, w, h, sx, sy, sprites[12], sw, sh, pal, dim_lut)

    # Exact Fallout-style HUD frame preview
    def fill_r(x0, y0, rw, rh, ci):
        for yy in range(y0, y0 + rh):
            for xx in range(x0, x0 + rw):
                put_px(fb, w, h, xx, yy, pal[ci])

    fill_r(0, 160, 320, 40, 2)
    fill_r(0, 160, 320, 1, 3)
    fill_r(0, 161, 320, 1, 0)
    fill_r(0, 199, 320, 1, 0)
    fill_r(0, 160, 1, 40, 3)
    fill_r(319, 160, 1, 40, 0)
    # Corner rivets
    for rx, ry in ((3, 163), (316, 163), (3, 196), (316, 196)):
        put_px(fb, w, h, rx, ry, pal[3])
    # HP bar
    fill_r(25, 165, 54, 7, 0)
    fill_r(25, 165, 54, 1, 1)
    fill_r(25, 171, 54, 1, 3)
    fill_r(26, 166, 46, 5, 5)
    # 8 AP LEDs
    for i in range(8):
        fill_r(102 + i * 6, 165, 4, 7, 7 if i < 6 else 1)
        put_px(fb, w, h, 102 + i * 6, 165, pal[0])
    # Buttons
    for bx in (214, 249, 284):
        fill_r(bx, 163, 32, 12, 1)
        fill_r(bx, 163, 32, 1, 3)
        fill_r(bx, 174, 32, 1, 0)
        fill_r(bx, 163, 1, 12, 3)
        fill_r(bx + 31, 163, 1, 12, 0)
    # Recessed green CRT log screen
    fill_r(6, 177, 308, 20, 0)
    fill_r(6, 177, 308, 1, 6)
    fill_r(6, 196, 308, 1, 3)
    fill_r(6, 177, 1, 20, 6)
    fill_r(313, 177, 1, 20, 3)

    nw, nh, scaled = scale_nearest(fb, w, h, 2)
    write_png(out_path, nw, nh, scaled)


def main():
    render_sheet(ART_DIR / "ashes_spritesheet.png")
    render_scene("LOC00.MAP", 6, 6, 1, ART_DIR / "ashes_loc00_preview.png")
    render_scene("LOC01.MAP", 8, 8, 0, ART_DIR / "ashes_loc01_preview.png")
    print("[OK] Rendered preview PNGs to", ART_DIR)


if __name__ == "__main__":
    main()
