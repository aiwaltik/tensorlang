#!/usr/bin/env python3
"""TLX2 Multi-Segment 16-bit Real-Mode Executable Format Builder & Inspector.

Supports separate code segments (CS0, CS1, ... up to 7) + dedicated data/bss/stack
segment (DS = ES = SS), plus a segment relocation table patched by LamaOS kproc.tns.

Header Layout (32 bytes at file offset 0x0000, little-endian):
  +0..+3   : magic        4s  = b"TLX2" (u16[0]=0x4C54, u16[2]=0x3258)
  +4..+5   : version      u16 = 0x0200
  +6..+7   : flags        u16 = 0x0000
  +8..+9   : num_segs     u16 = N (2..8)
  +10..+11 : entry_seg    u16 = 0 (index into segment table)
  +12..+13 : entry_ip     u16 = 0x0000
  +14..+15 : data_seg_idx u16 = N - 1 (index for DS=ES=SS)
  +16..+17 : stack_bytes  u16 = 0x1000
  +18..+19 : reloc_off    u16 = byte offset of relocation table
  +20..+21 : reloc_cnt    u16 = number of relocation entries
  +22..+23 : table_off    u16 = 32 (byte offset of segment table)
  +24..+31 : reserved     8B  = 0

Segment Table Entry (12 bytes each at table_off):
  +0..+3   : file_off     u32 (offset of segment bytes in file)
  +4..+5   : file_size    u16 (bytes to load from file)
  +6..+7   : mem_para     u16 (16-byte MCB paragraphs to allocate)
  +8..+9   : bss_start    u16 (offset to begin zero-fill inside segment)
  +10..+11 : bss_end      u16 (offset to end zero-fill inside segment)

Relocation Table Entry (6 bytes each at reloc_off):
  +0..+1   : patch_seg    u16 (segment index containing u16 word to patch)
  +2..+3   : patch_off    u16 (byte offset inside patch_seg)
  +4..+5   : target_seg   u16 (segment index whose real MCB segment address is written)
"""

from __future__ import annotations

import re
import struct
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple

TLX2_MAGIC = b"TLX2"
TLX2_VERSION = 0x0200
TLX2_HEADER_SIZE = 32
TLX2_SEG_ENTRY_SIZE = 12
TLX2_RELOC_ENTRY_SIZE = 6
TLX2_MAX_SEGS = 8


@dataclass
class TLX2SegSpec:
    payload: bytes
    mem_para: int = 0
    bss_start: int = 0
    bss_end: int = 0


@dataclass
class TLX2Reloc:
    patch_seg: int
    patch_off: int
    target_seg: int


@dataclass
class TLX2Header:
    version: int
    flags: int
    num_segs: int
    entry_seg: int
    entry_ip: int
    data_seg_idx: int
    stack_bytes: int
    reloc_off: int
    reloc_cnt: int
    table_off: int
    segs: List[Tuple[int, int, int, int, int]] = field(default_factory=list)
    relocs: List[TLX2Reloc] = field(default_factory=list)


