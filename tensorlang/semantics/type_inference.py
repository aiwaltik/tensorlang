# tensorlang/semantics/type_inference.py
"""
Unified Type Inference Engine for TensorLang.

Consolidates the type inference logic previously split across:
- `tensorlang.semantics.type_checker.TypeChecker`
- `tensorlang.semantics.analyzer.SemanticAnalyzer`
- `tensorlang.codegen.expression_generator.ExpressionGenerator._get_expr_type`

Provides:
- `UnifiedTypeChecker`: Infers structured `TensorType` descriptors (attaching
  `node.eval_type = tensor_type` onto visited AST nodes) and exposes both
  `.infer_type(node, scope, fallback='unknown') -> str` (legacy semantics tag)
  and `.get_codegen_expr_type(node, codegen_ctx=None) -> str` (codegen tag).
- `UnifiedSemanticAnalyzer`: Performs fixed-point interprocedural type inference
  over the call graph, propagating call-site argument types and body usage
  constraints into function parameter scopes before falling back to variable
  name heuristics for uncalled library functions.
"""

from typing import Any, Dict, List, Optional, Set, Tuple, Union

from tensorlang.ast import (
    ASTNode,
    Program,
    Statement,
    AssignmentStatement,
    UnpackAssignment,
    IfStatement,
    IfElifStatement,
    WhileStatement,
    ForStatement,
    FunctionDefStatement,
    ReturnStatement,
    ClassDefStatement,
    PrintStatement,
    ArrayAssignment,
    AttributeAssignment,
    Variable,
    KeywordArgument,
    StarredArg,
    DoubleStarredArg,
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
    TernaryExpr,
    ListComp,
    DictComp,
    LambdaExpr,
    BooleanLiteral,
    ComplexLiteral,
    MethodCallExpr,
    ModuleAttribute,
    ObjectInstantiation,
    Condition,
    LogicalCondition,
)
from tensorlang.runtime import registry
from .symbol_table import SymbolTable, Symbol, SymbolKind
from .types import (
    TypeKind,
    TensorType,
    UNKNOWN_TYPE,
    NONE_TYPE,
    INT_TYPE,
    U8_TYPE,
    I8_TYPE,
    U16_TYPE,
    I16_TYPE,
    U32_TYPE,
    I32_TYPE,
    FAR_PTR_TYPE,
    FLOAT_TYPE,
    BOOL_TYPE,
    CHAR_TYPE,
    STRING_TYPE,
    STR_PTR_TYPE,
    COMPLEX_TYPE,
    RANGE_TYPE,
    FUNCTION_TYPE,
    ARRAY_TYPE,
    TUPLE_TYPE,
    SET_TYPE,
    FROZENSET_TYPE,
    DICT_TYPE,
)


# ---------------------------------------------------------------------------
# Shared Method & Builtin Classification Tables
# ---------------------------------------------------------------------------

STRING_STR_METHODS: frozenset = frozenset({
    "upper", "lower", "title", "capitalize", "swapcase",
    "trim", "strip", "lstrip", "rstrip",
    "ljust", "rjust", "center", "zfill",
    "replace", "join", "format",
})

STRING_TUPLE_METHODS: frozenset = frozenset({
    "partition", "rpartition",
})

STRING_ARRAY_METHODS: frozenset = frozenset({
    "split", "rsplit", "splitlines",
})

STRING_BOOL_METHODS: frozenset = frozenset({
    "startswith", "endswith",
    "isalpha", "islower", "isupper",
    "isdigit", "isnumeric", "isalnum", "isspace",
})

STRING_INT_METHODS: frozenset = frozenset({
    "find", "rfind", "index", "rindex", "count",
})

ALL_STRING_METHODS: frozenset = (
    STRING_STR_METHODS
    | STRING_TUPLE_METHODS
    | STRING_ARRAY_METHODS
    | STRING_BOOL_METHODS
    | STRING_INT_METHODS
)

SET_BOOL_METHODS: frozenset = frozenset({
    "issubset", "issuperset", "isdisjoint",
})

SET_OP_METHODS: frozenset = frozenset({
    "union", "intersection", "difference", "symmetric_difference",
})

COLLECTION_MUTATING_METHODS: frozenset = frozenset({
    "append", "extend", "insert", "remove", "clear", "reverse", "sort",
    "add", "discard", "update",
})

_BINARY_ARITH_OPS: frozenset = frozenset({
    "+", "-", "*", "/", "//", "**", "%", "&", "|", "^", "<<", ">>",
})

_BINARY_CMP_OPS: frozenset = frozenset({
    "==", "!=", "<", "<=", ">", ">=", "and", "or", "in", "not in", "is", "is not",
})


def _is_string_param_heuristic(param_name: str) -> bool:
    """Lowest-priority fallback heuristic for uncalled library functions."""
    return (
        param_name in (
            "s", "line_str", "str_val", "txt", "text", "str",
            "fname", "filename", "msg", "path", "label", "title",
            "cmd", "arg_str", "text_str", "op_str", "status_str", "test_str", "w_str",
        )
        or param_name.endswith(("_str", "_name", "_msg", "_text", "_path", "_file"))
        or param_name.startswith("str_")
    )


