# tests/unit/test_ast_namespacer.py
import copy
from tensorlang.ast import (
    ASTTransformer, Program, AssignmentStatement, UnpackAssignment,
    IfStatement, IfElifStatement, WhileStatement, ForStatement,
    FunctionDefStatement, GlobalStatement, NonlocalStatement, ReturnStatement,
    ClassDefStatement, AttributeAssignment, ExceptClause, TryStatement,
    DelStatement, Variable, KeywordArgument, FunctionCall, Expression,
    ArrayAccess, AttributeAccess, ObjectInstantiation, MethodCallExpr,
    ModuleAttribute, LambdaExpr, StarredArg, DoubleStarredArg, SliceExpr,
    CompClause, ListComp, DictComp, TernaryExpr, SetLiteral, Condition
)
from tensorlang.frontend.parser import Parser
from tensorlang.frontend.preprocessor import namespacer as orig_namespacer
from tensorlang.frontend.preprocessor import ast_namespacer as new_namespacer
from tensorlang.frontend.preprocessor.ast_namespacer import (
    Namespacer, NamespaceTransformer, CallRewriteTransformer, _FullASTTransformer
)


def _parse(code: str) -> Program:
    lines = [line for line in code.strip().splitlines()]
    return Parser().parse(lines, validate=False)


def _assert_namespace_parity(prog: Program, prefix: str = "mod", **kwargs) -> Program:
    prog_orig = copy.deepcopy(prog)
    prog_new = copy.deepcopy(prog)
    res_orig = orig_namespacer.NamespaceTransformer(prefix, **kwargs).visit(prog_orig)
    res_new = NamespaceTransformer(prefix, **kwargs).visit(prog_new)
    assert res_new == res_orig
    return res_new


def _assert_rewrite_parity(prog: Program, **kwargs) -> Program:
    prog_orig = copy.deepcopy(prog)
    prog_new = copy.deepcopy(prog)
    res_orig = orig_namespacer.CallRewriteTransformer(**kwargs).visit(prog_orig)
    res_new = CallRewriteTransformer(**kwargs).visit(prog_new)
    assert res_new == res_orig
    return res_new


def test_exports_and_reflective_inheritance():
    assert Namespacer is NamespaceTransformer
    assert issubclass(NamespaceTransformer, ASTTransformer)
    assert issubclass(CallRewriteTransformer, ASTTransformer)
    assert issubclass(_FullASTTransformer, ASTTransformer)
    # Verify _FullASTTransformer has no redundant visit_* boilerplate
    own_visit_methods = [k for k in _FullASTTransformer.__dict__ if k.startswith("visit_")]
    assert own_visit_methods == []


def test_namespace_functions_and_decorators():
    prog = Program(statements=[
        FunctionDefStatement(
            name="compute",
            params=["x", "y"],
            pos_only=["p"],
            kw_only=["flag"],
            vararg="args",
            kwarg="kwargs",
            defaults={"y": Variable("DEFAULT_Y"), "flag": Variable("True")},
            decorators=["property", "custom_dec", "val.setter"],
            body=[
                GlobalStatement(names=["SHARED", "len"]),
                NonlocalStatement(names=["outer_var"]),
                AssignmentStatement(
                    variable=Variable("res"),
                    value=Expression(Variable("x"), "+", Variable("y"))
                ),
                ReturnStatement(value=FunctionCall(
                    module=None,
                    function="helper",
                    args=[
                        Variable("res"),
                        KeywordArgument(name="scale", value=Variable("SHARED")),
                        StarredArg(value=Variable("args")),
                        DoubleStarredArg(value=Variable("kwargs")),
                    ]
                ))
            ]
        )
    ])
    res = _assert_namespace_parity(prog, prefix="math_lib")
    fn = res.statements[0]
    assert fn.name == "math_lib_compute"
    assert fn.params == ["math_lib_x", "math_lib_y"]
    assert fn.pos_only == ["math_lib_p"]
    assert fn.kw_only == ["math_lib_flag"]
    assert fn.vararg == "math_lib_args"
    assert fn.kwarg == "math_lib_kwargs"
    assert list(fn.defaults.keys()) == ["math_lib_y", "math_lib_flag"]
    assert fn.defaults["math_lib_y"] == Variable("math_lib_DEFAULT_Y")
    assert fn.defaults["math_lib_flag"] == Variable("True")
    assert fn.decorators == ["property", "math_lib_custom_dec", "val.setter"]
    assert fn.body[0].names == ["math_lib_SHARED", "len"]
    assert fn.body[1].names == ["math_lib_outer_var"]
    ret_call = fn.body[3].value
    assert ret_call.function == "math_lib_helper"
    assert ret_call.args[1].name == "math_lib_scale"
    assert ret_call.args[1].value == Variable("math_lib_SHARED")


