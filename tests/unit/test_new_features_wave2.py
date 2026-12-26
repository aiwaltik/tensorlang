# tests/unit/test_new_features_wave2.py
import os
import textwrap
import pytest

from tensorlang.ast import (
    ArrayAccess,
    ArrayLiteral,
    AssignmentStatement,
    ClassDefStatement,
    Condition,
    Expression,
    FloatLiteral,
    ForStatement,
    FunctionCall,
    FunctionDefStatement,
    LogicalCondition,
    ObjectInstantiation,
    PrintStatement,
    Program,
    ReturnStatement,
    StarredArg,
    TupleLiteral,
    Variable,
)
from tensorlang.codegen import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser.base_parser import Parser
from tensorlang.frontend.parser.pratt_expr_parser import PrattExpressionParser
from tensorlang.semantics.desugar import FunctionDesugaringPass
from tensorlang.semantics.desugar_pkg.iterators import IteratorLowererMixin
from tensorlang.semantics.desugar_pkg.oop_lowerer import OOPLowererMixin
from tensorlang.semantics.desugar_pkg.partial_eval import PartialEvalMixin
from tensorlang.semantics.desugar_pkg.specializer import CallSpecializerMixin
from tensorlang.semantics.desugar_pkg.stdlib_lowering import StdlibLoweringMixin
from tests.unit.x86_asm_vm import X86AsmVM


class _Wave2DesugarPipeline(
    OOPLowererMixin,
    IteratorLowererMixin,
    PartialEvalMixin,
    StdlibLoweringMixin,
    CallSpecializerMixin,
    FunctionDesugaringPass,
):
    """Unified desugaring pass combining all Wave 1 & Wave 2 mixins with FunctionDesugaringPass."""


def _parse_with_pratt(source: str) -> Program:
    lines = textwrap.dedent(source).strip().splitlines()
    parser = Parser()
    pratt = PrattExpressionParser(parser)
    parser.expression_parser = pratt
    parser.condition_parser = pratt
    parser.statement_parser.expression_parser = pratt
    parser.statement_parser.condition_parser = pratt
    parser.block_parser.condition_parser = pratt
    return parser.parse(lines, validate=False)


def _compile_and_run_wave2(source: str) -> str:
    ast = _parse_with_pratt(source)
    ast = _Wave2DesugarPipeline().run(ast)
    gen = CodeGenerator(opt_level=1)
    asm_lines = gen.generate(ast, is_kernel=False)
    vm = X86AsmVM("\n".join(asm_lines))
    return vm.run()


# ============================================================================
# 1. Chained Comparisons via PrattExpressionParser
# ============================================================================


class TestChainedComparisonsWave2:
    """Tests `1 < x < 10` and `0 <= a < b <= 100` parsed via `PrattExpressionParser`."""

    @pytest.fixture
    def pratt(self) -> PrattExpressionParser:
        base = Parser()
        p = PrattExpressionParser(base)
        base.expression_parser = p
        base.statement_parser.expression_parser = p
        base.condition_parser.expression_parser = p
        return p

    def test_two_way_chained_comparison_1_lt_x_lt_10(self, pratt: PrattExpressionParser) -> None:
        node = pratt.parse_expression("1 < x < 10")
        assert node == LogicalCondition(
            left=Condition(1, "<", Variable("x")),
            operator="and",
            right=Condition(Variable("x"), "<", 10),
        )

    def test_four_operand_chained_comparison_0_le_a_lt_b_le_100(
        self, pratt: PrattExpressionParser
    ) -> None:
        node = pratt.parse_expression("0 <= a < b <= 100")
        expected = LogicalCondition(
            left=LogicalCondition(
                left=Condition(0, "<=", Variable("a")),
                operator="and",
                right=Condition(Variable("a"), "<", Variable("b")),
            ),
            operator="and",
            right=Condition(Variable("b"), "<=", 100),
        )
        assert node == expected

    def test_parse_condition_chained_comparison(self, pratt: PrattExpressionParser) -> None:
        cond = pratt.parse_condition("0 <= a < b <= 100")
        assert isinstance(cond, LogicalCondition)
        assert cond.operator == "and"
        assert isinstance(cond.left, LogicalCondition)
        assert cond.left.left == Condition(0, "<=", Variable("a"))
        assert cond.left.right == Condition(Variable("a"), "<", Variable("b"))
        assert cond.right == Condition(Variable("b"), "<=", 100)

    def test_chained_comparisons_end_to_end_execution(self) -> None:
        output = _compile_and_run_wave2(
            """
            x = 5
            if 1 < x < 10:
                print(1)
            else:
                print(0)

            y = 15
            if 1 < y < 10:
                print(1)
            else:
                print(0)

            a = 10
            b = 50
            if 0 <= a < b <= 100:
                print(1)
            else:
                print(0)

            c = 120
            if 0 <= a < c <= 100:
                print(1)
            else:
                print(0)
            """
        )
        assert output.strip().splitlines() == ["1", "0", "1", "0"]


