#!/usr/bin/env python3
"""Slice generated Fallout-style sprite sheets into a crisp 256-color SPR1 bank.

Removes the outer #101214 background via corner flood-fill (preserving dark outlines),
crops tightly to each sprite's silhouette, downsamples with LANCZOS + gentle sharpening,
builds an adaptive 256-color VGA DAC palette (reserving 0=transparent, 1..15=UI),
and writes lama_os/disk_root/ASHES/CORE.SPR.
"""

from __future__ import annotations

import collections
import os
import struct
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageEnhance, ImageFilter

ART_DIR = Path(os.environ.get("ASHES_ART_DIR", Path(__file__).resolve().parent / "art"))
ENV_SHEET = ART_DIR / "fallout_iso_tileset_4x2_1797617104070.jpg"
CHAR_SHEET = ART_DIR / "wasteland_isometric_spritesheet_final_1797617316423.jpg"
OUT_SPR = Path(__file__).resolve().parents[2] / "lama_os" / "disk_root" / "ASHES" / "CORE.SPR"

SPR_W = 32
SPR_H = 32
MAX_PAL = 224  # 0=transparent, 1..15=UI fixed, 16..223=adaptive art colors (fits u8)

UI_PAL: List[Tuple[int, int, int]] = [
    (0, 0, 0),       # 0: transparent / pure black
    (20, 28, 24),    # 1: panel dark
    (48, 56, 52),    # 2: steel mid
    (96, 104, 96),   # 3: UI gray
    (224, 232, 208), # 4: off-white
    (64, 224, 80),   # 5: CRT phosphor bright
    (24, 96, 36),    # 6: CRT phosphor dark
    (240, 168, 40),  # 7: amber bright
    (216, 56, 48),   # 8: warning red
    (56, 152, 192),  # 9: cyan-blue
    (144, 208, 64),  # 10: hazard olive
    (184, 112, 48),  # 11: brass
    (72, 80, 72),    # 12: dark slate
    (136, 144, 128), # 13: light slate
    (248, 216, 96),  # 14: muted yellow
    (32, 40, 36),    # 15: charcoal shadow
]


def _color_dist2(a: Tuple[int, int, int], b: Tuple[int, int, int]) -> int:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2


def remove_bg_floodfill(cell: Image.Image, tol: int = 34) -> Image.Image:
    """Remove outer background connected to image borders, preserving interior dark pixels."""
    rgba = cell.convert("RGBA")
    px = rgba.load()
    w, h = rgba.size

    # Estimate background color from 4 corners
    corners = [px[0, 0][:3], px[w - 1, 0][:3], px[0, h - 1][:3], px[w - 1, h - 1][:3]]
    bg = (
        sum(c[0] for c in corners) // 4,
        sum(c[1] for c in corners) // 4,
        sum(c[2] for c in corners) // 4,
    )
    tol2 = tol * tol

    visited = bytearray(w * h)
    q = collections.deque()

    def seed(x: int, y: int) -> None:
        idx = y * w + x
        if not visited[idx] and _color_dist2(px[x, y][:3], bg) <= tol2:
            visited[idx] = 1
            q.append((x, y))

    for x in range(w):
        seed(x, 0)
        seed(x, h - 1)
    for y in range(h):
        seed(0, y)
        seed(w - 1, y)

    while q:
        x, y = q.popleft()
        px[x, y] = (0, 0, 0, 0)
        if x > 0:
            seed(x - 1, y)
        if x + 1 < w:
            seed(x + 1, y)
        if y > 0:
            seed(x, y - 1)
        if y + 1 < h:
            seed(x, y + 1)
    return rgba


