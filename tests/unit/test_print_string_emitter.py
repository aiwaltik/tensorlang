import pytest

from tensorlang.frontend.parser.base_parser import Parser
from tensorlang.ast import (
    PrintStatement, BooleanLiteral, FloatLiteral, ComplexLiteral,
    Variable, Expression, StringConcat, FString, FunctionCall, ArrayAccess,
    ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral, StarredArg,
    SliceExpr, TernaryExpr, MethodCallExpr, Condition, KeywordArgument
)
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.codegen.print_generator import PrintGenerator
from tensorlang.codegen.string_generator import StringGenerator
from tensorlang.codegen.print_emitter import PrintEmitter
from tensorlang.codegen.string_emitter import StringEmitter


def _make_codegen(use_emitters: bool = True, opt_level: int = 0) -> CodeGenerator:
    cg = CodeGenerator(opt_level=opt_level)
    cg.user_functions = {}
    cg.user_function_types = {}
    cg.current_function = None
    if use_emitters:
        cg.print_gen = PrintEmitter(cg)
        cg.string_gen = StringEmitter(cg)
    return cg


def _compile_source(source: str, use_emitters: bool = True, opt_level: int = 0) -> tuple[str, CodeGenerator]:
    parser = Parser()
    program = parser.parse(source.splitlines(True), validate=False)
    cg = _make_codegen(use_emitters=use_emitters, opt_level=opt_level)
    cg.global_attributes_map = parser.global_attributes_map
    asm_lines = cg.generate(program, is_kernel=False)
    return "\n".join(asm_lines), cg


# ======================================================================
# 1. PrintEmitter: Scalar Types (int, float, bool, string, complex)
# ======================================================================


class TestPrintEmitterScalars:
    def test_print_int_literal_and_color_mode(self):
        cg = _make_codegen()
        cg.print_gen.generate_print(PrintStatement(value=42, values=[42]))
        asm = "\n".join(cg.asm_code)
        assert "mov ax, 42" in asm
        assert "call print_number" in asm
        assert "call print_newline" in asm
        assert "print_number" in cg.used_functions

        cg_color = _make_codegen()
        cg_color.color_mode_active = True
        cg_color.print_gen.generate_print(PrintStatement(value=99, values=[99]))
        asm_color = "\n".join(cg_color.asm_code)
        assert "call int_to_string" in asm_color
        assert "call print_colored" in asm_color

    def test_print_float_literal_and_variable(self):
        asm_em, cg_em = _compile_source("x = 3.14\nprint(1.5)\nprint(x)\n", use_emitters=True)
        asm_orig, _ = _compile_source("x = 3.14\nprint(1.5)\nprint(x)\n", use_emitters=False)
        assert "call float_print" in asm_em
        assert "float_print" in cg_em.used_functions
        assert asm_em == asm_orig

    def test_print_booleans_and_conditions(self):
        src = (
            "flag = True\n"
            "other = False\n"
            "print(True, False, flag, other)\n"
            "print(5 > 3)\n"
        )
        asm_em, cg_em = _compile_source(src, use_emitters=True)
        asm_orig, _ = _compile_source(src, use_emitters=False)
        assert "True" in cg_em.strings
        assert "False" in cg_em.strings
        assert "call print_string" in asm_em
        assert asm_em == asm_orig

    def test_print_strings_and_concat(self):
        src = (
            'a = "hello"\n'
            'b = "world"\n'
            'print("static")\n'
            'print(a + " " + b)\n'
        )
        asm_em, _ = _compile_source(src, use_emitters=True)
        asm_orig, _ = _compile_source(src, use_emitters=False)
        assert "call print_string" in asm_em
        assert asm_em == asm_orig

    def test_print_fstring(self):
        fnode = FString(parts=["Welcome to ", Variable("name"), " v", Variable("ver"), "!"])
        stmt = PrintStatement(value=fnode, values=[fnode])

        cg_em = _make_codegen(use_emitters=True)
        cg_em.data_gen.get_variable("name", "string", 64)
        cg_em.data_gen.get_variable("ver", "number", 2)
        cg_em.print_gen.generate_print(stmt)

        cg_orig = _make_codegen(use_emitters=False)
        cg_orig.data_gen.get_variable("name", "string", 64)
        cg_orig.data_gen.get_variable("ver", "number", 2)
        cg_orig.print_gen.generate_print(stmt)

        asm_em = "\n".join(cg_em.asm_code)
        assert "call print_colored" in asm_em
        assert "print_colored" in cg_em.used_functions
        assert cg_em.asm_code == cg_orig.asm_code

    def test_print_complex_and_ternary(self):
        cg = _make_codegen()
        c_lit = ComplexLiteral(2.0, 3.0)
        cg.print_gen.generate_print(PrintStatement(value=c_lit, values=[c_lit]))
        tern = TernaryExpr(
            condition=Condition(left=10, operator=">", right=5),
            true_expr="yes",
            false_expr="no",
        )
        cg.print_gen.generate_print(PrintStatement(value=tern, values=[tern]))
        asm = "\n".join(cg.asm_code)
        assert "call print_string" in asm
        assert "yes" in cg.strings and "no" in cg.strings


