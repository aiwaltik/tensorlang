# tests/unit/test_type_inference.py
"""
Unit tests for `tensorlang.semantics.type_inference` (`UnifiedTypeChecker` and `UnifiedSemanticAnalyzer`).
"""

from tensorlang.ast import (
    Program,
    AssignmentStatement,
    UnpackAssignment,
    FunctionDefStatement,
    ReturnStatement,
    ClassDefStatement,
    IfStatement,
    ForStatement,
    ArrayAssignment,
    AttributeAssignment,
    Variable,
    KeywordArgument,
    StarredArg,
    FunctionCall,
    Expression,
    StringConcat,
    ArrayAccess,
    AttributeAccess,
    FloatLiteral,
    FString,
    ArrayLiteral,
    TupleLiteral,
    DictLiteral,
    SetLiteral,
    SliceExpr,
    CompClause,
    ListComp,
    DictComp,
    TernaryExpr,
    BooleanLiteral,
    ComplexLiteral,
    MethodCallExpr,
    ModuleAttribute,
    ObjectInstantiation,
    Condition,
    LogicalCondition,
)
from tensorlang.semantics.symbol_table import SymbolTable, Symbol, SymbolKind
from tensorlang.semantics.types import (
    TypeKind,
    TensorType,
    INT_TYPE,
    FLOAT_TYPE,
    BOOL_TYPE,
    CHAR_TYPE,
    STRING_TYPE,
    STR_PTR_TYPE,
    COMPLEX_TYPE,
)
from tensorlang.semantics.type_inference import (
    UnifiedTypeChecker,
    UnifiedSemanticAnalyzer,
)


# ---------------------------------------------------------------------------
# 1. Scalar Type Inference & eval_type Attachment
# ---------------------------------------------------------------------------

def test_scalar_literals_and_eval_type_attachment():
    checker = UnifiedTypeChecker()

    # Primitives
    assert checker.infer_type(42) == "number"
    assert checker.get_codegen_expr_type(42) == "int"
    assert checker.infer_type(None) == "none"

    flt_node = FloatLiteral.from_float(3.14)
    assert checker.infer_type(flt_node) == "float"
    assert checker.get_codegen_expr_type(flt_node) == "float"
    assert flt_node.eval_type == FLOAT_TYPE

    bool_node = BooleanLiteral(True)
    assert checker.infer_type(bool_node) == "bool"
    assert checker.get_codegen_expr_type(bool_node) == "bool"
    assert bool_node.eval_type == BOOL_TYPE

    cplx_node = ComplexLiteral(1.0, 2.0)
    assert checker.infer_type(cplx_node) == "complex"
    assert checker.get_codegen_expr_type(cplx_node) == "complex"
    assert cplx_node.eval_type == COMPLEX_TYPE

    fstr_node = FString(parts=["val=", Variable("x")])
    assert checker.infer_type(fstr_node) == "string"
    assert checker.get_codegen_expr_type(fstr_node) == "string"
    assert fstr_node.eval_type == STRING_TYPE
    assert hasattr(fstr_node.parts[1], "eval_type")

    concat_node = StringConcat(left="hello ", right="world")
    assert checker.infer_type(concat_node) == "string"
    assert concat_node.eval_type == STRING_TYPE

    mod_attr = ModuleAttribute(module="math", attribute="pi")
    assert checker.infer_type(mod_attr) == "number"
    assert checker.get_codegen_expr_type(mod_attr) == "int"
    assert mod_attr.eval_type == INT_TYPE

    none_var = Variable("None")
    assert checker.infer_type(none_var) == "str_ptr"
    assert none_var.eval_type == STR_PTR_TYPE