def test_namespace_classes_methods_and_instantiation():
    prog = Program(statements=[
        AssignmentStatement(variable=Variable("GLOBAL_FACTOR"), value=10),
        ClassDefStatement(
            name="BaseModel",
            methods=[],
            base_class="ABC",
            base_classes=["ABC", "CustomMixin"],
            class_vars=[
                AssignmentStatement(variable=Variable("kind"), value=Variable("GLOBAL_FACTOR"))
            ],
            dataclass_fields=[
                ("lr", "float", Variable("GLOBAL_FACTOR")),
                ("name", "str", None),
            ],
        ),
        ClassDefStatement(
            name="LinearLayer",
            base_class="BaseModel",
            base_classes=["BaseModel"],
            methods=[
                FunctionDefStatement(
                    name="__init__",
                    params=["self", "in_dim"],
                    defaults={"in_dim": Variable("GLOBAL_FACTOR")},
                    body=[
                        AttributeAssignment(
                            target=AttributeAccess(object=Variable("self"), attribute="w"),
                            value=Expression(Variable("in_dim"), "*", Variable("GLOBAL_FACTOR"))
                        )
                    ]
                ),
                FunctionDefStatement(
                    name="forward",
                    params=["self", "x"],
                    kw_only=["scale"],
                    vararg="extra",
                    kwarg="meta",
                    body=[
                        ReturnStatement(value=Expression(Variable("x"), "+", Variable("GLOBAL_FACTOR")))
                    ]
                )
            ]
        ),
        AssignmentStatement(
            variable=Variable("layer1"),
            value=ObjectInstantiation(class_name="LinearLayer", args=[Variable("GLOBAL_FACTOR")])
        ),
        AssignmentStatement(
            variable=Variable("layer2"),
            value=FunctionCall(
                module=None,
                function="LinearLayer",
                args=[KeywordArgument(name="in_dim", value=Variable("GLOBAL_FACTOR"))]
            )
        ),
    ])
    res = _assert_namespace_parity(prog, prefix="nn")
    base_cls = res.statements[1]
    assert base_cls.name == "nn_BaseModel"
    assert base_cls.base_class == "ABC"
    assert base_cls.base_classes == ["ABC", "nn_CustomMixin"]
    # Class variable target name is NOT prefixed, but its value expression IS prefixed
    assert base_cls.class_vars[0].variable == Variable("kind")
    assert base_cls.class_vars[0].value == Variable("nn_GLOBAL_FACTOR")
    assert base_cls.dataclass_fields[0] == ("lr", "float", Variable("nn_GLOBAL_FACTOR"))

    linear_cls = res.statements[2]
    assert linear_cls.name == "nn_LinearLayer"
    assert linear_cls.base_class == "nn_BaseModel"
    init_m, fwd_m = linear_cls.methods
    assert init_m.name == "__init__"
    assert fwd_m.name == "nn_forward"
    # Method parameter `x` is kept unprefixed, while module global `GLOBAL_FACTOR` is prefixed
    assert fwd_m.body[0].value.left == Variable("x")
    assert fwd_m.body[0].value.right == Variable("nn_GLOBAL_FACTOR")

    # ObjectInstantiation & class call via FunctionCall (kwargs on class call not prefixed)
    assert res.statements[3].value.class_name == "nn_LinearLayer"
    cls_call = res.statements[4].value
    assert cls_call.function == "nn_LinearLayer"
    assert cls_call.args[0].name == "in_dim"
    assert cls_call.args[0].value == Variable("nn_GLOBAL_FACTOR")


