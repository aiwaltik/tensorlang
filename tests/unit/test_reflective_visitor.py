# tests/unit/test_reflective_visitor.py
from dataclasses import dataclass, field
from typing import Any, List
import pytest

from tensorlang.ast.base import ASTNode
from tensorlang.ast.statements import (
    Program, PrintStatement, AssignmentStatement, IfStatement,
    IfElifStatement, WhileStatement, ForStatement, FunctionDefStatement,
    ReturnStatement, ExceptClause, TryStatement, UnpackAssignment, DelStatement
)
from tensorlang.ast.expressions import (
    Variable, FunctionCall, Expression, ArrayAccess, AttributeAccess,
    MethodCallExpr, LambdaExpr, StarredArg, DoubleStarredArg, SliceExpr,
    CompClause, ListComp, DictComp, TernaryExpr
)
from tensorlang.ast.conditions import Condition
from tensorlang.ast.literals import ArrayLiteral, SetLiteral
from tensorlang.ast.visitor import (
    ASTVisitor, ASTTransformer, HoistingASTTransformer,
    ASTCollector, find_nodes, any_node, transform_bottom_up
)


class _VarNameCollector(ASTVisitor):
    """Collects variable names using only reflective generic_visit."""
    def __init__(self):
        self.names: List[str] = []

    def visit_Variable(self, node: Variable):
        self.names.append(node.name)


class _VarRenamer(ASTTransformer):
    """Renames variables by appending a suffix."""
    def __init__(self, suffix: str = "_new"):
        self.suffix = suffix

    def visit_Variable(self, node: Variable) -> Variable:
        return Variable(f"{node.name}{self.suffix}")


def test_reflective_visitor_slice_ternary_comprehensions_lambda():
    slice_node = SliceExpr(
        object=Variable("arr"),
        start=Variable("s"),
        stop=Variable("e"),
        step=Variable("st"),
    )
    ternary_node = TernaryExpr(
        true_expr=Variable("t_val"),
        condition=Condition(Variable("c_left"), ">", Variable("c_right")),
        false_expr=Variable("f_val"),
    )
    list_comp = ListComp(
        element=Expression(Variable("x"), "+", Variable("offset")),
        clauses=[
            CompClause(
                target=Variable("x"),
                iterable=Variable("items"),
                conditions=[Condition(Variable("x"), ">", Variable("min_val"))],
            )
        ],
    )
    dict_comp = DictComp(
        key=Variable("k"),
        value=Variable("v"),
        clauses=[
            CompClause(
                target=[Variable("k"), Variable("v")],
                iterable=Variable("pairs"),
                conditions=[Condition(Variable("v"), "!=", Variable("skip_val"))],
            )
        ],
    )
    lambda_node = LambdaExpr(
        params=["a", "b"],
        body=Expression(Variable("a"), "+", Variable("b")),
        defaults={"b": Variable("default_b")},
    )

    prog = Program(statements=[
        AssignmentStatement(Variable("r1"), slice_node),
        AssignmentStatement(Variable("r2"), ternary_node),
        AssignmentStatement(Variable("r3"), list_comp),
        AssignmentStatement(Variable("r4"), dict_comp),
        AssignmentStatement(Variable("r5"), lambda_node),
    ])

    collector = _VarNameCollector()
    collector.visit(prog)
    expected = [
        "r1", "arr", "s", "e", "st",
        "r2", "t_val", "c_left", "c_right", "f_val",
        "r3", "x", "offset", "x", "items", "x", "min_val",
        "r4", "k", "v", "k", "v", "pairs", "v", "skip_val",
        "r5", "a", "b", "default_b",
    ]
    assert collector.names == expected

    renamer = _VarRenamer("_1")
    renamer.visit(prog)

    collector_after = _VarNameCollector()
    collector_after.visit(prog)
    assert collector_after.names == [f"{n}_1" for n in expected]


def test_reflective_visitor_loops_try_method_funcdef_unpack_del():
    for_stmt = ForStatement(
        variable=Variable("item"),
        iterable=Variable("seq"),
        body=[AssignmentStatement(Variable("acc"), Expression(Variable("acc"), "+", Variable("item")))],
        else_body=[PrintStatement(value=Variable("done_for"))],
    )
    while_stmt = WhileStatement(
        condition=Condition(Variable("flag"), "==", Variable("active")),
        body=[AssignmentStatement(Variable("flag"), Variable("next_flag"))],
        else_body=[PrintStatement(value=Variable("done_while"))],
    )
    try_stmt = TryStatement(
        body=[
            UnpackAssignment(
                targets=[Variable("u1"), StarredArg(Variable("u_rest"))],
                value=MethodCallExpr(
                    object=AttributeAccess(object=Variable("holder"), attribute="inner"),
                    method_name="fetch",
                    args=[
                        StarredArg(Variable("pos_args")),
                        DoubleStarredArg(Variable("kw_args")),
                        SetLiteral(elements=[Variable("set_elem")]),
                    ],
                ),
            ),
            DelStatement(target=ArrayAccess(array=Variable("matrix"), index=Variable("idx"))),
        ],
        except_clauses=[
            ExceptClause(
                exc_types=["ValueError"],
                target="err",
                body=[PrintStatement(value=Variable("err_var"))],
            )
        ],
        else_body=[PrintStatement(value=Variable("try_ok"))],
        finally_body=[PrintStatement(value=Variable("try_cleanup"))],
    )
    fn_def = FunctionDefStatement(
        name="compute",
        params=["p"],
        defaults={"p": Variable("default_p")},
        body=[for_stmt, while_stmt, try_stmt, ReturnStatement(Variable("acc"))],
    )

    collector = _VarNameCollector()
    collector.visit(fn_def)
    expected = [
        "item", "acc", "acc", "item", "seq", "done_for",
        "flag", "active", "flag", "next_flag", "done_while",
        "u1", "u_rest", "holder", "pos_args", "kw_args", "set_elem",
        "matrix", "idx", "err_var", "try_ok", "try_cleanup",
        "acc", "default_p",
    ]
    assert collector.names == expected

    renamer = _VarRenamer("_x")
    renamer.visit(fn_def)

    collector_after = _VarNameCollector()
    collector_after.visit(fn_def)
    assert collector_after.names == [f"{n}_x" for n in expected]


