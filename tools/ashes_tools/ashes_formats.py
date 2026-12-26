#!/usr/bin/env python3
"""Pure-Python binary codecs for all Ashes of Sector 7 formats.

Supported magics:
  .spr: SPR1 (32x32 world sprite bank + 112-color VGA palette + dim_lut)
        ICO1 (12x10 item icon bank)
  .map: MAP1 (tiles, decor, NPCs, objects, triggers)
  .dlg: DLG1 (branching dialogue nodes, options, CP866 string pool)
  .dat: ITM1 (item database, CP866 string pool)
        FNT1 (monochrome bitmap font)
        INT1 (RLE 16-color intro slideshow)
  .sav: ASV3 (208 B savegame incl. qstat) / ASV2 (192 B legacy savegame)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

RGB6 = Tuple[int, int, int]


def vga6_to_rgb8(c: RGB6) -> Tuple[int, int, int]:
    return (
        min(255, int(round(c[0] * 255 / 63))),
        min(255, int(round(c[1] * 255 / 63))),
        min(255, int(round(c[2] * 255 / 63))),
    )


def vga6_to_hex(c: RGB6) -> str:
    r, g, b = vga6_to_rgb8(c)
    return f"#{r:02x}{g:02x}{b:02x}"


def rgb8_to_vga6(r: int, g: int, b: int) -> RGB6:
    return (
        max(0, min(63, int(round(r * 63 / 255)))),
        max(0, min(63, int(round(g * 63 / 255)))),
        max(0, min(63, int(round(b * 63 / 255)))),
    )


def detect_format(data: bytes) -> str:
    if len(data) < 4:
        return "UNKNOWN"
    magic = data[:4]
    if magic in (b"SPR1", b"ICO1", b"MAP1", b"DLG1", b"ITM1", b"FNT1", b"INT1", b"ASV3", b"ASV2"):
        return magic.decode("ascii")
    return "UNKNOWN"


def _read_cstr_cp866(buf: bytes, off: int) -> str:
    end = buf.find(b"\x00", off)
    if end == -1:
        end = len(buf)
    return buf[off:end].decode("cp866", errors="replace")


def _rebuild_dim_lut(pal: List[RGB6]) -> bytes:
    lut = bytearray(128)
    n = len(pal)
    for idx in range(min(n, 128)):
        if idx == 0:
            lut[idx] = 0
            continue
        r, g, b = pal[idx]
        tr, tg, tb = int(r * 0.45), int(g * 0.45), int(b * 0.45)
        best = 1
        best_d = 10**9
        for j in range(1, n):
            rj, gj, bj = pal[j]
            d = (rj - tr) ** 2 + (gj - tg) ** 2 + (bj - tb) ** 2
            if d < best_d:
                best_d = d
                best = j
        lut[idx] = best
    return bytes(lut)


# ==============================================================================
# SPR1 (32x32 sprite bank)
# ==============================================================================

@dataclass
class Spr1File:
    w: int
    h: int
    palette: List[RGB6]
    dim_lut: bytearray
    sprites: List[bytearray]

    @classmethod
    def from_bytes(cls, data: bytes) -> "Spr1File":
        magic, count, w, h, _rsv, pal_cnt, _rsv2 = struct.unpack_from("<4sHBBBBH", data, 0)
        if magic != b"SPR1":
            raise ValueError("Not a SPR1 file")
        dim_lut = bytearray(data[12:140])
        pal_off = 140
        pal: List[RGB6] = []
        for i in range(pal_cnt):
            r, g, b = data[pal_off + i * 3 : pal_off + i * 3 + 3]
            pal.append((r, g, b))
        off_tbl = pal_off + pal_cnt * 3
        pix_base = off_tbl + count * 2
        spr_sz = w * h
        sprites: List[bytearray] = []
        for i in range(count):
            rel = struct.unpack_from("<H", data, off_tbl + i * 2)[0]
            sprites.append(bytearray(data[pix_base + rel : pix_base + rel + spr_sz]))
        return cls(w=w, h=h, palette=pal, dim_lut=dim_lut, sprites=sprites)

    def to_bytes(self, recompute_lut: bool = True) -> bytes:
        header = struct.pack(
            "<4sHBBBBH", b"SPR1", len(self.sprites), self.w, self.h, 0, len(self.palette), 0
        )
        lut = _rebuild_dim_lut(self.palette) if recompute_lut else bytes(self.dim_lut[:128]).ljust(128, b"\x00")
        pal_bytes = bytearray()
        for r, g, b in self.palette:
            pal_bytes.extend((r & 63, g & 63, b & 63))
        offsets = bytearray()
        pixels = bytearray()
        cur = 0
        for s in self.sprites:
            offsets.extend(struct.pack("<H", cur))
            pixels.extend(s[: self.w * self.h].ljust(self.w * self.h, b"\x00"))
            cur += self.w * self.h
        return header + lut + bytes(pal_bytes) + bytes(offsets) + bytes(pixels)


# ==============================================================================
# ICO1 (12x10 item icon bank)
# ==============================================================================

@dataclass
class Ico1File:
    w: int
    h: int
    icons: List[bytearray]

    @classmethod
    def from_bytes(cls, data: bytes) -> "Ico1File":
        magic, w, h, count, _rsv = struct.unpack_from("<4sBBBB", data, 0)
        if magic != b"ICO1":
            raise ValueError("Not an ICO1 file")
        sz = w * h
        icons: List[bytearray] = []
        off = 8
        for _ in range(count):
            icons.append(bytearray(data[off : off + sz]))
            off += sz
        return cls(w=w, h=h, icons=icons)

    def to_bytes(self) -> bytes:
        header = struct.pack("<4sBBBB", b"ICO1", self.w, self.h, len(self.icons), 0)
        out = bytearray(header)
        sz = self.w * self.h
        for ic in self.icons:
            out.extend(ic[:sz].ljust(sz, b"\x00"))
        return bytes(out)


# ==============================================================================
# MAP1 (location map)
# ==============================================================================

@dataclass
class Map1File:
    w: int
    h: int
    ambient: int
    tiles: bytearray
    decor: bytearray
    npcs: List[List[int]]      # [id, x, y, faction, ai_type, hp, weapon_id, dlg_id, flags]
    objects: List[List[int]]   # [x, y, kind, lock_diff, loot_tbl, state]
    triggers: List[List[int]]  # [x, y, kind, target_loc, target_x, target_y, cond_gvar]

    @classmethod
    def from_bytes(cls, data: bytes) -> "Map1File":
        magic, w, h, ambient, n_cnt, o_cnt, t_cnt, _rsv = struct.unpack_from("<4sBBBBBBH", data, 0)
        if magic != b"MAP1":
            raise ValueError("Not a MAP1 file")
        sz = w * h
        off = 12
        tiles = bytearray(data[off : off + sz])
        off += sz
        decor = bytearray(data[off : off + sz])
        off += sz
        npcs: List[List[int]] = []
        for _ in range(n_cnt):
            npcs.append(list(struct.unpack_from("<BBBBBBBBH", data, off)))
            off += 10
        objects: List[List[int]] = []
        for _ in range(o_cnt):
            objects.append(list(struct.unpack_from("<BBBBBB4x", data, off)))
            off += 10
        triggers: List[List[int]] = []
        for _ in range(t_cnt):
            triggers.append(list(struct.unpack_from("<BBBBBBB1x", data, off)))
            off += 8
        return cls(w=w, h=h, ambient=ambient, tiles=tiles, decor=decor, npcs=npcs, objects=objects, triggers=triggers)

    def to_bytes(self) -> bytes:
        header = struct.pack(
            "<4sBBBBBBH",
            b"MAP1", self.w, self.h, self.ambient & 0xFF,
            len(self.npcs), len(self.objects), len(self.triggers), 0,
        )
        out = bytearray(header)
        out.extend(self.tiles[: self.w * self.h])
        out.extend(self.decor[: self.w * self.h])
        for n in self.npcs:
            out.extend(struct.pack("<BBBBBBBBH", *[int(v) & 0xFF for v in n[:8]], int(n[8]) & 0xFFFF))
        for o in self.objects:
            out.extend(struct.pack("<BBBBBB4x", *[int(v) & 0xFF for v in o[:6]]))
        for t in self.triggers:
            out.extend(struct.pack("<BBBBBBB1x", *[int(v) & 0xFF for v in t[:7]]))
        return bytes(out)


# ==============================================================================
# DLG1 (branching dialogue tree)
# ==============================================================================

@dataclass
class DlgOption:
    text: str
    ct: int = 0
    ca: int = 0
    cv: int = 0
    at: int = 0
    aa: int = 0
    av: int = 0
    nxt: int = 0xFFFF


@dataclass
class DlgNode:
    node_id: int
    speaker: str
    text: str
    options: List[DlgOption] = field(default_factory=list)


@dataclass
class Dlg1File:
    nodes: List[DlgNode]

    @classmethod
    def from_bytes(cls, data: bytes) -> "Dlg1File":
        magic, n_cnt, o_cnt, str_off, str_cnt = struct.unpack_from("<4sHHHH", data, 0)
        if magic != b"DLG1":
            raise ValueError("Not a DLG1 file")
        pool_base = str_off + str_cnt * 2

        def get_str(sid: int) -> str:
            if sid >= str_cnt:
                return ""
            rel = struct.unpack_from("<H", data, str_off + sid * 2)[0]
            return _read_cstr_cp866(data, pool_base + rel)

        opt_base = 12 + n_cnt * 10
        nodes: List[DlgNode] = []
        for i in range(n_cnt):
            nid, spk_id, txt_id, first_opt, opt_cnt = struct.unpack_from("<HHHHH", data, 12 + i * 10)
            opts: List[DlgOption] = []
            for k in range(opt_cnt):
                oi = first_opt + k
                if oi >= o_cnt:
                    break
                otxt_id, ct, ca, cv, at, aa, av, nxt = struct.unpack_from("<HBBBBBBH", data, opt_base + oi * 10)
                opts.append(DlgOption(text=get_str(otxt_id), ct=ct, ca=ca, cv=cv, at=at, aa=aa, av=av, nxt=nxt))
            nodes.append(DlgNode(node_id=nid, speaker=get_str(spk_id), text=get_str(txt_id), options=opts))
        return cls(nodes=nodes)

    def to_bytes(self) -> bytes:
        strings: List[bytes] = []
        str_map: Dict[str, int] = {}

        def intern(s: str) -> int:
            if s not in str_map:
                str_map[s] = len(strings)
                strings.append(s.encode("cp866", errors="replace") + b"\x00")
            return str_map[s]

        node_recs = bytearray()
        opt_recs = bytearray()
        cur_opt = 0
        for node in self.nodes:
            spk_id = intern(node.speaker)
            txt_id = intern(node.text)
            node_recs.extend(struct.pack("<HHHHH", node.node_id & 0xFFFF, spk_id, txt_id, cur_opt, len(node.options)))
            for opt in node.options:
                otxt_id = intern(opt.text)
                opt_recs.extend(struct.pack(
                    "<HBBBBBBH",
                    otxt_id,
                    opt.ct & 0xFF, opt.ca & 0xFF, opt.cv & 0xFF,
                    opt.at & 0xFF, opt.aa & 0xFF, opt.av & 0xFF,
                    opt.nxt & 0xFFFF,
                ))
                cur_opt += 1

        offsets = bytearray()
        pool = bytearray()
        for raw in strings:
            offsets.extend(struct.pack("<H", len(pool)))
            pool.extend(raw)

        str_off = 12 + len(node_recs) + len(opt_recs)
        header = struct.pack("<4sHHHH", b"DLG1", len(self.nodes), cur_opt, str_off, len(strings))
        return header + bytes(node_recs) + bytes(opt_recs) + bytes(offsets) + bytes(pool)


# ==============================================================================
# ITM1 (item database)
# ==============================================================================

@dataclass
class ItemRec:
    iid: int
    kind: int
    spr: int
    weight: int
    value: int
    p1: int
    p2: int
    p3: int
    ap: int
    flags: int
    name: str


@dataclass
class Itm1File:
    items: List[ItemRec]

    @classmethod
    def from_bytes(cls, data: bytes) -> "Itm1File":
        magic, cnt, pool_off, _pool_len = struct.unpack_from("<4sHHH", data, 0)
        if magic != b"ITM1":
            raise ValueError("Not an ITM1 file")
        items: List[ItemRec] = []
        for i in range(cnt):
            iid, kind, spr, wt, val, p1, p2, p3, ap, flags, noff = struct.unpack_from(
                "<BBBBHBBBBHH", data, 10 + i * 14
            )
            items.append(ItemRec(
                iid=iid, kind=kind, spr=spr, weight=wt, value=val,
                p1=p1, p2=p2, p3=p3, ap=ap, flags=flags,
                name=_read_cstr_cp866(data, pool_off + noff),
            ))
        return cls(items=items)

    def to_bytes(self) -> bytes:
        pool = bytearray()
        recs = bytearray()
        for it in self.items:
            noff = len(pool)
            pool.extend(it.name.encode("cp866", errors="replace") + b"\x00")
            recs.extend(struct.pack(
                "<BBBBHBBBBHH",
                it.iid & 0xFF, it.kind & 0xFF, it.spr & 0xFF, it.weight & 0xFF,
                it.value & 0xFFFF,
                it.p1 & 0xFF, it.p2 & 0xFF, it.p3 & 0xFF, it.ap & 0xFF,
                it.flags & 0xFFFF, noff & 0xFFFF,
            ))
        header = struct.pack("<4sHHH", b"ITM1", len(self.items), 10 + len(recs), len(pool))
        return header + bytes(recs) + bytes(pool)


# ==============================================================================
# FNT1 (monochrome bitmap font)
# ==============================================================================

@dataclass
class Fnt1File:
    gw: int
    gh: int
    glyphs: List[bytearray]

    @classmethod
    def from_bytes(cls, data: bytes) -> "Fnt1File":
        magic, gw, gh, count, _rsv = struct.unpack_from("<4sBBBB", data, 0)
        if magic != b"FNT1":
            raise ValueError("Not a FNT1 file")
        glyphs: List[bytearray] = []
        off = 8
        for _ in range(count):
            glyphs.append(bytearray(data[off : off + gh]))
            off += gh
        return cls(gw=gw, gh=gh, glyphs=glyphs)

    def to_bytes(self) -> bytes:
        header = struct.pack("<4sBBBB", b"FNT1", self.gw, self.gh, len(self.glyphs), 0)
        out = bytearray(header)
        for g in self.glyphs:
            out.extend(g[: self.gh].ljust(self.gh, b"\x00"))
        return bytes(out)

    @staticmethod
    def glyph_label(idx: int) -> str:
        if 0 <= idx < 96:
            return repr(chr(32 + idx))
        if 96 <= idx < 128:
            return bytes([0x80 + (idx - 96)]).decode("cp866", errors="replace")
        if 128 <= idx < 144:
            return bytes([0xA0 + (idx - 128)]).decode("cp866", errors="replace")
        if 144 <= idx < 160:
            return bytes([0xE0 + (idx - 144)]).decode("cp866", errors="replace")
        if idx == 160:
            return "Ё"
        if idx == 161:
            return "ё"
        return f"#{idx}"


# ==============================================================================
# INT1 (RLE 16-color intro slideshow)
# ==============================================================================

@dataclass
class Int1File:
    w: int
    h: int
    palette: List[RGB6]
    slides: List[bytearray]  # decoded w*h bytes each

    @classmethod
    def from_bytes(cls, data: bytes) -> "Int1File":
        magic, w, h, count, pal_cnt, _rsv = struct.unpack_from("<4sBBBBI", data, 0)
        if magic != b"INT1":
            raise ValueError("Not an INT1 file")
        pal: List[RGB6] = []
        for i in range(pal_cnt):
            r, g, b = data[12 + i * 3 : 12 + i * 3 + 3]
            pal.append((r, g, b))
        tbl_off = 12 + pal_cnt * 3
        total_px = w * h
        slides: List[bytearray] = []
        for i in range(count):
            doff, dlen = struct.unpack_from("<HH", data, tbl_off + i * 4)
            raw = data[doff : doff + dlen]
            px = bytearray()
            j = 0
            while j + 1 < len(raw) and len(px) < total_px:
                run, col = raw[j], raw[j + 1]
                px.extend(bytes([col]) * run)
                j += 2
            if len(px) < total_px:
                px.extend(b"\x00" * (total_px - len(px)))
            slides.append(px[:total_px])
        return cls(w=w, h=h, palette=pal, slides=slides)

    def to_bytes(self) -> bytes:
        hdr_sz = 12 + len(self.palette) * 3
        tbl_sz = len(self.slides) * 4
        cur_off = hdr_sz + tbl_sz
        tbl = bytearray()
        blob = bytearray()
        for px in self.slides:
            enc = bytearray()
            i = 0
            n = self.w * self.h
            while i < n:
                c = px[i] & 0x0F
                run = 1
                while i + run < n and run < 255 and (px[i + run] & 0x0F) == c:
                    run += 1
                enc.append(run)
                enc.append(c)
                i += run
            tbl.extend(struct.pack("<HH", cur_off, len(enc)))
            blob.extend(enc)
            cur_off += len(enc)
        pal_bytes = bytearray()
        for r, g, b in self.palette:
            pal_bytes.extend((r & 63, g & 63, b & 63))
        header = struct.pack("<4sBBBBI", b"INT1", self.w, self.h, len(self.slides), len(self.palette), 0)
        return header + bytes(pal_bytes) + bytes(tbl) + bytes(blob)


# ==============================================================================
# ASV3 / ASV2 (savegame)
# ==============================================================================

@dataclass
class SavFile:
    version: str = "ASV3"
    loc: int = 0
    px: int = 4
    py: int = 4
    hp: int = 26
    rad: int = 0
    day: int = 1
    xp: int = 0
    lvl: int = 1
    caps: int = 45
    eq_weap: int = 1
    eq_arm: int = 4
    stats: List[int] = field(default_factory=lambda: [5, 6, 5, 5, 6, 6, 5, 0])
    inv_id: List[int] = field(default_factory=lambda: [1, 3, 4, 5, 6, 7, 8, 0])
    inv_qty: List[int] = field(default_factory=lambda: [1, 1, 1, 2, 1, 24, 1, 0])
    crate_used: bytearray = field(default_factory=lambda: bytearray(48))
    npc_dead: bytearray = field(default_factory=lambda: bytearray(48))
    gvars: bytearray = field(default_factory=lambda: bytearray(48))
    qstat: bytearray = field(default_factory=lambda: bytearray(16))
    checksum_ok: bool = True
    stored_cs: int = 0
    calc_cs: int = 0

    @classmethod
    def from_bytes(cls, data: bytes) -> "SavFile":
        ver = data[:4].decode("ascii", errors="replace")
        if ver not in ("ASV2", "ASV3"):
            raise ValueError(f"Unsupported save magic: {ver!r}")
        cs_off = 206 if ver == "ASV3" else 190
        if len(data) < cs_off + 2:
            raise ValueError(f"Truncated {ver} file ({len(data)} B)")
        calc = (0x5A + sum(data[:cs_off])) & 0xFFFF
        stored = struct.unpack_from("<H", data, cs_off)[0]
        return cls(
            version=ver,
            loc=data[4],
            px=data[5],
            py=data[6],
            hp=data[7],
            rad=data[8],
            day=struct.unpack_from("<H", data, 10)[0],
            xp=struct.unpack_from("<H", data, 12)[0],
            lvl=data[14],
            caps=struct.unpack_from("<H", data, 16)[0],
            eq_weap=data[18],
            eq_arm=data[19],
            stats=list(data[20:28]),
            inv_id=list(data[28:36]),
            inv_qty=list(data[36:44]),
            crate_used=bytearray(data[44:92]),
            npc_dead=bytearray(data[92:140]),
            gvars=bytearray(data[140:188]),
            qstat=bytearray(data[188:204]) if ver == "ASV3" else bytearray(16),
            checksum_ok=(calc == stored),
            stored_cs=stored,
            calc_cs=calc,
        )

    def to_bytes(self, force_v3: bool = True) -> bytes:
        ver = "ASV3" if force_v3 else self.version
        sz = 208 if ver == "ASV3" else 192
        buf = bytearray(sz)
        buf[0:4] = ver.encode("ascii")
        buf[4] = self.loc & 0xFF
        buf[5] = self.px & 0xFF
        buf[6] = self.py & 0xFF
        buf[7] = self.hp & 0xFF
        buf[8] = self.rad & 0xFF
        struct.pack_into("<H", buf, 10, self.day & 0xFFFF)
        struct.pack_into("<H", buf, 12, self.xp & 0xFFFF)
        buf[14] = self.lvl & 0xFF
        struct.pack_into("<H", buf, 16, self.caps & 0xFFFF)
        buf[18] = self.eq_weap & 0xFF
        buf[19] = self.eq_arm & 0xFF
        buf[20:28] = bytes(v & 0xFF for v in self.stats[:8]).ljust(8, b"\x00")
        buf[28:36] = bytes(v & 0xFF for v in self.inv_id[:8]).ljust(8, b"\x00")
        buf[36:44] = bytes(v & 0xFF for v in self.inv_qty[:8]).ljust(8, b"\x00")
        buf[44:92] = bytes(self.crate_used[:48]).ljust(48, b"\x00")
        buf[92:140] = bytes(self.npc_dead[:48]).ljust(48, b"\x00")
        buf[140:188] = bytes(self.gvars[:48]).ljust(48, b"\x00")
        cs_off = 206 if ver == "ASV3" else 190
        if ver == "ASV3":
            buf[188:204] = bytes(self.qstat[:16]).ljust(16, b"\x00")
        cs = (0x5A + sum(buf[:cs_off])) & 0xFFFF
        struct.pack_into("<H", buf, cs_off, cs)
        self.calc_cs = cs
        self.stored_cs = cs
        self.checksum_ok = True
        self.version = ver
        return bytes(buf)


def load_asset_palette_fallback(base_dir: Path) -> List[RGB6]:
    """Load the 112-color VGA palette from CORE.SPR (used for ICO1 icons)."""
    core = base_dir / "CORE.SPR"
    if core.is_file():
        try:
            return Spr1File.from_bytes(core.read_bytes()).palette
        except Exception:
            pass
    # Safe grayscale/phosphor fallback
    return [(i * 2 % 64, i * 2 % 64, i * 2 % 64) for i in range(112)]
