"""Unit & Real-CPU (QEMU) verification tests for tools/pack_tlx1.py."""

from __future__ import annotations

import struct
import subprocess
import tempfile
from pathlib import Path

import pytest

from tensorlang.driver.compiler import TensorLangCompiler
from tests.qemu.harness import QemuHarness, find_qemu_binary
from tools.pack_tlx1 import (
    MAX_SAFE_BSS_END,
    TLX1_FLAG_LZSS,
    compress_lzss,
    decompress_lzss,
    pack_tlx1_bytes,
)


def test_lzss_roundtrip_exact():
    sample = (b"LamaOS v5.0 TensorLang 16-bit Real Mode! " * 40) + bytes(range(256))
    comp = compress_lzss(sample)
    assert len(comp) < len(sample)
    assert decompress_lzss(comp) == sample


def test_pack_tlx1_header_and_idempotence():
    src = Path("lama_os/programs/clock/clock.tns")
    with tempfile.TemporaryDirectory() as td:
        asm = Path(td) / "clock.asm"
        raw_bin = Path(td) / "clock.bin"
        TensorLangCompiler().compile(str(src), str(asm), str(raw_bin), is_kernel=False, use_spinner=False)
        orig = raw_bin.read_bytes()

    orig_bss_start, orig_bss_end, orig_stk, _, orig_ver = struct.unpack_from("<HHHHH", orig, 6)
    packed, ok = pack_tlx1_bytes(orig, min_savings=256)
    assert ok is True
    assert len(packed) < len(orig)
    assert packed[2:6] == b"TLX1"

    pk_bss_start, pk_bss_end, pk_stk, pk_flags, pk_ver = struct.unpack_from("<HHHHH", packed, 6)
    assert pk_bss_start == len(packed)
    assert pk_bss_end >= orig_bss_end
    assert pk_bss_end <= MAX_SAFE_BSS_END
    assert pk_stk == orig_stk
    assert (pk_flags & TLX1_FLAG_LZSS) != 0
    assert pk_ver == orig_ver

    # Idempotence: packing an already-packed TLX1 binary returns it unchanged
    packed2, ok2 = pack_tlx1_bytes(packed, min_savings=1)
    assert ok2 is False
    assert packed2 == packed


def test_pack_tlx1_self_extraction_on_real_x86_cpu_in_qemu():
    if find_qemu_binary() is None:
        pytest.skip("QEMU not installed")

    # Compile a real TensorLang program writing "TLX1_SFX_OK" to COM1 (0x3F8) and returning via retf
    code = "\n".join([
        "import serial",
        "def make_tag(n: int) -> str:",
        "    acc = ''",
        "    i = 0",
        "    while i < n:",
        "        acc = acc + 'A'",
        "        i = i + 1",
        "    return acc",
        f"pad_a = '{'LamaOS_v5_Block_' * 20}'",
        "t = make_tag(4)",
        "serial.init()",
        "serial.write_str(pad_a)",
        "serial.write_str(':TLX1_SFX_OK:' + t + '\\r\\n')",
    ])
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        src = td_path / "sfx.tns"
        asm = td_path / "sfx.asm"
        raw_bin = td_path / "sfx.bin"
        src.write_text(code, encoding="utf-8")
        TensorLangCompiler().compile(str(src), str(asm), str(raw_bin), is_kernel=False, use_spinner=False)
        orig = raw_bin.read_bytes()

        packed, ok = pack_tlx1_bytes(orig, min_savings=64)
        assert ok is True
        assert len(packed) < len(orig)

        secs = (len(packed) + 511) // 512
        assert secs <= 17  # Fits on track 0 after boot sector

        # Tiny 512-byte boot sector: loads `secs` sectors from LBA 1 (CHS 0/0/2) to 0x3000:0x0000,
        # far-calls 0x3000:0x0000, then emits "RET_OK" on COM1!
        boot_asm = f"""[BITS 16]
[ORG 0x7C00]
    cli
    xor ax, ax
    mov ds, ax
    mov ax, 0x2000
    mov ss, ax
    mov sp, 0xFFFE
    sti

    mov ax, 0x3000
    mov es, ax
    xor bx, bx
    mov ah, 0x02
    mov al, {secs}
    mov ch, 0
    mov cl, 2
    mov dh, 0
    int 0x13

    mov ax, 0x3000
    mov ss, ax
    mov sp, 0xFFFE
    call 0x3000:0x0000

    mov dx, 0x3F8
    mov al, 'R'
    out dx, al
    mov al, 'E'
    out dx, al
    mov al, 'T'
    out dx, al
.halt:
    hlt
    jmp .halt
times 510 - ($ - $$) db 0
dw 0xAA55
"""
        b_asm = td_path / "boot.asm"
        b_bin = td_path / "boot.bin"
        b_asm.write_text(boot_asm, encoding="utf-8")
        subprocess.run(["nasm", "-f", "bin", str(b_asm), "-o", str(b_bin)], check=True)

        img = bytearray(1474560)
        img[0:512] = b_bin.read_bytes()
        img[512 : 512 + len(packed)] = packed
        img_path = td_path / "sfx_test.img"
        img_path.write_bytes(img)

        with QemuHarness(fda_path=img_path, copy_image=False) as vm:
            serial_out = vm.wait_for_serial("RET", timeout=10.0)
            assert "TLX1_SFX_OK:AAAA" in serial_out
            assert "RET" in serial_out
            # Verify unpacked code (.text) at 0x30000 matches original TLX1 header + code!
            ram_hdr = vm.read_phys_mem(0x30000, 64)
            assert ram_hdr == orig[:64]
