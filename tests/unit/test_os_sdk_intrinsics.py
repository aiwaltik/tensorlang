# tests/unit/test_os_sdk_intrinsics.py
import os
import shutil
import tempfile
import unittest

from tensorlang.ast import AssignmentStatement, FunctionCall, FunctionDefStatement, Variable
from tensorlang.ast.visitor import find_nodes
from tensorlang.backend import Assembler
from tensorlang.codegen import CodeGenerator
from tensorlang.frontend.parser import Parser
from tensorlang.frontend.preprocessor import ImportResolver
from tensorlang.frontend.tnsx import TNSXTranspiler


class TestOsSdkIntrinsics(unittest.TestCase):
    def setUp(self):
        self.parser = Parser()
        self.tmpdir = tempfile.mkdtemp(prefix="tl_os_sdk_test_")
        self.has_nasm = shutil.which("nasm") is not None

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _compile(self, lines: list[str], opt_level: int = 1, is_kernel: bool = False) -> tuple[str, CodeGenerator]:
        prog = self.parser.parse(lines)
        cg = CodeGenerator(opt_level=opt_level)
        asm_lines = cg.generate(prog, is_kernel=is_kernel)
        return "\n".join(asm_lines), cg

    def _assemble_if_available(self, asm_text: str, tag: str) -> None:
        if not self.has_nasm:
            return
        asm_path = os.path.join(self.tmpdir, f"{tag}.asm")
        bin_path = os.path.join(self.tmpdir, f"{tag}.bin")
        with open(asm_path, "w", encoding="utf-8") as f:
            f.write(asm_text + "\n")
        self.assertTrue(Assembler.assemble(asm_path, bin_path, silent=True), f"NASM failed on {tag}")
        self.assertGreater(os.path.getsize(bin_path), 0)

    # ------------------------------------------------------------------
    # 1. cpu.kernel_entry()
    # ------------------------------------------------------------------
    def test_cpu_kernel_entry_forces_kernel_header_and_jmp_dollar(self):
        lines = [
            "import cpu",
            "cpu.kernel_entry()",
            "cpu.nop()",
        ]
        asm, cg = self._compile(lines, opt_level=1, is_kernel=False)
        self.assertTrue(cg.is_kernel)
        self.assertTrue(cg.explicit_kernel_entry)
        self.assertIn("kernel_start:", asm)
        self.assertIn("call load_cp866_font", asm)
        self.assertIn("jmp $ ; Вечный цикл ядра", asm)
        self.assertNotIn("program_start:", asm)
        self.assertNotIn("retf ; Возврат в ядро", asm)
        self._assemble_if_available(asm, "kernel_entry_top")

    def test_cpu_kernel_entry_inside_try_block_forces_kernel_mode(self):
        lines = [
            "import cpu",
            "try:",
            "    cpu.kernel_entry()",
            "    cpu.sti()",
            "except Exception as e:",
            "    cpu.hlt()",
        ]
        asm, cg = self._compile(lines, opt_level=1, is_kernel=False)
        self.assertTrue(cg.is_kernel)
        self.assertTrue(cg.explicit_kernel_entry)
        self.assertIn("kernel_start:", asm)
        self.assertIn("jmp $ ; Вечный цикл ядра", asm)
        self._assemble_if_available(asm, "kernel_entry_try")

    def test_without_kernel_entry_uses_program_header_and_retf(self):
        lines = [
            "import cpu",
            "cpu.nop()",
        ]
        asm, cg = self._compile(lines, opt_level=1, is_kernel=False)
        self.assertFalse(cg.is_kernel)
        self.assertFalse(cg.explicit_kernel_entry)
        self.assertIn("program_start:", asm)
        self.assertIn("retf ; Возврат в ядро", asm)
        self.assertNotIn("kernel_start:", asm)

    # ------------------------------------------------------------------
    # 2. mem.buffer(size)
    # ------------------------------------------------------------------
    def test_mem_buffer_allocates_raw_buf_and_loads_offset_into_ax(self):
        lines = [
            "import mem",
            "buf_a = mem.buffer(512)",
            "buf_b = mem.buffer(11)",
            "buf_default = mem.buffer()",
        ]
        asm_o0, cg_o0 = self._compile(lines, opt_level=0, is_kernel=False)
        self.assertIn("raw_buf_1 resb 512", asm_o0)
        self.assertIn("raw_buf_2 resb 11", asm_o0)
        self.assertIn("raw_buf_3 resb 64", asm_o0)
        self.assertIn("    mov ax, raw_buf_1", asm_o0)
        self.assertIn("    mov ax, raw_buf_2", asm_o0)
        self.assertIn("    mov ax, raw_buf_3", asm_o0)

        asm_o1, _ = self._compile(lines, opt_level=1, is_kernel=False)
        self.assertIn("raw_buf_1 resb 512", asm_o1)
        self.assertIn("raw_buf_2 resb 11", asm_o1)
        self.assertIn("raw_buf_3 resb 64", asm_o1)
        self._assemble_if_available(asm_o0, "mem_buffer_o0")
        self._assemble_if_available(asm_o1, "mem_buffer_o1")

    # ------------------------------------------------------------------
    # 3. mem.copy_str, mem.str_len, mem.format_83, mem.unformat_83
    # ------------------------------------------------------------------
    def test_mem_str_ops_link_sys_mem_str_and_call_procedures(self):
        lines = [
            "import mem",
            "n_copied = mem.copy_str(0x2000, 0x0100, 0x1000, 0x0200, 32)",
            "n_copied_def = mem.copy_str(0x2000, 0x0140, 0x1000, 0x0200)",
            "s_len = mem.str_len(0x2000, 0x0100, 128)",
            "s_len_def = mem.str_len(0x2000, 0x0100)",
            "ok_83 = mem.format_83(0x1000, 0x0300, 0x2000, 0x0100)",
            "unfmt_len = mem.unformat_83(0x2000, 0x0400, 0x1000, 0x0300)",
        ]
        for opt in (0, 1):
            asm, cg = self._compile(lines, opt_level=opt, is_kernel=False)
            self.assertIn("sys_mem_str", cg.used_functions)
            # Calls to procedures
            self.assertIn("    call sys_mem_copy_str_proc", asm)
            self.assertIn("    call sys_mem_str_len_proc", asm)
            self.assertIn("    call sys_mem_format_83_proc", asm)
            self.assertIn("    call sys_mem_unformat_83_proc", asm)
            # Default max_len constants (64 for copy_str, 255 for str_len)
            self.assertIn("mov cx, 64", asm)
            self.assertIn("mov cx, 255", asm)
            # Linked runtime procedure labels from sys_mem_str.asm
            self.assertIn("sys_mem_copy_str_proc:", asm)
            self.assertIn("sys_mem_str_len_proc:", asm)
            self.assertIn("sys_mem_format_83_proc:", asm)
            self.assertIn("sys_mem_unformat_83_proc:", asm)
            self._assemble_if_available(asm, f"mem_str_ops_o{opt}")

    def test_mem_unformat_83_links_sys_mem_str_and_calls_procedure(self):
        lines = [
            "import mem",
            "n_chars = mem.unformat_83(0x2000, 0x0500, 0x1000, 0x0300)",
        ]
        for opt in (0, 1):
            asm, cg = self._compile(lines, opt_level=opt, is_kernel=False)
            self.assertIn("sys_mem_str", cg.used_functions)
            self.assertIn("    call sys_mem_unformat_83_proc", asm)
            self.assertIn("sys_mem_unformat_83_proc:", asm)
            self._assemble_if_available(asm, f"mem_unformat_83_o{opt}")

    # ------------------------------------------------------------------
    # 4. irq.syscall(12, a, b, 512)
    # ------------------------------------------------------------------
    def test_irq_syscall_emits_register_loads_and_int_0x80(self):
        lines = [
            "import irq",
            "def invoke(a, b):",
            "    return irq.syscall(12, a, b, 512)",
            "res = invoke(0x1000, 0x2000)",
        ]
        asm_o0, _ = self._compile(lines, opt_level=0, is_kernel=False)
        fn_body_o0 = asm_o0.split("user_func_invoke:")[1].split("user_func_invoke_exit:")[0]
        self.assertIn("pop cx", fn_body_o0)
        self.assertIn("pop bx", fn_body_o0)
        self.assertIn("mov ax, 12", fn_body_o0)
        self.assertIn("mov dx, 512", fn_body_o0)
        self.assertIn("int 0x80", fn_body_o0)
        self._assemble_if_available(asm_o0, "irq_syscall_o0")

        asm_o1, _ = self._compile(lines, opt_level=1, is_kernel=False)
        fn_body_o1 = asm_o1.split("user_func_invoke:")[1].split("user_func_invoke_exit:")[0]
        self.assertIn("mov bx, [var_", fn_body_o1)
        self.assertIn("mov cx, [var_", fn_body_o1)
        self.assertNotIn("push", fn_body_o1)
        self.assertNotIn("pop", fn_body_o1)
        self.assertIn("mov ax, 12", fn_body_o1)
        self.assertIn("mov dx, 512", fn_body_o1)
        self.assertIn("int 0x80", fn_body_o1)
        self._assemble_if_available(asm_o1, "irq_syscall_o1")

    def test_irq_syscall_zero_immediates_use_xor(self):
        lines = [
            "import irq",
            "r = irq.syscall(0, 0, 0, 0)",
        ]
        asm, _ = self._compile(lines, opt_level=1, is_kernel=False)
        self.assertIn("    xor ax, ax", asm)
        self.assertIn("    xor bx, bx", asm)
        self.assertIn("    xor cx, cx", asm)
        self.assertIn("    xor dx, dx", asm)
        self.assertIn("    int 0x80", asm)
        self._assemble_if_available(asm, "irq_syscall_zeros")

    # ------------------------------------------------------------------
    # 5. UPPER_CASE global integer constant propagation
    # ------------------------------------------------------------------
    def test_upper_case_global_const_propagation_into_functions_and_syscall(self):
        lines = [
            "import irq",
            "import mem",
            "SYS_READ_SECTOR = 12",
            "SECTOR_BYTES = 512",
            "BASE_OFFSET = 0xE000",
            "def read_sec(lba, dst_off):",
            "    target = BASE_OFFSET + dst_off",
            "    return irq.syscall(SYS_READ_SECTOR, lba, target, SECTOR_BYTES)",
            "buf = mem.buffer(SECTOR_BYTES)",
            "out = read_sec(1, buf)",
        ]
        asm, _ = self._compile(lines, opt_level=1, is_kernel=False)
        fn_body = asm.split("user_func_read_sec:")[1].split("user_func_read_sec_exit:")[0]
        # SYS_READ_SECTOR (12) and SECTOR_BYTES (512) are propagated as immediate integers into irq.syscall
        self.assertIn("    mov ax, 12", fn_body)
        self.assertIn("    mov dx, 512", fn_body)
        self.assertIn("    int 0x80", fn_body)
        # SECTOR_BYTES (512) is propagated into mem.buffer(SECTOR_BYTES) in .bss
        self.assertIn("raw_buf_1 resb 512", asm)
        self._assemble_if_available(asm, "upper_const_prop")

    def test_mutated_or_address_taken_upper_case_vars_not_propagated_as_global_consts(self):
        lines = [
            "import irq",
            "import mem",
            "MUTABLE_CFG = 10",
            "ADDR_TAKEN_CFG = 20",
            "IMMUTABLE_SYS = 12",
            "ptr = mem.addr(ADDR_TAKEN_CFG)",
            "def check_vals(x):",
            "    return irq.syscall(IMMUTABLE_SYS, MUTABLE_CFG, ADDR_TAKEN_CFG, x)",
            "MUTABLE_CFG = 15",
            "r = check_vals(512)",
        ]
        asm, cg = self._compile(lines, opt_level=1, is_kernel=False)
        fn_body = asm.split("user_func_check_vals:")[1].split("user_func_check_vals_exit:")[0]
        # IMMUTABLE_SYS is propagated as immediate 12
        self.assertIn("    mov ax, 12", fn_body)
        # MUTABLE_CFG and ADDR_TAKEN_CFG must be loaded from memory variables, not immediate 10/20
        mut_id = cg.variables["MUTABLE_CFG"]["id"]
        addr_id = cg.variables["ADDR_TAKEN_CFG"]["id"]
        self.assertIn(f"[var_{mut_id}]", fn_body)
        self.assertIn(f"[var_{addr_id}]", fn_body)
        self._assemble_if_available(asm, "upper_const_non_prop")

    # ------------------------------------------------------------------
    # 6. ImportResolver: `import api`, `import drivers`, `from fs import fat12_bpb`
    # ------------------------------------------------------------------
    def test_import_resolver_resolves_api_drivers_and_from_fs_import_fat12_bpb(self):
        lines = [
            "import api",
            "import drivers",
            "from fs import fat12_bpb",
            "v = api.kver()",
            "d = drivers.disk_init(0)",
            "f = fat12_bpb.fat12_load_fat()",
        ]
        prog = self.parser.parse(lines, validate=False)
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        resolved_prog, parsed_files = resolver.resolve(prog, base_dir=repo_root)

        norm_files = {os.path.normcase(os.path.abspath(p)) for p in parsed_files}
        expected_rel_paths = [
            os.path.join("lama_os", "api", "__init__.tns"),
            os.path.join("lama_os", "api", "sys_api.tns"),
            os.path.join("lama_os", "drivers", "__init__.tns"),
            os.path.join("lama_os", "drivers", "drv_disk.tns"),
            os.path.join("lama_os", "kernel", "fs", "__init__.tns"),
            os.path.join("lama_os", "kernel", "fs", "fat12_bpb.tns"),
        ]
        for rel in expected_rel_paths:
            abs_expected = os.path.normcase(os.path.abspath(os.path.join(repo_root, rel)))
            self.assertIn(abs_expected, norm_files, f"Expected {rel} to be resolved")

        fn_defs = {
            s.name for s in resolved_prog.statements if isinstance(s, FunctionDefStatement)
        }
        self.assertTrue(any(name.endswith("_kver") for name in fn_defs))
        self.assertTrue(any(name.endswith("_disk_init") for name in fn_defs))
        self.assertTrue(any(name.endswith("_fat12_load_fat") for name in fn_defs))

        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        for var_name, suffix in (("v", "_kver"), ("d", "_disk_init"), ("f", "_fat12_load_fat")):
            self.assertIn(var_name, top_assigns)
            call_node = top_assigns[var_name]
            self.assertIsInstance(call_node, FunctionCall)
            self.assertIsNone(call_node.module)
            self.assertTrue(call_node.function.endswith(suffix))
            self.assertIn(call_node.function, fn_defs)

        # Verify resolved AST compiles cleanly through CodeGenerator
        cg = CodeGenerator(opt_level=1)
        asm_text = "\n".join(cg.generate(resolved_prog, is_kernel=False))
        self.assertIn("int 0x80", asm_text)
        self._assemble_if_available(asm_text, "resolved_os_imports")

    # ------------------------------------------------------------------
    # 7. @mem.struct and @packed classes (auto-offsets, explicit offsets,
    #    compile-time field/SIZE folding, inline get_<field> / set_<field>)
    # ------------------------------------------------------------------
    def test_mem_struct_auto_and_explicit_offsets_and_compile_time_folding(self):
        lines = [
            "import mem",
            "@mem.struct",
            "class TCBSlot:",
            "    id: uint16",
            "    sp: uint16",
            "    ss: uint16",
            "    entry_ip: uint16",
            "    state: uint16",
            "    runs: uint16",
            "    pad: u32",
            "",
            "@packed",
            "class DirEntry:",
            "    attr: uint8 = 11",
            "    cluster: uint16 = 26",
            "    size_lo: uint16 = 28",
            "    size_hi: uint16 = 30",
            "",
            "tcb_sz = TCBSlot.SIZE",
            "tcb_state_off = TCBSlot.state",
            "tcb_runs_off = TCBSlot.runs",
            "dir_sz = DirEntry.SIZE",
            "dir_attr_off = DirEntry.attr",
            "dir_cluster_off = DirEntry.cluster",
            "dir_size_lo_off = DirEntry.size_lo",
        ]
        prog = self.parser.parse(lines)

        tcb_info = self.parser.classes["TCBSlot"]
        self.assertEqual(
            tcb_info["struct_offsets"],
            {
                "id": 0,
                "sp": 2,
                "ss": 4,
                "entry_ip": 6,
                "state": 8,
                "runs": 10,
                "pad": 12,
                "SIZE": 16,
            },
        )
        self.assertEqual(tcb_info["struct_sizes"]["id"], 2)
        self.assertEqual(tcb_info["struct_sizes"]["pad"], 4)

        dir_info = self.parser.classes["DirEntry"]
        self.assertEqual(
            dir_info["struct_offsets"],
            {
                "attr": 11,
                "cluster": 26,
                "size_lo": 28,
                "size_hi": 30,
                "SIZE": 32,
            },
        )
        self.assertEqual(dir_info["struct_sizes"]["attr"], 1)
        self.assertEqual(dir_info["struct_sizes"]["cluster"], 2)
        self.assertEqual(dir_info["struct_sizes"]["size_lo"], 2)

        top_assigns = {
            s.variable.name: s.value
            for s in prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        self.assertEqual(top_assigns["tcb_sz"], 16)
        self.assertEqual(top_assigns["tcb_state_off"], 8)
        self.assertEqual(top_assigns["tcb_runs_off"], 10)
        self.assertEqual(top_assigns["dir_sz"], 32)
        self.assertEqual(top_assigns["dir_attr_off"], 11)
        self.assertEqual(top_assigns["dir_cluster_off"], 26)
        self.assertEqual(top_assigns["dir_size_lo_off"], 28)

    def test_mem_struct_inline_getters_and_setters_codegen_and_assemble(self):
        lines = [
            "import mem",
            "@mem.struct",
            "class TCBSlot:",
            "    id: u16",
            "    sp: u16",
            "    ss: u16",
            "    entry_ip: u16",
            "    state: u16",
            "    runs: u16",
            "    pad: u32",
            "",
            "@packed",
            "class DirEntry:",
            "    attr: uint8 = 11",
            "    cluster: uint16 = 26",
            "    size_lo: uint16 = 28",
            "    size_hi: uint16 = 30",
            "",
            "def update_structures(slot, ptr):",
            "    base = 0x9900 + (slot & 3) * TCBSlot.SIZE",
            "    TCBSlot.set_id(0x1000, base, slot)",
            "    TCBSlot.set_state(0x1000, base, 2)",
            "    r = TCBSlot.get_runs(0x1000, base) + 1",
            "    TCBSlot.set_runs(0x1000, base, r)",
            "    at = DirEntry.get_attr(0x1000, ptr)",
            "    DirEntry.set_attr(0x1000, ptr, at | 0x20)",
            "    cl = DirEntry.get_cluster(0x1000, ptr)",
            "    DirEntry.set_size_lo(0x1000, ptr, cl * 512)",
            "    return TCBSlot.get_state(0x1000, base)",
            "",
            "res = update_structures(1, 0xF200)",
        ]
        for opt in (0, 1):
            asm, _ = self._compile(lines, opt_level=opt, is_kernel=False)
            fn_body = asm.split("user_func_update_structures:")[1].split("user_func_update_structures_exit:")[0]
            # 16-bit struct field reads/writes (TCBSlot, DirEntry.cluster / size_lo)
            self.assertIn("mov [es:bx], ax", fn_body)
            self.assertIn("mov ax, [es:bx]", fn_body)
            # 8-bit struct field reads/writes (DirEntry.attr)
            self.assertIn("mov al, [es:bx]", fn_body)
            self.assertIn("mov [es:bx], al", fn_body)
            self._assemble_if_available(asm, f"mem_struct_get_set_o{opt}")

    # ------------------------------------------------------------------
    # 8. Wave 5 binary size & OS SDK optimizations
    # ------------------------------------------------------------------
    def test_os_exec_does_not_emit_os_cat_or_cat_buffer(self):
        lines = [
            "import os",
            'os.exec("APP.BIN")',
        ]
        for opt in (0, 1):
            asm, cg = self._compile(lines, opt_level=opt, is_kernel=False)
            self.assertIn("call os_exec", asm)
            self.assertNotIn("os_cat", cg.used_functions)
            self.assertNotIn("os_cat:", asm)
            self.assertNotIn("cat_buffer", asm)
            self.assertNotIn("times 2048 db 0", asm)
            self._assemble_if_available(asm, f"os_exec_no_cat_o{opt}")

    def test_mem_struct_does_not_emit_repr_or_object_strings(self):
        lines = [
            "import mem",
            "@mem.struct",
            "class TCBSlot:",
            "    id: u16",
            "    sp: u16",
            "    state: u16",
            "",
            "@packed",
            "class DirEntry:",
            "    attr: u8 = 11",
            "    cluster: u16 = 26",
            "",
            "TCBSlot.set_state(0x1000, 0x9900, 1)",
            "st = TCBSlot.get_state(0x1000, 0x9900)",
            "at = DirEntry.get_attr(0x1000, 0xF200)",
        ]
        for opt in (0, 1):
            asm, _ = self._compile(lines, opt_level=opt, is_kernel=False)
            self.assertNotIn("___repr__", asm)
            self.assertNotIn("<__main__", asm)
            self.assertNotIn("object at ", asm)
            self._assemble_if_available(asm, f"mem_struct_no_repr_o{opt}")

    def test_unread_top_level_integer_constants_pruned_from_main_and_data(self):
        lines = [
            "import irq",
            "UNUSED_CONST = 123",
            "SYS_CUSTOM = 19",
            "def call_sys():",
            "    return irq.syscall(SYS_CUSTOM, 1, 0, 0)",
            "res = call_sys()",
        ]
        asm, cg = self._compile(lines, opt_level=1, is_kernel=False)
        self.assertNotIn("UNUSED_CONST", cg.variables)
        self.assertNotIn("SYS_CUSTOM", cg.variables)
        main_section = asm.split("main:")[1].split("; --- ПОЛЬЗОВАТЕЛЬСКИЕ ФУНКЦИИ ---")[0]
        self.assertNotIn("123", main_section)
        self.assertIn("res", cg.variables)
        self._assemble_if_available(asm, "pruned_top_level_consts")

    def test_api_fs_load_seg_rename_copy_and_net_is_up_syscalls(self):
        lines = [
            "import api",
            'r_load = api.fs_load_seg("APP.BIN", 0x3000, 0x0000)',
            'r_ren = api.fs_rename("OLD.TXT", "NEW.TXT")',
            'r_cpy = api.fs_copy("SRC.TXT", "DST.TXT")',
            "r_net = api.net_is_up()",
        ]
        prog = self.parser.parse(lines, validate=False)
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        resolved_prog, _ = resolver.resolve(prog, base_dir=repo_root)

        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        load_fn = top_assigns["r_load"].function
        ren_fn = top_assigns["r_ren"].function
        cpy_fn = top_assigns["r_cpy"].function
        net_fn = top_assigns["r_net"].function

        cg = CodeGenerator(opt_level=1)
        asm = "\n".join(cg.generate(resolved_prog, is_kernel=False))

        load_body = asm.split(f"user_func_{load_fn}:")[1].split(f"user_func_{load_fn}_exit:")[0]
        self.assertIn("mov ax, 20", load_body)
        self.assertIn("int 0x80", load_body)

        ren_body = asm.split(f"user_func_{ren_fn}:")[1].split(f"user_func_{ren_fn}_exit:")[0]
        self.assertIn("mov ax, 21", ren_body)
        self.assertIn("int 0x80", ren_body)

        cpy_body = asm.split(f"user_func_{cpy_fn}:")[1].split(f"user_func_{cpy_fn}_exit:")[0]
        self.assertIn("mov ax, 12", cpy_body)
        self.assertIn("mov ax, 13", cpy_body)
        self.assertIn("int 0x80", cpy_body)

        net_body = asm.split(f"user_func_{net_fn}:")[1].split(f"user_func_{net_fn}_exit:")[0]
        self.assertIn("mov ax, 19", net_body)
        self.assertIn("mov bx, 1", net_body)
        self.assertIn("int 0x80", net_body)

        self._assemble_if_available(asm, "api_wave5_syscalls")

    # ------------------------------------------------------------------
    # 9. Wave 6 os.exec INT 0x80 loader, mouse.rclick, and SYS_TASK_CTL=22
    # ------------------------------------------------------------------
    def test_os_exec_uses_int80_load_seg_without_fat_buffer(self):
        lines = [
            "import os",
            'os.exec("APP.BIN")',
        ]
        for opt in (0, 1):
            asm, cg = self._compile(lines, opt_level=opt, is_kernel=False)
            self.assertIn("os_exec:", asm)
            os_exec_body = asm.split("os_exec:")[1]
            self.assertIn("mov ax, 20", os_exec_body)
            self.assertIn("int 0x80", os_exec_body)
            for forbidden in ("fat_buffer", "times 4608 db 0", "os_temp_buffer", "load_fat", "init_disk_params"):
                self.assertNotIn(forbidden, asm)
                self.assertNotIn(forbidden, cg.used_functions)
            self._assemble_if_available(asm, f"os_exec_int80_o{opt}")

    def test_mouse_rclick_and_right_click_codegen(self):
        lines = [
            "import mouse",
            "r1 = mouse.rclick()",
            "r2 = mouse.right_click()",
        ]
        for opt in (0, 1):
            asm, _ = self._compile(lines, opt_level=opt, is_kernel=False)
            self.assertIn("mov al, [mouse_buttons]", asm)
            self.assertIn("shr al, 1", asm)
            self.assertIn("and ax, 1", asm)
            self._assemble_if_available(asm, f"mouse_rclick_o{opt}")

    def test_api_ktask_ctl_syscalls(self):
        lines = [
            "import api",
            "s0 = api.ktask_state(0)",
            "r1 = api.ktask_runs(1)",
            "p2 = api.ktask_pause(2)",
            "m3 = api.ktask_resume(3)",
        ]
        prog = self.parser.parse(lines, validate=False)
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        resolved_prog, _ = resolver.resolve(prog, base_dir=repo_root)

        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        cg = CodeGenerator(opt_level=1)
        asm = "\n".join(cg.generate(resolved_prog, is_kernel=False))

        for var_name in ("s0", "r1", "p2", "m3"):
            fn_name = top_assigns[var_name].function
            fn_body = asm.split(f"user_func_{fn_name}:")[1].split(f"user_func_{fn_name}_exit:")[0]
            self.assertIn("mov ax, 22", fn_body)
            self.assertIn("int 0x80", fn_body)

        self._assemble_if_available(asm, "api_ktask_ctl_syscalls")

    # ------------------------------------------------------------------
    # 10. Wave 7 ui_load_theme split-free codegen and SYS_KLOG=23
    # ------------------------------------------------------------------
    def test_ui_load_theme_does_not_emit_split_result_or_4608b_array(self):
        lines = [
            "from api.ui_api import load_theme",
            "t = load_theme()",
        ]
        prog = self.parser.parse(lines, validate=False)
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        resolved_prog, _ = resolver.resolve(prog, base_dir=repo_root)

        cg = CodeGenerator(opt_level=1)
        asm = "\n".join(cg.generate(resolved_prog, is_kernel=False))

        for forbidden in ("split_result", "times 4608 db 0", "split_string"):
            self.assertNotIn(forbidden, asm)
            self.assertNotIn(forbidden, cg.used_functions)

        self._assemble_if_available(asm, "ui_load_theme_split_free")

    def test_api_klog_len_and_klog_read_syscalls(self):
        lines = [
            "import api",
            "l = api.klog_len()",
            "s = api.klog_read()",
        ]
        prog = self.parser.parse(lines, validate=False)
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        resolved_prog, _ = resolver.resolve(prog, base_dir=repo_root)

        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        cg = CodeGenerator(opt_level=1)
        asm = "\n".join(cg.generate(resolved_prog, is_kernel=False))

        for var_name in ("l", "s"):
            fn_name = top_assigns[var_name].function
            fn_body = asm.split(f"user_func_{fn_name}:")[1].split(f"user_func_{fn_name}_exit:")[0]
            self.assertIn("mov ax, 23", fn_body)
            self.assertIn("int 0x80", fn_body)

        self._assemble_if_available(asm, "api_klog_syscalls")

    # ------------------------------------------------------------------
    # 11. Wave 8 SYS_ENV=24 environment variable syscalls
    # ------------------------------------------------------------------
    def test_api_env_get_set_line_syscalls(self):
        lines = [
            "import api",
            'v = api.env_get("USER")',
            'r = api.env_set("USER", "admin")',
            "e = api.env_line(0)",
        ]
        prog = self.parser.parse(lines, validate=False)
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        resolved_prog, _ = resolver.resolve(prog, base_dir=repo_root)

        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        cg = CodeGenerator(opt_level=1)
        asm = "\n".join(cg.generate(resolved_prog, is_kernel=False))

        for var_name in ("v", "r", "e"):
            fn_name = top_assigns[var_name].function
            fn_body = asm.split(f"user_func_{fn_name}:")[1].split(f"user_func_{fn_name}_exit:")[0]
            self.assertIn("mov ax, 24", fn_body)
            self.assertIn("int 0x80", fn_body)

        self._assemble_if_available(asm, "api_env_syscalls")

    # ------------------------------------------------------------------
    # 12. Wave 9 (LamaOS v3.0): TCSS v3.0 Variables, calc(), Shorthands, Cascade
    # ------------------------------------------------------------------
    def test_wave9_tcss_v3_variables_calc_shorthand_and_cascade(self):
        from tensorlang.frontend.tnsx.tcss_parser import TCSSStyleSheet

        css = """
        :root {
            --pad: 6px;
            --btn-bg: 7;
            --accent: 11;
        }
        * {
            color: 15;
        }
        Button {
            background-color: var(--btn-bg);
            padding: 4px 8px;
            width: calc(40px + 20px);
        }
        Window Button {
            border-color: 8;
        }
        .primary {
            background-color: var(--accent);
        }
        #ok-btn {
            background-color: 10;
            margin: auto;
        }
        Button:hover {
            background-color: 14;
        }
        """
        ss = TCSSStyleSheet()
        ss.parse_string(css)

        self.assertEqual(ss.variables.get("--pad"), "6px")
        self.assertEqual(ss.variables.get("--btn-bg"), "7")

        # Base Button inside Window
        base_style = ss.get_style("Button", parent_tag="Window")
        self.assertEqual(base_style.get("color"), "15")
        self.assertEqual(base_style.get("background-color"), "7")
        self.assertEqual(base_style.get("border-color"), "8")
        self.assertEqual(base_style.get("padding-top"), "4")
        self.assertEqual(base_style.get("padding-right"), "8")
        self.assertEqual(base_style.get("padding-bottom"), "4")
        self.assertEqual(base_style.get("padding-left"), "8")
        self.assertEqual(base_style.get("width"), "60")

        # Class selector overrides tag selector
        cls_style = ss.get_style("Button", cls_name="primary", parent_tag="Window")
        self.assertEqual(cls_style.get("background-color"), "11")

        # ID selector overrides class selector & expands margin: auto
        id_style = ss.get_style("Button", cls_name="primary", elem_id="ok-btn", parent_tag="Window")
        self.assertEqual(id_style.get("background-color"), "10")
        self.assertEqual(id_style.get("margin-auto"), "1")

        # Pseudo-state (:hover) overrides ID selector
        hover_style = ss.get_style("Button", cls_name="primary", elem_id="ok-btn", state="hover", parent_tag="Window")
        self.assertEqual(hover_style.get("background-color"), "14")

    # ------------------------------------------------------------------
    # 13. Wave 9 (LamaOS v3.0): LayoutEngine Flexbox and Grid
    # ------------------------------------------------------------------
    def test_wave9_layout_engine_flexbox_and_grid(self):
        from tensorlang.frontend.tnsx.layout import LayoutEngine

        le = LayoutEngine(320, 200)

        # 1. Flex row with space-between
        row_rects = le.compute_flex_layout(
            (10, 20, 200, 30),
            {"flex-direction": "row", "justify-content": "space-between", "padding": "0"},
            [
                {"width": "40", "height": "20"},
                {"width": "40", "height": "20"},
                {"width": "40", "height": "20"},
            ],
        )
        self.assertEqual(len(row_rects), 3)
        self.assertEqual(row_rects[0][0], 10)
        self.assertGreater(row_rects[1][0], row_rects[0][0] + 40)
        self.assertEqual(row_rects[2][0] + row_rects[2][2], 210)

        # 2. Flex column with flex-grow
        col_rects = le.compute_flex_layout(
            (0, 0, 100, 100),
            {"flex-direction": "column", "gap": "0", "padding": "0"},
            [
                {"height": "20", "width": "100"},
                {"flex-grow": "1", "width": "100"},
            ],
        )
        self.assertEqual(len(col_rects), 2)
        self.assertEqual(col_rects[0], (0, 0, 100, 20))
        self.assertEqual(col_rects[1], (0, 20, 100, 80))

        # 3. CSS Grid repeat(4, 1fr) with col-span
        grid_rects = le.compute_grid_layout(
            (0, 0, 200, 100),
            {"grid-template-columns": "repeat(4, 1fr)", "gap": "0", "padding": "0", "row-height": "25"},
            [
                {"col-span": 2, "height": "25"},
                {"col-span": 1, "height": "25"},
                {"col-span": 1, "height": "25"},
            ],
        )
        self.assertEqual(len(grid_rects), 3)
        self.assertEqual(grid_rects[0][2], 100)
        self.assertEqual(grid_rects[1][0], 100)
        self.assertEqual(grid_rects[1][2], 50)
        self.assertEqual(grid_rects[2][0], 150)

    # ------------------------------------------------------------------
    # 14. Wave 9 (LamaOS v3.0): kipc.tns and SYS_IPC=25 / SYS_GFX=26
    # ------------------------------------------------------------------
    def test_wave9_kipc_and_gfx_syscalls(self):
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

        # Verify kipc.tns compiles cleanly and defines kipc_send, kipc_recv, kipc_stat, kipc_clear
        kipc_path = os.path.join(repo_root, "lama_os", "kernel", "kipc.tns")
        with open(kipc_path, "r", encoding="utf-8") as f:
            kipc_lines = f.read().splitlines()
        kipc_lines.extend([
            "kipc_init()",
            "_s = kipc_send(0, 0x1000, 0)",
            "_r = kipc_recv(0, 0x1000, 0)",
            "_c = kipc_stat(0)",
            "_x = kipc_clear(0)",
        ])
        kipc_prog = self.parser.parse(kipc_lines, validate=False)
        resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
        resolved_kipc, _ = resolver.resolve(kipc_prog, base_dir=os.path.dirname(kipc_path))
        cg = CodeGenerator(opt_level=1)
        kipc_asm = "\n".join(cg.generate(resolved_kipc, is_kernel=False))
        for fn in ("kipc_send", "kipc_recv", "kipc_stat", "kipc_clear"):
            self.assertIn(f"user_func_{fn}:", kipc_asm)

        # Verify ksyscalls.tns dispatches SYS_IPC=25 and SYS_GFX=26
        ksys_path = os.path.join(repo_root, "lama_os", "kernel", "ksyscalls.tns")
        with open(ksys_path, "r", encoding="utf-8") as f:
            ksys_src = f.read()
        self.assertIn("elif sys_num == 25:", ksys_src)
        self.assertIn("kipc.kipc_send", ksys_src)
        self.assertIn("kipc.kipc_recv", ksys_src)
        self.assertIn("elif sys_num == 26:", ksys_src)
        self.assertIn("drivers.video_step_frame()", ksys_src)
        self.assertIn("drivers.video_set_palette", ksys_src)

        # Verify user-space API wrappers emit int 0x80 with ax=25 and ax=26
        lines = [
            "import api",
            's = api.ipc_send(1, "PING")',
            "r = api.ipc_recv(1)",
            "c = api.ipc_stat(1)",
            "f = api.gfx_vsync_frame()",
            "p = api.gfx_set_palette(1, 63, 0, 0)",
        ]
        prog = self.parser.parse(lines, validate=False)
        resolved_prog, _ = resolver.resolve(prog, base_dir=repo_root)
        top_assigns = {
            s.variable.name: s.value
            for s in resolved_prog.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        }
        asm = "\n".join(CodeGenerator(opt_level=1).generate(resolved_prog, is_kernel=False))

        for var_name in ("s", "r", "c"):
            fn_name = top_assigns[var_name].function
            fn_body = asm.split(f"user_func_{fn_name}:")[1].split(f"user_func_{fn_name}_exit:")[0]
            self.assertIn("mov ax, 25", fn_body)
            self.assertIn("int 0x80", fn_body)

        for var_name in ("f", "p"):
            fn_name = top_assigns[var_name].function
            fn_body = asm.split(f"user_func_{fn_name}:")[1].split(f"user_func_{fn_name}_exit:")[0]
            self.assertIn("mov ax, 26", fn_body)
            self.assertIn("int 0x80", fn_body)

    # ------------------------------------------------------------------
    # 15. Wave 9 (LamaOS v3.0): lasm.tns and fetch.tns Dict-Free Code Size
    # ------------------------------------------------------------------
    def test_wave9_lasm_and_fetch_dict_free_size(self):
        from tensorlang.ast import DictLiteral

        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        for rel_path in (
            os.path.join("lama_os", "programs", "lasm", "lasm.tns"),
            os.path.join("lama_os", "programs", "fetch", "fetch.tns"),
        ):
            full_path = os.path.join(repo_root, rel_path)
            self.assertTrue(os.path.exists(full_path), f"Missing {rel_path}")
            with open(full_path, "r", encoding="utf-8") as f:
                src_lines = f.read().splitlines()

            prog = self.parser.parse(src_lines, validate=False)

            # Recursively ensure zero DictLiteral nodes in AST
            def _find_dicts(node):
                found = []
                if isinstance(node, DictLiteral):
                    found.append(node)
                if hasattr(node, "__dict__"):
                    for val in node.__dict__.values():
                        if isinstance(val, list):
                            for item in val:
                                found.extend(_find_dicts(item))
                        elif hasattr(val, "__dict__"):
                            found.extend(_find_dicts(val))
                return found

            self.assertEqual(_find_dicts(prog), [], f"DictLiteral found in {rel_path}")

            resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
            resolved_prog, _ = resolver.resolve(prog, base_dir=os.path.dirname(full_path))
            cg = CodeGenerator(opt_level=1)
            asm = "\n".join(cg.generate(resolved_prog, is_kernel=False))
            self.assertNotIn("call dict_set", asm, f"Unexpected dict runtime in {rel_path}")


if __name__ == "__main__":
    unittest.main()

