# tests/unit/test_level0_cpu_mem_irq.py
import os
import shutil
import tempfile
import unittest

from tensorlang.backend import Assembler
from tensorlang.codegen import CodeGenerator
from tensorlang.frontend.parser import Parser


class TestLevel0CpuMemIrq(unittest.TestCase):
    def setUp(self):
        self.parser = Parser()
        self.tmpdir = tempfile.mkdtemp(prefix="tl_lvl0_test_")
        self.has_nasm = shutil.which("nasm") is not None

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _compile_and_assemble(self, lines: list[str], tag: str) -> str:
        asm_unopt = ""
        for opt in (0, 1):
            prog = self.parser.parse(lines)
            cg = CodeGenerator(opt_level=opt)
            asm_text = "\n".join(cg.generate(prog, is_kernel=False))
            if opt == 0:
                asm_unopt = asm_text
            if self.has_nasm:
                asm_path = os.path.join(self.tmpdir, f"{tag}_o{opt}.asm")
                bin_path = os.path.join(self.tmpdir, f"{tag}_o{opt}.bin")
                with open(asm_path, "w", encoding="utf-8") as f:
                    f.write(asm_text + "\n")
                self.assertTrue(Assembler.assemble(asm_path, bin_path, silent=True), f"NASM failed on {tag}_o{opt}")
                self.assertGreater(os.path.getsize(bin_path), 0)
        return asm_unopt

    def test_cpu_intrinsics_compile_and_assemble(self):
        lines = [
            "import cpu", "def target_fn():", "    cpu.nop()",
            "b = cpu.inb(0x60)", "cpu.outb(0x20, 0x20)", "w = cpu.inw(0x1F0)", "cpu.outw(0x1F0, w)",
            "cpu.out32(0xCF8, 0x0000, 0x8000)", "d_lo = cpu.in32_lo(0xCFC)", "d_hi = cpu.in32_hi()",
            "cpu.io_wait()", "cpu.cli()", "cpu.sti()", "cpu.hlt()", "cpu.nop()", "cpu.pause()",
            "fl = cpu.irq_save()", "cpu.irq_restore(fl)",
            "r_cs = cpu.cs()", "r_ds = cpu.ds()", "r_es = cpu.es()",
            "r_ss = cpu.ss()", "r_sp = cpu.sp()", "r_bp = cpu.bp()", "r_fl = cpu.flags()",
            "cpu.set_ds(r_ds)", "cpu.set_es(r_es)",
            "pk = cpu.hl(0x12, 0x34)", "v_lo = cpu.lo(pk)", "v_hi = cpu.hi(pk)", "sw = cpu.bswap16(pk)",
            "sr = cpu.shr(pk, 4)", "sl = cpu.shl(pk, 4)", "q = cpu.udiv(1000, 10)", "rm = cpu.umod(1005, 10)",
            "c1 = cpu.ult(10, 20)", "c2 = cpu.ugt(20, 10)", "c3 = cpu.ule(10, 10)", "c4 = cpu.uge(20, 20)",
            "fc = cpu.far_call(r_cs, 0x0100, 1, 2)",
            "sp_new = cpu.init_iret_frame(r_cs, 0xFFFE, 0x0100, 0x0202)",
            "cpu.switch_task(r_ss, sp_new)", "fn_ptr = cpu.func_addr(target_fn)",
            "cpu.lgdt(0x17, 0x0800, 0)", "cpu.lidt(0x3FF, 0x0000, 0)",
            "c0 = cpu.cr0_read()", "cpu.cr0_write(c0)",
        ]
        asm = self._compile_and_assemble(lines, "level0_cpu")
        for tok in ("in al, dx", "out dx, al", "in ax, dx", "out dx, ax", "call sys_out32_proc",
                    "call sys_in32_proc", "cli", "sti", "hlt", "nop", "pause", "xchg al, ah",
                    "div bx", "call sys_far_call_proc", "call sys_init_iret_frame_proc",
                    "call sys_switch_task_proc", "lgdt [cs:sys_gdtr_buf]", "lidt [cs:sys_idtr_buf]",
                    "mov eax, cr0", "mov cr0, eax"):
            self.assertIn(tok, asm)

    def test_custom_boot_sector_512_bytes(self):
        lines = [
            "import cpu", "import irq", "cpu.org(0x7C00)", "cpu.cli()",
            "cpu.set_ds(0)", "cpu.set_es(0)", "cpu.set_ss(0, 0x7C00)", "cpu.sti()",
            "irq.int86(0x13, 0, 0, 0, 0)",
            "irq.int86x(0x13, 0x0210, 0, 2, 0, 0x2000, 0)",
            "cpu.far_jmp(0x2000, 0x0000)",
            "cpu.pad_to(510, 0)", "cpu.db16(0xAA55)",
        ]
        asm = self._compile_and_assemble(lines, "boot512")
        self.assertIn("[ORG 0x7c00]", asm)
        self.assertIn("jmp 0x2000:0x0", asm)
        if self.has_nasm:
            bin_path = os.path.join(self.tmpdir, "boot512_o1.bin")
            with open(bin_path, "rb") as f:
                data = f.read()
            self.assertEqual(len(data), 512)
            self.assertEqual(data[-2:], b"\x55\xaa")

    def test_mem_intrinsics_compile_and_assemble(self):
        lines = [
            "import mem", "anchor = 1234", "ptr = mem.addr(anchor)",
            "mem.write8(0x2000, 0x0100, 0x41)", "v8 = mem.read8(0x2000, 0x0100)",
            "mem.write16(0x2000, 0x0102, 0x1234)", "v16 = mem.read16(0x2000, 0x0102)",
            "old8 = mem.xchg8(0x2000, 0x0100, 0x42)", "old16 = mem.xchg16(0x2000, 0x0102, 0x5678)",
            "mem.copy(0x2000, 0x0200, 0x2000, 0x0100, 16)", "mem.fill(0x2000, 0x0300, 0, 16)",
            "mem.fill16(0xB800, 0x0000, 0x0720, 80)",
            "eq = mem.compare(0x2000, 0x0100, 0x2000, 0x0200, 16)",
            "pos = mem.find8(0x2000, 0x0100, 0x42, 16)",
            'n_written = mem.write_str(0x2000, 0x0400, "LAMA")',
            "s_read = mem.read_str(0x2000, 0x0400, 16)",
            "def get_str_ptr(s):",
            "    return mem.addr(s)",
            'p_str = get_str_ptr("HELLO")',
        ]
        asm = self._compile_and_assemble(lines, "level0_mem")
        for tok in ("mov al, [es:bx]", "mov [es:bx], al", "mov ax, [es:bx]", "mov [es:bx], ax",
                    "xchg al, [es:bx]", "xchg ax, [es:bx]", "call sys_mem_copy_proc", "call sys_mem_fill_proc",
                    "rep stosw", "call sys_mem_compare_proc", "call sys_mem_find8_proc",
                    "call sys_mem_write_str_proc", "call sys_mem_read_str_proc"):
            self.assertIn(tok, asm)
        fn_block = asm.split("user_func_get_str_ptr:")[1].split("user_func_get_str_ptr_exit:")[0]
        self.assertIn("mov ax, [var_", fn_block)

    def test_irq_intrinsics_and_handler_decorator(self):
        lines = [
            "import irq",
            "@irq.handler(0x80)",
            "def syscall_isr(a, b, c, d):",
            "    cs_v = irq.caller_cs()", "    ds_v = irq.caller_ds()", "    es_v = irq.caller_es()",
            "    ss_v = irq.caller_ss()", "    sp_v = irq.caller_sp()",
            "    irq.set_return_regs(a + 1, b, c, d)",
            "    irq.set_return_stack(ss_v, sp_v)",
            "    irq.eoi(0)",
            "def custom_isr():", "    irq.eoi(8)",
            "irq.install(0x81, custom_isr)",
            "off = irq.get_vector_off(0x80)", "seg = irq.get_vector_seg(0x80)",
            "irq.set_vector(0x82, seg, off)",
            "r0 = irq.int86(0x10, 0x0E41, 0x0007, 0, 0)",
            "r1 = irq.int86x(0x13, 0x0201, 0x0200, 1, 0, 0x2000, 0x0200)",
            "o_ax = irq.ax()", "o_bx = irq.bx()", "o_cx = irq.cx()", "o_dx = irq.dx()",
            "o_si = irq.si()", "o_di = irq.di()", "o_es = irq.es()",
            "o_fl = irq.flags()", "o_cf = irq.cf()", "o_zf = irq.zf()",
        ]
        asm = self._compile_and_assemble(lines, "level0_irq")
        for tok in ("isr_stub_syscall_isr:", "isr_stub_custom_isr:", "iret",
                    "mov word [es:512], isr_stub_syscall_isr", "call sys_int86_proc",
                    "call sys_int86x_proc", "out 0x20, al", "out 0xA0, al"):
            self.assertIn(tok, asm)


if __name__ == "__main__":
    unittest.main()
