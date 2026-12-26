#!/usr/bin/env python3
"""Self-Extracting [BITS 16] Real-Mode TLX1 Executable Packer (LZSS, LZEXE-style).

Compresses a compiled TensorLang TLX1 userland executable into a smaller, 100%
self-contained [BITS 16] TLX1 executable that unpacks itself in-place inside its
allocated MCB segment (and also works standalone in X86SegVM / QEMU / v86).
"""

from __future__ import annotations

import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Tuple

TLX1_MAGIC = b"TLX1"
TLX1_FLAG_LZSS = 0x0001
MAX_SAFE_BSS_END = 0xEA00  # Leaves >= 4 KB stack + safety margin below 0xFFF0


def compress_lzss(data: bytes) -> bytes:
    """Fast hash-chain LZSS compressor matching the 16-bit x86 stub format.

    Stream format:
      Repeated groups controlled by an 8-bit `flags` byte (LSB first):
        - bit == 1: 1 literal byte (`lodsb; stosb`)
        - bit == 0: 16-bit LE word `w`:
            * `w == 0x0000`: End-Of-Stream sentinel
            * otherwise: `offset = w & 0x0FFF` (1..4095), `length = (w >> 12) + 3` (3..18)
    """
    n = len(data)
    out = bytearray()
    # Hash table of 3-byte prefixes -> recent positions
    head = [-1] * 4096
    prev = [-1] * n

    pos = 0
    items_buf = bytearray()
    flag_byte = 0
    bit_idx = 0

    def flush_group() -> None:
        nonlocal flag_byte, bit_idx
        out.append(flag_byte)
        out.extend(items_buf)
        items_buf.clear()
        flag_byte = 0
        bit_idx = 0

    def record_pos(p: int) -> None:
        if p + 2 < n:
            h = ((data[p] << 4) ^ (data[p + 1] << 2) ^ data[p + 2]) & 0x0FFF
            prev[p] = head[h]
            head[h] = p

    while pos < n:
        best_len = 0
        best_off = 0
        if pos + 3 <= n:
            h = ((data[pos] << 4) ^ (data[pos + 1] << 2) ^ data[pos + 2]) & 0x0FFF
            cand = head[h]
            max_len = min(18, n - pos)
            chain = 0
            b0 = data[pos]
            while cand != -1 and (pos - cand) <= 4095 and chain < 96:
                if data[cand] == b0 and data[cand + best_len] == data[pos + best_len]:
                    ml = 0
                    while ml < max_len and data[cand + ml] == data[pos + ml]:
                        ml += 1
                    if ml >= 3 and ml > best_len:
                        best_len = ml
                        best_off = pos - cand
                        if best_len == max_len:
                            break
                cand = prev[cand]
                chain += 1

        if best_len >= 3:
            word = ((best_len - 3) << 12) | best_off
            items_buf.append(word & 0xFF)
            items_buf.append((word >> 8) & 0xFF)
            for k in range(best_len):
                record_pos(pos + k)
            pos += best_len
        else:
            flag_byte |= 1 << bit_idx
            items_buf.append(data[pos])
            record_pos(pos)
            pos += 1

        bit_idx += 1
        if bit_idx == 8:
            flush_group()

    # Append End-Of-Stream token (flag bit = 0, word = 0x0000)
    items_buf.append(0)
    items_buf.append(0)
    flush_group()
    return bytes(out)


def decompress_lzss(stream: bytes) -> bytes:
    """Reference verifier matching the 16-bit x86 decompressor bit-for-bit."""
    out = bytearray()
    si = 0
    n = len(stream)
    while si < n:
        flags = stream[si]
        si += 1
        for _ in range(8):
            if flags & 1:
                out.append(stream[si])
                si += 1
            else:
                w = stream[si] | (stream[si + 1] << 8)
                si += 2
                if w == 0:
                    return bytes(out)
                off = w & 0x0FFF
                length = (w >> 12) + 3
                src = len(out) - off
                for _ in range(length):
                    out.append(out[src])
                    src += 1
            flags >>= 1
    raise ValueError("Truncated LZSS stream (missing EOS sentinel)")