def pack_tlx2(
    code_segs: List[bytes],
    data_bytes: bytes,
    *,
    bss_bytes: int = 0,
    stack_bytes: int = 0x1000,
    relocs: List[TLX2Reloc] | None = None,
    entry_seg: int = 0,
    entry_ip: int = 0,
) -> bytes:
    """Pack code segments + separate data/bss/stack segment into a TLX2 executable."""
    if not code_segs:
        raise ValueError("TLX2 requires at least one code segment")
    if len(code_segs) + 1 > TLX2_MAX_SEGS:
        raise ValueError(f"TLX2 supports at most {TLX2_MAX_SEGS} segments total")

    reloc_list = list(relocs or [])
    seg_specs: List[TLX2SegSpec] = []
    for cs_bytes in code_segs:
        if len(cs_bytes) > 65520:
            raise ValueError(f"Code segment exceeds 64 KB limit ({len(cs_bytes)} B)")
        para = max(1, (len(cs_bytes) + 15) >> 4)
        seg_specs.append(TLX2SegSpec(payload=cs_bytes, mem_para=para, bss_start=0, bss_end=0))

    data_len = len(data_bytes)
    data_bss_end = data_len + bss_bytes
    data_total = data_bss_end + stack_bytes + 64
    if data_total > 0xFFF0:
        raise ValueError(f"Data+BSS+Stack segment exceeds 64 KB limit ({data_total} B)")
    data_para = max(16, (data_total + 15) >> 4)
    seg_specs.append(TLX2SegSpec(
        payload=data_bytes,
        mem_para=data_para,
        bss_start=data_len,
        bss_end=data_bss_end,
    ))

    num_segs = len(seg_specs)
    data_seg_idx = num_segs - 1
    table_off = TLX2_HEADER_SIZE
    reloc_off = table_off + num_segs * TLX2_SEG_ENTRY_SIZE
    payload_start = reloc_off + len(reloc_list) * TLX2_RELOC_ENTRY_SIZE

    seg_table = bytearray()
    payloads = bytearray()
    cur_off = payload_start
    for spec in seg_specs:
        sz = len(spec.payload)
        seg_table.extend(struct.pack(
            "<IHHHH", cur_off, sz, spec.mem_para, spec.bss_start, spec.bss_end
        ))
        payloads.extend(spec.payload)
        cur_off += sz

    reloc_bytes = bytearray()
    for r in reloc_list:
        if not (0 <= r.patch_seg < num_segs and 0 <= r.target_seg < num_segs):
            raise ValueError(f"Invalid relocation segment index: {r}")
        reloc_bytes.extend(struct.pack("<HHH", r.patch_seg, r.patch_off, r.target_seg))

    header = struct.pack(
        "<4sHHHHHHHHHH8x",
        TLX2_MAGIC,
        TLX2_VERSION,
        0,
        num_segs,
        entry_seg,
        entry_ip,
        data_seg_idx,
        stack_bytes,
        reloc_off,
        len(reloc_list),
        table_off,
    )
    assert len(header) == TLX2_HEADER_SIZE
    return header + bytes(seg_table) + bytes(reloc_bytes) + bytes(payloads)


def parse_tlx2_header(data: bytes) -> TLX2Header:
    """Parse and validate a TLX2 executable header, segment table & relocations."""
    if len(data) < TLX2_HEADER_SIZE or data[:4] != TLX2_MAGIC:
        raise ValueError("Not a valid TLX2 executable")
    (
        _magic, version, flags, num_segs, entry_seg, entry_ip,
        data_seg_idx, stack_bytes, reloc_off, reloc_cnt, table_off,
    ) = struct.unpack_from("<4sHHHHHHHHHH8x", data, 0)
    if num_segs < 2 or num_segs > TLX2_MAX_SEGS:
        raise ValueError(f"Invalid TLX2 num_segs={num_segs}")
    segs: List[Tuple[int, int, int, int, int]] = []
    for i in range(num_segs):
        segs.append(struct.unpack_from("<IHHHH", data, table_off + i * TLX2_SEG_ENTRY_SIZE))
    relocs: List[TLX2Reloc] = []
    for i in range(reloc_cnt):
        ps, po, ts = struct.unpack_from("<HHH", data, reloc_off + i * TLX2_RELOC_ENTRY_SIZE)
        relocs.append(TLX2Reloc(patch_seg=ps, patch_off=po, target_seg=ts))
    return TLX2Header(
        version=version,
        flags=flags,
        num_segs=num_segs,
        entry_seg=entry_seg,
        entry_ip=entry_ip,
        data_seg_idx=data_seg_idx,
        stack_bytes=stack_bytes,
        reloc_off=reloc_off,
        reloc_cnt=reloc_cnt,
        table_off=table_off,
        segs=segs,
        relocs=relocs,
    )


