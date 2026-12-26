# tests/unit/test_vga_clipping_and_tnsx_v5.py
"""
Unit tests for Division D04/D07 (AG-073..077 & AG-138..139):
  1. True hardware `vga.reset()` (Mode 0x03 + CP866 font reload + cursor + color reset)
     and full 320x200 2D clipping + negative w/h guards in `vga_mod.py`.
  2. Safe `mouse.asm` / `mouse_mod.py` KCB ('LK50') pass-through, standalone INT 0x74
     vector save/restore via `mouse.shutdown()`, and stationary 8x8 save-under refresh.
  3. 32-bit `mem.read32` / `mem.write32` / `mem.read32_hi` & `mem.copy_far` intrinsics.
  4. TNSX / TCSS v5 clean `retf` exit (no `os.exec("GUI.BIN")` loop) and live `.cls(...)` binding.
"""

from typing import List

from tensorlang.codegen import CodeGenerator
from tensorlang.frontend.parser import Parser
from tensorlang.frontend.tnsx.declarative_ui_pass import DeclarativeUIPass
from tensorlang.frontend.tnsx.tcss_parser import TCSSStyleSheet
from tensorlang.frontend.tnsx.transpiler import TNSXTranspiler
from tensorlang.runtime import registry
from tests.unit.x86_asm_vm import X86SegVM


def _compile_tns(lines: List[str], is_kernel: bool = False) -> str:
    parser = Parser()
    prog = parser.parse(lines)
    cg = CodeGenerator(opt_level=1)
    return "\n".join(cg.generate(prog, is_kernel=is_kernel))