# ======================================================================
# 2. PrintEmitter: Collections (list, tuple, dict, set, frozenset, range)
# ======================================================================


class TestPrintEmitterCollections:
    def test_print_lists_int_float_bool_string(self):
        src = (
            "nums = [10, 20, 30]\n"
            "flts = [1.5, 2.5]\n"
            "strs = ['a', 'b']\n"
            "mixed = [1, 2.5, True]\n"
            "print(nums)\n"
            "print(flts)\n"
            "print(strs)\n"
            "print(mixed)\n"
            "print([4, 5, 6])\n"
        )
        asm_em, _ = _compile_source(src, use_emitters=True)
        asm_orig, _ = _compile_source(src, use_emitters=False)
        assert "mov al, '['" in asm_em
        assert "mov al, ']'" in asm_em
        assert asm_em == asm_orig

    def test_print_tuples_single_and_multi(self):
        src = (
            "t1 = (42,)\n"
            "t2 = (1, 2, 3)\n"
            "print(t1)\n"
            "print(t2)\n"
            "print(('x', 'y'))\n"
        )
        asm_em, _ = _compile_source(src, use_emitters=True)
        asm_orig, _ = _compile_source(src, use_emitters=False)
        assert "mov al, '('" in asm_em
        assert "mov al, ')'" in asm_em
        assert "cmp cx, 1" in asm_em
        assert asm_em == asm_orig

    def test_print_dicts(self):
        src = (
            "d1 = {'a': 1, 'b': 2}\n"
            "d2 = {1: 'one', 2: 'two'}\n"
            "d3 = {'pi': 3.14, 'ok': True}\n"
            "print(d1)\n"
            "print(d2)\n"
            "print(d3)\n"
            "print({'k': 99})\n"
        )
        asm_em, _ = _compile_source(src, use_emitters=True)
        asm_orig, _ = _compile_source(src, use_emitters=False)
        assert "mov al, '{'" in asm_em
        assert "mov al, ':'" in asm_em
        assert "mov al, '}'" in asm_em
        assert asm_em == asm_orig

    def test_print_sets_frozensets_and_ranges(self):
        src = (
            "s = {1, 2, 3}\n"
            "fs = frozenset([4, 5])\n"
            "print(s)\n"
            "print(fs)\n"
            "print(range(5))\n"
            "print(range(1, 10, 2))\n"
        )
        asm_em, cg_em = _compile_source(src, use_emitters=True)
        asm_orig, _ = _compile_source(src, use_emitters=False)
        assert "set()" in cg_em.strings
        assert "frozenset()" in cg_em.strings
        assert "range(" in cg_em.strings
        assert asm_em == asm_orig

    def test_print_custom_sep_end_and_starred(self):
        src = (
            "arr = [1, 2, 3]\n"
            "print(10, 20, 30, sep=', ', end='!\\n')\n"
            "print('a', 'b', sep='\\n', end='')\n"
            "print(*arr, sep='-')\n"
        )
        asm_em, cg_em = _compile_source(src, use_emitters=True)
        asm_orig, _ = _compile_source(src, use_emitters=False)
        assert ", " in cg_em.strings
        assert "-" in cg_em.strings
        assert asm_em == asm_orig


# ======================================================================
# 3. StringEmitter: String Methods, Formatting, and Repeat
# ======================================================================


