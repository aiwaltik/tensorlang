# tests/unit/test_oop_lowerer.py
import pytest

from tensorlang.ast import (
    AssignmentStatement,
    AttributeAccess,
    AttributeAssignment,
    ArrayAccess,
    ArrayAssignment,
    BooleanLiteral,
    ClassDefStatement,
    Condition,
    ExceptClause,
    Expression,
    FString,
    FunctionCall,
    FunctionDefStatement,
    IfStatement,
    MethodCallExpr,
    ObjectInstantiation,
    PrintStatement,
    RaiseStatement,
    ReturnStatement,
    TryStatement,
    Variable,
)
from tensorlang.semantics.desugar_pkg.oop_lowerer import OOPLowererMixin


class DummyOOPLowerer(OOPLowererMixin):
    def __init__(self) -> None:
        self.temp_counter = 0


def _get_class(stmts, name: str) -> ClassDefStatement:
    for s in stmts:
        if isinstance(s, ClassDefStatement) and s.name == name:
            return s
    raise KeyError(f"Class {name} not found")


def _get_method(cls_stmt: ClassDefStatement, full_name: str) -> FunctionDefStatement:
    for m in cls_stmt.methods:
        if m.name == full_name:
            return m
    raise KeyError(f"Method {full_name} not found in {cls_stmt.name}")


def test_diamond_inheritance_c3_mro():
    lowerer = DummyOOPLowerer()
    # Diamond:
    #     A (defines who -> "A", ping -> "A")
    #    / \
    #   B   C (C overrides who -> "C")
    #    \ /
    #     D(B, C)
    cls_a = ClassDefStatement(
        name="A",
        base_classes=[],
        methods=[
            FunctionDefStatement(name="A_who", params=["self"], body=[ReturnStatement(value="A")]),
            FunctionDefStatement(name="A_ping", params=["self"], body=[ReturnStatement(value="A_ping")]),
        ],
    )
    cls_b = ClassDefStatement(
        name="B",
        base_classes=["A"],
        methods=[
            FunctionDefStatement(
                name="B_ping",
                params=["self"],
                body=[
                    ReturnStatement(
                        value=MethodCallExpr(object=Variable("__super__"), method_name="who", args=[])
                    )
                ],
            )
        ],
    )
    cls_c = ClassDefStatement(
        name="C",
        base_classes=["A"],
        methods=[
            FunctionDefStatement(name="C_who", params=["self"], body=[ReturnStatement(value="C")]),
        ],
    )
    cls_d = ClassDefStatement(
        name="D",
        base_classes=["B", "C"],
        methods=[],
    )

    stmts = [
        cls_a,
        cls_b,
        cls_c,
        cls_d,
        AssignmentStatement(variable=Variable("d"), value=FunctionCall(module=None, function="D", args=[])),
        AssignmentStatement(
            variable=Variable("res"),
            value=MethodCallExpr(object=Variable("d"), method_name="who", args=[]),
        ),
    ]
    out = lowerer._desugar_oop(stmts)
    d_cls = _get_class(out, "D")

    # C3 MRO for D(B, C) where B(A) and C(A) must be ['D', 'B', 'C', 'A']
    assert getattr(d_cls, "mro", None) == ["D", "B", "C", "A"]

    # D_who must come from C (not A!)
    d_who = _get_method(d_cls, "D_who")
    assert d_who.orig_def_class == "C"
    assert isinstance(d_who.body[0], ReturnStatement)
    assert d_who.body[0].value == "C"

    # In D's inherited B_ping (named D_ping with orig_def_class='B'),
    # super().who() must dispatch to the next class in D's MRO after B, which is C_who!
    d_ping = _get_method(d_cls, "D_ping")
    assert isinstance(d_ping.body[0], ReturnStatement)
    super_call = d_ping.body[0].value
    assert isinstance(super_call, FunctionCall)
    assert super_call.function == "C_who"


