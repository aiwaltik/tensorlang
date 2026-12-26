# tests/unit/test_call_specializer.py
import unittest
from tensorlang.ast import (
    ArrayAccess, ArrayLiteral, AssignmentStatement, BooleanLiteral,
    Condition, DictLiteral, DoubleStarredArg, Expression, ForStatement,
    FunctionCall, FunctionDefStatement, IfStatement, KeywordArgument,
    MethodCallExpr, ObjectInstantiation, PrintStatement, Program,
    ReturnStatement, StarredArg, TupleLiteral, Variable,
)
from tensorlang.semantics.desugar import FunctionDesugaringPass
from tensorlang.semantics.desugar_pkg.specializer import CallSpecializerMixin

class _StandaloneSpecializer(CallSpecializerMixin):
    """Lightweight harness for testing `CallSpecializerMixin` in isolation."""
    def __init__(self) -> None:
        super().__init__()

class _IntegratedDesugarPass(CallSpecializerMixin, FunctionDesugaringPass):
    """Verifies that `CallSpecializerMixin` overrides work seamlessly in `FunctionDesugaringPass`."""

class TestCallSpecializerArgumentBinding(unittest.TestCase):
    """Tests positional, keyword, default, `/`, and `*` argument binding and TypeError messages."""
    def setUp(self) -> None:
        self.spec = _StandaloneSpecializer()
    def test_positional_keyword_and_default_binding(self) -> None:
        fn = FunctionDefStatement(
            name="greet",
            params=["name", "age", "company"],
            body=[ReturnStatement(value=Variable("name"))],
            defaults={"age": 30, "company": "Acme"},
        )
        self.spec.top_level_funcs["greet"] = fn
        c1 = FunctionCall(module=None, function="greet", args=["Alice", 25, "Corp"])
        b1 = self.spec._normalize_calls_in_node(c1)
        self.assertEqual(b1.args, ["Alice", 25, "Corp"])
        c2 = FunctionCall(module=None, function="greet", args=["Bob"])
        b2 = self.spec._normalize_calls_in_node(c2)
        self.assertEqual(b2.args, ["Bob", 30, "Acme"])
        c3 = FunctionCall(
            module=None,
            function="greet",
            args=[
                "Charlie",
                KeywordArgument(name="company", value="JetBrains"),
                KeywordArgument(name="age", value=42),
            ],
        )
        b3 = self.spec._normalize_calls_in_node(c3)
        self.assertEqual(b3.args, ["Charlie", 42, "JetBrains"])
    def test_starred_and_double_starred_call_unpacking(self) -> None:
        fn = FunctionDefStatement(
            name="compute",
            params=["a", "b", "c"],
            body=[ReturnStatement(value=Variable("a"))],
        )
        self.spec.top_level_funcs["compute"] = fn
        stmts = [
            AssignmentStatement(variable=Variable("pair"), value=ArrayLiteral(elements=[10, 20])),
            AssignmentStatement(variable=Variable("kw"), value=DictLiteral(keys=["c"], values=[30])),
            AssignmentStatement(
                variable=Variable("res"),
                value=FunctionCall(
                    module=None,
                    function="compute",
                    args=[StarredArg(value=Variable("pair")), DoubleStarredArg(value=Variable("kw"))],
                ),
            ),
        ]
        norm = self.spec._normalize_calls_in_stmts(stmts)
        call_node = norm[2].value
        self.assertIsInstance(call_node, FunctionCall)
        self.assertEqual(call_node.args, [10, 20, 30])
    def test_pos_only_passed_as_keyword_raises_type_error(self) -> None:
        fn = FunctionDefStatement(
            name="f_pos",
            params=["x", "y"],
            pos_only=["x"],
            body=[ReturnStatement(value=Variable("x"))],
        )
        self.spec.top_level_funcs["f_pos"] = fn
        bad_call = FunctionCall(
            module=None,
            function="f_pos",
            args=[KeywordArgument(name="x", value=1), KeywordArgument(name="y", value=2)],
        )
        with self.assertRaises(TypeError) as ctx:
            self.spec._normalize_calls_in_node(bad_call)
        self.assertIn("positional-only arguments passed as keyword arguments: 'x'", str(ctx.exception))
    def test_kw_only_passed_positionally_raises_type_error(self) -> None:
        fn = FunctionDefStatement(
            name="f_kw",
            params=["a", "b", "c"],
            kw_only=["b", "c"],
            body=[ReturnStatement(value=Variable("a"))],
        )
        self.spec.top_level_funcs["f_kw"] = fn
        bad_call = FunctionCall(module=None, function="f_kw", args=[1, 2, 3])
        with self.assertRaises(TypeError) as ctx:
            self.spec._normalize_calls_in_node(bad_call)
        self.assertIn("f_kw() takes 1 positional arguments but 3 were given", str(ctx.exception))
    def test_missing_required_positional_and_kw_only_raises_type_error(self) -> None:
        fn = FunctionDefStatement(
            name="req_fn",
            params=["a", "b", "flag"],
            kw_only=["flag"],
            body=[ReturnStatement(value=Variable("a"))],
        )
        self.spec.top_level_funcs["req_fn"] = fn
        with self.assertRaises(TypeError) as ctx_pos:
            self.spec._normalize_calls_in_node(FunctionCall(module=None, function="req_fn", args=[1]))
        self.assertIn("missing required argument: 'b'", str(ctx_pos.exception))
        with self.assertRaises(TypeError) as ctx_kw:
            self.spec._normalize_calls_in_node(FunctionCall(module=None, function="req_fn", args=[1, 2]))
        self.assertIn("missing required keyword-only argument: 'flag'", str(ctx_kw.exception))
    def test_multiple_values_and_unexpected_kwarg_raises_type_error(self) -> None:
        fn = FunctionDefStatement(
            name="calc",
            params=["x", "y"],
            body=[ReturnStatement(value=Variable("x"))],
        )
        self.spec.top_level_funcs["calc"] = fn
        with self.assertRaises(TypeError) as ctx_mult:
            self.spec._normalize_calls_in_node(
                FunctionCall(module=None, function="calc", args=[10, KeywordArgument(name="x", value=20)])
            )
        self.assertIn("got multiple values for argument 'x'", str(ctx_mult.exception))
        with self.assertRaises(TypeError) as ctx_dup:
            self.spec._normalize_calls_in_node(
                FunctionCall(
                    module=None,
                    function="calc",
                    args=[KeywordArgument(name="x", value=1), KeywordArgument(name="x", value=2)],
                )
            )
        self.assertIn("got multiple values for keyword argument 'x'", str(ctx_dup.exception))
        with self.assertRaises(TypeError) as ctx_unexp:
            self.spec._normalize_calls_in_node(
                FunctionCall(module=None, function="calc", args=[1, 2, KeywordArgument(name="z", value=3)])
            )
        self.assertIn("got an unexpected keyword argument 'z'", str(ctx_unexp.exception))
    def test_object_instantiation_binds_init_arguments(self) -> None:
        init_fn = FunctionDefStatement(
            name="Point___init__",
            params=["self", "x", "y"],
            defaults={"y": 0},
            body=[],
        )
        self.spec.top_level_funcs["Point___init__"] = init_fn
        inst = ObjectInstantiation(class_name="Point", args=[KeywordArgument(name="x", value=7)])
        norm_inst = self.spec._normalize_calls_in_node(inst)
        self.assertEqual(norm_inst.args, [7, 0])
    def test_positional_after_keyword_raises_syntax_error(self) -> None:
        fn = FunctionDefStatement(name="f", params=["a", "b"], body=[ReturnStatement(value=Variable("a"))])
        self.spec.top_level_funcs["f"] = fn
        with self.assertRaises(SyntaxError):
            self.spec._normalize_calls_in_node(
                FunctionCall(module=None, function="f", args=[KeywordArgument(name="a", value=1), 2])
            )
    def test_vararg_and_kwarg_validation_errors(self) -> None:
        fn_va = FunctionDefStatement(
            name="fn_va",
            params=["p", "q", "k"],
            pos_only=["p"],
            kw_only=["k"],
            vararg="args",
            body=[ReturnStatement(value=Variable("p"))],
        )
        self.spec.top_level_funcs["fn_va"] = fn_va
        with self.assertRaises(TypeError) as ctx_po:
            self.spec._normalize_calls_in_node(
                FunctionCall(
                    module=None,
                    function="fn_va",
                    args=[
                        KeywordArgument(name="p", value=1),
                        KeywordArgument(name="q", value=2),
                        KeywordArgument(name="k", value=3),
                    ],
                )
            )
        self.assertIn("positional-only arguments passed as keyword arguments: 'p'", str(ctx_po.exception))
        with self.assertRaises(TypeError) as ctx_uk:
            self.spec._normalize_calls_in_node(
                FunctionCall(
                    module=None,
                    function="fn_va",
                    args=[1, 2, KeywordArgument(name="k", value=3), KeywordArgument(name="bad", value=4)],
                )
            )
        self.assertIn("got an unexpected keyword argument 'bad'", str(ctx_uk.exception))
        with self.assertRaises(TypeError) as ctx_mk:
            self.spec._normalize_calls_in_node(
                FunctionCall(module=None, function="fn_va", args=[1, 2, 3, 4])
            )
        self.assertIn("missing required keyword-only argument: 'k'", str(ctx_mk.exception))
        fn_kw = FunctionDefStatement(
            name="fn_kw",
            params=["a"],
            kwarg="kwargs",
            body=[ReturnStatement(value=Variable("a"))],
        )
        self.spec.top_level_funcs["fn_kw"] = fn_kw
        with self.assertRaises(TypeError) as ctx_tm:
            self.spec._normalize_calls_in_node(
                FunctionCall(module=None, function="fn_kw", args=[1, 2, 3])
            )
        self.assertIn("fn_kw() takes 1 positional arguments but 3 were given", str(ctx_tm.exception))