class UnifiedTypeChecker:
    """
    Single source of truth for AST expression type inference across semantic
    analysis and x86 code generation.

    Attaches `node.eval_type = tensor_type` (a `TensorType` instance) to every
    visited `ASTNode`.
    """

    def __init__(
        self,
        symbol_table: Optional[SymbolTable] = None,
        codegen_ctx: Any = None,
    ):
        self.symbol_table: SymbolTable = symbol_table or SymbolTable()
        self.attribute_types: Dict[str, str] = {}
        self.class_methods: Dict[str, str] = {}
        self.class_bases: Dict[str, List[str]] = {}
        self.codegen_ctx: Any = codegen_ctx

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _attach(node: Any, tensor_type: TensorType) -> TensorType:
        if isinstance(node, ASTNode):
            existing = getattr(node, "eval_type", None)
            if (
                isinstance(existing, TensorType)
                and existing.kind == tensor_type.kind
                and existing.elem_type is not None
                and tensor_type.elem_type is None
            ):
                return existing
            if (
                isinstance(existing, TensorType)
                and (existing.is_sized_int or existing.is_far_ptr)
                and tensor_type.kind == TypeKind.INT
            ):
                return existing
            node.eval_type = tensor_type
        return tensor_type

    @staticmethod
    def _unify_element_types(elem_types: List[TensorType]) -> TensorType:
        if not elem_types:
            return UNKNOWN_TYPE
        if any(t.is_string for t in elem_types):
            return STRING_TYPE
        if any(t.is_float for t in elem_types):
            return FLOAT_TYPE
        if all(t.is_bool for t in elem_types):
            return BOOL_TYPE
        if all(t.is_object and t.class_name for t in elem_types):
            return elem_types[0]
        if any(t.is_complex for t in elem_types):
            return COMPLEX_TYPE
        return INT_TYPE

    @staticmethod
    def _normalize_comp_elem_type(elem_tt: TensorType) -> TensorType:
        if elem_tt.is_string:
            return STRING_TYPE
        if elem_tt.is_float:
            return FLOAT_TYPE
        if elem_tt.is_bool:
            return BOOL_TYPE
        if elem_tt.is_complex:
            return COMPLEX_TYPE
        if elem_tt.is_object and elem_tt.class_name:
            return elem_tt
        return INT_TYPE

    def _bind_comp_clauses(
        self,
        clauses: List[Any],
        comp_scope: SymbolTable,
    ) -> None:
        for clause in clauses or []:
            iter_tt = self.infer_tensor_type(clause.iterable, scope=comp_scope)
            if iter_tt.elem_type is not None and not iter_tt.elem_type.is_unknown:
                elem_iter_t = iter_tt.elem_type.to_legacy(prefer_number=True)
            elif iter_tt.is_string or iter_tt.is_char:
                elem_iter_t = "string"
            else:
                elem_iter_t = "number"

            elem_iter_tt = TensorType.from_legacy(elem_iter_t)
            self._bind_target_in_scope(clause.target, elem_iter_t, elem_iter_tt, comp_scope)

            for cond in getattr(clause, "conditions", None) or []:
                self.infer_tensor_type(cond, scope=comp_scope)

    def _bind_target_in_scope(
        self,
        target: Any,
        type_str: str,
        tensor_type: TensorType,
        scope: SymbolTable,
    ) -> None:
        if isinstance(target, Variable):
            scope.define(Symbol(name=target.name, kind=SymbolKind.VARIABLE, type_name=type_str))
            self._attach(target, tensor_type)
        elif isinstance(target, str):
            scope.define(Symbol(name=target, kind=SymbolKind.VARIABLE, type_name=type_str))
        elif isinstance(target, StarredArg):
            arr_str = f"array:{type_str}"
            arr_tt = TensorType.from_legacy(arr_str)
            self._attach(target, arr_tt)
            self._bind_target_in_scope(target.value, arr_str, arr_tt, scope)
        elif isinstance(target, (list, tuple)):
            for sub in target:
                self._bind_target_in_scope(sub, type_str, tensor_type, scope)
        elif isinstance(target, (TupleLiteral, ArrayLiteral)):
            for sub in target.elements:
                self._bind_target_in_scope(sub, type_str, tensor_type, scope)

    def _lookup_class_attr_type(self, cls_name: str, attr_name: str) -> Optional[str]:
        visited: Set[str] = set()
        queue: List[str] = [cls_name]
        while queue:
            curr = queue.pop(0)
            if not curr or curr in visited:
                continue
            visited.add(curr)
            key = f"{curr}.{attr_name}"
            if key in self.attribute_types:
                return self.attribute_types[key]
            for base in self.class_bases.get(curr, []):
                if base not in visited:
                    queue.append(base)
        return None

    def _lookup_class_method_symbol(
        self,
        cls_name: str,
        method_name: str,
        table: SymbolTable,
    ) -> Optional[Symbol]:
        visited: Set[str] = set()
        queue: List[str] = [cls_name]
        while queue:
            curr = queue.pop(0)
            if not curr or curr in visited:
                continue
            visited.add(curr)
            candidates = []
            mapped = self.class_methods.get(f"{curr}.{method_name}")
            if mapped:
                candidates.append(mapped)
            candidates.append(f"{curr}_{method_name}")
            candidates.append(method_name)
            for cand in candidates:
                sym = table.lookup(cand) or self.symbol_table.lookup(cand)
                if sym and sym.kind == SymbolKind.FUNCTION and sym.type_name != "unknown":
                    return sym
            for base in self.class_bases.get(curr, []):
                if base not in visited:
                    queue.append(base)
        return None

    # ------------------------------------------------------------------
    # Structured TensorType Inference
    # ------------------------------------------------------------------

    def infer_tensor_type(
        self,
        node: Any,
        scope: Optional[SymbolTable] = None,
        fallback: Union[str, TensorType] = UNKNOWN_TYPE,
    ) -> TensorType:
        """
        Infer the structured `TensorType` of `node` in `scope`, attaching
        `node.eval_type = tensor_type` onto `node` (and any visited child AST nodes).
        """
        fallback_tt = (
            fallback
            if isinstance(fallback, TensorType)
            else TensorType.from_legacy(fallback)
        )

        if node is None:
            return NONE_TYPE

        table = scope or self.symbol_table

        # 1. Primitive literals & boolean conditions
        if isinstance(node, (BooleanLiteral, Condition, LogicalCondition)) or (
            isinstance(node, bool) and not isinstance(node, int)
        ):
            if isinstance(node, (Condition, LogicalCondition)):
                self.infer_tensor_type(getattr(node, "left", None), scope=table)
                self.infer_tensor_type(getattr(node, "right", None), scope=table)
            return self._attach(node, BOOL_TYPE)

        if isinstance(node, int):
            return INT_TYPE

        if isinstance(node, (float, FloatLiteral)):
            return self._attach(node, FLOAT_TYPE)

        if isinstance(node, ComplexLiteral):
            return self._attach(node, COMPLEX_TYPE)

        if isinstance(node, str):
            return STRING_TYPE

        if isinstance(node, FString):
            for part in getattr(node, "parts", None) or []:
                if not isinstance(part, str):
                    self.infer_tensor_type(part, scope=table)
            return self._attach(node, STRING_TYPE)

        if isinstance(node, StringConcat):
            self.infer_tensor_type(node.left, scope=table)
            self.infer_tensor_type(node.right, scope=table)
            return self._attach(node, STRING_TYPE)

        if isinstance(node, ModuleAttribute):
            return self._attach(node, INT_TYPE)

        # 2. Collection literals
        if isinstance(node, ArrayLiteral):
            if node.elements:
                elem_tts = [self.infer_tensor_type(e, scope=table) for e in node.elements]
                return self._attach(node, TensorType.array(self._unify_element_types(elem_tts)))
            return self._attach(node, ARRAY_TYPE)

        if isinstance(node, TupleLiteral):
            if node.elements:
                elem_tts = [self.infer_tensor_type(e, scope=table) for e in node.elements]
                return self._attach(node, TensorType.tuple(self._unify_element_types(elem_tts)))
            return self._attach(node, TUPLE_TYPE)

        if isinstance(node, DictLiteral):
            for k in getattr(node, "keys", None) or []:
                self.infer_tensor_type(k, scope=table)
            if node.values:
                val_tts = [self.infer_tensor_type(v, scope=table) for v in node.values]
                return self._attach(node, TensorType.dict(elem_type=self._unify_element_types(val_tts)))
            return self._attach(node, DICT_TYPE)

        if isinstance(node, SetLiteral):
            is_frozen = getattr(node, "is_frozen", False)
            ctor = TensorType.frozenset if is_frozen else TensorType.set
            empty_tt = FROZENSET_TYPE if is_frozen else SET_TYPE
            if node.elements:
                elem_tts = [self.infer_tensor_type(e, scope=table) for e in node.elements]
                return self._attach(node, ctor(self._unify_element_types(elem_tts)))
            return self._attach(node, empty_tt)

        # 3. Slices, Ternaries, Comprehensions, Lambdas
        if isinstance(node, SliceExpr):
            if getattr(node, "start", None) is not None:
                self.infer_tensor_type(node.start, scope=table)
            if getattr(node, "stop", None) is not None:
                self.infer_tensor_type(node.stop, scope=table)
            if getattr(node, "step", None) is not None:
                self.infer_tensor_type(node.step, scope=table)

            if getattr(node, "_is_str_literal_base", False):
                return self._attach(node, STRING_TYPE)

            raw_obj = getattr(node, "object", getattr(node, "sequence", None))
            obj_node = Variable(raw_obj) if isinstance(raw_obj, str) else raw_obj
            obj_tt = self.infer_tensor_type(obj_node, scope=table)
            if obj_tt.is_string or obj_tt.is_char:
                return self._attach(node, STRING_TYPE)
            if obj_tt.kind in (TypeKind.ARRAY, TypeKind.TUPLE):
                return self._attach(node, obj_tt)
            return self._attach(node, ARRAY_TYPE)

        if isinstance(node, TernaryExpr):
            self.infer_tensor_type(node.condition, scope=table)
            t1 = self.infer_tensor_type(node.true_expr, scope=table)
            t2 = self.infer_tensor_type(node.false_expr, scope=table)
            if t1.is_string or t2.is_string:
                return self._attach(node, STRING_TYPE)
            if t1.is_complex or t2.is_complex:
                return self._attach(node, COMPLEX_TYPE)
            if t1.is_float or t2.is_float:
                return self._attach(node, FLOAT_TYPE)
            if t1.is_bool and t2.is_bool:
                return self._attach(node, BOOL_TYPE)
            chosen = t1 if not t1.is_unknown else t2
            return self._attach(node, chosen if not chosen.is_unknown else fallback_tt)

        if isinstance(node, ListComp):
            comp_scope = SymbolTable(parent=table, name="listcomp")
            self._bind_comp_clauses(getattr(node, "clauses", []), comp_scope)
            elem_tt = self.infer_tensor_type(node.element, scope=comp_scope)
            norm_elem = self._normalize_comp_elem_type(elem_tt)
            comp_type = getattr(node, "comp_type", "list")
            if comp_type == "set" or getattr(node, "is_set", False):
                return self._attach(node, TensorType.set(norm_elem))
            if comp_type == "tuple":
                return self._attach(node, TensorType.tuple(norm_elem))
            if comp_type == "frozenset":
                return self._attach(node, TensorType.frozenset(norm_elem))
            return self._attach(node, TensorType.array(norm_elem))

        if isinstance(node, DictComp):
            comp_scope = SymbolTable(parent=table, name="dictcomp")
            self._bind_comp_clauses(getattr(node, "clauses", []), comp_scope)
            self.infer_tensor_type(node.key, scope=comp_scope)
            val_tt = self.infer_tensor_type(node.value, scope=comp_scope)
            norm_val = self._normalize_comp_elem_type(val_tt)
            return self._attach(node, TensorType.dict(elem_type=norm_val))

        if isinstance(node, LambdaExpr):
            lam_scope = SymbolTable(parent=table, name="lambda")
            for p in getattr(node, "params", None) or []:
                default_val = (getattr(node, "defaults", None) or {}).get(p)
                p_type = "number"
                if default_val is not None:
                    d_tt = self.infer_tensor_type(default_val, scope=table)
                    if not d_tt.is_unknown:
                        p_type = d_tt.to_legacy(prefer_number=True)
                lam_scope.define(Symbol(name=p, kind=SymbolKind.VARIABLE, type_name=p_type))
            ret_tt = self.infer_tensor_type(node.body, scope=lam_scope)
            return self._attach(node, TensorType(kind=TypeKind.FUNCTION, elem_type=ret_tt))

        # 4. Variables, Attributes, Indexing
        if isinstance(node, Variable):
            if node.name == "None":
                return self._attach(node, STR_PTR_TYPE)
            if node.name in ("True", "False"):
                return self._attach(node, BOOL_TYPE)
            sym = table.lookup(node.name)
            if sym and sym.kind == SymbolKind.FUNCTION:
                return self._attach(node, INT_TYPE)
            if sym and sym.type_name != "unknown":
                return self._attach(node, TensorType.from_legacy(sym.type_name))
            return self._attach(node, fallback_tt)

        if isinstance(node, AttributeAccess):
            obj_cls: Optional[str] = None
            if isinstance(node.object, Variable):
                obj_tt = self.infer_tensor_type(node.object, scope=table)
                if obj_tt.is_object and obj_tt.class_name:
                    obj_cls = obj_tt.class_name
            elif isinstance(node.object, str):
                obj_sym = table.lookup(node.object)
                if obj_sym and obj_sym.type_name.startswith("object:"):
                    obj_cls = obj_sym.type_name.split(":", 1)[1]
            elif isinstance(node.object, ASTNode):
                obj_tt = self.infer_tensor_type(node.object, scope=table)
                if obj_tt.is_object and obj_tt.class_name:
                    obj_cls = obj_tt.class_name

            if obj_cls:
                cls_attr_t = self._lookup_class_attr_type(obj_cls, node.attribute)
                if cls_attr_t:
                    return self._attach(node, TensorType.from_legacy(cls_attr_t))

            if node.attribute in self.attribute_types:
                return self._attach(node, TensorType.from_legacy(self.attribute_types[node.attribute]))

            fb_var = getattr(node, "fallback_cls_var", None)
            if fb_var:
                fb_sym = self.symbol_table.lookup(fb_var)
                if fb_sym and fb_sym.type_name != "unknown":
                    t_name = "str_ptr" if fb_sym.type_name == "string" else fb_sym.type_name
                    return self._attach(node, TensorType.from_legacy(t_name))

            return self._attach(node, fallback_tt)

        if isinstance(node, ArrayAccess):
            if isinstance(node.index, ASTNode):
                self.infer_tensor_type(node.index, scope=table)

            if getattr(node, "_is_str_literal_base", False):
                return self._attach(node, CHAR_TYPE)

            arr_name = (
                node.array.name
                if isinstance(node.array, Variable)
                else (node.array if isinstance(node.array, str) else None)
            )
            if isinstance(node.array, ASTNode):
                self.infer_tensor_type(node.array, scope=table)

            sym = table.lookup(arr_name) if arr_name else None
            arr_type = (
                sym.type_name
                if (sym and sym.type_name != "unknown")
                else (self.infer_type(node.array, scope=table) if not isinstance(node.array, str) else "unknown")
            )
            if arr_type:
                if arr_type in ("array:string", "tuple:string", "dict:string", "set:string", "frozenset:string"):
                    return self._attach(node, STRING_TYPE)
                if arr_type in ("string", "str_ptr"):
                    return self._attach(node, CHAR_TYPE)
                if arr_type in ("array:float", "tuple:float", "dict:float", "set:float", "frozenset:float"):
                    return self._attach(node, FLOAT_TYPE)
                if arr_type in ("array:bool", "tuple:bool", "dict:bool", "set:bool", "frozenset:bool"):
                    return self._attach(node, BOOL_TYPE)
                if arr_type in ("array:complex", "tuple:complex", "dict:complex", "set:complex", "frozenset:complex"):
                    return self._attach(node, COMPLEX_TYPE)
                if ":" in arr_type:
                    elem_part = arr_type.split(":", 1)[1]
                    if elem_part.startswith("object:"):
                        return self._attach(node, TensorType.from_legacy(elem_part))
                if arr_type.startswith(("array", "tuple", "dict", "set", "frozenset", "range")):
                    return self._attach(node, INT_TYPE)
            return self._attach(node, fallback_tt)

        # 5. Method Calls (OOP methods + built-in string/collection methods)
        if isinstance(node, MethodCallExpr):
            obj_tt = self.infer_tensor_type(node.object, scope=table) if node.object is not None else UNKNOWN_TYPE
            for arg in getattr(node, "args", None) or []:
                self.infer_tensor_type(arg, scope=table)

            if obj_tt.is_object and obj_tt.class_name:
                m_sym = self._lookup_class_method_symbol(obj_tt.class_name, node.method_name, table)
                if m_sym is not None:
                    return self._attach(node, TensorType.from_legacy(m_sym.type_name))

            if node.method_name in STRING_STR_METHODS:
                return self._attach(node, STRING_TYPE)
            if node.method_name in STRING_TUPLE_METHODS:
                return self._attach(node, TensorType.tuple(STRING_TYPE))
            if node.method_name in STRING_ARRAY_METHODS:
                return self._attach(node, TensorType.array(STRING_TYPE))
            if node.method_name in STRING_BOOL_METHODS or node.method_name in SET_BOOL_METHODS:
                return self._attach(node, BOOL_TYPE)
            if node.method_name in STRING_INT_METHODS:
                return self._attach(node, INT_TYPE)

            if node.method_name in ("get", "pop", "setdefault"):
                if obj_tt.elem_type is not None and not obj_tt.elem_type.is_unknown:
                    if obj_tt.elem_type.is_string:
                        return self._attach(node, STRING_TYPE)
                    return self._attach(node, obj_tt.elem_type)
                if len(node.args) >= 2:
                    def_tt = self.infer_tensor_type(node.args[1], scope=table)
                    if not def_tt.is_unknown:
                        return self._attach(node, STRING_TYPE if def_tt.is_string else def_tt)
                if obj_tt.is_collection:
                    return self._attach(node, INT_TYPE)

            if node.method_name in ("keys", "values", "items"):
                if node.method_name == "values" and obj_tt.elem_type is not None and not obj_tt.elem_type.is_unknown:
                    if obj_tt.elem_type.is_string:
                        return self._attach(node, TensorType.array(STRING_TYPE))
                    if obj_tt.elem_type.is_float:
                        return self._attach(node, TensorType.array(FLOAT_TYPE))
                    if obj_tt.elem_type.is_bool:
                        return self._attach(node, TensorType.array(BOOL_TYPE))
                return self._attach(node, ARRAY_TYPE)

            if node.method_name == "copy":
                return self._attach(node, obj_tt if not obj_tt.is_unknown else ARRAY_TYPE)

            if node.method_name in SET_OP_METHODS:
                return self._attach(
                    node,
                    obj_tt if obj_tt.kind in (TypeKind.SET, TypeKind.FROZENSET) else SET_TYPE,
                )

            m_sym = table.lookup(node.method_name) or self.symbol_table.lookup(node.method_name)
            if m_sym and m_sym.kind == SymbolKind.FUNCTION and m_sym.type_name != "unknown":
                return self._attach(node, TensorType.from_legacy(m_sym.type_name))

            return self._attach(node, fallback_tt)

        # 6. Object Instantiation & Function Calls
        if isinstance(node, ObjectInstantiation):
            for arg in getattr(node, "args", None) or []:
                self.infer_tensor_type(arg, scope=table)
            return self._attach(node, TensorType.object(node.class_name))

        if isinstance(node, FunctionCall):
            for arg in getattr(node, "args", None) or []:
                self.infer_tensor_type(arg, scope=table)

            if node.module is None:
                if node.function == "abs" and node.args:
                    arg_tt = self.infer_tensor_type(node.args[0], scope=table)
                    return self._attach(
                        node,
                        FLOAT_TYPE if arg_tt.kind in (TypeKind.FLOAT, TypeKind.COMPLEX) else INT_TYPE,
                    )
                if node.function == "round":
                    return self._attach(node, FLOAT_TYPE if len(node.args) >= 2 else INT_TYPE)
                if node.function == "float":
                    return self._attach(node, FLOAT_TYPE)
                if node.function == "complex":
                    return self._attach(node, COMPLEX_TYPE)
                if node.function == "bool":
                    return self._attach(node, BOOL_TYPE)
                if node.function == "int":
                    return self._attach(node, INT_TYPE)
                if node.function in (
                    "__format_bin__", "__format_spec__", "__format_hex_addr__",
                    "hex", "str", "chr",
                ):
                    return self._attach(node, STRING_TYPE)
                if node.function in ("list", "sorted", "reversed"):
                    if node.args:
                        arg_tt = self.infer_tensor_type(node.args[0], scope=table)
                        if arg_tt.is_string or (arg_tt.elem_type and arg_tt.elem_type.is_string):
                            return self._attach(node, TensorType.array(STRING_TYPE))
                        if arg_tt.elem_type and arg_tt.elem_type.is_float:
                            return self._attach(node, TensorType.array(FLOAT_TYPE))
                        if arg_tt.elem_type and arg_tt.elem_type.is_bool:
                            return self._attach(node, TensorType.array(BOOL_TYPE))
                    return self._attach(node, ARRAY_TYPE)
                if node.function == "tuple":
                    if node.args:
                        arg_tt = self.infer_tensor_type(node.args[0], scope=table)
                        if arg_tt.is_string or (arg_tt.elem_type and arg_tt.elem_type.is_string):
                            return self._attach(node, TensorType.tuple(STRING_TYPE))
                        if arg_tt.elem_type and arg_tt.elem_type.is_float:
                            return self._attach(node, TensorType.tuple(FLOAT_TYPE))
                        if arg_tt.elem_type and arg_tt.elem_type.is_bool:
                            return self._attach(node, TensorType.tuple(BOOL_TYPE))
                    return self._attach(node, TUPLE_TYPE)
                if node.function in ("set", "frozenset"):
                    if node.args:
                        arg_tt = self.infer_tensor_type(node.args[0], scope=table)
                        if arg_tt.is_string or (arg_tt.elem_type and arg_tt.elem_type.is_string):
                            return self._attach(node, TensorType.set(STRING_TYPE))
                        if arg_tt.elem_type and arg_tt.elem_type.is_float:
                            return self._attach(node, TensorType.set(FLOAT_TYPE))
                        if arg_tt.elem_type and arg_tt.elem_type.is_bool:
                            return self._attach(node, TensorType.set(BOOL_TYPE))
                    return self._attach(node, SET_TYPE)
                if node.function == "dict":
                    return self._attach(node, DICT_TYPE)
                if node.function in ("zip", "enumerate", "filter", "map"):
                    return self._attach(node, ARRAY_TYPE)
                if node.function in ("all", "any"):
                    return self._attach(node, BOOL_TYPE)
                if node.function in ("min", "max", "sum") and node.args:
                    if len(node.args) == 1:
                        arg_tt = self.infer_tensor_type(node.args[0], scope=table)
                        if arg_tt.is_string or (arg_tt.elem_type and arg_tt.elem_type.is_string):
                            return self._attach(node, STRING_TYPE)
                        if arg_tt.is_float or (arg_tt.elem_type and arg_tt.elem_type.is_float):
                            return self._attach(node, FLOAT_TYPE)
                    else:
                        arg_tts = [self.infer_tensor_type(a, scope=table) for a in node.args]
                        if any(t.is_string or t.is_char for t in arg_tts):
                            return self._attach(node, STRING_TYPE)
                        if any(t.is_float for t in arg_tts):
                            return self._attach(node, FLOAT_TYPE)

            if registry.is_registered(node.module, node.function):
                ret_str = registry.get_return_type(
                    node.module,
                    node.function,
                    default=fallback_tt.to_legacy(prefer_number=True),
                )
                return self._attach(node, TensorType.from_legacy(ret_str))

            if node.module is not None and node.function in ALL_STRING_METHODS:
                mc = MethodCallExpr(
                    object=Variable(node.module),
                    method_name=node.function,
                    args=node.args,
                )
                return self._attach(node, self.infer_tensor_type(mc, scope=table, fallback=fallback_tt))

            if node.module is None:
                sym = table.lookup(node.function) or self.symbol_table.lookup(node.function)
                if sym:
                    if sym.kind == SymbolKind.CLASS:
                        return self._attach(node, TensorType.object(sym.name))
                    if sym.kind == SymbolKind.FUNCTION and sym.type_name != "unknown":
                        return self._attach(node, TensorType.from_legacy(sym.type_name))

            return self._attach(node, fallback_tt)

        # 7. Binary & Logical Expressions
        if isinstance(node, Expression):
            left_tt = self.infer_tensor_type(node.left, scope=table)
            right_tt = self.infer_tensor_type(node.right, scope=table)
            if node.operator in _BINARY_ARITH_OPS:
                if node.operator == "+" and (
                    left_tt.is_string or right_tt.is_string or left_tt.is_char or right_tt.is_char
                ):
                    return self._attach(node, STRING_TYPE)
                if node.operator == "%" and (left_tt.is_string or left_tt.is_char):
                    return self._attach(node, STRING_TYPE)
                if node.operator == "*" and (
                    left_tt.is_string or right_tt.is_string or left_tt.is_char or right_tt.is_char
                ):
                    return self._attach(node, STRING_TYPE)
                if left_tt.kind in (TypeKind.ARRAY, TypeKind.TUPLE, TypeKind.SET, TypeKind.FROZENSET):
                    return self._attach(node, left_tt)
                if right_tt.kind in (TypeKind.ARRAY, TypeKind.TUPLE, TypeKind.SET, TypeKind.FROZENSET) and (
                    node.operator in ("*", "|", "&", "-", "^")
                ):
                    return self._attach(node, right_tt)
                if left_tt.is_complex or right_tt.is_complex:
                    return self._attach(node, COMPLEX_TYPE)
                if left_tt.is_float or right_tt.is_float:
                    return self._attach(node, FLOAT_TYPE)
                if (
                    node.operator == "/"
                    and isinstance(node.left, int)
                    and not isinstance(node.left, bool)
                    and isinstance(node.right, int)
                    and not isinstance(node.right, bool)
                    and node.right != 0
                ):
                    return self._attach(node, FLOAT_TYPE)
                if (
                    node.operator == "**"
                    and isinstance(node.right, int)
                    and not isinstance(node.right, bool)
                    and node.right < 0
                ):
                    return self._attach(node, FLOAT_TYPE)
                if left_tt.is_far_ptr and node.operator in ("+", "-") and right_tt.is_int:
                    return self._attach(node, FAR_PTR_TYPE)
                if right_tt.is_far_ptr and node.operator == "+" and left_tt.is_int:
                    return self._attach(node, FAR_PTR_TYPE)
                if node.operator in ("<<", ">>"):
                    if left_tt.is_sized_int:
                        return self._attach(node, left_tt)
                    return self._attach(node, INT_TYPE)
                if left_tt.is_sized_int or right_tt.is_sized_int:
                    if left_tt.is_sized_int and not right_tt.is_sized_int:
                        return self._attach(node, left_tt)
                    if right_tt.is_sized_int and not left_tt.is_sized_int:
                        return self._attach(node, right_tt)
                    lbw = left_tt.bit_width or 16
                    rbw = right_tt.bit_width or 16
                    max_bw = max(lbw, rbw)
                    if lbw > rbw:
                        res_unsigned = left_tt.is_unsigned
                    elif rbw > lbw:
                        res_unsigned = right_tt.is_unsigned
                    else:
                        res_unsigned = left_tt.is_unsigned or right_tt.is_unsigned
                    sized_map = {
                        (8, True): U8_TYPE,
                        (8, False): I8_TYPE,
                        (16, True): U16_TYPE,
                        (16, False): I16_TYPE,
                        (32, True): U32_TYPE,
                        (32, False): I32_TYPE,
                    }
                    return self._attach(node, sized_map.get((max_bw, res_unsigned), INT_TYPE))
                return self._attach(node, INT_TYPE)
            if node.operator in _BINARY_CMP_OPS:
                return self._attach(node, BOOL_TYPE)

        if isinstance(node, KeywordArgument):
            return self._attach(node, self.infer_tensor_type(node.value, scope=table, fallback=fallback_tt))

        if isinstance(node, (StarredArg, DoubleStarredArg)):
            return self._attach(node, self.infer_tensor_type(node.value, scope=table, fallback=fallback_tt))

        return self._attach(node, fallback_tt)

    # ------------------------------------------------------------------
    # Legacy Semantic String Tag Interface
    # ------------------------------------------------------------------

    def infer_type(
        self,
        node: Any,
        scope: Optional[SymbolTable] = None,
        fallback: str = "unknown",
    ) -> str:
        """
        Infer legacy TensorLang type tag (e.g., `'number'`, `'string'`, `'array:string'`,
        `'dict:float'`, `'object:Person'`), while attaching `node.eval_type = tensor_type`.
        """
        if node is None:
            return "none"
        tt = self.infer_tensor_type(node, scope=scope, fallback=fallback)
        if tt.is_unknown:
            return fallback
        return tt.to_legacy(prefer_number=True)

    # ------------------------------------------------------------------
    # Codegen Expression Type Interface (`ExpressionGenerator._get_expr_type`)
    # ------------------------------------------------------------------

    @staticmethod
    def _unwrap_codegen_root(codegen_ctx: Any) -> Any:
        if codegen_ctx is None:
            return None
        if hasattr(codegen_ctx, "variables") and hasattr(codegen_ctx, "current_var_types"):
            return codegen_ctx
        if hasattr(codegen_ctx, "parent") and hasattr(codegen_ctx.parent, "variables"):
            return codegen_ctx.parent
        return codegen_ctx

    @staticmethod
    def _is_known_codegen_var(ctx: Any, name: str) -> bool:
        if ctx is None or not isinstance(name, str):
            return False
        variables = getattr(ctx, "variables", {}) or {}
        current_var_types = getattr(ctx, "current_var_types", {}) or {}
        mixed_element_types = getattr(ctx, "mixed_element_types", {}) or {}
        if name in variables or name in current_var_types or name in mixed_element_types:
            return True
        curr_fn = getattr(ctx, "current_function", None)
        if curr_fn and f"{curr_fn}_{name}" in variables:
            return True
        return False

    @staticmethod
    def _normalize_codegen_tag(tag: Optional[str], default: str = "int") -> str:
        if not tag or tag == "unknown":
            return default
        if tag in ("number", "u8", "i8", "u16", "i16", "u32", "i32"):
            return "int"
        if tag.startswith(("array:", "tuple:", "set:", "frozenset:", "dict:")):
            return tag.split(":", 1)[0]
        return tag

    def get_codegen_expr_type(
        self,
        node: Any,
        codegen_ctx: Any = None,
        scope: Optional[SymbolTable] = None,
    ) -> str:
        """
        Compute the codegen expression type tag (`'int'`, `'float'`, `'bool'`, `'string'`,
        `'str_ptr'`, `'char'`, `'complex'`, `'array'`, `'tuple'`, `'set'`, `'frozenset'`,
        `'dict'`, `'range'`, `'object:...'`), matching `ExpressionGenerator._get_expr_type`
        and attaching `node.eval_type` onto visited AST nodes.
        """
        ctx = self._unwrap_codegen_root(codegen_ctx if codegen_ctx is not None else self.codegen_ctx)
        res = self._compute_codegen_expr_type(node, ctx, scope)
        if isinstance(node, ASTNode):
            if getattr(node, "eval_type", None) is None or node.eval_type.is_unknown:
                node.eval_type = TensorType.from_legacy(res)
        return res

    def _compute_codegen_expr_type(
        self,
        node: Any,
        ctx: Any,
        scope: Optional[SymbolTable],
    ) -> str:
        if isinstance(node, (BooleanLiteral, bool, Condition, LogicalCondition)) and not isinstance(node, int):
            self._attach(node, BOOL_TYPE)
            return "bool"
        if isinstance(node, (str, FString, StringConcat)):
            self._attach(node, STRING_TYPE)
            return "string"
        if isinstance(node, (float, FloatLiteral)):
            self._attach(node, FLOAT_TYPE)
            return "float"
        if isinstance(node, ComplexLiteral):
            self._attach(node, COMPLEX_TYPE)
            return "complex"
        if isinstance(node, ArrayLiteral):
            self.infer_tensor_type(node, scope=scope)
            return "array"
        if isinstance(node, TupleLiteral):
            self.infer_tensor_type(node, scope=scope)
            return "tuple"
        if isinstance(node, SetLiteral):
            self.infer_tensor_type(node, scope=scope)
            return "frozenset" if getattr(node, "is_frozen", False) else "set"
        if isinstance(node, DictLiteral):
            self.infer_tensor_type(node, scope=scope)
            return "dict"
        if isinstance(node, ListComp):
            self.infer_tensor_type(node, scope=scope)
            ct = getattr(node, "comp_type", "list")
            if ct == "set" or getattr(node, "is_set", False):
                return "set"
            if ct == "tuple":
                return "tuple"
            if ct == "frozenset":
                return "frozenset"
            return "array"
        if isinstance(node, DictComp):
            self.infer_tensor_type(node, scope=scope)
            return "dict"

        if isinstance(node, SliceExpr):
            if ctx is None:
                self.infer_tensor_type(node, scope=scope)
            obj_expr = getattr(node, "object", getattr(node, "sequence", None))
            if isinstance(obj_expr, str):
                if ctx is not None and self._is_known_codegen_var(ctx, obj_expr):
                    obj_expr = Variable(obj_expr)
                elif ctx is None and (scope or self.symbol_table).exists(obj_expr):
                    obj_expr = Variable(obj_expr)
            if ctx is not None and hasattr(ctx, "collection_gen"):
                src_info = ctx.collection_gen._resolve_collection_var_info(obj_expr)
                if src_info is not None:
                    res = "tuple" if src_info.get("type") == "tuple" else "array"
                    self._attach(node, TensorType.from_legacy(res))
                    return res
            seq_t = self.get_codegen_expr_type(obj_expr, codegen_ctx=ctx, scope=scope)
            if seq_t in ("string", "str_ptr", "char"):
                self._attach(node, STRING_TYPE)
                return "string"
            if seq_t == "tuple":
                self._attach(node, TUPLE_TYPE)
                return "tuple"
            self._attach(node, ARRAY_TYPE)
            return "array"

        if isinstance(node, TernaryExpr):
            self.infer_tensor_type(node.condition, scope=scope)
            t1 = self.get_codegen_expr_type(node.true_expr, codegen_ctx=ctx, scope=scope)
            t2 = self.get_codegen_expr_type(node.false_expr, codegen_ctx=ctx, scope=scope)
            if t1 == t2:
                self._attach(node, TensorType.from_legacy(t1))
                return t1
            if "float" in (t1, t2) and t1 in ("int", "float") and t2 in ("int", "float"):
                self._attach(node, FLOAT_TYPE)
                return "float"
            if t1 in ("string", "str_ptr") or t2 in ("string", "str_ptr"):
                self._attach(node, STRING_TYPE)
                return "string"
            self._attach(node, TensorType.from_legacy(t1))
            return t1

        if isinstance(node, int):
            return "int"

        if isinstance(node, ModuleAttribute):
            self._attach(node, INT_TYPE)
            return "int"

        if isinstance(node, ObjectInstantiation):
            self._attach(node, TensorType.object(node.class_name))
            return f"object:{node.class_name}"

        if isinstance(node, Variable):
            if node.name == "None":
                self._attach(node, STR_PTR_TYPE)
                return "str_ptr"
            if node.name in ("True", "False"):
                self._attach(node, BOOL_TYPE)
                return "bool"
            if ctx is not None and hasattr(ctx, "data_gen"):
                var_info = ctx.data_gen.get_variable(node.name)
                curr_types = getattr(ctx, "current_var_types", {}) or {}
                rt = curr_types.get(node.name, var_info.get("type", "int"))
                if rt in ("unknown", None):
                    rt = var_info.get("type", "int")
                res = self._normalize_codegen_tag(rt, default="int")
                self._attach(node, TensorType.from_legacy(res))
                return res
            tt = self.infer_tensor_type(node, scope=scope, fallback=INT_TYPE)
            return self._normalize_codegen_tag(tt.to_codegen_type(), default="int")

        if isinstance(node, AttributeAccess):
            sem = getattr(ctx, "semantic_analyzer", None) if ctx is not None else None
            attr_map = sem.attribute_types if (sem and hasattr(sem, "attribute_types")) else self.attribute_types
            if isinstance(node.object, Variable):
                obj_t = ""
                if ctx is not None and hasattr(ctx, "data_gen"):
                    curr_types = getattr(ctx, "current_var_types", {}) or {}
                    obj_t = curr_types.get(node.object.name) or ctx.data_gen.get_variable(node.object.name).get("type", "")
                if not obj_t:
                    obj_t = self.infer_type(node.object, scope=scope)
                if str(obj_t).startswith("object:"):
                    cls_n = str(obj_t).split(":", 1)[1]
                    cls_at = self._lookup_class_attr_type(cls_n, node.attribute) or attr_map.get(f"{cls_n}.{node.attribute}")
                    if cls_at:
                        res = "int" if cls_at == "number" else cls_at
                        self._attach(node, TensorType.from_legacy(res))
                        return res
            if node.attribute in attr_map:
                at = attr_map[node.attribute]
                res = "int" if at == "number" else at
                self._attach(node, TensorType.from_legacy(res))
                return res
            fb_var = getattr(node, "fallback_cls_var", None)
            if fb_var:
                res = self.get_codegen_expr_type(Variable(fb_var), codegen_ctx=ctx, scope=scope)
                self._attach(node, TensorType.from_legacy(res))
                return res
            self._attach(node, INT_TYPE)
            return "int"

        if isinstance(node, Expression):
            left_type = self.get_codegen_expr_type(node.left, codegen_ctx=ctx, scope=scope)
            right_type = self.get_codegen_expr_type(node.right, codegen_ctx=ctx, scope=scope)
            if node.operator in _BINARY_CMP_OPS:
                self._attach(node, BOOL_TYPE)
                return "bool"
            if node.operator == "+":
                if left_type == "tuple" and right_type == "tuple":
                    self._attach(node, TUPLE_TYPE)
                    return "tuple"
                if left_type == "array" or right_type == "array":
                    self._attach(node, ARRAY_TYPE)
                    return "array"
            if node.operator == "*":
                if left_type in ("array", "tuple"):
                    self._attach(node, TensorType.from_legacy(left_type))
                    return left_type
                if right_type in ("array", "tuple"):
                    self._attach(node, TensorType.from_legacy(right_type))
                    return right_type
                if (
                    (left_type in ("string", "str_ptr", "char") and right_type in ("int", "number", "bool"))
                    or (right_type in ("string", "str_ptr", "char") and left_type in ("int", "number", "bool"))
                ):
                    self._attach(node, STRING_TYPE)
                    return "string"
            if node.operator == "%" and left_type in ("string", "str_ptr", "char"):
                self._attach(node, STRING_TYPE)
                return "string"
            if node.operator in ("|", "&", "-", "^"):
                if left_type in ("set", "frozenset") or right_type in ("set", "frozenset"):
                    res = "frozenset" if left_type == "frozenset" else "set"
                    self._attach(node, TensorType.from_legacy(res))
                    return res
            if node.operator == "+" and (
                left_type in ("string", "str_ptr", "char") or right_type in ("string", "str_ptr", "char")
            ):
                self._attach(node, STRING_TYPE)
                return "string"
            if left_type == "complex" or right_type == "complex":
                self._attach(node, COMPLEX_TYPE)
                return "complex"
            if left_type == "float" or right_type == "float":
                self._attach(node, FLOAT_TYPE)
                return "float"
            if (
                node.operator == "**"
                and isinstance(node.right, int)
                and not isinstance(node.right, bool)
                and node.right < 0
            ):
                self._attach(node, FLOAT_TYPE)
                return "float"
            self._attach(node, INT_TYPE)
            return "int"

        if isinstance(node, MethodCallExpr):
            if ctx is not None and hasattr(ctx, "collection_gen") and ctx.collection_gen.is_collection_method_call(node):
                if node.method_name == "copy":
                    return self.get_codegen_expr_type(node.object, codegen_ctx=ctx, scope=scope)
                if node.method_name in ("keys", "values", "items"):
                    return "array"
                if node.method_name in SET_OP_METHODS:
                    return (
                        "frozenset"
                        if self.get_codegen_expr_type(node.object, codegen_ctx=ctx, scope=scope) == "frozenset"
                        else "set"
                    )
                if node.method_name in SET_BOOL_METHODS:
                    return "bool"
                if node.method_name in ("index", "count"):
                    return "int"
                if node.method_name in ("get", "pop", "setdefault"):
                    vi = ctx.collection_gen._resolve_collection_var_info(node.object)
                    if not vi and isinstance(node.object, Variable) and hasattr(ctx, "data_gen"):
                        vi = ctx.data_gen.get_variable(node.object.name)
                    if vi:
                        if vi.get("type") == "dict":
                            if (
                                node.args
                                and isinstance(node.args[0], str)
                                and vi.get("val_types_map")
                                and node.args[0] in vi["val_types_map"]
                            ):
                                vt = vi["val_types_map"][node.args[0]]
                                return "int" if vt == "number" else vt
                            if len(node.args) >= 2:
                                def_t = self.get_codegen_expr_type(node.args[1], codegen_ctx=ctx, scope=scope)
                                if vi.get("is_empty_init") or def_t in ("string", "str_ptr"):
                                    return "string" if def_t == "str_ptr" else def_t
                            vt = vi.get("value_type", "int")
                            return "int" if vt == "number" else vt
                        if vi.get("type") in ("array", "set"):
                            et = vi.get("element_type", "int")
                            return "int" if et == "number" else et
            if ctx is not None and hasattr(ctx, "string_gen"):
                str_ret = ctx.string_gen.get_method_return_type(node)
                if str_ret is not None:
                    return str_ret
                return "int"
            tt = self.infer_tensor_type(node, scope=scope, fallback=INT_TYPE)
            return self._normalize_codegen_tag(tt.to_codegen_type(), default="int")

        if isinstance(node, FunctionCall):
            if node.module is None:
                if node.function in ("list", "sorted", "reversed"):
                    return "array"
                if node.function == "tuple":
                    return "tuple"
                if node.function == "set":
                    return "set"
                if node.function == "frozenset":
                    return "frozenset"
                if node.function == "dict":
                    return "dict"
                if node.function == "range":
                    return "range"
                if node.function in ("any", "all"):
                    return "bool"
                if node.function in ("min", "max", "sum"):
                    if len(node.args) == 1:
                        arg0 = node.args[0]
                        if isinstance(arg0, Variable) and ctx is not None and hasattr(ctx, "data_gen"):
                            vi = ctx.data_gen.get_variable(arg0.name)
                            if vi.get("type") in ("array", "tuple", "set", "frozenset"):
                                et = vi.get("element_type", "int")
                                return "int" if et == "number" else et
                            if vi.get("type") == "dict":
                                kt = vi.get("key_type", "int")
                                return "int" if kt == "number" else kt
                            if vi.get("type") in ("string", "str_ptr"):
                                return "string"
                        elif isinstance(arg0, (ArrayLiteral, TupleLiteral, SetLiteral)) and arg0.elements:
                            return self.get_codegen_expr_type(arg0.elements[0], codegen_ctx=ctx, scope=scope)
                        elif isinstance(arg0, str):
                            return "string"
                        else:
                            tt = self.infer_tensor_type(node, scope=scope, fallback=INT_TYPE)
                            return self._normalize_codegen_tag(tt.to_codegen_type(), default="int")
                    elif len(node.args) > 1:
                        arg_types = [self.get_codegen_expr_type(a, codegen_ctx=ctx, scope=scope) for a in node.args]
                        if any(t in ("string", "str_ptr", "char") for t in arg_types):
                            return "string"
                        if any(t == "float" for t in arg_types):
                            return "float"
                        return "int"
                if node.function == "abs" and node.args:
                    return (
                        "float"
                        if self.get_codegen_expr_type(node.args[0], codegen_ctx=ctx, scope=scope) in ("float", "complex")
                        else "int"
                    )
                if node.function == "round":
                    return "float" if len(node.args) >= 2 else "int"
                if node.function == "float":
                    return "float"
                if node.function == "complex":
                    return "complex"
                if node.function in ("__format_bin__", "__format_hex_addr__", "__format_spec__", "hex", "str", "chr"):
                    return "string"
            elif not registry.is_registered(node.module, node.function) and node.function in ALL_STRING_METHODS:
                mc = MethodCallExpr(object=Variable(node.module), method_name=node.function, args=node.args)
                return self.get_codegen_expr_type(mc, codegen_ctx=ctx, scope=scope)

            user_fn_types = getattr(ctx, "user_function_types", None) if ctx is not None else None
            if user_fn_types and node.function in user_fn_types:
                fb = user_fn_types[node.function]
            else:
                sym = (scope or self.symbol_table).lookup(node.function) if node.module is None else None
                if sym and sym.kind == SymbolKind.CLASS:
                    fb = f"object:{sym.name}"
                elif sym and sym.kind == SymbolKind.FUNCTION and sym.type_name != "unknown":
                    fb = sym.type_name
                else:
                    fb = "int"
            ret_t = registry.get_return_type(node.module, node.function, default=fb)
            return self._normalize_codegen_tag(ret_t, default="int")

        if isinstance(node, ArrayAccess):
            if ctx is not None and hasattr(ctx, "data_gen"):
                if isinstance(node.array, ArrayAccess):
                    outer_name = node.array.array
                    if isinstance(outer_name, str):
                        outer_info = ctx.data_gen.get_variable(outer_name)
                        tmpl = outer_info.get("inner_template") or outer_info.get("inner_dict_template")
                        if (
                            isinstance(node.array.index, (str, int))
                            and outer_info.get("nested_dicts")
                            and node.array.index in outer_info["nested_dicts"]
                        ):
                            tmpl = ctx.data_gen.get_variable(outer_info["nested_dicts"][node.array.index]) or tmpl
                        if tmpl:
                            if outer_info.get("type") == "dict":
                                if (
                                    isinstance(node.index, str)
                                    and tmpl.get("val_types_map")
                                    and node.index in tmpl["val_types_map"]
                                ):
                                    vt = tmpl["val_types_map"][node.index]
                                    return "int" if vt == "number" else vt
                                vt = tmpl.get("value_type", "string")
                                return "int" if vt == "number" else vt
                            elem_types = tmpl.get("element_types")
                            if isinstance(node.index, int) and not isinstance(node.index, bool) and elem_types:
                                idx = node.index if node.index >= 0 else len(elem_types) + node.index
                                if 0 <= idx < len(elem_types):
                                    et = elem_types[idx]
                                    return "int" if et == "number" else et
                            et = tmpl.get("element_type", "int")
                            return "int" if et == "number" else et
                    return "int"

                arr_target = node.array.name if isinstance(node.array, Variable) else node.array
                if isinstance(arr_target, str) and not self._is_known_codegen_var(ctx, arr_target):
                    return "char"
                if not isinstance(arr_target, str):
                    target_t = self.get_codegen_expr_type(node.array, codegen_ctx=ctx, scope=scope)
                    if target_t in ("string", "str_ptr", "char"):
                        return "char"
                    if target_t in ("array", "tuple") and isinstance(node.array, MethodCallExpr):
                        if node.array.method_name in ("split", "rsplit", "splitlines", "partition", "rpartition"):
                            return "string"
                arr_info = ctx.data_gen.get_variable(arr_target) if isinstance(arr_target, str) else {}
                if arr_info.get("type") == "range":
                    return "int"
                if arr_info.get("type") in ("string", "str_ptr"):
                    return "char"
                if arr_info.get("type") == "dict":
                    if (
                        isinstance(node.index, str)
                        and arr_info.get("val_types_map")
                        and node.index in arr_info["val_types_map"]
                    ):
                        vt = arr_info["val_types_map"][node.index]
                        return "int" if vt == "number" else vt
                    vt = arr_info.get("value_type", "int")
                    return "int" if vt == "number" else vt
                mixed_map = getattr(ctx, "mixed_element_types", {}) or {}
                elem_types = arr_info.get("element_types") or (
                    mixed_map.get(node.array) if isinstance(node.array, str) else None
                )
                if isinstance(node.index, int) and not isinstance(node.index, bool) and elem_types:
                    idx = node.index if node.index >= 0 else len(elem_types) + node.index
                    if 0 <= idx < len(elem_types):
                        et = elem_types[idx]
                        return "int" if et == "number" else et
                et = arr_info.get("element_type", "int")
                return "int" if et == "number" else et

            tt = self.infer_tensor_type(node, scope=scope, fallback=INT_TYPE)
            return self._normalize_codegen_tag(tt.to_codegen_type(), default="int")

        tt = self.infer_tensor_type(node, scope=scope, fallback=INT_TYPE)
        return self._normalize_codegen_tag(tt.to_codegen_type(), default="int")

    # ------------------------------------------------------------------
    # Convenience Predicates
    # ------------------------------------------------------------------

    def is_string_type(self, node: Any, scope: Optional[SymbolTable] = None) -> bool:
        return self.infer_tensor_type(node, scope=scope).is_string

    def is_number_type(self, node: Any, scope: Optional[SymbolTable] = None) -> bool:
        return self.infer_tensor_type(node, scope=scope).is_int

    def is_float_type(self, node: Any, scope: Optional[SymbolTable] = None) -> bool:
        return self.infer_tensor_type(node, scope=scope).is_float

    def is_bool_type(self, node: Any, scope: Optional[SymbolTable] = None) -> bool:
        return self.infer_tensor_type(node, scope=scope).is_bool

    def is_collection_type(self, node: Any, scope: Optional[SymbolTable] = None) -> bool:
        return self.infer_tensor_type(node, scope=scope).is_collection


