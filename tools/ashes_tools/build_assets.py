#!/usr/bin/env python3
"""Build all initial binary data assets for Ashes of Sector 7 into lama_os/disk_root/ASHES/."""

from __future__ import annotations

from pathlib import Path

from dlg_compiler import write_initial_dialogues
from font_builder import build_font, OUT_FONT
from intro_builder import write_initial_intro
from item_compiler import write_initial_items
from item_icons import write_initial_icons
from map_builder import write_initial_maps
from sprite_pack import write_initial_sprites


def main() -> int:
    out_dir = Path(__file__).resolve().parents[2] / "lama_os" / "disk_root" / "ASHES"
    write_initial_maps(out_dir)
    write_initial_items(out_dir)
    write_initial_icons(out_dir)
    write_initial_intro(out_dir)
    write_initial_dialogues(out_dir)
    write_initial_sprites(out_dir)
    OUT_FONT.write_bytes(build_font())
    total = 0
    for p in sorted(out_dir.iterdir()):
        if p.is_file():
            sz = p.stat().st_size
            total += sz
            print(f"  [ASSET] /ASHES/{p.name:<12} {sz:>6} B")
    print(f"[OK] Generated Ashes assets ({total} bytes total) -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