class TestStringEmitterMethods:
    def test_method_return_types_and_detection(self):
        cg = _make_codegen()
        se = cg.string_gen
        for m in ('startswith', 'endswith', 'isalpha', 'isdigit', 'isnumeric', 'isalnum', 'islower', 'isupper', 'isspace'):
            call = MethodCallExpr(object="abc", method_name=m, args=[])
            assert se.is_string_method_call(call)
            assert se.get_method_return_type(call) == 'bool'

        for m in ('lower', 'upper', 'title', 'capitalize', 'swapcase', 'strip', 'lstrip', 'rstrip', 'ljust', 'rjust', 'center', 'zfill', 'replace', 'join', 'format'):
            call = MethodCallExpr(object="abc", method_name=m, args=[])
            assert se.is_string_method_call(call)
            assert se.get_method_return_type(call) == 'string'

        for m in ('find', 'rfind', 'index', 'rindex', 'count'):
            call = MethodCallExpr(object="abc", method_name=m, args=["a"])
            assert se.get_method_return_type(call) == 'int'

        for m in ('split', 'rsplit', 'splitlines'):
            call = MethodCallExpr(object="a b", method_name=m, args=[])
            assert se.get_method_return_type(call) == 'array'

        for m in ('partition', 'rpartition'):
            call = MethodCallExpr(object="a=b", method_name=m, args=["="])
            assert se.get_method_return_type(call) == 'tuple'

        assert se.get_method_return_type(MethodCallExpr(object="abc", method_name="unknown_m", args=[])) is None
        assert not se.is_string_method_call(MethodCallExpr(object="abc", method_name="unknown_m", args=[]))

    @staticmethod
    def _run_both_string_emitters(fn):
        cg_em = _make_codegen(use_emitters=True)
        cg_orig = _make_codegen(use_emitters=False)
        for cg in (cg_em, cg_orig):
            cg.data_gen.get_variable("s", "string", 64)
            cg.current_var_types["s"] = "string"
            cg.data_gen.get_variable("n", "number", 2)
            cg.current_var_types["n"] = "int"
            cg.data_gen.get_variable("f", "float", 4)
            cg.current_var_types["f"] = "float"
            fn(cg)
        assert cg_em.asm_code == cg_orig.asm_code
        assert cg_em.used_functions == cg_orig.used_functions
        return "\n".join(cg_em.asm_code), cg_em

    def test_case_and_strip_methods(self):
        def _emit(cg):
            for m in ('upper', 'lower', 'title', 'capitalize', 'swapcase', 'strip', 'lstrip', 'rstrip'):
                cg.print_gen.generate_print(PrintStatement(value=MethodCallExpr(Variable("s"), m, [])))
            cg.print_gen.generate_print(PrintStatement(value=MethodCallExpr(Variable("s"), "strip", [" "])))

        asm_em, cg_em = self._run_both_string_emitters(_emit)
        assert {'string_upper', 'string_lower', 'string_case', 'string_trim', 'string_lstrip', 'string_rstrip'} <= cg_em.used_functions
        assert "call string_upper" in asm_em

    def test_padding_and_replace_methods(self):
        def _emit(cg):
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "ljust", [6, "."]), "si")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "rjust", [6]), "si")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "center", [6, "*"]), "bx")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "zfill", [5]), "si")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "replace", ["a", "o", 2]), "si")

        asm_em, cg_em = self._run_both_string_emitters(_emit)
        assert {'string_pad', 'string_replace', 'len_string'} <= cg_em.used_functions
        assert "call string_replace" in asm_em

    def test_search_count_and_affix_methods(self):
        def _emit(cg):
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "find", ["o"]), "ax")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "rfind", ["o", 1, 9]), "bx")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "index", ["world"]), "ax")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "rindex", ["l"]), "ax")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "count", ["l"]), "ax")
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "startswith", ["he"]), "ax")
            cg.string_gen.generate_string_method_call(
                MethodCallExpr(Variable("s"), "endswith", [TupleLiteral(["ld", "xyz"])]), "ax"
            )
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "startswith", ["lo", 3, 6]), "cx")

        asm_em, cg_em = self._run_both_string_emitters(_emit)
        assert {'string_find', 'string_startswith', 'string_endswith'} <= cg_em.used_functions
        assert "call string_find" in asm_em

    def test_character_classification_methods(self):
        def _emit(cg):
            for m in ('isalpha', 'isdigit', 'isnumeric', 'isalnum', 'islower', 'isupper', 'isspace'):
                cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), m, []), "ax")

        asm_em, cg_em = self._run_both_string_emitters(_emit)
        assert "string_ctype" in cg_em.used_functions
        assert "call string_isdigit" in asm_em

    def test_split_partition_join_and_repeat(self):
        def _emit(cg):
            cg.string_gen.generate_split_to_var("parts", MethodCallExpr(Variable("s"), "split", [","]))
            cg.string_gen.generate_string_method_call(MethodCallExpr(Variable("s"), "splitlines", []), "si")
            cg.string_gen.generate_partition_to_var("p1", MethodCallExpr(Variable("s"), "partition", [","]))
            cg.string_gen.generate_partition_to_var("p2", MethodCallExpr(Variable("s"), "rpartition", [","]))
            cg.string_gen.generate_join(MethodCallExpr("-", "join", [ArrayLiteral(["1", "2", "3"])]), "si")
            cg.string_gen.generate_join(MethodCallExpr(":", "join", [Variable("s")]), "si")
            cg.string_gen.generate_string_repeat(Expression(Variable("s"), "*", 3), "si")

        asm_em, cg_em = self._run_both_string_emitters(_emit)
        assert {'split_string', 'string_repeat'} <= cg_em.used_functions
        assert "call split_string_ex" in asm_em

    def test_format_spec_format_method_and_percent_formatting(self):
        def _emit(cg):
            cg.string_gen.generate_format_spec(Variable("n"), ">8d", "si")
            cg.string_gen.generate_format_spec(Variable("n"), ",d", "si")
            cg.string_gen.generate_format_spec(Variable("f"), ".2f", "si")
            cg.string_gen.generate_format_spec(Variable("f"), ".2e", "si")
            cg.string_gen.generate_format_spec(Variable("s"), ".3s", "si")
            cg.string_gen.generate_format_method(
                MethodCallExpr("val={0}, name={name}", "format", [Variable("n"), KeywordArgument("name", Variable("s"))]),
                "si",
            )
            cg.string_gen.generate_percent_format(
                Expression("num=%05d, str=%s", "%", TupleLiteral([Variable("n"), Variable("s")])),
                "si",
            )

        asm_em, cg_em = self._run_both_string_emitters(_emit)
        assert {'string_format', 'int_to_string'} <= cg_em.used_functions
        assert "call string_fmt_float" in asm_em
