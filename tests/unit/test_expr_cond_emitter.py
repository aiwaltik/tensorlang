# tests/unit/test_expr_cond_emitter.py
import pytest

from tensorlang.ast import (
    ArrayAccess, ArrayLiteral, AttributeAccess, BooleanLiteral, ComplexLiteral,
    Condition, DictLiteral, Expression, FloatLiteral, FString, FunctionCall,
    LogicalCondition, MethodCallExpr, SetLiteral, StringConcat, TernaryExpr,
    TupleLiteral, Variable
)
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.codegen.cond_emitter import (
    ConditionEmitter, ConditionGenerator,
    _FLOAT_REL_JUMP_TABLE, _INT_FALSE_JUMP_TABLE, _LEX_FALSE_JUMP_TABLE
)
from tensorlang.codegen.expr_emitter import (
    ExpressionEmitter, ExpressionGenerator
)
from tensorlang.frontend.parser.condition_parser import ConditionParser
from tensorlang.semantics.types import (
    ARRAY_TYPE, BOOL_TYPE, CHAR_TYPE, COMPLEX_TYPE, DICT_TYPE, FLOAT_TYPE,
    FROZENSET_TYPE, INT_TYPE, NONE_TYPE, RANGE_TYPE, SET_TYPE, STR_PTR_TYPE,
    STRING_TYPE, TUPLE_TYPE, UNKNOWN_TYPE, TensorType, TypeKind
)


def make_codegen(has_exceptions: bool = False) -> CodeGenerator:
    cg = CodeGenerator()
    cg.has_exceptions = has_exceptions
    cg.expr_gen = ExpressionEmitter(cg)
    cg.cond_gen = ConditionEmitter(cg)
    return cg


def asm_lines(cg: CodeGenerator) -> list[str]:
    return [line.strip() for line in cg.asm_code if line.strip()]


def asm_text(cg: CodeGenerator) -> str:
    return "\n".join(cg.asm_code)


class TestDropInAliasesAndTables:
    def test_aliases_match_classes(self):
        assert ExpressionGenerator is ExpressionEmitter
        assert ConditionGenerator is ConditionEmitter

    def test_dispatch_tables_populated(self):
        assert set(ExpressionEmitter._INT_BINOP_TABLE.keys()) == {'+', '-', '*'}
        assert set(ExpressionEmitter._BITWISE_OP_TABLE.keys()) == {'&', '|', '^'}
        assert set(ExpressionEmitter._FLOAT_BINOP_RUNTIME_MAP.keys()) == {'+', '-', '*', '/', '//'}
        assert set(_INT_FALSE_JUMP_TABLE.keys()) == {'==', '!=', '>', '<', '>=', '<=', 'is', 'is not'}
        assert set(_LEX_FALSE_JUMP_TABLE.keys()) == {'<', '<=', '>', '>='}
        assert set(_FLOAT_REL_JUMP_TABLE.keys()) == {'>', '<', '>=', '<='}


