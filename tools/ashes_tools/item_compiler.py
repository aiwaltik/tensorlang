#!/usr/bin/env python3
"""Item database compiler (ITEMS.DAT) with CP866 string pool for Ashes of Sector 7."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import List, Tuple

# (id, kind, spr_id, weight, value, p1, p2, p3, ap_cost, flags, name_ru)
# kind: 1=weapon, 2=armor, 3=med, 4=ammo, 5=quest, 6=junk
ItemDef = Tuple[int, int, int, int, int, int, int, int, int, int, str]

DEFAULT_ITEMS: List[ItemDef] = [
    (1, 1, 10, 3, 120, 4, 8, 6, 4, 0, "ПМ-9Р"),
    (2, 1, 11, 8, 350, 7, 14, 10, 5, 0, "Карабин К-7"),
    (3, 1, 12, 2, 45, 2, 5, 1, 3, 1, "Монтировка"),
    (4, 2, 13, 10, 220, 6, 15, 0, 0, 0, "Куртка механика"),
    (5, 3, 14, 1, 60, 14, 0, 0, 2, 0, "Стимпак"),
    (6, 3, 15, 1, 80, 0, 30, 0, 2, 0, "Антирад-М"),
    (7, 4, 16, 1, 20, 0, 1, 12, 0, 0, "Патроны 9мм"),
    (8, 5, 17, 2, 0, 0, 0, 0, 0, 2, "Ключ-карта С7"),
    (9, 5, 18, 5, 0, 0, 0, 0, 0, 2, "Модуль МФС"),
]


def compile_items(items: List[ItemDef]) -> bytes:
    """Pack items into ITM1 header + 16-byte fixed records + CP866 name pool."""
    pool = bytearray()
    recs = bytearray()
    for (iid, kind, spr, wt, val, p1, p2, p3, ap, flags, name) in items:
        name_off = len(pool)
        pool.extend(name.encode("cp866", errors="replace") + b"\x00")
        recs.extend(
            struct.pack(
                "<BBBBHBBBBHH",
                iid & 0xFF,
                kind & 0xFF,
                spr & 0xFF,
                wt & 0xFF,
                val & 0xFFFF,
                p1 & 0xFF,
                p2 & 0xFF,
                p3 & 0xFF,
                ap & 0xFF,
                flags & 0xFFFF,
                name_off & 0xFFFF,
            )
        )
    header = struct.pack("<4sHHH", b"ITM1", len(items), 10 + len(recs), len(pool))
    return header + bytes(recs) + bytes(pool)


def write_initial_items(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ITEMS.DAT").write_bytes(compile_items(DEFAULT_ITEMS))


if __name__ == "__main__":
    write_initial_items(Path("lama_os/disk_root/ASHES"))
