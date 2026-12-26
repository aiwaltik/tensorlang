# tests/unit/test_closures_pass.py
import pytest

from tensorlang.ast import (
    ArrayAccess,
    ArrayAssignment,
    ArrayLiteral,
    AssignmentStatement,
    AttributeAccess,
    AttributeAssignment,
    Condition,
    DictLiteral,
    ExceptClause,
    Expression,
    ForStatement,
    FString,
    FunctionCall,
    FunctionDefStatement,
    IfElifStatement,
    IfStatement,
    LambdaExpr,
    MethodCallExpr,
    Program,
    ReturnStatement,
    SliceExpr,
    TernaryExpr,
    TryStatement,
    Variable,
    WhileStatement,
)
from tensorlang.frontend.parser import Parser
from tensorlang.semantics.desugar import FunctionDesugaringPass
from tensorlang.semantics.desugar_pkg.closures import (
    ClosureLifterMixin,
    ClosureLifterPass,
    _contains_nested_or_lambda,
    _VarAndLambdaRewriter,
)


def parse_code(code: str) -> Program:
    return Parser().parse(code.strip().splitlines())


class TestContainsNestedOrLambda:
    def test_detects_nested_def_and_lambda_across_constructs(self):
        assert _contains_nested_or_lambda(None) is False
        assert _contains_nested_or_lambda([]) is False

        plain_prog = parse_code(
            """
x = 10
if x > 5:
    y = x + 1
"""
        )
        assert _contains_nested_or_lambda(plain_prog.statements) is False

        nested_def_prog = parse_code(
            """
def outer():
    if True:
        def inner():
            return 1
"""
        )
        outer_fn = nested_def_prog.statements[0]
        assert _contains_nested_or_lambda(outer_fn.body) is True

        lambda_in_ternary = TernaryExpr(
            condition=Condition(Variable("a"), ">", 0),
            true_expr=LambdaExpr(params=["x"], body=Variable("x")),
            false_expr=0,
        )
        assert _contains_nested_or_lambda(lambda_in_ternary) is True


class TestNestedDefAndNonlocalClosures:
    def test_nested_def_lifting_and_param_capture(self):
        code = """
def multiply(n):
    factor = 2
    def inner(m):
        return n * m * factor
    return inner
"""
        prog = parse_code(code)
        lifter = ClosureLifterPass()
        out = lifter.run(prog)

        assert "__nested_multiply_inner" in lifter.top_level_funcs
        assert "multiply" in lifter.top_level_funcs

        lifted_inner = lifter.top_level_funcs["__nested_multiply_inner"]
        assert lifted_inner.params == ["m"]
        assert isinstance(lifted_inner.body[0], ReturnStatement)
        ret_expr = lifted_inner.body[0].value
        assert isinstance(ret_expr, Expression)
        assert ret_expr.right == Variable("__closure_multiply_factor")
        assert ret_expr.left.left == Variable("__closure_multiply_n")
        assert ret_expr.left.right == Variable("m")

        outer_fn = lifter.top_level_funcs["multiply"]
        # First statement captures parameter `n` into `__closure_multiply_n`
        assert outer_fn.body[0] == AssignmentStatement(
            variable=Variable("__closure_multiply_n"),
            value=Variable("n"),
        )
        # Second statement assigns `__closure_multiply_factor = 2`
        assert outer_fn.body[1] == AssignmentStatement(
            variable=Variable("__closure_multiply_factor"),
            value=2,
        )
        # Third statement returns `Variable("__nested_multiply_inner")`
        assert outer_fn.body[2] == ReturnStatement(value=Variable("__nested_multiply_inner"))
        assert lifter.closure_bindings["multiply"] == {
            "n": "__closure_multiply_n",
            "factor": "__closure_multiply_factor",
        }

    def test_nonlocal_counter_closure(self):
        code = """
def outer():
    n = 5
    def inner():
        nonlocal n
        n += 1
        return n
    return inner

fn = outer()
res1 = fn()
res2 = fn()
"""
        prog = parse_code(code)
        lifter = ClosureLifterPass()
        out = lifter.run(prog)

        lifted_inner = lifter.top_level_funcs["__nested_outer_inner"]
        # `nonlocal n` statement is stripped; `n` is rewritten to `__closure_outer_n`
        assert len(lifted_inner.body) == 2
        assert lifted_inner.body[0] == AssignmentStatement(
            variable=Variable("__closure_outer_n"),
            value=Expression(Variable("__closure_outer_n"), "+", 1),
        )
        assert lifted_inner.body[1] == ReturnStatement(value=Variable("__closure_outer_n"))

        outer_fn = lifter.top_level_funcs["outer"]
        assert outer_fn.body == [
            AssignmentStatement(variable=Variable("__closure_outer_n"), value=5),
            ReturnStatement(value=Variable("__nested_outer_inner")),
        ]
        assert lifter.func_return_aliases["outer"] == "__nested_outer_inner"
        assert lifter.func_var_aliases["fn"] == "__nested_outer_inner"
        assert lifter.closure_bindings["outer"] == {"n": "__closure_outer_n"}
        assert lifter.closure_bindings["__nested_outer_inner"] == {"n": "__closure_outer_n"}

    def test_unbound_nonlocal_raises_syntax_error(self):
        code = """
def broken():
    nonlocal missing_var
    missing_var = 1
"""
        prog = parse_code(code)
        lifter = ClosureLifterPass()
        with pytest.raises(SyntaxError, match="no binding for nonlocal 'missing_var' found"):
            lifter.run(prog)


