# tests/unit/test_iterators_pass.py
"""
Unit tests for `IteratorLowererMixin` (`tensorlang/semantics/desugar_pkg/iterators.py`).

Covers:
1. `TernaryExpr` lowering (`_desugar_ternary_expr`)
2. `UnpackAssignment` lowering (`_desugar_unpack_assignment`), including:
   - Static and runtime sequence unpacking
   - Starred unpacking (`a, *b, c = ...`, `*head, last = ...`, `first, *tail = ...`)
   - Duplicate `_` target deduplication
   - Self-swap temporary emission (`a, b = b, a`)
   - `ValueError` checks on static and runtime sequences
   - `SyntaxError` on multiple starred targets
3. `ListComp` lowering (`_desugar_list_comp`) for `list`, `set`, `tuple`, and `frozenset`
   comprehensions with multi-clause `for` loops and `if` filters
4. `DictComp` lowering (`_desugar_dict_comp`) with multi-clause `for` and `if` filters
5. `ForStatement` lowering (`_desugar_for_statement`) and helpers
   (`_assign_loop_target_vars`, `_build_indexed_while_loop`, `_ensure_indexable_seq_var`),
   covering `enumerate`, `zip`, `dict.keys()`/`values()`/`items()`, and `reversed(seq)`
   on both static sequences and runtime arrays.
"""

import unittest
from typing import Any, Dict, List

from tensorlang.ast import (
    ArrayAccess,
    ArrayAssignment,
    ArrayLiteral,
    AssignmentStatement,
    CompClause,
    Condition,
    DictComp,
    DictLiteral,
    Expression,
    ForStatement,
    FunctionCall,
    IfStatement,
    KeywordArgument,
    ListComp,
    MethodCallExpr,
    PrintStatement,
    Program,
    RaiseStatement,
    SetLiteral,
    SliceExpr,
    StarredArg,
    Statement,
    TernaryExpr,
    TupleLiteral,
    UnpackAssignment,
    Variable,
    WhileStatement,
)
from tensorlang.codegen import CodeGenerator
from tensorlang.frontend.parser import Parser
from tensorlang.semantics import SemanticAnalyzer, TypeChecker
from tensorlang.semantics.desugar import FunctionDesugaringPass
from tensorlang.semantics.desugar_pkg.iterators import IteratorLowererMixin
from tests.unit.x86_asm_vm import X86AsmVM


class _TestIteratorDesugarPass(IteratorLowererMixin, FunctionDesugaringPass):
    """
    Test harness combining `IteratorLowererMixin` at the head of the MRO with
    `FunctionDesugaringPass` so all iterator/comprehension/unpack/ternary methods
    resolve directly to `IteratorLowererMixin`.
    """


def _desugar_code(code: str) -> Program:
    prog = Parser().parse(code.strip().splitlines())
    return _TestIteratorDesugarPass().run(prog)


def _run_code(code: str) -> List[str]:
    import tensorlang.semantics as _sem_pkg
    orig_cls = _sem_pkg.FunctionDesugaringPass
    try:
        _sem_pkg.FunctionDesugaringPass = _TestIteratorDesugarPass
        parser = Parser()
        ast = parser.parse(code.strip().splitlines())
        codegen = CodeGenerator(opt_level=1)
        asm_lines = codegen.generate(ast)
        meta_strings = "; STRINGS: " + " | ".join(codegen.strings)
        meta_vars = "; VARS: " + " | ".join(codegen.variables.keys())
        asm = "\n".join(asm_lines + [meta_strings, meta_vars])
        out_str = X86AsmVM(asm).run()
        return [line for line in out_str.splitlines()]
    finally:
        _sem_pkg.FunctionDesugaringPass = orig_cls


