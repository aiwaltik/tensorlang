"""Gate G2 & Gate G7 Verification:
1. Real compiled `kcb.tns` + `kmcb.tns` + `kmemory.tns` + `kenv.tns` + `kipc.tns`
   running inside `X86SegVM` (1 MB Segmented Real-Mode VM).
2. External Bare-Metal OS Targets (`tiger_os/` & `examples_os/01..06`, including `x86_32`).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tensorlang.driver.compiler import TensorLangCompiler
from tests.unit.x86_asm_vm import X86SegVM

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _compile_kernel_harness(tmp_path: Path, body_code: str) -> str:
    """Compile a TensorLang program importing LamaOS v5 kernel modules into NASM ASM."""
    # Copy disjoint kernel modules into tmp_path so import resolution finds kcb/kmcb/kmemory/kenv/kipc
    kdir = REPO_ROOT / "lama_os" / "kernel"
    for mod in ("kcb.tns", "kmcb.tns", "kmemory.tns", "kenv.tns", "kipc.tns"):
        shutil.copy2(kdir / mod, tmp_path / mod)

    src = tmp_path / "harness.tns"
    asm = tmp_path / "harness.asm"
    bin_out = tmp_path / "harness.bin"
    src.write_text(body_code, encoding="utf-8")

    comp = TensorLangCompiler()
    comp.compile(str(src), output_asm=str(asm), output_bin=str(bin_out), is_kernel=False, use_spinner=False)
    assert bin_out.is_file() and bin_out.stat().st_size > 16
    return asm.read_text(encoding="utf-8")


class TestLamaOSv5KCBAndMCBInX86SegVM:
    def test_kcb_mcb_low_high_pools_vga_bridge_and_coalesce(self, tmp_path: Path):
        harness = """
import cpu
import mem
from kcb import KDATA_SEG, KCB_MAGIC, KCB_VER, KOFF_CWD_STR
from kmemory import kmem_init, kheap_alloc, kheap_free_block, kheap_used
from kmcb import (
    mcb_alloc, mcb_free, mcb_free_by_owner,
    mcb_free_paragraphs, mcb_used_paragraphs, mcb_enum_slot
)

# Write sentinel into VGA shadow buffer 0x8000:0x0000 and 0x8000:0xFFFE
mem.write16(0x8000, 0x0000, 0xCAFE)
mem.write16(0x8000, 0xFFFE, 0xBABE)

kmem_init()

# Record initial total free paragraphs (0x4FFF + 0x0F9F = 24478)
init_free = mcb_free_paragraphs()
mem.write16(0x2000, 0x0000, init_free)

# Allocate two blocks in Low Pool owned by PID 2 and PID 3
tag_a = "IDE_BUF"
tag_b = "LASM_WS"
seg1 = mcb_alloc(0x0100, 2, cpu.ds(), mem.addr(tag_a))
seg2 = mcb_alloc(0x0200, 3, cpu.ds(), mem.addr(tag_b))
mem.write16(0x2000, 0x0002, seg1)
mem.write16(0x2000, 0x0004, seg2)

# Allocate a large Low Pool block (0x4B00 paras), then request 0x0800 paras:
# Must bridge across 0x8000 VGA shadow buffer into High Pool (0x9001)!
seg_low_big = mcb_alloc(0x4B00, 2, 0, 0)
seg_high = mcb_alloc(0x0800, 4, 0, 0)
mem.write16(0x2000, 0x0006, seg_low_big)
mem.write16(0x2000, 0x0008, seg_high)

# Enumerate slot 0 into 0x2000:0x0100
mcb_enum_slot(0, cpu.ds(), 0)
mem.write16(0x2000, 0x000A, mcb_used_paragraphs())

# Reclaim all blocks owned by PID 2 (seg1 + seg_low_big = 2 blocks)
freed_pid2 = mcb_free_by_owner(2)
mem.write16(0x2000, 0x000C, freed_pid2)

# Free remaining blocks (PID 3 & PID 4) -> full coalescing back to init_free!
mcb_free(seg2)
mcb_free(seg_high)
final_free = mcb_free_paragraphs()
mem.write16(0x2000, 0x000E, final_free)

