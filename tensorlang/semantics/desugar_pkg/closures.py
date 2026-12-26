# tensorlang/semantics/desugar_pkg/closures.py
"""
Closure, nested function, lexical scope, and lambda lifting pass for AST desugaring.

Provides:
- `_contains_nested_or_lambda`: Compact reflective predicate using `any_node`.
- `_VarAndLambdaRewriter`: Reflective `ASTTransformer` subclass for variable renaming
  and lambda lifting.
- `ClosureLifterMixin`: Mixin class providing closure/lambda lifting and lexical scope
  isolation (`__closure_<fn>_<var>`, `__local_<fn>_<var>`, `__nested_<fn>_<inner>`,
  `__lambda_<n>`) with 100% behavioral parity with `FunctionDesugaringPass`.
- `ClosureLifterPass`: Standalone pass wrapper around `ClosureLifterMixin`.
"""

import copy
from typing import Any, Dict, List, Optional, Set, Tuple

from tensorlang.ast import (
    Program, Statement, PrintStatement, AssignmentStatement,
    IfStatement, IfElifStatement, WhileStatement, ForStatement,
    FunctionDefStatement, ReturnStatement, ClassDefStatement,
    GlobalStatement, NonlocalStatement, ImportStatement,
    Variable, FunctionCall, StarredArg,
    LambdaExpr, ArrayAccess, ArrayAssignment,
    MethodCallExpr, TupleLiteral, ArrayLiteral, DictLiteral,
    SetLiteral, SliceExpr, ListComp, DictComp,
    UnpackAssignment, DelStatement,
    AttributeAccess, AttributeAssignment,
    ExceptClause, TryStatement, RaiseStatement,
)
from tensorlang.ast.base import ASTNode
from tensorlang.ast.visitor import ASTTransformer, ASTVisitor, any_node


def _contains_nested_or_lambda(stmts: Any) -> bool:
    """Return True if `stmts` (or AST node) contains any `FunctionDefStatement` or `LambdaExpr`."""
    return False if stmts is None else any_node(stmts, lambda n: isinstance(n, (FunctionDefStatement, LambdaExpr)))