class TestTernaryExprLowering(unittest.TestCase):
    """Tests for `_desugar_ternary_expr`."""

    def setUp(self) -> None:
        self.pass_ = _TestIteratorDesugarPass()

    def test_simple_ternary_ast_structure(self) -> None:
        node = TernaryExpr(
            true_expr=10,
            condition=Condition(left=Variable('x'), operator='>', right=0),
            false_expr=20,
        )
        known_cols: Dict[str, Any] = {}
        pre_stmts, res_var = self.pass_._desugar_ternary_expr(node, known_cols, None)

        self.assertIsInstance(res_var, Variable)
        self.assertTrue(res_var.name.startswith('_tern_'))
        self.assertEqual(len(pre_stmts), 1)
        if_stmt = pre_stmts[0]
        self.assertIsInstance(if_stmt, IfStatement)
        self.assertEqual(len(if_stmt.body), 1)
        self.assertEqual(len(if_stmt.else_body), 1)
        self.assertEqual(if_stmt.body[0].variable.name, res_var.name)
        self.assertEqual(if_stmt.body[0].value, 10)
        self.assertEqual(if_stmt.else_body[0].variable.name, res_var.name)
        self.assertEqual(if_stmt.else_body[0].value, 20)

    def test_nested_ternary_lowering_and_execution(self) -> None:
        out = _run_code(
            """
def classify(n):
    return "pos" if n > 0 else ("zero" if n == 0 else "neg")

print(classify(5))
print(classify(0))
print(classify(-3))
"""
        )
        self.assertEqual(out, ["pos", "zero", "neg"])

    def test_ternary_branch_isolates_known_cols(self) -> None:
        known_cols: Dict[str, Any] = {'arr': ArrayLiteral(elements=[1, 2])}
        node = TernaryExpr(
            true_expr=ListComp(
                element=Variable('v'),
                clauses=[CompClause(target=Variable('v'), iterable=Variable('arr'), conditions=[])],
            ),
            condition=Condition(left=1, operator='==', right=1),
            false_expr=0,
        )
        pre_stmts, res_var = self.pass_._desugar_ternary_expr(node, known_cols, None)
        self.assertIsInstance(res_var, Variable)
        if_stmt = pre_stmts[-1]
        self.assertIsInstance(if_stmt, IfStatement)
        # True branch contains the lowered list comprehension statements before the assignment
        self.assertGreater(len(if_stmt.body), 1)
        self.assertEqual(len(if_stmt.else_body), 1)


