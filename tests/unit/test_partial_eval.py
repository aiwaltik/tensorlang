import math
from decimal import Decimal
import pytest

from tensorlang.ast import (
    ArrayAccess,
    ArrayAssignment,
    ArrayLiteral,
    AssignmentStatement,
    AttributeAccess,
    BooleanLiteral,
    ClassDefStatement,
    Condition,
    DelStatement,
    DictLiteral,
    DoubleStarredArg,
    Expression,
    FString,
    FloatLiteral,
    ForStatement,
    FunctionCall,
    FunctionDefStatement,
    IfStatement,
    ImportStatement,
    KeywordArgument,
    MethodCallExpr,
    ModuleAttribute,
    PrintStatement,
    RaiseStatement,
    SetLiteral,
    SliceExpr,
    StarredArg,
    TupleLiteral,
    UnpackAssignment,
    Variable,
)
from tensorlang.frontend.parser import Parser
from tensorlang.semantics.desugar_pkg.partial_eval import PartialEvalMixin
from tensorlang.semantics.desugar_pkg.stdlib_lowering import StdlibLoweringMixin, _Chapter6Rewriter
from tensorlang.semantics.string_engine import StringEngine


class DummyHarness(PartialEvalMixin, StdlibLoweringMixin):
    """Test harness combining PartialEvalMixin and StdlibLoweringMixin."""

    def __init__(self) -> None:
        self.temp_counter = 0
        self.known_collections = {}
        self.top_level_funcs = {}
        self.lifted_functions = []
        self.classes = {}
        self.class_attrs = {}
        self.class_methods = {}
        self.class_properties = {}
        self.class_bases = {}
        self.dataclass_fields = {}
        self.module_aliases = {}
        self.from_imports = {}
        self.wildcard_modules = []
        self.user_defined_Class_and_func_names = set()
        self.current_locale = ""
        self.sched_queues = {}
        self.sched_cancelled = set()
        self.sched_seq = 0
        self.has_os_imports = False
        self.string_engine = StringEngine(self)


def parse_stmts(code: str):
    return Parser().parse(code.strip().splitlines()).statements


