# tensorlang/semantics/desugar_pkg/specializer.py
"""
Call specialization, argument binding, vararg/kwarg unrolling, and decorator
inlining for TensorLang AST desugaring.
Provides:
- `CallSpecializerMixin`: Mixin class implementing decorator inlining
  (`_apply_decorators`, `_try_desugar_decorated_function`, `_rewrite_decorator_wrapper_body`),
  call argument normalization and Python-compatible binding validation
  (`_normalize_calls_in_stmts`, `_normalize_calls_in_node`, `_bind_call_arguments`,
  `_expand_call_args_list`), and `*args` / `**kwargs` specialization and static
  loop unrolling (`_get_or_create_vararg_specialization`, `_unroll_vararg_in_stmts`,
  `_rewrite_vararg_kwarg_body`, `_rewrite_vararg_kwarg_expr`,
  `_replace_dict_var_lookup_in_node`).
"""
import copy
from typing import Any, Dict, List, Optional, Set, Tuple, Union
from tensorlang.ast import (
    ArrayAccess, ArrayLiteral, AssignmentStatement, BooleanLiteral,
    ClassDefStatement, Condition, DictLiteral, DoubleStarredArg,
    Expression, FloatLiteral, ForStatement, FunctionCall,
    FunctionDefStatement, KeywordArgument, MethodCallExpr,
    ObjectInstantiation, PrintStatement, SetLiteral, SliceExpr,
    StarredArg, Statement, TupleLiteral, Variable,
)
from tensorlang.ast.visitor import ASTTransformer, any_node