class TestUnpackAssignmentLowering(unittest.TestCase):
    """Tests for `_desugar_unpack_assignment` and its helper methods."""

    def setUp(self) -> None:
        self.pass_ = _TestIteratorDesugarPass()

    def test_static_sequence_unpacking(self) -> None:
        known_cols: Dict[str, Any] = {}
        stmts = self.pass_._desugar_unpack_assignment(
            targets=[Variable('a'), Variable('b'), Variable('c')],
            value=TupleLiteral(elements=[10, 20, 30]),
            known_cols=known_cols,
            ref_stmt=None,
        )
        self.assertEqual(len(stmts), 3)
        self.assertEqual([(s.variable.name, s.value) for s in stmts], [('a', 10), ('b', 20), ('c', 30)])

    def test_static_starred_unpacking_middle_head_tail(self) -> None:
        known_cols: Dict[str, Any] = {}
        # a, *b, c = [1, 2, 3, 4, 5]
        stmts_mid = self.pass_._desugar_unpack_assignment(
            targets=[Variable('a'), StarredArg(value=Variable('b')), Variable('c')],
            value=ArrayLiteral(elements=[1, 2, 3, 4, 5]),
            known_cols=known_cols,
            ref_stmt=None,
        )
        self.assertEqual(len(stmts_mid), 3)
        self.assertEqual(stmts_mid[0].variable.name, 'a')
        self.assertEqual(stmts_mid[0].value, 1)
        self.assertEqual(stmts_mid[1].variable.name, 'b')
        self.assertIsInstance(stmts_mid[1].value, ArrayLiteral)
        self.assertEqual(stmts_mid[1].value.elements, [2, 3, 4])
        self.assertEqual(stmts_mid[2].variable.name, 'c')
        self.assertEqual(stmts_mid[2].value, 5)
        self.assertEqual(known_cols['b'].elements, [2, 3, 4])

        # *head, last = (10, 20, 30)
        stmts_head = self.pass_._desugar_unpack_assignment(
            targets=[StarredArg(value=Variable('head')), Variable('last')],
            value=TupleLiteral(elements=[10, 20, 30]),
            known_cols={},
            ref_stmt=None,
        )
        self.assertEqual(len(stmts_head), 2)
        self.assertEqual(stmts_head[0].variable.name, 'head')
        self.assertEqual(stmts_head[0].value.elements, [10, 20])
        self.assertEqual(stmts_head[1].variable.name, 'last')
        self.assertEqual(stmts_head[1].value, 30)

        # first, *tail = (99,)
        stmts_tail = self.pass_._desugar_unpack_assignment(
            targets=[Variable('first'), StarredArg(value=Variable('tail'))],
            value=TupleLiteral(elements=[99]),
            known_cols={},
            ref_stmt=None,
        )
        self.assertEqual(len(stmts_tail), 2)
        self.assertEqual(stmts_tail[0].value, 99)
        self.assertEqual(stmts_tail[1].value.elements, [])

    def test_runtime_sequence_and_starred_unpacking_ast(self) -> None:
        # Non-starred runtime unpacking: a, b = dyn_seq
        stmts_exact = self.pass_._desugar_unpack_assignment(
            targets=[Variable('a'), Variable('b')],
            value=Variable('dyn_seq'),
            known_cols={},
            ref_stmt=None,
        )
        # 1: _unpack = dyn_seq, 2: if len(_unpack) != 2: raise ValueError, 3: a = _unpack[0], 4: b = _unpack[1]
        self.assertEqual(len(stmts_exact), 4)
        self.assertIsInstance(stmts_exact[0], AssignmentStatement)
        self.assertIsInstance(stmts_exact[1], IfStatement)
        self.assertIsInstance(stmts_exact[1].body[0], RaiseStatement)
        self.assertEqual(stmts_exact[1].body[0].exc_class_name, 'ValueError')
        self.assertIsInstance(stmts_exact[2].value, ArrayAccess)
        self.assertEqual(stmts_exact[2].value.index, 0)
        self.assertEqual(stmts_exact[3].value.index, 1)

        # Starred runtime unpacking: a, *b, c = dyn_seq
        stmts_star = self.pass_._desugar_unpack_assignment(
            targets=[Variable('a'), StarredArg(value=Variable('b')), Variable('c')],
            value=Variable('dyn_seq'),
            known_cols={},
            ref_stmt=None,
        )
        # 1: _unpack = dyn_seq, 2: if len(_unpack) < 2: raise ValueError, 3: a = _unpack[0], 4: b = _unpack[1:len-1:1], 5: c = _unpack[-1]
        self.assertEqual(len(stmts_star), 5)
        self.assertIsInstance(stmts_star[1], IfStatement)
        self.assertEqual(stmts_star[1].condition.operator, '<')
        self.assertEqual(stmts_star[1].condition.right, 2)
        self.assertIsInstance(stmts_star[3].value, SliceExpr)
        self.assertEqual(stmts_star[3].value.start, 1)
        self.assertIsInstance(stmts_star[4].value, ArrayAccess)
        self.assertEqual(stmts_star[4].value.index, -1)

    def test_static_value_error_checks(self) -> None:
        # Too few values (non-starred)
        stmts_few = self.pass_._desugar_unpack_assignment(
            targets=[Variable('a'), Variable('b'), Variable('c')],
            value=ArrayLiteral(elements=[1, 2]),
            known_cols={},
            ref_stmt=None,
        )
        self.assertEqual(len(stmts_few), 1)
        self.assertIsInstance(stmts_few[0], RaiseStatement)
        self.assertEqual(stmts_few[0].exc_class_name, 'ValueError')
        self.assertIn("not enough values to unpack (expected 3, got 2)", stmts_few[0].exception)

        # Too many values (non-starred)
        stmts_many = self.pass_._desugar_unpack_assignment(
            targets=[Variable('a'), Variable('b')],
            value=ArrayLiteral(elements=[1, 2, 3]),
            known_cols={},
            ref_stmt=None,
        )
        self.assertEqual(len(stmts_many), 1)
        self.assertIsInstance(stmts_many[0], RaiseStatement)
        self.assertEqual(stmts_many[0].exc_class_name, 'ValueError')
        self.assertIn("too many values to unpack (expected 2)", stmts_many[0].exception)

        # Too few values (starred: a, *b, c = [1])
        stmts_star_few = self.pass_._desugar_unpack_assignment(
            targets=[Variable('a'), StarredArg(value=Variable('b')), Variable('c')],
            value=ArrayLiteral(elements=[1]),
            known_cols={},
            ref_stmt=None,
        )
        self.assertEqual(len(stmts_star_few), 1)
        self.assertIsInstance(stmts_star_few[0], RaiseStatement)
        self.assertEqual(stmts_star_few[0].exc_class_name, 'ValueError')
        self.assertIn("not enough values to unpack (expected at least 2, got 1)", stmts_star_few[0].exception)

    def test_multiple_starred_targets_raises_syntax_error(self) -> None:
        with self.assertRaises(SyntaxError):
            self.pass_._desugar_unpack_assignment(
                targets=[StarredArg(value=Variable('a')), StarredArg(value=Variable('b'))],
                value=ArrayLiteral(elements=[1, 2, 3]),
                known_cols={},
                ref_stmt=None,
            )

    def test_duplicate_underscore_targets_deduped(self) -> None:
        stmts = self.pass_._desugar_unpack_assignment(
            targets=[Variable('_'), Variable('mid'), Variable('_')],
            value=TupleLiteral(elements=["str_val", 42, 99]),
            known_cols={},
            ref_stmt=None,
        )
        self.assertEqual(len(stmts), 3)
        self.assertTrue(stmts[0].variable.name.startswith('_ign_'))
        self.assertEqual(stmts[1].variable.name, 'mid')
        self.assertEqual(stmts[2].variable.name, '_')

    def test_self_swap_emits_temporaries(self) -> None:
        stmts = self.pass_._desugar_unpack_assignment(
            targets=[Variable('a'), Variable('b')],
            value=TupleLiteral(elements=[Variable('b'), Variable('a')]),
            known_cols={},
            ref_stmt=None,
        )
        # 2 temp assignments + 2 target assignments
        self.assertEqual(len(stmts), 4)
        self.assertTrue(stmts[0].variable.name.startswith('_up_tmp_'))
        self.assertTrue(stmts[1].variable.name.startswith('_up_tmp_'))
        self.assertEqual(stmts[2].variable.name, 'a')
        self.assertEqual(stmts[3].variable.name, 'b')

    def test_unpack_execution_static_and_runtime_and_value_error(self) -> None:
        out = _run_code(
            """
dyn_seq = [10, 20, 30, 40, 50]
flag = 1
if flag == 1:
    dyn_seq.append(60)

a, *b, c = [1, 2, 3, 4, 5]
print(a)
print(len(b))
print(b[0])
print(b[2])
print(c)

x, *y, z = dyn_seq
print(x)
print(len(y))
print(y[0])
print(y[3])
print(z)

try:
    p, q, r = [1, 2]
except ValueError:
    print("caught_static_ve")

try:
    u, v = dyn_seq
except ValueError:
    print("caught_runtime_ve")
"""
        )
        self.assertEqual(
            out,
            [
                "1", "3", "2", "4", "5",
                "10", "4", "20", "50", "60",
                "caught_static_ve",
                "caught_runtime_ve",
            ],
        )