def test_scalar_expressions_and_promotions():
    scope = SymbolTable()
    scope.define(Symbol(name="i", kind=SymbolKind.VARIABLE, type_name="number"))
    scope.define(Symbol(name="f", kind=SymbolKind.VARIABLE, type_name="float"))
    scope.define(Symbol(name="z", kind=SymbolKind.VARIABLE, type_name="complex"))
    scope.define(Symbol(name="s", kind=SymbolKind.VARIABLE, type_name="string"))

    checker = UnifiedTypeChecker(scope)

    # int + int -> number / int
    e_int = Expression(Variable("i"), "+", 10)
    assert checker.infer_type(e_int) == "number"
    assert checker.get_codegen_expr_type(e_int) == "int"
    assert e_int.eval_type == INT_TYPE
    assert e_int.left.eval_type == INT_TYPE

    # int + float -> float
    e_flt = Expression(Variable("i"), "+", Variable("f"))
    assert checker.infer_type(e_flt) == "float"
    assert checker.get_codegen_expr_type(e_flt) == "float"
    assert e_flt.eval_type == FLOAT_TYPE

    # float * complex -> complex
    e_cplx = Expression(Variable("f"), "*", Variable("z"))
    assert checker.infer_type(e_cplx) == "complex"
    assert checker.get_codegen_expr_type(e_cplx) == "complex"
    assert e_cplx.eval_type == COMPLEX_TYPE

    # string * int and string % int -> string
    e_rep = Expression(Variable("s"), "*", 3)
    assert checker.infer_type(e_rep) == "string"
    assert checker.get_codegen_expr_type(e_rep) == "string"
    assert e_rep.eval_type == STRING_TYPE

    e_fmt = Expression(Variable("s"), "%", Variable("i"))
    assert checker.infer_type(e_fmt) == "string"
    assert checker.get_codegen_expr_type(e_fmt) == "string"

    # Negative integer power -> float
    e_pow = Expression(2, "**", -2)
    assert checker.infer_type(e_pow) == "float"
    assert checker.get_codegen_expr_type(e_pow) == "float"

    # Comparisons and conditions -> bool
    e_cmp = Expression(Variable("i"), "<=", 100)
    assert checker.infer_type(e_cmp) == "bool"
    assert checker.get_codegen_expr_type(e_cmp) == "bool"
    assert e_cmp.eval_type == BOOL_TYPE

    cond = LogicalCondition(
        left=Condition(Variable("i"), "==", 1),
        operator="and",
        right=Condition(Variable("f"), ">", FloatLiteral.from_float(0.0)),
    )
    assert checker.infer_type(cond) == "bool"
    assert cond.eval_type == BOOL_TYPE
    assert cond.left.eval_type == BOOL_TYPE
    assert cond.right.eval_type == BOOL_TYPE


# ---------------------------------------------------------------------------
# 2. Collection Type Inference
# ---------------------------------------------------------------------------

def test_collections_inference_and_indexing():
    scope = SymbolTable()
    checker = UnifiedTypeChecker(scope)

    # array:string
    arr_str = ArrayLiteral(["alpha", "beta"])
    assert checker.infer_type(arr_str) == "array:string"
    assert checker.get_codegen_expr_type(arr_str) == "array"
    assert arr_str.eval_type == TensorType.array(STRING_TYPE)

    # tuple:number
    tup_num = TupleLiteral([10, 20, 30])
    assert checker.infer_type(tup_num) == "tuple:number"
    assert checker.get_codegen_expr_type(tup_num) == "tuple"
    assert tup_num.eval_type == TensorType.tuple(INT_TYPE)

    # dict:float
    dict_flt = DictLiteral(
        keys=["a", "b"],
        values=[FloatLiteral.from_float(1.5), FloatLiteral.from_float(2.5)],
    )
    assert checker.infer_type(dict_flt) == "dict:float"
    assert checker.get_codegen_expr_type(dict_flt) == "dict"
    assert dict_flt.eval_type == TensorType.dict(elem_type=FLOAT_TYPE)

    # set:string
    set_str = SetLiteral(["x", "y"])
    assert checker.infer_type(set_str) == "set:string"
    assert checker.get_codegen_expr_type(set_str) == "set"
    assert set_str.eval_type == TensorType.set(STRING_TYPE)

    # Indexing into collections & strings
    scope.define(Symbol(name="names", kind=SymbolKind.VARIABLE, type_name="array:string"))
    scope.define(Symbol(name="coords", kind=SymbolKind.VARIABLE, type_name="tuple:number"))
    scope.define(Symbol(name="prices", kind=SymbolKind.VARIABLE, type_name="dict:float"))
    scope.define(Symbol(name="word", kind=SymbolKind.VARIABLE, type_name="string"))

    idx_name = ArrayAccess(array=Variable("names"), index=0)
    assert checker.infer_type(idx_name) == "string"
    assert idx_name.eval_type == STRING_TYPE

    idx_coord = ArrayAccess(array=Variable("coords"), index=1)
    assert checker.infer_type(idx_coord) == "number"
    assert idx_coord.eval_type == INT_TYPE

    idx_price = ArrayAccess(array=Variable("prices"), index="a")
    assert checker.infer_type(idx_price) == "float"
    assert idx_price.eval_type == FLOAT_TYPE

    idx_char = ArrayAccess(array=Variable("word"), index=0)
    assert checker.infer_type(idx_char) == "char"
    assert idx_char.eval_type == CHAR_TYPE