class TestLambdaLiftingAndFuncReturnAliases:
    def test_lambda_lifting_and_lexical_capture(self):
        code = """
square = lambda x: x * x

def make_adder(base):
    return lambda x: base + x

add10 = make_adder(10)
val = add10(5)
"""
        prog = parse_code(code)
        lifter = ClosureLifterPass()
        out = lifter.run(prog)

        assert lifter.lambda_counter == 2
        assert "__lambda_1" in lifter.top_level_funcs
        assert "__lambda_2" in lifter.top_level_funcs

        lam1 = lifter.top_level_funcs["__lambda_1"]
        assert lam1.params == ["x"]
        assert lam1.body == [
            ReturnStatement(value=Expression(Variable("x"), "*", Variable("x")))
        ]

        lam2 = lifter.top_level_funcs["__lambda_2"]
        assert lam2.params == ["x"]
        assert lam2.body == [
            ReturnStatement(
                value=Expression(Variable("__closure_make_adder_base"), "+", Variable("x"))
            )
        ]

        assert lifter.func_return_aliases["make_adder"] == "__lambda_2"
        assert lifter.func_var_aliases["square"] == "__lambda_1"
        assert lifter.func_var_aliases["add10"] == "__lambda_2"
        assert lifter.closure_bindings["__lambda_2"] == {"base": "__closure_make_adder_base"}

    def test_select_operation_if_elif_returning_functions_and_lambdas(self):
        code = """
def sum_op(a, b):
    return a + b

def subtract_op(a, b):
    return a - b

def select_operation(choice):
    if choice == 1:
        return sum_op
    elif choice == 2:
        return subtract_op
    else:
        return lambda a, b: a * b

op = select_operation(1)
"""
        prog = parse_code(code)
        lifter = ClosureLifterPass()
        out = lifter.run(prog)

        assert "__lambda_1" in lifter.top_level_funcs
        assert "select_operation" in lifter.func_return_aliases
        assert "op" in lifter.func_var_aliases

        select_fn = lifter.top_level_funcs["select_operation"]
        assert select_fn.body[0] == AssignmentStatement(
            variable=Variable("__closure_select_operation_choice"),
            value=Variable("choice"),
        )
        if_elif_stmt = select_fn.body[1]
        assert isinstance(if_elif_stmt, IfElifStatement)
        assert if_elif_stmt.else_body == [ReturnStatement(value=Variable("__lambda_1"))]

        # Also verify direct `_process_if_elif` and `_process_statement` calls
        direct_if_elif = lifter._process_if_elif(
            IfElifStatement(
                conditions=[Condition(Variable("c"), "==", 1)],
                bodies=[[ReturnStatement(value=LambdaExpr(params=["k"], body=Variable("k")))]],
                else_body=[ReturnStatement(value=Variable("c"))],
            ),
            enclosing_env={"c": "__closure_fn_c"},
        )
        assert direct_if_elif.conditions[0].left == Variable("__closure_fn_c")
        assert direct_if_elif.bodies[0] == [ReturnStatement(value=Variable("__lambda_2"))]
        assert direct_if_elif.else_body == [ReturnStatement(value=Variable("__closure_fn_c"))]


class TestVariableIsolationAndScopes:
    def test_local_variable_isolation_and_global_declaration(self):
        code = """
name = "Tom"

def say_hi_shadow():
    name = "Bob"
    count = 1
    return name

def say_hi_global():
    global name
    name = "BobGlobal"
    return name
"""
        prog = parse_code(code)
        lifter = ClosureLifterPass()
        out = lifter.run(prog)

        shadow_fn = lifter.top_level_funcs["say_hi_shadow"]
        assert shadow_fn.body == [
            AssignmentStatement(
                variable=Variable("__local_say_hi_shadow_name"),
                value="Bob",
            ),
            AssignmentStatement(
                variable=Variable("__local_say_hi_shadow_count"),
                value=1,
            ),
            ReturnStatement(value=Variable("__local_say_hi_shadow_name")),
        ]

        global_fn = lifter.top_level_funcs["say_hi_global"]
        # `global name` stripped; `name` remains global `Variable("name")`
        assert global_fn.body == [
            AssignmentStatement(variable=Variable("name"), value="BobGlobal"),
            ReturnStatement(value=Variable("name")),
        ]

    def test_read_before_write_shadowing_raises_name_error(self):
        code = """
name = "Tom"
def say_hi():
    print(name)
    name = "Bob"
say_hi()
"""
        prog = parse_code(code)
        lifter = ClosureLifterPass()
        with pytest.raises(NameError, match="cannot access local variable 'name'"):
            lifter.run(prog)


