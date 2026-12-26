# tests/integration/test_stdlib_and_example_oses.py
import os
import shutil
import tempfile
import unittest

from tensorlang.backend import Assembler
from tensorlang.codegen import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser import Parser
from tensorlang.frontend.preprocessor import ImportResolver
from tensorlang.frontend.tnsx import TNSXTranspiler

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
STDLIB_DIR = os.path.join(ROOT_DIR, "tensorlang", "stdlib")
EXAMPLES_OS_DIR = os.path.join(ROOT_DIR, "examples_os")
EXAMPLE_OS_NAMES = (
    "01_bios_hw_os",
    "02_custom_fs_os",
    "03_multitasking_syscall_os",
    "04_direct_vga_os",
    "05_custom_bootloader_os",
)

STDLIB_MODULE_CASES = [
    ("bios_pkg", ["import bios", "bios.set_mode(3)", "kb = bios.base_memory_kb()"], "bios"),
    ("bios_submodules", [
        "from bios import video, kbd, disk, system",
        "video.clear_screen(0x07)", "r = kbd.key_ready()", "st = disk.disk_status(0)", "t = system.get_rtc_ticks()",
    ], "bios_video"),
    ("serial_mod", ["import serial", "serial.init(1)", 'serial.log_line("ok")'], "serial_init"),
    ("cmos_mod", ["import cmos", "s = cmos.seconds()", "y = cmos.year()"], "cmos_seconds"),
    ("speaker_mod", ["import speaker", "speaker.beep(440, 10)", "speaker.tone_off()"], "speaker_beep"),
    ("pci_mod", ["import pci", "v = pci.vendor_id(0, 0, 0)", "e = pci.device_exists(0, 0, 0)"], "pci_vendor_id"),
    ("pic_mod", ["import pic", "m = pic.get_mask_master()", "pic.eoi(0)"], "pic_eoi"),
    ("pit_mod", ["import pit", "c = pit.read_counter()", "pit.reset_default()"], "pit_read_counter"),
    ("sync_mod", ["import sync", "sync.spin_init(0x2000, 0x0100)", "sync.spin_unlock(0x2000, 0x0100)"], "sync_spin_init"),
    ("alloc_mod", ["import alloc", "alloc.bump_init(0x2000, 0x0200, 0x0300, 0x0800)", "p = alloc.bump_alloc(0x2000, 0x0200, 32)"], "alloc_bump_init"),
    ("vram_mod", ["import vram", "vram.text_clear(0x07)", "vram.text_putc(0, 0, 65, 0x0F)"], "vram_text_clear"),
]