class TestMathPartialEval:
    def test_classic_math_functions(self):
        h = DummyHarness()
        cols = {}

        _, res = h._desugar_expr(FunctionCall(module='math', function='sqrt', args=[16]), cols)
        assert isinstance(res, FloatLiteral)
        assert res.to_float() == pytest.approx(4.0)

        _, res = h._desugar_expr(FunctionCall(module='math', function='pow', args=[2, 5]), cols)
        assert isinstance(res, FloatLiteral)
        assert res.to_float() == pytest.approx(32.0)

        _, res = h._desugar_expr(FunctionCall(module='math', function='ceil', args=[FloatLiteral.from_float(3.2)]), cols)
        assert res == 4

        _, res = h._desugar_expr(FunctionCall(module='math', function='floor', args=[FloatLiteral.from_float(3.8)]), cols)
        assert res == 3

        _, res = h._desugar_expr(FunctionCall(module='math', function='factorial', args=[5]), cols)
        assert res == 120

        _, res = h._desugar_expr(FunctionCall(module='math', function='gcd', args=[48, 18]), cols)
        assert res == 6

        _, res = h._desugar_expr(FunctionCall(module='math', function='lcm', args=[12, 18]), cols)
        assert res == 36

        _, res = h._desugar_expr(FunctionCall(module='math', function='isqrt', args=[17]), cols)
        assert res == 4

    def test_enhanced_whitelist_math_functions(self):
        h = DummyHarness()
        cols = {}

        # hypot(3, 4) -> 5.0
        _, res = h._desugar_expr(FunctionCall(module='math', function='hypot', args=[3, 4]), cols)
        assert isinstance(res, FloatLiteral)
        assert res.to_float() == pytest.approx(5.0)

        # copysign(5, -2) -> -5.0
        _, res = h._desugar_expr(FunctionCall(module='math', function='copysign', args=[5, -2]), cols)
        assert isinstance(res, FloatLiteral)
        assert res.to_float() == pytest.approx(-5.0)

        # fmod(7.5, 2.5) -> 0.0
        _, res = h._desugar_expr(
            FunctionCall(module='math', function='fmod', args=[FloatLiteral.from_float(7.5), FloatLiteral.from_float(2.5)]),
            cols,
        )
        assert isinstance(res, FloatLiteral)
        assert res.to_float() == pytest.approx(0.0)

        # ldexp(1.5, 3) -> 12.0
        _, res = h._desugar_expr(
            FunctionCall(module='math', function='ldexp', args=[FloatLiteral.from_float(1.5), 3]),
            cols,
        )
        assert isinstance(res, FloatLiteral)
        assert res.to_float() == pytest.approx(12.0)

        # expm1(0) -> 0.0
        _, res = h._desugar_expr(FunctionCall(module='math', function='expm1', args=[0]), cols)
        assert isinstance(res, FloatLiteral)
        assert res.to_float() == pytest.approx(0.0)

        # log1p(0) -> 0.0
        _, res = h._desugar_expr(FunctionCall(module='math', function='log1p', args=[0]), cols)
        assert isinstance(res, FloatLiteral)
        assert res.to_float() == pytest.approx(0.0)

        # prod([2, 3, 4]) -> 24
        arr = ArrayLiteral(elements=[2, 3, 4])
        _, res = h._desugar_expr(FunctionCall(module='math', function='prod', args=[arr]), cols)
        assert res == 24

        # prod([2, 3, 4], start=10) -> 240
        _, res = h._desugar_expr(
            FunctionCall(module='math', function='prod', args=[arr, KeywordArgument(name='start', value=10)]),
            cols,
        )
        assert res == 240

        # perm(5, 2) -> 20, comb(5, 2) -> 10
        _, res = h._desugar_expr(FunctionCall(module='math', function='perm', args=[5, 2]), cols)
        assert res == 20
        _, res = h._desugar_expr(FunctionCall(module='math', function='comb', args=[5, 2]), cols)
        assert res == 10

    def test_math_constants_and_os_imports_guard(self):
        h = DummyHarness()
        cols = {}

        _, pi_node = h._desugar_expr(ModuleAttribute(module='math', attribute='pi'), cols)
        assert isinstance(pi_node, FloatLiteral)
        assert getattr(pi_node, '_exact_py_float') == pytest.approx(math.pi)

        _, tau_node = h._desugar_expr(ModuleAttribute(module='math', attribute='tau'), cols)
        assert isinstance(tau_node, FloatLiteral)
        assert getattr(tau_node, '_exact_py_float') == pytest.approx(math.tau)

        # When has_os_imports is True, trig with integer arg is not folded
        h.has_os_imports = True
        _, cos_node = h._desugar_expr(FunctionCall(module='math', function='cos', args=[0]), cols)
        assert isinstance(cos_node, FunctionCall)
        h.has_os_imports = False
        _, cos_folded = h._desugar_expr(FunctionCall(module='math', function='cos', args=[0]), cols)
        assert isinstance(cos_folded, FloatLiteral)
        assert cos_folded.to_float() == pytest.approx(1.0)


class TestPureBuiltinsPartialEval:
    def test_divmod_bin_hex_oct(self):
        h = DummyHarness()
        cols = {}
        h._update_known_col_on_assign('n', 42, cols)

        # divmod(17, 5) -> (3, 2)
        _, dm = h._desugar_expr(FunctionCall(module=None, function='divmod', args=[17, 5]), cols)
        assert isinstance(dm, TupleLiteral)
        assert dm.elements == [3, 2]

        # bin(42) -> '0b101010'
        _, b_res = h._desugar_expr(FunctionCall(module=None, function='bin', args=[Variable('n')]), cols)
        assert b_res == '0b101010'

        # hex(255) -> '0xff'
        _, h_res = h._desugar_expr(FunctionCall(module=None, function='hex', args=[255]), cols)
        assert h_res == '0xff'

        # oct(64) -> '0o100'
        _, o_res = h._desugar_expr(FunctionCall(module=None, function='oct', args=[64]), cols)
        assert o_res == '0o100'