def test_c3_mro_fallback_to_dfs_on_inconsistent_hierarchy():
    lowerer = DummyOOPLowerer()
    cls_a = ClassDefStatement(name="A", base_classes=[], methods=[])
    cls_b = ClassDefStatement(name="B", base_classes=[], methods=[])
    cls_x = ClassDefStatement(name="X", base_classes=["A", "B"], methods=[])
    cls_y = ClassDefStatement(name="Y", base_classes=["B", "A"], methods=[])
    cls_z = ClassDefStatement(name="Z", base_classes=["X", "Y"], methods=[])

    out = lowerer._desugar_oop([cls_a, cls_b, cls_x, cls_y, cls_z])
    z_cls = _get_class(out, "Z")
    assert getattr(z_cls, "mro", None) == ["Z", "X", "A", "B", "Y"]


def test_dunder_len_dispatch():
    lowerer = DummyOOPLowerer()
    cls_bag = ClassDefStatement(
        name="Bag",
        base_classes=[],
        methods=[
            FunctionDefStatement(
                name="Bag___init__",
                params=["self", "n"],
                body=[
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable("self"), attribute="n"),
                        value=Variable("n"),
                    )
                ],
            ),
            FunctionDefStatement(
                name="Bag___len__",
                params=["self"],
                body=[
                    ReturnStatement(
                        value=AttributeAccess(object=Variable("self"), attribute="n")
                    )
                ],
            ),
        ],
    )
    stmts = [
        cls_bag,
        AssignmentStatement(
            variable=Variable("b"),
            value=FunctionCall(module=None, function="Bag", args=[7]),
        ),
        AssignmentStatement(
            variable=Variable("sz"),
            value=FunctionCall(module=None, function="len", args=[Variable("b")]),
        ),
    ]
    out = lowerer._desugar_oop(stmts)
    assign_sz = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "sz"][0]
    assert isinstance(assign_sz.value, FunctionCall)
    assert assign_sz.value.function == "Bag___len__"
    assert len(assign_sz.value.args) == 1
    assert isinstance(assign_sz.value.args[0], Variable)
    assert assign_sz.value.args[0].name == "b"


def test_dunder_call_dispatch():
    lowerer = DummyOOPLowerer()
    cls_adder = ClassDefStatement(
        name="Adder",
        base_classes=[],
        methods=[
            FunctionDefStatement(
                name="Adder___init__",
                params=["self", "base"],
                body=[
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable("self"), attribute="base"),
                        value=Variable("base"),
                    )
                ],
            ),
            FunctionDefStatement(
                name="Adder___call__",
                params=["self", "x", "y"],
                body=[
                    ReturnStatement(
                        value=Expression(
                            left=AttributeAccess(object=Variable("self"), attribute="base"),
                            operator="+",
                            right=Expression(left=Variable("x"), operator="+", right=Variable("y")),
                        )
                    )
                ],
            ),
        ],
    )
    stmts = [
        cls_adder,
        AssignmentStatement(
            variable=Variable("add_ten"),
            value=FunctionCall(module=None, function="Adder", args=[10]),
        ),
        AssignmentStatement(
            variable=Variable("total"),
            value=FunctionCall(module=None, function="add_ten", args=[3, 4]),
        ),
        FunctionCall(module=None, function="add_ten", args=[1, 2]),
    ]
    out = lowerer._desugar_oop(stmts)
    assign_total = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "total"][0]
    assert isinstance(assign_total.value, FunctionCall)
    assert assign_total.value.function == "Adder___call__"
    assert len(assign_total.value.args) == 3
    assert isinstance(assign_total.value.args[0], Variable)
    assert assign_total.value.args[0].name == "add_ten"
    assert assign_total.value.args[1:] == [3, 4]

    standalone_call = out[-1]
    assert isinstance(standalone_call, FunctionCall)
    assert standalone_call.function == "Adder___call__"
    assert standalone_call.args[0].name == "add_ten"
    assert standalone_call.args[1:] == [1, 2]


