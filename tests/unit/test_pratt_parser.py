# tests/unit/test_pratt_parser.py
import os
import pytest
from tensorlang.ast import (
    Expression, Variable, ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral,
    ArrayAccess, StringConcat, FunctionCall, MethodCallExpr, FloatLiteral,
    ModuleAttribute, FString, AttributeAccess, ObjectInstantiation,
    BooleanLiteral, ComplexLiteral, LambdaExpr, Condition, LogicalCondition,
    StarredArg, DoubleStarredArg, SliceExpr, CompClause, ListComp, DictComp,
    TernaryExpr, KeywordArgument
)
from tensorlang.frontend.parser.base_parser import Parser
from tensorlang.frontend.parser.pratt_expr_parser import (
    PrattExpressionParser, ExpressionParser,
    parse_string_literal, parse_concatenated_strings, parse_complex
)

_PRATT_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', '..', 'tensorlang', 'frontend', 'parser', 'pratt_expr_parser.py')
)


@pytest.fixture
def parser():
    base = Parser()
    pratt = PrattExpressionParser(base)
    base.expression_parser = pratt
    base.statement_parser.expression_parser = pratt
    base.condition_parser.expression_parser = pratt
    return pratt


@pytest.fixture
def standalone_parser():
    return PrattExpressionParser()


class TestArithmeticAndBitwisePrecedence:
    def test_mul_over_add(self, parser):
        node = parser.parse_expression("1 + 2 * 3")
        assert node == Expression(1, '+', Expression(2, '*', 3))

    def test_left_associativity_subtraction_and_division(self, parser):
        node = parser.parse_expression("10 - 3 - 2")
        assert node == Expression(Expression(10, '-', 3), '-', 2)

        div_node = parser.parse_expression("20 // 5 * 2")
        assert div_node == Expression(Expression(20, '//', 5), '*', 2)

    def test_right_associativity_power(self, parser):
        node = parser.parse_expression("2 ** 3 ** 2")
        assert node == Expression(2, '**', Expression(3, '**', 2))

    def test_full_bitwise_and_arithmetic_hierarchy(self, parser):
        # Precedence: | < ^ < & < (<<, >>) < (+, -) < (*, //, /, %) < **
        node = parser.parse_expression("a | b ^ c & d << 1 + 2 * 3 ** 4")
        expected = Expression(
            Variable('a'), '|',
            Expression(
                Variable('b'), '^',
                Expression(
                    Variable('c'), '&',
                    Expression(
                        Variable('d'), '<<',
                        Expression(
                            1, '+',
                            Expression(2, '*', Expression(3, '**', 4))
                        )
                    )
                )
            )
        )
        assert node == expected

    def test_parentheses_override_precedence(self, parser):
        node = parser.parse_expression("(1 + 2) * (3 + 4)")
        assert node == Expression(Expression(1, '+', 2), '*', Expression(3, '+', 4))

    def test_unary_operators(self, parser):
        assert parser.parse_expression("-x") == Expression(0, '-', Variable('x'))
        assert parser.parse_expression("~x") == Expression(-1, '^', Variable('x'))
        assert parser.parse_expression("+x") == Variable('x')
        assert parser.parse_expression("-(a + b)") == Expression(0, '-', Expression(Variable('a'), '+', Variable('b')))


class TestChainedComparisonsAndLogicalOps:
    def test_chained_comparison_numeric(self, parser):
        node = parser.parse_expression("1 < x < 10")
        assert node == LogicalCondition(
            left=Condition(1, '<', Variable('x')),
            operator='and',
            right=Condition(Variable('x'), '<', 10),
        )

    def test_chained_comparison_variables(self, parser):
        node = parser.parse_expression("a < b < c")
        assert node == LogicalCondition(
            left=Condition(Variable('a'), '<', Variable('b')),
            operator='and',
            right=Condition(Variable('b'), '<', Variable('c')),
        )

    def test_three_way_chained_comparison_with_expressions(self, parser):
        node = parser.parse_expression("0 <= x + 1 < y * 2 == 10")
        expected = LogicalCondition(
            left=LogicalCondition(
                left=Condition(0, '<=', Expression(Variable('x'), '+', 1)),
                operator='and',
                right=Condition(Expression(Variable('x'), '+', 1), '<', Expression(Variable('y'), '*', 2)),
            ),
            operator='and',
            right=Condition(Expression(Variable('y'), '*', 2), '==', 10),
        )
        assert node == expected

    def test_in_not_in_is_is_not(self, parser):
        assert parser.parse_expression("x in arr") == Condition(Variable('x'), 'in', Variable('arr'))
        assert parser.parse_expression("x not in arr") == Condition(Variable('x'), 'not in', Variable('arr'))
        assert parser.parse_expression("x is None") == Condition(Variable('x'), '==', Variable('None'))
        assert parser.parse_expression("x is not None") == Condition(Variable('x'), '!=', Variable('None'))

    def test_logical_or_and_not_precedence(self, parser):
        node = parser.parse_expression("a == 1 or b == 2 and not c == 3")
        assert isinstance(node, LogicalCondition)
        assert node.operator == 'or'
        assert node.left == Condition(Variable('a'), '==', 1)
        assert isinstance(node.right, LogicalCondition)
        assert node.right.operator == 'and'
        assert node.right.left == Condition(Variable('b'), '==', 2)
        assert node.right.right == Condition(Variable('c'), '!=', 3)
        assert getattr(node.right.right, 'raw_not_op', None) == '=='

    def test_short_circuit_literals(self, parser):
        assert parser.parse_expression('4 or "w"') == 4
        assert parser.parse_expression('0 or "w"') == "w"
        assert parser.parse_expression('0 and "w"') == 0
        assert parser.parse_expression('4 and "w"') == "w"


