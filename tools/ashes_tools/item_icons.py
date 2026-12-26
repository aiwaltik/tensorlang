#!/usr/bin/env python3
"""Generate 12x10 pixel-art inventory item icons (/ASHES/ITEMS.SPR, ICO1 format).

Uses the exact 112-color VGA palette from sprite_pack.py.
Format:
  Header (8 bytes): b"ICO1", width(u8=12), height(u8=10), count(u8=9), reserved(u8=0)
  Data: 9 icons * (12 * 10) bytes = 1080 bytes (total 1088 bytes)
  Index 0 = transparent. Icon index = item_id - 1 (for item IDs 1..9).
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Dict, List

IW, IH = 12, 10
OUT_ICONS = Path(__file__).resolve().parents[2] / "lama_os" / "disk_root" / "ASHES" / "ITEMS.SPR"

# Character -> CORE.SPR palette index
PAL_MAP: Dict[str, int] = {
    ".": 0,    # transparent
    "k": 104,  # dark outline
    "d": 33,   # dark steel
    "s": 36,   # mid steel
    "l": 39,   # bright steel
    "w": 4,    # off-white
    "g": 5,    # CRT green bright
    "G": 6,    # CRT green dark
    "r": 93,   # crimson/red bright
    "R": 89,   # crimson/red dark
    "o": 45,   # rust/orange
    "b": 75,   # wood/leather mid
    "B": 72,   # wood/leather dark
    "t": 78,   # leather light
    "a": 7,    # amber bright
    "y": 14,   # yellow/brass highlight
    "c": 9,    # cyan-blue
    "C": 68,   # hero blue bright
    "u": 65,   # hero blue dark
    "v": 84,   # olive coat
    "V": 81,   # olive dark
}

# 9 items matching DEFAULT_ITEMS (IDs 1..9), each strictly 12x10
ICON_ART: List[List[str]] = [
    # 1: ITEM_PM9 (ПМ-9Р pistol)
    [
        "............",
        "..llllllll..",
        "..sssssssk..",
        "..dddddddk..",
        "..kbbkkk....",
        "..kbbk......",
        "..kbbk......",
        "..kBk.......",
        "............",
        "............",
    ],
    # 2: ITEM_CARBINE (Карабин К-7)
    [
        "............",
        ".......kll..",
        ".kbbksssss..",
        "kbbbddddddlk",
        "kbbk.kdkk...",
        ".kk..kdk....",
        ".....kk.....",
        "............",
        "............",
        "............",
    ],
    # 3: ITEM_CROWBAR (Монтировка)
    [
        "........rrk.",
        ".......r..r.",
        "......r...k.",
        ".....o......",
        "....r.......",
        "...r........",
        "..o.........",
        ".r..........",
        "Rk..........",
        "............",
    ],
    # 4: ITEM_JACKET (Куртка механика)
    [
        "...kk..kk...",
        "..kvvkkvvk..",
        ".kvtvkkvtvk.",
        ".kvvkddkvvk.",
        ".k..kvvk..k.",
        "....kttk....",
        "....kvvk....",
        "....kvvk....",
        "....kVVk....",
        "............",
    ],
    # 5: ITEM_STIM (Стимпак syringe)
    [
        ".........k..",
        "........k...",
        "......kwwk..",
        ".....kwggk..",
        "....kwggwk..",
        "...kwggwk...",
        "..kwGGwk....",
        ".kwwkk......",
        "k..k........",
        "............",
    ],
    # 6: ITEM_ANTIRAD (Антирад-М medpack)
    [
        "............",
        "..kkkkkkkk..",
        ".kwwwwwwwwk.",
        ".kwwwrrwwwk.",
        ".kwwrrrrwwk.",
        ".kwwwrrwwwk.",
        ".kwwwwwwwwk.",
        ".kddddddddk.",
        "..kkkkkkkk..",
        "............",
    ],
    # 7: ITEM_AMMO9 (Патроны 9мм)
    [
        "............",
        "..y.y.y.y...",
        "..a.a.a.a...",
        "..b.b.b.b...",
        ".kkkkkkkkk..",
        ".kvvvvvvvk..",
        ".kvvyyvvvk..",
        ".kvvVVvvvk..",
        ".kkkkkkkkk..",
        "............",
    ],
    # 8: ITEM_KEYCARD (Ключ-карта С7)
    [
        "............",
        "..kkkkkkkk..",
        ".kCCCCCCCCk.",
        ".kcuuuuuuck.",
        ".kCCwggCCk..",
        ".kCCCCCCCk..",
        ".kccuuccck..",
        ".kCCCCCCCCk.",
        "..kkkkkkkk..",
        "............",
    ],
    # 9: ITEM_MFS (Модуль МФС glowing core)
    [
        "...kkkkkk...",
        "..kssssssk..",
        ".ksggggggsk.",
        ".ksgGaaGgsk.",
        ".ksgawwagsk.",
        ".ksgGaaGgsk.",
        ".ksggggggsk.",
        "..kssssssk..",
        "...kkkkkk...",
        "............",
    ],
]


def build_icons() -> bytes:
    buf = bytearray()
    for rows in ICON_ART:
        assert len(rows) == IH, f"Expected {IH} rows, got {len(rows)}"
        for r in rows:
            assert len(r) == IW, f"Expected {IW} cols, got {len(r)}: {r!r}"
            for ch in r:
                buf.append(PAL_MAP.get(ch, 0))
    header = struct.pack("<4sBBBB", b"ICO1", IW, IH, len(ICON_ART), 0)
    return header + bytes(buf)


def write_initial_icons(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ITEMS.SPR").write_bytes(build_icons())


def main() -> int:
    data = build_icons()
    OUT_ICONS.parent.mkdir(parents=True, exist_ok=True)
    OUT_ICONS.write_bytes(data)
    print(f"[OK] Built 12x10 item icons -> {OUT_ICONS} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