class TestStdlibAndExampleOses(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="tl_stdlib_os_test_")
        self.has_nasm = shutil.which("nasm") is not None

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _resolve_and_compile(self, lines, tag: str, is_kernel: bool = True) -> str:
        parser = Parser()
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        ast = parser.parse(lines, validate=False)
        resolved_ast, parsed_files = resolver.resolve(ast, self.tmpdir)
        norm_stdlib = os.path.normcase(STDLIB_DIR)
        self.assertTrue(
            any(os.path.normcase(os.path.abspath(p)).startswith(norm_stdlib) for p in parsed_files),
            f"Expected {tag} to resolve modules from {STDLIB_DIR}, got: {parsed_files}",
        )
        cg = CodeGenerator(opt_level=1)
        cg.global_attributes_map = parser.global_attributes_map
        asm_text = "\n".join(cg.generate(resolved_ast, is_kernel=is_kernel))
        if self.has_nasm:
            asm_path = os.path.join(self.tmpdir, f"{tag}.asm")
            bin_path = os.path.join(self.tmpdir, f"{tag}.bin")
            with open(asm_path, "w", encoding="utf-8") as f:
                f.write(asm_text + "\n")
            self.assertTrue(Assembler.assemble(asm_path, bin_path, silent=True), f"NASM failed for {tag}")
            size = os.path.getsize(bin_path)
            self.assertGreater(size, 0)
            self.assertLess(size, 65536)
        return asm_text

    def test_individual_stdlib_modules_resolve_compile_and_assemble(self):
        for tag, lines, expected_sym in STDLIB_MODULE_CASES:
            with self.subTest(module=tag):
                asm_text = self._resolve_and_compile(lines, tag)
                self.assertIn(expected_sym, asm_text)

    def test_combined_all_stdlib_imports_compile_and_assemble(self):
        lines = [
            "import bios", "from bios import video, kbd, disk, system",
            "import serial", "import cmos", "import speaker", "import pci",
            "import pic", "import pit", "import sync", "import alloc", "import vram",
            "video.set_mode(3)", "serial.init(1)", "yr = cmos.year()",
            "vid = pci.vendor_id(0, 0, 0)", "cnt = pit.read_counter()",
            "pic.eoi(0)", "speaker.tone_off()", "sync.spin_init(0x2000, 0x0100)",
            "alloc.bump_init(0x2000, 0x0200, 0x0300, 0x1000)",
            "vram.text_clear(0x07)", "ticks = system.get_rtc_ticks()",
        ]
        asm_text = self._resolve_and_compile(lines, "all_stdlib_combined")
        self.assertIn("bios_video_set_mode", asm_text)
        self.assertIn("vram_text_clear", asm_text)

    def test_example_oses_compile_under_64kb(self):
        if not os.path.isdir(EXAMPLES_OS_DIR):
            self.skipTest("examples_os directory not present")
        for os_name in EXAMPLE_OS_NAMES:
            kernel_path = os.path.join(EXAMPLES_OS_DIR, os_name, "kernel.tns")
            if not os.path.isfile(kernel_path):
                continue
            with self.subTest(example_os=os_name):
                compiler = TensorLangCompiler(opt_level=1)
                asm_out = os.path.join(self.tmpdir, f"{os_name}.asm")
                bin_out = os.path.join(self.tmpdir, f"{os_name}.bin") if self.has_nasm else False
                compiler.compile(kernel_path, output_asm=asm_out, output_bin=bin_out, is_kernel=True, use_spinner=False)
                self.assertTrue(os.path.isfile(asm_out))
                self.assertGreater(os.path.getsize(asm_out), 0)
                if self.has_nasm:
                    bin_size = os.path.getsize(bin_out)
                    self.assertGreater(bin_size, 0)
                    self.assertLess(bin_size, 65536, f"{os_name} binary exceeded 64 KB ({bin_size} bytes)")
        boot_path = os.path.join(EXAMPLES_OS_DIR, "05_custom_bootloader_os", "boot.tns")
        if os.path.isfile(boot_path):
            compiler = TensorLangCompiler(opt_level=1)
            asm_out = os.path.join(self.tmpdir, "05_boot.asm")
            bin_out = os.path.join(self.tmpdir, "05_boot.bin") if self.has_nasm else False
            compiler.compile(boot_path, output_asm=asm_out, output_bin=bin_out, is_kernel=True, use_spinner=False)
            if self.has_nasm:
                with open(bin_out, "rb") as f:
                    bdata = f.read()
                self.assertEqual(len(bdata), 512)
                self.assertEqual(bdata[-2:], b"\x55\xaa")

    def test_tiger_bootloader_clear_screen_and_prints_512b(self):
        lines = [
            "import cpu",
            "import bios",
            "cpu.org(0x7C00)",
            "bios.clear_screen()",
            'bios.prints("[LOG]: Tiger Operation System Bootloader Start", 14)',
            "cpu.pad_to(510, 0)",
            "cpu.db16(0xAA55)",
        ]
        asm_text = self._resolve_and_compile(lines, "tiger_boot", is_kernel=True)
        self.assertIn("mov ah, 9", asm_text)
        self.assertIn("mov ah, 14", asm_text)
        if self.has_nasm:
            bin_path = os.path.join(self.tmpdir, "tiger_boot.bin")
            with open(bin_path, "rb") as f:
                bdata = f.read()
            self.assertEqual(len(bdata), 512)
            self.assertEqual(bdata[-2:], b"\x55\xaa")

    def test_bootloader_with_log_function_concat_and_fstring_fits_in_512_bytes(self):
        boot_src = (
            "import cpu\n"
            "import bios\n\n"
            "def log(msg):\n"
            "    bios.println(f\"[LOG]: \"+msg, 15)\n\n"
            "cpu.org(0x7C00)\n\n"
            "bios.clear_screen()\n"
            "log(\"Bootloader Start\")\n\n"
            "cpu.pad_to(510, 0)\n"
            "cpu.db16(0xAA55)\n"
        )
        src_path = os.path.join(self.tmpdir, "tiger_boot_log.tns")
        asm_path = os.path.join(self.tmpdir, "tiger_boot_log.asm")
        with open(src_path, "w", encoding="utf-8") as f:
            f.write(boot_src)
        compiler = TensorLangCompiler()
        compiler.compile(src_path, asm_path)
        with open(asm_path, "r", encoding="utf-8") as f:
            asm_text = f.read()
        self.assertIn("str_buffer equ 0x0600", asm_text)
        self.assertNotIn("str_buffer times 4096 db 0", asm_text)
        if shutil.which("nasm") or os.path.exists(compiler.nasm_path):
            bin_path = os.path.join(self.tmpdir, "tiger_boot_log.bin")
            with open(bin_path, "rb") as f:
                bdata = f.read()
            self.assertEqual(len(bdata), 512)
            self.assertEqual(bdata[-2:], b"\x55\xaa")

    def test_bootloader_with_four_colored_loggers_fits_in_512_bytes(self):
        boot_src = (
            "import cpu\n"
            "import bios\n\n"
            "def info(msg):\n"
            "    bios.prints(\"[INFO]: \", 15)\n"
            "    bios.println(msg, 15)\n\n"
            "def success(msg):\n"
            "    bios.prints(\"[SUCCESS]: \", 0x0A)\n"
            "    bios.println(msg, 0x0A)\n\n"
            "def warning(msg):\n"
            "    bios.prints(\"[WARNING]: \", 0x0E)\n"
            "    bios.println(msg, 0x0E)\n\n"
            "def error(msg):\n"
            "    bios.prints(\"[ERROR]: \", 0x0C)\n"
            "    bios.println(msg, 0x0C)\n\n"
            "cpu.org(0x7C00)\n\n"
            "bios.clear_screen()\n"
            "info(\"Start\")\n"
            "success(\"Win\")\n"
            "warning(\"Warning\")\n"
            "error(\"Error\")\n\n"
            "cpu.pad_to(510, 0)\n"
            "cpu.db16(0xAA55)\n"
        )
        src_path = os.path.join(self.tmpdir, "tiger_boot_4logs.tns")
        asm_path = os.path.join(self.tmpdir, "tiger_boot_4logs.asm")
        with open(src_path, "w", encoding="utf-8") as f:
            f.write(boot_src)
        compiler = TensorLangCompiler()
        compiler.compile(src_path, asm_path)
        if shutil.which("nasm") or os.path.exists(compiler.nasm_path):
            bin_path = os.path.join(self.tmpdir, "tiger_boot_4logs.bin")
            with open(bin_path, "rb") as f:
                bdata = f.read()
            self.assertEqual(len(bdata), 512)
            self.assertEqual(bdata[-2:], b"\x55\xaa")

    def test_two_stage_bootloader_with_read_sectors_and_set_sp(self):
        stage1_src = (
            "import cpu\n"
            "import bios\n\n"
            "cpu.org(0x7C00)\n"
            "cpu.cli()\n"
            "cpu.set_ds(0)\n"
            "cpu.set_es(0)\n"
            "cpu.set_ss(0)\n"
            "cpu.set_sp(0x7C00)\n"
            "cpu.sti()\n\n"
            "bios.clear_screen()\n"
            "bios.println(\"[STAGE 1]: Loading Stage 2...\", 15)\n"
            "bios.reset_disk(0)\n"
            "bios.read_sectors(0, 0, 0, 2, 4, 0x0000, 0x7E00)\n"
            "cpu.far_jmp(0x0000, 0x7E00)\n\n"
            "cpu.pad_to(510, 0)\n"
            "cpu.db16(0xAA55)\n"
        )
        stage2_src = (
            "import cpu\n"
            "import bios\n\n"
            "def info(msg):\n"
            "    bios.prints(\"[INFO]: \", 15)\n"
            "    bios.println(msg, 15)\n\n"
            "cpu.org(0x7E00)\n"
            "info(\"Stage 2 started at 0x7E00\")\n"
            "bios.read_sectors(0, 0, 0, 6, 10, 0x1000, 0x0000)\n"
            "cpu.set_ds(0x1000)\n"
            "cpu.set_es(0x1000)\n"
            "cpu.far_jmp(0x1000, 0x0000)\n"
            "cpu.pad_to(2048, 0)\n"
        )
        s1_path = os.path.join(self.tmpdir, "stage1.tns")
        s1_asm = os.path.join(self.tmpdir, "stage1.asm")
        s2_path = os.path.join(self.tmpdir, "stage2.tns")
        s2_asm = os.path.join(self.tmpdir, "stage2.asm")
        with open(s1_path, "w", encoding="utf-8") as f:
            f.write(stage1_src)
        with open(s2_path, "w", encoding="utf-8") as f:
            f.write(stage2_src)
        TensorLangCompiler().compile(s1_path, s1_asm)
        TensorLangCompiler().compile(s2_path, s2_asm)
        s1_bin = os.path.join(self.tmpdir, "stage1.bin")
        s2_bin = os.path.join(self.tmpdir, "stage2.bin")
        if os.path.exists(s1_bin) and os.path.exists(s2_bin):
            with open(s1_bin, "rb") as f:
                self.assertEqual(len(f.read()), 512)
            with open(s2_bin, "rb") as f:
                self.assertEqual(len(f.read()), 2048)

    def test_lsp_hover_descriptions_for_stdlib_and_hardware(self):
        from web_ide.server import build_dynamic_lsp_index, invalidate_lsp_cache
        invalidate_lsp_cache()
        idx = build_dynamic_lsp_index()
        docs = idx["docs"]
        expected_keys = (
            "bios.prints", "bios.println", "bios.putc", "bios.clear_screen", "bios.wait_key",
            "bios.read_lba144", "bios.base_memory_kb", "cpu.org", "cpu.pad_to", "cpu.db16",
            "cpu.inb", "cpu.outb", "mem.read8", "mem.write16", "mem.addr", "irq.int86",
            "vram.text_puts", "pic.eoi", "pit.set_frequency", "cmos.hours", "serial.init",
            "speaker.beep", "alloc.bump_alloc", "pci.vendor_id", "sync.spin_lock",
        )
        for key in expected_keys:
            self.assertIn(key, docs, f"Missing LSP doc for {key}")
            desc = docs[key]["desc"]
            self.assertTrue(desc, f"Empty description for {key}")
            self.assertNotIn("из файла ", desc, f"Generic fallback description for {key}: {desc}")
            self.assertNotIn("в ядре TensorLang", desc, f"Generic fallback description for {key}: {desc}")


if __name__ == "__main__":
    unittest.main()