class TestEvalTypePrecedence:
    @pytest.mark.parametrize(
        "tensor_type,expected",
        [
            (INT_TYPE, 'int'),
            (FLOAT_TYPE, 'float'),
            (BOOL_TYPE, 'bool'),
            (STRING_TYPE, 'string'),
            (STR_PTR_TYPE, 'str_ptr'),
            (CHAR_TYPE, 'char'),
            (COMPLEX_TYPE, 'complex'),
            (RANGE_TYPE, 'range'),
            (ARRAY_TYPE, 'array'),
            (TUPLE_TYPE, 'tuple'),
            (SET_TYPE, 'set'),
            (FROZENSET_TYPE, 'frozenset'),
            (DICT_TYPE, 'dict'),
            (TensorType.array(FLOAT_TYPE), 'array'),
            (TensorType.dict(INT_TYPE, STRING_TYPE), 'dict'),
            (TensorType.object("Point"), 'object:Point'),
        ],
    )
    def test_eval_type_tensor_type_takes_precedence(self, tensor_type, expected):
        cg = make_codegen()
        node = Variable("x")
        node.eval_type = tensor_type
        assert cg.expr_gen._get_expr_type(node) == expected

    def test_eval_type_legacy_string_support(self):
        cg = make_codegen()
        node = Variable("x")
        node.eval_type = "number"
        assert cg.expr_gen._get_expr_type(node) == "int"

        node2 = Variable("y")
        node2.eval_type = "float"
        assert cg.expr_gen._get_expr_type(node2) == "float"

    def test_eval_type_unknown_or_none_falls_back_to_structural(self):
        cg = make_codegen()
        fnode = FloatLiteral.from_float(2.5)
        fnode.eval_type = UNKNOWN_TYPE
        assert cg.expr_gen._get_expr_type(fnode) == 'float'

        snode = StringConcat("a", "b")
        snode.eval_type = NONE_TYPE
        assert cg.expr_gen._get_expr_type(snode) == 'string'

    def test_condition_emitter_uses_eval_type(self):
        cg = make_codegen()
        v_fl = Variable("unregistered_float")
        v_fl.eval_type = FLOAT_TYPE
        assert cg.cond_gen._is_32bit(v_fl) is True

        v_str = Variable("unregistered_str")
        v_str.eval_type = STRING_TYPE
        assert cg.cond_gen._is_string_operand(v_str) is True