# Test free-list kernel heap alloc + free + coalesce in 0x0800:0x4400..0x7FFF
h1 = kheap_alloc(128)
h2 = kheap_alloc(256)
used_mid = kheap_used()
kheap_free_block(h1)
kheap_free_block(h2)
used_after = kheap_used()
mem.write16(0x2000, 0x0010, h1)
mem.write16(0x2000, 0x0012, used_mid)
mem.write16(0x2000, 0x0014, used_after)
"""
        asm_text = _compile_kernel_harness(tmp_path, harness)
        vm = X86SegVM(asm_text, cs=0x1000)
        vm.run(max_steps=400_000)

        # 1. KCB Magic & Version at 0x0800:0x0000
        assert vm.read16(0x0800, 0x0000) == 0x4C4B  # 'LK'
        assert vm.read16(0x0800, 0x0002) == 0x0500  # v5.0
        assert vm.read_cstr(0x0800, 0x0080) == "A:\\"

        # 2. Initial & Final MCB paragraph counts (zero memory leak!)
        init_free = vm.read16(0x2000, 0x0000)
        final_free = vm.read16(0x2000, 0x000E)
        assert init_free == (0x4FFF + 0x0F9F) == 24478
        assert final_free == init_free

        # 3. Exact payload segments & High-Pool bridging across 0x8000
        assert vm.read16(0x2000, 0x0002) == 0x3001
        assert vm.read16(0x2000, 0x0004) == 0x3102
        assert vm.read16(0x2000, 0x0006) == 0x3303
        assert vm.read16(0x2000, 0x0008) == 0x9001  # Routed into High Pool!

        # 4. VGA Shadow Buffer at 0x8000 must remain 100% untouched!
        assert vm.read16(0x8000, 0x0000) == 0xCAFE
        assert vm.read16(0x8000, 0xFFFE) == 0xBABE

        # 5. PID-based sweep freed both PID=2 allocations
        assert vm.read16(0x2000, 0x000C) == 2

        # 6. Coalesced chain heads carry 'Z' (0x5A) signature
        assert vm.read8(0x3000, 0) == 0x5A
        assert vm.read8(0x9000, 0) == 0x5A

        # 7. Free-list kernel heap allocated in 0x4400..0x7FFF and freed back to 0 bytes used
        assert 0x4400 <= vm.read16(0x2000, 0x0010) < 0x7FFF
        assert vm.read16(0x2000, 0x0012) >= 384
        assert vm.read16(0x2000, 0x0014) == 0

    def test_kenv_and_kipc_in_kdata_seg(self, tmp_path: Path):
        harness = """
import cpu
import mem
from kmemory import kmem_init
from kenv import kenv_init, kenv_set, kenv_get, kenv_unset
from kipc import kipc_init, kipc_send, kipc_recv, kipc_stat, kipc_pending

kmem_init()
kenv_init()
kipc_init()

out_buf = mem.buffer(64)
k1 = "PATH"
v1 = "A:\\\\BIN"
kenv_set(cpu.ds(), mem.addr(k1), cpu.ds(), mem.addr(v1))
got_len = kenv_get(cpu.ds(), mem.addr(k1), cpu.ds(), out_buf)
mem.write16(0x2000, 0x0020, got_len)
mem.copy_str(0x2000, 0x0040, cpu.ds(), out_buf, 32)

msg1 = "HELLO_IPC"
msg2 = "SECOND_MSG"
kipc_send(3, cpu.ds(), mem.addr(msg1))
kipc_send(3, cpu.ds(), mem.addr(msg2))
mem.write16(0x2000, 0x0022, kipc_pending(3))
kipc_recv(3, 0x2000, 0x0080)
mem.write16(0x2000, 0x0024, kipc_pending(3))
"""
        asm_text = _compile_kernel_harness(tmp_path, harness)
        vm = X86SegVM(asm_text, cs=0x1000)
        vm.run(max_steps=400_000)

        assert vm.read16(0x2000, 0x0020) == 6
        assert vm.read_cstr(0x2000, 0x0040) == "A:\\BIN"
        assert vm.read16(0x2000, 0x0022) == 2
        assert vm.read_cstr(0x2000, 0x0080) == "HELLO_IPC"
        assert vm.read16(0x2000, 0x0024) == 1

    def test_cpu_unsigned_intrinsics_preserve_carry_under_peephole(self, tmp_path: Path):
        harness = """