def test_collection_and_string_methods_and_builtins():
    scope = SymbolTable()
    scope.define(Symbol(name="prices", kind=SymbolKind.VARIABLE, type_name="dict:float"))
    scope.define(Symbol(name="tags", kind=SymbolKind.VARIABLE, type_name="set:string"))
    scope.define(Symbol(name="text", kind=SymbolKind.VARIABLE, type_name="string"))
    checker = UnifiedTypeChecker(scope)

    # String methods
    assert checker.infer_type(MethodCallExpr(Variable("text"), "split", [" "])) == "array:string"
    assert checker.infer_type(MethodCallExpr(Variable("text"), "partition", [":"])) == "tuple:string"
    assert checker.infer_type(MethodCallExpr(Variable("text"), "startswith", ["a"])) == "bool"
    assert checker.infer_type(MethodCallExpr(Variable("text"), "find", ["x"])) == "number"

    # Dict methods
    assert checker.infer_type(MethodCallExpr(Variable("prices"), "get", ["k"])) == "float"
    assert checker.infer_type(MethodCallExpr(Variable("prices"), "values", [])) == "array:float"

    # Set methods
    assert checker.infer_type(MethodCallExpr(Variable("tags"), "union", [Variable("tags")])) == "set:string"
    assert checker.infer_type(MethodCallExpr(Variable("tags"), "issubset", [Variable("tags")])) == "bool"

    # Builtin conversion & aggregation calls
    assert checker.infer_type(FunctionCall(None, "list", [Variable("text")])) == "array:string"
    assert checker.infer_type(FunctionCall(None, "tuple", [Variable("tags")])) == "tuple:string"
    assert checker.infer_type(FunctionCall(None, "set", [Variable("text")])) == "set:string"
    assert checker.infer_type(FunctionCall(None, "max", [Variable("prices")])) == "float"
    assert checker.infer_type(FunctionCall(None, "min", [Variable("tags")])) == "string"


# ---------------------------------------------------------------------------
# 3. Comprehensions, Slices, and Ternaries
# ---------------------------------------------------------------------------