class TestIntegerAndBitwiseCodegen:
    @pytest.mark.parametrize(
        "op,expected_ins,expected_ins32",
        [
            ('+', ["add ax, bx"], ["add ax, bx", "adc dx, cx"]),
            ('-', ["sub ax, bx"], ["sub ax, bx", "sbb dx, cx"]),
            ('*', ["imul bx"], ["imul bx"]),
            ('&', ["and ax, bx"], ["and ax, bx", "cwd"]),
            ('|', ["or ax, bx"], ["or ax, bx", "cwd"]),
            ('^', ["xor ax, bx"], ["xor ax, bx", "cwd"]),
        ],
    )
    def test_int_and_bitwise_table_ops(self, op, expected_ins, expected_ins32):
        # 16-bit fast path emits compact AX/BX instructions without redundant 32-bit DX:CX scaffolding
        cg = make_codegen()
        expr = Expression(10, op, 3)
        cg.expr_gen.generate_expression(expr)
        lines = asm_lines(cg)
        for ins in expected_ins:
            assert ins in lines

        # Wide 32-bit operands use full DX:AX / CX:BX arithmetic
        cg32 = make_codegen()
        v32 = cg32.data_gen.get_variable("w32", "number", 4)
        v32["is_int32"] = True
        expr32 = Expression(Variable("w32"), op, Expression(1, '+', 2))
        cg32.expr_gen.generate_expression(expr32)
        lines32 = asm_lines(cg32)
        for ins in expected_ins32:
            assert ins in lines32

    def test_floor_division_python_semantics(self):
        cg = make_codegen(has_exceptions=True)
        expr = Expression(-7, '//', 2)
        cg.expr_gen.generate_expression(expr)
        text = asm_text(cg)
        # Verifies zero-check, signed idiv, and floor adjustment (xor cx, bx -> dec ax when signs differ and dx != 0)
        assert "test bx, bx" in text
        assert "idiv bx" in text
        assert "test dx, dx" in text
        assert "xor cx, bx" in text
        assert "dec ax" in text

    def test_modulo_python_floor_semantics(self):
        cg = make_codegen(has_exceptions=True)
        expr = Expression(-7, '%', 3)
        cg.expr_gen.generate_expression(expr)
        text = asm_text(cg)
        assert "test bx, bx" in text
        assert "idiv bx" in text
        assert "test dx, dx" in text
        assert "xor cx, bx" in text
        assert "add dx, bx" in text
        assert "mov ax, dx" in text

    def test_integer_power_loop(self):
        cg = make_codegen()
        expr = Expression(2, '**', 8)
        cg.expr_gen.generate_expression(expr)
        text = asm_text(cg)
        assert "mov cx, bx" in text
        assert "mov bx, ax" in text
        assert "mov ax, 1" in text
        assert "imul bx" in text
        assert "dec cx" in text

    def test_negative_integer_power_promotes_to_float(self):
        cg = make_codegen()
        expr = Expression(2, '**', -2)
        assert cg.expr_gen._get_expr_type(expr) == 'float'
        cg.expr_gen.generate_expression(expr)
        text = asm_text(cg)
        assert "call float_mul" in text
        assert "call float_div" in text

    @pytest.mark.parametrize(
        "op,rhs,expected16,expected32",
        [
            ('>>', 1, ["shrd ax, dx, 1", "sar dx, 1"], ["shrd ax, dx, 1", "sar dx, 1"]),
            ('>>', 8, ["shrd ax, dx, 8", "sar dx, 8"], ["shrd ax, dx, 8", "sar dx, 8"]),
            ('>>', 3, ["shrd ax, dx, 3", "sar dx, 3"], ["shrd ax, dx, 3", "sar dx, 3"]),
            ('<<', 1, ["shl ax, 1"], ["shld dx, ax, 1", "shl ax, 1"]),
            ('<<', 4, ["shl ax, 4"], ["shld dx, ax, 4", "shl ax, 4"]),
            ('<<', 16, ["xor ax, ax"], ["mov cl, 16", "shld dx, ax, cl", "shl ax, cl"]),
        ],
    )
    def test_bitwise_shifts_immediate_and_dynamic(self, op, rhs, expected16, expected32):
        cg = make_codegen()
        expr = Expression(16, op, rhs)
        cg.expr_gen.generate_expression(expr)
        lines = asm_lines(cg)
        for ins in expected16:
            assert ins in lines

        cg32 = make_codegen()
        v32 = cg32.data_gen.get_variable("w32", "number", 4)
        v32["is_int32"] = True
        expr32 = Expression(Variable("w32"), op, rhs)
        cg32.expr_gen.generate_expression(expr32)
        lines32 = asm_lines(cg32)
        for ins in expected32:
            assert ins in lines32

        cg_dyn = make_codegen()
        cg_dyn.data_gen.get_variable("s", "number", 2)
        cg_dyn.expr_gen.generate_expression(Expression(16, op, Variable("s")))
        dyn_lines = asm_lines(cg_dyn)
        assert "mov cl, bl" in dyn_lines or "mov cx, ax" in dyn_lines


class TestFloatAndComplexCodegen:
    @pytest.mark.parametrize(
        "op,expected_snippet",
        [
            ('+', "add ax, bx\n    adc dx, cx"),
            ('-', "sub ax, bx\n    sbb dx, cx"),
            ('*', "call float_mul"),
            ('/', "call float_div"),
            ('//', "call float_div\n    xor ax, ax"),
            ('%', "call float_div\n    xor ax, ax\n    pop bx\n    pop cx\n    call float_mul"),
            ('**', "call float_mul"),
        ],
    )
    def test_float_binary_ops(self, op, expected_snippet):
        cg = make_codegen(has_exceptions=(op in ('/', '//')))
        expr = Expression(FloatLiteral.from_float(3.5), op, FloatLiteral.from_float(1.5))
        assert cg.expr_gen._get_expr_type(expr) == 'float'
        cg.expr_gen.generate_expression(expr)
        text = asm_text(cg)
        assert expected_snippet in text
        if op in ('/', '//'):
            assert "or si, cx" in text

    def test_load_float_operand_registers_and_coercion(self):
        cg = make_codegen()
        cg.expr_gen._load_float_operand(FloatLiteral.from_float(1.5), 'dx:ax')
        cg.expr_gen._load_float_operand(5, 'cx:bx')
        lines = asm_lines(cg)
        assert "mov ax, 32768" in lines
        assert "mov dx, 1" in lines
        assert "mov bx, 0" in lines
        assert "mov cx, 5" in lines

    @pytest.mark.parametrize("op", ['+', '-', '*', '/', '**', '<<'])
    def test_complex_operations(self, op):
        cg = make_codegen()
        c1 = ComplexLiteral(2.0, 3.0)
        c2 = 2 if op in ('**', '<<') else ComplexLiteral(1.0, -1.0)
        expr = Expression(c1, op, c2)
        assert cg.expr_gen._get_expr_type(expr) == 'complex'
        cg.expr_gen.generate_expression(expr)
        text = asm_text(cg)
        if op in ('*', '**'):
            assert "call float_mul" in text
        elif op == '/':
            assert "call float_mul" in text
            assert "call float_div" in text
        elif op == '+':
            assert "add ax," in text and "add bx," in text
        elif op == '-':
            assert "sub ax," in text and "sub bx," in text
        elif op == '<<':
            assert "add ax, ax" in text and "adc cx, cx" in text


