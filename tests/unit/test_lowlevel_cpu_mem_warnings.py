# tests/unit/test_lowlevel_cpu_mem_warnings.py
import os
import shutil
import tempfile
import unittest

from tensorlang.backend import Assembler
from tensorlang.codegen import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser import Parser
from tests.unit.x86_asm_vm import X86AsmVM


class TestLowLevelCpuMemAndWarnings(unittest.TestCase):
    def setUp(self):
        self.parser = Parser()
        self.tmpdir = tempfile.mkdtemp(prefix="tl_lowlevel_test_")
        self.has_nasm = shutil.which("nasm") is not None

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _compile_lines(self, lines: list[str], opt_level: int = 1):
        prog = self.parser.parse(lines)
        cg = CodeGenerator(opt_level=opt_level)
        asm_lines = cg.generate(prog, is_kernel=False)
        return cg, "\n".join(asm_lines)

    def test_short_port_shift_and_ss_encodings_at_o1(self):
        lines = [
            "import cpu",
            "cpu.org(0x7C00)",
            "cpu.set_ds(0)",
            "cpu.set_es(0)",
            "cpu.set_ss(0, 0x6800)",
            "cpu.outb(0x43, 0xA6)",
            "k = cpu.inb(0x60)",
            "x = cpu.shr(k, 1)",
            "y = cpu.shl(x, 4)",
            "z = cpu.sar(-32, 3)",
            "cpu.pad_to(510, 0)",
            "cpu.db16(0xAA55)",
        ]
        _, asm = self._compile_lines(lines, opt_level=1)
        self.assertIn("mov sp, 0x6800", asm)
        self.assertIn("out 0x43, al", asm)
        self.assertIn("in al, 0x60", asm)
        self.assertIn("shr ax, 1", asm)
        self.assertIn("shl ax, 4", asm)
        self.assertIn("sar ax, 3", asm)
        self.assertEqual(asm.count("xor ax, ax"), 2)  # 1x for DS/ES/SS init + 1x for cpu.inb

        if self.has_nasm:
            asm_path = os.path.join(self.tmpdir, "short.asm")
            bin_path = os.path.join(self.tmpdir, "short.bin")
            with open(asm_path, "w", encoding="utf-8") as f:
                f.write(asm + "\n")
            self.assertTrue(Assembler.assemble(asm_path, bin_path, silent=True))
            self.assertEqual(os.path.getsize(bin_path), 512)

    def test_fs_gs_and_ram_vars_and_copy16_compile_and_assemble(self):
        lines = [
            "import cpu",
            "import mem",
            "cpu.org(0x7C00)",
            "cpu.ram_vars(0x6800)",
            "cpu.set_fs(0x2000)",
            "cpu.set_gs(0x1000)",
            "fseg = cpu.fs()",
            "gseg = cpu.gs()",
            "mem.fs_write8(10, 42)",
            "v8 = mem.fs_read8(10)",
            "mem.gs_write16(20, 0x1234)",
            "v16 = mem.gs_read16(20)",
            "sq = cpu.imul8(-16)",
            "hi_sq = cpu.imul8_hi(-64)",
            "mem.copy16(0xA000, 0, 0x1000, 0, 32000)",
            "cpu.pad_to(510, 0)",
            "cpu.db16(0xAA55)",
        ]
        _, asm = self._compile_lines(lines, opt_level=1)
        for tok in (
            "mov fs, ax",
            "mov gs, ax",
            "mov ax, fs",
            "mov ax, gs",
            "mov byte [fs:10], 42",
            "mov al, [fs:10]",
            "mov word [gs:20], 4660",
            "mov ax, [gs:20]",
            "imul al",
            "sar ax, 8",
            "rep movsw",
            "var_0 equ 0x6800",
        ):
            self.assertIn(tok, asm)
        self.assertNotIn("var_0 dw 0", asm)
        self.assertNotIn("sys_mem_copy_proc", asm)

        if self.has_nasm:
            asm_path = os.path.join(self.tmpdir, "fs_gs.asm")
            bin_path = os.path.join(self.tmpdir, "fs_gs.bin")
            with open(asm_path, "w", encoding="utf-8") as f:
                f.write(asm + "\n")
            self.assertTrue(Assembler.assemble(asm_path, bin_path, silent=True))
            self.assertEqual(os.path.getsize(bin_path), 512)

    def test_sar_imul8_copy16_ram_vars_execute_correctly_in_vm(self):
        lines = [
            "import cpu",
            "import mem",
            "a = cpu.sar(-32, 3)",
            "b = cpu.imul8(-12, 10)",
            "c = cpu.imul8_hi(-64)",
            "mem.write16(0x2000, 0x0010, 0xCAFE)",
            "mem.write16(0x2000, 0x0012, 0xBABE)",
            "mem.copy16(0x3000, 0x0020, 0x2000, 0x0010, 2)",
            "d = mem.read16(0x3000, 0x0020)",
            "e = mem.read16(0x3000, 0x0022)",
            "print(a)",
            "print(b)",
            "print(c)",
            "print(d)",
            "print(e)",
        ]
        _, asm = self._compile_lines(lines, opt_level=1)
        vm = X86AsmVM(asm)
        vm.run(max_steps=50000)
        out = "".join(vm.stdout)
        self.assertIn("-4\n", out)
        self.assertIn("-120\n", out)
        self.assertIn("16\n", out)
        self.assertIn("-13570\n", out)  # 0xCAFE signed
        self.assertIn("-17730\n", out)  # 0xBABE signed

    def test_ram_vars_executes_at_equ_addresses_in_vm(self):
        lines = [
            "import cpu",
            "import mem",
            "cpu.org(0x7C00)",
            "cpu.ram_vars(0x6800)",
            "cpu.set_ds(0)",
            "x = 123",
            "y = x + 77",
            "mem.write16(0, 0x6900, x)",
            "mem.write16(0, 0x6902, y)",
        ]
        _, asm = self._compile_lines(lines, opt_level=1)
        self.assertIn("var_0 equ 0x6800", asm)
        self.assertIn("var_1 equ 0x6802", asm)
        vm = X86AsmVM(asm, cs=0, ds=0, es=0, ss=0, org=0x7C00)
        vm.run(max_steps=20000)
        self.assertEqual(vm.read16(0, 0x6800), 123)
        self.assertEqual(vm.read16(0, 0x6802), 200)
        self.assertEqual(vm.read16(0, 0x6900), 123)
        self.assertEqual(vm.read16(0, 0x6902), 200)

    def test_compiler_warnings_detect_16bit_hazards(self):
        lines = [
            "import cpu",
            "import mem",
            "i = 0",
            "while i < 50000:",
            "    i = i + 1",
            "while i < 70000:",
            "    i = i + 1",
            "cpu.outb(0x3C9, 300)",
            "cpu.outb(70000, 1)",
            "mem.write8(0xB800, 0, -5)",
            "cpu.set_ds(0x2000)",
            "bad_read = i + 1",
        ]
        cg, _ = self._compile_lines(lines, opt_level=1)
        cats = {w["category"] for w in cg.warnings}
        self.assertIn("signed_cmp_wrap", cats)
        self.assertIn("int16_overflow", cats)
        self.assertIn("byte_truncation", cats)
        self.assertIn("port_range", cats)
        self.assertIn("ds_segment_hazard", cats)

    def test_u16_suppresses_signed_cmp_wrap_warning(self):
        lines = [
            "i: u16 = 0",
            "while i < 50000:",
            "    i = i + 1",
        ]
        cg, _ = self._compile_lines(lines, opt_level=1)
        cats = {w["category"] for w in cg.warnings}
        self.assertNotIn("signed_cmp_wrap", cats)

    def test_boot_sector_tight_budget_warning_via_compiler(self):
        src_path = os.path.join(self.tmpdir, "tight.tns")
        asm_path = os.path.join(self.tmpdir, "tight.asm")
        bin_path = os.path.join(self.tmpdir, "tight.bin")
        # Generate enough statements to sit within 16 bytes of 510
        body = ["import cpu", "cpu.org(0x7C00)"]
        body.extend(["cpu.outb(0x80, 1)"] * 100)  # 100 * 5 B = 500 B + 2 B jmp $ = 502 B (8 B free <= 16)
        body.extend(["cpu.pad_to(510, 0)", "cpu.db16(0xAA55)"])
        with open(src_path, "w", encoding="utf-8") as f:
            f.write("\n".join(body) + "\n")
        if self.has_nasm:
            import io
            import contextlib
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                TensorLangCompiler(opt_level=1).compile(
                    src_path, output_asm=asm_path, output_bin=bin_path, use_spinner=False
                )
            self.assertIn("nearly full", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