def test_generic_visit_custom_node_and_metadata_skipping():
    @dataclass
    class CustomExprNode(ASTNode):
        primary: Any
        nested_list: List[Any] = field(default_factory=list)
        nested_dict: dict = field(default_factory=dict)

    node = CustomExprNode(
        primary=Variable("p"),
        nested_list=[Variable("l1"), [Variable("l2")]],
        nested_dict={"k": Variable("d1")},
    )
    # Attach metadata fields that must be skipped even if they hold ASTNode-like values
    node._private_node = Variable("should_skip_private")
    node.location = Variable("should_skip_loc")
    node.line_num = 42
    node.source_line = "x = 1"
    node.orig_def_class = Variable("should_skip_meta")

    collector = _VarNameCollector()
    collector.visit(node)
    assert collector.names == ["p", "l1", "l2", "d1"]

    renamer = _VarRenamer("_z")
    renamer.visit(node)
    assert node.primary.name == "p_z"
    assert node.nested_list[0].name == "l1_z"
    assert node.nested_list[1][0].name == "l2_z"
    assert node.nested_dict["k"].name == "d1_z"
    assert node._private_node.name == "should_skip_private"

    # Also test FunctionCall.arguments synchronization with FunctionCall.args
    call = FunctionCall(module=None, function="foo", args=[Variable("arg1")])
    call.arguments = call.args
    renamer.visit(call)
    assert call.args[0].name == "arg1_z"
    assert call.arguments == call.args


class _CallHoister(HoistingASTTransformer):
    """Hoists FunctionCall nodes out of expressions into temporary assignments."""
    def visit_AssignmentStatement(self, node: AssignmentStatement) -> AssignmentStatement:
        node.variable = self.visit(node.variable)
        # Allow top-level RHS call to stay, hoist only nested calls inside expressions
        if isinstance(node.value, FunctionCall):
            node.value.args = [self.visit(a) for a in node.value.args]
            return node
        node.value = self.visit(node.value)
        return node

    def visit_FunctionCall(self, node: FunctionCall) -> Any:
        node = super().visit_FunctionCall(node)
        return self.emit_temp(node, prefix="_call")


def test_hoisting_ast_transformer():
    # x = foo(bar(1)) + baz(2)
    assign_stmt = AssignmentStatement(
        variable=Variable("x"),
        value=Expression(
            left=FunctionCall(None, "foo", [FunctionCall(None, "bar", [1])]),
            operator="+",
            right=FunctionCall(None, "baz", [2]),
        ),
    )
    assign_stmt.line_num = 10
    assign_stmt.source_line = "x = foo(bar(1)) + baz(2)"

    # if check(x) > 0:
    #     return compute(x) + 1
    # else:
    #     return fallback(x) + 2
    if_stmt = IfStatement(
        condition=Condition(FunctionCall(None, "check", [Variable("x")]), ">", 0),
        body=[
            ReturnStatement(
                Expression(FunctionCall(None, "compute", [Variable("x")]), "+", 1)
            )
        ],
        else_body=[
            ReturnStatement(
                Expression(FunctionCall(None, "fallback", [Variable("x")]), "+", 2)
            )
        ],
    )

    prog = Program(statements=[assign_stmt, if_stmt])
    hoister = _CallHoister()
    hoister.visit(prog)

    # Top-level statements should be:
    # 0: _call_0 = bar(1)
    # 1: _call_1 = foo(_call_0)
    # 2: _call_2 = baz(2)
    # 3: x = _call_1 + _call_2
    # 4: _call_3 = check(x)
    # 5: if _call_3 > 0: ...
    assert len(prog.statements) == 6
    s0, s1, s2, s3, s4, s5 = prog.statements

    assert isinstance(s0, AssignmentStatement) and s0.variable.name == "_call_0"
    assert isinstance(s0.value, FunctionCall) and s0.value.function == "bar"
    assert getattr(s0, "line_num", None) == 10
    assert getattr(s0, "source_line", None) == "x = foo(bar(1)) + baz(2)"

    assert isinstance(s1, AssignmentStatement) and s1.variable.name == "_call_1"
    assert isinstance(s1.value, FunctionCall) and s1.value.function == "foo"
    assert isinstance(s1.value.args[0], Variable) and s1.value.args[0].name == "_call_0"

    assert isinstance(s2, AssignmentStatement) and s2.variable.name == "_call_2"
    assert isinstance(s2.value, FunctionCall) and s2.value.function == "baz"

    assert isinstance(s3, AssignmentStatement) and s3.variable.name == "x"
    assert isinstance(s3.value, Expression)
    assert s3.value.left.name == "_call_1"
    assert s3.value.right.name == "_call_2"

    assert isinstance(s4, AssignmentStatement) and s4.variable.name == "_call_3"
    assert isinstance(s4.value, FunctionCall) and s4.value.function == "check"

    assert isinstance(s5, IfStatement)
    assert isinstance(s5.condition.left, Variable) and s5.condition.left.name == "_call_3"

    # Inside if body: [_call_4 = compute(x), return _call_4 + 1]
    assert len(s5.body) == 2
    assert isinstance(s5.body[0], AssignmentStatement) and s5.body[0].variable.name == "_call_4"
    assert isinstance(s5.body[1], ReturnStatement)
    assert s5.body[1].value.left.name == "_call_4"

    # Inside else body: [_call_5 = fallback(x), return _call_5 + 2]
    assert len(s5.else_body) == 2
    assert isinstance(s5.else_body[0], AssignmentStatement) and s5.else_body[0].variable.name == "_call_5"
    assert isinstance(s5.else_body[1], ReturnStatement)
    assert s5.else_body[1].value.left.name == "_call_5"