class TestComprehensionLowering(unittest.TestCase):
    """Tests for `_desugar_list_comp`, `_desugar_dict_comp`, and `_emit_comprehension_clauses`."""

    def setUp(self) -> None:
        self.pass_ = _TestIteratorDesugarPass()

    def test_list_set_tuple_frozenset_comp_ast(self) -> None:
        clause = CompClause(
            target=Variable('x'),
            iterable=ArrayLiteral(elements=[1, 2, 3, 4]),
            conditions=[Condition(left=Expression(Variable('x'), '%', 2), operator='==', right=0)],
        )

        # 1. List comprehension
        list_pre, list_res = self.pass_._desugar_list_comp(
            ListComp(element=Expression(Variable('x'), '*', 10), clauses=[clause], comp_type='list'),
            known_cols={},
            ref_stmt=None,
        )
        self.assertIsInstance(list_res, Variable)
        self.assertIsInstance(list_pre[0], AssignmentStatement)
        self.assertIsInstance(list_pre[0].value, ArrayLiteral)

        # 2. Set comprehension
        set_pre, set_res = self.pass_._desugar_list_comp(
            ListComp(element=Variable('x'), clauses=[clause], comp_type='set'),
            known_cols={},
            ref_stmt=None,
        )
        self.assertIsInstance(set_res, Variable)
        self.assertIsInstance(set_pre[0].value, SetLiteral)

        # 3. Tuple comprehension
        tup_pre, tup_res = self.pass_._desugar_list_comp(
            ListComp(element=Variable('x'), clauses=[clause], comp_type='tuple'),
            known_cols={},
            ref_stmt=None,
        )
        self.assertIsInstance(tup_res, FunctionCall)
        self.assertEqual(tup_res.function, 'tuple')
        self.assertIsInstance(tup_pre[0].value, ArrayLiteral)

        # 4. Frozenset comprehension
        fset_pre, fset_res = self.pass_._desugar_list_comp(
            ListComp(element=Variable('x'), clauses=[clause], comp_type='frozenset'),
            known_cols={},
            ref_stmt=None,
        )
        self.assertIsInstance(fset_res, FunctionCall)
        self.assertEqual(fset_res.function, 'frozenset')
        self.assertIsInstance(fset_pre[0].value, SetLiteral)

    def test_multi_clause_for_and_if_filters_and_dict_comp(self) -> None:
        out = _run_code(
            """
pairs = [x * 10 + y for x in [1, 2, 3] if x != 2 for y in [1, 2, 3, 4] if y % 2 == 0 if x + y > 3]
print(len(pairs))
for p in pairs:
    print(p)

d = {k: v * 2 for k, v in [("a", 3), ("b", 5), ("c", 8)] if v > 4}
print(len(d))
print(d["b"])
print(d["c"])

print(len({x % 3 for x in range(6)}))

t = tuple(x + 1 for x in [10, 20, 30] if x >= 20)
print(len(t))
print(t[0])
print(t[1])
"""
        )
        self.assertEqual(
            out,
            [
                "3",
                "14",
                "32",
                "34",
                "2",
                "10",
                "16",
                "3",
                "2",
                "21",
                "31",
            ],
        )