def crop_and_fit(
    rgba: Image.Image,
    target_w: int,
    target_h: int,
    align: str = "bottom",
    pad_x: int = 0,
    pad_bot: int = 0,
    is_floor: bool = False,
) -> Image.Image:
    """Crop tightly to alpha bbox and fit cleanly into a 32x32 isometric cell."""
    bbox = rgba.getbbox()
    if bbox is None:
        return Image.new("RGBA", (SPR_W, SPR_H), (0, 0, 0, 0))
    crop = rgba.crop(bbox)

    if is_floor:
        # Fit directly into exact 32x16 bottom isometric diamond box
        resized = crop.resize((target_w, target_h), Image.Resampling.LANCZOS)
        # Keep crisp edges on alpha
        canvas = Image.new("RGBA", (SPR_W, SPR_H), (0, 0, 0, 0))
        dx = (SPR_W - target_w) // 2 + pad_x
        dy = SPR_H - target_h - pad_bot
        canvas.paste(resized, (dx, dy), resized)
        return canvas

    cw, ch = crop.size
    scale = min(target_w / cw, target_h / ch)
    nw = max(1, int(round(cw * scale)))
    nh = max(1, int(round(ch * scale)))
    resized = crop.resize((nw, nh), Image.Resampling.LANCZOS)

    # Mild contrast/sharpness boost so 32x32 pixel art stays punchy
    rgb = ImageEnhance.Sharpness(resized.convert("RGB")).enhance(1.35)
    a = resized.split()[3]
    sharpened = Image.merge("RGBA", (*rgb.split(), a))

    canvas = Image.new("RGBA", (SPR_W, SPR_H), (0, 0, 0, 0))
    dx = (SPR_W - nw) // 2 + pad_x
    if align == "bottom":
        dy = SPR_H - nh - pad_bot
    else:
        dy = (SPR_H - nh) // 2
    canvas.paste(sharpened, (dx, dy), sharpened)
    return canvas


def slice_grid(sheet_path: Path, cols: int = 4, rows: int = 2, tol: int = 34) -> List[Image.Image]:
    img = Image.open(sheet_path).convert("RGB")
    sw, sh = img.size
    cw, ch = sw // cols, sh // rows
    out: List[Image.Image] = []
    for r in range(rows):
        for c in range(cols):
            cell = img.crop((c * cw, r * ch, (c + 1) * cw, (r + 1) * ch))
            out.append(remove_bg_floodfill(cell, tol=tol))
    return out


def make_diamond_mask(cy: int = 23) -> List[Tuple[int, int]]:
    """Exact 32x16 diamond row bounds matching blit_floor_spr in ashes.tns."""
    bounds: List[Tuple[int, int]] = []
    for y in range(SPR_H):
        if 16 <= y < 32:
            dy = abs(y - cy)
            half = (8 - dy) * 2
            bounds.append((16 - half, 16 + half) if half > 0 else (32, 0))
        else:
            bounds.append((32, 0))
    return bounds