# ============================================================================
# 2. Diamond Inheritance C3 MRO, __len__, and __call__
# ============================================================================


class TestDiamondMROLenAndCallWave2:
    """Tests diamond inheritance C3 MRO (`class D(B, C)` where `B(A)` and `C(A)`), `__len__`, and `__call__`."""

    def test_diamond_inheritance_c3_mro_resolution_and_execution(self) -> None:
        source = """
        class A:
            def __init__(self, x):
                self.x = x
            def who(self):
                return 10
            def chain(self):
                return self.x + 1

        class B(A):
            def chain(self):
                return super().chain() * 2

        class C(A):
            def who(self):
                return 30
            def chain(self):
                return super().chain() + 100

        class D(B, C):
            def total(self):
                return self.who() + self.chain()

        d = D(4)
        print(d.who())
        print(d.chain())
        print(d.total())
        """
        ast = _parse_with_pratt(source)
        desugared = _Wave2DesugarPipeline().run(ast)

        classes = {s.name: s for s in desugared.statements if isinstance(s, ClassDefStatement)}
        assert classes["D"].mro == ["D", "B", "C", "A"]

        # D_who must resolve to C's override (30), not A's (10)
        # D_chain calls B.chain -> super().chain() which follows D's MRO to C.chain -> A.chain:
        # A.chain(4) = 5 -> C.chain(4) = 105 -> B.chain(4) = 210
        # D.total(4) = 30 + 210 = 240
        output = _compile_and_run_wave2(source)
        assert output.strip().splitlines() == ["30", "210", "240"]

    def test_dunder_len_on_custom_object(self) -> None:
        source = """
        class SizedBox:
            def __init__(self, a, b):
                self.a = a
                self.b = b
            def __len__(self):
                return self.a + self.b

        box = SizedBox(7, 8)
        n = len(box)
        print(n)
        """
        ast = _parse_with_pratt(source)
        desugared = _Wave2DesugarPipeline().run(ast)

        assigns = [
            s
            for s in desugared.statements
            if isinstance(s, AssignmentStatement) and s.variable.name == "n"
        ]
        assert len(assigns) == 1
        assert isinstance(assigns[0].value, FunctionCall)
        assert assigns[0].value.function == "SizedBox___len__"
        assert assigns[0].value.args == [Variable("box")]

        output = _compile_and_run_wave2(source)
        assert output.strip() == "15"

    def test_dunder_call_on_callable_object(self) -> None:
        source = """
        class Adder:
            def __init__(self, base):
                self.base = base
            def __call__(self, x):
                return self.base + x * 3

        obj = Adder(10)
        res = obj(5)
        print(res)
        """
        ast = _parse_with_pratt(source)
        desugared = _Wave2DesugarPipeline().run(ast)

        assigns = [
            s
            for s in desugared.statements
            if isinstance(s, AssignmentStatement) and s.variable.name == "res"
        ]
        assert len(assigns) == 1
        assert isinstance(assigns[0].value, FunctionCall)
        assert assigns[0].value.function == "Adder___call__"
        assert assigns[0].value.args == [Variable("obj"), 5]

        output = _compile_and_run_wave2(source)
        assert output.strip() == "25"


# ============================================================================
# 3. Stacked @decorator Inlining (@dec1 + @dec2)
# ============================================================================