def _compute_max_unpack_delta(stream: bytes) -> int:
    """Compute max(di - si) across every step of in-place LZSS decompression."""
    si = 0
    di = 0
    max_delta = 0
    n = len(stream)
    while si < n:
        flags = stream[si]
        si += 1
        for _ in range(8):
            if flags & 1:
                si += 1
                di += 1
            else:
                w = stream[si] | (stream[si + 1] << 8)
                si += 2
                if w == 0:
                    if di - si > max_delta:
                        max_delta = di - si
                    return max_delta
                di += (w >> 12) + 3
            if di - si > max_delta:
                max_delta = di - si
            flags >>= 1
    return max_delta


def _assemble_stub(asm_source: str) -> bytes:
    with tempfile.TemporaryDirectory() as td:
        ap = Path(td) / "stub.asm"
        bp = Path(td) / "stub.bin"
        ap.write_text(asm_source, encoding="utf-8")
        proc = subprocess.run(["nasm", "-f", "bin", str(ap), "-o", str(bp)], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"NASM failed assembling TLX1 stub:\n{proc.stderr}")
        return bp.read_bytes()


def pack_tlx1_bytes(orig: bytes, min_savings: int = 512) -> Tuple[bytes, bool]:
    """Pack a TLX1 binary into a self-extracting [BITS 16] TLX1 binary if safe and smaller.

    Returns (packed_or_orig_bytes, was_packed).
    """
    if len(orig) < 256 or orig[2:6] != TLX1_MAGIC:
        return orig, False

    orig_bss_start, orig_bss_end, stack_bytes, flags, ver = struct.unpack_from("<HHHHH", orig, 6)
    if flags & TLX1_FLAG_LZSS:
        return orig, False

    orig_len = len(orig)
    comp = compress_lzss(orig)
    if decompress_lzss(comp) != orig:
        raise AssertionError("LZSS round-trip verification failed")

    comp_len = len(comp)
    max_delta = _compute_max_unpack_delta(comp)
    reloc_off = (max(max_delta, orig_len - comp_len, 96) + 32) & ~1
    tail_max = 64
    packed_bss_end = max(orig_bss_end, reloc_off + comp_len + tail_max + 64)
    if packed_bss_end > MAX_SAFE_BSS_END:
        return orig, False

    # Assemble tiny [BITS 16] header + backward overlap-safe relocator + LZSS unpacker tail
    comp_db = ", ".join(str(b) for b in comp)
    stub_asm = f"""[BITS 16]
[ORG 0x0000]

    jmp short stub_entry
    db 'TLX1'
    dw packed_end
    dw 0x{packed_bss_end:04X}
    dw 0x{stack_bytes:04X}
    dw 0x{(flags | TLX1_FLAG_LZSS):04X}
    dw 0x{ver:04X}

stub_entry:
    push cs
    pop ds
    push cs
    pop es
    std
    mov cx, packed_end - payload_start
    mov si, packed_end - 1
    mov di, 0x{reloc_off:04X} + (packed_end - payload_start) - 1
    rep movsb
    cld
    mov ax, 0x{(reloc_off + comp_len):04X}
    jmp ax

payload_start:
    db {comp_db}

unpack_tail:
    mov si, 0x{reloc_off:04X}
    xor di, di
.next_group:
    lodsb
    mov dl, al
    mov dh, 8
.next_item:
    shr dl, 1
    jnc .match
    lodsb
    stosb
    jmp short .step
.match:
    lodsw
    test ax, ax
    jz .done
    mov bx, ax
    and bx, 0x0FFF
    mov cx, ax
    shr cx, 12
    add cx, 3
    push si
    mov si, di
    sub si, bx
    rep movsb
    pop si
.step:
    dec dh
    jnz .next_item
    jmp short .next_group
.done:
    xor ax, ax
    jmp ax

packed_end:
"""
    packed = _assemble_stub(stub_asm)
    if len(packed) + min_savings > orig_len:
        return orig, False
    return packed, True
