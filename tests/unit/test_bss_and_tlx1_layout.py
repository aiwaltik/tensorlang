# tests/unit/test_bss_and_tlx1_layout.py
import os
import shutil
import struct
import tempfile
import textwrap

from tensorlang.backend.assembler import Assembler
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser.base_parser import Parser
from tests.unit.x86_asm_vm import X86SegVM


def _compile_source_to_asm(source: str, is_kernel: bool = False, opt_level: int = 1) -> str:
    code = textwrap.dedent(source).strip()
    parser = Parser()
    ast = parser.parse(code.splitlines())
    cg = CodeGenerator(opt_level=opt_level)
    cg.global_attributes_map = parser.global_attributes_map
    return "\n".join(cg.generate(ast, is_kernel=is_kernel))


def _assemble_to_bytes(asm_text: str) -> bytes:
    tmpdir = tempfile.mkdtemp(prefix="tl_bss_tlx1_")
    try:
        asm_path = os.path.join(tmpdir, "prog.asm")
        bin_path = os.path.join(tmpdir, "prog.bin")
        with open(asm_path, "w", encoding="utf-8") as f:
            f.write(asm_text)
        ok = Assembler.assemble(asm_path, bin_path, silent=True)
        assert ok and os.path.exists(bin_path), "NASM failed to assemble generated ASM"
        with open(bin_path, "rb") as f:
            return f.read()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