class TestShortCircuitLogicalConditions:
    def test_short_circuit_and_or_not(self):
        cg = make_codegen()
        c1 = Condition(Variable("a"), '>', 0)
        c2 = Condition(Variable("b"), '<', 10)
        cg.data_gen.get_variable("a", "number", 2)
        cg.data_gen.get_variable("b", "number", 2)

        # a > 0 and b < 10 -> both jump to false_label
        and_cond = LogicalCondition(c1, 'and', c2)
        cg.cond_gen.generate_condition_check(and_cond, ".lbl_false")
        and_lines = asm_lines(cg)
        assert and_lines.count("jle .lbl_false") == 1
        assert and_lines.count("jge .lbl_false") == 1

        # a > 0 or b < 10 -> first jumps to .or_true_<id> when true, second jumps to .lbl_false when false
        cg_or = make_codegen()
        cg_or.data_gen.get_variable("a", "number", 2)
        cg_or.data_gen.get_variable("b", "number", 2)
        or_cond = LogicalCondition(c1, 'or', c2)
        cg_or.cond_gen.generate_condition_check(or_cond, ".lbl_false")
        or_text = asm_text(cg_or)
        assert ".or_next_" in or_text
        assert ".or_true_" in or_text
        assert "jge .lbl_false" in or_text

        # not (a > 0) -> jumps to .lbl_false when a > 0 is TRUE (i.e. falls through when a <= 0)
        cg_not = make_codegen()
        cg_not.data_gen.get_variable("a", "number", 2)
        not_cond = LogicalCondition(c1, 'not', None)
        cg_not.cond_gen.generate_condition_check(not_cond, ".lbl_false")
        not_text = asm_text(cg_not)
        assert ".not_false_" in not_text
        assert "jmp .lbl_false" in not_text

    def test_condition_parser_not_inverted_condition(self):
        cg = make_codegen()
        cg.data_gen.get_variable("x", "number", 2)
        parsed = ConditionParser(None).parse_condition("not x == 5")
        assert parsed.operator == '!='
        cg.cond_gen.generate_condition_check(parsed, ".false_target")
        text = asm_text(cg)
        assert "je .false_target" in text

        cg2 = make_codegen()
        cg2.data_gen.get_variable("x", "number", 2)
        inv_cond = Condition(Variable("x"), "==", 5)
        inv_cond.inverted = True
        cg2.cond_gen.generate_condition_check(inv_cond, ".false_target")
        text2 = asm_text(cg2)
        assert ".inv_false_" in text2
        assert "jmp .false_target" in text2

    def test_ord_range_peephole_in_and_chain(self):
        cg = make_codegen()
        cg.data_gen.get_variable("ch", "string", 64)
        c_low = Condition(FunctionCall(None, 'ord', [Variable("ch")]), '>=', 48)
        c_high = Condition(FunctionCall(None, 'ord', [Variable("ch")]), '<=', 57)
        cond = LogicalCondition(c_low, 'and', c_high)
        cg.cond_gen.generate_condition_check(cond, ".not_digit")
        text = asm_text(cg)
        assert "call string_isdigit" in text
        assert "jne .not_digit" in text