class _DecoratorWrapperBodyTransformer(ASTTransformer):
    """Rewrites decorator wrapper bodies to inline wrapped calls and expand *args / args[i]."""
    def __init__(
        self,
        input_func_param: str,
        target_func_name: str,
        vararg_name: Optional[str],
        orig_params: List[str],
        param_map: Optional[Dict[str, str]] = None,
        orig_vararg: Optional[str] = None,
        kwarg_name: Optional[str] = None,
        orig_kwarg: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.input_func_param = input_func_param
        self.target_func_name = target_func_name
        self.vararg_name = vararg_name
        self.orig_params = orig_params
        self.param_map: Dict[str, str] = param_map or {}
        self.orig_vararg = orig_vararg
        self.kwarg_name = kwarg_name
        self.orig_kwarg = orig_kwarg
    def visit(self, node: Any) -> Any:
        if node is None:
            return None
        if isinstance(node, list):
            return [self.visit(item) for item in node]
        return super().visit(node)
    def visit_Variable(self, node: Variable) -> Variable:
        if node.name in self.param_map:
            return Variable(self.param_map[node.name])
        return node
    def visit_ArrayAccess(self, node: ArrayAccess) -> Any:
        arr_name = node.array.name if isinstance(node.array, Variable) else (node.array if isinstance(node.array, str) else None)
        if self.vararg_name and arr_name == self.vararg_name and isinstance(node.index, int) and not isinstance(node.index, bool):
            idx = node.index if node.index >= 0 else len(self.orig_params) + node.index
            if 0 <= idx < len(self.orig_params):
                return Variable(self.orig_params[idx])
        return super().visit_ArrayAccess(node)
    def visit_FunctionCall(self, node: FunctionCall) -> FunctionCall:
        if not node.args and getattr(node, 'arguments', None):
            node.args = list(node.arguments)
        new_args: List[Any] = []
        for a in (node.args or []):
            if isinstance(a, StarredArg) and isinstance(a.value, Variable) and self.vararg_name and a.value.name == self.vararg_name:
                new_args.extend(Variable(p) for p in self.orig_params)
                if self.orig_vararg:
                    new_args.append(StarredArg(value=Variable(self.orig_vararg)))
            elif isinstance(a, DoubleStarredArg) and isinstance(a.value, Variable) and self.kwarg_name and a.value.name == self.kwarg_name and self.orig_kwarg:
                new_args.append(DoubleStarredArg(value=Variable(self.orig_kwarg)))
            else:
                new_args.append(self.visit(a))
        node.args = new_args
        node.arguments = new_args
        if node.module is None and node.function == self.input_func_param:
            node.function = self.target_func_name
        return node

class _CallNormalizerTransformer(ASTTransformer):
    """Normalizes function calls, method calls, print statements, and object instantiations."""
    def __init__(self, owner: "CallSpecializerMixin") -> None:
        super().__init__()
        self.owner = owner
    def visit(self, node: Any) -> Any:
        if node is None:
            return None
        if isinstance(node, list):
            return [self.visit(item) for item in node]
        return super().visit(node)
    def visit_FunctionDefStatement(self, node: FunctionDefStatement) -> FunctionDefStatement:
        if getattr(node, 'vararg', None) is not None or getattr(node, 'kwarg', None) is not None:
            return node
        node.body = self.visit(node.body)
        return node
    def visit_ClassDefStatement(self, node: ClassDefStatement) -> ClassDefStatement:
        node.methods = [self.visit(m) for m in node.methods]
        return node
    def visit_AssignmentStatement(self, node: AssignmentStatement) -> AssignmentStatement:
        node.value = self.visit(node.value)
        if isinstance(node.variable, Variable) and isinstance(node.value, (ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral)):
            self.owner.known_collections[node.variable.name] = copy.deepcopy(node.value)
        return node
    def visit_PrintStatement(self, node: PrintStatement) -> PrintStatement:
        if node.values:
            norm_vals = [self.visit(v) for v in node.values]
            node.values = self.owner._expand_call_args_list(norm_vals, self.owner.known_collections, allow_kwargs=False)
            node.value = node.values[0] if len(node.values) == 1 else node.values
        elif node.value is not None:
            node.value = self.visit(node.value)
            node.values = [node.value]
        return node
    def visit_FunctionCall(self, node: FunctionCall) -> Any:
        if not node.args and getattr(node, 'arguments', None):
            node.args = list(node.arguments)
        norm_args = [self.visit(a) for a in (node.args or [])]
        norm_args = self.owner._expand_call_args_list(norm_args, self.owner.known_collections, allow_kwargs=True)
        node.args = norm_args
        node.arguments = norm_args
        if node.module is None and node.function in self.owner.top_level_funcs:
            return self.owner._bind_call_arguments(node, self.owner.top_level_funcs[node.function])
        return node
    def visit_ObjectInstantiation(self, node: ObjectInstantiation) -> ObjectInstantiation:
        norm_args = [self.visit(a) for a in (node.args or [])]
        node.args = self.owner._expand_call_args_list(norm_args, self.owner.known_collections, allow_kwargs=True)
        init_fn = getattr(node, 'init_func', None) or f"{node.class_name}___init__"
        if init_fn in self.owner.top_level_funcs:
            dummy_call = FunctionCall(module=None, function=init_fn, args=[Variable('self')] + list(node.args))
            bound_call = self.owner._bind_call_arguments(dummy_call, self.owner.top_level_funcs[init_fn])
            node.args = bound_call.args[1:]
        return node
    def visit_MethodCallExpr(self, node: MethodCallExpr) -> MethodCallExpr:
        node.object = self.visit(node.object)
        norm_args = [self.visit(a) for a in (node.args or [])]
        node.args = self.owner._expand_call_args_list(norm_args, self.owner.known_collections, allow_kwargs=True)
        return node

class _DictVarLookupReplacer(ASTTransformer):
    """Replaces `dict_name[key_var_name]` indexing with `replacement_var`."""
    def __init__(self, dict_name: str, key_var_name: str, replacement_var: Variable) -> None:
        super().__init__()
        self.dict_name = dict_name
        self.key_var_name = key_var_name
        self.replacement_var = replacement_var
    def visit(self, node: Any) -> Any:
        if node is None or isinstance(node, (int, float, str, bool)):
            return node
        if isinstance(node, list):
            return [self.visit(item) for item in node]
        return super().visit(node)
    def visit_ArrayAccess(self, node: ArrayAccess) -> Any:
        arr_n = node.array.name if isinstance(node.array, Variable) else (node.array if isinstance(node.array, str) else None)
        if arr_n == self.dict_name and isinstance(node.index, Variable) and node.index.name == self.key_var_name:
            return copy.deepcopy(self.replacement_var)
        return super().visit_ArrayAccess(node)

class _VarargKwargTransformer(ASTTransformer):
    """Rewrites *vararg / **kwarg expressions and unrolls static vararg/kwarg loops."""
    def __init__(
        self,
        owner: "CallSpecializerMixin",
        vararg_name: Optional[str],
        va_params: List[str],
        kwarg_name: Optional[str],
        kw_keys: List[str],
        kw_params: List[str],
    ) -> None:
        super().__init__()
        self.owner = owner
        self.vararg_name = vararg_name
        self.va_params = va_params
        self.kwarg_name = kwarg_name
        self.kw_keys = kw_keys
        self.kw_params = kw_params
        self.kw_map: Dict[str, str] = dict(zip(kw_keys, kw_params))
    def visit(self, node: Any) -> Any:
        if node is None or isinstance(node, (int, float, str, bool)):
            return node
        if isinstance(node, list):
            return [self.visit(item) for item in node]
        return super().visit(node)
    def visit_ArrayAccess(self, node: ArrayAccess) -> Any:
        node.index = self.visit(node.index)
        arr_name = node.array.name if isinstance(node.array, Variable) else (node.array if isinstance(node.array, str) else None)
        if self.vararg_name and arr_name == self.vararg_name and isinstance(node.index, int) and not isinstance(node.index, bool):
            idx = node.index if node.index >= 0 else len(self.va_params) + node.index
            if 0 <= idx < len(self.va_params):
                return Variable(self.va_params[idx])
        if self.kwarg_name and arr_name == self.kwarg_name and isinstance(node.index, str) and node.index in self.kw_map:
            return Variable(self.kw_map[node.index])
        if not isinstance(node.array, (str, Variable)):
            node.array = self.visit(node.array)
        return node
    def visit_MethodCallExpr(self, node: MethodCallExpr) -> Any:
        node.object = self.visit(node.object)
        node.args = [self.visit(a) for a in (node.args or [])]
        if self.kwarg_name and isinstance(node.object, Variable) and node.object.name == self.kwarg_name:
            if node.method_name == 'get' and node.args and isinstance(node.args[0], str):
                k_str = node.args[0]
                if k_str in self.kw_map:
                    return Variable(self.kw_map[k_str])
                return node.args[1] if len(node.args) >= 2 else Variable('None')
            if node.method_name == 'keys' and not node.args:
                return ArrayLiteral(elements=list(self.kw_map.keys()))
            if node.method_name == 'values' and not node.args:
                return ArrayLiteral(elements=[Variable(kp) for kp in self.kw_map.values()])
        return node
    def visit_FunctionCall(self, node: FunctionCall) -> Any:
        if not node.args and getattr(node, 'arguments', None):
            node.args = list(node.arguments)
        new_args: List[Any] = []
        for a in (node.args or []):
            if isinstance(a, StarredArg) and self.vararg_name and isinstance(a.value, Variable) and a.value.name == self.vararg_name:
                new_args.extend(Variable(p) for p in self.va_params)
            elif isinstance(a, DoubleStarredArg) and self.kwarg_name and isinstance(a.value, Variable) and a.value.name == self.kwarg_name:
                new_args.extend(KeywordArgument(name=k, value=Variable(kp)) for k, kp in self.kw_map.items())
            else:
                new_args.append(self.visit(a))
        node.args = new_args
        node.arguments = new_args
        if node.module is None and len(node.args) == 1 and isinstance(node.args[0], Variable):
            arg_v = node.args[0].name
            if self.vararg_name and arg_v == self.vararg_name:
                if node.function == 'len':
                    return len(self.va_params)
                if node.function == 'sum':
                    if not self.va_params:
                        return 0
                    acc: Any = Variable(self.va_params[0])
                    for p in self.va_params[1:]:
                        acc = Expression(acc, '+', Variable(p))
                    return acc
                if node.function in ('min', 'max') and len(self.va_params) >= 2:
                    return FunctionCall(module=None, function=node.function, args=[Variable(p) for p in self.va_params])
            if self.kwarg_name and arg_v == self.kwarg_name and node.function == 'len':
                return len(self.kw_map)
        return node
    def _visit_membership_node(self, node: Union[Expression, Condition]) -> Any:
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        if self.kwarg_name and node.operator in ('in', 'not in') and isinstance(node.right, Variable) and node.right.name == self.kwarg_name:
            if isinstance(node.left, str):
                found = node.left in self.kw_map
                res_bool = found if node.operator == 'in' else (not found)
                return BooleanLiteral(res_bool) if isinstance(node, Expression) else Condition(1 if res_bool else 0, '!=', 0)
        return node
    def visit_Expression(self, node: Expression) -> Any:
        return self._visit_membership_node(node)
    def visit_Condition(self, node: Condition) -> Any:
        return self._visit_membership_node(node)
    def _visit_sequence_literal(self, node: Union[ArrayLiteral, TupleLiteral, SetLiteral]) -> Any:
        new_elems: List[Any] = []
        for e in node.elements:
            if isinstance(e, StarredArg) and self.vararg_name and isinstance(e.value, Variable) and e.value.name == self.vararg_name:
                new_elems.extend(Variable(p) for p in self.va_params)
            else:
                new_elems.append(self.visit(e))
        node.elements = new_elems
        return node
    def visit_ArrayLiteral(self, node: ArrayLiteral) -> ArrayLiteral:
        return self._visit_sequence_literal(node)
    def visit_TupleLiteral(self, node: TupleLiteral) -> TupleLiteral:
        return self._visit_sequence_literal(node)
    def visit_SetLiteral(self, node: SetLiteral) -> SetLiteral:
        return self._visit_sequence_literal(node)
    def visit_DictLiteral(self, node: DictLiteral) -> DictLiteral:
        new_k, new_v = [], []
        for k, v in zip(node.keys, node.values):
            dstar = k if isinstance(k, DoubleStarredArg) else (v if isinstance(v, DoubleStarredArg) else None)
            if dstar is not None and self.kwarg_name and isinstance(dstar.value, Variable) and dstar.value.name == self.kwarg_name:
                for kw_k, kw_p in self.kw_map.items():
                    new_k.append(kw_k)
                    new_v.append(Variable(kw_p))
            else:
                new_k.append(self.visit(k))
                new_v.append(self.visit(v))
        node.keys = new_k
        node.values = new_v
        return node
    def visit_PrintStatement(self, node: PrintStatement) -> PrintStatement:
        if node.values:
            new_vals: List[Any] = []
            for v in node.values:
                if isinstance(v, StarredArg) and self.vararg_name and isinstance(v.value, Variable) and v.value.name == self.vararg_name:
                    new_vals.extend(Variable(p) for p in self.va_params)
                else:
                    new_vals.append(self.visit(v))
            node.values = new_vals
            node.value = node.values[0] if len(node.values) == 1 else node.values
        elif node.value is not None:
            node.value = self.visit(node.value)
            node.values = [node.value]
        return node
    def visit_ForStatement(self, stmt: ForStatement) -> Union[ForStatement, List[Statement]]:
        if self.vararg_name and isinstance(stmt.iterable, Variable) and stmt.iterable.name == self.vararg_name:
            result: List[Statement] = []
            for p_name in self.va_params:
                result.append(AssignmentStatement(variable=copy.deepcopy(stmt.variable), value=Variable(p_name)))
                result.extend(self._transform_statements(copy.deepcopy(stmt.body)))
            if stmt.else_body:
                result.extend(self._transform_statements(copy.deepcopy(stmt.else_body)))
            return result
        is_iter_kwargs = self.kwarg_name and (
            (isinstance(stmt.iterable, Variable) and stmt.iterable.name == self.kwarg_name)
            or (
                isinstance(stmt.iterable, MethodCallExpr)
                and isinstance(stmt.iterable.object, Variable)
                and stmt.iterable.object.name == self.kwarg_name
                and stmt.iterable.method_name in ('keys', 'items')
            )
        )
        if is_iter_kwargs:
            result = []
            loop_var = stmt.variable
            for k_str, kp_name in self.kw_map.items():
                if isinstance(loop_var, Variable):
                    result.append(AssignmentStatement(variable=copy.deepcopy(loop_var), value=k_str))
                    cloned_body = self.owner._replace_dict_var_lookup_in_node(
                        copy.deepcopy(stmt.body), self.kwarg_name, loop_var.name, Variable(kp_name)
                    )
                elif isinstance(loop_var, (list, TupleLiteral, ArrayLiteral)):
                    t_elems = loop_var if isinstance(loop_var, list) else list(loop_var.elements)
                    if len(t_elems) == 2:
                        result.append(AssignmentStatement(variable=copy.deepcopy(t_elems[0]), value=k_str))
                        result.append(AssignmentStatement(variable=copy.deepcopy(t_elems[1]), value=Variable(kp_name)))
                    cloned_body = copy.deepcopy(stmt.body)
                    if len(t_elems) == 2 and isinstance(t_elems[0], Variable):
                        cloned_body = self.owner._replace_dict_var_lookup_in_node(
                            cloned_body, self.kwarg_name, t_elems[0].name, Variable(kp_name)
                        )
                else:
                    cloned_body = copy.deepcopy(stmt.body)
                result.extend(self._transform_statements(cloned_body))
            if stmt.else_body:
                result.extend(self._transform_statements(copy.deepcopy(stmt.else_body)))
            return result
        if (
            self.kwarg_name
            and isinstance(stmt.iterable, MethodCallExpr)
            and isinstance(stmt.iterable.object, Variable)
            and stmt.iterable.object.name == self.kwarg_name
            and stmt.iterable.method_name == 'values'
        ):
            result = []
            for kp_name in self.kw_map.values():
                result.append(AssignmentStatement(variable=copy.deepcopy(stmt.variable), value=Variable(kp_name)))
                result.extend(self._transform_statements(copy.deepcopy(stmt.body)))
            if stmt.else_body:
                result.extend(self._transform_statements(copy.deepcopy(stmt.else_body)))
            return result
        stmt.start = self.visit(stmt.start)
        stmt.end = self.visit(stmt.end)
        stmt.step = self.visit(stmt.step)
        stmt.iterable = self.visit(stmt.iterable)
        stmt.body = self._transform_statements(stmt.body)
        if stmt.else_body:
            stmt.else_body = self._transform_statements(stmt.else_body)
        return stmt

class CallSpecializerMixin:
    """Mixin providing decorator inlining, call argument binding, and *vararg/**kwarg specialization."""
    def __init__(self) -> None:
        if not hasattr(self, 'top_level_funcs'):
            self.top_level_funcs: Dict[str, FunctionDefStatement] = {}
        if not hasattr(self, 'vararg_specializations'):
            self.vararg_specializations: Dict[Any, FunctionDefStatement] = {}
        if not hasattr(self, 'known_collections'):
            self.known_collections: Dict[str, Any] = {}
    def _ensure_specializer_state(self) -> None:
        if not hasattr(self, 'top_level_funcs') or self.top_level_funcs is None:
            self.top_level_funcs = {}
        if not hasattr(self, 'vararg_specializations') or self.vararg_specializations is None:
            self.vararg_specializations = {}
        if not hasattr(self, 'known_collections') or self.known_collections is None:
            self.known_collections = {}
    @staticmethod
    def _same_literal_val(a: Any, b: Any) -> bool:
        if isinstance(a, BooleanLiteral) and isinstance(b, BooleanLiteral):
            return a.value == b.value
        if isinstance(a, FloatLiteral) and isinstance(b, FloatLiteral):
            return a.value == b.value
        return type(a) is type(b) and isinstance(a, (int, float, str, bool)) and a == b
    def _expr_mentions_var(self, node: Any, var_name: str) -> bool:
        return any_node(
            node,
            lambda n: (
                (isinstance(n, Variable) and n.name == var_name)
                or (isinstance(n, FunctionCall) and n.module is None and n.function == var_name)
                or (isinstance(n, ArrayAccess) and n.array == var_name)
                or (isinstance(n, SliceExpr) and n.object == var_name)
            ),
        )
    def _stmt_mentions_var(self, stmt: Statement, var_name: str) -> bool:
        return self._expr_mentions_var(stmt, var_name)
    def _extract_static_elements(self, expr: Any, known_cols: Dict[str, Any]) -> Optional[List[Any]]:
        if expr is None:
            return None
        if isinstance(expr, (ArrayLiteral, TupleLiteral, SetLiteral)):
            out: List[Any] = []
            for e in expr.elements:
                if isinstance(e, StarredArg):
                    sub = self._extract_static_elements(e.value, known_cols)
                    if sub is None:
                        return None
                    out.extend(copy.deepcopy(sub))
                else:
                    out.append(copy.deepcopy(e))
            return out
        if isinstance(expr, DictLiteral):
            kv = self._extract_static_dict(expr, known_cols)
            return list(kv[0]) if kv is not None else None
        if isinstance(expr, Variable) and expr.name in known_cols:
            return self._extract_static_elements(known_cols[expr.name], known_cols)
        return None
    def _extract_static_dict(self, expr: Any, known_cols: Dict[str, Any]) -> Optional[Tuple[List[Any], List[Any]]]:
        if expr is None:
            return None
        if isinstance(expr, DictLiteral):
            keys, vals = [], []
            for k, v in zip(expr.keys, expr.values):
                dstar = k if isinstance(k, DoubleStarredArg) else (v if isinstance(v, DoubleStarredArg) else None)
                if dstar is not None:
                    sub = self._extract_static_dict(dstar.value, known_cols)
                    if sub is None:
                        return None
                    for sk, sv in zip(sub[0], sub[1]):
                        self._dict_set_item(keys, vals, copy.deepcopy(sk), copy.deepcopy(sv))
                else:
                    self._dict_set_item(keys, vals, copy.deepcopy(k), copy.deepcopy(v))
            return keys, vals
        if isinstance(expr, Variable) and expr.name in known_cols:
            return self._extract_static_dict(known_cols[expr.name], known_cols)
        return None
    def _dict_set_item(self, keys: List[Any], vals: List[Any], k: Any, v: Any) -> None:
        for idx, ek in enumerate(keys):
            if self._same_literal_val(ek, k):
                vals[idx] = v
                return
        keys.append(k)
        vals.append(v)
    def _desugar_collections_in_stmts(self, stmts: List[Statement], known_cols: Dict[str, Any]) -> List[Statement]:
        return stmts
    # -------------------------------------------------------------------------
    # Step 1: Decorators (@decorator, stacked @dec1 + @dec2)
    # -------------------------------------------------------------------------
    def _apply_decorators(self, statements: List[Statement]) -> List[Statement]:
        self._ensure_specializer_state()
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs.setdefault(stmt.name, stmt)
        used_decorators: Set[str] = {
            dec_name
            for stmt in statements
            if isinstance(stmt, FunctionDefStatement) and stmt.decorators
            for dec_name in stmt.decorators
        }
        result: List[Statement] = []
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement) and stmt.name in used_decorators and not stmt.decorators:
                continue
            if isinstance(stmt, FunctionDefStatement) and stmt.decorators:
                result.extend(self._try_desugar_decorated_function(stmt))
            else:
                result.append(stmt)
        return result
    def _try_desugar_decorated_function(
        self,
        stmt: FunctionDefStatement,
        top_level_funcs: Optional[Dict[str, FunctionDefStatement]] = None,
    ) -> List[FunctionDefStatement]:
        self._ensure_specializer_state()
        funcs_map = top_level_funcs if top_level_funcs is not None else self.top_level_funcs
        if not stmt.decorators:
            return [stmt]
        emitted: List[FunctionDefStatement] = []
        orig_name = stmt.name
        current_fn = copy.deepcopy(stmt)
        current_fn.decorators = []
        preserved_decorators: List[str] = []
        for dec_idx, dec_name in enumerate(reversed(stmt.decorators)):
            dec_def = funcs_map.get(dec_name)
            if dec_def is None or not dec_def.params:
                preserved_decorators.append(dec_name)
                continue
            input_func_param = dec_def.params[0]
            wrapper_def = next((d for d in dec_def.body if isinstance(d, FunctionDefStatement)), None)
            if wrapper_def is None:
                preserved_decorators.append(dec_name)
                continue
            hidden_orig_name = f"__orig_{orig_name}" if dec_idx == 0 else f"__orig_{dec_idx}_{orig_name}"
            orig_fn = copy.deepcopy(current_fn)
            orig_fn.name = hidden_orig_name
            emitted.append(orig_fn)
            funcs_map[hidden_orig_name] = orig_fn
            if funcs_map is not self.top_level_funcs:
                self.top_level_funcs[hidden_orig_name] = orig_fn
            orig_params = list(orig_fn.params)
            vararg_name = wrapper_def.vararg
            param_map = (
                dict(zip(wrapper_def.params, orig_params))
                if not vararg_name and wrapper_def.params and len(wrapper_def.params) == len(orig_params)
                else {}
            )
            new_body = self._rewrite_decorator_wrapper_body(
                copy.deepcopy(wrapper_def.body),
                input_func_param=input_func_param,
                target_func_name=hidden_orig_name,
                vararg_name=vararg_name,
                orig_params=orig_params,
                param_map=param_map,
                orig_vararg=orig_fn.vararg,
                kwarg_name=getattr(wrapper_def, 'kwarg', None),
                orig_kwarg=getattr(orig_fn, 'kwarg', None),
            )
            current_fn = FunctionDefStatement(
                name=orig_name,
                params=orig_params,
                body=new_body,
                return_type=orig_fn.return_type,
                defaults=copy.deepcopy(orig_fn.defaults),
                pos_only=list(orig_fn.pos_only),
                kw_only=list(orig_fn.kw_only),
                vararg=orig_fn.vararg,
                kwarg=getattr(orig_fn, 'kwarg', None),
                decorators=[],
            )
            funcs_map[orig_name] = current_fn
            if funcs_map is not self.top_level_funcs:
                self.top_level_funcs[orig_name] = current_fn
        current_fn.decorators = list(reversed(preserved_decorators))
        emitted.append(current_fn)
        return emitted
    def _rewrite_decorator_wrapper_body(
        self,
        node: Any,
        input_func_param: str,
        target_func_name: str,
        vararg_name: Optional[str],
        orig_params: List[str],
        param_map: Optional[Dict[str, str]] = None,
        orig_vararg: Optional[str] = None,
        kwarg_name: Optional[str] = None,
        orig_kwarg: Optional[str] = None,
    ) -> Any:
        return _DecoratorWrapperBodyTransformer(
            input_func_param=input_func_param,
            target_func_name=target_func_name,
            vararg_name=vararg_name,
            orig_params=orig_params,
            param_map=param_map,
            orig_vararg=orig_vararg,
            kwarg_name=kwarg_name,
            orig_kwarg=orig_kwarg,
        ).visit(node)
    # -------------------------------------------------------------------------
    # Step 3: Call normalization, argument binding, *vararg and **kwarg
    # -------------------------------------------------------------------------
    def _expand_call_args_list(
        self,
        args: List[Any],
        known_cols: Optional[Dict[str, Any]] = None,
        allow_kwargs: bool = True,
    ) -> List[Any]:
        self._ensure_specializer_state()
        if not args:
            return []
        cols = known_cols if known_cols is not None else self.known_collections
        expanded: List[Any] = []
        for a in args:
            if isinstance(a, StarredArg):
                elems = self._extract_static_elements(a.value, cols)
                if elems is not None:
                    expanded.extend(copy.deepcopy(e) for e in elems)
                else:
                    expanded.append(a)
            elif isinstance(a, DoubleStarredArg) and allow_kwargs:
                kv = self._extract_static_dict(a.value, cols)
                if kv is not None:
                    for k, v in zip(kv[0], kv[1]):
                        k_name = k if isinstance(k, str) else str(k)
                        expanded = [ex for ex in expanded if not (isinstance(ex, KeywordArgument) and ex.name == k_name)]
                        expanded.append(KeywordArgument(name=k_name, value=copy.deepcopy(v)))
                else:
                    expanded.append(a)
            else:
                expanded.append(a)
        return expanded
    def _normalize_calls_in_stmts(self, statements: List[Statement]) -> List[Statement]:
        self._ensure_specializer_state()
        if not statements:
            return []
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs.setdefault(stmt.name, stmt)
        return [self._normalize_calls_in_node(s) for s in statements]
    def _normalize_calls_in_node(self, node: Any) -> Any:
        self._ensure_specializer_state()
        return _CallNormalizerTransformer(self).visit(node)
    def _bind_call_arguments(self, call: FunctionCall, func_def: FunctionDefStatement) -> FunctionCall:
        self._ensure_specializer_state()
        expanded_args = self._expand_call_args_list(call.args, self.known_collections, allow_kwargs=True)
        pos_args: List[Any] = []
        kw_args: Dict[str, Any] = {}
        for a in expanded_args:
            if isinstance(a, KeywordArgument):
                if a.name in kw_args:
                    raise TypeError(f"{func_def.name}() got multiple values for keyword argument '{a.name}'")
                kw_args[a.name] = a.value
            else:
                if kw_args:
                    raise SyntaxError("Positional argument follows keyword argument")
                pos_args.append(a)
        params = list(func_def.params or [])
        pos_only_set = set(func_def.pos_only or [])
        kw_only_set = set(func_def.kw_only or [])
        defaults = func_def.defaults or {}
        has_vararg = getattr(func_def, 'vararg', None) is not None
        has_kwarg = getattr(func_def, 'kwarg', None) is not None
        if has_vararg or has_kwarg:
            fixed_pos_params = [p for p in params if p not in kw_only_set]
            kw_only_params = [p for p in params if p in kw_only_set]
            if not has_kwarg:
                for k in kw_args:
                    if k in pos_only_set:
                        raise TypeError(f"{func_def.name}() got some positional-only arguments passed as keyword arguments: '{k}'")
                    if k not in params:
                        raise TypeError(f"{func_def.name}() got an unexpected keyword argument '{k}'")
            if not has_vararg and len(pos_args) > len(fixed_pos_params):
                raise TypeError(f"{func_def.name}() takes {len(fixed_pos_params)} positional arguments but {len(pos_args)} were given")
            bound_fixed: List[Any] = []
            for i, p_name in enumerate(fixed_pos_params):
                if i < len(pos_args):
                    if p_name in kw_args and p_name not in pos_only_set:
                        raise TypeError(f"{func_def.name}() got multiple values for argument '{p_name}'")
                    bound_fixed.append(pos_args[i])
                elif p_name in kw_args and p_name not in pos_only_set:
                    bound_fixed.append(kw_args.pop(p_name))
                elif p_name in defaults:
                    bound_fixed.append(copy.deepcopy(defaults[p_name]))
                else:
                    raise TypeError(f"{func_def.name}() missing required argument: '{p_name}'")
            vararg_items = pos_args[len(fixed_pos_params):] if has_vararg else []
            bound_kw_only: List[Any] = []
            for p_name in kw_only_params:
                if p_name in kw_args:
                    bound_kw_only.append(kw_args.pop(p_name))
                elif p_name in defaults:
                    bound_kw_only.append(copy.deepcopy(defaults[p_name]))
                else:
                    raise TypeError(f"{func_def.name}() missing required keyword-only argument: '{p_name}'")
            extra_kw_keys = list(kw_args.keys()) if has_kwarg else []
            extra_kw_vals = [kw_args[k] for k in extra_kw_keys]
            va_cols: List[Any] = []
            for va_it in vararg_items:
                if isinstance(va_it, (TupleLiteral, ArrayLiteral, DictLiteral, SetLiteral)):
                    va_cols.append(va_it)
                elif isinstance(va_it, Variable) and va_it.name in self.known_collections:
                    va_cols.append(self.known_collections[va_it.name])
                else:
                    va_cols.append(None)
            spec_func = self._get_or_create_vararg_specialization(
                func_def, len(vararg_items), extra_kw_keys if has_kwarg else None, va_cols=va_cols
            )
            new_call_args = [0 if va_cols[idx] is not None else item for idx, item in enumerate(vararg_items)]
            new_call_args = bound_fixed + new_call_args + bound_kw_only + extra_kw_vals
            return FunctionCall(module=None, function=spec_func.name, args=new_call_args)
        for k in kw_args:
            if k in pos_only_set:
                raise TypeError(f"{func_def.name}() got some positional-only arguments passed as keyword arguments: '{k}'")
            if k not in params:
                raise TypeError(f"{func_def.name}() got an unexpected keyword argument '{k}'")
        max_positional = len(params) - len(kw_only_set)
        if len(pos_args) > max_positional:
            raise TypeError(f"{func_def.name}() takes {max_positional} positional arguments but {len(pos_args)} were given")
        bound: List[Any] = []
        for i, p_name in enumerate(params):
            if i < len(pos_args):
                if p_name in kw_args:
                    raise TypeError(f"{func_def.name}() got multiple values for argument '{p_name}'")
                bound.append(pos_args[i])
            elif p_name in kw_args:
                bound.append(kw_args[p_name])
            elif p_name in defaults:
                bound.append(copy.deepcopy(defaults[p_name]))
            else:
                if p_name in kw_only_set:
                    raise TypeError(f"{func_def.name}() missing required keyword-only argument: '{p_name}'")
                raise TypeError(f"{func_def.name}() missing required argument: '{p_name}'")
        call.args = bound
        call.arguments = bound
        return call
    def _get_or_create_vararg_specialization(
        self,
        func_def: FunctionDefStatement,
        vararg_len: int,
        kwarg_keys: Optional[List[str]] = None,
        va_cols: Optional[List[Any]] = None,
    ) -> FunctionDefStatement:
        self._ensure_specializer_state()
        has_kwarg = getattr(func_def, 'kwarg', None) is not None or kwarg_keys is not None
        kw_keys_list = list(kwarg_keys or [])
        va_col_sig = tuple(type(c).__name__ if c is not None else 'scalar' for c in (va_cols or []))
        key = ((func_def.name, vararg_len, tuple(kw_keys_list), va_col_sig) if has_kwarg else (func_def.name, vararg_len, va_col_sig))
        if key in self.vararg_specializations:
            return self.vararg_specializations[key]
        col_suffix = ("_c_" + "_".join(va_col_sig)) if any(c is not None for c in (va_cols or [])) else ""
        if has_kwarg:
            kw_suffix = "_".join(kw_keys_list) if kw_keys_list else "0"
            spec_name = f"{func_def.name}__vararg_{vararg_len}_kw_{kw_suffix}{col_suffix}"
        else:
            spec_name = f"{func_def.name}__vararg_{vararg_len}{col_suffix}"
        kw_only_set = set(func_def.kw_only or [])
        fixed_pos_params = [p for p in (func_def.params or []) if p not in kw_only_set]
        kw_only_params = [p for p in (func_def.params or []) if p in kw_only_set]
        va_params = [f"__va_{i}" for i in range(vararg_len)]
        kw_params = [f"__kw_{k}" for k in kw_keys_list]
        all_params = fixed_pos_params + va_params + kw_only_params + kw_params
        vararg_name = getattr(func_def, 'vararg', None)
        kwarg_name = getattr(func_def, 'kwarg', None)
        spec_body = self._unroll_vararg_in_stmts(
            copy.deepcopy(func_def.body),
            vararg_name=vararg_name,
            va_params=va_params,
            kwarg_name=kwarg_name,
            kw_keys=kw_keys_list,
            kw_params=kw_params,
        )
        spec_cols = copy.deepcopy(self.known_collections)
        if va_cols:
            for idx, col_node in enumerate(va_cols):
                if col_node is not None and idx < len(va_params):
                    vp_name = va_params[idx]
                    spec_body.insert(0, AssignmentStatement(variable=Variable(vp_name), value=copy.deepcopy(col_node)))
                    spec_cols[vp_name] = copy.deepcopy(col_node)
        if vararg_name and any(self._stmt_mentions_var(s, vararg_name) for s in spec_body):
            va_tuple = TupleLiteral(elements=[Variable(p) for p in va_params])
            spec_body.insert(0, AssignmentStatement(variable=Variable(vararg_name), value=va_tuple))
            spec_cols[vararg_name] = va_tuple
        if kwarg_name and any(self._stmt_mentions_var(s, kwarg_name) for s in spec_body):
            kw_dict = DictLiteral(keys=list(kw_keys_list), values=[Variable(kp) for kp in kw_params])
            spec_body.insert(0, AssignmentStatement(variable=Variable(kwarg_name), value=kw_dict))
            spec_cols[kwarg_name] = kw_dict
        spec_body = self._desugar_collections_in_stmts(spec_body, spec_cols)
        spec_body = self._normalize_calls_in_node(spec_body)
        spec_fn = FunctionDefStatement(name=spec_name, params=all_params, body=spec_body, return_type=func_def.return_type)
        self.vararg_specializations[key] = spec_fn
        return spec_fn
    def _rewrite_vararg_kwarg_expr(
        self,
        node: Any,
        vararg_name: Optional[str],
        va_params: List[str],
        kwarg_name: Optional[str] = None,
        kw_map: Optional[Dict[str, str]] = None,
    ) -> Any:
        kw_map_dict = kw_map or {}
        return _VarargKwargTransformer(
            owner=self,
            vararg_name=vararg_name,
            va_params=va_params,
            kwarg_name=kwarg_name,
            kw_keys=list(kw_map_dict.keys()),
            kw_params=list(kw_map_dict.values()),
        ).visit(node)
    def _replace_dict_var_lookup_in_node(self, node: Any, dict_name: str, key_var_name: str, replacement_var: Variable) -> Any:
        return _DictVarLookupReplacer(dict_name, key_var_name, replacement_var).visit(node)
    def _unroll_vararg_in_stmts(
        self,
        stmts: Optional[List[Statement]],
        vararg_name: Optional[str],
        va_params: List[str],
        kwarg_name: Optional[str] = None,
        kw_keys: Optional[List[str]] = None,
        kw_params: Optional[List[str]] = None,
    ) -> List[Statement]:
        if not stmts:
            return []
        return _VarargKwargTransformer(
            owner=self,
            vararg_name=vararg_name,
            va_params=va_params,
            kwarg_name=kwarg_name,
            kw_keys=list(kw_keys or []),
            kw_params=list(kw_params or []),
        )._transform_statements(stmts)
    def _rewrite_vararg_kwarg_body(
        self,
        stmts: Optional[List[Statement]],
        vararg_name: Optional[str],
        va_params: List[str],
        kwarg_name: Optional[str] = None,
        kw_keys: Optional[List[str]] = None,
        kw_params: Optional[List[str]] = None,
    ) -> List[Statement]:
        return self._unroll_vararg_in_stmts(
            stmts, vararg_name=vararg_name, va_params=va_params,
            kwarg_name=kwarg_name, kw_keys=kw_keys, kw_params=kw_params,
        )

__all__ = ["CallSpecializerMixin"]