class TestReflectiveVarAndLambdaRewriter:
    def test_structural_recursion_across_complex_ast_nodes(self):
        lifter = ClosureLifterPass()
        rename_map = {
            "x": "__local_fn_x",
            "arr": "__local_fn_arr",
            "obj": "__local_fn_obj",
            "i": "__local_fn_i",
            "err": "__local_fn_err",
        }
        func_map = {"helper": "__nested_fn_helper"}

        stmts = [
            IfStatement(
                condition=Condition(Variable("x"), ">", 0),
                body=[
                    ArrayAssignment(
                        target=ArrayAccess(array="arr", index=Variable("x")),
                        value=SliceExpr(
                            object="arr",
                            start=Variable("x"),
                            stop=TernaryExpr(
                                condition=Condition(Variable("x"), "==", 1),
                                true_expr=Variable("x"),
                                false_expr=2,
                            ),
                            step=1,
                        ),
                    ),
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable("obj"), attribute="val"),
                        value=MethodCallExpr(
                            object=Variable("obj"),
                            method_name="compute",
                            args=[
                                FString(parts=["v=", Variable("x")]),
                                DictLiteral(keys=[Variable("x")], values=[ArrayLiteral(elements=[Variable("x")])]),
                                FunctionCall(module=None, function="helper", args=[Variable("x")]),
                            ],
                        ),
                    ),
                ],
                else_body=[
                    WhileStatement(
                        condition=Condition(Variable("x"), "<", 10),
                        body=[
                            ForStatement(
                                variable=Variable("i"),
                                start=0,
                                end=Variable("x"),
                                step=1,
                                body=[
                                    TryStatement(
                                        body=[
                                            AssignmentStatement(
                                                variable=Variable("x"),
                                                value=LambdaExpr(params=["p"], body=Expression(Variable("p"), "+", Variable("x"))),
                                            )
                                        ],
                                        except_clauses=[
                                            ExceptClause(
                                                exc_types=["Exception"],
                                                target="err",
                                                body=[ReturnStatement(value=Variable("err"))],
                                            )
                                        ],
                                    )
                                ],
                            )
                        ],
                    )
                ],
            )
        ]

        rewritten = lifter._rewrite_vars_and_lambdas(stmts, rename_map, func_map, current_func="fn")
        if_node = rewritten[0]
        assert if_node.condition.left == Variable("__local_fn_x")

        arr_assign = if_node.body[0]
        assert arr_assign.target.array == "__local_fn_arr"
        assert arr_assign.target.index == Variable("__local_fn_x")
        assert arr_assign.value.object == "__local_fn_arr"
        assert arr_assign.value.start == Variable("__local_fn_x")
        assert arr_assign.value.stop.true_expr == Variable("__local_fn_x")

        attr_assign = if_node.body[1]
        assert attr_assign.target.object == Variable("__local_fn_obj")
        mcall = attr_assign.value
        assert mcall.object == Variable("__local_fn_obj")
        assert mcall.args[0].parts[1] == Variable("__local_fn_x")
        assert mcall.args[1].keys[0] == Variable("__local_fn_x")
        assert mcall.args[1].values[0].elements[0] == Variable("__local_fn_x")
        assert mcall.args[2].function == "__nested_fn_helper"
        assert mcall.args[2].args[0] == Variable("__local_fn_x")

        while_node = if_node.else_body[0]
        for_node = while_node.body[0]
        assert for_node.variable == Variable("__local_fn_i")
        assert for_node.end == Variable("__local_fn_x")

        try_node = for_node.body[0]
        assert try_node.body[0].variable == Variable("__local_fn_x")
        assert try_node.body[0].value == Variable("__lambda_1")
        assert try_node.except_clauses[0].target == "__local_fn_err"
        assert try_node.except_clauses[0].body[0].value == Variable("__local_fn_err")

    def test_parity_with_function_desugaring_pass(self):
        code = """
def outer():
    n = 5
    def inner():
        nonlocal n
        n += 1
        return n
    return inner

fn = outer()
a = fn()

def multiply(n):
    def inner(m):
        return n * m
    return inner

fn_mul = multiply(5)
b = fn_mul(6)
"""
        prog1 = parse_code(code)
        prog2 = parse_code(code)

        out_closure_pass = ClosureLifterPass().run(prog1)
        out_full_desugar = FunctionDesugaringPass().run(prog2)

        assert out_closure_pass.statements == out_full_desugar.statements
