# tests/unit/test_lazy_imports_and_structs.py
import os
import pytest

from tensorlang.ast import (
    AssignmentStatement,
    ClassDefStatement,
    Expression,
    FunctionCall,
    FunctionDefStatement,
    Variable,
)
from tensorlang.codegen import CodeGenerator
from tensorlang.core.diagnostics import Diagnostics
from tensorlang.frontend.parser import Parser
from tensorlang.frontend.parser.indentation import validate_indentation
from tensorlang.frontend.preprocessor import ImportResolver
from tensorlang.frontend.tnsx import TNSXTranspiler


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _resolve_code(code: str, base_dir: str):
    parser = Parser()
    prog = parser.parse(code.splitlines(), validate=True)
    resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
    return resolver.resolve(prog, base_dir=base_dir)


# ---------------------------------------------------------------------------
# 1. Lazy Package Re-Export Resolution (`import_resolver.py` & `widgets.tns`)
# ---------------------------------------------------------------------------

def test_lazy_api_import_lamaos_resolves_only_requested_submodule():
    star_prog, star_files = _resolve_code("from api import *\nx = SYS_VER\n", base_dir=REPO_ROOT)
    lazy_sys_prog, lazy_sys_files = _resolve_code(
        "from api import SYS_VER, sys_uptime_sec\nx = SYS_VER + sys_uptime_sec()\n",
        base_dir=REPO_ROOT,
    )
    lazy_fs_prog, lazy_fs_files = _resolve_code(
        'from api import fs_exists\nfound = fs_exists("KERNEL.BIN")\n',
        base_dir=REPO_ROOT,
    )

    star_count = len(star_prog.statements)
    lazy_sys_count = len(lazy_sys_prog.statements)
    lazy_fs_count = len(lazy_fs_prog.statements)

    # Statement count must drop by >80% compared to eager star import of all 16 submodules
    assert lazy_sys_count < star_count * 0.20, (
        f"Expected >80% AST statement drop, got {lazy_sys_count} vs {star_count}"
    )
    assert lazy_fs_count < star_count * 0.15, (
        f"Expected >85% AST statement drop, got {lazy_fs_count} vs {star_count}"
    )

    sys_basenames = {os.path.basename(p).lower() for p in lazy_sys_files}
    assert "sys_api.tns" in sys_basenames
    for unused in ("fs_api.tns", "layout_api.tns", "ui_api.tns", "wm_api.tns", "dialog_api.tns", "sound_api.tns"):
        assert unused not in sys_basenames

    fs_basenames = {os.path.basename(p).lower() for p in lazy_fs_files}
    assert "fs_api.tns" in fs_basenames
    for unused in ("sys_api.tns", "layout_api.tns", "ui_api.tns", "wm_api.tns", "dialog_api.tns", "sound_api.tns"):
        assert unused not in fs_basenames


def test_lazy_relative_package_reexport_sys_ver(tmp_path):
    api_dir = tmp_path / "api"
    api_dir.mkdir()

    init_lines = []
    # Create sys_api.tns + 11 heavy sibling submodules re-exported via `from .xxx import *`
    (api_dir / "sys_api.tns").write_text(
        "def sys_ver() -> int:\n    return 400\n",
        encoding="utf-8",
    )
    init_lines.append("from .sys_api import *")

    for idx in range(11):
        mod_name = f"heavy_{idx}_api"
        fn_defs = "\n".join(
            f"def {mod_name}_fn_{j}(x: int) -> int:\n    return x + {j}\n"
            for j in range(10)
        )
        (api_dir / f"{mod_name}.tns").write_text(fn_defs, encoding="utf-8")
        init_lines.append(f"from .{mod_name} import *")

    (api_dir / "__init__.tns").write_text("\n".join(init_lines) + "\n", encoding="utf-8")

    star_prog, _ = _resolve_code("from api import *\nv = sys_ver()\n", base_dir=str(tmp_path))
    lazy_prog, lazy_files = _resolve_code("from api import sys_ver\nv = sys_ver()\n", base_dir=str(tmp_path))

    assert len(lazy_prog.statements) < len(star_prog.statements) * 0.15
    loaded_names = {os.path.basename(p).lower() for p in lazy_files}
    assert "sys_api.tns" in loaded_names
    assert not any(name.startswith("heavy_") for name in loaded_names)