class UnifiedSemanticAnalyzer:
    """
    Interprocedural AST semantic analyzer and fixed-point type inference engine:
    1. Builds hierarchical symbol tables (global and per-function/method scopes).
    2. Propagates call-site argument types and body usage constraints iteratively
       to a fixed point over the call graph.
    3. Keeps parameter name heuristics strictly as a lowest-priority fallback for
       uncalled library functions whose parameter types are unconstrained.
    4. Attaches `TensorType` (`node.eval_type`) onto visited AST nodes.
    """

    def __init__(self):
        self.global_scope: SymbolTable = SymbolTable(name="global")
        self.function_scopes: Dict[str, SymbolTable] = {}
        self.type_checker: UnifiedTypeChecker = UnifiedTypeChecker(self.global_scope)
        self.function_defs: Dict[str, FunctionDefStatement] = {}
        self.user_functions: Dict[str, List[str]] = {}
        self.user_function_types: Dict[str, str] = {}
        self.param_types: Dict[str, Dict[str, str]] = {}
        self.explicit_param_types: Dict[str, Dict[str, str]] = {}
        self.explicit_return_types: Dict[str, str] = {}
        self.unsigned_vars: Set[str] = set()
        self.var_bit_widths: Dict[str, int] = {}
        self.var_types: Dict[str, str] = {}
        self.float_arrays: Set[str] = set()
        self.func_aliases: Dict[str, str] = {}
        self.attribute_types: Dict[str, str] = self.type_checker.attribute_types
        self.class_names: Set[str] = set()
        self.class_defs: Dict[str, ClassDefStatement] = {}
        self.class_methods: Dict[str, str] = self.type_checker.class_methods
        self.class_bases: Dict[str, List[str]] = self.type_checker.class_bases
        self.called_functions: Set[str] = set()
        self.call_site_param_types: Dict[str, Dict[str, str]] = {}
        self.body_param_types: Dict[str, Dict[str, str]] = {}
        self.function_owners: Dict[str, Optional[str]] = {}

    def _resolve_annotation_type(
        self,
        ann_raw: Any,
        for_param: bool = False,
    ) -> Optional[str]:
        if ann_raw is None:
            return None
        if isinstance(ann_raw, TensorType):
            tt = ann_raw
        elif isinstance(ann_raw, Variable):
            ann_str = ann_raw.name.strip()
            tt = TensorType.from_legacy(ann_str)
            if tt.is_unknown and ann_str in self.class_names:
                tt = TensorType.object(ann_str)
        elif isinstance(ann_raw, str):
            ann_str = ann_raw.strip()
            if not ann_str:
                return None
            tt = TensorType.from_legacy(ann_str)
            if tt.is_unknown and ann_str in self.class_names:
                tt = TensorType.object(ann_str)
        else:
            return None

        if tt.is_unknown:
            return None
        legacy = tt.to_legacy(prefer_number=True)
        if for_param and legacy == "string":
            return "str_ptr"
        return legacy

    def _sync_width_tables(self) -> None:
        self.unsigned_vars.clear()
        self.var_bit_widths.clear()
        self.var_types.clear()

        global_var_types: Dict[str, str] = {}
        for sym_name, sym in self.global_scope.symbols.items():
            if sym.kind != SymbolKind.VARIABLE:
                continue
            global_var_types[sym_name] = sym.type_name
            self.var_types[sym_name] = sym.type_name
            tt = TensorType.from_legacy(sym.type_name)
            if tt.is_unsigned:
                self.unsigned_vars.add(sym_name)
            if (tt.is_sized_int or tt.is_far_ptr) and tt.bit_width is not None:
                self.var_bit_widths[sym_name] = tt.bit_width

        for fn_name, f_scope in self.function_scopes.items():
            for sym_name, sym in f_scope.symbols.items():
                if sym.kind != SymbolKind.VARIABLE:
                    continue
                tt = TensorType.from_legacy(sym.type_name)
                qual_name = (
                    sym_name
                    if sym_name.startswith(("__closure_", "__fptr_arg_", "__clsattr_"))
                    else f"{fn_name}_{sym_name}"
                )
                candidate_names = [qual_name]

                orig_local: Optional[str] = None
                local_prefix = f"__local_{fn_name}_"
                closure_prefix = f"__closure_{fn_name}_"
                if sym_name.startswith(local_prefix):
                    orig_local = sym_name[len(local_prefix):]
                elif sym_name.startswith(closure_prefix):
                    orig_local = sym_name[len(closure_prefix):]

                if orig_local:
                    candidate_names.append(f"{fn_name}_{orig_local}")

                if sym_name not in global_var_types or global_var_types[sym_name] == sym.type_name:
                    candidate_names.append(sym_name)
                if orig_local and (
                    orig_local not in global_var_types or global_var_types[orig_local] == sym.type_name
                ):
                    candidate_names.append(orig_local)

                for cname in candidate_names:
                    self.var_types[cname] = sym.type_name
                    if tt.is_unsigned:
                        self.unsigned_vars.add(cname)
                    if (tt.is_sized_int or tt.is_far_ptr) and tt.bit_width is not None:
                        self.var_bit_widths[cname] = tt.bit_width

    def get_param_type(self, func_name: str, param_name: str) -> str:
        return self.param_types.get(func_name, {}).get(param_name, "number")

    def get_function_return_type(self, func_name: str) -> str:
        return self.user_function_types.get(func_name, "number")

    # ------------------------------------------------------------------
    # Main Fixed-Point Analysis Entry Point
    # ------------------------------------------------------------------

    def analyze(self, program: Program) -> "UnifiedSemanticAnalyzer":
        if isinstance(program, ASTNode):
            program.eval_type = NONE_TYPE

        self._collect_declarations(program.statements)

        max_passes = max(4, min(12, len(self.function_defs) + 4))
        for pass_idx in range(max_passes):
            snapshot_before = self._state_snapshot()

            self._analyze_statements(program.statements, self.global_scope, current_func=None)

            for func_name, func_stmt in self.function_defs.items():
                f_scope = self.function_scopes[func_name]
                self._infer_params_from_body(func_stmt, f_scope)
                self._resolve_function_params(func_name, func_stmt, f_scope)
                self._analyze_statements(func_stmt.body, f_scope, current_func=func_name)
                explicit_ret = self.explicit_return_types.get(func_name)
                ret_type = explicit_ret if explicit_ret is not None else self._infer_function_return_type(func_stmt, f_scope)
                func_stmt.return_type = ret_type
                func_stmt.eval_type = TensorType(
                    kind=TypeKind.FUNCTION,
                    elem_type=TensorType.from_legacy(ret_type),
                )
                self.user_function_types[func_name] = ret_type
                sym = self.global_scope.lookup(func_name, recursive=False)
                if sym:
                    sym.type_name = ret_type

            for alias_var, target_fn in self.func_aliases.items():
                if target_fn in self.user_function_types:
                    self.user_function_types[alias_var] = self.user_function_types[target_fn]

            self._sync_width_tables()

            if pass_idx >= 2 and self._state_snapshot() == snapshot_before:
                break

        self._analyze_statements(program.statements, self.global_scope, current_func=None)
        for func_name, func_stmt in self.function_defs.items():
            f_scope = self.function_scopes[func_name]
            self._analyze_statements(func_stmt.body, f_scope, current_func=func_name)
        self._sync_width_tables()

        return self

    def _state_snapshot(self) -> Tuple:
        global_syms = tuple(sorted((k, v.type_name) for k, v in self.global_scope.symbols.items()))
        fn_types = tuple(sorted(self.user_function_types.items()))
        p_types = tuple(
            sorted((fn, tuple(sorted(pm.items()))) for fn, pm in self.param_types.items())
        )
        attr_types = tuple(sorted(self.attribute_types.items()))
        u_vars = tuple(sorted(self.unsigned_vars))
        bw_vars = tuple(sorted(self.var_bit_widths.items()))
        return (global_syms, fn_types, p_types, attr_types, u_vars, bw_vars)

    # ------------------------------------------------------------------
    # Declaration Collection
    # ------------------------------------------------------------------

    def _collect_declarations(self, statements: List[Statement]) -> None:
        for stmt in statements or []:
            if isinstance(stmt, ClassDefStatement):
                self.class_names.add(stmt.name)
                self.class_defs[stmt.name] = stmt
                bases: List[str] = []
                if getattr(stmt, "base_class", None):
                    bases.append(stmt.base_class)
                for b in getattr(stmt, "base_classes", None) or []:
                    if b not in bases:
                        bases.append(b)
                if bases:
                    self.class_bases[stmt.name] = bases

        for stmt in statements or []:
            if isinstance(stmt, FunctionDefStatement):
                self._register_function(stmt)
            elif isinstance(stmt, ClassDefStatement):
                stmt.eval_type = TensorType.class_type(stmt.name)
                self.global_scope.define(
                    Symbol(name=stmt.name, kind=SymbolKind.CLASS, type_name=f"class:{stmt.name}")
                )
                for cv in getattr(stmt, "class_vars", None) or []:
                    if isinstance(cv, AssignmentStatement) and isinstance(cv.variable, Variable):
                        cv_t = self.type_checker.infer_type(cv.value, scope=self.global_scope)
                        if cv_t == "string":
                            cv_t = "str_ptr"
                        if cv_t not in ("unknown", "none"):
                            self.attribute_types[cv.variable.name] = cv_t
                            self.attribute_types[f"{stmt.name}.{cv.variable.name}"] = cv_t

                for df in getattr(stmt, "dataclass_fields", None) or []:
                    if isinstance(df, tuple) and len(df) >= 2:
                        f_name, f_ann = df[0], df[1]
                        f_def = df[2] if len(df) >= 3 else None
                        f_type = "unknown"
                        ann_resolved = self._resolve_annotation_type(f_ann)
                        if ann_resolved is not None:
                            f_type = ann_resolved
                        elif f_def is not None:
                            f_type = self.type_checker.infer_type(f_def, scope=self.global_scope)
                        if f_type == "string":
                            f_type = "str_ptr"
                        if f_type not in ("unknown", "none"):
                            self.attribute_types[f_name] = f_type
                            self.attribute_types[f"{stmt.name}.{f_name}"] = f_type

                for method in stmt.methods or []:
                    self._register_function(method, owner_class=stmt.name)

    def _register_function(
        self,
        stmt: FunctionDefStatement,
        owner_class: Optional[str] = None,
    ) -> None:
        self.function_defs[stmt.name] = stmt
        self.user_functions[stmt.name] = list(stmt.params)
        f_scope = self.global_scope.create_child(stmt.name)
        self.function_scopes[stmt.name] = f_scope
        self.param_types.setdefault(stmt.name, {})
        self.call_site_param_types.setdefault(stmt.name, {})
        self.body_param_types.setdefault(stmt.name, {})

        if owner_class is None:
            for cn in self.class_names:
                if stmt.name.startswith(f"{cn}_"):
                    owner_class = cn
                    break

        self.function_owners[stmt.name] = owner_class

        if owner_class:
            prefix = f"{owner_class}_"
            short_name = stmt.name[len(prefix):] if stmt.name.startswith(prefix) else stmt.name
            self.class_methods[f"{owner_class}.{short_name}"] = stmt.name

        raw_param_anns = getattr(stmt, "param_types", None) or {}
        explicit_pmap: Dict[str, str] = {}
        if isinstance(raw_param_anns, dict):
            for p_k, p_ann in raw_param_anns.items():
                resolved_ann = self._resolve_annotation_type(p_ann, for_param=True)
                if resolved_ann is not None:
                    explicit_pmap[p_k] = resolved_ann
        if explicit_pmap:
            self.explicit_param_types[stmt.name] = explicit_pmap

        raw_ret_ann = getattr(stmt, "return_type", None)
        resolved_ret_ann = self._resolve_annotation_type(raw_ret_ann)
        if resolved_ret_ann is not None:
            self.explicit_return_types[stmt.name] = resolved_ret_ann
            self.user_function_types[stmt.name] = resolved_ret_ann

        for idx, p_name in enumerate(stmt.params):
            init_p_type = "number"
            if idx == 0 and p_name == "self" and owner_class:
                init_p_type = f"object:{owner_class}"
            elif p_name in explicit_pmap:
                init_p_type = explicit_pmap[p_name]
            else:
                defaults_map = getattr(stmt, "defaults", None) or {}
                if p_name in defaults_map and defaults_map[p_name] is not None:
                    def_t = self.type_checker.infer_type(defaults_map[p_name], scope=self.global_scope)
                    if def_t in ("string", "str_ptr"):
                        init_p_type = "str_ptr"
                    elif def_t not in ("unknown", "none"):
                        init_p_type = def_t
                elif _is_string_param_heuristic(p_name):
                    init_p_type = "str_ptr"

            f_scope.define(Symbol(name=p_name, kind=SymbolKind.VARIABLE, type_name=init_p_type))
            self.param_types[stmt.name][p_name] = init_p_type

        self.global_scope.define(
            Symbol(
                name=stmt.name,
                kind=SymbolKind.FUNCTION,
                type_name=resolved_ret_ann or stmt.return_type or "unknown",
                params=list(stmt.params),
            )
        )

    # ------------------------------------------------------------------
    # Parameter Type Resolution (Call-Site + Body Usage + Fallback)
    # ------------------------------------------------------------------

    def _resolve_function_params(
        self,
        func_name: str,
        func_stmt: FunctionDefStatement,
        f_scope: SymbolTable,
    ) -> None:
        owner_class = self.function_owners.get(func_name)
        explicit_map = self.explicit_param_types.get(func_name, {})
        call_map = self.call_site_param_types.get(func_name, {})
        body_map = self.body_param_types.get(func_name, {})
        defaults_map = getattr(func_stmt, "defaults", None) or {}
        is_called = func_name in self.called_functions

        for idx, p_name in enumerate(func_stmt.params):
            if idx == 0 and p_name == "self" and owner_class:
                resolved = f"object:{owner_class}"
            elif p_name in explicit_map:
                exp_t = explicit_map[p_name]
                call_t = call_map.get(p_name)
                if (
                    call_t
                    and exp_t in ("array", "set", "dict", "tuple", "frozenset")
                    and call_t.startswith(f"{exp_t}:")
                ):
                    resolved = call_t
                else:
                    resolved = exp_t
            elif p_name in call_map and call_map[p_name] not in ("unknown", "none"):
                call_t = call_map[p_name]
                body_t = body_map.get(p_name)
                if body_t == "str_ptr" and call_t in ("number", "int"):
                    resolved = "str_ptr"
                else:
                    resolved = call_t
            elif p_name in body_map and body_map[p_name] not in ("unknown", "none"):
                resolved = body_map[p_name]
            elif p_name in defaults_map and defaults_map[p_name] is not None:
                def_t = self.type_checker.infer_type(defaults_map[p_name], scope=self.global_scope)
                resolved = "str_ptr" if def_t in ("string", "str_ptr") else (
                    def_t if def_t not in ("unknown", "none") else "number"
                )
            elif not is_called and _is_string_param_heuristic(p_name):
                resolved = "str_ptr"
            else:
                resolved = "number"

            self.param_types.setdefault(func_name, {})[p_name] = resolved
            sym = f_scope.lookup(p_name, recursive=False)
            if sym:
                sym.type_name = resolved
            else:
                f_scope.define(Symbol(name=p_name, kind=SymbolKind.VARIABLE, type_name=resolved))

    def _record_call_site_param_type(
        self,
        func_name: str,
        param_name: str,
        arg_type: str,
    ) -> None:
        self.called_functions.add(func_name)
        if arg_type in ("unknown", "none"):
            return

        norm_t = "str_ptr" if arg_type in ("string", "str_ptr", "char") else arg_type
        call_map = self.call_site_param_types.setdefault(func_name, {})
        cur_t = call_map.get(param_name)

        if cur_t is None or cur_t == "unknown":
            merged = norm_t
        elif cur_t == "str_ptr" or norm_t == "str_ptr":
            merged = "str_ptr"
        elif cur_t == "complex" or norm_t == "complex":
            merged = "complex"
        elif cur_t == "float" or norm_t == "float":
            merged = "float"
        elif cur_t.startswith("object:") or norm_t.startswith("object:"):
            merged = norm_t if norm_t.startswith("object:") else cur_t
        elif ":" in norm_t and cur_t in ("array", "tuple", "dict", "set", "frozenset", "number"):
            merged = norm_t
        elif ":" in cur_t and norm_t in ("array", "tuple", "dict", "set", "frozenset", "number"):
            merged = cur_t
        elif cur_t == "number" and norm_t != "number":
            merged = norm_t
        else:
            merged = cur_t

        call_map[param_name] = merged
        self._set_param_type(func_name, param_name, merged)

    def _set_param_type(self, func_name: str, param_name: str, type_name: str) -> None:
        explicit_t = self.explicit_param_types.get(func_name, {}).get(param_name)
        if explicit_t is not None:
            if not (
                explicit_t in ("array", "set", "dict", "tuple", "frozenset")
                and type_name.startswith(f"{explicit_t}:")
            ):
                return
        cur_t = self.param_types.get(func_name, {}).get(param_name)
        if cur_t == "complex" and type_name in ("number", "int", "float", "bool"):
            return
        if cur_t == "float" and type_name in ("number", "int", "bool"):
            return
        self.param_types.setdefault(func_name, {})[param_name] = type_name
        f_scope = self.function_scopes.get(func_name)
        if f_scope:
            sym = f_scope.lookup(param_name, recursive=False)
            if sym:
                sym.type_name = type_name
            else:
                f_scope.define(Symbol(name=param_name, kind=SymbolKind.VARIABLE, type_name=type_name))

    def _infer_params_from_body(
        self,
        func_stmt: FunctionDefStatement,
        f_scope: SymbolTable,
    ) -> None:
        param_set = set(func_stmt.params)
        if not param_set:
            return

        call_map = self.call_site_param_types.get(func_stmt.name, {})
        string_params: Set[str] = set()

        def _is_known_collection_param(p_name: str) -> bool:
            ct = call_map.get(p_name, "")
            return ct.startswith(("array", "tuple", "dict", "set", "frozenset"))

        def _scan_node(node: Any) -> None:
            if node is None:
                return
            if isinstance(node, list):
                for item in node:
                    _scan_node(item)
                return

            if isinstance(node, MethodCallExpr):
                if isinstance(node.object, Variable) and node.object.name in param_set:
                    if node.method_name in ALL_STRING_METHODS and not _is_known_collection_param(node.object.name):
                        string_params.add(node.object.name)
                _scan_node(node.object)
                for a in node.args:
                    _scan_node(a)

            elif isinstance(node, ArrayAccess):
                arr_var = (
                    node.array.name
                    if isinstance(node.array, Variable)
                    else (node.array if isinstance(node.array, str) else None)
                )
                if arr_var in param_set and not _is_known_collection_param(arr_var):
                    string_params.add(arr_var)
                _scan_node(node.index)

            elif isinstance(node, FunctionCall):
                if node.module is None and node.function in ("len", "ord", "pop_char") and node.args:
                    first_arg = node.args[0]
                    if (
                        isinstance(first_arg, Variable)
                        and first_arg.name in param_set
                        and not _is_known_collection_param(first_arg.name)
                    ):
                        string_params.add(first_arg.name)
                elif node.module == "os" and node.function in ("exists", "cat", "size", "rm", "touch", "write", "exec", "set_arg") and node.args:
                    for s_arg in (node.args[:2] if node.function == "write" else node.args[:1]):
                        if isinstance(s_arg, Variable) and s_arg.name in param_set and not _is_known_collection_param(s_arg.name):
                            string_params.add(s_arg.name)
                elif node.module == "vga" and node.function in ("draw_text", "text") and len(node.args) >= 3:
                    s_arg = node.args[2]
                    if isinstance(s_arg, Variable) and s_arg.name in param_set and not _is_known_collection_param(s_arg.name):
                        string_params.add(s_arg.name)
                elif node.module is None and node.function in self.function_defs:
                    callee_def = self.function_defs[node.function]
                    for i, a in enumerate(node.args):
                        if (
                            i < len(callee_def.params)
                            and isinstance(a, Variable)
                            and a.name in param_set
                        ):
                            callee_p = callee_def.params[i]
                            if self.body_param_types.get(node.function, {}).get(callee_p) == "str_ptr":
                                string_params.add(a.name)
                for a in node.args:
                    _scan_node(a)

            elif isinstance(node, StringConcat):
                if isinstance(node.left, Variable) and node.left.name in param_set:
                    string_params.add(node.left.name)
                if isinstance(node.right, Variable) and node.right.name in param_set:
                    string_params.add(node.right.name)
                _scan_node(node.left)
                _scan_node(node.right)

            elif isinstance(node, Expression):
                if node.operator == "+":
                    lt = self.type_checker.infer_type(node.left, scope=f_scope)
                    rt = self.type_checker.infer_type(node.right, scope=f_scope)
                    if lt in ("string", "str_ptr") and isinstance(node.right, Variable) and node.right.name in param_set:
                        string_params.add(node.right.name)
                    if rt in ("string", "str_ptr") and isinstance(node.left, Variable) and node.left.name in param_set:
                        string_params.add(node.left.name)
                _scan_node(node.left)
                _scan_node(node.right)

            elif isinstance(node, Condition):
                if isinstance(node.left, Variable) and node.left.name in param_set and isinstance(node.right, str):
                    string_params.add(node.left.name)
                elif isinstance(node.right, Variable) and node.right.name in param_set and isinstance(node.left, str):
                    string_params.add(node.right.name)
                _scan_node(node.left)
                _scan_node(node.right)

            elif isinstance(node, LogicalCondition):
                _scan_node(node.left)
                _scan_node(node.right)

            elif isinstance(node, TernaryExpr):
                _scan_node(node.condition)
                _scan_node(node.true_expr)
                _scan_node(node.false_expr)

            elif isinstance(node, AssignmentStatement):
                if (
                    isinstance(node.variable, Variable)
                    and isinstance(node.value, Variable)
                    and node.value.name in param_set
                    and not _is_known_collection_param(node.value.name)
                ):
                    lhs_sym = f_scope.lookup(node.variable.name, recursive=True)
                    if lhs_sym and lhs_sym.type_name in ("string", "str_ptr"):
                        string_params.add(node.value.name)
                _scan_node(node.value)
            elif isinstance(node, UnpackAssignment):
                _scan_node(node.value)
            elif isinstance(node, ArrayAssignment):
                _scan_node(node.target)
                _scan_node(node.value)
            elif isinstance(node, AttributeAssignment):
                _scan_node(node.value)
            elif isinstance(node, PrintStatement):
                _scan_node(node.values)
            elif isinstance(node, ReturnStatement):
                _scan_node(node.value)
            elif isinstance(node, IfStatement):
                _scan_node(node.condition)
                _scan_node(node.body)
                _scan_node(node.else_body)
            elif isinstance(node, IfElifStatement):
                _scan_node(node.conditions)
                _scan_node(node.bodies)
                _scan_node(node.else_body)
            elif isinstance(node, WhileStatement):
                _scan_node(node.condition)
                _scan_node(node.body)
            elif isinstance(node, ForStatement):
                _scan_node(node.start)
                _scan_node(node.end)
                _scan_node(node.step)
                _scan_node(getattr(node, "iterable", None))
                _scan_node(node.body)
            elif isinstance(node, FString):
                _scan_node(node.parts)
            elif hasattr(node, "except_clauses"):
                _scan_node(node.body)
                for c in node.except_clauses:
                    _scan_node(c.body)
                _scan_node(node.else_body)
                _scan_node(node.finally_body)

        _scan_node(func_stmt.body)
        body_map = self.body_param_types.setdefault(func_stmt.name, {})
        for p_name in string_params:
            body_map[p_name] = "str_ptr"
            self._set_param_type(func_stmt.name, p_name, "str_ptr")

    # ------------------------------------------------------------------
    # Statement & Call-Site Analysis
    # ------------------------------------------------------------------

    def _analyze_statements(
        self,
        statements: Optional[List[Statement]],
        scope: SymbolTable,
        current_func: Optional[str],
    ) -> None:
        if not statements:
            return
        for stmt in statements:
            if isinstance(stmt, AssignmentStatement) and isinstance(stmt.variable, Variable):
                var_name = stmt.variable.name
                if isinstance(stmt.value, Variable):
                    rhs_name = stmt.value.name
                    if rhs_name in self.function_defs:
                        self.func_aliases[var_name] = rhs_name
                    elif rhs_name in self.func_aliases:
                        self.func_aliases[var_name] = self.func_aliases[rhs_name]
                elif isinstance(stmt.value, FunctionCall) and stmt.value.module is None:
                    fn_call_target = self.func_aliases.get(stmt.value.function, stmt.value.function)
                    if fn_call_target in self.function_defs:
                        for b_stmt in self.function_defs[fn_call_target].body:
                            if isinstance(b_stmt, ReturnStatement) and isinstance(b_stmt.value, Variable):
                                ret_fn = b_stmt.value.name
                                if ret_fn in self.function_defs:
                                    self.func_aliases[var_name] = ret_fn

                self._inspect_calls_in_expr(stmt.value, scope)
                val_tt = self.type_checker.infer_tensor_type(stmt.value, scope=scope)
                val_type = val_tt.to_legacy(prefer_number=True)

                raw_var_ann = (
                    getattr(stmt, "type_annotation", None)
                    or getattr(stmt, "annotation", None)
                    or getattr(stmt.variable, "type_annotation", None)
                    or getattr(stmt.variable, "annotation", None)
                )
                ann_type = self._resolve_annotation_type(raw_var_ann)
                if ann_type is not None:
                    ann_tt = TensorType.from_legacy(ann_type)
                    if not (
                        ann_tt.is_collection
                        and ann_tt.elem_type is None
                        and val_tt.kind == ann_tt.kind
                        and val_tt.elem_type is not None
                    ):
                        val_type = ann_type
                        val_tt = ann_tt
                        if isinstance(stmt.value, ASTNode):
                            stmt.value.eval_type = ann_tt

                if val_type != "unknown":
                    if var_name in self.float_arrays and val_type in ("array", "array:number"):
                        val_type = "array:float"
                        val_tt = TensorType.from_legacy(val_type)
                    existing = scope.lookup(var_name, recursive=False)
                    existing_tt = TensorType.from_legacy(existing.type_name) if existing else UNKNOWN_TYPE
                    if existing and existing.type_name == "str_ptr" and val_type == "string":
                        stmt.variable.eval_type = STR_PTR_TYPE
                        stmt.eval_type = STR_PTR_TYPE
                    elif (
                        existing
                        and val_type in ("array", "set", "dict", "tuple", "frozenset")
                        and existing.type_name.startswith(f"{val_type}:")
                    ):
                        kept_tt = TensorType.from_legacy(existing.type_name)
                        stmt.variable.eval_type = kept_tt
                        stmt.eval_type = kept_tt
                    elif (
                        existing
                        and ann_type is None
                        and (existing_tt.is_sized_int or existing_tt.is_far_ptr)
                        and val_type in ("number", "int")
                    ):
                        stmt.variable.eval_type = existing_tt
                        stmt.eval_type = existing_tt
                    else:
                        scope.define(Symbol(name=var_name, kind=SymbolKind.VARIABLE, type_name=val_type))
                        stmt.variable.eval_type = val_tt
                        stmt.eval_type = val_tt

            elif isinstance(stmt, UnpackAssignment):
                self._inspect_calls_in_expr(stmt.value, scope)
                val_tt = self.type_checker.infer_tensor_type(stmt.value, scope=scope)
                val_type = val_tt.to_legacy(prefer_number=True)
                elem_t = (
                    val_type.split(":", 1)[1]
                    if ":" in val_type
                    else ("string" if val_type in ("string", "str_ptr") else "number")
                )
                elem_tt = TensorType.from_legacy(elem_t)
                for target in stmt.targets or []:
                    self.type_checker._bind_target_in_scope(target, elem_t, elem_tt, scope)
                stmt.eval_type = val_tt

            elif isinstance(stmt, ForStatement) and isinstance(stmt.variable, Variable):
                loop_t = "number"
                if getattr(stmt, "iterable", None) is not None:
                    iter_t = self.type_checker.infer_type(stmt.iterable, scope=scope)
                    if ":" in iter_t:
                        loop_t = iter_t.split(":", 1)[1]
                    elif iter_t == "range":
                        loop_t = "number"
                    else:
                        loop_t = "string"
                loop_tt = TensorType.from_legacy(loop_t)
                scope.define(Symbol(name=stmt.variable.name, kind=SymbolKind.VARIABLE, type_name=loop_t))
                stmt.variable.eval_type = loop_tt
                stmt.eval_type = NONE_TYPE
                self._inspect_calls_in_expr(stmt.start, scope)
                self._inspect_calls_in_expr(stmt.end, scope)
                self._inspect_calls_in_expr(stmt.step, scope)
                self._inspect_calls_in_expr(getattr(stmt, "iterable", None), scope)
                self._analyze_statements(stmt.body, scope, current_func)
                self._analyze_statements(getattr(stmt, "else_body", None), scope, current_func)

            elif isinstance(stmt, IfStatement):
                self._inspect_calls_in_expr(stmt.condition, scope)
                self.type_checker.infer_tensor_type(stmt.condition, scope=scope)
                stmt.eval_type = NONE_TYPE
                self._analyze_statements(stmt.body, scope, current_func)
                self._analyze_statements(stmt.else_body, scope, current_func)

            elif isinstance(stmt, IfElifStatement):
                for cond in stmt.conditions:
                    self._inspect_calls_in_expr(cond, scope)
                    self.type_checker.infer_tensor_type(cond, scope=scope)
                stmt.eval_type = NONE_TYPE
                for body in stmt.bodies:
                    self._analyze_statements(body, scope, current_func)
                self._analyze_statements(stmt.else_body, scope, current_func)

            elif isinstance(stmt, WhileStatement):
                self._inspect_calls_in_expr(stmt.condition, scope)
                self.type_checker.infer_tensor_type(stmt.condition, scope=scope)
                stmt.eval_type = NONE_TYPE
                self._analyze_statements(stmt.body, scope, current_func)
                self._analyze_statements(getattr(stmt, "else_body", None), scope, current_func)

            elif hasattr(stmt, "except_clauses"):
                stmt.eval_type = NONE_TYPE
                self._analyze_statements(stmt.body, scope, current_func)
                for clause in stmt.except_clauses:
                    if clause.target:
                        t_name = (
                            f"object:{clause.exc_types[0]}"
                            if getattr(clause, "target_is_obj", False) and clause.exc_types
                            else "str_ptr"
                        )
                        scope.define(Symbol(name=clause.target, kind=SymbolKind.VARIABLE, type_name=t_name))
                    self._analyze_statements(clause.body, scope, current_func)
                self._analyze_statements(stmt.else_body, scope, current_func)
                self._analyze_statements(stmt.finally_body, scope, current_func)

            elif hasattr(stmt, "exc_type_id"):
                self._inspect_calls_in_expr(stmt.exception, scope)
                stmt.eval_type = NONE_TYPE

            elif isinstance(stmt, ReturnStatement):
                self._inspect_calls_in_expr(stmt.value, scope)
                stmt.eval_type = self.type_checker.infer_tensor_type(stmt.value, scope=scope)

            elif isinstance(stmt, PrintStatement):
                for v in stmt.values:
                    self._inspect_calls_in_expr(v, scope)
                    self.type_checker.infer_tensor_type(v, scope=scope)
                stmt.eval_type = NONE_TYPE

            elif isinstance(stmt, MethodCallExpr):
                if stmt.method_name in ("append", "add") and isinstance(stmt.object, Variable) and stmt.args:
                    arg_t = self.type_checker.infer_type(stmt.args[0], scope=scope)
                    if arg_t not in ("unknown", "none"):
                        sym = scope.lookup(stmt.object.name)
                        if sym and sym.type_name in ("array", "array:number", "set", "set:number"):
                            base_k = "set" if sym.type_name.startswith("set") else "array"
                            elem_k = "string" if arg_t in ("string", "str_ptr") else arg_t
                            sym.type_name = f"{base_k}:{elem_k}"
                self._inspect_calls_in_expr(stmt, scope)
                self.type_checker.infer_tensor_type(stmt, scope=scope)

            elif isinstance(stmt, FunctionCall):
                self._inspect_calls_in_expr(stmt, scope)
                self.type_checker.infer_tensor_type(stmt, scope=scope)

            elif isinstance(stmt, ArrayAssignment):
                val_type = self.type_checker.infer_type(stmt.value, scope=scope)
                target_arr = getattr(stmt.target, "array", None) or getattr(stmt.target, "object", None)
                if isinstance(target_arr, Variable):
                    target_arr = target_arr.name
                if val_type == "float" and isinstance(target_arr, str):
                    self.float_arrays.add(target_arr)
                    existing = scope.lookup(target_arr, recursive=True)
                    if existing and existing.type_name.startswith("array"):
                        existing.type_name = "array:float"
                    elif existing and existing.type_name.startswith("dict"):
                        existing.type_name = "dict:float"
                self._inspect_calls_in_expr(stmt.target, scope)
                self._inspect_calls_in_expr(stmt.value, scope)
                stmt.eval_type = TensorType.from_legacy(val_type)

            elif isinstance(stmt, AttributeAssignment):
                self._inspect_calls_in_expr(stmt.value, scope)
                val_tt = self.type_checker.infer_tensor_type(stmt.value, scope=scope)
                val_type = val_tt.to_legacy(prefer_number=True)
                raw_attr_ann = (
                    getattr(stmt, "type_annotation", None)
                    or getattr(stmt, "annotation", None)
                    or getattr(stmt.target, "type_annotation", None)
                    or getattr(stmt.target, "annotation", None)
                )
                attr_ann_type = self._resolve_annotation_type(raw_attr_ann)
                if attr_ann_type is not None:
                    val_type = attr_ann_type
                if val_type == "string":
                    val_type = "str_ptr"
                if val_type not in ("unknown", "none"):
                    attr_name = stmt.target.attribute
                    self.attribute_types[attr_name] = val_type
                    obj_ref = stmt.target.object
                    obj_name = obj_ref.name if isinstance(obj_ref, Variable) else (
                        obj_ref if isinstance(obj_ref, str) else None
                    )
                    if obj_name:
                        obj_sym = scope.lookup(obj_name)
                        if obj_sym and obj_sym.type_name.startswith("object:"):
                            cls_name = obj_sym.type_name.split(":", 1)[1]
                            self.attribute_types[f"{cls_name}.{attr_name}"] = val_type
                stmt.target.eval_type = TensorType.from_legacy(val_type)
                stmt.eval_type = TensorType.from_legacy(val_type)

            elif isinstance(stmt, ClassDefStatement):
                for m in stmt.methods or []:
                    m_scope = self.function_scopes.get(m.name)
                    if m_scope:
                        self._infer_params_from_body(m, m_scope)
                        self._resolve_function_params(m.name, m, m_scope)
                        self._analyze_statements(m.body, m_scope, current_func=m.name)

    def _propagate_args_to_function(
        self,
        target_fn_name: str,
        args: List[Any],
        caller_scope: SymbolTable,
        param_offset: int = 0,
    ) -> None:
        if target_fn_name not in self.function_defs:
            return
        self.called_functions.add(target_fn_name)
        target_def = self.function_defs[target_fn_name]
        for i, arg in enumerate(args or []):
            if isinstance(arg, KeywordArgument):
                if arg.name in target_def.params:
                    p_name = arg.name
                    arg_val = arg.value
                else:
                    continue
            else:
                param_idx = i + param_offset
                if param_idx >= len(target_def.params):
                    continue
                p_name = target_def.params[param_idx]
                arg_val = arg

            if isinstance(arg_val, Variable) and (
                arg_val.name in self.function_defs or arg_val.name in self.func_aliases
            ):
                self.func_aliases[p_name] = self.func_aliases.get(arg_val.name, arg_val.name)

            arg_t = self.type_checker.infer_type(arg_val, scope=caller_scope)
            self._record_call_site_param_type(target_fn_name, p_name, arg_t)

    def _inspect_calls_in_expr(self, node: Any, scope: SymbolTable) -> None:
        if node is None:
            return
        if isinstance(node, FunctionCall):
            target_fn_name = (
                self.func_aliases.get(node.function, node.function)
                if node.module is None
                else None
            )
            if target_fn_name:
                if target_fn_name in self.function_defs:
                    self._propagate_args_to_function(target_fn_name, node.args, scope, param_offset=0)
                elif target_fn_name in self.class_names:
                    init_fn = (
                        self.class_methods.get(f"{target_fn_name}.__init__")
                        or f"{target_fn_name}___init__"
                    )
                    if init_fn in self.function_defs:
                        self._propagate_args_to_function(init_fn, node.args, scope, param_offset=1)
            for arg in node.args:
                self._inspect_calls_in_expr(arg, scope)

        elif isinstance(node, MethodCallExpr):
            self._inspect_calls_in_expr(node.object, scope)
            obj_tt = self.type_checker.infer_tensor_type(node.object, scope=scope)
            if obj_tt.is_object and obj_tt.class_name:
                m_sym = self.type_checker._lookup_class_method_symbol(
                    obj_tt.class_name, node.method_name, scope
                )
                target_fn = (
                    m_sym.name
                    if m_sym
                    else (
                        self.class_methods.get(f"{obj_tt.class_name}.{node.method_name}")
                        or f"{obj_tt.class_name}_{node.method_name}"
                    )
                )
                if target_fn in self.function_defs:
                    target_def = self.function_defs[target_fn]
                    offset = 1 if (target_def.params and target_def.params[0] == "self") else 0
                    self._propagate_args_to_function(target_fn, node.args, scope, param_offset=offset)
            for arg in node.args:
                self._inspect_calls_in_expr(arg, scope)

        elif isinstance(node, ObjectInstantiation):
            init_fn = (
                getattr(node, "init_func", None)
                or self.class_methods.get(f"{node.class_name}.__init__")
                or f"{node.class_name}___init__"
            )
            if init_fn in self.function_defs:
                self._propagate_args_to_function(init_fn, node.args, scope, param_offset=1)
            for arg in node.args:
                self._inspect_calls_in_expr(arg, scope)

        elif isinstance(node, (Expression, StringConcat, Condition, LogicalCondition)):
            self._inspect_calls_in_expr(node.left, scope)
            self._inspect_calls_in_expr(node.right, scope)

        elif isinstance(node, TernaryExpr):
            self._inspect_calls_in_expr(node.condition, scope)
            self._inspect_calls_in_expr(node.true_expr, scope)
            self._inspect_calls_in_expr(node.false_expr, scope)

        elif isinstance(node, ArrayAccess):
            if isinstance(node.array, ASTNode):
                self._inspect_calls_in_expr(node.array, scope)
            self._inspect_calls_in_expr(node.index, scope)

        elif isinstance(node, SliceExpr):
            if isinstance(node.object, ASTNode):
                self._inspect_calls_in_expr(node.object, scope)
            self._inspect_calls_in_expr(node.start, scope)
            self._inspect_calls_in_expr(node.stop, scope)
            self._inspect_calls_in_expr(node.step, scope)

        elif isinstance(node, FString):
            for p in node.parts:
                self._inspect_calls_in_expr(p, scope)

        elif isinstance(node, (ArrayLiteral, TupleLiteral, SetLiteral)):
            for e in node.elements:
                self._inspect_calls_in_expr(e, scope)

        elif isinstance(node, DictLiteral):
            for k in node.keys:
                self._inspect_calls_in_expr(k, scope)
            for v in node.values:
                self._inspect_calls_in_expr(v, scope)

        elif isinstance(node, ListComp):
            for cl in node.clauses or []:
                self._inspect_calls_in_expr(cl.iterable, scope)
                for cond in cl.conditions or []:
                    self._inspect_calls_in_expr(cond, scope)
            self._inspect_calls_in_expr(node.element, scope)

        elif isinstance(node, DictComp):
            for cl in node.clauses or []:
                self._inspect_calls_in_expr(cl.iterable, scope)
                for cond in cl.conditions or []:
                    self._inspect_calls_in_expr(cond, scope)
            self._inspect_calls_in_expr(node.key, scope)
            self._inspect_calls_in_expr(node.value, scope)

        elif isinstance(node, KeywordArgument):
            self._inspect_calls_in_expr(node.value, scope)

        elif isinstance(node, (StarredArg, DoubleStarredArg)):
            self._inspect_calls_in_expr(node.value, scope)

    # ------------------------------------------------------------------
    # Return Type Inference
    # ------------------------------------------------------------------

    def _infer_function_return_type(
        self,
        func_stmt: FunctionDefStatement,
        f_scope: SymbolTable,
    ) -> str:
        return_types: List[str] = []

        def _collect_returns(stmts: Optional[List[Statement]]) -> None:
            if not stmts:
                return
            for s in stmts:
                if isinstance(s, ReturnStatement) and s.value is not None:
                    t = self.type_checker.infer_type(s.value, scope=f_scope)
                    return_types.append(t)
                elif isinstance(s, IfStatement):
                    _collect_returns(s.body)
                    _collect_returns(s.else_body)
                elif isinstance(s, IfElifStatement):
                    for b in s.bodies:
                        _collect_returns(b)
                    _collect_returns(s.else_body)
                elif isinstance(s, WhileStatement):
                    _collect_returns(s.body)
                    _collect_returns(getattr(s, "else_body", None))
                elif isinstance(s, ForStatement):
                    _collect_returns(s.body)
                    _collect_returns(getattr(s, "else_body", None))
                elif hasattr(s, "except_clauses"):
                    _collect_returns(s.body)
                    for c in s.except_clauses:
                        _collect_returns(c.body)
                    _collect_returns(s.else_body)
                    _collect_returns(s.finally_body)

        _collect_returns(func_stmt.body)

        for t in return_types:
            if t in ("string", "str_ptr"):
                return "string"
        for t in return_types:
            if t == "complex":
                return "complex"
        for t in return_types:
            if t == "float":
                return "float"
        for t in return_types:
            if t == "bool":
                return "bool"
        for t in return_types:
            if t not in ("unknown", "none"):
                return t

        if func_stmt.name.startswith(("to_hex", "to_str", "str_", "hex_", "format_", "get_tail")):
            return "string"
        return "number"


# Drop-in aliases for seamless delegation
TypeChecker = UnifiedTypeChecker
SemanticAnalyzer = UnifiedSemanticAnalyzer

__all__ = [
    "UnifiedTypeChecker",
    "UnifiedSemanticAnalyzer",
    "TypeChecker",
    "SemanticAnalyzer",
    "STRING_STR_METHODS",
    "STRING_TUPLE_METHODS",
    "STRING_ARRAY_METHODS",
    "STRING_BOOL_METHODS",
    "STRING_INT_METHODS",
    "ALL_STRING_METHODS",
    "SET_BOOL_METHODS",
    "SET_OP_METHODS",
    "COLLECTION_MUTATING_METHODS",
]