def test_comprehensions_slices_and_ternaries():
    scope = SymbolTable()
    scope.define(Symbol(name="words", kind=SymbolKind.VARIABLE, type_name="array:string"))
    scope.define(Symbol(name="nums", kind=SymbolKind.VARIABLE, type_name="tuple:number"))
    scope.define(Symbol(name="msg", kind=SymbolKind.VARIABLE, type_name="string"))
    checker = UnifiedTypeChecker(scope)

    # List comprehension over array:string -> array:string
    lc_str = ListComp(
        element=MethodCallExpr(Variable("w"), "upper", []),
        clauses=[CompClause(target=Variable("w"), iterable=Variable("words"))],
        comp_type="list",
    )
    assert checker.infer_type(lc_str) == "array:string"
    assert checker.get_codegen_expr_type(lc_str) == "array"
    assert lc_str.eval_type == TensorType.array(STRING_TYPE)
    assert lc_str.element.eval_type == STRING_TYPE

    # Set comprehension over string -> set:string
    sc_str = ListComp(
        element=Variable("ch"),
        clauses=[CompClause(target=Variable("ch"), iterable=Variable("msg"))],
        comp_type="set",
    )
    assert checker.infer_type(sc_str) == "set:string"
    assert checker.get_codegen_expr_type(sc_str) == "set"
    assert sc_str.eval_type == TensorType.set(STRING_TYPE)

    # Tuple comprehension producing floats -> tuple:float
    tc_flt = ListComp(
        element=Expression(Variable("n"), "*", FloatLiteral.from_float(0.5)),
        clauses=[CompClause(target=Variable("n"), iterable=Variable("nums"))],
        comp_type="tuple",
    )
    assert checker.infer_type(tc_flt) == "tuple:float"
    assert checker.get_codegen_expr_type(tc_flt) == "tuple"
    assert tc_flt.eval_type == TensorType.tuple(FLOAT_TYPE)

    # Dict comprehension -> dict:float
    dc_flt = DictComp(
        key=Variable("w"),
        value=FloatLiteral.from_float(1.0),
        clauses=[CompClause(target=Variable("w"), iterable=Variable("words"))],
    )
    assert checker.infer_type(dc_flt) == "dict:float"
    assert checker.get_codegen_expr_type(dc_flt) == "dict"
    assert dc_flt.eval_type == TensorType.dict(elem_type=FLOAT_TYPE)

    # Slices on string, array:string, tuple:number
    sl_str = SliceExpr(object=Variable("msg"), start=1, stop=4)
    assert checker.infer_type(sl_str) == "string"
    assert checker.get_codegen_expr_type(sl_str) == "string"
    assert sl_str.eval_type == STRING_TYPE

    sl_arr = SliceExpr(object=Variable("words"), start=0, stop=2)
    assert checker.infer_type(sl_arr) == "array:string"
    assert checker.get_codegen_expr_type(sl_arr) == "array"
    assert sl_arr.eval_type == TensorType.array(STRING_TYPE)

    sl_tup = SliceExpr(object=Variable("nums"), start=1, stop=3)
    assert checker.infer_type(sl_tup) == "tuple:number"
    assert checker.get_codegen_expr_type(sl_tup) == "tuple"
    assert sl_tup.eval_type == TensorType.tuple(INT_TYPE)

    # Ternary expressions
    tern_flt = TernaryExpr(
        true_expr=10,
        condition=Condition(1, "<", 2),
        false_expr=FloatLiteral.from_float(2.5),
    )
    assert checker.infer_type(tern_flt) == "float"
    assert checker.get_codegen_expr_type(tern_flt) == "float"
    assert tern_flt.eval_type == FLOAT_TYPE
    assert tern_flt.condition.eval_type == BOOL_TYPE

    tern_str = TernaryExpr(
        true_expr="yes",
        condition=BooleanLiteral(True),
        false_expr="no",
    )
    assert checker.infer_type(tern_str) == "string"
    assert checker.get_codegen_expr_type(tern_str) == "string"
    assert tern_str.eval_type == STRING_TYPE


# ---------------------------------------------------------------------------
# 4. Call-Site Parameter Propagation & Interprocedural Fixed-Point Analysis
# ---------------------------------------------------------------------------