def test_private_name_mangling_with_ast_transformer():
    lowerer = DummyOOPLowerer()
    cls_secret = ClassDefStatement(
        name="Vault",
        base_classes=[],
        class_vars=[
            AssignmentStatement(variable=Variable("__ default_code".replace(" ", "")), value=42)
        ],
        methods=[
            FunctionDefStatement(
                name="Vault___init__",
                params=["self", "pin"],
                body=[
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable("self"), attribute="__pin"),
                        value=Variable("pin"),
                    )
                ],
            ),
            FunctionDefStatement(
                name="Vault___helper",
                params=["self"],
                body=[
                    ReturnStatement(
                        value=AttributeAccess(object=Variable("self"), attribute="__pin")
                    )
                ],
            ),
            FunctionDefStatement(
                name="Vault_reveal",
                params=["self"],
                body=[
                    ReturnStatement(
                        value=MethodCallExpr(object=Variable("self"), method_name="__helper", args=[])
                    )
                ],
            ),
        ],
    )
    out = lowerer._desugar_oop([cls_secret])
    v_cls = _get_class(out, "Vault")
    method_names = {m.name for m in v_cls.methods}
    assert "Vault__Vault__helper" in method_names

    init_m = _get_method(v_cls, "Vault___init__")
    assign_pin = init_m.body[0]
    assert isinstance(assign_pin, AttributeAssignment)
    assert assign_pin.target.attribute == "_Vault__pin"

    reveal_m = _get_method(v_cls, "Vault_reveal")
    ret_call = reveal_m.body[0].value
    assert isinstance(ret_call, FunctionCall)
    assert ret_call.function == "Vault__Vault__helper"


def test_dataclass_synthesis():
    lowerer = DummyOOPLowerer()
    cls_point = ClassDefStatement(
        name="Point",
        base_classes=[],
        decorators=["dataclass(order=True, unsafe_hash=True)"],
        dataclass_fields=[("x", "int", None), ("y", "int", 0)],
        methods=[],
    )
    stmts = [
        cls_point,
        AssignmentStatement(
            variable=Variable("p1"),
            value=FunctionCall(module=None, function="Point", args=[1, 2]),
        ),
        AssignmentStatement(
            variable=Variable("p2"),
            value=FunctionCall(module=None, function="Point", args=[1, 3]),
        ),
        AssignmentStatement(
            variable=Variable("is_lt"),
            value=Condition(left=Variable("p1"), operator="<", right=Variable("p2")),
        ),
        AssignmentStatement(
            variable=Variable("h"),
            value=FunctionCall(module=None, function="hash", args=[Variable("p1")]),
        ),
    ]
    out = lowerer._desugar_oop(stmts)
    p_cls = _get_class(out, "Point")
    m_names = {m.name for m in p_cls.methods}
    for expected in (
        "Point___init__",
        "Point___repr__",
        "Point___eq__",
        "Point___lt__",
        "Point___le__",
        "Point___gt__",
        "Point___ge__",
        "Point___hash__",
        "Point___str__",
    ):
        assert expected in m_names

    lt_assign = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "is_lt"][0]
    assert isinstance(lt_assign.value, FunctionCall)
    assert lt_assign.value.function == "Point___lt__"

    h_assign = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "h"][0]
    assert isinstance(h_assign.value, FunctionCall)
    assert h_assign.value.function == "Point___hash__"


def test_property_getter_setter_and_readonly_error():
    lowerer = DummyOOPLowerer()
    cls_temp = ClassDefStatement(
        name="Thermostat",
        base_classes=[],
        methods=[
            FunctionDefStatement(
                name="Thermostat___init__",
                params=["self", "c"],
                body=[
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable("self"), attribute="_c"),
                        value=Variable("c"),
                    )
                ],
            ),
            FunctionDefStatement(
                name="Thermostat__prop_get_celsius",
                params=["self"],
                body=[
                    ReturnStatement(
                        value=AttributeAccess(object=Variable("self"), attribute="_c")
                    )
                ],
            ),
            FunctionDefStatement(
                name="Thermostat__prop_set_celsius",
                params=["self", "val"],
                body=[
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable("self"), attribute="_c"),
                        value=Variable("val"),
                    )
                ],
            ),
            FunctionDefStatement(
                name="Thermostat__prop_get_kelvin",
                params=["self"],
                body=[
                    ReturnStatement(
                        value=Expression(
                            left=AttributeAccess(object=Variable("self"), attribute="_c"),
                            operator="+",
                            right=273,
                        )
                    )
                ],
            ),
        ],
    )
    stmts = [
        cls_temp,
        AssignmentStatement(
            variable=Variable("t"),
            value=FunctionCall(module=None, function="Thermostat", args=[25]),
        ),
        AssignmentStatement(
            variable=Variable("c_val"),
            value=AttributeAccess(object=Variable("t"), attribute="celsius"),
        ),
        AttributeAssignment(
            target=AttributeAccess(object=Variable("t"), attribute="celsius"),
            value=30,
        ),
    ]
    out = lowerer._desugar_oop(stmts)
    c_assign = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "c_val"][0]
    assert isinstance(c_assign.value, FunctionCall)
    assert c_assign.value.function == "Thermostat__prop_get_celsius"

    setter_call = out[-1]
    assert isinstance(setter_call, FunctionCall)
    assert setter_call.function == "Thermostat__prop_set_celsius"
    assert setter_call.args[1] == 30

    # Assigning to read-only property `kelvin` should raise AttributeError
    bad_stmts = stmts + [
        AttributeAssignment(
            target=AttributeAccess(object=Variable("t"), attribute="kelvin"),
            value=300,
        )
    ]
    with pytest.raises(AttributeError, match="has no setter"):
        lowerer._desugar_oop(bad_stmts)