class TestVgaResetAnd2DClipping:
    def test_vga_reset_switches_mode_0x03_and_reloads_cp866(self):
        sig = registry.get_signature("vga", "reset")
        assert sig is not None
        assert "load_cp866_font" in sig.dependencies

        asm = _compile_tns(
            [
                "import vga",
                "vga.init(0x13)",
                "vga.reset()",
            ]
        )
        assert "mov ax, 0x0003" in asm
        assert "int 0x10" in asm
        assert "call load_cp866_font" in asm
        assert "mov ah, 0x01" in asm
        assert "mov cx, 0x0607" in asm
        assert "mov byte [current_vga_mode], 0x03" in asm
        assert "call color_reset" in asm

    def test_vga_fill_rect_clipping_and_negative_wh_guard_in_seg_vm(self):
        asm = _compile_tns(
            [
                "import vga",
                "vga.use_buffer()",
                "vga.fill_rect(-20, -20, 400, 250, 15)",
                "vga.fill_rect(10, 10, -5, 20, 9)",
                "vga.fill_rect(10, 10, 20, -5, 9)",
            ]
        )
        vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        # Seed sentinel canary bytes immediately before 0x80000 and after 0x8F9FF
        for addr in range(0x7FF00, 0x80000):
            vm.mem[addr] = 0xAA
        for addr in range(0x8FA00, 0x90000):
            vm.mem[addr] = 0xBB

        vm.run(max_steps=600000)

        # Entire 320x200 framebuffer (0x80000..0x8F9FF = 64,000 bytes) must be 15,
        # and negative w/h calls with color 9 must have written 0 bytes!
        fb_slice = vm.mem[0x80000:0x8FA00]
        assert len(fb_slice) == 64000
        assert all(b == 15 for b in fb_slice)
        assert 9 not in fb_slice

        # Zero out-of-bounds writes below 0x80000 (including 0x7FFFF) or in 0x8FA00..0x8FFFF
        assert vm.mem[0x7FFFF] == 0xAA
        assert all(b == 0xAA for b in vm.mem[0x7FF00:0x80000])
        assert all(b == 0xBB for b in vm.mem[0x8FA00:0x90000])

        # Also test with guard region zeroed to verify exact 0-byte writes
        vm2 = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        vm2.run(max_steps=600000)
        assert vm2.mem[0x7FFFF] == 0
        assert all(b == 0 for b in vm2.mem[0x8FA00:0x90000])

    def test_vga_pixel_rect_hline_vline_line_2d_clipping_in_seg_vm(self):
        asm = _compile_tns(
            [
                "import vga",
                "vga.use_buffer()",
                "vga.pixel(-1, 0, 12)",
                "vga.pixel(0, -1, 12)",
                "vga.pixel(320, 10, 12)",
                "vga.pixel(10, 200, 12)",
                "vga.pixel(5, 5, 14)",
                "vga.rect(10, 10, -8, 20, 12)",
                "vga.rect(10, 10, 20, -8, 12)",
                "vga.rect(-10, -10, 30, 30, 10)",
                "vga.hline(-20, 50, 400, 11)",
                "vga.hline(10, -3, 50, 12)",
                "vga.hline(10, 205, 50, 12)",
                "vga.vline(60, -20, 250, 13)",
                "vga.vline(-4, 10, 50, 12)",
                "vga.vline(325, 10, 50, 12)",
                "vga.line(-20, -20, 350, 220, 7)",
            ]
        )
        vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        vm.run(max_steps=600000)

        assert vm.mem[0x7FFFF] == 0
        assert all(b == 0 for b in vm.mem[0x8FA00:0x90000])
        assert 12 not in vm.mem[0x80000:0x8FA00]
        # Valid clipped pixels inside 0..319 x 0..199:
        assert vm.read8(0x8000, 5 * 320 + 5) == 14
        # Rect (-10, -10, 30, 30) -> right edge at x=19 (y=0..19), bottom edge at y=19 (x=0..19)
        assert vm.read8(0x8000, 19 * 320 + 10) == 10
        assert vm.read8(0x8000, 10 * 320 + 19) == 10
        # Clipped hline at y=50 spans x=0..319
        assert vm.read8(0x8000, 50 * 320 + 0) == 11
        assert vm.read8(0x8000, 50 * 320 + 319) == 11
        # Clipped vline at x=60 spans y=0..199
        assert vm.read8(0x8000, 0 * 320 + 60) == 13
        assert vm.read8(0x8000, 199 * 320 + 60) == 13

    def test_nasm_assembles_vga_mouse_and_mem32_cleanly(self, tmp_path):
        from tensorlang.backend import Assembler

        asm = _compile_tns(
            [
                "import vga",
                "import mouse",
                "import mem",
                "vga.init(0x13)",
                "vga.use_buffer()",
                "vga.fill_rect(-20, -20, 400, 250, 15)",
                "vga.rect(-10, -10, 40, 40, 14)",
                "vga.hline(-5, 10, 50, 11)",
                "vga.vline(10, -5, 50, 13)",
                "vga.line(-10, -10, 330, 210, 7)",
                "vga.pixel(-1, -1, 12)",
                "mouse.init()",
                "mouse.draw(mouse.x(), mouse.y())",
                "mouse.shutdown()",
                "mem.write32(0x3000, 0x0010, 0xDEADBEEF)",
                "lo = mem.read32(0x3000, 0x0010)",
                "hi = mem.read32_hi()",
                "vga.reset()",
            ]
        )
        asm_path = tmp_path / "verify_v5.asm"
        bin_path = tmp_path / "verify_v5.bin"
        asm_path.write_text(asm + "\n", encoding="utf-8")

        assembler = Assembler()
        assert assembler.assemble(str(asm_path), str(bin_path), silent=True)
        assert bin_path.exists() and bin_path.stat().st_size > 0