def test_call_site_parameter_propagation_echo_and_chains():
    """
    Passing a string to `def echo(x): return x.upper()` and multi-hop functions
    where parameters are named `x`, `a`, `b` (not `str_val`).
    """
    echo_fn = FunctionDefStatement(
        name="echo",
        params=["x"],
        body=[ReturnStatement(MethodCallExpr(Variable("x"), "upper", []))],
    )
    passthrough_fn = FunctionDefStatement(
        name="passthrough",
        params=["a"],
        body=[ReturnStatement(FunctionCall(None, "step2", [Variable("a")]))],
    )
    step2_fn = FunctionDefStatement(
        name="step2",
        params=["b"],
        body=[ReturnStatement(Variable("b"))],
    )
    assign_r1 = AssignmentStatement(
        variable=Variable("r1"),
        value=FunctionCall(None, "echo", ["hello"]),
    )
    assign_r2 = AssignmentStatement(
        variable=Variable("r2"),
        value=FunctionCall(None, "passthrough", ["world"]),
    )

    prog = Program(statements=[echo_fn, passthrough_fn, step2_fn, assign_r1, assign_r2])
    analyzer = UnifiedSemanticAnalyzer().analyze(prog)

    assert analyzer.get_param_type("echo", "x") == "str_ptr"
    assert analyzer.get_function_return_type("echo") == "string"
    assert analyzer.get_param_type("passthrough", "a") == "str_ptr"
    assert analyzer.get_param_type("step2", "b") == "str_ptr"
    assert analyzer.get_function_return_type("step2") == "string"
    assert analyzer.get_function_return_type("passthrough") == "string"

    assert analyzer.global_scope.lookup("r1").type_name == "string"
    assert analyzer.global_scope.lookup("r2").type_name == "string"
    assert assign_r1.value.eval_type == STRING_TYPE
    assert assign_r2.value.eval_type == STRING_TYPE


def test_call_site_overrides_name_heuristic_when_called_with_int():
    """
    When a parameter is named `s` (which would match the fallback string heuristic),
    calling `square(s)` with an integer `7` infers `s` as `'number'`, while an
    uncalled library function `uncalled_fmt(str_val)` still falls back to `'str_ptr'`.
    """
    square_fn = FunctionDefStatement(
        name="square",
        params=["s"],
        body=[ReturnStatement(Expression(Variable("s"), "*", Variable("s")))],
    )
    uncalled_fn = FunctionDefStatement(
        name="uncalled_fmt",
        params=["str_val"],
        body=[ReturnStatement(Variable("str_val"))],
    )
    call_stmt = AssignmentStatement(
        variable=Variable("ans"),
        value=FunctionCall(None, "square", [7]),
    )

    prog = Program(statements=[square_fn, uncalled_fn, call_stmt])
    analyzer = UnifiedSemanticAnalyzer().analyze(prog)

    assert analyzer.get_param_type("square", "s") == "number"
    assert analyzer.get_function_return_type("square") == "number"
    assert analyzer.global_scope.lookup("ans").type_name == "number"

    # Uncalled library function keeps lowest-priority name heuristic fallback
    assert analyzer.get_param_type("uncalled_fmt", "str_val") == "str_ptr"
    assert analyzer.get_function_return_type("uncalled_fmt") == "string"


def test_call_site_collection_and_float_propagation():
    """
    Propagates `array:string` and `float` through function parameters to infer return types.
    """
    head_fn = FunctionDefStatement(
        name="first_elem",
        params=["items"],
        body=[ReturnStatement(ArrayAccess(array=Variable("items"), index=0))],
    )
    scale_fn = FunctionDefStatement(
        name="scale",
        params=["v"],
        body=[ReturnStatement(Expression(Variable("v"), "*", 2))],
    )
    s1 = AssignmentStatement(
        variable=Variable("w"),
        value=FunctionCall(None, "first_elem", [ArrayLiteral(["hi", "there"])]),
    )
    s2 = AssignmentStatement(
        variable=Variable("scaled"),
        value=FunctionCall(None, "scale", [FloatLiteral.from_float(1.25)]),
    )

    prog = Program(statements=[head_fn, scale_fn, s1, s2])
    analyzer = UnifiedSemanticAnalyzer().analyze(prog)

    assert analyzer.get_param_type("first_elem", "items") == "array:string"
    assert analyzer.get_function_return_type("first_elem") == "string"
    assert analyzer.global_scope.lookup("w").type_name == "string"

    assert analyzer.get_param_type("scale", "v") == "float"
    assert analyzer.get_function_return_type("scale") == "float"
    assert analyzer.global_scope.lookup("scaled").type_name == "float"


# ---------------------------------------------------------------------------
# 5. OOP Attributes and Methods Inference
# ---------------------------------------------------------------------------