def test_namespace_comprehensions_slices_loops_and_exceptions():
    prog = Program(statements=[
        AssignmentStatement(
            variable=Variable("sliced"),
            value=SliceExpr(
                object="arr",
                start=Variable("lo"),
                stop=Variable("hi"),
                step=Variable("st"),
            )
        ),
        AssignmentStatement(
            variable=Variable("nested_slice"),
            value=SliceExpr(
                object=ArrayAccess(array="matrix", index=Variable("row")),
                start=Variable("lo"),
                stop=None,
                step=None,
            )
        ),
        AssignmentStatement(
            variable=Variable("lc"),
            value=ListComp(
                element=Expression(Variable("item"), "+", Variable("offset")),
                clauses=[
                    CompClause(
                        target="item",
                        iterable=Variable("arr"),
                        conditions=[Condition(Variable("item"), ">", Variable("lo"))]
                    )
                ]
            )
        ),
        AssignmentStatement(
            variable=Variable("dc"),
            value=DictComp(
                key=Variable("k"),
                value=Variable("v"),
                clauses=[
                    CompClause(
                        target=["k", StarredArg(value="rest"), "v"],
                        iterable=Variable("pairs"),
                        conditions=[]
                    )
                ]
            )
        ),
        UnpackAssignment(
            targets=["first", StarredArg(value="middle"), Variable("last")],
            value=Variable("arr")
        ),
        ForStatement(
            variable=["idx", StarredArg(value="tail")],
            start=Variable("lo"),
            end=Variable("hi"),
            step=Variable("st"),
            iterable=Variable("arr"),
            body=[
                DelStatement(target=ArrayAccess(array="arr", index=Variable("idx")))
            ],
            else_body=[
                AssignmentStatement(variable=Variable("done"), value=Variable("True"))
            ]
        ),
        WhileStatement(
            condition=Condition(Variable("lo"), "<", Variable("hi")),
            body=[
                AssignmentStatement(
                    variable=Variable("lo"),
                    value=TernaryExpr(
                        true_expr=Variable("hi"),
                        condition=Condition(Variable("lo"), "==", 0),
                        false_expr=LambdaExpr(
                            params=["p"],
                            defaults={"p": Variable("st")},
                            body=Expression(Variable("p"), "+", Variable("lo"))
                        )
                    )
                )
            ],
            else_body=[
                AssignmentStatement(variable=Variable("s"), value=SetLiteral(elements=[Variable("lo")]))
            ]
        ),
        TryStatement(
            body=[
                AssignmentStatement(variable=Variable("x"), value=Variable("lo"))
            ],
            except_clauses=[
                ExceptClause(
                    exc_types=["ValueError", "CustomError"],
                    target="err",
                    body=[AssignmentStatement(variable=Variable("handled"), value=Variable("err"))]
                )
            ],
            else_body=[AssignmentStatement(variable=Variable("ok"), value=Variable("True"))],
            finally_body=[AssignmentStatement(variable=Variable("clean"), value=Variable("True"))],
        ),
    ])
    res = _assert_namespace_parity(prog, prefix="pkg", exceptions={"offset"})
    assert res.statements[0].value.object == "pkg_arr"
    assert res.statements[0].value.start == Variable("pkg_lo")
    assert res.statements[1].value.object.array == "pkg_matrix"
    # Comprehension with exception "offset" preserved
    lc = res.statements[2].value
    assert lc.clauses[0].target == "pkg_item"
    assert lc.element.left == Variable("pkg_item")
    assert lc.element.right == Variable("offset")
    # DictComp with tuple & StarredArg target
    dc = res.statements[3].value
    assert dc.clauses[0].target[0] == "pkg_k"
    assert dc.clauses[0].target[1].value == "pkg_rest"
    assert dc.clauses[0].target[2] == "pkg_v"
    # UnpackAssignment
    unpack = res.statements[4]
    assert unpack.targets[0] == "pkg_first"
    assert unpack.targets[1].value == "pkg_middle"
    assert unpack.targets[2] == Variable("pkg_last")
    # Try/Except
    try_stmt = res.statements[7]
    clause = try_stmt.except_clauses[0]
    assert clause.exc_types == ["ValueError", "pkg_CustomError"]
    assert clause.target == "pkg_err"


