# tests/unit/test_compiler_optimizer_v4.py
import os
import shutil
import tempfile
import pytest

from tensorlang.frontend.parser.base_parser import Parser
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.codegen.optimizer import PeepholeOptimizer, JumpThreadingOptimizer
from tensorlang.codegen.runtime_builder import RuntimeBuilder
from tensorlang.codegen.string_generator import TEMP_STR_RING_SIZE, normalize_temp_str_name
from tensorlang.driver.compiler import TensorLangCompiler


class TestCompilerOptimizerV4:
    def test_cross_module_reachability_dce_strips_uncalled_classes_and_functions(self):
        src = """
class UnusedWidget:
    def __init__(self):
        self.val = 999

    def render(self):
        return self.val

    def __str__(self):
        return "unused"

class ActiveWidget:
    def __init__(self, v):
        self.val = v

    def render(self):
        return self.val + 1

    def __str__(self):
        return "active"

def dead_helper():
    try:
        x = 1 // 0
    except Exception:
        x = 0
    return x

def live_helper(w):
    return w.render()

w = ActiveWidget(41)
res = live_helper(w)
"""
        ast = Parser().parse(src.strip().splitlines(), validate=False)
        cg = CodeGenerator(opt_level=1)
        asm = "\n".join(cg.generate(ast, is_kernel=False))

        assert "user_func_live_helper" in asm
        assert "user_func_ActiveWidget___init__:" in asm
        assert "user_func_ActiveWidget_render:" in asm
        assert "user_func_dead_helper:" not in asm
        assert "user_func_UnusedWidget___init__:" not in asm
        assert "user_func_UnusedWidget_render:" not in asm
        assert "user_func_ActiveWidget___str__:" not in asm
        assert "raise_dispatch:" not in asm

    def test_peephole_boolean_condition_collapse_and_push_pop(self):
        peep = PeepholeOptimizer()
        raw_asm = [
            "    cmp ax, 10",
            "    je .cmp_true_1",
            "    mov ax, 0",
            "    jmp .cmp_end_1",
            ".cmp_true_1:",
            "    mov ax, 1",
            ".cmp_end_1:",
            "    cmp ax, 0",
            "    je .if_false_1",
            "    push ax",
            "    pop bx",
            "    mov cx, 0",
            "    add dx, 1",
            "    sub si, 1",
            ".if_false_1:",
        ]
        opt_asm = "\n".join(peep.optimize(raw_asm))
        assert "jne .if_false_1" in opt_asm
        assert ".cmp_true_1:" not in opt_asm
        assert "mov bx, ax" in opt_asm
        assert "xor cx, cx" in opt_asm
        assert "inc dx" in opt_asm
        assert "dec si" in opt_asm

    def test_jump_threading_branch_inversion_and_fallthrough(self):
        jt = JumpThreadingOptimizer()
        raw_asm = [
            "func_test:",
            "    cmp ax, bx",
            "    je .skip_else",
            "    jmp .else_block",
            ".skip_else:",
            "    mov ax, 1",
            "    jmp .done",
            ".done:",
            "    ret",
            ".else_block:",
            "    jmp .done",
        ]
        opt_asm = "\n".join(jt.optimize(raw_asm))
        assert "jne .done" in opt_asm or "jne .else_block" in opt_asm
        assert "jmp .done" not in opt_asm.split(".done:")[0]

    def test_leaf_operand_fast_path_and_temp_str_ring(self):
        src = """
def calc(a, b):
    c = a + b - 5
    d = (a & 0xFF) | 2
    return c + d

res = calc(10, 20)
print(res)
"""
        ast = Parser().parse(src.strip().splitlines(), validate=False)
        cg = CodeGenerator(opt_level=1)
        asm = "\n".join(cg.generate(ast, is_kernel=False))
        assert "sub ax, 5" in asm or "or ax, 2" in asm

        ring_names = {normalize_temp_str_name(f"__slice_tmp_{i}") for i in range(30)}
        assert len(ring_names) == TEMP_STR_RING_SIZE

    def test_runtime_builder_strips_unused_procedures(self):
        cg = CodeGenerator(opt_level=1)
        rb = RuntimeBuilder(cg)
        runtime_lines = [
            "used_proc:",
            "    mov ax, 1",
            "    ret",
            "unused_proc:",
            "    mov ax, 2",
            "    ret",
        ]
        root_lines = [
            "main:",
            "    call used_proc",
            "    retf",
        ]
        stripped = "\n".join(rb._strip_unused_asm_procedures(runtime_lines, root_lines))
        assert "used_proc:" in stripped
        assert "unused_proc:" not in stripped

    def test_calc_bin_size_budget_v4(self):
        tmpdir = tempfile.mkdtemp(prefix="tl_v4_opt_")
        try:
            asm_out = os.path.join(tmpdir, "calc.asm")
            bin_out = os.path.join(tmpdir, "calc.bin")
            TensorLangCompiler(opt_level=1).compile(
                "lama_os/programs/calc/calc.tns",
                output_asm=asm_out,
                output_bin=bin_out,
                is_kernel=False,
                use_spinner=False,
            )
            assert os.path.exists(bin_out)
            assert os.path.getsize(bin_out) < 31000
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