def test_oop_attributes_and_methods_inference():
    """
    Tests class instantiation, `__init__` call-site parameter propagation into
    `self.attr` assignments, attribute access, and method return type inference.
    """
    init_method = FunctionDefStatement(
        name="Person___init__",
        params=["self", "n", "sc"],
        body=[
            AttributeAssignment(
                target=AttributeAccess(object=Variable("self"), attribute="name"),
                value=Variable("n"),
            ),
            AttributeAssignment(
                target=AttributeAccess(object=Variable("self"), attribute="score"),
                value=Variable("sc"),
            ),
        ],
    )
    greet_method = FunctionDefStatement(
        name="Person_greet",
        params=["self", "prefix"],
        body=[
            ReturnStatement(
                Expression(
                    Variable("prefix"),
                    "+",
                    AttributeAccess(object=Variable("self"), attribute="name"),
                )
            )
        ],
    )
    person_cls = ClassDefStatement(
        name="Person",
        methods=[init_method, greet_method],
    )

    inst_stmt = AssignmentStatement(
        variable=Variable("p"),
        value=ObjectInstantiation(
            class_name="Person",
            args=["Alice", FloatLiteral.from_float(98.5)],
        ),
    )
    attr_name_stmt = AssignmentStatement(
        variable=Variable("person_name"),
        value=AttributeAccess(object=Variable("p"), attribute="name"),
    )
    attr_score_stmt = AssignmentStatement(
        variable=Variable("person_score"),
        value=AttributeAccess(object=Variable("p"), attribute="score"),
    )
    method_call_stmt = AssignmentStatement(
        variable=Variable("greeting"),
        value=MethodCallExpr(
            object=Variable("p"),
            method_name="greet",
            args=["Hello, "],
        ),
    )

    prog = Program(
        statements=[
            person_cls,
            inst_stmt,
            attr_name_stmt,
            attr_score_stmt,
            method_call_stmt,
        ]
    )
    analyzer = UnifiedSemanticAnalyzer().analyze(prog)

    assert analyzer.global_scope.lookup("p").type_name == "object:Person"
    assert analyzer.get_param_type("Person___init__", "n") == "str_ptr"
    assert analyzer.get_param_type("Person___init__", "sc") == "float"
    assert analyzer.attribute_types["Person.name"] == "str_ptr"
    assert analyzer.attribute_types["Person.score"] == "float"

    assert analyzer.global_scope.lookup("person_name").type_name == "str_ptr"
    assert analyzer.global_scope.lookup("person_score").type_name == "float"
    assert analyzer.get_param_type("Person_greet", "prefix") == "str_ptr"
    assert analyzer.get_function_return_type("Person_greet") == "string"
    assert analyzer.global_scope.lookup("greeting").type_name == "string"
    assert method_call_stmt.value.eval_type == STRING_TYPE


def test_oop_inheritance_dataclass_fields_and_unprefixed_methods():
    """
    Tests attribute and method resolution across class inheritance, `dataclass_fields`,
    `class_vars`, and un-desugared method names (`__init__`, `speak`).
    """
    base_cls = ClassDefStatement(
        name="Animal",
        methods=[
            FunctionDefStatement(
                name="speak",
                params=["self"],
                body=[ReturnStatement("sound")],
            )
        ],
        class_vars=[
            AssignmentStatement(variable=Variable("kingdom"), value="Animalia")
        ],
    )
    child_cls = ClassDefStatement(
        name="Dog",
        base_class="Animal",
        dataclass_fields=[("breed", "str", "Husky"), ("age", "int", 3)],
        methods=[],
    )
    inst = AssignmentStatement(
        variable=Variable("d"),
        value=FunctionCall(None, "Dog", []),
    )
    breed_access = AssignmentStatement(
        variable=Variable("b"),
        value=AttributeAccess(object=Variable("d"), attribute="breed"),
    )
    kingdom_access = AssignmentStatement(
        variable=Variable("k"),
        value=AttributeAccess(object=Variable("d"), attribute="kingdom"),
    )
    speak_call = AssignmentStatement(
        variable=Variable("s"),
        value=MethodCallExpr(object=Variable("d"), method_name="speak", args=[]),
    )

    prog = Program(
        statements=[
            base_cls,
            child_cls,
            inst,
            breed_access,
            kingdom_access,
            speak_call,
        ]
    )
    analyzer = UnifiedSemanticAnalyzer().analyze(prog)

    assert analyzer.global_scope.lookup("d").type_name == "object:Dog"
    assert analyzer.global_scope.lookup("b").type_name == "str_ptr"
    assert analyzer.global_scope.lookup("k").type_name == "str_ptr"
    assert analyzer.global_scope.lookup("s").type_name == "string"


