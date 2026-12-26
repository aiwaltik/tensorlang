# tensorlang/semantics/desugar_pkg/scope_validator.py
"""
Scope validation pass and mixin for TensorLang AST desugaring.

Provides:
- `ScopeValidatorMixin`: Mixin class exposing `_validate_all_scopes`,
  `_validate_scope_statements`, `_collect_scope_decls_and_assigns`,
  `_validate_expr_vars`, `_expr_mentions_var`, `_is_read_before_write`, and
  auxiliary scope-collection helpers for `FunctionDesugaringPass`.
- `ScopeValidatorPass`: Standalone pass for lexical scope, `global`, `nonlocal`,
  `NameError`, and `UnboundLocalError` validation built on `ASTVisitor` and
  `any_node` from `tensorlang.ast.visitor`.
"""

from typing import Any, Dict, List, Optional, Set, Tuple, Union

from tensorlang.ast import (
    ArrayAccess, ArrayAssignment, ArrayLiteral, AssignmentStatement,
    AttributeAccess, AttributeAssignment, ClassDefStatement, DelStatement,
    DictComp, ForStatement, FunctionCall, FunctionDefStatement,
    GlobalStatement, IfElifStatement, IfStatement, ImportStatement,
    LambdaExpr, ListComp, MethodCallExpr, NonlocalStatement, PrintStatement,
    Program, RaiseStatement, ReturnStatement, SliceExpr, StarredArg,
    Statement, TryStatement, TupleLiteral, UnpackAssignment, Variable,
    WhileStatement,
)
from tensorlang.ast.visitor import ASTVisitor, any_node, find_nodes


DEFAULT_BUILTIN_SYMBOLS: Set[str] = {
    'True', 'False', 'None', 'self', 'isinstance', 'super', 'object', 'property',
    'staticmethod', 'abstractmethod', 'ABC', 'abc', '__name__', '__main__', 'NotImplemented',
    'BaseException', 'Exception', 'ArithmeticError', 'ZeroDivisionError', 'OverflowError',
    'FloatingPointError', 'LookupError', 'IndexError', 'KeyError', 'ValueError', 'TypeError',
    'NameError', 'AttributeError', 'RuntimeError', 'OSError', 'FileNotFoundError',
    'print', 'len', 'range', 'int', 'float', 'str', 'bool', 'chr', 'ord', 'round', 'type', 'id',
    'repr', 'hash', 'list', 'tuple', 'dict', 'set', 'frozenset', 'sorted', 'reversed', 'zip',
    'enumerate', 'all', 'any', 'filter', 'map', 'slice', 'copy', 'deepcopy',
    'input', 'input_num', 'abs', 'min', 'max', 'sum', 'pow', 'divmod', 'hex', 'bin', 'oct',
    '__format_bin__', '__format_spec__', '__format_hex_addr__',
    'getch', 'check_key', 'pop_char', 'cpu_idle', 'ctrl_pressed', 'ustr',
    'button_frame', 'fill_rect', 'rect', 'circle', 'grid', 'update_mouse',
    'syscall', 'syscall0', 'syscall1', 'syscall2', 'syscall3',
    'inb', 'outb', 'inw', 'outw', 'asm', 'peek', 'poke', 'peek16', 'poke16', 'peek32', 'poke32',
    'malloc', 'free', 'realloc', 'memcpy', 'memset', 'memcmp',
    'vga', 'color', 'keyb', 'mouse', 'net', 'cpu', 'os', 'time', 'random', 'math', 're', 'gui',
    'mem', 'irq', 'bios', 'boot', 'serial', 'cmos', 'speaker', 'pci', 'pic', 'pit', 'sync', 'alloc', 'vram',
    'tcss', 'keyboard', 'string', 'secrets', 'locale', 'decimal', 'Decimal',
    'ROUND_HALF_UP', 'ROUND_HALF_EVEN', 'ROUND_HALF_DOWN', 'ROUND_CEILING',
    'ROUND_FLOOR', 'ROUND_DOWN', 'ROUND_UP', 'ROUND_05UP',
    'dataclasses', 'dataclass', 'timeit', 'sched', 'py_compile',
    'LC_ALL', 'LC_NUMERIC', 'LC_MONETARY', 'LC_TIME', 'LC_COLLATE', 'LC_CTYPE',
    'pi', 'e', 'inf', 'nan', 'ascii_letters', 'ascii_lowercase', 'ascii_uppercase', 'digits',
    'punctuation', 'BLACK', 'BLUE', 'GREEN', 'CYAN', 'RED', 'MAGENTA', 'BROWN', 'LIGHT_GRAY',
    'DARK_GRAY', 'LIGHT_BLUE', 'LIGHT_GREEN', 'LIGHT_CYAN', 'LIGHT_RED', 'LIGHT_MAGENTA',
    'YELLOW', 'WHITE', 'RESET', 'ENTER', 'ESC', 'SPACE', 'BACKSPACE', 'TAB', 'CTRL_BACKSPACE',
    'UP', 'DOWN', 'LEFT', 'RIGHT', 'CTRL_LEFT', 'CTRL_RIGHT',
    'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'F7', 'F8', 'F9', 'F10',
    'HOME', 'END', 'PAGE_UP', 'PAGE_DOWN', 'DELETE', 'DEL', 'INSERT',
    'CTRL_S', 'CTRL_R', 'CTRL_Q', 'W', 'A', 'S', 'D', 'Q', 'E', 'C',
}