def test_operator_overloading_and_indexing():
    lowerer = DummyOOPLowerer()
    cls_vec = ClassDefStatement(
        name="Vec",
        base_classes=[],
        methods=[
            FunctionDefStatement(
                name="Vec___init__",
                params=["self", "x"],
                body=[
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable("self"), attribute="x"),
                        value=Variable("x"),
                    )
                ],
            ),
            FunctionDefStatement(
                name="Vec___add__",
                params=["self", "other"],
                body=[
                    ReturnStatement(
                        value=ObjectInstantiation(
                            class_name="Vec",
                            args=[
                                Expression(
                                    left=AttributeAccess(object=Variable("self"), attribute="x"),
                                    operator="+",
                                    right=AttributeAccess(object=Variable("other"), attribute="x"),
                                )
                            ],
                        )
                    )
                ],
            ),
            FunctionDefStatement(
                name="Vec___eq__",
                params=["self", "other"],
                body=[
                    ReturnStatement(
                        value=Condition(
                            left=AttributeAccess(object=Variable("self"), attribute="x"),
                            operator="==",
                            right=AttributeAccess(object=Variable("other"), attribute="x"),
                        )
                    )
                ],
            ),
            FunctionDefStatement(
                name="Vec___contains__",
                params=["self", "item"],
                body=[
                    ReturnStatement(
                        value=Condition(
                            left=AttributeAccess(object=Variable("self"), attribute="x"),
                            operator="==",
                            right=Variable("item"),
                        )
                    )
                ],
            ),
            FunctionDefStatement(
                name="Vec___getitem__",
                params=["self", "idx"],
                body=[
                    ReturnStatement(
                        value=Expression(
                            left=AttributeAccess(object=Variable("self"), attribute="x"),
                            operator="+",
                            right=Variable("idx"),
                        )
                    )
                ],
            ),
            FunctionDefStatement(
                name="Vec___setitem__",
                params=["self", "idx", "val"],
                body=[
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable("self"), attribute="x"),
                        value=Variable("val"),
                    )
                ],
            ),
        ],
    )
    stmts = [
        cls_vec,
        AssignmentStatement(variable=Variable("v1"), value=FunctionCall(module=None, function="Vec", args=[10])),
        AssignmentStatement(variable=Variable("v2"), value=FunctionCall(module=None, function="Vec", args=[20])),
        AssignmentStatement(
            variable=Variable("v3"),
            value=Expression(left=Variable("v1"), operator="+", right=Variable("v2")),
        ),
        AssignmentStatement(
            variable=Variable("neq"),
            value=Condition(left=Variable("v1"), operator="!=", right=Variable("v2")),
        ),
        AssignmentStatement(
            variable=Variable("has_ten"),
            value=Condition(left=10, operator="in", right=Variable("v1")),
        ),
        AssignmentStatement(
            variable=Variable("elem"),
            value=ArrayAccess(array="v1", index=0),
        ),
        ArrayAssignment(target=ArrayAccess(array="v1", index=0), value=99),
    ]
    out = lowerer._desugar_oop(stmts)
    v3_assign = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "v3"][0]
    assert isinstance(v3_assign.value, FunctionCall)
    assert v3_assign.value.function == "Vec___add__"

    # != falls back to negated __eq__ when __ne__ is not defined
    neq_assign = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "neq"][0]
    assert isinstance(neq_assign.value, Condition)
    assert neq_assign.value.operator == "=="
    assert neq_assign.value.right == 0
    assert isinstance(neq_assign.value.left, FunctionCall)
    assert neq_assign.value.left.function == "Vec___eq__"

    in_assign = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "has_ten"][0]
    assert isinstance(in_assign.value, FunctionCall)
    assert in_assign.value.function == "Vec___contains__"

    elem_assign = [s for s in out if isinstance(s, AssignmentStatement) and s.variable.name == "elem"][0]
    assert isinstance(elem_assign.value, FunctionCall)
    assert elem_assign.value.function.startswith("Vec___getitem____lit_")

    setitem_call = out[-1]
    assert isinstance(setitem_call, FunctionCall)
    assert setitem_call.function == "Vec___setitem__"