def test_hoisting_emit_many_and_loops():
    class _MultiEmitter(HoistingASTTransformer):
        def visit_Variable(self, node: Variable) -> Variable:
            if node.name == "trigger":
                s1 = AssignmentStatement(Variable(self.alloc_temp("_ step")), 10)
                s2 = AssignmentStatement(Variable(self.alloc_temp("_step")), 20)
                self.emit_many([s1, s2])
                return self.emit_temp(30, prefix="_val")
            return node

    while_stmt = WhileStatement(
        condition=Condition(Variable("i"), "<", 5),
        body=[AssignmentStatement(Variable("y"), Variable("trigger"))],
        else_body=[PrintStatement(value=Variable("trigger"))],
    )
    prog = Program(statements=[while_stmt])
    _MultiEmitter().visit(prog)

    w = prog.statements[0]
    assert isinstance(w, WhileStatement)
    assert len(w.body) == 4
    assert isinstance(w.body[3], AssignmentStatement)
    assert w.body[3].variable.name == "y"
    assert w.body[3].value.name == "_val_2"

    assert len(w.else_body) == 4
    assert isinstance(w.else_body[3], PrintStatement)
    assert w.else_body[3].value.name == "_val_5"



def test_find_nodes_any_node_and_transform_bottom_up():
    expr = Expression(
        left=Expression(left=Variable("a"), operator="+", right=Variable("b")),
        operator="*",
        right=ArrayLiteral(elements=[Variable("c"), Expression(1, "+", 2)]),
    )
    stmt = AssignmentStatement(variable=Variable("res"), value=expr)
    prog = Program(statements=[stmt])

    vars_found = find_nodes(prog, lambda n: isinstance(n, Variable))
    assert [v.name for v in vars_found] == ["res", "a", "b", "c"]

    collector = ASTCollector(lambda n: isinstance(n, Expression))
    exprs_found = collector.collect(prog)
    assert len(exprs_found) == 3

    assert any_node(prog, lambda n: isinstance(n, Variable) and n.name == "c") is True
    assert any_node(prog, lambda n: isinstance(n, Variable) and n.name == "nonexistent") is False

    # Test bottom-up transformation: fold integer additions and upper-case variable names
    visit_order: List[str] = []

    def bottom_up_fn(node: ASTNode) -> Any:
        visit_order.append(node.__class__.__name__)
        if isinstance(node, Variable):
            return Variable(node.name.upper())
        if isinstance(node, Expression) and isinstance(node.left, int) and isinstance(node.right, int):
            if node.operator == "+":
                return node.left + node.right
            if node.operator == "*":
                return node.left * node.right
        return node

    # Nested constant expression: (2 + 3) * 4 -> should fold bottom-up in a single pass to 20
    nested_const = Expression(
        left=Expression(left=2, operator="+", right=3),
        operator="*",
        right=4,
    )
    folded = transform_bottom_up(nested_const, bottom_up_fn)
    assert folded == 20

    visit_order.clear()
    transformed_prog = transform_bottom_up(prog, bottom_up_fn)
    assert visit_order[-1] == "Program"
    assert transformed_prog.statements[0].variable.name == "RES"
    assert transformed_prog.statements[0].value.right.elements[1] == 3
    assert [v.name for v in find_nodes(transformed_prog, lambda n: isinstance(n, Variable))] == [
        "RES", "A", "B", "C"
    ]
