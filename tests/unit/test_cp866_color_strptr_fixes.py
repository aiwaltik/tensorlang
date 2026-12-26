# tests/unit/test_cp866_color_strptr_fixes.py
"""
Unit and X86SegVM tests verifying:
1. Compiler pre-pass `_premark_mutable_string_vars` & `str_ptr -> string` copy semantics
   (e.g. `pad_l(u32_str(12345, 0), 10)` -> `"     12345"` with zero pointer corruption),
   plus comment-safe `_color_disjoint_local_string_buffers` in `DataGenerator`.
2. Terminal bright-white default color (`0x0F`) across `kernel_header`, `program_header`,
   `color.reset()`, `clear_screen` (`cls`), `print_char`, `print_colored`, and `vga.clear()`
   cursor reset `(0, 0)` + Mode `0x13` clearing.
3. CP866 8x8 glyph rendering (`vga_font8x8_cp866_hi`, 1024 B) in Mode `0x13` via
   `vga.draw_text(10, 10, "Привет!", 15)`, clipped Mode `0x03` `vga.text`, direct
   `vga.set_font` reload, and CP866-safe `DataGenerator.TYPOGRAPHY_MAP`.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List

import pytest

from tensorlang.codegen import CodeGenerator
from tensorlang.codegen.data_generator import DataGenerator
from tensorlang.frontend.parser import Parser
from tests.unit.x86_asm_vm import X86SegVM


def _compile_tns(lines: List[str], is_kernel: bool = False, opt_level: int = 1) -> str:
    parser = Parser()
    prog = parser.parse(lines)
    cg = CodeGenerator(opt_level=opt_level)
    return "\n".join(cg.generate(prog, is_kernel=is_kernel))


def _install_bios_vga_text_mock(vm: X86SegVM) -> None:
    """Install a real-mode BIOS INT 10h text-mode handler updating 0xB800 and BDA 0x0450."""
    def _int10(vm_inst: X86SegVM, _vec: int) -> None:
        ah = (vm_inst.regs["ax"] >> 8) & 0xFF
        al = vm_inst.regs["ax"] & 0xFF
        bh = (vm_inst.regs["bx"] >> 8) & 0xFF
        bl = vm_inst.regs["bx"] & 0xFF
        cx = vm_inst.regs["cx"] & 0xFFFF
        dx = vm_inst.regs["dx"] & 0xFFFF

        if ah == 0x02:
            # Set cursor position DH=row, DL=col -> BDA 0x0000:0x0450 (col=lo, row=hi)
            vm_inst.write16(0x0000, 0x0450, dx)
        elif ah == 0x03:
            # Get cursor position -> DX = BDA 0x0000:0x0450
            vm_inst.regs["dx"] = vm_inst.read16(0x0000, 0x0450)
        elif ah == 0x06:
            # Scroll up / clear window with attribute BH
            r0, c0 = (cx >> 8) & 0xFF, cx & 0xFF
            r1, c1 = (dx >> 8) & 0xFF, dx & 0xFF
            fill_word = ((bh & 0xFF) << 8) | 0x20
            if al == 0:
                for r in range(min(r0, 25), min(r1 + 1, 25)):
                    for c in range(min(c0, 80), min(c1 + 1, 80)):
                        vm_inst.write16(0xB800, (r * 80 + c) * 2, fill_word)
            else:
                lines = al
                for r in range(r0, min(r1 + 1, 25)):
                    src_r = r + lines
                    for c in range(c0, min(c1 + 1, 80)):
                        val = vm_inst.read16(0xB800, (src_r * 80 + c) * 2) if src_r <= r1 and src_r < 25 else fill_word
                        vm_inst.write16(0xB800, (r * 80 + c) * 2, val)
        elif ah == 0x09:
            cur = vm_inst.read16(0x0000, 0x0450)
            row, col = (cur >> 8) & 0xFF, cur & 0xFF
            for i in range(cx):
                pos = row * 80 + col + i
                if 0 <= pos < 2000:
                    vm_inst.write16(0xB800, pos * 2, ((bl & 0xFF) << 8) | al)
            ch = bytes([al]).decode("cp866", errors="replace")
            if ch != "\r":
                vm_inst.stdout.append(ch)
        elif ah == 0x0E:
            cur = vm_inst.read16(0x0000, 0x0450)
            row, col = (cur >> 8) & 0xFF, cur & 0xFF
            if al == 0x0D:
                col = 0
            elif al == 0x0A:
                row = min(24, row + 1)
                vm_inst.stdout.append("\n")
            else:
                if 0 <= row * 80 + col < 2000:
                    vm_inst.write8(0xB800, (row * 80 + col) * 2, al)
                col += 1
                if col >= 80:
                    col = 0
                    row = min(24, row + 1)
                vm_inst.stdout.append(bytes([al]).decode("cp866", errors="replace"))
            vm_inst.write16(0x0000, 0x0450, ((row & 0xFF) << 8) | (col & 0xFF))

    vm.register_int_handler(0x10, _int10)


def _run_tns_vm(lines: List[str], max_steps: int = 200_000, bios_vga: bool = False) -> X86SegVM:
    asm = _compile_tns(lines, is_kernel=False)
    vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
    if bios_vga:
        _install_bios_vga_text_mock(vm)
    vm.run(entry="program_start", max_steps=max_steps)
    return vm


class TestStrPtrToMutableStringPromotion:
    def test_pad_l_u32_str_produces_exact_padded_string_without_ptr_corruption(self):
        lines = [
            "def u32_str(val: int, sep: int) -> str:",
            "    if val == 0:",
            '        return "0"',
            '    res = ""',
            "    v = val",
            "    cnt = 0",
            "    while v > 0:",
            "        if sep > 0 and cnt > 0 and (cnt % 3) == 0:",
            '            res = " " + res',
            "        d = v % 10",
            "        res = chr(48 + d) + res",
            "        v = v // 10",
            "        cnt = cnt + 1",
            "    return res",
            "",
            "def pad_l(s: str, width: int) -> str:",
            "    out = s",
            "    while len(out) < width:",
            '        out = " " + out',
            "    return out",
            "",
            "print(pad_l(u32_str(12345, 0), 10))",
            "print(pad_l(u32_str(12345, 1), 10))",
            'print(pad_l("OK", 6))',
        ]
        vm = _run_tns_vm(lines)
        out_lines = "".join(vm.stdout).replace("\r\n", "\n").splitlines()
        assert out_lines == [
            "     12345",
            "    12 345",
            "    OK",
        ]

    def test_formal_param_stays_str_ptr_while_local_mutable_is_premarked_string(self):
        lines = [
            "def pad_r(s: str, width: int) -> str:",
            "    out = s",
            "    while len(out) < width:",
            '        out = out + "."',
            "    return out",
            "",
            'print(pad_r("hi", 5))',
        ]
        parser = Parser()
        prog = parser.parse(lines)
        cg = CodeGenerator(opt_level=1)
        cg.generate(prog, is_kernel=False)

        assert cg.variables["pad_r_s"]["type"] == "str_ptr"
        assert cg.variables["pad_r_s"]["size"] == 2
        out_infos = [v for k, v in cg.variables.items() if k.startswith("pad_r_") and k.endswith("_out")]
        assert len(out_infos) == 1
        assert out_infos[0]["type"] == "string"
        assert out_infos[0]["ever_string"] is True

        vm = _run_tns_vm(lines)
        assert "".join(vm.stdout).strip() == "hi..."

    def test_branch_and_fstring_on_promoted_str_ptr_variable(self):
        lines = [
            "def decorate(s: str, flag: int) -> str:",
            "    msg = s",
            "    if flag == 1:",
            '        msg = "[" + msg + "]"',
            '    return f"val={msg}"',
            "",
            'print(decorate("abc", 0))',
            'print(decorate("abc", 1))',
        ]
        vm = _run_tns_vm(lines)
        out_lines = "".join(vm.stdout).replace("\r\n", "\n").splitlines()
        assert out_lines == ["val=abc", "val=[abc]"]

    def test_disjoint_string_buffer_coloring_strips_trailing_comments(self):
        class DummyParent:
            opt_level = 1
            asm_code = [
                "user_func_foo: ; entry comment",
                "    mov di, var_1 ; write first",
                ".loop_hdr: ; loop top with comment!",
                "    mov si, var_2 ; use second inside loop",
                "    mov di, var_1",
                "    jmp .loop_hdr ; loop back-edge with comment!",
                "user_func_foo_exit: ; exit comment",
                "    ret",
            ]

        dg = DataGenerator(DummyParent())
        groups = dg._color_disjoint_local_string_buffers(["var_1", "var_2"])
        # Because `.loop_hdr:` and `jmp .loop_hdr` extend `var_2`'s interval across the loop,
        # `var_1` and `var_2` overlap and MUST NOT be aliased into a single buffer!
        assert len(groups) == 2

    def test_disjoint_string_buffer_coloring_tracks_pointer_arg_calls(self):
        class DummyParent:
            opt_level = 1
            asm_code = [
                "user_func_callee:",
                "    mov si, [var_10]",
                "    mov di, var_2",
                "    call strcpy_si_di",
                "user_func_callee_exit:",
                "    ret",
                "user_func_caller:",
                "    mov di, var_1",
                "    call strcpy_si_di",
                "    mov word [var_10], var_1",
                "    call user_func_callee",
                "user_func_caller_exit:",
                "    ret",
            ]

        dg = DataGenerator(DummyParent())
        groups = dg._color_disjoint_local_string_buffers(["var_1", "var_2"])
        # `var_1` is passed by pointer via `[var_10]` to `user_func_callee`; `var_2` inside
        # `callee` MUST NOT alias `var_1` even though `var_1` appears right before the call!
        assert len(groups) == 2

        lines = [
            "def inner_fn(line: str) -> str:",
            "    sub = line[1:4]",
            "    return line + ':' + sub",
            "",
            "def outer_fn(raw: str) -> str:",
            "    clean = raw + '!'",
            "    return inner_fn(clean)",
            "",
            "print(outer_fn('beep'))",
        ]
        vm = _run_tns_vm(lines)
        assert "".join(vm.stdout).strip() == "beep!:eep"


class TestBrightWhiteDefaultAndVgaClearCursor:
    def test_program_header_and_color_reset_set_0x0f_bright_white(self):
        lines = [
            "import color",
            "color.set(color.GREEN)",
            'print("B")',
            "color.reset()",
        ]
        vm = _run_tns_vm(lines, bios_vga=True)
        assert vm.read8(0x0000, 0x04F0) == 0x0F
        assert vm.read8(0x0000, 0x04F1) == 1
        assert vm.read8(0xB800, 0 * 160 + 0) == ord("B")
        assert vm.read8(0xB800, 0 * 160 + 1) == 0x02

        # Directly invoke `print_char` in the same VM state right after `color.reset()`:
        # since [0x04F0]=0x0F and [0x04F1]=1, `print_char` MUST write attribute 0x0F!
        pc_asm = Path("tensorlang/runtime/asm/io/print_char.asm").read_text(encoding="utf-8")
        pcol_asm = Path("tensorlang/runtime/asm/io/print_colored.asm").read_text(encoding="utf-8")
        vm_io = X86SegVM(
            pc_asm + "\n" + pcol_asm + "\ntest_str db 'Hi', 0\n",
            cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000,
        )
        _install_bios_vga_text_mock(vm_io)
        # Case 1: [0x04F0] = 0x0F, [0x04F1] = 1 (post color.reset() / kernel_header / program_header)
        vm_io.write8(0x0000, 0x04F0, 0x0F)
        vm_io.write8(0x0000, 0x04F1, 1)
        vm_io.regs["ax"] = ord("C")
        vm_io.run(entry="print_char")
        assert vm_io.read8(0xB800, 0) == ord("C")
        assert vm_io.read8(0xB800, 1) == 0x0F

        # Case 2: [0x04F0] = 0x00 fallback in both `print_char` and `print_colored` -> MUST be 0x0F (never 0x07/0x00)!
        vm_io.write8(0x0000, 0x04F0, 0x00)
        vm_io.write8(0x0000, 0x04F1, 1)
        vm_io.regs["ax"] = ord("Z")
        vm_io.run(entry="print_char")
        assert vm_io.read8(0xB800, 2) == ord("Z")
        assert vm_io.read8(0xB800, 3) == 0x0F

        vm_io.write8(0x0000, 0x04F0, 0x00)
        vm_io.regs["si"] = vm_io.symbols["test_str"]
        vm_io.run(entry="print_colored")
        assert vm_io.read8(0xB800, 4) == ord("H")
        assert vm_io.read8(0xB800, 5) == 0x0F
        assert vm_io.read8(0xB800, 6) == ord("i")
        assert vm_io.read8(0xB800, 7) == 0x0F

    def test_cls_clear_screen_uses_0x0f_and_resets_cursor(self):
        lines = [
            "import os",
            "import color",
            "os.clear()",
            'print(f"{color.WHITE}Top")',
        ]
        asm = _compile_tns(lines, is_kernel=False)
        vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        _install_bios_vga_text_mock(vm)
        # Seed dirty cursor at row=7, col=23 and dirty gray attribute 0x0720 in VRAM
        vm.write16(0x0000, 0x0450, 0x0717)
        vm.write16(0xB800, 10 * 160, 0x0720)
        vm.run(entry="program_start", max_steps=200_000)

        # "Top" MUST start at row 0, col 0 with NO indentation and attribute 0x0F!
        assert vm.read8(0xB800, 0) == ord("T")
        assert vm.read8(0xB800, 1) == 0x0F
        assert vm.read8(0xB800, 2) == ord("o")
        assert vm.read8(0xB800, 3) == 0x0F
        assert vm.read8(0xB800, 4) == ord("p")
        assert vm.read8(0xB800, 5) == 0x0F
        # Rest of cleared screen has attribute 0x0F (NEVER 0x07 or 0x00)
        assert vm.read16(0xB800, 10 * 160) == 0x0F20

    def test_vga_clear_mode_0x03_resets_cursor_to_0_0_and_fills_0x0f20(self):
        lines = [
            "import vga",
            "import color",
            "vga.clear()",
        ]
        asm = _compile_tns(lines, is_kernel=False)
        vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        _install_bios_vga_text_mock(vm)
        # Seed non-zero indented cursor (row=5, col=18) BEFORE `vga.clear()`!
        vm.write16(0x0000, 0x0450, 0x0512)
        vm.run(entry="program_start", max_steps=200_000)

        # Cursor MUST be reset to (0, 0) in BDA 0x0450 and entire 80x25 filled with 0x0F20!
        assert vm.read16(0x0000, 0x0450) == 0x0000
        assert vm.read16(0xB800, 0) == 0x0F20
        assert vm.read16(0xB800, 3998) == 0x0F20

        # And printing right after `vga.clear()` starts cleanly at (0, 0) with zero indentation!
        lines2 = [
            "import vga",
            "import color",
            "vga.clear()",
            'print(f"{color.WHITE}ZeroCol")',
        ]
        asm2 = _compile_tns(lines2, is_kernel=False)
        vm2 = X86SegVM(asm2, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        _install_bios_vga_text_mock(vm2)
        vm2.write16(0x0000, 0x0450, 0x0820)
        vm2.run(entry="program_start", max_steps=200_000)
        chars = [chr(vm2.read8(0xB800, i * 2)) for i in range(7)]
        attrs = [vm2.read8(0xB800, i * 2 + 1) for i in range(7)]
        assert "".join(chars) == "ZeroCol"
        assert attrs == [0x0F] * 7

    def test_vga_clear_mode_0x13_fills_64000_bytes_of_framebuffer(self):
        lines = [
            "import vga",
            "vga.init(0x13)",
            "vga.use_buffer()",
            "vga.clear(9)",
        ]
        vm = _run_tns_vm(lines, max_steps=300_000)
        assert vm.read8(0x8000, 0) == 9
        assert vm.read8(0x8000, 31999) == 9
        assert vm.read8(0x8000, 63999) == 9
        assert vm.read8(0x8000, 64000) == 0


class TestCp866FontsAndVgaText:
    def test_vga_draw_text_mode_0x13_renders_cp866_russian_glyphs(self):
        lines = [
            "import vga",
            "vga.init(0x13)",
            "vga.use_buffer()",
            'vga.draw_text(10, 10, "Привет!", 15)',
        ]
        asm = _compile_tns(lines, is_kernel=False)
        vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        # Seed standard IBM 8x8 '!' (0x21) glyph in BIOS ROM F000:FA6E + 0x21*8
        excl_off = 0xFA6E + 0x21 * 8
        for row_i, bits in enumerate([0x30, 0x78, 0x78, 0x30, 0x30, 0x00, 0x30, 0x00]):
            vm.write8(0xF000, excl_off + row_i, bits)

        vm.run(entry="program_start", max_steps=300_000)

        # Verify each of the 7 character cells (8x8 at x = 10 + i*8, y = 10..17) has crisp non-zero pixels = 15!
        for char_idx in range(7):
            x0 = 10 + char_idx * 8
            lit_pixels = 0
            for dy in range(8):
                for dx in range(8):
                    px = vm.read8(0x8000, (10 + dy) * 320 + (x0 + dx))
                    assert px in (0, 15)
                    if px == 15:
                        lit_pixels += 1
            assert lit_pixels >= 5, f"Character index {char_idx} drew too few pixels ({lit_pixels})"

        # Specifically verify 'П' (0x8F) top bar at row y=10 (`0xFE` -> 7 lit pixels + 1 gap pixel)
        p_top_row = [vm.read8(0x8000, 10 * 320 + 10 + dx) for dx in range(8)]
        assert p_top_row == [15, 15, 15, 15, 15, 15, 15, 0]

    def test_vga_text_mode_0x03_clips_safely_without_wrapping_or_scrolling(self):
        lines = [
            "import vga",
            'vga.text(-2, 0, "ABCD", 14, 1)',
            'vga.text(78, 24, "WXYZ", 15, 4)',
            'vga.text(10, 25, "OOB", 15, 0)',
            'vga.text(10, -1, "OOB", 15, 0)',
        ]
        vm = _run_tns_vm(lines)
        # (-2, 0, "ABCD"): 'A','B' clipped off left, 'C','D' drawn at col 0, 1 with attr (1<<4)|14 = 0x1E
        assert vm.read8(0xB800, 0) == ord("C")
        assert vm.read8(0xB800, 1) == 0x1E
        assert vm.read8(0xB800, 2) == ord("D")
        assert vm.read8(0xB800, 3) == 0x1E

        # (78, 24, "WXYZ"): 'W','X' drawn at row 24 col 78, 79; 'Y','Z' clipped without wrapping or scrolling!
        off_78 = (24 * 80 + 78) * 2
        assert vm.read8(0xB800, off_78) == ord("W")
        assert vm.read8(0xB800, off_78 + 1) == 0x4F
        assert vm.read8(0xB800, off_78 + 2) == ord("X")
        assert vm.read8(0xB800, off_78 + 3) == 0x4F
        # Beyond 80x25 (offset 4000) untouched!
        assert vm.read16(0xB800, 4000) == 0

    def test_typography_map_guillemets_and_symbols_no_cp866_mojibake(self):
        bs = DataGenerator.process_escapes("«Тест» • · → ← ↑ ↓ ₽ ×")
        assert bs[0] == ord('"')
        assert bs[5] == ord('"')
        assert 0xC7 not in bs
        assert 0xC8 not in bs
        assert 0xF9 in bs
        assert 0xFA in bs
        assert ord(">") in bs
        assert ord("<") in bs
        assert ord("^") in bs
        assert ord("v") in bs
        assert ord("P") in bs
        assert ord("x") in bs

    def test_vga_set_font_calls_load_cp866_font_unconditionally_and_nasm_size_1024(self):
        asm = _compile_tns(["import vga", "vga.set_font(1)"])
        assert "call load_cp866_font" in asm
        assert "cmp byte [current_vga_mode], 0x03" not in asm

        if shutil.which("nasm") is not None:
            vga_prim_path = Path("tensorlang/runtime/asm/vga/vga_prim.asm")
            text = vga_prim_path.read_text(encoding="utf-8")
            idx = text.index("vga_font8x8_cp866_hi:")
            font_snippet = "[BITS 16]\n" + text[idx:]
            with tempfile.TemporaryDirectory() as tmp:
                src = Path(tmp) / "font.asm"
                out = Path(tmp) / "font.bin"
                src.write_text(font_snippet, encoding="utf-8")
                res = subprocess.run(["nasm", "-f", "bin", str(src), "-o", str(out)], capture_output=True, text=True)
                assert res.returncode == 0, res.stderr
                assert len(out.read_bytes()) == 1024

    def test_return_and_arg_string_index_emits_str_ptr_not_ord(self):
        lines = [
            "def hex1(v: int) -> str:",
            "    digits = '0123456789ABCDEF'",
            "    return digits[v & 15]",
            "def wrap(ch: str) -> str:",
            "    return '[' + ch + ']'",
            "s = 'ABCD'",
            "print('0x000' + hex1(0) + wrap(s[2]))",
        ]
        vm = _run_tns_vm(lines)
        assert "".join(vm.stdout).strip() == "0x0000[C]"

    def test_hex_escape_constant_propagation_into_fstring(self):
        asm = _compile_tns([
            r'shades = "\xB0\xB1\xB2"',
            'print(f"[{shades}]")',
        ])
        assert "92, 120" not in asm  # must not emit literal '\', 'x'
        assert "176, 177, 178" in asm