class TestStackedDecoratorInliningWave2:
    """Tests stacked `@decorator` inlining (`@dec1` + `@dec2`) in AST and execution."""

    def test_stacked_decorators_ast_inlining_order(self) -> None:
        dec1_def = FunctionDefStatement(
            name="dec1",
            params=["fn"],
            body=[
                FunctionDefStatement(
                    name="wrapper",
                    params=[],
                    vararg="args",
                    body=[
                        ReturnStatement(
                            value=Expression(
                                FunctionCall(
                                    module=None,
                                    function="fn",
                                    args=[StarredArg(value=Variable("args"))],
                                ),
                                "*",
                                10,
                            )
                        )
                    ],
                ),
                ReturnStatement(value=Variable("wrapper")),
            ],
        )
        dec2_def = FunctionDefStatement(
            name="dec2",
            params=["fn"],
            body=[
                FunctionDefStatement(
                    name="wrapper",
                    params=[],
                    vararg="args",
                    body=[
                        ReturnStatement(
                            value=Expression(
                                FunctionCall(
                                    module=None,
                                    function="fn",
                                    args=[ArrayAccess(array="args", index=0)],
                                ),
                                "+",
                                3,
                            )
                        )
                    ],
                ),
                ReturnStatement(value=Variable("wrapper")),
            ],
        )
        target_def = FunctionDefStatement(
            name="compute",
            params=["x"],
            decorators=["dec1", "dec2"],
            body=[ReturnStatement(value=Expression(Variable("x"), "*", 2))],
        )

        prog = Program(statements=[dec1_def, dec2_def, target_def])
        desugared = _Wave2DesugarPipeline().run(prog)
        fn_map = {
            s.name: s for s in desugared.statements if isinstance(s, FunctionDefStatement)
        }
        assert "__orig_compute" in fn_map
        assert "__orig_1_compute" in fn_map
        assert "compute" in fn_map

        # Inner decorator dec2 wraps __orig_compute: (__orig_compute(x) + 3)
        inner_ret = fn_map["__orig_1_compute"].body[0].value
        assert isinstance(inner_ret, Expression)
        assert inner_ret.operator == "+"
        assert inner_ret.right == 3
        assert inner_ret.left == FunctionCall(
            module=None, function="__orig_compute", args=[Variable("x")]
        )

        # Outer decorator dec1 wraps __orig_1_compute: (__orig_1_compute(x) * 10)
        outer_ret = fn_map["compute"].body[0].value
        assert isinstance(outer_ret, Expression)
        assert outer_ret.operator == "*"
        assert outer_ret.right == 10
        assert outer_ret.left == FunctionCall(
            module=None, function="__orig_1_compute", args=[Variable("x")]
        )

    def test_stacked_decorators_end_to_end_execution(self) -> None:
        # compute(4) -> orig(4) = 8 -> dec2(8) = 8 + 3 = 11 -> dec1(11) = 11 * 10 = 110
        source = """
        def dec1(fn):
            def wrapper(*args):
                return fn(*args) * 10
            return wrapper

        def dec2(fn):
            def wrapper(*args):
                return fn(args[0]) + 3
            return wrapper

        @dec1
        @dec2
        def compute(x):
            return x * 2

        print(compute(4))
        """
        output = _compile_and_run_wave2(source)
        assert output.strip() == "110"


# ============================================================================
# 4. Runtime `for x in reversed(arr):` Loop Lowering
# ============================================================================


class TestRuntimeReversedLoopLoweringWave2:
    """Tests runtime `for x in reversed(arr):` loop lowering and execution."""

    def test_runtime_reversed_loop_ast_lowering(self) -> None:
        # When `arr` is a function parameter (runtime array, not a compile-time constant literal),
        # `for x in reversed(arr):` lowers to an indexed countdown loop from len(arr) - 1 to -1 step -1.
        fn = FunctionDefStatement(
            name="walk_back",
            params=["arr"],
            body=[
                ForStatement(
                    variable=Variable("x"),
                    iterable=FunctionCall(
                        module=None, function="reversed", args=[Variable("arr")]
                    ),
                    body=[PrintStatement(values=[Variable("x")])],
                )
            ],
        )
        prog = Program(statements=[fn])
        desugared = _Wave2DesugarPipeline().run(prog)

        out_fn = next(
            s for s in desugared.statements if isinstance(s, FunctionDefStatement)
        )
        for_stmt = next(s for s in out_fn.body if isinstance(s, ForStatement))
        assert for_stmt.start == Expression(
            FunctionCall(module=None, function="len", args=[Variable("arr")]),
            "-",
            1,
        )
        assert for_stmt.end == -1
        assert for_stmt.step == -1
        assert isinstance(for_stmt.body[0], AssignmentStatement)
        assert for_stmt.body[0].variable == Variable("x")
        assert isinstance(for_stmt.body[0].value, ArrayAccess)
        assert for_stmt.body[0].value.array == "arr"

    def test_runtime_reversed_loop_execution(self) -> None:
        source = """
        arr = [10, 20, 30, 40]
        acc = 0
        for x in reversed(arr):
            acc = acc * 10 + (x // 10)
            print(x)
        print(acc)
        """
        output = _compile_and_run_wave2(source)
        assert output.strip().splitlines() == ["40", "30", "20", "10", "4321"]


# ============================================================================
# 5. Compile-Time Evaluation of New Pure `math` and Builtin Functions
# ============================================================================