class TestMouseSafeIrq12AndStationaryCursor:
    def test_kcb_resident_mouse_does_not_overwrite_int74_vector(self):
        asm = _compile_tns(
            [
                "import mouse",
                "import mem",
                "mouse.init()",
                "mx = mouse.x()",
                "my = mouse.y()",
                "mc = mouse.click()",
                "mr = mouse.rclick()",
                "mem.write16(0x3000, 0x0000, mx)",
                "mem.write16(0x3000, 0x0002, my)",
                "mem.write16(0x3000, 0x0004, mc)",
                "mem.write16(0x3000, 0x0006, mr)",
                "mouse.shutdown()",
            ]
        )
        vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        # Pre-populate INT 0x74 vector at 0x0000:0x01D0..0x01D2 with kernel handler
        vm.write16(0x0000, 0x01D0, 0xCAFE)
        vm.write16(0x0000, 0x01D2, 0x0800)
        # Populate KCB at 0x0800:0x0000 with 'LK50' and active resident mouse flag
        vm.write_bytes(0x0800, 0x0000, b"LK50")
        vm.write8(0x0800, 0x002E, 1)
        vm.write16(0x0800, 0x0020, 215)
        vm.write16(0x0800, 0x0022, 137)
        vm.write8(0x0800, 0x0024, 0x03)  # both left and right buttons pressed

        vm.run()

        # INT 0x74 vector MUST remain untouched!
        assert vm.read16(0x0000, 0x01D0) == 0xCAFE
        assert vm.read16(0x0000, 0x01D2) == 0x0800
        # Coordinates and buttons seamlessly read from KCB 0x0800:0x0020..0x0028
        assert vm.read16(0x3000, 0x0000) == 215
        assert vm.read16(0x3000, 0x0002) == 137
        assert vm.read16(0x3000, 0x0004) == 1
        assert vm.read16(0x3000, 0x0006) == 1

    def test_standalone_mouse_saves_and_restores_int74_vector_on_shutdown(self):
        asm = _compile_tns(
            [
                "import mouse",
                "import mem",
                "mouse.init()",
                "hooked_off = mem.read16(0x0000, 0x01D0)",
                "hooked_seg = mem.read16(0x0000, 0x01D2)",
                "mem.write16(0x3000, 0x0000, hooked_off)",
                "mem.write16(0x3000, 0x0002, hooked_seg)",
                "mouse.shutdown()",
            ]
        )
        vm = X86SegVM(asm, cs=0x1234, ds=0x1234, es=0x1234, ss=0x2000)
        vm.write16(0x0000, 0x01D0, 0xBEEF)
        vm.write16(0x0000, 0x01D2, 0x0700)

        vm.run()

        # During execution, child installed its own CS:mouse_irq12_handler
        assert vm.read16(0x3000, 0x0002) == 0x1234
        assert vm.read16(0x3000, 0x0000) != 0xBEEF
        # After mouse.shutdown(), original INT 0x74 vector is 100% restored!
        assert vm.read16(0x0000, 0x01D0) == 0xBEEF
        assert vm.read16(0x0000, 0x01D2) == 0x0700

    def test_stationary_mouse_draw_refreshes_background_across_frames(self):
        asm = _compile_tns(
            [
                "import vga",
                "import mouse",
                "vga.use_buffer()",
                # Frame 1: fill backbuffer with CYAN (3), draw stationary cursor at (50, 50)
                "vga.fill_rect(40, 40, 30, 30, 3)",
                "mouse.draw(50, 50)",
                # Frame 2: redraw backbuffer with YELLOW (14) WITHOUT moving cursor!
                "vga.fill_rect(40, 40, 30, 30, 14)",
                "mouse.draw(50, 50)",
            ]
        )
        vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        vm.run(max_steps=800000)

        # Transparent cell of 8x8 cursor at (50 + 7, 50 + 0) MUST show new YELLOW (14) on 0xA000,
        # NOT stale CYAN (3) from Frame 1!
        assert vm.read8(0xA000, 50 * 320 + 57) == 14
        # Opaque cursor tip at (50, 50) is drawn in 0xA000 (sprite[0] == 2 -> black 0)
        assert vm.read8(0xA000, 50 * 320 + 50) == 0
        # Backbuffer 0x8000 stays clean (14) at (50, 50) for subsequent frames!
        assert vm.read8(0x8000, 50 * 320 + 50) == 14