class TestComprehensions:
    def test_list_comprehension_with_condition(self, parser):
        node = parser.parse_expression("[x*2 for x in arr if x > 0]")
        assert node == ListComp(
            element=Expression(Variable('x'), '*', 2),
            clauses=[
                CompClause(
                    target='x',
                    iterable=Variable('arr'),
                    conditions=[Condition(Variable('x'), '>', 0)],
                )
            ],
            comp_type='list',
        )

    def test_dict_comprehension_with_unpacking(self, parser):
        node = parser.parse_expression("{k: v for k, v in pairs}")
        assert node == DictComp(
            key=Variable('k'),
            value=Variable('v'),
            clauses=[
                CompClause(
                    target=['k', 'v'],
                    iterable=Variable('pairs'),
                    conditions=[],
                )
            ],
        )

    def test_set_and_tuple_comprehensions(self, parser):
        set_comp = parser.parse_expression("{x + 1 for x in items}")
        assert set_comp == ListComp(
            element=Expression(Variable('x'), '+', 1),
            clauses=[CompClause(target='x', iterable=Variable('items'), conditions=[])],
            comp_type='set',
        )

        tup_comp = parser.parse_expression("(x for x in items)")
        assert tup_comp == ListComp(
            element=Variable('x'),
            clauses=[CompClause(target='x', iterable=Variable('items'), conditions=[])],
            comp_type='tuple',
        )


class TestSlicesTernaryLambdaFStringsAndCalls:
    def test_slices(self, parser):
        assert parser.parse_expression("a[1:5:2]") == SliceExpr(object='a', start=1, stop=5, step=2)
        assert parser.parse_expression("a[:5]") == SliceExpr(object='a', start=None, stop=5, step=None)
        assert parser.parse_expression("a[1:]") == SliceExpr(object='a', start=1, stop=None, step=None)
        assert parser.parse_expression("a[::2]") == SliceExpr(object='a', start=None, stop=None, step=2)
        assert parser.parse_expression("a[:]") == SliceExpr(object='a', start=None, stop=None, step=None)

    def test_ternary_expressions(self, parser):
        node = parser.parse_expression("a if cond else b")
        assert node == TernaryExpr(
            true_expr=Variable('a'),
            condition=Variable('cond'),
            false_expr=Variable('b'),
        )

        cond_tern = parser.parse_expression("x * 2 if x > 0 else 0")
        assert cond_tern == TernaryExpr(
            true_expr=Expression(Variable('x'), '*', 2),
            condition=Condition(Variable('x'), '>', 0),
            false_expr=0,
        )

    def test_lambda_expressions(self, parser):
        lam = parser.parse_expression("lambda x, y=1: x + y")
        assert lam == LambdaExpr(
            params=['x', 'y'],
            body=Expression(Variable('x'), '+', Variable('y')),
            defaults={'y': 1},
        )
        assert parser.parse_expression("lambda: 42") == LambdaExpr(params=[], body=42, defaults={})

    def test_fstrings(self, standalone_parser):
        fstr = standalone_parser.parse_expression('f"hello {name}, val={x + 1}"')
        assert fstr == FString(
            parts=['hello ', Variable('name'), ', val=', Expression(Variable('x'), '+', 1)]
        )

        bin_fstr = standalone_parser.parse_expression('f"bits={n:0b}"')
        assert bin_fstr == FString(
            parts=['bits=', FunctionCall(module=None, function='__format_bin__', args=[Variable('n')])]
        )

    def test_nested_calls_and_attributes_and_subscripts(self, standalone_parser):
        node = standalone_parser.parse_expression("obj.method(1, k=2)[0]")
        assert node == ArrayAccess(
            array=MethodCallExpr(
                object=Variable('obj'),
                method_name='method',
                args=[1, KeywordArgument(name='k', value=2)],
            ),
            index=0,
        )

        attr_chain = standalone_parser.parse_expression("obj.method(1, k=2)[0].attr")
        assert attr_chain == AttributeAccess(object=node, attribute='attr')

    def test_literals_and_type_inference(self, parser):
        assert parser.parse_expression("0xFF") == 255
        assert parser.parse_expression("0b1010") == 10
        assert parser.parse_expression("0o17") == 15
        assert parser.parse_expression("1+2j") == ComplexLiteral(real=1.0, imag=2.0)
        assert parser.parse_expression("True") == BooleanLiteral(True)
        assert parse_string_literal('"hello " "world"') == "hello world"
        assert parse_complex("3.5j") == ComplexLiteral(real=0.0, imag=3.5)

        assert parser.infer_type(parser.parse_expression("1 < x < 10")) == 'bool'
        assert parser.infer_type(parser.parse_expression("[1, 2, 3]")) == 'array:number'
        assert parser.infer_type(parser.parse_expression('["a", "b"]')) == 'array:string'

    def test_line_count_reduction_and_alias(self):
        assert ExpressionParser is PrattExpressionParser
        with open(_PRATT_PATH, 'r', encoding='utf-8') as f:
            line_count = sum(1 for _ in f)
        # Must reduce 1,320-line boilerplate by >60% (< 540 lines)
        assert line_count < 540