def test_mutating_collections_unpacking_for_loops_and_codegen_ctx():
    """
    Tests collection mutation inference (`append`, `add`, float array assignment),
    `UnpackAssignment`, `ForStatement` over typed iterables, and `get_codegen_expr_type`
    with a codegen context.
    """
    s_arr = AssignmentStatement(variable=Variable("items"), value=ArrayLiteral([]))
    s_append = MethodCallExpr(object=Variable("items"), method_name="append", args=["hello"])
    s_nums = AssignmentStatement(variable=Variable("nums"), value=ArrayLiteral([1, 2]))
    s_arr_assign = ArrayAssignment(
        target=ArrayAccess(array=Variable("nums"), index=0),
        value=FloatLiteral.from_float(4.5),
    )
    s_unpack = UnpackAssignment(
        targets=[Variable("first"), StarredArg(Variable("rest"))],
        value=TupleLiteral(["a", "b", "c"]),
    )
    s_for = ForStatement(
        variable=Variable("item"),
        iterable=Variable("items"),
        body=[
            AssignmentStatement(
                variable=Variable("upper_item"),
                value=MethodCallExpr(Variable("item"), "upper", []),
            )
        ],
    )

    prog = Program(statements=[s_arr, s_append, s_nums, s_arr_assign, s_unpack, s_for])
    analyzer = UnifiedSemanticAnalyzer().analyze(prog)

    assert analyzer.global_scope.lookup("items").type_name == "array:string"
    assert analyzer.global_scope.lookup("nums").type_name == "array:float"
    assert "nums" in analyzer.float_arrays
    assert analyzer.global_scope.lookup("first").type_name == "string"
    assert analyzer.global_scope.lookup("rest").type_name == "array:string"
    assert analyzer.global_scope.lookup("item").type_name == "string"
    assert analyzer.global_scope.lookup("upper_item").type_name == "string"

    # Verify get_codegen_expr_type with a mock codegen context
    class _MockDataGen:
        def __init__(self, vars_map):
            self._vars = vars_map

        def get_variable(self, name):
            return self._vars.get(name, {"type": "number"})

    class _MockCtx:
        def __init__(self):
            self.variables = {
                "arr_v": {"type": "array", "element_type": "float"},
                "dict_v": {
                    "type": "dict",
                    "key_type": "string",
                    "value_type": "number",
                    "val_types_map": {"label": "string", "count": "number"},
                },
            }
            self.current_var_types = {"arr_v": "array", "dict_v": "dict"}
            self.current_function = None
            self.data_gen = _MockDataGen(self.variables)
            self.semantic_analyzer = analyzer
            self.user_function_types = analyzer.user_function_types
            self.mixed_element_types = {"mixed_t": ["int", "string", "float"]}

    ctx = _MockCtx()
    checker = analyzer.type_checker
    assert checker.get_codegen_expr_type(ArrayAccess("arr_v", 0), codegen_ctx=ctx) == "float"
    assert checker.get_codegen_expr_type(ArrayAccess("dict_v", "label"), codegen_ctx=ctx) == "string"
    assert checker.get_codegen_expr_type(ArrayAccess("dict_v", "count"), codegen_ctx=ctx) == "int"
    assert checker.get_codegen_expr_type(ArrayAccess("mixed_t", 1), codegen_ctx=ctx) == "string"
    assert checker.get_codegen_expr_type(ArrayAccess("mixed_t", -1), codegen_ctx=ctx) == "float"