class TestMem32Intrinsics:
    def test_mem_read32_write32_and_copy_far_roundtrip_in_seg_vm(self):
        asm = _compile_tns(
            [
                "import mem",
                # 1. 3-arg 32-bit constant write + read32 / read32_hi roundtrip
                "mem.write32(0x3000, 0x0010, 0xDEADBEEF)",
                "lo1 = mem.read32(0x3000, 0x0010)",
                "hi1 = mem.read32_hi()",
                "mem.write16(0x4000, 0x0000, lo1)",
                "mem.write16(0x4000, 0x0002, hi1)",
                # 2. 4-arg (seg, off, lo16, hi16) write + 2-arg read32_hi(seg, off)
                "a = 0x5678",
                "b = 0x1234",
                "mem.write32(0x3000, 0x0020, a, b)",
                "lo2 = mem.read32(0x3000, 0x0020)",
                "hi2 = mem.read32_hi(0x3000, 0x0020)",
                "mem.write16(0x4000, 0x0004, lo2)",
                "mem.write16(0x4000, 0x0006, hi2)",
                # 3. 3-arg dynamic 16-bit expr zero-extends hi16 = 0
                "mem.write32(0x3000, 0x0030, a)",
                # 4. mem.copy_far across segments
                "mem.copy_far(0x4000, 0x0010, 0x3000, 0x0010, 4)",
            ]
        )
        vm = X86SegVM(asm, cs=0x1000, ds=0x1000, es=0x1000, ss=0x2000)
        vm.run()

        assert vm.read32(0x3000, 0x0010) == 0xDEADBEEF
        assert vm.read16(0x4000, 0x0000) == 0xBEEF
        assert vm.read16(0x4000, 0x0002) == 0xDEAD

        assert vm.read32(0x3000, 0x0020) == 0x12345678
        assert vm.read16(0x4000, 0x0004) == 0x5678
        assert vm.read16(0x4000, 0x0006) == 0x1234

        assert vm.read32(0x3000, 0x0030) == 0x00005678
        assert vm.read32(0x4000, 0x0010) == 0xDEADBEEF


class TestTnsxTcssV5BindingAndCleanExit:
    def test_tnsx_render_exits_cleanly_without_os_exec_gui_bin_loop(self):
        transpiler = TNSXTranspiler()
        out = transpiler.transpile(
            [
                "def Main():",
                '    <Window title="Demo">',
                '        <Button text="Quit" onClick="exit()" />',
                "    </Window>",
                '<Render component="Main" />',
            ]
        )
        joined = "\n".join(out)
        assert 'os.exec("GUI.BIN")' not in joined
        assert "os.exec(" not in joined
        assert "mouse.shutdown()" in joined
        assert "vga.reset()" in joined

    def test_tcss_class_binding_applies_to_declarative_cls_and_jsx_widgets(self, tmp_path):
        tcss_file = tmp_path / "theme.tcss"
        tcss_file.write_text(
            """
            .primary-btn {
                bg: BLUE;
                fg: YELLOW;
                width: 96px;
                height: 22px;
                padding: 4px;
            }
            .dark-card {
                bg: BLACK;
                fg: LIGHT_CYAN;
                width: 180px;
                height: 72px;
            }
            """,
            encoding="utf-8",
        )

        # 1. Declarative .tns widgets carrying .cls("...")
        transpiler = TNSXTranspiler(base_dir=str(tmp_path))
        decl_out = transpiler.transpile(
            [
                'use_tcss("theme.tcss")',
                'btn = Button("Apply").cls("primary-btn")',
                'card = Panel().cls("dark-card")',
            ]
        )
        decl_joined = "\n".join(decl_out)
        assert '.cls("primary-btn").padding(4).size(96, 22).bg(color.BLUE).fg(color.YELLOW)' in decl_joined
        assert '.cls("dark-card").size(180, 72).bg(color.BLACK).fg(color.LIGHT_CYAN)' in decl_joined

        # 2. JSX <Button class="primary-btn" ... />
        transpiler_jsx = TNSXTranspiler(base_dir=str(tmp_path))
        jsx_out = transpiler_jsx.transpile(
            [
                '<StyleSheet src="theme.tcss" />',
                '<Button class="primary-btn" x="10" y="20" text="Run" />',
            ]
        )
        jsx_joined = "\n".join(jsx_out)
        assert "button_frame(10, 20, 96, 22, color.WHITE, color.DARK_GRAY)" in jsx_joined
        assert "fill_rect(11, 21, 94, 20, color.BLUE)" in jsx_joined
        assert '"Run", color.YELLOW)' in jsx_joined

        # 3. Direct DeclarativeUIPass inspection resolves chained .cls("...")
        sheet = TCSSStyleSheet()
        sheet.parse_string(tcss_file.read_text(encoding="utf-8"))
        ui_pass = DeclarativeUIPass(sheet)
        found = ui_pass.inspect_widget_constructors('b = Button("OK").cls("primary-btn")')
        assert len(found) == 1
        assert found[0]["class"] == "primary-btn"
        assert found[0]["style"]["bg"] == "BLUE"
        assert found[0]["style"]["fg"] == "YELLOW"
        assert found[0]["style"]["width"] == 96
        assert found[0]["style"]["height"] == 22