import cpu
import mem

# Test boundary values > 0x7FFF (0x9001 vs 0x3000) where signed comparisons invert!
mem.write16(0x2000, 0x0000, cpu.ult(0x3000, 0x9001))
mem.write16(0x2000, 0x0002, cpu.ult(0x9001, 0x3000))
mem.write16(0x2000, 0x0004, cpu.ugt(0x9001, 0x3000))
mem.write16(0x2000, 0x0006, cpu.ugt(0x3000, 0x9001))
mem.write16(0x2000, 0x0008, cpu.ule(0x9001, 0x9001))
mem.write16(0x2000, 0x000A, cpu.uge(0xFFFF, 0x8000))
"""
        asm_text = _compile_kernel_harness(tmp_path, harness)
        vm = X86SegVM(asm_text, cs=0x1000)
        vm.run(max_steps=50_000)
        assert vm.read16(0x2000, 0x0000) == 1
        assert vm.read16(0x2000, 0x0002) == 0
        assert vm.read16(0x2000, 0x0004) == 1
        assert vm.read16(0x2000, 0x0006) == 0
        assert vm.read16(0x2000, 0x0008) == 1
        assert vm.read16(0x2000, 0x000A) == 1


class TestExternalBareMetalTargets:
    def test_tiger_os_boot_and_kernel_compile(self, tmp_path: Path):
        s1_bin = tmp_path / "stage1.bin"
        s2_bin = tmp_path / "stage2.bin"
        k_bin = tmp_path / "tiger_kernel.bin"

        TensorLangCompiler().compile(
            str(REPO_ROOT / "tiger_os" / "bootloader" / "stage1.tns"),
            output_asm=str(tmp_path / "stage1.asm"),
            output_bin=str(s1_bin),
            is_kernel=True,
            use_spinner=False,
        )
        raw_s1 = s1_bin.read_bytes()
        assert len(raw_s1) == 512
        assert raw_s1[510:512] == b"\x55\xaa"

        TensorLangCompiler().compile(
            str(REPO_ROOT / "tiger_os" / "bootloader" / "stage2.tns"),
            output_asm=str(tmp_path / "stage2.asm"),
            output_bin=str(s2_bin),
            is_kernel=True,
            use_spinner=False,
        )
        assert s2_bin.stat().st_size > 0

        TensorLangCompiler().compile(
            str(REPO_ROOT / "tiger_os" / "kernel" / "kernel.tns"),
            output_asm=str(tmp_path / "tiger_kernel.asm"),
            output_bin=str(k_bin),
            is_kernel=True,
            use_spinner=False,
        )
        assert 0 < k_bin.stat().st_size < 65536

    @pytest.mark.parametrize(
        "rel_src,target",
        [
            ("examples_os/01_bios_hw_os/kernel.tns", "x86_16"),
            ("examples_os/02_custom_fs_os/kernel.tns", "x86_16"),
            ("examples_os/03_multitasking_syscall_os/kernel.tns", "x86_16"),
            ("examples_os/04_direct_vga_os/kernel.tns", "x86_16"),
            ("examples_os/05_custom_bootloader_os/boot.tns", "x86_16"),
            ("examples_os/05_custom_bootloader_os/kernel.tns", "x86_16"),
            ("examples_os/06_protected_mode_32bit_os/kernel.tns", "x86_32"),
        ],
    )
    def test_examples_os_01_to_06_compile(self, tmp_path: Path, rel_src: str, target: str):
        stem = rel_src.replace("/", "_")
        out_asm = tmp_path / f"{stem}.asm"
        out_bin = tmp_path / f"{stem}.bin"
        comp = TensorLangCompiler(target=target)
        comp.compile(
            str(REPO_ROOT / rel_src),
            output_asm=str(out_asm),
            output_bin=str(out_bin),
            is_kernel=True,
            use_spinner=False,
        )
        assert out_bin.is_file() and out_bin.stat().st_size > 0
        if rel_src.endswith("boot.tns"):
            raw = out_bin.read_bytes()
            assert len(raw) == 512
            assert raw[510:512] == b"\x55\xaa"