class TestBssAndTlx1Layout:
    def test_program_tlx1_header_and_zero_disk_bss_size(self):
        asm_text = _compile_source_to_asm('print("Hello")', is_kernel=False, opt_level=1)
        bin_bytes = _assemble_to_bytes(asm_text)

        assert len(bin_bytes) >= 16
        assert bin_bytes[0:2] == b"\xeb\x0e"
        assert bin_bytes[2:6] == b"TLX1"

        bss_start, bss_end, min_stack, flags, ver = struct.unpack_from("<HHHHH", bin_bytes, 6)
        assert bss_start == len(bin_bytes)
        assert bss_end > bss_start
        assert (min_stack, flags, ver) == (0x1000, 0x0000, 0x0500)
        assert len(bin_bytes) < 700

        # Also verify LamaOS hello.tns (with 4KB str_buffer + irq globals) sheds ~4KB of disk zeros
        tmpdir = tempfile.mkdtemp(prefix="tl_hello_bin_")
        try:
            hello_asm = os.path.join(tmpdir, "hello.asm")
            hello_bin = os.path.join(tmpdir, "hello.bin")
            TensorLangCompiler(opt_level=1).compile(
                "lama_os/programs/hello/hello.tns",
                output_asm=hello_asm,
                output_bin=hello_bin,
                is_kernel=False,
                use_spinner=False,
            )
            with open(hello_bin, "rb") as f:
                h_bytes = f.read()
            assert h_bytes[0:2] == b"\xeb\x0e"
            assert h_bytes[2:6] == b"TLX1"
            h_bss_start, h_bss_end = struct.unpack_from("<HH", h_bytes, 6)
            assert h_bss_start == len(h_bytes)
            assert h_bss_end - h_bss_start >= 4096
            assert len(h_bytes) < 2048
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_x86segvm_bss_auto_zeroing_and_stdout(self):
        src = """
        def compute(n):
            msg = f"Val={n}"
            return msg

        print("Hello")
        print(compute(42))
        """
        asm_text = _compile_source_to_asm(src, is_kernel=False, opt_level=1)
        bin_bytes = _assemble_to_bytes(asm_text)
        bss_start, bss_end = struct.unpack_from("<HH", bin_bytes, 6)
        assert bss_start == len(bin_bytes)
        assert bss_end - bss_start >= 4096

        vm = X86SegVM(asm_text, cs=0x3000)
        hdr = vm.parse_tlx_header(0x3000)
        assert hdr is not None
        assert hdr["jmp_opcode"] == 0xEB and hdr["jmp_disp"] == 0x0E
        v_bss_start = vm.symbols["_bss_start"]
        v_bss_end = vm.symbols["_bss_end"]
        assert v_bss_end > v_bss_start

        # Dirty entire .bss region in RAM before execution to prove startup auto-zeroing works
        vm.write_bytes(0x3000, v_bss_start, bytes([0xAA]) * (v_bss_end - v_bss_start))
        out = vm.run()
        assert out == "Hello\nVal=42\n"
        # Tail of str_buffer in .bss must have been zeroed by the header rep stosb loop
        assert vm.read_bytes(0x3000, v_bss_end - 16, 16) == b"\x00" * 16

        # Also verify kernel_header.asm zeroes .bss in RAM
        k_asm = _compile_source_to_asm('msg = "KernelOK"\nprint(msg)', is_kernel=True, opt_level=1)
        kvm = X86SegVM(k_asm, cs=0x1000)
        kb_start, kb_end = kvm.symbols["_bss_start"], kvm.symbols["_bss_end"]
        kvm.write_bytes(0x1000, kb_start, bytes([0xFF]) * (kb_end - kb_start))
        assert kvm.run() == "KernelOK\n"
        assert kvm.read8(0x1000, kb_end - 1) == 0

    def test_bootloader_org_7c00_assembles_to_exact_512_bytes(self):
        boot_src = """
        import cpu
        cpu.org(0x7C00)
        cpu.cli()
        print("Boot")
        cpu.pad_to(510, 0)
        cpu.db16(0xAA55)
        """
        boot_asm = _compile_source_to_asm(boot_src, is_kernel=False, opt_level=1)
        assert "section .bss" not in boot_asm
        boot_bin = _assemble_to_bytes(boot_asm)
        assert len(boot_bin) == 512
        assert boot_bin[-2:] == b"\x55\xaa"

        # Also verify real stage1.tns bootloader compiles and assembles to 512 bytes
        tmpdir = tempfile.mkdtemp(prefix="tl_stage1_")
        try:
            s1_asm = os.path.join(tmpdir, "stage1.asm")
            s1_bin = os.path.join(tmpdir, "stage1.bin")
            TensorLangCompiler(opt_level=1).compile(
                "tiger_os/bootloader/stage1.tns",
                output_asm=s1_asm,
                output_bin=s1_bin,
                is_kernel=True,
                use_spinner=False,
            )
            with open(s1_bin, "rb") as f:
                s1_bytes = f.read()
            assert len(s1_bytes) == 512
            assert s1_bytes[-2:] == b"\x55\xaa"
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_unsigned_u16_comparisons_division_and_shifts(self):
        src = """
        x: u16 = 0x9000
        if x > 100:
            print("gt_true")
        else:
            print("gt_false")
        if x < 100:
            print("lt_true")
        else:
            print("lt_false")
        half: u16 = x // 2
        shifted: u16 = x >> 4
        print(f"{x} {half} {shifted}")
        """
        asm_text = _compile_source_to_asm(src, is_kernel=False, opt_level=1)
        # Must emit unsigned branch/div/shift mnemonics (jbe/ja/jae/jb, div, shr), not signed jle/jg/idiv
        assert any(op in asm_text for op in ("    jbe ", "    ja "))
        assert "    jle " not in asm_text
        assert "    jg " not in asm_text
        assert "    div bx" in asm_text
        assert "    idiv bx" not in asm_text

        out = X86SegVM(asm_text, cs=0x2000).run()
        assert out == "gt_true\nlt_false\n36864 18432 2304\n"

    def test_unused_global_str_pruning_recursive_locals_and_8kb_obj_pool(self):
        src = """
        UNUSED_DEAD_GLOBAL_STR = "THIS_DEAD_CONSTANT_MUST_BE_PRUNED_999"

        class Node:
            def __init__(self, v):
                self.v = v

        def walk(n):
            tag = f"L{n}"
            items = [n, n * 10]
            if n <= 1:
                return f"{tag}:{items[1]}"
            sub = walk(n - 1)
            return f"{tag}({items[0]},{items[1]})->{sub}"

        first = Node(111)
        i = 0
        last = first
        while i < 55:
            last = Node(i)
            i = i + 1

        print(first.v, last.v)
        print(walk(3))
        """
        asm_text = _compile_source_to_asm(src, is_kernel=False, opt_level=1)
        # Unused string literal (84, 72, 73, 83, 95, 68, 69, 65, 68...) must not be emitted
        assert "84, 72, 73, 83, 95, 68, 69, 65, 68" not in asm_text
        assert "obj_pool resb 8192" in asm_text

        bin_bytes = _assemble_to_bytes(asm_text)
        # Even with 8KB obj_pool + 4KB str_buffer + arrays, disk binary has 0 .bss bytes!
        assert len(bin_bytes) < 2500

        out = X86SegVM(asm_text, cs=0x2500).run()
        assert out == "111 54\nL3(3,30)->L2(2,20)->L1:10\n"