def test_call_rewrite_cross_module_and_local_shadowing():
    prog = Program(statements=[
        # Direct imported symbol usage & module attribute access
        AssignmentStatement(
            variable=Variable("a"),
            value=Expression(
                ModuleAttribute(module="utils", attribute="CONST"),
                "+",
                AttributeAccess(
                    object=AttributeAccess(object=Variable("pkg"), attribute="sub"),
                    attribute="VAL"
                )
            )
        ),
        # Module attribute assignment
        AttributeAssignment(
            target=ModuleAttribute(module="utils", attribute="STATE"),
            value=Variable("imported_val")
        ),
        AttributeAssignment(
            target=AttributeAccess(
                object=AttributeAccess(object=Variable("pkg"), attribute="sub"),
                attribute="STATE"
            ),
            value=ArrayAccess(array="utils.ARR", index=SliceExpr(object="imported_arr", start=0, stop=2))
        ),
        # Module function call & dotted method call
        AssignmentStatement(
            variable=Variable("b"),
            value=FunctionCall(
                module="utils",
                function="calc",
                args=[KeywordArgument(name="rate", value=Variable("imported_val"))]
            )
        ),
        AssignmentStatement(
            variable=Variable("c"),
            value=MethodCallExpr(
                object=AttributeAccess(object=Variable("pkg"), attribute="sub"),
                method_name="ExportedClass",
                args=[KeywordArgument(name="rate", value=1)]
            )
        ),
        # Direct function call & class instantiation
        AssignmentStatement(
            variable=Variable("d"),
            value=FunctionCall(
                module=None,
                function="imported_fn",
                args=[KeywordArgument(name="tol", value=2)]
            )
        ),
        AssignmentStatement(
            variable=Variable("obj"),
            value=ObjectInstantiation(class_name="utils.ExportedClass", args=[Variable("imported_val")])
        ),
        # Class inheriting from imported class and dotted module class
        ClassDefStatement(
            name="LocalChild",
            base_class="ImportedBase",
            base_classes=["ImportedBase", "utils.Mixin"],
            methods=[],
            class_vars=[
                AssignmentStatement(variable=Variable("imported_val"), value=Variable("imported_val"))
            ],
        ),
        # Function with local shadowing of `imported_val` and `imported_fn`,
        # while `global_sym` is declared global and therefore still rewritten
        FunctionDefStatement(
            name="local_test",
            params=["imported_fn"],
            defaults={"imported_fn": Variable("imported_val")},
            body=[
                GlobalStatement(names=["global_sym"]),
                AssignmentStatement(variable=Variable("imported_val"), value=123),
                UnpackAssignment(targets=["u1", StarredArg(value="u2")], value=Variable("imported_arr")),
                ForStatement(
                    variable=["loop_v", StarredArg(value="loop_rest")],
                    iterable=Variable("imported_arr"),
                    body=[
                        IfElifStatement(
                            conditions=[Condition(Variable("loop_v"), ">", 0)],
                            bodies=[[
                                AssignmentStatement(
                                    variable=Variable("x"),
                                    value=FunctionCall(module=None, function="imported_fn", args=[Variable("imported_val")])
                                )
                            ]],
                            else_body=[
                                AssignmentStatement(variable=Variable("y"), value=Variable("global_sym"))
                            ]
                        )
                    ]
                ),
                TryStatement(
                    body=[],
                    except_clauses=[
                        ExceptClause(
                            exc_types=["Exception"],
                            target="exc_shadow",
                            body=[AssignmentStatement(variable=Variable("z"), value=Variable("exc_shadow"))]
                        )
                    ]
                ),
            ]
        ),
    ])

    kwargs = dict(
        local_modules={"utils", "pkg.sub"},
        module_bindings={
            "utils": {
                "CONST": "utils_CONST",
                "STATE": "utils_STATE",
                "ARR": "utils_ARR",
                "calc": "utils_calc",
                "ExportedClass": "utils_ExportedClass",
                "Mixin": "utils_Mixin",
            },
            "pkg.sub": {
                "VAL": "pkg_sub_VAL",
                "STATE": "pkg_sub_STATE",
                "ExportedClass": "pkg_sub_ExportedClass",
            },
        },
        module_prefixes={"utils": "utils", "pkg.sub": "pkg_sub"},
        direct_symbols={
            "imported_val": "utils_imported_val",
            "imported_arr": "utils_imported_arr",
            "imported_fn": "utils_imported_fn",
            "ImportedBase": "utils_ImportedBase",
            "global_sym": "utils_global_sym",
            "exc_shadow": "utils_exc_shadow",
        },
        symbol_to_prefix={
            "utils_calc": "utils",
            "utils_imported_fn": "utils",
            "utils_ExportedClass": "utils",
            "pkg_sub_ExportedClass": "pkg_sub",
        },
        local_classes={"utils_ExportedClass", "pkg_sub_ExportedClass", "utils_ImportedBase"},
    )

    res = _assert_rewrite_parity(prog, **kwargs)

    # 1. ModuleAttribute & dotted AttributeAccess -> Variable
    assert res.statements[0].value.left == Variable("utils_CONST")
    assert res.statements[0].value.right == Variable("pkg_sub_VAL")

    # 2. AttributeAssignment on module -> AssignmentStatement
    assert isinstance(res.statements[1], AssignmentStatement)
    assert res.statements[1].variable == Variable("utils_STATE")
    assert res.statements[1].value == Variable("utils_imported_val")
    assert isinstance(res.statements[2], AssignmentStatement)
    assert res.statements[2].variable == Variable("pkg_sub_STATE")
    assert res.statements[2].value.array == "utils_ARR"
    assert res.statements[2].value.index.object == "utils_imported_arr"

    # 3. Module function call & kwargs rewrite
    call_b = res.statements[3].value
    assert call_b.module is None
    assert call_b.function == "utils_calc"
    assert call_b.args[0].name == "utils_rate"

    # 4. Dotted MethodCallExpr targeting a class -> ObjectInstantiation (kwargs NOT prefixed)
    inst_c = res.statements[4].value
    assert isinstance(inst_c, ObjectInstantiation)
    assert inst_c.class_name == "pkg_sub_ExportedClass"
    assert inst_c.args[0].name == "rate"

    # 5. Direct imported function call -> prefixed function + prefixed kwarg
    call_d = res.statements[5].value
    assert call_d.function == "utils_imported_fn"
    assert call_d.args[0].name == "utils_tol"

    # 6. ObjectInstantiation with dotted module class
    assert res.statements[6].value.class_name == "utils_ExportedClass"

    # 7. ClassDefStatement base classes
    cls_stmt = res.statements[7]
    assert cls_stmt.base_class == "utils_ImportedBase"
    assert cls_stmt.base_classes == ["utils_ImportedBase", "utils_Mixin"]
    assert cls_stmt.class_vars[0].variable == Variable("imported_val")
    assert cls_stmt.class_vars[0].value == Variable("utils_imported_val")

    # 8. Local shadowing inside FunctionDefStatement
    fn_stmt = res.statements[8]
    # Default value evaluated in outer scope -> rewritten
    assert fn_stmt.defaults["imported_fn"] == Variable("utils_imported_val")
    # GlobalStatement rewritten
    assert fn_stmt.body[0].names == ["utils_global_sym"]
    # Inside loop: shadowed `imported_fn` and `imported_val` are NOT rewritten
    if_elif = fn_stmt.body[3].body[0]
    inner_call = if_elif.bodies[0][0].value
    assert inner_call.function == "imported_fn"
    assert inner_call.args == [Variable("imported_val")]
    # `global_sym` WAS declared global, so it IS rewritten
    assert if_elif.else_body[0].value == Variable("utils_global_sym")
    # `exc_shadow` is shadowed by `except Exception as exc_shadow:`
    try_in_fn = fn_stmt.body[4]
    assert try_in_fn.except_clauses[0].body[0].value == Variable("exc_shadow")


def test_parsed_program_end_to_end_parity():
    code = """
def scale_vec(vec, factor=2):
    out = [x * factor for x in vec if x > 0]
    return out[0:3:1]

class Transformer:
    def __init__(self, base):
        self.base = base

    def apply(self, items):
        total = self.base
        for item in items:
            total = total + item
        return total

GLOBAL_VEC = [1, 2, 3, 4]
t = Transformer(10)
result = scale_vec(GLOBAL_VEC, factor=3)
"""
    prog = _parse(code)
    _assert_namespace_parity(prog, prefix="vecmod")