class TestCompileTimeMathAndBuiltinsWave2:
    """Tests compile-time evaluation of `math.hypot`, `math.copysign`, `divmod`, `bin`, `hex`, `oct`."""

    def test_compile_time_constant_folding_ast(self) -> None:
        source = """
        import math
        h = math.hypot(3, 4)
        c1 = math.copysign(5, -2)
        c2 = math.copysign(-7, 3)
        dm = divmod(17, 5)
        b_pos = bin(42)
        b_neg = bin(-5)
        hx_pos = hex(255)
        hx_neg = hex(-16)
        oc_pos = oct(64)
        oc_neg = oct(-8)
        """
        ast = _parse_with_pratt(source)
        desugared = _Wave2DesugarPipeline().run(ast)

        assigns = {
            s.variable.name: s.value
            for s in desugared.statements
            if isinstance(s, AssignmentStatement)
        }

        assert isinstance(assigns["h"], FloatLiteral)
        assert assigns["h"].exact_float == 5.0
        assert isinstance(assigns["c1"], FloatLiteral)
        assert assigns["c1"].exact_float == -5.0
        assert isinstance(assigns["c2"], FloatLiteral)
        assert assigns["c2"].exact_float == 7.0
        assert assigns["dm"] == TupleLiteral(elements=[3, 2])
        assert assigns["b_pos"] == "0b101010"
        assert assigns["b_neg"] == "-0b101"
        assert assigns["hx_pos"] == "0xff"
        assert assigns["hx_neg"] == "-0x10"
        assert assigns["oc_pos"] == "0o100"
        assert assigns["oc_neg"] == "-0o10"

    def test_compile_time_math_and_builtins_end_to_end_execution(self) -> None:
        source = """
        import math
        q, r = divmod(29, 6)
        print(q)
        print(r)
        print(bin(13))
        print(hex(254))
        print(oct(63))
        print(int(math.hypot(6, 8)))
        print(int(math.copysign(9, -1)))
        """
        output = _compile_and_run_wave2(source)
        assert output.strip().splitlines() == [
            "4",
            "5",
            "0b1101",
            "0xfe",
            "0o77",
            "10",
            "-9",
        ]


# ============================================================================
# 6. Refactored TensorLangCompiler Helper Methods & Backward Compatibility
# ============================================================================


class TestTensorLangCompilerRefactoredPipeline:
    """Tests the refactored helper methods in `TensorLangCompiler` and backward compatibility."""

    def test_compiler_helper_methods_and_compile_asm_only(self, tmp_path) -> None:
        src_file = tmp_path / "sample_wave2.tns"
        asm_file = tmp_path / "sample_wave2.asm"
        src_file.write_text("x = 2 + 3\nprint(x)\n", encoding="utf-8")

        compiler = TensorLangCompiler(opt_level=1)

        # 1. Test _preprocess_source
        raw_lines, transpiled_lines, base_dir = compiler._preprocess_source(str(src_file))
        assert len(raw_lines) == 2
        assert len(transpiled_lines) >= 2
        assert os.path.abspath(base_dir) == os.path.abspath(str(tmp_path))

        # 2. Test _parse_and_resolve_imports
        ast = compiler._parse_and_resolve_imports(transpiled_lines, base_dir, debug=False)
        assert isinstance(ast, Program)
        assert len(ast.statements) == 2

        # 3. Test _generate_assembly
        asm_lines = compiler._generate_assembly(ast, is_kernel=False, debug=False)
        assert isinstance(asm_lines, list)
        assert any("section" in line.lower() or "bits" in line.lower() or "mov" in line.lower() for line in asm_lines)

        # 4. Test _assemble_binary when output_bin=False (skips NASM)
        assert compiler._assemble_binary(str(asm_file), output_bin=False) is None

        # 5. Test full compile() backward compatibility with output_bin=False
        out_asm = compiler.compile(
            str(src_file),
            output_asm=str(asm_file),
            output_bin=False,
            debug=False,
            is_kernel=False,
            use_spinner=False,
        )
        assert out_asm == str(asm_file)
        assert asm_file.exists()

    def test_format_compile_error_populates_python_traceback(self, tmp_path) -> None:
        src_file = tmp_path / "bad_indent.tns"
        src_file.write_text("def foo():\nprint(1)\n", encoding="utf-8")

        compiler = TensorLangCompiler(opt_level=1)
        with pytest.raises(Exception) as exc_info:
            compiler.compile(
                str(src_file),
                output_bin=False,
                debug=False,
                is_kernel=False,
                use_spinner=False,
            )
        assert hasattr(exc_info.value, "python_traceback")
        assert "Traceback" in exc_info.value.python_traceback
