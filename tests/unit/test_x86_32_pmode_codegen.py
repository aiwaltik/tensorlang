# tests/unit/test_x86_32_pmode_codegen.py
import os
import shutil
import tempfile
import pytest

from tensorlang.frontend.parser.base_parser import Parser
from tensorlang.frontend.parser.ast_nodes import MatchStatement, EnumDefStatement
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.codegen.x86_32 import CodeGenerator32
from tensorlang.backend import Assembler
from tensorlang.driver.compiler import TensorLangCompiler


class TestX8632AndWaveC7Codegen:
    def test_enum_and_auto_compile_time_resolution(self):
        src = """
class Stage(Enum):
    INIT = 0
    A20 = auto()
    PMODE = 10
    DONE = auto()

x = Stage.A20
y = Stage.DONE
"""
        ast = Parser().parse(src.strip().splitlines(), validate=False)
        enum_stmts = [s for s in ast.statements if isinstance(s, EnumDefStatement)]
        assert len(enum_stmts) == 1
        assert enum_stmts[0].members["INIT"] == 0
        assert enum_stmts[0].members["A20"] == 1
        assert enum_stmts[0].members["PMODE"] == 10
        assert enum_stmts[0].members["DONE"] in (2, 11)

    def test_match_case_and_call_ptr_16bit_codegen(self):
        src = """
import cpu

def on_hit():
    return 77

val = 2
res = 0
match val:
    case 1:
        res = 10
    case 2 | 3:
        res = cpu.call_ptr(on_hit)
    case _:
        res = 99
"""
        ast = Parser().parse(src.strip().splitlines(), validate=False)
        match_stmts = [s for s in ast.statements if isinstance(s, MatchStatement)]
        assert len(match_stmts) == 1
        cg = CodeGenerator(opt_level=0)
        asm = "\n".join(cg.generate(ast, is_kernel=False))
        assert "match_case_" in asm
        assert "match_end_" in asm
        assert "user_func_on_hit_fptr:" in asm
        assert "call bx" in asm

    def test_x86_32_protected_mode_generator_and_nasm_assembly(self):
        src = """
import pmode

class Mode(Enum):
    REAL = 0
    PROT32 = 1

def compute32(a, b):
    return (a * b) + (b // 2)

pmode.enable_a20()
cr0 = pmode.cr0_read()
m = Mode.PROT32
ans = 0
match m:
    case Mode.PROT32:
        ans = compute32(12, 8)
        pmode.vram32_Banner("[PMODE32] OK", 0x1F)
    case _:
        ans = -1
pmode.cli_hlt()
"""
        ast = Parser().parse(src.strip().splitlines(), validate=False)
        cg32 = CodeGenerator32(opt_level=1)
        asm32 = cg32.generate_asm_str(ast, is_kernel=True)

        assert "[BITS 32]" in asm32
        assert "push ebp" in asm32
        assert "mov ebp, esp" in asm32
        assert "imul eax, ebx" in asm32
        assert "idiv ebx" in asm32
        assert "0xB8000" in asm32
        assert "0x3F8" in asm32
        assert "mov eax, cr0" in asm32

        tmpdir = tempfile.mkdtemp(prefix="tl_pmode32_")
        try:
            asm_path = os.path.join(tmpdir, "pmode32.asm")
            bin_path = os.path.join(tmpdir, "pmode32.bin")
            with open(asm_path, "w", encoding="utf-8") as f:
                f.write(asm32 + "\n")
            assert Assembler().assemble(asm_path, bin_path, silent=True)
            assert os.path.getsize(bin_path) > 0
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_example_06_protected_mode_kernel_compiles(self):
        tmpdir = tempfile.mkdtemp(prefix="tl_pmode_ex06_")
        try:
            asm_out = os.path.join(tmpdir, "kernel.asm")
            bin_out = os.path.join(tmpdir, "kernel.bin")
            TensorLangCompiler(opt_level=1).compile(
                "examples_os/06_protected_mode_32bit_os/kernel.tns",
                output_asm=asm_out,
                output_bin=bin_out,
                is_kernel=True,
                use_spinner=False,
            )
            assert os.path.exists(bin_out)
            assert os.path.getsize(bin_out) > 0
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