def test_custom_exception_hierarchy_matching():
    lowerer = DummyOOPLowerer()
    cls_app_err = ClassDefStatement(
        name="AppError",
        base_classes=["ValueError"],
        methods=[],
    )
    cls_db_err = ClassDefStatement(
        name="DatabaseError",
        base_classes=["AppError"],
        methods=[],
    )
    try_stmt = TryStatement(
        body=[
            RaiseStatement(
                exception=FunctionCall(module=None, function="DatabaseError", args=["connection lost"])
            )
        ],
        except_clauses=[
            ExceptClause(
                exc_types=["AppError"],
                target="err",
                body=[PrintStatement(values=[Variable("err")])],
            ),
            ExceptClause(
                exc_types=["ValueError"],
                target="verr",
                body=[],
            ),
            ExceptClause(
                exc_types=["Exception"],
                target="any_err",
                body=[],
            ),
        ],
    )
    out = lowerer._desugar_oop([cls_app_err, cls_db_err, try_stmt])
    lowered_try = [s for s in out if isinstance(s, TryStatement)][0]
    raise_stmt = lowered_try.body[0]
    assert isinstance(raise_stmt, RaiseStatement)
    assert raise_stmt.exc_class_name == "DatabaseError"
    db_exc_id = raise_stmt.exc_type_id
    assert db_exc_id >= 100

    # Clause 0 catches AppError -> must match both AppError and its subclass DatabaseError!
    c0 = lowered_try.except_clauses[0]
    assert not c0.match_all
    assert db_exc_id in c0.match_ids
    assert len(c0.match_ids) == 2
    assert c0.target_is_obj is True

    # Clause 1 catches ValueError (builtin id 10) -> must match ValueError (10) AND custom subclasses AppError & DatabaseError!
    c1 = lowered_try.except_clauses[1]
    assert not c1.match_all
    assert 10 in c1.match_ids
    assert db_exc_id in c1.match_ids
    assert len(c1.match_ids) == 3

    # Clause 2 catches Exception -> match_all is True
    c2 = lowered_try.except_clauses[2]
    assert c2.match_all is True


def test_visitor_helpers():
    lowerer = DummyOOPLowerer()
    body = [
        IfStatement(
            condition=BooleanLiteral(True),
            body=[
                AttributeAssignment(
                    target=AttributeAccess(object=Variable("self"), attribute="a"),
                    value=1,
                ),
                AttributeAssignment(
                    target=AttributeAccess(object=Variable("ext"), attribute="b"),
                    value=2,
                ),
            ],
            else_body=[
                TryStatement(
                    body=[RaiseStatement(exception="err")],
                    except_clauses=[],
                )
            ],
        )
    ]
    self_attrs = set()
    lowerer._collect_self_assigned_attrs(body, self_attrs)
    assert self_attrs == {"a"}

    ext_attrs = set()
    lowerer._collect_external_instance_attrs(body, {"MyClass"}, ext_attrs)
    assert ext_attrs == {"b"}

    assert lowerer._has_try_or_raise(body) is True
    assert lowerer._has_try_or_raise([AssignmentStatement(variable=Variable("x"), value=1)]) is False