DEFAULT_TEMP_VAR_PREFIXES: Tuple[str, ...] = (
    '__', '_comp_', '_dcomp_', '_cvar_', '_tern_', '_unpack_', '_up_tmp_',
    '__user_fn_', '_dc_cmp', '_ret_cond',
    '_ign_', '_zi_', '_ei_', '_zip_len_', '_for_item_', '_lit_', '_dlit_',
    '_dzip_', '_k_', '_dict_iter_', '_zseq_', '_eseq_', '_col_', '_inl_',
    '_fitem_', '_mitem_', '_arr_lit_', '_zip_res_', '_enum_res_', '_ret_cond_', '_shuf_',
    '_rseq_', '_tok_pool_', '_tstart_', '_tend_', '_tdiff_', '_tlim_', '_tidx_', '_tsink_',
    '_st_tmp_', '_iter_obj_',
)


def _attach_err_meta(
    err: Exception,
    stmt: Optional[Any],
    scope_name: str,
    fallback_stmt: Optional[Any] = None,
) -> Exception:
    line_num = getattr(stmt, 'line_num', 0) if stmt is not None else 0
    if not line_num and fallback_stmt is not None:
        line_num = getattr(fallback_stmt, 'line_num', 0)
    source_line = getattr(stmt, 'source_line', '') if stmt is not None else ''
    if not source_line and fallback_stmt is not None:
        source_line = getattr(fallback_stmt, 'source_line', '')
    err.line_num = line_num  # type: ignore[attr-defined]
    err.source_line = source_line  # type: ignore[attr-defined]
    err.scope_name = scope_name  # type: ignore[attr-defined]
    return err


def _param_names(node: Any) -> Set[str]:
    params = (
        set(getattr(node, 'params', None) or [])
        | set(getattr(node, 'pos_only', None) or [])
        | set(getattr(node, 'kw_only', None) or [])
    )
    if getattr(node, 'vararg', None):
        params.add(node.vararg)
    if getattr(node, 'kwarg', None):
        params.add(node.kwarg)
    return params


def _node_mentions_var_direct(node: Any, var_name: str) -> bool:
    return (
        (isinstance(node, Variable) and node.name == var_name)
        or (isinstance(node, FunctionCall) and node.module is None and node.function == var_name)
        or (isinstance(node, ArrayAccess) and node.array == var_name)
        or (isinstance(node, (SliceExpr, AttributeAccess, MethodCallExpr)) and getattr(node, 'object', None) == var_name)
        or (isinstance(node, StarredArg) and node.value == var_name)
    )


def _check_scope_decl_stmt(
    stmt: Union[GlobalStatement, NonlocalStatement],
    is_module: bool,
    params_set: Set[str],
    globals_set: Set[str],
    nonlocals_set: Set[str],
    assigned_before_decl: Set[str],
    scope_name: str,
    enclosing_vars: Optional[Set[str]] = None,
    nonlocal_missing: Optional[Set[str]] = None,
    parent_stmt: Optional[Statement] = None,
) -> None:
    if isinstance(stmt, GlobalStatement):
        for name in stmt.names or []:
            if name in params_set:
                raise _attach_err_meta(SyntaxError(f"name '{name}' is parameter and global"), stmt, scope_name, parent_stmt)
            if name in nonlocals_set:
                raise _attach_err_meta(SyntaxError(f"name '{name}' is nonlocal and global"), stmt, scope_name, parent_stmt)
            if name in assigned_before_decl:
                raise _attach_err_meta(SyntaxError(f"name '{name}' is assigned to before global declaration"), stmt, scope_name, parent_stmt)
            globals_set.add(name)
    elif isinstance(stmt, NonlocalStatement):
        if is_module:
            raise _attach_err_meta(SyntaxError("nonlocal declaration not allowed at module level"), stmt, scope_name, parent_stmt)
        for name in stmt.names or []:
            if name in params_set:
                raise _attach_err_meta(SyntaxError(f"name '{name}' is parameter and nonlocal"), stmt, scope_name, parent_stmt)
            if name in globals_set:
                raise _attach_err_meta(SyntaxError(f"name '{name}' is nonlocal and global"), stmt, scope_name, parent_stmt)
            if name in assigned_before_decl:
                raise _attach_err_meta(SyntaxError(f"name '{name}' is assigned to before nonlocal declaration"), stmt, scope_name, parent_stmt)
            if (nonlocal_missing and name in nonlocal_missing) or (enclosing_vars is not None and name not in enclosing_vars):
                raise _attach_err_meta(SyntaxError(f"no binding for nonlocal '{name}' found"), stmt, scope_name, parent_stmt)
            nonlocals_set.add(name)