class _VarAndLambdaRewriter(ASTTransformer):
    """
    Compact `ASTTransformer` that renames lexical variables, rebinds function call
    targets, and lifts `LambdaExpr` nodes into top-level `FunctionDefStatement`s.

    Structural recursion over `IfStatement`, `IfElifStatement`, `WhileStatement`,
    `TryStatement`, `TernaryExpr`, `FString`, `DictLiteral`, `ArrayLiteral`,
    `TupleLiteral`, `SetLiteral`, `Expression`, `Condition`, `LogicalCondition`,
    `StringConcat`, `KeywordArgument`, `StarredArg`, `DoubleStarredArg`,
    `UnpackAssignment`, `DelStatement`, `ObjectInstantiation`, `RaiseStatement`,
    and `PrintStatement` is handled automatically by `ASTTransformer.generic_visit`.
    """

    def __init__(
        self,
        owner: "ClosureLifterMixin",
        rename_map: Dict[str, str],
        func_alias_map: Optional[Dict[str, str]] = None,
        current_func: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.owner = owner
        self.var_rename: Dict[str, str] = rename_map
        self.func_rename: Dict[str, str] = func_alias_map if func_alias_map is not None else {}
        self.current_func: Optional[str] = current_func

    def visit(self, node: Any) -> Any:
        if node is None:
            return None
        if isinstance(node, list):
            return self._transform_statements(node)
        return super().visit(node)

    def visit_GlobalStatement(self, node: GlobalStatement) -> None:
        return None

    def visit_NonlocalStatement(self, node: NonlocalStatement) -> None:
        return None

    def visit_Variable(self, node: Variable) -> Variable:
        return Variable(self.var_rename[node.name]) if node.name in self.var_rename else node

    def visit_AssignmentStatement(self, node: AssignmentStatement) -> AssignmentStatement:
        orig_var_name = node.variable.name if isinstance(node.variable, Variable) else None
        if isinstance(node.variable, Variable) and node.variable.name in self.var_rename:
            node.variable = Variable(self.var_rename[node.variable.name])
        elif isinstance(node.variable, ASTNode):
            node.variable = self.visit(node.variable)

        rhs_func_rename = self.func_rename
        if orig_var_name and isinstance(node.value, LambdaExpr):
            next_lmb_name = f"__lambda_{self.owner.lambda_counter + 1}"
            rhs_func_rename = {**self.func_rename, orig_var_name: next_lmb_name}
            if isinstance(node.variable, Variable):
                rhs_func_rename[node.variable.name] = next_lmb_name

        if rhs_func_rename is not self.func_rename:
            node.value = self.owner._rewrite_vars_and_lambdas(
                node.value, self.var_rename, rhs_func_rename, current_func=self.current_func
            )
        else:
            node.value = self.visit(node.value)

        if isinstance(node.variable, Variable):
            var_name = node.variable.name
            if isinstance(node.value, (ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral)):
                self.owner.known_collections[var_name] = copy.deepcopy(node.value)
            if isinstance(node.value, Variable):
                rhs_name = node.value.name
                if (
                    rhs_name in self.owner.top_level_funcs
                    or rhs_name in self.func_rename.values()
                    or rhs_name.startswith(("__nested_", "__lambda_"))
                ):
                    self.owner.func_var_aliases[var_name] = rhs_name
                    if orig_var_name:
                        self.owner.func_var_aliases[orig_var_name] = rhs_name
                elif rhs_name in self.owner.func_var_aliases:
                    target_fn = self.owner.func_var_aliases[rhs_name]
                    self.owner.func_var_aliases[var_name] = target_fn
                    if orig_var_name:
                        self.owner.func_var_aliases[orig_var_name] = target_fn
            elif isinstance(node.value, FunctionCall) and node.value.module is None:
                fn_target = self.owner.func_var_aliases.get(node.value.function, node.value.function)
                if fn_target in self.owner.func_return_aliases:
                    ret_fn = self.owner.func_return_aliases[fn_target]
                    self.owner.func_var_aliases[var_name] = ret_fn
                    if orig_var_name:
                        self.owner.func_var_aliases[orig_var_name] = ret_fn
        return node

    def visit_ForStatement(self, node: ForStatement) -> ForStatement:
        if isinstance(node.variable, Variable) and node.variable.name in self.var_rename:
            node.variable = Variable(self.var_rename[node.variable.name])
        elif isinstance(node.variable, (list, TupleLiteral, ArrayLiteral)):
            node.variable = self.visit(node.variable)
        node.start = self.visit(node.start)
        node.end = self.visit(node.end)
        node.step = self.visit(node.step)
        node.iterable = self.visit(node.iterable)
        node.body = self.visit(node.body)
        node.else_body = self.visit(node.else_body)
        return node

    def visit_ArrayAccess(self, node: ArrayAccess) -> ArrayAccess:
        if isinstance(node.array, str) and node.array in self.var_rename:
            node.array = self.var_rename[node.array]
        elif not isinstance(node.array, str):
            node.array = self.visit(node.array)
        node.index = self.visit(node.index)
        return node

    def visit_ArrayAssignment(self, node: ArrayAssignment) -> ArrayAssignment:
        if isinstance(node.target, str) and node.target in self.var_rename:
            node.target = self.var_rename[node.target]
        else:
            node.target = self.visit(node.target)
        node.value = self.visit(node.value)
        return node

    def visit_AttributeAccess(self, node: AttributeAccess) -> AttributeAccess:
        if isinstance(node.object, str) and node.object in self.var_rename:
            node.object = self.var_rename[node.object]
        else:
            node.object = self.visit(node.object)
        return node

    def visit_AttributeAssignment(self, node: AttributeAssignment) -> AttributeAssignment:
        if isinstance(node.target, str) and node.target in self.var_rename:
            node.target = self.var_rename[node.target]
        else:
            node.target = self.visit(node.target)
        node.value = self.visit(node.value)
        return node

    def visit_MethodCallExpr(self, node: MethodCallExpr) -> MethodCallExpr:
        if isinstance(node.object, str) and node.object in self.var_rename:
            node.object = self.var_rename[node.object]
        else:
            node.object = self.visit(node.object)
        node.args = [self.visit(a) for a in node.args]
        return node

    def visit_FunctionCall(self, node: FunctionCall) -> FunctionCall:
        if node.module is None:
            if node.function in self.func_rename:
                node.function = self.func_rename[node.function]
            elif node.function in self.var_rename:
                node.function = self.var_rename[node.function]
        new_args = [self.visit(a) for a in node.args]
        node.args = new_args
        node.arguments = new_args
        return node

    def visit_ReturnStatement(self, node: ReturnStatement) -> ReturnStatement:
        node.value = self.visit(node.value)
        if self.current_func and isinstance(node.value, Variable):
            ret_name = self.owner.func_var_aliases.get(node.value.name, node.value.name)
            if (
                ret_name in self.func_rename.values()
                or ret_name in self.owner.top_level_funcs
                or ret_name.startswith(("__nested_", "__lambda_"))
            ):
                self.owner.func_return_aliases[self.current_func] = ret_name
        return node

    def visit_LambdaExpr(self, node: LambdaExpr) -> Variable:
        self.owner.lambda_counter += 1
        lambda_name = f"__lambda_{self.owner.lambda_counter}"
        inner_var_rename = {k: v for k, v in self.var_rename.items() if k not in node.params}
        body_expr = self.owner._rewrite_vars_and_lambdas(
            node.body, inner_var_rename, self.func_rename, current_func=lambda_name
        )
        lifted_body: List[Statement] = (
            [body_expr] if isinstance(body_expr, PrintStatement) else [ReturnStatement(value=body_expr)]
        )
        if hasattr(self.owner, "_desugar_collections_in_stmts"):
            lifted_body = self.owner._desugar_collections_in_stmts(
                lifted_body, copy.deepcopy(getattr(self.owner, "known_collections", {}))
            )
        raw_defaults = copy.deepcopy(getattr(node, "defaults", {}) or {})
        rewritten_defaults = {
            k: self.owner._rewrite_vars_and_lambdas(v, self.var_rename, self.func_rename)
            for k, v in raw_defaults.items()
        }
        lifted_fn = FunctionDefStatement(
            name=lambda_name,
            params=list(node.params),
            body=lifted_body,
            defaults=rewritten_defaults,
            pos_only=list(getattr(node, "pos_only", []) or []),
            kw_only=list(getattr(node, "kw_only", []) or []),
            vararg=getattr(node, "vararg", None),
            kwarg=getattr(node, "kwarg", None),
        )
        self.owner.lifted_functions.append(lifted_fn)
        self.owner.top_level_funcs[lambda_name] = lifted_fn
        closure_env = {k: v for k, v in inner_var_rename.items() if v.startswith("__closure_")}
        if closure_env:
            self.owner.closure_bindings[lambda_name] = dict(closure_env)
        return Variable(lambda_name)

    def visit_SliceExpr(self, node: SliceExpr) -> SliceExpr:
        if isinstance(node.object, str) and node.object in self.var_rename:
            node.object = self.var_rename[node.object]
        return super().visit_SliceExpr(node)

    def visit_ExceptClause(self, node: ExceptClause) -> ExceptClause:
        if node.target and node.target in self.var_rename:
            node.target = self.var_rename[node.target]
        return super().visit_ExceptClause(node)

    def _rewrite_comp_clauses(self, clauses: List[Any]) -> Dict[str, str]:
        comp_rename = dict(self.var_rename)
        for cl in (clauses or []):
            cl.iterable = self.owner._rewrite_vars_and_lambdas(cl.iterable, comp_rename, self.func_rename)
            for tn in self.owner._extract_target_var_names(cl.target):
                comp_rename.pop(tn, None)
            cl.conditions = [
                self.owner._rewrite_vars_and_lambdas(c, comp_rename, self.func_rename)
                for c in (cl.conditions or [])
            ]
        return comp_rename

    def visit_ListComp(self, node: ListComp) -> ListComp:
        comp_rename = self._rewrite_comp_clauses(node.clauses)
        node.element = self.owner._rewrite_vars_and_lambdas(node.element, comp_rename, self.func_rename)
        return node

    def visit_DictComp(self, node: DictComp) -> DictComp:
        comp_rename = self._rewrite_comp_clauses(node.clauses)
        node.key = self.owner._rewrite_vars_and_lambdas(node.key, comp_rename, self.func_rename)
        node.value = self.owner._rewrite_vars_and_lambdas(node.value, comp_rename, self.func_rename)
        return node


class _ExprVarValidator(ASTVisitor):
    """Reflective visitor that validates variable references within expressions."""

    def __init__(
        self, owner: "ClosureLifterMixin", defined_so_far: Set[str],
        outer_visible: Set[str], local_shadowed: Set[str],
        stmt: Optional[Statement], scope_name: str,
    ) -> None:
        super().__init__()
        self.owner = owner
        self.defined_so_far = defined_so_far
        self.outer_visible = outer_visible
        self.local_shadowed = local_shadowed
        self.stmt = stmt
        self.scope_name = scope_name

    def _check_name(self, v: str, check_shadow: bool = True) -> None:
        if v.startswith(self.owner.TEMP_VAR_PREFIXES) or v in self.owner.BUILTIN_SYMBOLS:
            return
        if v in self.defined_so_far or v in self.outer_visible:
            return
        if check_shadow and v in self.local_shadowed and v in getattr(self.owner, "global_defined_symbols", set()):
            err = NameError(f"cannot access local variable '{v}' where it is not associated with a value")
        else:
            err = NameError(f"name '{v}' is not defined")
        err.line_num = getattr(self.stmt, "line_num", 0) if self.stmt else 0
        err.source_line = getattr(self.stmt, "source_line", "") if self.stmt else ""
        err.scope_name = self.scope_name
        raise err

    def visit(self, node: Any) -> Any:
        if node is None or isinstance(node, (int, float, str, bool)):
            return None
        if isinstance(node, list):
            for item in node:
                self.visit(item)
            return None
        return super().visit(node)

    def visit_Variable(self, node: Variable) -> None:
        self._check_name(node.name, check_shadow=True)

    def visit_ArrayAccess(self, node: ArrayAccess) -> None:
        self._check_name(node.array, check_shadow=False) if isinstance(node.array, str) else self.visit(node.array)
        self.visit(node.index)

    def visit_SliceExpr(self, node: SliceExpr) -> None:
        self._check_name(node.object, check_shadow=False) if isinstance(node.object, str) else self.visit(node.object)
        self.visit(node.start)
        self.visit(node.stop)
        self.visit(node.step)

    def _validate_comp_clauses(self, clauses: List[Any]) -> Set[str]:
        comp_def = set(self.defined_so_far)
        for cl in (clauses or []):
            self.owner._validate_expr_vars(cl.iterable, comp_def, self.outer_visible, self.local_shadowed, self.stmt, self.scope_name)
            comp_def |= self.owner._extract_target_var_names(cl.target)
            for cond in (cl.conditions or []):
                self.owner._validate_expr_vars(cond, comp_def, self.outer_visible, self.local_shadowed, self.stmt, self.scope_name)
        return comp_def

    def visit_ListComp(self, node: ListComp) -> None:
        comp_def = self._validate_comp_clauses(node.clauses)
        self.owner._validate_expr_vars(node.element, comp_def, self.outer_visible, self.local_shadowed, self.stmt, self.scope_name)

    def visit_DictComp(self, node: DictComp) -> None:
        comp_def = self._validate_comp_clauses(node.clauses)
        self.owner._validate_expr_vars(node.key, comp_def, self.outer_visible, self.local_shadowed, self.stmt, self.scope_name)
        self.owner._validate_expr_vars(node.value, comp_def, self.outer_visible, self.local_shadowed, self.stmt, self.scope_name)

    def visit_LambdaExpr(self, node: LambdaExpr) -> None:
        for dv in (getattr(node, "defaults", None) or {}).values():
            self.visit(dv)
        lam_defined = set(self.defined_so_far) | set(node.params or [])
        if isinstance(self.stmt, AssignmentStatement) and isinstance(self.stmt.variable, Variable):
            lam_defined.add(self.stmt.variable.name)
        elif isinstance(self.stmt, UnpackAssignment):
            lam_defined |= self.owner._extract_target_var_names(self.stmt.targets)
        if isinstance(node.body, Statement):
            self.owner._validate_scope_statements([node.body], lam_defined, self.outer_visible, set(), self.scope_name)
        else:
            self.owner._validate_expr_vars(node.body, lam_defined, self.outer_visible, set(), self.stmt, self.scope_name)


class ClosureLifterMixin:
    """
    Mixin implementing nested function lifting, lexical closure variable binding
    (`__closure_<fn>_<var>`), local variable shadowing isolation (`__local_<fn>_<var>`),
    lambda lifting (`__lambda_<n>`), and function alias tracking.
    """

    BUILTIN_SYMBOLS: Set[str] = {
        'True', 'False', 'None', 'self', 'isinstance', 'super', 'object', 'property', 'staticmethod', 'abstractmethod', 'ABC', 'abc',
        '__name__', '__main__', 'NotImplemented',
        'BaseException', 'Exception', 'ArithmeticError', 'ZeroDivisionError', 'OverflowError', 'FloatingPointError',
        'LookupError', 'IndexError', 'KeyError', 'ValueError', 'TypeError', 'NameError', 'AttributeError', 'RuntimeError', 'OSError', 'FileNotFoundError',
        'print', 'len', 'range', 'int', 'float', 'str', 'bool', 'chr', 'ord', 'round', 'type', 'id', 'repr', 'hash',
        'list', 'tuple', 'dict', 'set', 'frozenset', 'sorted', 'reversed', 'zip', 'enumerate',
        'all', 'any', 'filter', 'map', 'slice', 'copy', 'deepcopy',
        'input', 'input_num', 'abs', 'min', 'max', 'sum', 'pow', 'divmod', 'hex', 'bin', 'oct', '__format_bin__', '__format_spec__', '__format_hex_addr__',
        'getch', 'check_key', 'pop_char', 'cpu_idle', 'ctrl_pressed', 'ustr',
        'button_frame', 'fill_rect', 'rect', 'circle', 'grid', 'update_mouse',
        'syscall', 'syscall0', 'syscall1', 'syscall2', 'syscall3',
        'inb', 'outb', 'inw', 'outw', 'asm', 'peek', 'poke', 'peek16', 'poke16', 'peek32', 'poke32',
        'malloc', 'free', 'realloc', 'memcpy', 'memset', 'memcmp',
        'vga', 'color', 'keyb', 'mouse', 'net', 'cpu', 'os', 'time', 'random', 'math', 're', 'gui', 'tcss', 'keyboard',
        'mem', 'irq', 'bios', 'boot', 'serial', 'cmos', 'speaker', 'pci', 'pic', 'pit', 'sync', 'alloc', 'vram',
        'string', 'secrets', 'locale', 'decimal', 'Decimal',
        'ROUND_HALF_UP', 'ROUND_HALF_EVEN', 'ROUND_HALF_DOWN', 'ROUND_CEILING', 'ROUND_FLOOR', 'ROUND_DOWN', 'ROUND_UP', 'ROUND_05UP',
        'dataclasses', 'dataclass', 'timeit', 'sched', 'py_compile',
        'LC_ALL', 'LC_NUMERIC', 'LC_MONETARY', 'LC_TIME', 'LC_COLLATE', 'LC_CTYPE',
        'pi', 'e', 'inf', 'nan',
        'ascii_letters', 'ascii_lowercase', 'ascii_uppercase', 'digits', 'punctuation',
        'BLACK', 'BLUE', 'GREEN', 'CYAN', 'RED', 'MAGENTA', 'BROWN', 'LIGHT_GRAY',
        'DARK_GRAY', 'LIGHT_BLUE', 'LIGHT_GREEN', 'LIGHT_CYAN', 'LIGHT_RED', 'LIGHT_MAGENTA', 'YELLOW', 'WHITE', 'RESET',
        'ENTER', 'ESC', 'SPACE', 'BACKSPACE', 'TAB', 'CTRL_BACKSPACE',
        'UP', 'DOWN', 'LEFT', 'RIGHT', 'CTRL_LEFT', 'CTRL_RIGHT',
        'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'F7', 'F8', 'F9', 'F10',
        'HOME', 'END', 'PAGE_UP', 'PAGE_DOWN', 'DELETE', 'DEL', 'INSERT',
        'CTRL_S', 'CTRL_R', 'CTRL_Q', 'W', 'A', 'S', 'D', 'Q', 'E', 'C',
    }

    TEMP_VAR_PREFIXES: Tuple[str, ...] = (
        '__', '_comp_', '_dcomp_', '_cvar_', '_tern_', '_unpack_', '_up_tmp_',
        '__user_fn_', '_dc_cmp', '_ret_cond',
        '_ign_', '_zi_', '_ei_', '_zip_len_', '_for_item_', '_lit_', '_dlit_',
        '_dzip_', '_k_', '_dict_iter_', '_zseq_', '_eseq_', '_col_', '_inl_',
        '_fitem_', '_mitem_', '_arr_lit_', '_zip_res_', '_enum_res_', '_ret_cond_', '_shuf_',
        '_rseq_', '_tok_pool_', '_tstart_', '_tend_', '_tdiff_', '_tlim_', '_tidx_', '_tsink_',
        '_st_tmp_', '_iter_obj_',
    )

    def _ensure_closure_state(self) -> None:
        if getattr(self, "lambda_counter", None) is None:
            self.lambda_counter: int = 0
        if getattr(self, "lifted_functions", None) is None:
            self.lifted_functions: List[FunctionDefStatement] = []
        if getattr(self, "top_level_funcs", None) is None:
            self.top_level_funcs: Dict[str, FunctionDefStatement] = {}
        if getattr(self, "func_return_aliases", None) is None:
            self.func_return_aliases: Dict[str, str] = {}
        if getattr(self, "func_var_aliases", None) is None:
            self.func_var_aliases: Dict[str, str] = {}
        if getattr(self, "closure_bindings", None) is None:
            self.closure_bindings: Dict[str, Dict[str, str]] = {}
        if getattr(self, "known_collections", None) is None:
            self.known_collections: Dict[str, Any] = {}
        if getattr(self, "has_os_imports", None) is None:
            self.has_os_imports: bool = False
        if getattr(self, "top_level_assigned", None) is None:
            self.top_level_assigned: Set[str] = set()

    def _contains_nested_or_lambda(self, node: Any) -> bool:
        return _contains_nested_or_lambda(node)

    def _desugar_lambdas_in_node(self, node: Any, enclosing_env: Optional[Dict[str, str]] = None) -> Any:
        return self._rewrite_vars_and_lambdas(node, enclosing_env or {}, {})

    def _rewrite_vars_and_lambdas(
        self, node: Any, var_rename: Dict[str, str],
        func_rename: Optional[Dict[str, str]] = None, current_func: Optional[str] = None,
    ) -> Any:
        self._ensure_closure_state()
        if node is None:
            return None
        return _VarAndLambdaRewriter(self, var_rename, func_rename, current_func).visit(node)

    def _process_if_elif(
        self, stmt: IfElifStatement,
        enclosing_env: Optional[Dict[str, str]] = None, func_rename: Optional[Dict[str, str]] = None,
    ) -> IfElifStatement:
        self._ensure_closure_state()
        return self._rewrite_vars_and_lambdas(copy.deepcopy(stmt), enclosing_env or {}, func_rename or {})

    def _process_statement(self, stmt: Statement, enclosing_env: Optional[Dict[str, str]] = None) -> Any:
        self._ensure_closure_state()
        env = enclosing_env if enclosing_env is not None else {}
        if isinstance(stmt, FunctionDefStatement):
            return self._process_function_def(stmt, enclosing_env=env)
        if isinstance(stmt, ClassDefStatement):
            cls_copy = copy.deepcopy(stmt)
            cls_copy.methods = [self._process_function_def(m, enclosing_env=env) for m in cls_copy.methods]
            return cls_copy
        if isinstance(stmt, IfElifStatement):
            return self._process_if_elif(stmt, enclosing_env=env)
        return self._desugar_lambdas_in_node(stmt, enclosing_env=env)

    def _process_function_def(
        self, func_stmt: FunctionDefStatement, enclosing_env: Optional[Dict[str, str]] = None,
    ) -> FunctionDefStatement:
        self._ensure_closure_state()
        enclosing_env = enclosing_env if enclosing_env is not None else {}
        func_stmt = copy.deepcopy(func_stmt)
        globals_decl, nonlocals_decl = self._collect_declarations_in_func(func_stmt.body)
        local_assigned = self._collect_assigned_vars_shallow(func_stmt.body)

        if not self.has_os_imports:
            for nl in nonlocals_decl:
                if nl not in enclosing_env:
                    err = SyntaxError(f"no binding for nonlocal '{nl}' found")
                    err.line_num = getattr(func_stmt, "line_num", 0)
                    err.source_line = getattr(func_stmt, "source_line", "")
                    err.scope_name = func_stmt.name
                    raise err
            if getattr(self, "global_defined_symbols", None):
                func_params = (
                    set(func_stmt.params)
                    | set(getattr(func_stmt, "pos_only", []) or [])
                    | set(getattr(func_stmt, "kw_only", []) or [])
                )
                if getattr(func_stmt, "vararg", None):
                    func_params.add(func_stmt.vararg)
                if getattr(func_stmt, "kwarg", None):
                    func_params.add(func_stmt.kwarg)
                nested_defs = {s.name for s in func_stmt.body if isinstance(s, FunctionDefStatement)}
                strict_locals = local_assigned - globals_decl - nonlocals_decl - func_params
                outer_visible = (
                    getattr(self, "global_defined_symbols", set()) | set(enclosing_env.keys()) | globals_decl
                ) - strict_locals
                self._validate_scope_statements(
                    func_stmt.body,
                    defined_so_far=func_params | nested_defs,
                    outer_visible=outer_visible,
                    local_shadowed=strict_locals,
                    scope_name=func_stmt.name,
                )

        has_nested = self._contains_nested_or_lambda(func_stmt.body)
        rename_map: Dict[str, str] = dict(enclosing_env)
        param_capture_inits: List[Statement] = []

        raw_param_types = getattr(func_stmt, "param_types", None) or {}
        for p in func_stmt.params:
            if has_nested:
                shared_p = f"__closure_{func_stmt.name}_{p}"
                rename_map[p] = shared_p
                capture_assign = AssignmentStatement(variable=Variable(shared_p), value=Variable(p))
                if isinstance(raw_param_types, dict) and p in raw_param_types:
                    capture_assign.type_annotation = raw_param_types[p]
                param_capture_inits.append(capture_assign)
            else:
                rename_map.pop(p, None)

        for v in local_assigned:
            if (
                v in func_stmt.params
                or v == getattr(func_stmt, "vararg", None)
                or v == getattr(func_stmt, "kwarg", None)
                or v.startswith(("__clsattr_", "__local_", "__closure_"))
                or v in globals_decl
            ):
                rename_map.pop(v, None)
                continue
            if v in nonlocals_decl:
                continue
            if has_nested:
                rename_map[v] = f"__closure_{func_stmt.name}_{v}"
            elif not self.has_os_imports and not self._is_read_before_write(v, func_stmt.body):
                rename_map[v] = f"__local_{func_stmt.name}_{v}"
            else:
                rename_map.pop(v, None)

        closure_vars = {k: v for k, v in rename_map.items() if v.startswith("__closure_")}
        if closure_vars:
            self.closure_bindings[func_stmt.name] = dict(closure_vars)

        nested_func_rename: Dict[str, str] = {}
        new_body: List[Statement] = []

        for s in func_stmt.body:
            if isinstance(s, (GlobalStatement, NonlocalStatement)):
                continue
            if isinstance(s, FunctionDefStatement):
                orig_nested_name = s.name
                lifted_name = f"__nested_{func_stmt.name}_{orig_nested_name}"
                nested_func_rename[orig_nested_name] = lifted_name
                s_copy = copy.deepcopy(s)
                s_copy.name = lifted_name
                lifted_fn = self._process_function_def(s_copy, enclosing_env=rename_map)
                self.lifted_functions.append(lifted_fn)
                self.top_level_funcs[lifted_name] = lifted_fn
                if closure_vars:
                    self.closure_bindings.setdefault(lifted_name, {}).update(closure_vars)
                continue
            new_body.append(s)

        full_rename = {**rename_map, **nested_func_rename}
        rewritten_body = [
            self._rewrite_vars_and_lambdas(s, full_rename, nested_func_rename, current_func=func_stmt.name)
            for s in new_body
        ]
        func_stmt.body = param_capture_inits + rewritten_body
        self.top_level_funcs[func_stmt.name] = func_stmt
        return func_stmt

    def _extract_target_var_names(self, target: Any) -> Set[str]:
        if target is None:
            return set()
        if isinstance(target, Variable):
            return {target.name}
        if isinstance(target, str):
            return {target}
        if isinstance(target, StarredArg):
            return self._extract_target_var_names(target.value)
        if isinstance(target, (TupleLiteral, ArrayLiteral)):
            return {n for e in target.elements for n in self._extract_target_var_names(e)}
        if isinstance(target, list):
            return {n for e in target for n in self._extract_target_var_names(e)}
        return set()

    def _collect_assigned_vars_shallow(self, statements: List[Statement]) -> Set[str]:
        assigned: Set[str] = set()
        for stmt in statements or []:
            if isinstance(stmt, AssignmentStatement) and isinstance(stmt.variable, Variable):
                assigned.add(stmt.variable.name)
            elif isinstance(stmt, UnpackAssignment):
                assigned |= self._extract_target_var_names(stmt.targets)
            elif isinstance(stmt, ForStatement):
                assigned |= self._extract_target_var_names(stmt.variable)
                assigned |= self._collect_assigned_vars_shallow(stmt.body)
                assigned |= self._collect_assigned_vars_shallow(getattr(stmt, "else_body", None) or [])
            elif isinstance(stmt, (IfStatement, WhileStatement)):
                assigned |= self._collect_assigned_vars_shallow(stmt.body)
                assigned |= self._collect_assigned_vars_shallow(getattr(stmt, "else_body", None) or [])
            elif isinstance(stmt, IfElifStatement):
                for b in stmt.bodies:
                    assigned |= self._collect_assigned_vars_shallow(b)
                assigned |= self._collect_assigned_vars_shallow(stmt.else_body or [])
            elif isinstance(stmt, TryStatement):
                assigned |= self._collect_assigned_vars_shallow(stmt.body)
                for clause in stmt.except_clauses:
                    if clause.target:
                        assigned.add(clause.target)
                    assigned |= self._collect_assigned_vars_shallow(clause.body)
                assigned |= self._collect_assigned_vars_shallow(stmt.else_body or [])
                assigned |= self._collect_assigned_vars_shallow(stmt.finally_body or [])
        return assigned

    def _collect_declarations_in_func(self, statements: List[Statement]) -> Tuple[Set[str], Set[str]]:
        globals_set: Set[str] = set()
        nonlocals_set: Set[str] = set()
        for stmt in statements or []:
            if isinstance(stmt, GlobalStatement):
                globals_set.update(stmt.names)
            elif isinstance(stmt, NonlocalStatement):
                nonlocals_set.update(stmt.names)
            elif isinstance(stmt, (IfStatement, WhileStatement, ForStatement)):
                for block in (stmt.body, getattr(stmt, "else_body", None)):
                    if block:
                        g, nl = self._collect_declarations_in_func(block)
                        globals_set |= g
                        nonlocals_set |= nl
            elif isinstance(stmt, IfElifStatement):
                for block in list(stmt.bodies) + ([stmt.else_body] if stmt.else_body else []):
                    g, nl = self._collect_declarations_in_func(block)
                    globals_set |= g
                    nonlocals_set |= nl
            elif isinstance(stmt, TryStatement):
                for block in [stmt.body, stmt.else_body, stmt.finally_body] + [c.body for c in stmt.except_clauses]:
                    if block:
                        g, nl = self._collect_declarations_in_func(block)
                        globals_set |= g
                        nonlocals_set |= nl
        return globals_set, nonlocals_set

    def _is_read_before_write(self, var_name: str, statements: List[Statement]) -> bool:
        for stmt in statements:
            if isinstance(stmt, AssignmentStatement) and isinstance(stmt.variable, Variable):
                if self._expr_mentions_var(stmt.value, var_name):
                    return True
                if stmt.variable.name == var_name:
                    return False
            elif isinstance(stmt, UnpackAssignment):
                if self._expr_mentions_var(stmt.value, var_name):
                    return True
                if var_name in self._extract_target_var_names(stmt.targets):
                    return False
            elif self._stmt_mentions_var(stmt, var_name):
                return True
        return False

    def _expr_mentions_var(self, node: Any, var_name: str) -> bool:
        if node is None:
            return False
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
        if isinstance(stmt, (FunctionDefStatement, ClassDefStatement, GlobalStatement, NonlocalStatement)):
            return False
        if isinstance(stmt, UnpackAssignment):
            return self._expr_mentions_var(stmt.value, var_name) or var_name in self._extract_target_var_names(stmt.targets)
        return self._expr_mentions_var(stmt, var_name)

    def _collect_global_assigned_in_funcs(self, statements: List[Statement]) -> Set[str]:
        global_assigned: Set[str] = set()
        for stmt in statements or []:
            if isinstance(stmt, FunctionDefStatement):
                g_decl, _ = self._collect_declarations_in_func(stmt.body)
                global_assigned |= (g_decl & self._collect_assigned_vars_shallow(stmt.body))
        return global_assigned

    def _collect_global_defined_symbols(self, statements: List[Statement]) -> Set[str]:
        syms = (
            set(self.BUILTIN_SYMBOLS)
            | set(getattr(self, "top_level_assigned", set()))
            | set(getattr(self, "top_level_funcs", {}).keys())
            | self._collect_global_assigned_in_funcs(statements)
        )
        for stmt in statements or []:
            if isinstance(stmt, (FunctionDefStatement, ClassDefStatement)):
                syms.add(stmt.name)
            elif isinstance(stmt, ImportStatement):
                syms.add(stmt.module_name)
        return syms

    def _validate_expr_vars(
        self, node: Any, defined_so_far: Set[str], outer_visible: Set[str],
        local_shadowed: Set[str], stmt: Optional[Statement], scope_name: str,
    ) -> None:
        _ExprVarValidator(self, defined_so_far, outer_visible, local_shadowed, stmt, scope_name).visit(node)

    def _validate_scope_statements(
        self, statements: Optional[List[Statement]], defined_so_far: Set[str],
        outer_visible: Set[str], local_shadowed: Set[str], scope_name: str,
    ) -> None:
        for stmt in statements or []:
            if isinstance(stmt, AssignmentStatement):
                self._validate_expr_vars(stmt.value, defined_so_far, outer_visible, local_shadowed, stmt, scope_name)
                if isinstance(stmt.variable, Variable):
                    defined_so_far.add(stmt.variable.name)
            elif isinstance(stmt, UnpackAssignment):
                self._validate_expr_vars(stmt.value, defined_so_far, outer_visible, local_shadowed, stmt, scope_name)
                defined_so_far |= self._extract_target_var_names(stmt.targets)
            elif isinstance(stmt, (DelStatement, ArrayAssignment, AttributeAssignment, PrintStatement, ReturnStatement, FunctionCall, MethodCallExpr, RaiseStatement)):
                self._validate_expr_vars(stmt, defined_so_far, outer_visible, local_shadowed, stmt, scope_name)
            elif isinstance(stmt, (IfStatement, WhileStatement)):
                self._validate_expr_vars(stmt.condition, defined_so_far, outer_visible, local_shadowed, stmt, scope_name)
                self._validate_scope_statements(stmt.body, defined_so_far, outer_visible, local_shadowed, scope_name)
                self._validate_scope_statements(getattr(stmt, "else_body", None), defined_so_far, outer_visible, local_shadowed, scope_name)
            elif isinstance(stmt, IfElifStatement):
                for c in stmt.conditions:
                    self._validate_expr_vars(c, defined_so_far, outer_visible, local_shadowed, stmt, scope_name)
                for b in stmt.bodies:
                    self._validate_scope_statements(b, defined_so_far, outer_visible, local_shadowed, scope_name)
                self._validate_scope_statements(stmt.else_body, defined_so_far, outer_visible, local_shadowed, scope_name)
            elif isinstance(stmt, ForStatement):
                for expr in (stmt.start, stmt.end, stmt.step, getattr(stmt, "iterable", None)):
                    self._validate_expr_vars(expr, defined_so_far, outer_visible, local_shadowed, stmt, scope_name)
                defined_so_far |= self._extract_target_var_names(stmt.variable)
                self._validate_scope_statements(stmt.body, defined_so_far, outer_visible, local_shadowed, scope_name)
                self._validate_scope_statements(getattr(stmt, "else_body", None), defined_so_far, outer_visible, local_shadowed, scope_name)
            elif isinstance(stmt, FunctionDefStatement):
                defined_so_far.add(stmt.name)
            elif isinstance(stmt, TryStatement):
                self._validate_scope_statements(stmt.body, defined_so_far, outer_visible, local_shadowed, scope_name)
                for clause in stmt.except_clauses:
                    if clause.target:
                        defined_so_far.add(clause.target)
                    self._validate_scope_statements(clause.body, defined_so_far, outer_visible, local_shadowed, scope_name)
                self._validate_scope_statements(stmt.else_body, defined_so_far, outer_visible, local_shadowed, scope_name)
                self._validate_scope_statements(stmt.finally_body, defined_so_far, outer_visible, local_shadowed, scope_name)

    def _lift_closures_and_lambdas(self, statements: List[Statement]) -> List[Statement]:
        self._ensure_closure_state()
        self.top_level_assigned = self._collect_assigned_vars_shallow(statements)
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs[stmt.name] = stmt
        self.global_defined_symbols = self._collect_global_defined_symbols(statements)

        if not self.has_os_imports:
            top_initial = (
                set(self.BUILTIN_SYMBOLS)
                | set(self.top_level_funcs.keys())
                | self._collect_global_assigned_in_funcs(statements)
                | {s.name for s in statements if isinstance(s, ClassDefStatement)}
            )
            self._validate_scope_statements(
                [s for s in statements if not isinstance(s, (FunctionDefStatement, ClassDefStatement))],
                defined_so_far=top_initial,
                outer_visible=set(self.BUILTIN_SYMBOLS) | set(self.top_level_funcs.keys()),
                local_shadowed=set(),
                scope_name="<module>",
            )

        processed_stmts = [self._process_statement(stmt, enclosing_env={}) for stmt in statements]
        all_stmts = list(self.lifted_functions) + processed_stmts

        self.top_level_funcs = {}
        for stmt in all_stmts:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs[stmt.name] = stmt
            elif isinstance(stmt, ClassDefStatement):
                for m in stmt.methods:
                    self.top_level_funcs[m.name] = m
        return all_stmts


class ClosureLifterPass(ClosureLifterMixin):
    """Standalone pass wrapper around `ClosureLifterMixin`."""

    def __init__(self) -> None:
        self.lambda_counter: int = 0
        self.lifted_functions: List[FunctionDefStatement] = []
        self.top_level_funcs: Dict[str, FunctionDefStatement] = {}
        self.func_return_aliases: Dict[str, str] = {}
        self.func_var_aliases: Dict[str, str] = {}
        self.closure_bindings: Dict[str, Dict[str, str]] = {}
        self.known_collections: Dict[str, Any] = {}
        self.has_os_imports: bool = False
        self.top_level_assigned: Set[str] = set()
        self.global_defined_symbols: Set[str] = set()

    def run(self, program: Program) -> Program:
        if not isinstance(program, Program):
            return program
        if getattr(program, "_already_lifted", False) or getattr(program, "_already_desugared", False):
            return program
        self.__init__()
        self.has_os_imports = any(
            isinstance(s, ImportStatement) and s.module_name in ("os", "gui", "tcss", "mouse", "keyboard")
            for s in program.statements
        )
        program.statements = self._lift_closures_and_lambdas(program.statements)
        program._already_lifted = True
        return program


__all__ = [
    "_contains_nested_or_lambda",
    "_VarAndLambdaRewriter",
    "ClosureLifterMixin",
    "ClosureLifterPass",
]