def _split_asm_sections(asm_text: str) -> Tuple[str, str, str]:
    """Split TensorLang NASM output into (text_body, data_body, bss_body)."""
    m_text = re.search(r'^\s*section\s+\.text\b[^\n]*\n', asm_text, re.M)
    if not m_text:
        raise ValueError("ASM file has no 'section .text'")
    rest = asm_text[m_text.end():]
    m_data = re.search(r'^\s*section\s+\.data\b[^\n]*\n', rest, re.M)
    m_bss = re.search(r'^\s*section\s+\.bss\b[^\n]*\n', rest, re.M)

    if m_data and m_bss:
        text_body = rest[:m_data.start()]
        data_body = rest[m_data.end():m_bss.start()]
        bss_body = rest[m_bss.end():]
    elif m_data:
        text_body = rest[:m_data.start()]
        data_body = rest[m_data.end():]
        bss_body = ""
    elif m_bss:
        text_body = rest[:m_bss.start()]
        data_body = ""
        bss_body = rest[m_bss.end():]
    else:
        raise ValueError("ASM file has neither 'section .data' nor 'section .bss'")
    return text_body, data_body, bss_body


def _parse_nasm_map_symbols(map_path: Path) -> List[Tuple[str, int]]:
    """Extract (name, virtual_offset) pairs from a NASM [map symbols] file."""
    syms: List[Tuple[str, int]] = []
    in_syms = False
    for line in map_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s:
            continue
        if "Real" in s and "Virtual" in s and "Name" in s:
            in_syms = True
            continue
        if in_syms:
            m = re.match(r'^([0-9A-Fa-f]+)\s+([0-9A-Fa-f]+)\s+([A-Za-z_.$@?][A-Za-z0-9_.$@?]*)$', s)
            if m:
                syms.append((m.group(3), int(m.group(2), 16)))
    return syms