class TestForStatementAndIterators(unittest.TestCase):
    """Tests for `_desugar_for_statement`, `_assign_loop_target_vars`, and `_build_indexed_while_loop`."""

    def setUp(self) -> None:
        self.pass_ = _TestIteratorDesugarPass()

    def test_reversed_runtime_array_ast_lowers_from_len_minus_1_down_to_0(self) -> None:
        # Runtime sequence (`arr` not in `known_cols`)
        for_stmt = ForStatement(
            variable=Variable('x'),
            start=None,
            end=None,
            step=None,
            body=[PrintStatement(value=Variable('x'))],
            iterable=FunctionCall(module=None, function='reversed', args=[Variable('arr')]),
        )
        lowered = self.pass_._desugar_for_statement(for_stmt, known_cols={}, ref_stmt=None)
        self.assertEqual(len(lowered), 1)
        loop = lowered[0]
        self.assertIsInstance(loop, ForStatement)
        self.assertIsNone(loop.iterable)
        # Verify start is `len(arr) - 1`, end is `-1`, step is `-1`
        self.assertIsInstance(loop.start, Expression)
        self.assertEqual(loop.start.operator, '-')
        self.assertEqual(loop.start.right, 1)
        self.assertIsInstance(loop.start.left, FunctionCall)
        self.assertEqual(loop.start.left.function, 'len')
        self.assertEqual(loop.end, -1)
        self.assertEqual(loop.step, -1)
        # First statement in body assigns `x = arr[_ri]`
        self.assertIsInstance(loop.body[0], AssignmentStatement)
        self.assertEqual(loop.body[0].variable.name, 'x')
        self.assertIsInstance(loop.body[0].value, ArrayAccess)
        self.assertEqual(loop.body[0].value.array, 'arr')

    def test_reversed_static_sequence_and_runtime_array_execution(self) -> None:
        out = _run_code(
            """
# Static literal sequence
for v in reversed([1, 2, 3]):
    print(v)

# Known static variable
nums = [4, 5, 6]
for v in reversed(nums):
    print(v)

# Runtime array (modified inside conditional branch so static tracking is invalidated)
dyn = [7, 8, 9]
flag = 1
if flag == 1:
    dyn.append(4)

for x in reversed(dyn):
    print(x)
"""
        )
        self.assertEqual(out, ["3", "2", "1", "6", "5", "4", "4", "9", "8", "7"])

    def test_enumerate_zip_dict_items_execution(self) -> None:
        out = _run_code(
            """
words = ["alpha", "beta", "gamma"]
for idx, w in enumerate(words, start=10):
    print(idx)
    print(w)

xs = [1, 2, 3]
ys = [100, 200]
for a, b in zip(xs, ys):
    print(a + b)

scores = {"alice": 90, "bob": 85}
total = 0
for k, v in scores.items():
    print(k)
    total = total + v
print(total)
"""
        )
        self.assertEqual(
            out,
            [
                "10", "alpha",
                "11", "beta",
                "12", "gamma",
                "101", "202",
                "alice", "bob", "175",
            ],
        )

    def test_helpers_assign_loop_target_vars_and_build_indexed_while_loop(self) -> None:
        # 2-arg call style with multi-target
        stmts_2arg = self.pass_._assign_loop_target_vars(
            [Variable('i'), Variable('v')],
            [Variable('_ei'), ArrayAccess(array='seq', index=Variable('_ei'))],
        )
        self.assertEqual(len(stmts_2arg), 2)
        self.assertEqual(stmts_2arg[0].variable.name, 'i')
        self.assertEqual(stmts_2arg[1].variable.name, 'v')

        # `_build_indexed_while_loop` with `use_while=True`
        while_stmts = self.pass_._build_indexed_while_loop(
            idx_var='_wi',
            start_expr=0,
            end_expr=5,
            step_expr=1,
            head_stmts=[AssignmentStatement(variable=Variable('x'), value=Variable('_wi'))],
            body_stmts=[PrintStatement(value=Variable('x'))],
            known_cols={},
            ref_stmt=None,
            use_while=True,
        )
        self.assertEqual(len(while_stmts), 2)
        self.assertIsInstance(while_stmts[0], AssignmentStatement)
        self.assertIsInstance(while_stmts[1], WhileStatement)
        self.assertEqual(while_stmts[1].condition.operator, '<')

    def test_ensure_indexable_seq_var_materializes_static_set_and_dict(self) -> None:
        known_cols: Dict[str, Any] = {'my_set': SetLiteral(elements=[10, 20])}
        pre_s, seq_v = self.pass_._ensure_indexable_seq_var(Variable('my_set'), '_sseq', known_cols, None)
        self.assertEqual(len(pre_s), 1)
        self.assertIsInstance(pre_s[0], AssignmentStatement)
        self.assertIsInstance(pre_s[0].value, ArrayLiteral)
        self.assertEqual(pre_s[0].value.elements, [10, 20])
        self.assertEqual(seq_v.name, pre_s[0].variable.name)

    def test_dict_keys_values_zip_star_and_2d_static_unrolling(self) -> None:
        out = _run_code(
            """
d = {"x": 10, "y": 20}
for k in d.keys():
    print(k)
for v in d.values():
    print(v)

pairs = [(1, 100), (2, 200), (3, 300)]
for a, b in pairs:
    print(a + b)

for col in zip(*pairs):
    print(col[0] + col[1] + col[2])

for z in zip():
    print("unreachable")
else:
    print("empty_zip_else")
"""
        )
        self.assertEqual(
            out,
            [
                "x", "y",
                "10", "20",
                "101", "202", "303",
                "6", "600",
                "empty_zip_else",
            ],
        )


if __name__ == '__main__':
    unittest.main()