class TestDecimalPartialEval:
    def test_decimal_arithmetic_and_quantize(self):
        h = DummyHarness()
        cols = {}

        _, d1 = h._desugar_expr(FunctionCall(module='decimal', function='Decimal', args=['0.1']), cols)
        _, d2 = h._desugar_expr(FunctionCall(module='decimal', function='Decimal', args=['0.2']), cols)
        h._update_known_col_on_assign('a', d1, cols)
        h._update_known_col_on_assign('b', d2, cols)

        _, sum_d = h._desugar_expr(Expression(Variable('a'), '+', Variable('b')), cols)
        assert h._get_decimal_val(sum_d, cols) == Decimal('0.3')
        assert h._get_exact_float_str(sum_d, cols) == '0.3'

        # Multiplication with integer
        _, mul_d = h._desugar_expr(Expression(Variable('a'), '*', 3), cols)
        assert h._get_decimal_val(mul_d, cols) == Decimal('0.3')

        # Quantize with ROUND_HALF_UP
        _, raw_d = h._desugar_expr(FunctionCall(module='decimal', function='Decimal', args=['2.675']), cols)
        _, q_exp = h._desugar_expr(FunctionCall(module='decimal', function='Decimal', args=['0.01']), cols)
        q_call = MethodCallExpr(
            object=raw_d,
            method_name='quantize',
            args=[q_exp, Variable('ROUND_HALF_UP')],
        )
        _, q_res = h._desugar_expr(q_call, cols)
        assert h._get_decimal_val(q_res, cols) == Decimal('2.68')

        # Comparisons
        _, cmp_res = h._desugar_expr(Condition(left=sum_d, operator='==', right=mul_d), cols)
        assert isinstance(cmp_res, BooleanLiteral)
        assert cmp_res.value is True

    def test_decimal_plus_float_raises_type_error(self):
        h = DummyHarness()
        cols = {}
        _, d1 = h._desugar_expr(FunctionCall(module='decimal', function='Decimal', args=['1.5']), cols)
        with pytest.raises(TypeError, match="unsupported operand type"):
            h._desugar_expr(Expression(d1, '+', FloatLiteral.from_float(0.5)), cols)


class TestStaticCollectionsPartialEval:
    def test_list_dict_set_tuple_tracking_and_unpacking(self):
        h = DummyHarness()
        cols = {}

        stmts = parse_stmts("""
nums = [1, 2, 3]
nums.append(4)
more = [0, *nums, 5]
""")
        desugared = h._desugar_collections_in_stmts(stmts, cols)
        assert isinstance(cols['more'], ArrayLiteral)
        assert cols['more'].elements == [0, 1, 2, 3, 4, 5]
        assert h.eval_pure_builtin_or_math(None, 'sum', [Variable('more')], cols) == 15
        assert h.eval_pure_builtin_or_math(None, 'len', [Variable('more')], cols) == 6

    def test_dict_merge_and_comprehension_helpers(self):
        h = DummyHarness()
        cols = {}

        d1 = DictLiteral(keys=['a', 'b'], values=[1, 2])
        d2 = DictLiteral(keys=['b', 'c'], values=[20, 30])
        h._update_known_col_on_assign('d1', d1, cols)
        h._update_known_col_on_assign('d2', d2, cols)

        merged_node = DictLiteral(
            keys=[DoubleStarredArg(value=Variable('d1')), DoubleStarredArg(value=Variable('d2'))],
            values=[DoubleStarredArg(value=Variable('d1')), DoubleStarredArg(value=Variable('d2'))],
        )
        _, merged = h._desugar_expr(merged_node, cols)
        assert isinstance(merged, DictLiteral)
        assert merged.keys == ['a', 'b', 'c']
        assert merged.values == [1, 20, 30]

        pairs = h._extract_static_dict_pairs(merged, cols)
        assert pairs == [('a', 1), ('b', 20), ('c', 30)]

    def test_set_dedup_and_mutations(self):
        h = DummyHarness()
        cols = {}

        s_lit = SetLiteral(elements=[1, 2, 2, 3, 1])
        _, des_s = h._desugar_expr(s_lit, cols)
        h._update_known_col_on_assign('s', des_s, cols)
        assert cols['s'].elements == [1, 2, 3]

        h._update_known_col_on_method_call(MethodCallExpr(object=Variable('s'), method_name='add', args=[4]), cols)
        h._update_known_col_on_method_call(MethodCallExpr(object=Variable('s'), method_name='discard', args=[2]), cols)
        assert cols['s'].elements == [1, 3, 4]

    def test_loop_modification_invalidation(self):
        h = DummyHarness()
        stmts = parse_stmts("""
for i in range(3):
    items.append(i)
    mapping[i] = i * 2
""")
        modified = h._collect_modified_collections(stmts)
        assert 'items' in modified
        assert 'mapping' in modified