def build_tlx2_small_from_asm(asm_file: str, out_bin: str, stack_bytes: int = 0x1000) -> bytes:
    """Assemble a TensorLang 16-bit .asm file into a TLX2 executable with CS != DS.

    Allocates:
      seg 0 (CS0): startup stub + all .text (full 64 KB budget!)
      seg 1 (DS/ES/SS): 4-byte saved caller SS:SP + .data + .bss + stack (full 64 KB budget!)
    Records a real TLX2 relocation entry patching CS0:0x0001 -> runtime DS segment.
    """
    asm_path = Path(asm_file)
    asm_text = asm_path.read_text(encoding="utf-8", errors="ignore")
    text_body, data_body, bss_body = _split_asm_sections(asm_text)

    # Compute BSS size accurately for data segment sizing
    bss_sz = sum(
        int(m.group(2)) * (1 if m.group(1) == "resb" else (2 if m.group(1) == "resw" else 4))
        for m in re.finditer(r'\b(resb|resw|resd)\s+(\d+)', bss_body)
    )

    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        # 1. Assemble DATA + BSS segment (starts at 0x0004; 0x0000..0x0003 holds caller SS:SP)
        data_asm = tdir / "data.asm"
        data_bin_p = tdir / "data.bin"
        data_map_p = tdir / "data.map"
        data_asm.write_text(
            "[BITS 16]\n"
            "[ORG 0x0004]\n"
            f"[map symbols {data_map_p.as_posix()}]\n"
            "section .data align=1\n"
            + data_body + "\n"
            "section .bss align=1\n"
            "_bss_start:\n"
            + bss_body + "\n"
            "_bss_end:\n",
            encoding="utf-8",
        )
        p1 = subprocess.run(
            ["nasm", "-f", "bin", str(data_asm), "-o", str(data_bin_p)],
            capture_output=True, text=True,
        )
        if p1.returncode != 0:
            raise RuntimeError(f"TLX2 data segment assembly failed:\n{p1.stderr}")

        data_raw = b"\x00\x00\x00\x00" + data_bin_p.read_bytes()
        data_syms = _parse_nasm_map_symbols(data_map_p)
        data_sym_names = {name for name, _ in data_syms}

        # Rewrite explicit [cs:sym] references only when sym lives in DS
        def _fix_cs_override(m: re.Match) -> str:
            sym = m.group(1)
            return m.group(0).replace("[cs:", "[ds:") if sym in data_sym_names else m.group(0)

        patched_text = re.sub(r'\[cs:([A-Za-z_][A-Za-z0-9_.$]*)\b[^\]]*\]', _fix_cs_override, text_body)

        # Ensure every `retf ; Возврат в ядро` restores caller SS:SP cleanly
        exit_restore = (
            "    cli\n"
            "    mov ax, [ds:0x0000]\n"
            "    mov ss, ax\n"
            "    mov sp, [ds:0x0002]\n"
            "    sti\n"
            "    retf ; Возврат в ядро"
        )
        patched_text = patched_text.replace("    retf ; Возврат в ядро", exit_restore)

        # Compute final data segment stack top
        data_total = len(data_raw) + bss_sz + stack_bytes + 64
        data_para = max(16, (data_total + 15) >> 4)
        child_sp = (data_para << 4) - 2

        # 2. Export data symbols + any equ constants as EQU lines for code segment
        sym_inc = tdir / "data_syms.inc"
        sym_lines = [f"{name} equ 0x{addr:04X}" for name, addr in data_syms]
        for ln in (data_body + "\n" + bss_body).splitlines():
            st = ln.strip()
            if re.match(r'^[A-Za-z_][A-Za-z0-9_]*\s+equ\s+', st, re.I):
                sym_lines.append(st)
        sym_inc.write_text("\n".join(sym_lines) + "\n", encoding="utf-8")

        # 3. Assemble CODE segment (CS0, ORG 0x0000)
        # NOTE: byte offset 1 is the immediate operand of `mov ax, 0x0000` -> patched to data_seg!
        code_asm = tdir / "code.asm"
        code_bin_p = tdir / "code.bin"
        code_asm.write_text(
            "[BITS 16]\n"
            "[ORG 0x0000]\n"
            f'%include "{sym_inc.as_posix()}"\n'
            "program_start:\n"
            "    mov ax, 0x0000\n"
            "    mov ds, ax\n"
            "    mov es, ax\n"
            "    mov [ds:0x0000], ss\n"
            "    mov [ds:0x0002], sp\n"
            "    cli\n"
            "    mov ss, ax\n"
            f"    mov sp, 0x{child_sp:04X}\n"
            "    sti\n"
            "    cld\n"
            "    mov di, _bss_start\n"
            "    mov cx, _bss_end\n"
            "    sub cx, di\n"
            "    jz .bss_zero_done\n"
            "    xor al, al\n"
            "    rep stosb\n"
            ".bss_zero_done:\n"
            "    xor ax, ax\n"
            "    mov es, ax\n"
            "    cmp byte [es:0x04F0], 0\n"
            "    jne .color_init_done\n"
            "    mov byte [es:0x04F0], 0x0F\n"
            "    mov byte [es:0x04F1], 1\n"
            ".color_init_done:\n"
            "    push ds\n"
            "    pop es\n"
            "    jmp main\n"
            + patched_text + "\n",
            encoding="utf-8",
        )
        p2 = subprocess.run(
            ["nasm", "-f", "bin", str(code_asm), "-o", str(code_bin_p)],
            capture_output=True, text=True,
        )
        if p2.returncode != 0:
            raise RuntimeError(f"TLX2 code segment assembly failed:\n{p2.stderr}")

        code_raw = code_bin_p.read_bytes()

    blob = pack_tlx2(
        [code_raw],
        data_raw,
        bss_bytes=bss_sz,
        stack_bytes=stack_bytes,
        relocs=[TLX2Reloc(patch_seg=0, patch_off=1, target_seg=1)],
        entry_seg=0,
        entry_ip=0,
    )
    Path(out_bin).write_bytes(blob)
    return blob