class _ScopedVarMentionVisitor(ASTVisitor):
    """Reflective visitor that checks if `var_name` is mentioned while respecting lambda parameter shadowing."""

    def __init__(self, var_name: str) -> None:
        super().__init__()
        self.var_name = var_name
        self.found = False

    def visit(self, node: Any) -> Any:
        if self.found or node is None:
            return None
        if isinstance(node, (GlobalStatement, NonlocalStatement, FunctionDefStatement, ClassDefStatement, ImportStatement)):
            return None
        if isinstance(node, LambdaExpr):
            for dv in (getattr(node, 'defaults', None) or {}).values():
                self.visit(dv)
            if self.var_name not in _param_names(node):
                self.visit(node.body)
            return None
        if isinstance(node, ForStatement):
            self.visit(node.start)
            self.visit(node.end)
            self.visit(getattr(node, 'iterable', None))
            self.visit(node.body)
            return None
        if _node_mentions_var_direct(node, self.var_name):
            self.found = True
            return None
        return super().visit(node)


class _ExprVarValidator(ASTVisitor):
    """Reflective ASTVisitor that validates variable references in expressions."""

    def __init__(
        self,
        owner: "ScopeValidatorMixin",
        defined_so_far: Set[str],
        outer_visible: Set[str],
        local_shadowed: Set[str],
        stmt: Optional[Statement],
        scope_name: str,
        nonlocal_missing: Optional[Set[str]] = None,
    ) -> None:
        super().__init__()
        self.owner = owner
        self.defined_so_far = defined_so_far
        self.outer_visible = outer_visible
        self.local_shadowed = local_shadowed
        self.stmt = stmt
        self.scope_name = scope_name
        self.nonlocal_missing = nonlocal_missing or set()

    def _check_name(self, name: str, node: Optional[Any] = None) -> None:
        if name.startswith(self.owner.TEMP_VAR_PREFIXES) or name in self.owner.BUILTIN_SYMBOLS:
            return
        ref = node if getattr(node, 'line_num', 0) else self.stmt
        if name in self.nonlocal_missing:
            raise _attach_err_meta(SyntaxError(f"no binding for nonlocal '{name}' found"), ref, self.scope_name, self.stmt)
        if name in self.defined_so_far or name in self.outer_visible:
            return
        if name in self.local_shadowed:
            err: Exception = UnboundLocalError(f"cannot access local variable '{name}' where it is not associated with a value")
        else:
            err = NameError(f"name '{name}' is not defined")
        raise _attach_err_meta(err, ref, self.scope_name, self.stmt)

    def visit_Variable(self, node: Variable) -> None:
        self._check_name(node.name, node)

    def visit_ArrayAccess(self, node: ArrayAccess) -> None:
        if isinstance(node.array, str):
            self._check_name(node.array, node)
        self.generic_visit(node)

    def visit_SliceExpr(self, node: SliceExpr) -> None:
        if isinstance(node.object, str):
            self._check_name(node.object, node)
        self.generic_visit(node)

    def visit_FunctionCall(self, node: FunctionCall) -> None:
        if node.module is None and (
            node.function in self.nonlocal_missing
            or (node.function in self.local_shadowed and node.function not in self.defined_so_far)
        ):
            self._check_name(node.function, node)
        self.generic_visit(node)

    def _visit_comprehension(self, clauses: List[Any], *body_exprs: Any) -> None:
        prev_defined = self.defined_so_far
        comp_def = set(prev_defined)
        self.defined_so_far = comp_def
        try:
            for cl in clauses or []:
                self.visit(cl.iterable)
                comp_def |= self.owner._extract_target_var_names(cl.target)
                for cond in cl.conditions or []:
                    self.visit(cond)
            for expr in body_exprs:
                self.visit(expr)
        finally:
            self.defined_so_far = prev_defined

    def visit_ListComp(self, node: ListComp) -> None:
        self._visit_comprehension(node.clauses, node.element)

    def visit_DictComp(self, node: DictComp) -> None:
        self._visit_comprehension(node.clauses, node.key, node.value)

    def visit_LambdaExpr(self, node: LambdaExpr) -> None:
        for dv in (getattr(node, 'defaults', None) or {}).values():
            self.visit(dv)
        lam_params = _param_names(node)
        lam_defined = set(self.defined_so_far) | lam_params
        if isinstance(self.stmt, AssignmentStatement) and isinstance(self.stmt.variable, Variable):
            lam_defined.add(self.stmt.variable.name)
        elif isinstance(self.stmt, UnpackAssignment):
            lam_defined |= self.owner._extract_target_var_names(self.stmt.targets)
        lam_missing = set(self.nonlocal_missing) - lam_params
        lam_shadowed = set(self.local_shadowed) - lam_params
        if isinstance(node.body, Statement):
            self.owner._validate_scope_statements(
                [node.body],
                defined_so_far=lam_defined,
                outer_visible=self.outer_visible,
                local_shadowed=lam_shadowed,
                scope_name=self.scope_name,
                nonlocal_missing=lam_missing,
            )
        else:
            prev_defined, prev_shadowed, prev_missing = self.defined_so_far, self.local_shadowed, self.nonlocal_missing
            self.defined_so_far, self.local_shadowed, self.nonlocal_missing = lam_defined, lam_shadowed, lam_missing
            try:
                self.visit(node.body)
            finally:
                self.defined_so_far, self.local_shadowed, self.nonlocal_missing = prev_defined, prev_shadowed, prev_missing