def test_stdlib_widgets_has_no_duplicate_imports():
    widgets_path = os.path.join(REPO_ROOT, "tensorlang", "stdlib", "widgets.tns")
    with open(widgets_path, "r", encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#")]
    assert len(lines) == len(set(lines))
    assert len(lines) == 3


# ---------------------------------------------------------------------------
# 2. Cross-Module `@mem.struct` (`u8`, `u16`, `u32`/`i32`/`far_ptr` & `seg=`)
# ---------------------------------------------------------------------------

def test_cross_module_mem_struct_u8_u16_u32_and_fixed_seg(tmp_path):
    mod_a = tmp_path / "mod_a.tns"
    mod_b = tmp_path / "mod_b.tns"

    mod_a.write_text(
        "import mem\n"
        "\n"
        "@mem.struct\n"
        "class KernelControlBlock:\n"
        "    flags: u8\n"
        "    pid: u16\n"
        "    ticks: u32\n"
        "    entry: far_ptr\n"
        "\n"
        "@mem.struct(seg=0x0800)\n"
        "class BootHeader:\n"
        "    magic: u32\n"
        "    ver: u16\n",
        encoding="utf-8",
    )

    mod_b.write_text(
        "import mem\n"
        "from mod_a import KernelControlBlock, BootHeader\n"
        "\n"
        "kcb_size = KernelControlBlock.SIZE\n"
        "ticks_off = KernelControlBlock.ticks\n"
        "entry_off = KernelControlBlock.entry\n"
        "boot_seg = BootHeader.SEG\n"
        "\n"
        "def update_kcb(base_off: int) -> int:\n"
        "    ptr = KernelControlBlock(0x1000, base_off)\n"
        "    ptr.flags = 0x7F\n"
        "    ptr.pid = 0x1234\n"
        "    ptr.ticks = 0xCAFEBABE\n"
        "    bh: BootHeader = 0x0100\n"
        "    bh.magic = 0x11223344\n"
        "    bh.ver = 4\n"
        "    return ptr.flags + ptr.pid + ptr.ticks + bh.magic\n"
        "\n"
        "res = update_kcb(0x9000)\n",
        encoding="utf-8",
    )

    src_b = mod_b.read_text(encoding="utf-8")
    resolved_prog, _ = _resolve_code(src_b, base_dir=str(tmp_path))

    # Verify @mem.struct metadata preserved on ClassDefStatement
    struct_defs = {
        s.name: s for s in resolved_prog.statements
        if isinstance(s, ClassDefStatement) and getattr(s, "is_mem_struct", False)
    }
    assert "mod_a_KernelControlBlock" in struct_defs
    kcb_cls = struct_defs["mod_a_KernelControlBlock"]
    assert kcb_cls.struct_offsets == {"flags": 0, "pid": 1, "ticks": 3, "entry": 7, "SIZE": 11}
    assert kcb_cls.struct_sizes == {"flags": 1, "pid": 2, "ticks": 4, "entry": 4}

    assert "mod_a_BootHeader" in struct_defs
    bh_cls = struct_defs["mod_a_BootHeader"]
    assert bh_cls.struct_seg == 0x0800
    assert bh_cls.struct_offsets == {"magic": 0, "ver": 4, "SIZE": 6}

    # Verify compile-time constant folding in mod_b
    top_assigns = {
        s.variable.name: s.value
        for s in resolved_prog.statements
        if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
    }
    assert top_assigns["kcb_size"] == 11
    assert top_assigns["ticks_off"] == 3
    assert top_assigns["entry_off"] == 7
    assert top_assigns["boot_seg"] == 0x0800

    # Verify 32-bit u32 writes emit native mem.write32 (or lo/hi mem.write16 fallback)
    fn_stmt = next(s for s in resolved_prog.statements if isinstance(s, FunctionDefStatement) and s.name == "update_kcb")
    mem_calls = [s for s in fn_stmt.body if isinstance(s, FunctionCall) and s.module == "mem"]
    write8_calls = [c for c in mem_calls if c.function == "write8"]
    write16_only = [c for c in mem_calls if c.function == "write16"]
    write32_only = [c for c in mem_calls if c.function == "write32"]
    assert len(write8_calls) == 1  # ptr.flags = 0x7F
    if write32_only:
        assert len(write16_only) == 2  # ptr.pid, bh.ver
        assert len(write32_only) == 2  # ptr.ticks, bh.magic
        ticks_w32, bh_w32 = write32_only[0], write32_only[1]
        assert ticks_w32.args[2] == 0xCAFEBABE
        assert isinstance(ticks_w32.args[1], Expression) and ticks_w32.args[1].right == 3
        assert bh_w32.args[0] == 0x0800 and bh_w32.args[2] == 0x11223344
    else:
        assert len(write16_only) == 6
        ticks_lo, ticks_hi = write16_only[1], write16_only[2]
        assert ticks_lo.args[2] == 0xBABE
        assert ticks_hi.args[2] == 0xCAFE
        assert isinstance(ticks_lo.args[1], Expression) and ticks_lo.args[1].right == 3
        assert isinstance(ticks_hi.args[1], Expression) and ticks_hi.args[1].right == 5
        bh_lo, bh_hi = write16_only[3], write16_only[4]
        assert bh_lo.args[0] == 0x0800 and bh_lo.args[2] == 0x3344
        assert bh_hi.args[0] == 0x0800 and bh_hi.args[2] == 0x1122

    # Verify full x86 code generation succeeds cleanly
    cg = CodeGenerator(opt_level=1)
    asm = "\n".join(cg.generate(resolved_prog, is_kernel=False))
    assert "mov [es:bx], al" in asm
    assert "mov [es:bx], ax" in asm


# ---------------------------------------------------------------------------
# 3. Typed Function Signatures (`param_types` and `return_type`)
# ---------------------------------------------------------------------------

def test_function_def_retains_param_types_and_return_type():
    code = (
        "def compute_crc(buf_ptr: u16, length: int = 64, *extra: u8, **opts: str) -> u32:\n"
        "    return buf_ptr + length\n"
    )
    prog = Parser().parse(code.splitlines(), validate=True)
    fn = prog.statements[0]
    assert isinstance(fn, FunctionDefStatement)
    assert fn.params == ["buf_ptr", "length"]
    assert fn.vararg == "extra"
    assert fn.kwarg == "opts"
    assert fn.return_type == "u32"
    assert fn.param_types == {
        "buf_ptr": "u16",
        "length": "int",
        "extra": "u8",
        "opts": "str",
    }


# ---------------------------------------------------------------------------
# 4. Indentation Cleanup & Strict SyntaxError with Diagnostics Metadata
# ---------------------------------------------------------------------------

def test_match_indentation_in_canonical_validator_and_valid_statements():
    valid_code = (
        '"""Module docstring."""\n'
        "x: int = 5\n"
        "bare_field: u16\n"
        "def classify(v: int) -> int:\n"
        "    match v:\n"
        "        case 1:\n"
        "            return 10\n"
        "        case _:\n"
        "            ...\n"
        "            pass\n"
        "    return 0\n"
    )
    lines = valid_code.splitlines()
    validate_indentation(lines, "valid_test.tns")
    prog = Parser().parse(lines, validate=True)
    assert any(isinstance(s, AssignmentStatement) and s.variable == Variable("x") and s.value == 5 for s in prog.statements)

    bad_match_indent = [
        "match x:",
        "case 1:",
        "    y = 1",
    ]
    with pytest.raises(IndentationError):
        validate_indentation(bad_match_indent, "bad_match.tns")


def test_invalid_gibberish_raises_syntax_error_with_diagnostics_metadata():
    for bad_line in ("@@@ gibberish invalid statement $$$", "unrecognized words without operator"):
        parser = Parser()
        parser.filename = "broken_mod.tns"
        lines = [
            "x = 10",
            bad_line,
            "y = 20",
        ]
        with pytest.raises(SyntaxError) as exc_info:
            parser.parse(lines, validate=True)

        err = exc_info.value
        assert getattr(err, "line_num", None) == 2
        assert getattr(err, "source_line", None) == bad_line
        assert "broken_mod.tns:2: SyntaxError: invalid syntax:" in str(err)

        tb = Diagnostics.format_python_traceback(
            err,
            source_file="broken_mod.tns",
            source_lines=lines,
            line_num=err.line_num,
            source_line=err.source_line,
        )
        assert 'File "broken_mod.tns", line 2' in tb
        assert bad_line in tb