class TestVarargAndKwargSpecialization(unittest.TestCase):
    """Tests `*args` and `**kwargs` specialization, expression rewriting, and loop unrolling."""
    def setUp(self) -> None:
        self.spec = _StandaloneSpecializer()
    def test_vararg_loop_unrolling_and_caching(self) -> None:
        sum_fn = FunctionDefStatement(
            name="sum_nums",
            params=[],
            vararg="nums",
            body=[
                AssignmentStatement(variable=Variable("total"), value=0),
                ForStatement(
                    variable=Variable("n"),
                    iterable=Variable("nums"),
                    body=[
                        AssignmentStatement(
                            variable=Variable("total"),
                            value=Expression(Variable("total"), "+", Variable("n")),
                        )
                    ],
                    else_body=[AssignmentStatement(variable=Variable("done"), value=1)],
                ),
                ReturnStatement(value=Variable("total")),
            ],
        )
        self.spec.top_level_funcs["sum_nums"] = sum_fn
        call3 = FunctionCall(module=None, function="sum_nums", args=[10, 20, 30])
        bound3 = self.spec._normalize_calls_in_node(call3)
        self.assertEqual(bound3.function, "sum_nums__vararg_3")
        self.assertEqual(bound3.args, [10, 20, 30])
        spec_fn = self.spec.vararg_specializations[("sum_nums", 3, ("scalar", "scalar", "scalar"))]
        self.assertEqual(spec_fn.params, ["__va_0", "__va_1", "__va_2"])
        self.assertEqual(len(spec_fn.body), 9)
        self.assertFalse(any(isinstance(s, ForStatement) for s in spec_fn.body))
        call3_again = FunctionCall(module=None, function="sum_nums", args=[1, 2, 3])
        bound3_again = self.spec._normalize_calls_in_node(call3_again)
        self.assertEqual(bound3_again.function, "sum_nums__vararg_3")
        self.assertEqual(len(self.spec.vararg_specializations), 1)
    def test_vararg_indexing_builtins_and_unpacking_rewrites(self) -> None:
        expr_indexing = ArrayAccess(array="args", index=1)
        expr_neg_indexing = ArrayAccess(array="args", index=-1)
        expr_len = FunctionCall(module=None, function="len", args=[Variable("args")])
        expr_sum = FunctionCall(module=None, function="sum", args=[Variable("args")])
        expr_list = ArrayLiteral(elements=[0, StarredArg(value=Variable("args")), 99])
        va_params = ["__va_0", "__va_1", "__va_2"]
        self.assertEqual(self.spec._rewrite_vararg_kwarg_expr(expr_indexing, "args", va_params), Variable("__va_1"))
        self.assertEqual(self.spec._rewrite_vararg_kwarg_expr(expr_neg_indexing, "args", va_params), Variable("__va_2"))
        self.assertEqual(self.spec._rewrite_vararg_kwarg_expr(expr_len, "args", va_params), 3)
        rewritten_sum = self.spec._rewrite_vararg_kwarg_expr(expr_sum, "args", va_params)
        self.assertIsInstance(rewritten_sum, Expression)
        rewritten_list = self.spec._rewrite_vararg_kwarg_expr(expr_list, "args", va_params)
        self.assertEqual(rewritten_list.elements, [0, Variable("__va_0"), Variable("__va_1"), Variable("__va_2"), 99])
    def test_kwargs_items_keys_values_and_lookup_unrolling(self) -> None:
        items_stmt = ForStatement(
            variable=[Variable("k"), Variable("v")],
            iterable=MethodCallExpr(object=Variable("kwargs"), method_name="items", args=[]),
            body=[PrintStatement(values=[Variable("k"), Variable("v")])],
        )
        unrolled_items = self.spec._unroll_vararg_in_stmts(
            [items_stmt],
            vararg_name=None,
            va_params=[],
            kwarg_name="kwargs",
            kw_keys=["name", "age"],
            kw_params=["__kw_name", "__kw_age"],
        )
        self.assertEqual(len(unrolled_items), 6)
        self.assertEqual(unrolled_items[0].value, "name")
        self.assertEqual(unrolled_items[1].value, Variable("__kw_name"))
        self.assertEqual(unrolled_items[3].value, "age")
        self.assertEqual(unrolled_items[4].value, Variable("__kw_age"))
        keys_stmt = ForStatement(
            variable=Variable("k"),
            iterable=Variable("kwargs"),
            body=[
                AssignmentStatement(
                    variable=Variable("val"),
                    value=ArrayAccess(array="kwargs", index=Variable("k")),
                )
            ],
        )
        unrolled_keys = self.spec._unroll_vararg_in_stmts(
            [keys_stmt],
            vararg_name=None,
            va_params=[],
            kwarg_name="kwargs",
            kw_keys=["x", "y"],
            kw_params=["__kw_x", "__kw_y"],
        )
        self.assertEqual(len(unrolled_keys), 4)
        self.assertEqual(unrolled_keys[1].value, Variable("__kw_x"))
        self.assertEqual(unrolled_keys[3].value, Variable("__kw_y"))
        vals_stmt = ForStatement(
            variable=Variable("v"),
            iterable=MethodCallExpr(object=Variable("kwargs"), method_name="values", args=[]),
            body=[PrintStatement(values=[Variable("v")])],
        )
        unrolled_vals = self.spec._unroll_vararg_in_stmts(
            [vals_stmt],
            vararg_name=None,
            va_params=[],
            kwarg_name="kwargs",
            kw_keys=["x", "y"],
            kw_params=["__kw_x", "__kw_y"],
        )
        self.assertEqual(len(unrolled_vals), 4)
        self.assertEqual(unrolled_vals[0].value, Variable("__kw_x"))
        self.assertEqual(unrolled_vals[2].value, Variable("__kw_y"))
    def test_kwargs_expr_get_in_and_dict_unpack(self) -> None:
        kw_map = {"host": "__kw_host", "port": "__kw_port"}
        self.assertEqual(
            self.spec._rewrite_vararg_kwarg_expr(ArrayAccess(array="kwargs", index="host"), None, [], "kwargs", kw_map),
            Variable("__kw_host"),
        )
        self.assertEqual(
            self.spec._rewrite_vararg_kwarg_expr(
                MethodCallExpr(object=Variable("kwargs"), method_name="get", args=["port", 80]),
                None, [], "kwargs", kw_map,
            ),
            Variable("__kw_port"),
        )
        self.assertEqual(
            self.spec._rewrite_vararg_kwarg_expr(
                MethodCallExpr(object=Variable("kwargs"), method_name="get", args=["missing", 8080]),
                None, [], "kwargs", kw_map,
            ),
            8080,
        )
        in_true = self.spec._rewrite_vararg_kwarg_expr(
            Expression("host", "in", Variable("kwargs")), None, [], "kwargs", kw_map
        )
        self.assertEqual(in_true, BooleanLiteral(True))
        cond_false = self.spec._rewrite_vararg_kwarg_expr(
            Condition("missing", "in", Variable("kwargs")), None, [], "kwargs", kw_map
        )
        self.assertEqual(cond_false, Condition(0, "!=", 0))
    def test_collection_varargs_and_residual_tuple_dict_materialization(self) -> None:
        fn = FunctionDefStatement(
            name="inspect_all",
            params=[],
            vararg="args",
            kwarg="kwargs",
            body=[
                PrintStatement(values=[StarredArg(value=Variable("args"))]),
                AssignmentStatement(variable=Variable("saved_t"), value=Variable("args")),
                AssignmentStatement(variable=Variable("saved_d"), value=Variable("kwargs")),
                ReturnStatement(
                    value=DictLiteral(
                        keys=[DoubleStarredArg(value=Variable("kwargs"))],
                        values=[DoubleStarredArg(value=Variable("kwargs"))],
                    )
                ),
            ],
        )
        self.spec.top_level_funcs["inspect_all"] = fn
        call = FunctionCall(
            module=None,
            function="inspect_all",
            args=[ArrayLiteral(elements=[1, 2]), 99, KeywordArgument(name="k", value="v")],
        )
        bound = self.spec._normalize_calls_in_node(call)
        self.assertEqual(bound.function, "inspect_all__vararg_2_kw_k_c_ArrayLiteral_scalar")
        self.assertEqual(bound.args, [0, 99, "v"])
        spec_fn = list(self.spec.vararg_specializations.values())[0]
        assign_vars = [
            s.variable.name
            for s in spec_fn.body
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)
        ]
        self.assertIn("__va_0", assign_vars)
        self.assertIn("args", assign_vars)
        self.assertIn("kwargs", assign_vars)