class ScopeValidatorMixin:
    """
    Mixin providing scope analysis and validation methods for `FunctionDesugaringPass`
    and `ScopeValidatorPass`.
    """

    BUILTIN_SYMBOLS: Set[str] = set(DEFAULT_BUILTIN_SYMBOLS)
    TEMP_VAR_PREFIXES: Tuple[str, ...] = DEFAULT_TEMP_VAR_PREFIXES

    def _extract_target_var_names(self, target: Any) -> Set[str]:
        names: Set[str] = set()
        if target is None:
            return names
        if isinstance(target, Variable):
            names.add(target.name)
        elif isinstance(target, str):
            names.add(target)
        elif isinstance(target, StarredArg):
            names |= self._extract_target_var_names(target.value)
        elif isinstance(target, (TupleLiteral, ArrayLiteral)):
            for e in target.elements:
                names |= self._extract_target_var_names(e)
        elif isinstance(target, list):
            for e in target:
                names |= self._extract_target_var_names(e)
        return names

    def _expr_mentions_var(self, expr: Any, var_name: str) -> bool:
        """Return True if `expr` references `var_name` (stopping at shadowing `LambdaExpr`)."""
        if expr is None:
            return False
        if not any_node(
            expr,
            lambda n: isinstance(n, (LambdaExpr, ForStatement, GlobalStatement, NonlocalStatement, FunctionDefStatement, ClassDefStatement)),
        ):
            return any_node(expr, lambda n: _node_mentions_var_direct(n, var_name))
        visitor = _ScopedVarMentionVisitor(var_name)
        visitor.visit(expr)
        return visitor.found

    expr_mentions_var = _expr_mentions_var

    def _stmt_mentions_var(self, stmt: Statement, var_name: str) -> bool:
        if isinstance(stmt, UnpackAssignment) and var_name in self._extract_target_var_names(stmt.targets):
            return True
        return self._expr_mentions_var(stmt, var_name)

    def _is_read_before_write(
        self,
        first: Any = None,
        second: Any = None,
        *,
        stmts: Optional[List[Statement]] = None,
        statements: Optional[List[Statement]] = None,
        var_name: Optional[str] = None,
    ) -> bool:
        """
        Check whether `var_name` is read before its first assignment in `statements`.
        Supports both `(stmts, var_name)` and `(var_name, statements)` calling conventions.
        """
        if isinstance(first, str):
            resolved_var = first
            resolved_stmts = second if second is not None else (stmts if stmts is not None else statements)
        else:
            resolved_stmts = first if first is not None else (stmts if stmts is not None else statements)
            resolved_var = second if isinstance(second, str) else (var_name or "")

        for stmt in resolved_stmts or []:
            if isinstance(stmt, AssignmentStatement) and isinstance(stmt.variable, Variable):
                if self._expr_mentions_var(stmt.value, resolved_var):
                    return True
                if stmt.variable.name == resolved_var:
                    return False
            elif isinstance(stmt, UnpackAssignment):
                if self._expr_mentions_var(stmt.value, resolved_var):
                    return True
                if resolved_var in self._extract_target_var_names(stmt.targets):
                    return False
            else:
                if self._stmt_mentions_var(stmt, resolved_var):
                    return True
        return False

    is_read_before_write = _is_read_before_write

    def _validate_expr_vars(
        self,
        node: Any,
        defined_so_far: Set[str],
        outer_visible: Set[str],
        local_shadowed: Optional[Set[str]] = None,
        stmt: Optional[Statement] = None,
        scope_name: str = "<module>",
        nonlocal_missing: Optional[Set[str]] = None,
        func_local_vars: Optional[Set[str]] = None,
    ) -> None:
        if node is None or isinstance(node, (int, float, str, bool)):
            return
        shadowed = local_shadowed if local_shadowed is not None else (func_local_vars or set())
        _ExprVarValidator(
            owner=self,
            defined_so_far=defined_so_far,
            outer_visible=outer_visible,
            local_shadowed=shadowed,
            stmt=stmt,
            scope_name=scope_name,
            nonlocal_missing=nonlocal_missing,
        ).visit(node)

    validate_expr_vars = _validate_expr_vars

    def _collect_scope_decls_and_assigns(
        self,
        statements: Optional[List[Statement]],
        scope_name: Any = "<func>",
        func_params: Optional[Set[str]] = None,
        is_module: Optional[bool] = None,
        parent_stmt: Optional[Statement] = None,
        enclosing_vars: Optional[Set[str]] = None,
        validate_syntax: bool = True,
    ) -> Tuple[Set[str], Set[str], Set[str]]:
        """
        Collect `(globals_set, nonlocals_set, assigned_set)` in a single shallow scope
        while validating `global` and `nonlocal` declaration rules (`SyntaxError`).
        """
        if isinstance(scope_name, bool):
            is_module = scope_name
            scope_name = "<module>" if is_module else "<func>"
        elif isinstance(scope_name, (set, list, tuple, frozenset)):
            func_params = set(scope_name)
            scope_name = "<func>"
        if is_module is None:
            is_module = (scope_name == "<module>")

        params_set = set(func_params or set())
        globals_set: Set[str] = set()
        nonlocals_set: Set[str] = set()
        assigned_set: Set[str] = set()
        assigned_before_decl: Set[str] = set()

        def _record_assign(name: str) -> None:
            assigned_set.add(name)
            if name not in globals_set and name not in nonlocals_set:
                assigned_before_decl.add(name)

        def _walk(stmts: Optional[List[Statement]]) -> None:
            for stmt in stmts or []:
                if isinstance(stmt, (GlobalStatement, NonlocalStatement)):
                    if validate_syntax:
                        _check_scope_decl_stmt(
                            stmt, is_module, params_set, globals_set, nonlocals_set,
                            assigned_before_decl, scope_name, enclosing_vars, None, parent_stmt,
                        )
                    else:
                        (globals_set if isinstance(stmt, GlobalStatement) else nonlocals_set).update(stmt.names or [])
                elif isinstance(stmt, AssignmentStatement) and isinstance(stmt.variable, Variable):
                    _record_assign(stmt.variable.name)
                elif isinstance(stmt, UnpackAssignment):
                    for t in self._extract_target_var_names(stmt.targets):
                        _record_assign(t)
                elif isinstance(stmt, ForStatement):
                    for t in self._extract_target_var_names(stmt.variable):
                        _record_assign(t)
                    _walk(stmt.body)
                    _walk(getattr(stmt, 'else_body', None))
                elif isinstance(stmt, (IfStatement, WhileStatement)):
                    _walk(stmt.body)
                    _walk(getattr(stmt, 'else_body', None))
                elif isinstance(stmt, IfElifStatement):
                    for b in stmt.bodies or []:
                        _walk(b)
                    _walk(stmt.else_body)
                elif isinstance(stmt, TryStatement):
                    _walk(stmt.body)
                    for clause in stmt.except_clauses or []:
                        if clause.target:
                            _record_assign(clause.target)
                        _walk(clause.body)
                    _walk(stmt.else_body)
                    _walk(stmt.finally_body)

        _walk(statements)
        return globals_set, nonlocals_set, assigned_set

    collect_scope_decls_and_assigns = _collect_scope_decls_and_assigns

    def _collect_assigned_vars_shallow(self, statements: List[Statement]) -> Set[str]:
        return self._collect_scope_decls_and_assigns(statements, validate_syntax=False)[2]

    def _collect_declarations_in_func(self, statements: List[Statement]) -> Tuple[Set[str], Set[str]]:
        g, nl, _ = self._collect_scope_decls_and_assigns(statements, validate_syntax=False)
        return g, nl

    def _detect_os_imports(self, statements: List[Statement]) -> bool:
        return any(
            isinstance(s, ImportStatement) and s.module_name in ('os', 'gui', 'tcss', 'mouse', 'keyboard')
            for s in (statements or [])
        )

    def _collect_global_assigned_in_funcs(self, statements: List[Statement]) -> Set[str]:
        global_assigned: Set[str] = set()
        for fn in find_nodes(statements, lambda n: isinstance(n, FunctionDefStatement)):
            g_decl, _, loc_assigned = self._collect_scope_decls_and_assigns(fn.body, validate_syntax=False)
            global_assigned |= (g_decl & loc_assigned)
        return global_assigned

    def _collect_import_names(self, statements: List[Statement]) -> Set[str]:
        names: Set[str] = set()
        for stmt in statements or []:
            if isinstance(stmt, ImportStatement):
                if getattr(stmt, 'alias', None):
                    names.add(stmt.alias)
                elif getattr(stmt, 'module_name', None):
                    names.add(stmt.module_name.split(' as ')[-1].strip())
                for item in getattr(stmt, 'specific_items', None) or []:
                    if item != '*':
                        orig = item.split(' as ')[0].strip()
                        alias = (getattr(stmt, 'item_aliases', None) or {}).get(orig, item.split(' as ')[-1].strip())
                        names.add(alias)
        return names

    def _collect_global_defined_symbols(self, statements: List[Statement]) -> Set[str]:
        top_assigned = set(getattr(self, 'top_level_assigned', None) or set()) | self._collect_assigned_vars_shallow(statements)
        top_funcs = getattr(self, 'top_level_funcs', {}) or {}
        syms = set(self.BUILTIN_SYMBOLS) | top_assigned | set(top_funcs.keys())
        syms |= self._collect_global_assigned_in_funcs(statements) | self._collect_import_names(statements)
        for stmt in statements or []:
            if isinstance(stmt, (FunctionDefStatement, ClassDefStatement)):
                syms.add(stmt.name)
        return syms

    def _validate_function_scope(
        self,
        func_stmt: FunctionDefStatement,
        enclosing_vars: Set[str],
        global_defined_symbols: Set[str],
    ) -> None:
        func_params = _param_names(func_stmt)
        globals_decl, nonlocals_decl, local_assigned = self._collect_scope_decls_and_assigns(
            func_stmt.body,
            scope_name=func_stmt.name,
            func_params=func_params,
            is_module=False,
            parent_stmt=func_stmt,
            enclosing_vars=enclosing_vars,
        )
        nested_defs = {s.name for s in (func_stmt.body or []) if isinstance(s, (FunctionDefStatement, ClassDefStatement))}
        strict_locals = local_assigned - globals_decl - nonlocals_decl - func_params
        outer_visible = (global_defined_symbols | enclosing_vars | globals_decl) - strict_locals
        child_enclosing = (enclosing_vars | func_params | local_assigned | nested_defs) - globals_decl

        self._validate_scope_statements(
            func_stmt.body,
            defined_so_far=set(func_params) | nested_defs,
            outer_visible=outer_visible,
            local_shadowed=strict_locals,
            scope_name=func_stmt.name,
            enclosing_vars=child_enclosing,
            nonlocal_missing=set(),
            validate_nested_funcs=True,
            _initial_params=func_params,
            _assigned_in_scope=set(),
            _declared_globals=set(),
            _declared_nonlocals=set(),
        )

    def _validate_scope_statements(
        self,
        statements: Optional[List[Statement]],
        defined_so_far: Optional[Set[str]] = None,
        outer_visible: Optional[Set[str]] = None,
        local_shadowed: Optional[Set[str]] = None,
        scope_name: str = "<module>",
        enclosing_vars: Optional[Set[str]] = None,
        nonlocal_missing: Optional[Set[str]] = None,
        validate_nested_funcs: bool = False,
        _initial_params: Optional[Set[str]] = None,
        _assigned_in_scope: Optional[Set[str]] = None,
        _declared_globals: Optional[Set[str]] = None,
        _declared_nonlocals: Optional[Set[str]] = None,
    ) -> None:
        if not statements:
            return
        if defined_so_far is None:
            defined_so_far = set(self.BUILTIN_SYMBOLS)
        if outer_visible is None:
            outer_visible = set(self.BUILTIN_SYMBOLS)
        if local_shadowed is None:
            local_shadowed = set()
        if nonlocal_missing is None:
            nonlocal_missing = set()

        nested_defs = {s.name for s in statements if isinstance(s, (FunctionDefStatement, ClassDefStatement))}
        if _initial_params is None:
            _initial_params = (set(defined_so_far) - nested_defs - set(self.BUILTIN_SYMBOLS)) if scope_name != "<module>" else set()
        if _assigned_in_scope is None:
            _assigned_in_scope = set()
        if _declared_globals is None:
            _declared_globals = set()
        if _declared_nonlocals is None:
            _declared_nonlocals = set()

        def _v_expr(expr: Any, ref_stmt: Statement) -> None:
            self._validate_expr_vars(expr, defined_so_far, outer_visible, local_shadowed, ref_stmt, scope_name, nonlocal_missing)

        def _recurse(sub_stmts: Optional[List[Statement]]) -> None:
            self._validate_scope_statements(
                sub_stmts, defined_so_far=defined_so_far, outer_visible=outer_visible,
                local_shadowed=local_shadowed, scope_name=scope_name, enclosing_vars=enclosing_vars,
                nonlocal_missing=nonlocal_missing, validate_nested_funcs=validate_nested_funcs,
                _initial_params=_initial_params, _assigned_in_scope=_assigned_in_scope,
                _declared_globals=_declared_globals, _declared_nonlocals=_declared_nonlocals,
            )

        def _bind_var(vname: str) -> None:
            defined_so_far.add(vname)
            if vname not in _declared_globals and vname not in _declared_nonlocals:
                _assigned_in_scope.add(vname)

        for stmt in statements:
            if isinstance(stmt, (GlobalStatement, NonlocalStatement)):
                _check_scope_decl_stmt(
                    stmt, scope_name == "<module>", _initial_params, _declared_globals,
                    _declared_nonlocals, _assigned_in_scope, scope_name, enclosing_vars, nonlocal_missing,
                )
            elif isinstance(stmt, AssignmentStatement):
                _v_expr(stmt.value, stmt)
                if isinstance(stmt.variable, Variable):
                    _bind_var(stmt.variable.name)
            elif isinstance(stmt, UnpackAssignment):
                _v_expr(stmt.value, stmt)
                for t in self._extract_target_var_names(stmt.targets):
                    _bind_var(t)
            elif isinstance(stmt, DelStatement):
                _v_expr(stmt.target, stmt)
            elif isinstance(stmt, (ArrayAssignment, AttributeAssignment)):
                _v_expr(stmt.target, stmt)
                _v_expr(stmt.value, stmt)
            elif isinstance(stmt, PrintStatement):
                for v in stmt.values or []:
                    _v_expr(v, stmt)
                if getattr(stmt, 'value', None) is not None:
                    _v_expr(stmt.value, stmt)
            elif isinstance(stmt, ReturnStatement):
                _v_expr(stmt.value, stmt)
            elif isinstance(stmt, (FunctionCall, MethodCallExpr)):
                _v_expr(stmt, stmt)
            elif isinstance(stmt, IfStatement):
                _v_expr(stmt.condition, stmt)
                _recurse(stmt.body)
                _recurse(stmt.else_body)
            elif isinstance(stmt, IfElifStatement):
                for c in stmt.conditions or []:
                    _v_expr(c, stmt)
                for b in stmt.bodies or []:
                    _recurse(b)
                _recurse(stmt.else_body)
            elif isinstance(stmt, WhileStatement):
                _v_expr(stmt.condition, stmt)
                _recurse(stmt.body)
                _recurse(getattr(stmt, 'else_body', None))
            elif isinstance(stmt, ForStatement):
                for bound_expr in (stmt.start, stmt.end, stmt.step, getattr(stmt, 'iterable', None)):
                    _v_expr(bound_expr, stmt)
                for t in self._extract_target_var_names(stmt.variable):
                    _bind_var(t)
                _recurse(stmt.body)
                _recurse(getattr(stmt, 'else_body', None))
            elif isinstance(stmt, FunctionDefStatement):
                for dv in (getattr(stmt, 'defaults', None) or {}).values():
                    _v_expr(dv, stmt)
                defined_so_far.add(stmt.name)
                if validate_nested_funcs:
                    global_syms = getattr(self, 'global_defined_symbols', None) or set(outer_visible)
                    fn_enclosing = set() if scope_name == "<module>" else (
                        enclosing_vars if enclosing_vars is not None else (set(defined_so_far) | set(local_shadowed))
                    )
                    self._validate_function_scope(stmt, fn_enclosing, global_syms)
            elif isinstance(stmt, ClassDefStatement):
                defined_so_far.add(stmt.name)
                if validate_nested_funcs:
                    for cv in getattr(stmt, 'class_vars', None) or []:
                        if isinstance(cv, AssignmentStatement):
                            _v_expr(cv.value, cv)
                    for df_item in getattr(stmt, 'dataclass_fields', None) or []:
                        if isinstance(df_item, tuple) and len(df_item) == 3 and df_item[2] is not None:
                            _v_expr(df_item[2], stmt)
                    global_syms = getattr(self, 'global_defined_symbols', None) or set(outer_visible)
                    cls_enclosing = set() if scope_name == "<module>" else (enclosing_vars or set())
                    for method in stmt.methods or []:
                        for dv in (getattr(method, 'defaults', None) or {}).values():
                            _v_expr(dv, method)
                        self._validate_function_scope(method, cls_enclosing, global_syms)
            elif isinstance(stmt, ImportStatement):
                defined_so_far |= self._collect_import_names([stmt])
            elif isinstance(stmt, RaiseStatement):
                _v_expr(stmt.exception, stmt)
            elif isinstance(stmt, TryStatement):
                _recurse(stmt.body)
                for clause in stmt.except_clauses or []:
                    if clause.target:
                        _bind_var(clause.target)
                    _recurse(clause.body)
                _recurse(stmt.else_body)
                _recurse(stmt.finally_body)

    validate_scope_statements = _validate_scope_statements

    def _validate_all_scopes(
        self,
        statements: Union[Program, List[Statement]],
        top_level_globals: Optional[Set[str]] = None,
        top_level_Globals: Optional[Set[str]] = None,
    ) -> None:
        """
        Validate module-level, class-level, and nested function/lambda scopes in `statements`.
        """
        stmts = statements.statements if isinstance(statements, Program) else list(statements or [])
        if getattr(self, 'has_os_imports', False) or self._detect_os_imports(stmts):
            return

        extra_globals = set(top_level_globals or set()) | set(top_level_Globals or set())
        self._collect_scope_decls_and_assigns(stmts, scope_name="<module>", is_module=True)

        global_syms = self._collect_global_defined_symbols(stmts) | extra_globals
        self.global_defined_symbols = global_syms

        top_funcs = {s.name for s in stmts if isinstance(s, FunctionDefStatement)} | set(
            (getattr(self, 'top_level_funcs', None) or {}).keys()
        )
        top_classes = {s.name for s in stmts if isinstance(s, ClassDefStatement)}
        top_imports = self._collect_import_names(stmts)
        global_in_funcs = self._collect_global_assigned_in_funcs(stmts)

        outer_visible = set(self.BUILTIN_SYMBOLS) | top_funcs | top_classes | top_imports | extra_globals
        top_initial = outer_visible | global_in_funcs

        self._validate_scope_statements(
            stmts,
            defined_so_far=top_initial,
            outer_visible=outer_visible,
            local_shadowed=set(),
            scope_name="<module>",
            enclosing_vars=set(),
            nonlocal_missing=set(),
            validate_nested_funcs=True,
        )

    validate_all_scopes = _validate_all_scopes