class TestComparisonsAndMembership:
    @pytest.mark.parametrize(
        "op,expected_fn,expected_jump",
        [
            ('==', 'strcmp', 'jnz .str_false'),
            ('!=', 'strcmp', 'jz .str_false'),
            ('<', 'strcmp_lex', 'jge .str_false'),
            ('<=', 'strcmp_lex', 'jg .str_false'),
            ('>', 'strcmp_lex', 'jle .str_false'),
            ('>=', 'strcmp_lex', 'jl .str_false'),
        ],
    )
    def test_string_comparisons(self, op, expected_fn, expected_jump):
        cg = make_codegen()
        cond = Condition("alpha", op, "beta")
        cg.cond_gen.generate_condition_check(cond, ".str_false")
        lines = asm_lines(cg)
        assert f"call {expected_fn}" in lines
        assert expected_jump in lines

    @pytest.mark.parametrize(
        "op", ['==', '!=', '<', '<=', '>', '>=']
    )
    def test_float_comparisons(self, op):
        cg = make_codegen()
        cond = Condition(FloatLiteral.from_float(1.25), op, FloatLiteral.from_float(2.5))
        cg.cond_gen.generate_condition_check(cond, ".flt_false")
        lines = asm_lines(cg)
        assert "cmp dx, cx" in lines
        assert "cmp ax, bx" in lines

    def test_string_in_and_not_in(self):
        cg = make_codegen()
        cg.cond_gen.generate_condition_check(Condition("el", "in", "hello"), ".sub_false")
        text_in = asm_text(cg)
        assert ".in_str_outer_" in text_in
        assert "jmp .sub_false" in text_in

        cg_not = make_codegen()
        cg_not.cond_gen.generate_condition_check(Condition("xy", "not in", "hello"), ".sub_false")
        text_notin = asm_text(cg_not)
        assert "jmp .sub_false" in text_notin

    def test_list_and_set_in_check(self):
        cg = make_codegen()
        arr_info = cg.data_gen.get_variable("nums", "array", 2)
        arr_info['label'] = 'arr_nums'
        arr_info['element_type'] = 'number'
        arr_info['element_size'] = 2
        cg.cond_gen.generate_condition_check(Condition(42, "in", Variable("nums")), ".arr_false")
        text = asm_text(cg)
        assert "mov cx, [arr_nums]" in text
        assert "jmp .arr_false" in text

        # Inline literal membership materializes temporary collection
        cg_lit = make_codegen()
        cg_lit.cond_gen.generate_condition_check(
            Condition(2, "in", SetLiteral([1, 2, 3])), ".set_false"
        )
        assert "jmp .set_false" in asm_text(cg_lit)

    def test_dict_in_check_int_and_string_keys(self):
        cg = make_codegen()
        d_info = cg.data_gen.get_variable("d", "dict", 2)
        d_info['label'] = 'dict_d'
        d_info['key_type'] = 'string'
        d_info['key_size'] = 64
        cg.cond_gen.generate_condition_check(Condition("k", "in", Variable("d")), ".dict_false")
        text = asm_text(cg)
        assert "mov cx, [dict_d]" in text
        assert "call strcmp" in text
        assert "jmp .dict_false" in text

    def test_range_in_check(self):
        cg = make_codegen()
        r_call = FunctionCall(None, 'range', [0, 10, 2])
        cg.cond_gen.generate_condition_check(Condition(4, "in", r_call), ".rng_false")
        text = asm_text(cg)
        assert ".rng_false" in text
