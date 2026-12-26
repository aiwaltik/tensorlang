# tests/unit/test_lamaos_v4_sdk.py
import os
import unittest

from tensorlang.ast import AssignmentStatement, DictLiteral, FunctionDefStatement, Variable
from tensorlang.codegen import CodeGenerator
from tensorlang.frontend.parser import Parser
from tensorlang.frontend.preprocessor import ImportResolver
from tensorlang.frontend.tnsx import TNSXTranspiler


class TestLamaOsV4Sdk(unittest.TestCase):
    def setUp(self):
        self.parser = Parser()
        self.repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

    def _resolve_and_compile(self, lines: list[str], base_dir: str | None = None, opt_level: int = 1):
        if base_dir is None:
            base_dir = self.repo_root
        prog = self.parser.parse(lines, validate=False)
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        resolved_prog, _ = resolver.resolve(prog, base_dir=base_dir)
        cg = CodeGenerator(opt_level=opt_level)
        asm = "\n".join(cg.generate(resolved_prog, is_kernel=False))
        return resolved_prog, asm

    def _find_dicts(self, node):
        found = []
        if isinstance(node, DictLiteral):
            found.append(node)
        if hasattr(node, "__dict__"):
            for val in node.__dict__.values():
                if isinstance(val, list):
                    for item in val:
                        found.extend(self._find_dicts(item))
                elif hasattr(val, "__dict__"):
                    found.extend(self._find_dicts(val))
        return found

    # ------------------------------------------------------------------
    # 1. Kernel v4.0 Syscalls 27..30 & kenv LamaOS_v4.0
    # ------------------------------------------------------------------
    def test_kernel_v4_syscalls_27_to_30(self):
        ksys_path = os.path.join(self.repo_root, "lama_os", "kernel", "ksyscalls.tns")
        with open(ksys_path, "r", encoding="utf-8") as f:
            ksys_src = f.read()

        self.assertIn("elif sys_num == 27:", ksys_src)
        self.assertIn("drivers.sound_beep", ksys_src)
        self.assertIn("elif sys_num == 28:", ksys_src)
        self.assertTrue("KOFF_TIMERS" in ksys_src or "0x9940" in ksys_src)
        self.assertIn("elif sys_num == 29:", ksys_src)
        self.assertTrue("KOFF_VDESKTOPS" in ksys_src or "0x9B00" in ksys_src)
        self.assertIn("elif sys_num == 30:", ksys_src)
        self.assertTrue("KOFF_TOAST" in ksys_src or "0x9A00" in ksys_src)

        kenv_path = os.path.join(self.repo_root, "lama_os", "kernel", "kenv.tns")
        with open(kenv_path, "r", encoding="utf-8") as f:
            kenv_src = f.read()
        self.assertTrue("LamaOS_v5.0" in kenv_src or "LamaOS_v4.0" in kenv_src)

    # ------------------------------------------------------------------
    # 2. mouse_api.tns v4.0 Edge Triggers, Dragging & Cursors
    # ------------------------------------------------------------------
    def test_mouse_api_v4_edges_and_cursors(self):
        mouse_path = os.path.join(self.repo_root, "lama_os", "api", "mouse_api.tns")
        with open(mouse_path, "r", encoding="utf-8") as f:
            mouse_src = f.read()

        for sym in (
            "CURSOR_ARROW",
            "CURSOR_HAND",
            "CURSOR_IBEAM",
            "CURSOR_CROSS",
            "CURSOR_MOVE",
            "CURSOR_WAIT",
            "CURSOR_FORBIDDEN",
            "def mouse_is_pressed",
            "def mouse_is_released",
            "def mouse_is_double_clicked",
            "def mouse_is_dragging",
            "def mouse_drag_delta_x",
            "def mouse_drag_delta_y",
            "def mouse_set_cursor",
        ):
            self.assertIn(sym, mouse_src)

        lines = [
            "from api.mouse_api import (",
            "    CURSOR_ARROW, CURSOR_FORBIDDEN, mouse_init, mouse_poll,",
            "    mouse_is_pressed, mouse_is_released, mouse_is_double_clicked,",
            "    mouse_is_dragging, mouse_drag_delta_x, mouse_drag_delta_y, mouse_set_cursor",
            ")",
            "mouse_init()",
            "b = mouse_poll()",
            "p = mouse_is_pressed(1)",
            "r = mouse_is_released(1)",
            "dc = mouse_is_double_clicked()",
            "dr = mouse_is_dragging(1)",
            "dx = mouse_drag_delta_x()",
            "dy = mouse_drag_delta_y()",
            "c = mouse_set_cursor(CURSOR_FORBIDDEN)",
        ]
        _, asm = self._resolve_and_compile(lines)
        self.assertIn("call mouse_update_proc", asm)

    # ------------------------------------------------------------------
    # 3. keyb_api.tns v4.0 Helpers
    # ------------------------------------------------------------------
    def test_keyb_api_v4_helpers(self):
        keyb_path = os.path.join(self.repo_root, "lama_os", "api", "keyb_api.tns")
        with open(keyb_path, "r", encoding="utf-8") as f:
            keyb_src = f.read()

        for fn in (
            "def key_poll",
            "def key_hotkey",
            "def key_is_enter",
            "def key_is_esc",
            "def key_is_up",
            "def key_is_down",
        ):
            self.assertIn(fn, keyb_src)

        lines = [
            "from api.keyb_api import key_poll, key_hotkey, key_is_enter, key_is_esc, key_is_up, key_is_down",
            "k = key_poll()",
            'hk = key_hotkey("S")',
            "en = key_is_enter()",
            "es = key_is_esc()",
            "up = key_is_up()",
            "dn = key_is_down()",
        ]
        _, asm = self._resolve_and_compile(lines)
        self.assertIn("63008", asm)

    # ------------------------------------------------------------------
    # 4. sound_api.tns v4.0 MML & 30 SFX Library
    # ------------------------------------------------------------------
    def test_sound_api_v4_mml_and_30_sfx(self):
        sound_path = os.path.join(self.repo_root, "lama_os", "api", "sound_api.tns")
        with open(sound_path, "r", encoding="utf-8") as f:
            sound_src = f.read()

        prog = self.parser.parse(sound_src.splitlines(), validate=False)
        fn_names = [s.name for s in prog.statements if isinstance(s, FunctionDefStatement)]
        sfx_funcs = [name for name in fn_names if name.startswith("sfx_")]
        self.assertGreaterEqual(len(sfx_funcs), 30)

        for required in ("sound_note", "sound_play_mml", "sound_arpeggio", "sound_sweep", "sound_mute"):
            self.assertIn(required, fn_names)

        lines = [
            "from api.sound_api import sound_note, sound_play_mml, sound_arpeggio, sound_sweep, sound_mute, sfx_boot_chime, sfx_victory",
            "n = sound_note(0, 4, 80)",
            'm = sound_play_mml("CEG")',
            "a = sound_arpeggio(523, 659, 784, 50)",
            "s = sound_sweep(400, 800, 100, 30)",
            "u = sound_mute()",
            "b = sfx_boot_chime()",
            "v = sfx_victory()",
        ]
        _, asm = self._resolve_and_compile(lines)
        self.assertIn("mov ax, 27", asm)
        self.assertIn("int 0x80", asm)

    # ------------------------------------------------------------------
    # 5. timer_api.tns & anim_api.tns v4.0
    # ------------------------------------------------------------------
    def test_timer_and_anim_api_v4(self):
        lines = [
            "from api.timer_api import timer_every, timer_set, timer_stop",
            "from api.anim_api import anim_lerp, anim_ease_out, anim_blink",
            "t1 = timer_set(0, 18)",
            "t2 = timer_every(18, 0)",
            "t3 = timer_stop(0)",
            "a1 = anim_lerp(10, 110, 5, 10)",
            "a2 = anim_ease_out(0, 100, 5, 10)",
            "a3 = anim_blink(9)",
        ]
        _, asm = self._resolve_and_compile(lines)
        self.assertIn("mov ax, 28", asm)
        self.assertIn("int 0x80", asm)

    # ------------------------------------------------------------------
    # 6. dialog_api.tns v4.0 Modals, Pickers, ContextMenu & Toast
    # ------------------------------------------------------------------
    def test_dialog_api_v4_modals_and_toast(self):
        dialog_path = os.path.join(self.repo_root, "lama_os", "api", "dialog_api.tns")
        with open(dialog_path, "r", encoding="utf-8") as f:
            dialog_src = f.read()

        for fn in (
            "def draw_dialog_icon",
            "def MessageBox",
            "def ConfirmBox",
            "def InputBoxDialog",
            "def Toast",
            "def toast_show",
            "def toast_draw_overlay",
            "def FilePickerDialog",
            "def SaveFileDialog",
            "def ColorPickerDialog",
            "def ContextMenu",
            "def AboutDialog",
        ):
            self.assertIn(fn, dialog_src)

        lines = [
            "from api.dialog_api import (",
            "    MessageBox, ConfirmBox, InputBoxDialog, Toast,",
            "    FilePickerDialog, SaveFileDialog, ColorPickerDialog,",
            "    ContextMenu, AboutDialog",
            ")",
            'r1 = MessageBox("Info", "Operation complete", 0)',
            'r2 = ConfirmBox("Confirm", "Proceed?", "Yes", "No")',
            's1 = InputBoxDialog("Name", "Enter file:", "TEST.TXT")',
            't1 = Toast("Saved", 1, 45)',
            'f1 = FilePickerDialog("Open", ".TXT")',
            'f2 = SaveFileDialog("Save", "NEW.TXT")',
            'c1 = ColorPickerDialog("Color", 1)',
            'm1 = ContextMenu("Open,Copy,Delete")',
            'a1 = AboutDialog("Studio", "v4.0", "LamaOS", "IDE")',
        ]
        _, asm = self._resolve_and_compile(lines)
        self.assertIn("mov ax, 30", asm)
        self.assertIn("int 0x80", asm)

    # ------------------------------------------------------------------
    # 7. tlcc.tns Self-Hosted Compiler v4.0 (Dict-Free & Clean Codegen)
    # ------------------------------------------------------------------
    def test_tlcc_self_hosted_compiler_v4(self):
        tlcc_dir = os.path.join(self.repo_root, "lama_os", "programs", "tlcc")
        for fname in ("tlcc.tns", "tlcc_lexer.tns", "tlcc_codegen.tns"):
            fpath = os.path.join(tlcc_dir, fname)
            self.assertTrue(os.path.isfile(fpath), f"Missing {fname}")
            with open(fpath, "r", encoding="utf-8") as f:
                src_lines = f.read().splitlines()
            prog = self.parser.parse(src_lines, validate=False)
            self.assertEqual(self._find_dicts(prog), [], f"DictLiteral found in {fname}")

        codegen_lines = [
            "from tlcc_codegen import compile_tns_source",
            'asm_out = compile_tns_source("APP.TNS", "print(\\"Hi\\")\\nret\\n")',
        ]
        _, asm = self._resolve_and_compile(codegen_lines, base_dir=tlcc_dir)
        self.assertNotIn("call dict_set", asm)
        self.assertIn("compile_tns_source", asm)

    # ------------------------------------------------------------------
    # 8. dialog_api.tns Constants & SYS_TOAST=30 Overlay Polling
    # ------------------------------------------------------------------
    def test_dialog_api_v4_constants_and_toast_overlay_syscall_30(self):
        lines = [
            "from api.dialog_api import (",
            "    ICON_INFO, ICON_WARN, ICON_ERROR, ICON_SUCCESS, ICON_QUESTION,",
            "    TOAST_INFO, TOAST_SUCCESS, TOAST_WARN, TOAST_ERROR,",
            "    toast_show, toast_draw_overlay",
            ")",
            "x = ICON_INFO + ICON_WARN + ICON_ERROR + ICON_SUCCESS + ICON_QUESTION",
            "y = TOAST_INFO + TOAST_SUCCESS + TOAST_WARN + TOAST_ERROR",
            's = toast_show("Hello Toast", TOAST_SUCCESS)',
            "o = toast_draw_overlay()",
        ]
        resolved_prog, asm = self._resolve_and_compile(lines)
        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        for var_name in ("s", "o"):
            fn_name = top_assigns[var_name].function
            fn_body = asm.split(f"user_func_{fn_name}:")[1].split(f"user_func_{fn_name}_exit:")[0]
            self.assertIn("mov ax, 30", fn_body)
            self.assertIn("int 0x80", fn_body)

    # ------------------------------------------------------------------
    # 9. sound_api.tns Mute Control Syscalls (SYS_SOUND=27)
    # ------------------------------------------------------------------
    def test_sound_api_v4_mute_syscalls_and_arpeggio(self):
        lines = [
            "from api.sound_api import sound_mute, sound_unmute, sound_is_muted, sound_toggle_mute",
            "m1 = sound_mute()",
            "m2 = sound_unmute()",
            "m3 = sound_is_muted()",
            "m4 = sound_toggle_mute()",
        ]
        resolved_prog, asm = self._resolve_and_compile(lines)
        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        for var_name in ("m1", "m2", "m3", "m4"):
            fn_name = top_assigns[var_name].function
            fn_body = asm.split(f"user_func_{fn_name}:")[1].split(f"user_func_{fn_name}_exit:")[0]
            self.assertIn("mov ax, 27", fn_body)
            self.assertIn("int 0x80", fn_body)

    # ------------------------------------------------------------------
    # 10. mouse_api.tns Hit Box & Cursor Shape Rendering
    # ------------------------------------------------------------------
    def test_mouse_api_v4_hit_box_and_draw_cursor_shapes(self):
        lines = [
            "from api.mouse_api import (",
            "    CURSOR_HAND, CURSOR_IBEAM, CURSOR_CROSS, CURSOR_MOVE, CURSOR_WAIT, CURSOR_FORBIDDEN,",
            "    mouse_hit_box, mouse_hovered_box, mouse_clicked_box, mouse_get_cursor, mouse_draw_cursor",
            ")",
            "h1 = mouse_hit_box(10, 10, 50, 20)",
            "h2 = mouse_hovered_box(10, 10, 50, 20)",
            "h3 = mouse_clicked_box(10, 10, 50, 20)",
            "gc = mouse_get_cursor()",
            "d1 = mouse_draw_cursor(100, 100, CURSOR_HAND)",
            "d2 = mouse_draw_cursor(100, 100, CURSOR_CROSS)",
        ]
        _, asm = self._resolve_and_compile(lines)
        self.assertIn("38942", asm)
        self.assertIn("call mouse_draw_proc", asm)

    # ------------------------------------------------------------------
    # 11. wm_api.tns Multi-Window Compositor & Dragging
    # ------------------------------------------------------------------
    def test_wm_api_v4_window_manager_and_drag(self):
        lines = [
            "from api.wm_api import (",
            "    wm_init_window, wm_draw_window_frame, wm_hit_titlebar,",
            "    wm_hit_minimize, wm_hit_maximize, wm_hit_close,",
            "    wm_begin_drag, wm_update_drag",
            ")",
            "wm_init_window(20, 20, 240, 140)",
            'wm_draw_window_frame(20, 20, 240, 140, 7, 1, "App", 1, 1)',
            "ht = wm_hit_titlebar(50, 25, 20, 20, 240)",
            "hmin = wm_hit_minimize(225, 25, 20, 20, 240)",
            "hmax = wm_hit_maximize(237, 25, 20, 20, 240)",
            "hcls = wm_hit_close(250, 25, 20, 20, 240)",
            "wm_begin_drag(50, 25, 20, 20)",
            "ud = wm_update_drag(60, 30, 1)",
        ]
        _, asm = self._resolve_and_compile(lines)
        self.assertTrue(len(asm) > 100)

    # ------------------------------------------------------------------
    # 12. layout_api.tns Coordinate-Free Declarative UI Engine
    # ------------------------------------------------------------------
    def test_layout_api_v4_coordinate_free_declarative_ui(self):
        layout_path = os.path.join(self.repo_root, "lama_os", "api", "layout_api.tns")
        with open(layout_path, "r", encoding="utf-8") as f:
            layout_src = f.read()

        for sym in (
            "class App",
            "def ui_poll_events",
            "def ui_set_tooltip",
            "def ui_draw_tooltip",
            "def ui_widget_hovered",
            "def ui_widget_clicked",
        ):
            self.assertIn(sym, layout_src)

        prog = self.parser.parse(layout_src.splitlines(), validate=False)
        self.assertEqual(self._find_dicts(prog), [])
        fn_names = [s.name for s in prog.statements if isinstance(s, FunctionDefStatement)]
        for fn in ("ui_poll_events", "ui_set_tooltip", "ui_draw_tooltip", "ui_widget_hovered", "ui_widget_clicked"):
            self.assertIn(fn, fn_names)

    # ------------------------------------------------------------------
    # 13. api/__init__.tns Unified v4.0 Package Re-Exports
    # ------------------------------------------------------------------
    def test_api_init_v4_unified_package_exports(self):
        init_path = os.path.join(self.repo_root, "lama_os", "api", "__init__.tns")
        with open(init_path, "r", encoding="utf-8") as f:
            init_src = f.read()

        for mod in (
            "from api.mouse_api import *",
            "from api.keyb_api import *",
            "from api.sound_api import *",
            "from api.timer_api import *",
            "from api.anim_api import *",
            "from api.dialog_api import *",
            "from api.wm_api import *",
            "from api.layout_api import *",
        ):
            self.assertIn(mod, init_src)

    # ------------------------------------------------------------------
    # 14. timer_api.tns Syscall 28 & Tick Helpers
    # ------------------------------------------------------------------
    def test_timer_api_v4_syscalls_28_and_ticks(self):
        lines = [
            "from api.timer_api import timer_ticks, timer_seconds, timer_set, timer_stop",
            "tk = timer_ticks()",
            "sc = timer_seconds()",
            "ts = timer_set(2, 36)",
            "tp = timer_stop(2)",
        ]
        resolved_prog, asm = self._resolve_and_compile(lines)
        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        for var_name in ("ts", "tp"):
            fn_name = top_assigns[var_name].function
            fn_body = asm.split(f"user_func_{fn_name}:")[1].split(f"user_func_{fn_name}_exit:")[0]
            self.assertIn("mov ax, 28", fn_body)
            self.assertIn("int 0x80", fn_body)


if __name__ == "__main__":
    unittest.main()