class TestDecoratorInlining(unittest.TestCase):
    """Tests single and stacked `@decorator` inlining."""
    def setUp(self) -> None:
        self.spec = _StandaloneSpecializer()
    def test_single_decorator_with_varargs_and_index(self) -> None:
        dec_def = FunctionDefStatement(
            name="clamp_non_neg",
            params=["fn"],
            body=[
                FunctionDefStatement(
                    name="wrapper",
                    params=[],
                    vararg="args",
                    body=[
                        AssignmentStatement(
                            variable=Variable("res"),
                            value=FunctionCall(module=None, function="fn", args=[StarredArg(value=Variable("args"))]),
                        ),
                        IfStatement(
                            condition=Condition(Variable("res"), "<", 0),
                            body=[AssignmentStatement(variable=Variable("res"), value=0)],
                        ),
                        ReturnStatement(value=Variable("res")),
                    ],
                ),
                ReturnStatement(value=Variable("wrapper")),
            ],
        )
        sub_def = FunctionDefStatement(
            name="sub",
            params=["a", "b"],
            decorators=["clamp_non_neg"],
            body=[ReturnStatement(value=Expression(Variable("a"), "-", Variable("b")))],
        )
        out = self.spec._apply_decorators([dec_def, sub_def])
        names = [s.name for s in out if isinstance(s, FunctionDefStatement)]
        self.assertEqual(names, ["__orig_sub", "sub"])
        wrapped_sub = out[1]
        self.assertEqual(wrapped_sub.params, ["a", "b"])
        self.assertEqual(wrapped_sub.decorators, [])
        assign_call = wrapped_sub.body[0].value
        self.assertIsInstance(assign_call, FunctionCall)
        self.assertEqual(assign_call.function, "__orig_sub")
        self.assertEqual(assign_call.args, [Variable("a"), Variable("b")])
    def test_stacked_decorators_applied_bottom_up(self) -> None:
        mul2_def = FunctionDefStatement(
            name="mul2",
            params=["fn"],
            body=[
                FunctionDefStatement(
                    name="wrapper",
                    params=[],
                    vararg="args",
                    body=[
                        ReturnStatement(
                            value=Expression(
                                FunctionCall(module=None, function="fn", args=[StarredArg(value=Variable("args"))]),
                                "*",
                                2,
                            )
                        )
                    ],
                ),
                ReturnStatement(value=Variable("wrapper")),
            ],
        )
        add1_def = FunctionDefStatement(
            name="add1",
            params=["fn"],
            body=[
                FunctionDefStatement(
                    name="wrapper",
                    params=[],
                    vararg="args",
                    body=[
                        ReturnStatement(
                            value=Expression(
                                FunctionCall(module=None, function="fn", args=[ArrayAccess(array="args", index=0)]),
                                "+",
                                1,
                            )
                        )
                    ],
                ),
                ReturnStatement(value=Variable("wrapper")),
            ],
        )
        f_def = FunctionDefStatement(
            name="f",
            params=["x"],
            decorators=["mul2", "add1"],
            body=[ReturnStatement(value=Variable("x"))],
        )
        out = self.spec._apply_decorators([mul2_def, add1_def, f_def])
        fn_map = {s.name: s for s in out if isinstance(s, FunctionDefStatement)}
        self.assertEqual(list(fn_map.keys()), ["__orig_f", "__orig_1_f", "f"])
        orig_1_ret = fn_map["__orig_1_f"].body[0].value
        self.assertEqual(orig_1_ret.operator, "+")
        self.assertEqual(orig_1_ret.right, 1)
        self.assertEqual(orig_1_ret.left.function, "__orig_f")
        self.assertEqual(orig_1_ret.left.args, [Variable("x")])
        final_ret = fn_map["f"].body[0].value
        self.assertEqual(final_ret.operator, "*")
        self.assertEqual(final_ret.right, 2)
        self.assertEqual(final_ret.left.function, "__orig_1_f")
        self.assertEqual(final_ret.left.args, [Variable("x")])
    def test_integrated_desugar_pass_with_call_specializer_mixin(self) -> None:
        dec_def = FunctionDefStatement(
            name="double_ret",
            params=["fn"],
            body=[
                FunctionDefStatement(
                    name="wrapper",
                    params=[],
                    vararg="args",
                    body=[
                        ReturnStatement(
                            value=Expression(
                                FunctionCall(module=None, function="fn", args=[StarredArg(value=Variable("args"))]),
                                "*",
                                2,
                            )
                        )
                    ],
                ),
                ReturnStatement(value=Variable("wrapper")),
            ],
        )
        add_def = FunctionDefStatement(
            name="add_all",
            params=["base"],
            vararg="rest",
            decorators=["double_ret"],
            body=[
                AssignmentStatement(variable=Variable("acc"), value=Variable("base")),
                ForStatement(
                    variable=Variable("v"),
                    iterable=Variable("rest"),
                    body=[
                        AssignmentStatement(
                            variable=Variable("acc"),
                            value=Expression(Variable("acc"), "+", Variable("v")),
                        )
                    ],
                ),
                ReturnStatement(value=Variable("acc")),
            ],
        )
        call_stmt = PrintStatement(values=[FunctionCall(module=None, function="add_all", args=[5, 10, 20])])
        prog = Program(statements=[dec_def, add_def, call_stmt])
        desugared = _IntegratedDesugarPass().run(prog)
        fn_names = [s.name for s in desugared.statements if isinstance(s, FunctionDefStatement)]
        self.assertTrue(any(name.startswith("__orig_add_all__vararg_2") for name in fn_names))
        self.assertTrue(any(name.startswith("add_all__vararg_2") for name in fn_names))

if __name__ == "__main__":
    unittest.main()