class ScopeValidatorPass(ScopeValidatorMixin):
    """
    Standalone AST scope validation pass.
    """

    def __init__(
        self,
        builtin_symbols: Optional[Set[str]] = None,
        temp_var_prefixes: Optional[Tuple[str, ...]] = None,
        has_os_imports: bool = False,
    ) -> None:
        if builtin_symbols is not None:
            self.BUILTIN_SYMBOLS = set(builtin_symbols)
        if temp_var_prefixes is not None:
            self.TEMP_VAR_PREFIXES = tuple(temp_var_prefixes)
        self.has_os_imports: bool = has_os_imports
        self.top_level_funcs: Dict[str, FunctionDefStatement] = {}
        self.top_level_assigned: Set[str] = set()
        self.global_defined_symbols: Set[str] = set()

    def run(
        self,
        program: Union[Program, List[Statement]],
        top_level_globals: Optional[Set[str]] = None,
    ) -> Union[Program, List[Statement]]:
        stmts = program.statements if isinstance(program, Program) else list(program or [])
        self.top_level_assigned = self._collect_assigned_vars_shallow(stmts)
        self.top_level_funcs = {s.name: s for s in stmts if isinstance(s, FunctionDefStatement)}
        self.validate_all_scopes(stmts, top_level_globals=top_level_globals)
        return program


__all__ = [
    "DEFAULT_BUILTIN_SYMBOLS",
    "DEFAULT_TEMP_VAR_PREFIXES",
    "ScopeValidatorMixin",
    "ScopeValidatorPass",
]