class TestChapter6StdlibLowering:
    def test_chapter6_rewriter_preserves_assign_targets(self):
        h = DummyHarness()
        stmts = parse_stmts("""
from math import *
from decimal import Decimal as Dec
x = sqrt(9)
e = 42
d = Dec("3.14")
""")
        processed = h._preprocess_chapter6_stmts(stmts)
        # processed[0] is ImportStatement(module_name='math'), `from decimal` is stripped
        assert isinstance(processed[0], ImportStatement)
        assert processed[0].module_name == 'math'

        # `x = sqrt(9)` should have FunctionCall(module='math', function='sqrt')
        assign_x = processed[1]
        assert isinstance(assign_x, AssignmentStatement)
        assert isinstance(assign_x.value, FunctionCall)
        assert assign_x.value.module == 'math'
        assert assign_x.value.function == 'sqrt'

        # `e = 42` target variable must remain Variable('e'), NOT ModuleAttribute('math', 'e')
        assign_e = processed[2]
        assert isinstance(assign_e, AssignmentStatement)
        assert isinstance(assign_e.variable, Variable)
        assert assign_e.variable.name == 'e'

        # `d = Dec("3.14")` should rewrite to FunctionCall(module='decimal', function='Decimal')
        assign_d = processed[3]
        assert isinstance(assign_d.value, FunctionCall)
        assert assign_d.value.module == 'decimal'
        assert assign_d.value.function == 'Decimal'

    def test_locale_time_py_compile_and_sched_lowering(self):
        h = DummyHarness()
        cols = {}

        # locale
        _, loc_res = h._desugar_expr(
            FunctionCall(module='locale', function='setlocale', args=[0, 'de_DE']),
            cols,
        )
        assert loc_res == 'de_DE'
        _, cur_res = h._desugar_expr(
            FunctionCall(module='locale', function='currency', args=[FloatLiteral.from_float(12.5)]),
            cols,
        )
        assert cur_res == '12,50 €'

        # py_compile
        _, pyc_res = h._desugar_expr(
            FunctionCall(module='py_compile', function='compile', args=['app.py']),
            cols,
        )
        assert pyc_res == 'app.pyc'

        # time.strptime & strftime constant folding
        _, st_node = h._desugar_expr(
            FunctionCall(module='time', function='strptime', args=['2025-05-10', '%Y-%m-%d']),
            cols,
        )
        assert getattr(st_node, '_struct_time_tuple')[:3] == (2025, 5, 10)
        _, yr = h._desugar_expr(AttributeAccess(object=st_node, attribute='tm_year'), cols)
        assert yr == 2025

        # sched priority/delay ordering
        stmts = parse_stmts("""
import sched
s = sched.scheduler()
s.enter(5, 2, task_b, ("second",))
s.enter(2, 1, task_a, ("first",))
s.run()
""")
        pre = h._preprocess_chapter6_stmts(stmts)
        lowered = h._desugar_collections_in_stmts(pre, cols)
        fn_calls = [s for s in lowered if isinstance(s, FunctionCall) and s.module is None]
        assert [c.function for c in fn_calls] == ['task_a', 'task_b']