def apply_floor_diamond_mask(rgba: Image.Image) -> Image.Image:
    """Clip floor sprites to exact 32x16 diamond and feather outer border to remove grid seams."""
    out = rgba.copy()
    px = out.load()
    bounds = make_diamond_mask(23)
    # Compute average interior color so dark outer diamond edge blends seamlessly
    rs, gs, bs, cnt = 0, 0, 0, 0
    for y in range(18, 29):
        lx, rx = bounds[y]
        for x in range(lx + 2, max(lx + 2, rx - 2)):
            r, g, b, a = px[x, y]
            if a >= 128:
                rs += r
                gs += g
                bs += b
                cnt += 1
    avg = (rs // cnt, gs // cnt, bs // cnt) if cnt else (90, 90, 80)

    for y in range(SPR_H):
        lx, rx = bounds[y]
        for x in range(SPR_W):
            if x < lx or x >= rx:
                px[x, y] = (0, 0, 0, 0)
            else:
                r, g, b, a = px[x, y]
                on_edge = (x == lx or x == rx - 1 or y == 16 or y == 31)
                if a < 64 or on_edge:
                    # Blend border softly with tile average so adjacent diamonds look seamless
                    nr = (r + avg[0] * 2) // 3
                    ng = (g + avg[1] * 2) // 3
                    nb = (b + avg[2] * 2) // 3
                    px[x, y] = (nr, ng, nb, 255)
                else:
                    px[x, y] = (r, g, b, 255)
    return out


def make_exit_sprite(concrete_rgba: Image.Image) -> Image.Image:
    """Glowing phosphor chevron exit hatch on top of the imported concrete diamond."""
    out = concrete_rgba.copy()
    px = out.load()
    bounds = make_diamond_mask(23)
    for y in range(16, 32):
        lx, rx = bounds[y]
        for x in range(lx, rx):
            r, g, b, a = px[x, y]
            # Slight dark teal tint
            px[x, y] = (max(0, r // 3), min(255, g // 2 + 24), max(0, b // 2 + 10), 255)
    # Crisp glowing phosphor arrow
    for i in range(4):
        for dx in (0, 1):
            px[11 + i + dx, 20 + i] = (64, 224, 80, 255)
            px[11 + i + dx, 26 - i] = (64, 224, 80, 255)
    px[15, 23] = (64, 224, 80, 255)
    return out


def make_door_open_sprite(concrete_rgba: Image.Image) -> Image.Image:
    """Open bunker door: imported concrete slab with armored side posts."""
    out = concrete_rgba.copy()
    px = out.load()
    for y in range(13, 24):
        for x in (2, 3):
            px[x, y] = (92, 96, 100, 255) if y == 13 else (58, 62, 66, 255)
        for x in (28, 29):
            px[x, y] = (86, 90, 94, 255) if y == 13 else (50, 54, 58, 255)
    return out


def quantize_sprites(sprites_rgba: List[Image.Image]) -> Tuple[List[Tuple[int, int, int]], bytes, List[bytes]]:
    """Build 1 adaptive 224-color palette (0=trans, 1..15=UI, 16..223=art) and remap all sprites."""
    # Gather all opaque pixels into one atlas for unified median-cut quantization
    atlas = Image.new("RGB", (SPR_W * len(sprites_rgba), SPR_H), (0, 0, 0))
    for i, sp in enumerate(sprites_rgba):
        atlas.paste(sp.convert("RGB"), (i * SPR_W, 0))

    n_art = MAX_PAL - 16
    q = atlas.quantize(colors=n_art, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    raw_pal = q.getpalette()[: n_art * 3]

    pal_8bit: List[Tuple[int, int, int]] = list(UI_PAL)
    for i in range(n_art):
        pal_8bit.append((raw_pal[i * 3], raw_pal[i * 3 + 1], raw_pal[i * 3 + 2]))

    # Convert to 6-bit VGA DAC (0..63)
    pal_6bit: List[Tuple[int, int, int]] = [
        (min(63, r // 4), min(63, g // 4), min(63, b // 4)) for (r, g, b) in pal_8bit
    ]

    # Map each opaque pixel to nearest art palette entry (16..MAX_PAL-1)
    art_pal = pal_8bit[16:]
    lut_cache: Dict[Tuple[int, int, int], int] = {}

    def nearest_idx(rgb: Tuple[int, int, int]) -> int:
        # Quantize key slightly for fast lookup
        k = (rgb[0] >> 2, rgb[1] >> 2, rgb[2] >> 2)
        if k in lut_cache:
            return lut_cache[k]
        best = 16
        best_d = 10**9
        r, g, b = rgb
        for j, (pr, pg, pb) in enumerate(art_pal):
            d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
            if d < best_d:
                best_d = d
                best = 16 + j
        lut_cache[k] = best
        return best

    indexed_sprites: List[bytes] = []
    for sp in sprites_rgba:
        px = sp.load()
        buf = bytearray(SPR_W * SPR_H)
        for y in range(SPR_H):
            for x in range(SPR_W):
                r, g, b, a = px[x, y]
                if a < 110:
                    buf[y * SPR_W + x] = 0
                else:
                    buf[y * SPR_W + x] = nearest_idx((r, g, b))
        indexed_sprites.append(bytes(buf))

    # Build 256-byte dimming LUT (we store first 128 or 256? Keep 128-byte for header compat
    # OR let ashes.tns check c < 128 — better: fill indices 0..127 and keep pal <= 128?
    # Let's use 128-color palette for 100% compatibility with current dim_lut(128)!)
    raise RuntimeError("Use quantize_sprites_128")


def quantize_sprites_128(sprites_rgba: List[Image.Image]) -> Tuple[List[Tuple[int, int, int]], bytes, List[bytes]]:
    """Build crisp 128-color palette (0=trans, 1..15=UI, 16..127=adaptive art) compatible with SPR1 dim_lut."""
    n_art = 112  # indices 16..127
    # Collect ONLY opaque pixels so empty black doesn't waste palette slots!
    opaque_pixels: List[Tuple[int, int, int]] = []
    for sp in sprites_rgba:
        px = sp.load()
        for y in range(SPR_H):
            for x in range(SPR_W):
                r, g, b, a = px[x, y]
                if a >= 110:
                    opaque_pixels.append((r, g, b))

    side = int(len(opaque_pixels) ** 0.5) + 1
    atlas = Image.new("RGB", (side, side), opaque_pixels[0] if opaque_pixels else (0, 0, 0))
    atlas.putdata(opaque_pixels)

    q = atlas.quantize(colors=n_art, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    raw_pal = q.getpalette()[: n_art * 3]

    pal_8bit: List[Tuple[int, int, int]] = list(UI_PAL)
    for i in range(n_art):
        pal_8bit.append((raw_pal[i * 3], raw_pal[i * 3 + 1], raw_pal[i * 3 + 2]))

    pal_6bit: List[Tuple[int, int, int]] = [
        (min(63, r // 4), min(63, g // 4), min(63, b // 4)) for (r, g, b) in pal_8bit
    ]

    # Build exact 128-byte hue-preserving dim LUT (~45% brightness)
    dim_lut = bytearray(128)
    for idx in range(128):
        if idx == 0:
            dim_lut[idx] = 0
            continue
        r, g, b = pal_8bit[idx]
        tr, tg, tb = int(r * 0.45), int(g * 0.45), int(b * 0.45)
        best = 1
        best_d = 10**9
        for j in range(1, 128):
            rj, gj, bj = pal_8bit[j]
            d = (rj - tr) ** 2 + (gj - tg) ** 2 + (bj - tb) ** 2
            if d < best_d:
                best_d = d
                best = j
        dim_lut[idx] = best

    art_pal = pal_8bit[16:]
    lut_cache: Dict[Tuple[int, int, int], int] = {}

    def nearest_idx(rgb: Tuple[int, int, int]) -> int:
        k = (rgb[0] >> 2, rgb[1] >> 2, rgb[2] >> 2)
        if k in lut_cache:
            return lut_cache[k]
        best = 16
        best_d = 10**9
        r, g, b = rgb
        for j, (pr, pg, pb) in enumerate(art_pal):
            d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
            if d < best_d:
                best_d = d
                best = 16 + j
        lut_cache[k] = best
        return best

    indexed_sprites: List[bytes] = []
    for sp in sprites_rgba:
        px = sp.load()
        buf = bytearray(SPR_W * SPR_H)
        for y in range(SPR_H):
            for x in range(SPR_W):
                r, g, b, a = px[x, y]
                if a < 110:
                    buf[y * SPR_W + x] = 0
                else:
                    buf[y * SPR_W + x] = nearest_idx((r, g, b))
        indexed_sprites.append(bytes(buf))

    return pal_6bit, bytes(dim_lut), indexed_sprites


def pack_spr1(pal_6bit: List[Tuple[int, int, int]], dim_lut: bytes, sprites: List[bytes]) -> bytes:
    header = struct.pack(
        "<4sHBBBBH",
        b"SPR1",
        len(sprites),
        SPR_W,
        SPR_H,
        0,
        len(pal_6bit),
        0,
    )
    pal_bytes = bytearray()
    for r, g, b in pal_6bit:
        pal_bytes.extend((r & 63, g & 63, b & 63))
    offsets = bytearray()
    pixels = bytearray()
    cur = 0
    for s in sprites:
        offsets.extend(struct.pack("<H", cur))
        pixels.extend(s)
        cur += len(s)
    return header + dim_lut + bytes(pal_bytes) + bytes(offsets) + bytes(pixels)


def make_solid_iso_wall_from_art(wall_rgba: Image.Image, height: int = 13, is_door: bool = False) -> Image.Image:
    """Build a solid seamless 32x16-base isometric bunker wall/door textured from the generated art."""
    bbox = wall_rgba.getbbox()
    src = wall_rgba.crop(bbox).convert("RGB") if bbox else Image.new("RGB", (64, 64), (72, 76, 80))
    sw, sh = src.size
    # Sample a clean central strip of the generated wall/door metal texture
    tex_top = src.crop((int(sw * 0.25), int(sh * 0.08), int(sw * 0.65), int(sh * 0.30))).resize((32, 16), Image.Resampling.LANCZOS)
    tex_face = src.crop((int(sw * 0.18), int(sh * 0.28), int(sw * 0.62), int(sh * 0.85))).resize((16, height + 8), Image.Resampling.LANCZOS)

    out = Image.new("RGBA", (SPR_W, SPR_H), (0, 0, 0, 0))
    px = out.load()
    tpx = tex_top.load()
    fpx = tex_face.load()

    base_cy = 23
    top_cy = base_cy - height

    # Left & right vertical faces textured with real weathered steel/door art
    for y in range(top_cy, base_cy + 9):
        for x in range(SPR_W):
            if x < 16:
                edge_top = top_cy + (x // 2)
                edge_bot = base_cy + (x // 2)
                if edge_top <= y <= edge_bot:
                    ty = max(0, min(height + 7, y - edge_top))
                    r, g, b = fpx[x, ty]
                    # Subtle directional lighting (top-left lit)
                    shade = 1.05 if y < edge_bot else 0.72
                    px[x, y] = (min(255, int(r * shade)), min(255, int(g * shade)), min(255, int(b * shade)), 255)
            else:
                rx = 31 - x
                edge_top = top_cy + (rx // 2)
                edge_bot = base_cy + (rx // 2)
                if edge_top <= y <= edge_bot:
                    ty = max(0, min(height + 7, y - edge_top))
                    r, g, b = fpx[15 - rx, ty]
                    shade = 0.78 if y < edge_bot else 0.56
                    px[x, y] = (min(255, int(r * shade)), min(255, int(g * shade)), min(255, int(b * shade)), 255)

    # Top diamond cap
    for y in range(max(0, top_cy - 8), min(SPR_H, top_cy + 9)):
        dy = abs(y - top_cy)
        half = (8 - dy) * 2
        if half <= 0:
            continue
        for x in range(16 - half, 16 + half):
            r, g, b = tpx[x, max(0, min(15, y - (top_cy - 8)))]
            px[x, y] = (min(255, int(r * 1.12)), min(255, int(g * 1.12)), min(255, int(b * 1.12)), 255)

    if is_door:
        # Subtle hazard stripe along bottom edge of door faces
        for x in range(2, 15):
            y = 21 + (x // 2)
            px[x, y] = (232, 164, 36, 255) if ((x // 2) % 2 == 0) else (28, 30, 28, 255)
        for x in range(17, 30):
            rx = 31 - x
            y = 21 + (rx // 2)
            px[x, y] = (232, 164, 36, 255) if ((x // 2) % 2 == 0) else (28, 30, 28, 255)
    return out


def build_from_generated_art() -> None:
    env_cells = slice_grid(ENV_SHEET, cols=4, rows=2, tol=28)
    char_cells = slice_grid(CHAR_SHEET, cols=4, rows=2, tol=28)

    # Env sheet order:
    # 0=sand, 1=concrete, 2=wall, 3=blast_door, 4=road, 5=rad, 6=terminal, 7=crate
    sp_sand = apply_floor_diamond_mask(crop_and_fit(env_cells[0], 32, 16, is_floor=True))
    sp_conc = apply_floor_diamond_mask(crop_and_fit(env_cells[1], 32, 16, is_floor=True))
    sp_wall = make_solid_iso_wall_from_art(env_cells[2], height=13, is_door=False)
    sp_door = make_solid_iso_wall_from_art(env_cells[3], height=13, is_door=True)
    sp_road = apply_floor_diamond_mask(crop_and_fit(env_cells[4], 32, 16, is_floor=True))
    sp_rad = apply_floor_diamond_mask(crop_and_fit(env_cells[5], 32, 16, is_floor=True))
    sp_term = crop_and_fit(env_cells[6], 32, 32, align="bottom", pad_bot=0)
    sp_crate = crop_and_fit(env_cells[7], 32, 26, align="bottom", pad_bot=0)
    sp_exit = make_exit_sprite(sp_conc)
    sp_door_op = make_door_open_sprite(sp_conc)

    # Char sheet order:
    # 0=S, 1=E, 2=N, 3=W, 4=walk_SE, 5=walk_NW, 6=trader, 7=raider
    sp_hero_n = crop_and_fit(char_cells[2], 24, 28, align="bottom", pad_bot=4)
    sp_hero_e = crop_and_fit(char_cells[1], 26, 28, align="bottom", pad_bot=4)
    sp_hero_s = crop_and_fit(char_cells[0], 24, 28, align="bottom", pad_bot=4)
    sp_hero_w = crop_and_fit(char_cells[3], 26, 28, align="bottom", pad_bot=4)
    sp_npc = crop_and_fit(char_cells[6], 24, 28, align="bottom", pad_bot=4)
    sp_raider = crop_and_fit(char_cells[7], 26, 28, align="bottom", pad_bot=4)

    # Stride frames aligned EXACTLY to isometric screen movement vectors:
    #   (0, -1) -> (+16, -8) NE (up-right)   : flip(walk_NW)
    #   (+1, 0) -> (+16, +8) SE (down-right) : walk_SE
    #   (0, +1) -> (-16, +8) SW (down-left)  : flip(walk_SE)
    #   (-1, 0) -> (-16, -8) NW (up-left)    : walk_NW
    walk_se = char_cells[4]
    walk_nw = char_cells[5]
    walk_sw = walk_se.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    walk_ne = walk_nw.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    sp_walk_n = crop_and_fit(walk_ne, 24, 28, align="bottom", pad_bot=5)
    sp_walk_e = crop_and_fit(walk_se, 26, 28, align="bottom", pad_bot=5)
    sp_walk_s = crop_and_fit(walk_sw, 24, 28, align="bottom", pad_bot=5)
    sp_walk_w = crop_and_fit(walk_nw, 26, 28, align="bottom", pad_bot=5)

    sprites_rgba = [
        sp_sand,      # 0: T_SAND
        sp_conc,      # 1: T_CONCRETE
        sp_wall,      # 2: T_WALL
        sp_door,      # 3: T_DOOR
        sp_rad,       # 4: T_RAD
        sp_road,      # 5: T_ROAD
        sp_term,      # 6: T_TERM
        sp_crate,     # 7: T_CRATE
        sp_exit,      # 8: T_EXIT
        sp_door_op,   # 9: T_DOOR_OP
        sp_hero_n,    # 10: Hero N
        sp_hero_e,    # 11: Hero E
        sp_hero_s,    # 12: Hero S
        sp_hero_w,    # 13: Hero W
        sp_npc,       # 14: Friendly NPC
        sp_raider,    # 15: Raider
        sp_walk_n,    # 16: Hero N stride
        sp_walk_e,    # 17: Hero E stride
        sp_walk_s,    # 18: Hero S stride
        sp_walk_w,    # 19: Hero W stride
    ]

    pal_6bit, dim_lut, indexed = quantize_sprites_128(sprites_rgba)
    data = pack_spr1(pal_6bit, dim_lut, indexed)
    OUT_SPR.parent.mkdir(parents=True, exist_ok=True)
    OUT_SPR.write_bytes(data)
    print(f"[OK] Imported 20 sprites (128-color adaptive palette) -> {OUT_SPR} ({len(data)} bytes)")


if __name__ == "__main__":
    build_from_generated_art()
