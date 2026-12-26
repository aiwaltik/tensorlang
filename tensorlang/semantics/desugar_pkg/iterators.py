# tensorlang/semantics/desugar_pkg/iterators.py
"""
Iterator, comprehension, sequence unpacking, and ternary expression lowering mixin
for TensorLang AST desugaring.

Provides:
- `IteratorLowererMixin`: Mixin class implementing:
  - `_desugar_ternary_expr`: Lowers `TernaryExpr` into temporary assignment + `IfStatement`.
  - `_desugar_unpack_assignment` (and helpers `_assign_unpack_target`,
    `_normalize_unpack_target`, `_dedup_duplicate_underscore_targets`,
    `_prepare_static_unpack_elements`): Lowers static and runtime sequence unpacking,
    including PEP 3132 starred unpacking (`a, *b, c = ...`), duplicate `_` target
    deduplication, self-referential swap temporaries, and `ValueError` checks.
  - `_ensure_indexable_seq_var`: Ensures an arbitrary iterable expression is bound to
    an indexable sequence variable (materializing static sets/dicts into arrays).
  - `_emit_comprehension_clauses` (and backward-compatible alias `_wrap_clauses_loop`),
    `_rename_target_vars_in_target`, `_rename_comprehension_clauses`,
    `_build_comp_append_stmts`: Comprehension variable hygiene and nested loop/filter
    clause emission.
  - `_desugar_list_comp`: Lowers list, set, tuple, and frozenset comprehensions.
  - `_desugar_dict_comp`: Lowers dict comprehensions.
  - `_assign_loop_target_vars`, `_build_indexed_while_loop`, `_desugar_for_statement`:
    Lowers `ForStatement` over `range()`, `dict.keys()`/`values()`/`items()`,
    `zip()`, `enumerate()`, `reversed()` (both static sequences and runtime arrays
    iterating from `len(seq) - 1` down to `0`), and multi-variable tuple unpacking
    (2D static column unrolling and dynamic element unpacking).
"""

import copy
from typing import Any, Dict, List, Optional, Tuple, Union

from tensorlang.ast import (
    ArrayAccess,
    ArrayAssignment,
    ArrayLiteral,
    AssignmentStatement,
    AttributeAccess,
    AttributeAssignment,
    BooleanLiteral,
    CompClause,
    Condition,
    DictComp,
    DictLiteral,
    Expression,
    FloatLiteral,
    ForStatement,
    FunctionCall,
    IfStatement,
    KeywordArgument,
    ListComp,
    MethodCallExpr,
    RaiseStatement,
    SetLiteral,
    SliceExpr,
    StarredArg,
    Statement,
    TernaryExpr,
    TupleLiteral,
    UnpackAssignment,
    Variable,
    WhileStatement,
)


class IteratorLowererMixin:
    """
    Mixin providing ternary expression, sequence unpacking, comprehension,
    and iterator (`for` loop) lowering for `FunctionDesugaringPass`.
    """

    # =========================================================================
    # Ternary Expression Lowering
    # =========================================================================

    def _desugar_ternary_expr(
        self,
        node: TernaryExpr,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> Tuple[List[Statement], Any]:
        """Lower `true_expr if condition else false_expr` into a temp variable + `IfStatement`."""
        tern_var = self._next_temp('_tern')
        c_pre, c_node = self._desugar_condition_expr(node.condition, known_cols, ref_stmt)
        t_pre, t_val = self._desugar_expr(node.true_expr, copy.deepcopy(known_cols), ref_stmt)
        f_pre, f_val = self._desugar_expr(node.false_expr, copy.deepcopy(known_cols), ref_stmt)
        t_body = t_pre + [AssignmentStatement(variable=Variable(tern_var), value=t_val)]
        f_body = f_pre + [AssignmentStatement(variable=Variable(tern_var), value=f_val)]
        if_stmt = IfStatement(condition=c_node, body=t_body, else_body=f_body)
        return self._copy_stmt_meta(c_pre + [if_stmt], ref_stmt), Variable(tern_var)

    # =========================================================================
    # Sequence Unpacking & Target Assignment Helpers
    # =========================================================================

    def _assign_unpack_target(
        self,
        target: Any,
        val_expr: Any,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> List[Statement]:
        """Assign `val_expr` to a single unpack target (variable, subscript, attribute, or nested tuple/list)."""
        if isinstance(target, (TupleLiteral, ArrayLiteral)):
            return self._desugar_unpack_assignment(list(target.elements), val_expr, known_cols, ref_stmt)
        if isinstance(target, list):
            return self._desugar_unpack_assignment(target, val_expr, known_cols, ref_stmt)
        if isinstance(target, ArrayAccess):
            self._update_known_col_on_array_assign(target, val_expr, known_cols)
            return self._copy_stmt_meta([ArrayAssignment(target=target, value=val_expr)], ref_stmt)
        if isinstance(target, AttributeAccess):
            return self._copy_stmt_meta([AttributeAssignment(target=target, value=val_expr)], ref_stmt)
        if isinstance(target, str):
            target = Variable(target)
        if isinstance(target, Variable):
            self._update_known_col_on_assign(target.name, val_expr, known_cols)
            return self._copy_stmt_meta([AssignmentStatement(variable=target, value=val_expr)], ref_stmt)
        return []

    def _normalize_unpack_target(self, target: Any) -> Any:
        """Normalize raw string targets inside unpack target trees into `Variable` nodes."""
        if isinstance(target, str):
            return Variable(target)
        if isinstance(target, StarredArg):
            return StarredArg(value=self._normalize_unpack_target(target.value))
        if isinstance(target, list):
            return [self._normalize_unpack_target(t) for t in target]
        if isinstance(target, TupleLiteral):
            return TupleLiteral(elements=[self._normalize_unpack_target(t) for t in target.elements])
        if isinstance(target, ArrayLiteral):
            return ArrayLiteral(elements=[self._normalize_unpack_target(t) for t in target.elements])
        return target

    def _dedup_duplicate_underscore_targets(self, targets: List[Any]) -> List[Any]:
        """
        If `_` appears multiple times in the same unpack target list (e.g. `_, age, _ = ...`),
        rename earlier `_` occurrences to unique `_ign_N` so they don't collide in type with later `_`.
        """
        underscore_positions = [
            i for i, t in enumerate(targets)
            if (isinstance(t, Variable) and t.name == '_')
            or (isinstance(t, StarredArg) and isinstance(t.value, Variable) and t.value.name == '_')
        ]
        if len(underscore_positions) <= 1:
            return targets
        new_targets = list(targets)
        for idx in underscore_positions[:-1]:
            ign_var = Variable(self._next_temp('_ign'))
            if isinstance(new_targets[idx], StarredArg):
                new_targets[idx] = StarredArg(value=ign_var)
            else:
                new_targets[idx] = ign_var
        return new_targets

    def _prepare_static_unpack_elements(
        self,
        targets: List[Any],
        static_elems: List[Any],
        out_stmts: List[Statement],
        known_cols: Dict[str, Any],
    ) -> List[Any]:
        """
        Prepare static RHS elements for unpacking, emitting temporary assignments
        when any RHS expression references one of the LHS target variables (e.g. `a, b = b, a`).
        """
        all_target_names = self._extract_target_var_names(targets)
        needs_temps = any(
            not isinstance(e, (int, float, str, bool, BooleanLiteral, FloatLiteral))
            and any(self._expr_mentions_var(e, tn) for tn in all_target_names)
            for e in static_elems
        )
        if not needs_temps:
            return [copy.deepcopy(e) for e in static_elems]

        eval_elems: List[Any] = []
        for e in static_elems:
            if isinstance(e, (int, float, str, bool, BooleanLiteral, FloatLiteral)):
                eval_elems.append(copy.deepcopy(e))
            else:
                tmp_n = self._next_temp('_up_tmp')
                out_stmts.append(AssignmentStatement(variable=Variable(tmp_n), value=copy.deepcopy(e)))
                self._update_known_col_on_assign(tmp_n, e, known_cols)
                eval_elems.append(Variable(tmp_n))
        return eval_elems

    def _desugar_unpack_assignment(
        self,
        targets: List[Any],
        value: Any,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> List[Statement]:
        """
        Lower `UnpackAssignment` for both statically known sequences and dynamic runtime
        sequences, supporting starred targets (`a, *b, c = seq`) and `ValueError` checks.
        """
        targets = [self._normalize_unpack_target(t) for t in targets]
        star_indices = [i for i, t in enumerate(targets) if isinstance(t, StarredArg)]
        if len(star_indices) > 1:
            err = SyntaxError("multiple starred expressions in assignment")
            if ref_stmt:
                err.line_num = getattr(ref_stmt, 'line_num', 0)
                err.source_line = getattr(ref_stmt, 'source_line', '')
            raise err

        targets = self._dedup_duplicate_underscore_targets(targets)
        pre_stmts, val_expr = self._desugar_expr(value, known_cols, ref_stmt)
        static_elems = self._extract_static_elements(val_expr, known_cols)

        if static_elems is not None:
            out_stmts: List[Statement] = list(pre_stmts)
            if not star_indices:
                if len(static_elems) != len(targets):
                    msg = (
                        f"not enough values to unpack (expected {len(targets)}, got {len(static_elems)})"
                        if len(static_elems) < len(targets)
                        else f"too many values to unpack (expected {len(targets)})"
                    )
                    out_stmts.append(
                        RaiseStatement(exception=msg, exc_type_id=10, exc_class_name='ValueError')
                    )
                    return self._copy_stmt_meta(out_stmts, ref_stmt)

                eval_elems = self._prepare_static_unpack_elements(targets, static_elems, out_stmts, known_cols)
                for t, elem in zip(targets, eval_elems):
                    out_stmts.extend(self._assign_unpack_target(t, elem, known_cols, ref_stmt))
                return self._copy_stmt_meta(out_stmts, ref_stmt)
            else:
                star_idx = star_indices[0]
                n_before = star_idx
                n_after = len(targets) - star_idx - 1
                if len(static_elems) < n_before + n_after:
                    msg = f"not enough values to unpack (expected at least {n_before + n_after}, got {len(static_elems)})"
                    out_stmts.append(
                        RaiseStatement(exception=msg, exc_type_id=10, exc_class_name='ValueError')
                    )
                    return self._copy_stmt_meta(out_stmts, ref_stmt)

                eval_elems = self._prepare_static_unpack_elements(targets, static_elems, out_stmts, known_cols)
                for i in range(n_before):
                    out_stmts.extend(self._assign_unpack_target(targets[i], eval_elems[i], known_cols, ref_stmt))

                mid_end = len(eval_elems) - n_after if n_after > 0 else len(eval_elems)
                star_slice = [copy.deepcopy(x) for x in eval_elems[n_before:mid_end]]
                star_target = targets[star_idx].value
                out_stmts.extend(
                    self._assign_unpack_target(star_target, ArrayLiteral(elements=star_slice), known_cols, ref_stmt)
                )

                for j in range(n_after):
                    elem = eval_elems[len(eval_elems) - n_after + j]
                    out_stmts.extend(
                        self._assign_unpack_target(targets[star_idx + 1 + j], elem, known_cols, ref_stmt)
                    )
                return self._copy_stmt_meta(out_stmts, ref_stmt)

        # Dynamic runtime sequence unpacking
        unpack_var = self._next_temp('_unpack')
        out_stmts = list(pre_stmts)
        out_stmts.append(AssignmentStatement(variable=Variable(unpack_var), value=val_expr))
        len_call = FunctionCall(module=None, function='len', args=[Variable(unpack_var)])

        if not star_indices:
            cond = Condition(left=len_call, operator='!=', right=len(targets))
            raise_s = RaiseStatement(
                exception=f"ValueError: unpack expected {len(targets)} values",
                exc_type_id=10,
                exc_class_name='ValueError',
            )
            out_stmts.append(IfStatement(condition=cond, body=[raise_s], else_body=None))
            for i, t in enumerate(targets):
                out_stmts.extend(
                    self._assign_unpack_target(t, ArrayAccess(array=unpack_var, index=i), known_cols, ref_stmt)
                )
        else:
            star_idx = star_indices[0]
            n_before = star_idx
            n_after = len(targets) - star_idx - 1
            if n_before + n_after > 0:
                cond = Condition(left=len_call, operator='<', right=n_before + n_after)
                raise_s = RaiseStatement(
                    exception=f"ValueError: not enough values to unpack (expected at least {n_before + n_after})",
                    exc_type_id=10,
                    exc_class_name='ValueError',
                )
                out_stmts.append(IfStatement(condition=cond, body=[raise_s], else_body=None))
            for i in range(n_before):
                out_stmts.extend(
                    self._assign_unpack_target(targets[i], ArrayAccess(array=unpack_var, index=i), known_cols, ref_stmt)
                )
            stop_expr = Expression(copy.deepcopy(len_call), '-', n_after) if n_after > 0 else None
            slice_node = SliceExpr(object=Variable(unpack_var), start=n_before, stop=stop_expr, step=1)
            out_stmts.extend(
                self._assign_unpack_target(targets[star_idx].value, slice_node, known_cols, ref_stmt)
            )
            for j in range(n_after):
                neg_idx = -(n_after - j)
                out_stmts.extend(
                    self._assign_unpack_target(
                        targets[star_idx + 1 + j],
                        ArrayAccess(array=unpack_var, index=neg_idx),
                        known_cols,
                        ref_stmt,
                    )
                )
        return self._copy_stmt_meta(out_stmts, ref_stmt)

    def _ensure_indexable_seq_var(
        self,
        expr: Any,
        prefix: str,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> Tuple[List[Statement], Variable]:
        """
        Desugar `expr` and ensure the resulting sequence is bound to an indexable `Variable`.
        Static sets and dicts are converted to `ArrayLiteral` of their elements/keys.
        """
        pre, des_expr = self._desugar_expr(expr, known_cols, ref_stmt)
        if isinstance(des_expr, Variable):
            col = known_cols.get(des_expr.name)
            if isinstance(col, (SetLiteral, DictLiteral)):
                elems = self._extract_static_elements(col, known_cols) or []
                seq_v = self._next_temp(prefix)
                arr_lit = ArrayLiteral(elements=elems)
                known_cols[seq_v] = arr_lit
                pre.append(AssignmentStatement(variable=Variable(seq_v), value=arr_lit))
                return pre, Variable(seq_v)
            return pre, des_expr
        if isinstance(des_expr, (SetLiteral, DictLiteral)):
            elems = self._extract_static_elements(des_expr, known_cols) or []
            des_expr = ArrayLiteral(elements=elems)
        seq_v = self._next_temp(prefix)
        self._update_known_col_on_assign(seq_v, des_expr, known_cols)
        pre.append(AssignmentStatement(variable=Variable(seq_v), value=des_expr))
        return pre, Variable(seq_v)

    # =========================================================================
    # Comprehension Lowering
    # =========================================================================

    def _rename_target_vars_in_target(self, target: Any, var_map: Dict[str, str]) -> Any:
        """Rename comprehension target variables to fresh `_cvar_*` temporaries and populate `var_map`."""
        if isinstance(target, Variable):
            fresh = self._next_temp(f"_cvar_{target.name}")
            var_map[target.name] = fresh
            return Variable(fresh)
        if isinstance(target, str):
            fresh = self._next_temp(f"_cvar_{target}")
            var_map[target] = fresh
            return Variable(fresh)
        if isinstance(target, StarredArg):
            return StarredArg(value=self._rename_target_vars_in_target(target.value, var_map))
        if isinstance(target, TupleLiteral):
            return TupleLiteral(elements=[self._rename_target_vars_in_target(e, var_map) for e in target.elements])
        if isinstance(target, ArrayLiteral):
            return ArrayLiteral(elements=[self._rename_target_vars_in_target(e, var_map) for e in target.elements])
        if isinstance(target, list):
            return [self._rename_target_vars_in_target(e, var_map) for e in target]
        return target

    def _rename_comprehension_clauses(
        self,
        clauses: Optional[List[CompClause]],
    ) -> Tuple[List[CompClause], Dict[str, str]]:
        """
        Apply comprehension scope hygiene across `clauses` from left to right so each
        clause's iterable sees prior clause bindings while its target introduces fresh temporaries.
        """
        var_map: Dict[str, str] = {}
        renamed_clauses: List[CompClause] = []
        for cl in (clauses or []):
            new_iter = self._rewrite_vars_and_lambdas(copy.deepcopy(cl.iterable), var_map, {})
            new_target = self._rename_target_vars_in_target(copy.deepcopy(cl.target), var_map)
            new_conds = [
                self._rewrite_vars_and_lambdas(copy.deepcopy(c), var_map, {})
                for c in (cl.conditions or [])
            ]
            renamed_clauses.append(CompClause(target=new_target, iterable=new_iter, conditions=new_conds))
        return renamed_clauses, var_map

    def _build_comp_append_stmts(
        self,
        comp_var: str,
        add_method: str,
        elem_expr: Any,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> List[Statement]:
        """Build the innermost statement(s) that append/add `elem_expr` to `comp_var`."""
        if isinstance(elem_expr, TernaryExpr):
            c_pre, c_node = self._desugar_condition_expr(elem_expr.condition, known_cols, ref_stmt)
            t_stmts = self._build_comp_append_stmts(comp_var, add_method, elem_expr.true_expr, known_cols, ref_stmt)
            f_stmts = self._build_comp_append_stmts(comp_var, add_method, elem_expr.false_expr, known_cols, ref_stmt)
            return c_pre + [IfStatement(condition=c_node, body=t_stmts, else_body=f_stmts)]
        e_pre, e_val = self._desugar_expr(elem_expr, known_cols, ref_stmt)
        return e_pre + [MethodCallExpr(object=Variable(comp_var), method_name=add_method, args=[e_val])]

    def _emit_comprehension_clauses(
        self,
        clauses: List[CompClause],
        innermost_body: List[Statement],
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> List[Statement]:
        """Wrap `innermost_body` in nested `IfStatement` filters and lowered `ForStatement` clauses."""
        body = innermost_body
        for clause in reversed(clauses):
            for cond in reversed(clause.conditions or []):
                c_pre, c_node = self._desugar_condition_expr(cond, known_cols, ref_stmt)
                body = c_pre + [IfStatement(condition=c_node, body=body, else_body=None)]
            iter_pre, iter_val = self._desugar_expr(clause.iterable, known_cols, ref_stmt)
            if isinstance(iter_val, FunctionCall) and iter_val.module is None and iter_val.function == 'range':
                r_args = iter_val.args or []
                if len(r_args) == 1:
                    start, end, step = 0, r_args[0], 1
                elif len(r_args) == 2:
                    start, end, step = r_args[0], r_args[1], 1
                else:
                    start, end, step = r_args[0], r_args[1], r_args[2]
                for_stmt = ForStatement(
                    variable=clause.target,
                    start=start,
                    end=end,
                    step=step,
                    body=body,
                    iterable=None,
                )
            else:
                for_stmt = ForStatement(
                    variable=clause.target,
                    start=None,
                    end=None,
                    step=None,
                    body=body,
                    iterable=iter_val,
                )
            body = iter_pre + self._desugar_for_statement(for_stmt, known_cols, ref_stmt)
        return body

    # Maintain backward compatibility with callers referencing `_wrap_clauses_loop`
    _wrap_clauses_loop = _emit_comprehension_clauses

    def _desugar_list_comp(
        self,
        node: ListComp,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> Tuple[List[Statement], Any]:
        """Lower `ListComp` (including `list`, `set`, `tuple`, and `frozenset` comprehensions)."""
        comp_var = self._next_temp('_comp')
        comp_type = getattr(node, 'comp_type', 'list')
        is_set_like = comp_type in ('set', 'frozenset')
        add_method = 'add' if is_set_like else 'append'

        renamed_clauses, var_map = self._rename_comprehension_clauses(node.clauses)
        renamed_elem = self._rewrite_vars_and_lambdas(copy.deepcopy(node.element), var_map, {})
        comp_cols = copy.deepcopy(known_cols)
        inner_body = self._build_comp_append_stmts(comp_var, add_method, renamed_elem, comp_cols, ref_stmt)
        loop_stmts = self._emit_comprehension_clauses(renamed_clauses, inner_body, comp_cols, ref_stmt)

        init_lit = SetLiteral(elements=[]) if is_set_like else ArrayLiteral(elements=[])
        init_stmt = AssignmentStatement(variable=Variable(comp_var), value=init_lit)
        pre_stmts = self._copy_stmt_meta([init_stmt] + loop_stmts, ref_stmt)

        if comp_type == 'tuple':
            res_expr: Any = FunctionCall(module=None, function='tuple', args=[Variable(comp_var)])
        elif comp_type == 'frozenset':
            res_expr = FunctionCall(module=None, function='frozenset', args=[Variable(comp_var)])
        else:
            res_expr = Variable(comp_var)
        return pre_stmts, res_expr

    def _desugar_dict_comp(
        self,
        node: DictComp,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> Tuple[List[Statement], Any]:
        """Lower `DictComp` (`{k: v for ...}`) into dict initialization + loop assignments."""
        dcomp_var = self._next_temp('_dcomp')
        renamed_clauses, var_map = self._rename_comprehension_clauses(node.clauses)

        renamed_key = self._rewrite_vars_and_lambdas(copy.deepcopy(node.key), var_map, {})
        renamed_val = self._rewrite_vars_and_lambdas(copy.deepcopy(node.value), var_map, {})
        comp_cols = copy.deepcopy(known_cols)
        k_pre, k_val = self._desugar_expr(renamed_key, comp_cols, ref_stmt)
        v_pre, v_val = self._desugar_expr(renamed_val, comp_cols, ref_stmt)
        inner_body = k_pre + v_pre + [
            ArrayAssignment(target=ArrayAccess(array=dcomp_var, index=k_val), value=v_val)
        ]
        loop_stmts = self._emit_comprehension_clauses(renamed_clauses, inner_body, comp_cols, ref_stmt)
        init_stmt = AssignmentStatement(variable=Variable(dcomp_var), value=DictLiteral(keys=[], values=[]))
        pre_stmts = self._copy_stmt_meta([init_stmt] + loop_stmts, ref_stmt)
        return pre_stmts, Variable(dcomp_var)

    # =========================================================================
    # For-Loop Lowering & Deduplicated Loop Helpers
    # =========================================================================

    def _assign_loop_target_vars(
        self,
        target: Any,
        value_or_targets: Any = None,
        value_exprs: Any = None,
        *,
        pack_as_tuple: Optional[bool] = None,
    ) -> List[Statement]:
        """
        Build loop-header statements assigning iteration value(s) to the loop target(s).

        Supports both calling conventions:
        1. `_assign_loop_target_vars(target, value_exprs)` (2-argument form)
        2. `_assign_loop_target_vars(loop_var, targets_list, value_exprs)` (3-argument form)

        When `value_exprs` is a list of component expressions (e.g. `[idx_val, elem_val]` for
        `enumerate`, or per-sequence `ArrayAccess` nodes for `zip` / 2D column unrolling):
        - If the target is a non-starred multi-target list of matching arity, assigns each
          target directly from its component expression (`AssignmentStatement` for `Variable`,
          `UnpackAssignment` for nested targets).
        - Otherwise packs the components into a `TupleLiteral` and emits either
          `UnpackAssignment` (for multi-target / starred unpacking) or `AssignmentStatement`
          (for a single loop variable).

        When `value_exprs` is a single expression (or `pack_as_tuple=False`, e.g. `dict.values()`
        or `reversed(seq)`):
        - Emits `UnpackAssignment(targets=targets_list, value=val)` when unpacking into multiple
          targets, or `AssignmentStatement(variable=loop_var, value=val)` for a single variable.
        """
        if value_exprs is None:
            # 2-argument call: `_assign_loop_target_vars(target, value_exprs)`
            actual_val = value_or_targets
            if isinstance(target, list):
                targets_list: Optional[List[Any]] = [self._normalize_unpack_target(t) for t in target]
                loop_var: Any = None
            elif isinstance(target, (TupleLiteral, ArrayLiteral)):
                targets_list = [self._normalize_unpack_target(t) for t in target.elements]
                loop_var = None
            else:
                targets_list = None
                loop_var = Variable(target) if isinstance(target, str) else target
        else:
            # 3-argument call: `_assign_loop_target_vars(loop_var, targets_list, value_exprs)`
            loop_var = Variable(target) if isinstance(target, str) else target
            targets_list = value_or_targets
            actual_val = value_exprs

        is_multi_component = isinstance(actual_val, list) if pack_as_tuple is None else bool(pack_as_tuple)

        if is_multi_component:
            components = list(actual_val) if isinstance(actual_val, (list, tuple)) else [actual_val]
            if (
                targets_list is not None
                and len(targets_list) == len(components)
                and not any(isinstance(t, StarredArg) for t in targets_list)
            ):
                head_stmts: List[Statement] = []
                for t, comp in zip(targets_list, components):
                    t_norm = self._normalize_unpack_target(t)
                    if isinstance(t_norm, Variable):
                        head_stmts.append(AssignmentStatement(variable=t_norm, value=comp))
                    else:
                        head_stmts.append(UnpackAssignment(targets=[t_norm], value=comp))
                return head_stmts

            tuple_val = TupleLiteral(elements=components)
            if targets_list is not None:
                return [UnpackAssignment(targets=targets_list, value=tuple_val)]
            return [AssignmentStatement(variable=loop_var, value=tuple_val)]

        # Single value expression (e.g. `dict.values()`, `reversed(seq)`)
        if targets_list is not None:
            return [UnpackAssignment(targets=targets_list, value=actual_val)]
        return [AssignmentStatement(variable=loop_var, value=actual_val)]

    def _build_indexed_while_loop(
        self,
        idx_var: Union[str, Variable],
        start_expr: Any,
        end_expr: Any,
        step_expr: Any = 1,
        head_stmts: Optional[List[Statement]] = None,
        body_stmts: Optional[List[Statement]] = None,
        known_cols: Optional[Dict[str, Any]] = None,
        ref_stmt: Optional[Statement] = None,
        else_body: Optional[List[Statement]] = None,
        use_while: bool = False,
    ) -> List[Statement]:
        """
        Construct and desugar an indexed iteration loop over `idx_var` from `start_expr`
        to `end_expr` with step `step_expr`, prepending `head_stmts` to `body_stmts`.

        By default (`use_while=False`), lowers through a range-style `ForStatement`
        (`iterable=None`), which compiles to an indexed loop in codegen while preserving
        `continue` step-target semantics. If `use_while=True`, emits an explicit
        index initialization `AssignmentStatement` followed by a `WhileStatement`.
        """
        idx_v = Variable(idx_var) if isinstance(idx_var, str) else idx_var
        full_body = list(head_stmts or []) + list(body_stmts or [])
        cols = known_cols if known_cols is not None else {}

        if use_while:
            is_negative_step = isinstance(step_expr, int) and not isinstance(step_expr, bool) and step_expr < 0
            if is_negative_step:
                if isinstance(end_expr, int) and not isinstance(end_expr, bool) and end_expr == -1:
                    cond = Condition(left=idx_v, operator='>=', right=0)
                else:
                    cond = Condition(left=idx_v, operator='>', right=end_expr)
                step_stmt = AssignmentStatement(
                    variable=idx_v,
                    value=Expression(left=idx_v, operator='-', right=-step_expr),
                )
            else:
                cond = Condition(left=idx_v, operator='<', right=end_expr)
                step_stmt = AssignmentStatement(
                    variable=idx_v,
                    value=Expression(left=idx_v, operator='+', right=step_expr),
                )
            init_stmt = AssignmentStatement(variable=idx_v, value=start_expr)
            while_stmt = WhileStatement(
                condition=cond,
                body=full_body + [step_stmt],
                else_body=else_body,
            )
            stmts: List[Statement] = [init_stmt, while_stmt]
            return self._copy_stmt_meta(
                self._desugar_collections_in_stmts(stmts, cols),
                ref_stmt,
            )

        indexed_for = ForStatement(
            variable=idx_v,
            start=start_expr,
            end=end_expr,
            step=step_expr,
            body=full_body,
            iterable=None,
            else_body=else_body,
        )
        return self._desugar_for_statement(indexed_for, cols, ref_stmt)

    def _desugar_for_statement(
        self,
        stmt: ForStatement,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> List[Statement]:
        """
        Lower `ForStatement` constructs, including:
        - Range-based loops (`stmt.iterable is None`)
        - Dictionary views (`d.keys()`, `d.values()`, `d.items()`)
        - `zip(...)` and `zip(*pairs)`
        - `enumerate(seq, [start])`
        - `reversed(seq)` on both statically known sequences and runtime arrays
          (iterating from `len(seq) - 1` down to `0`)
        - Multi-target tuple unpacking (static 2D column unrolling and dynamic unpacking)
        """
        stmt = copy.deepcopy(stmt)
        ref = ref_stmt or stmt

        # Invalidate collections modified in loop body before desugaring body
        modified_in_loop = self._collect_modified_collections(stmt.body)
        if getattr(stmt, 'else_body', None):
            modified_in_loop |= self._collect_modified_collections(stmt.else_body)

        if isinstance(stmt.variable, str):
            stmt.variable = Variable(stmt.variable)

        targets_list: Optional[List[Any]] = None
        if isinstance(stmt.variable, list):
            targets_list = [self._normalize_unpack_target(t) for t in stmt.variable]
        elif isinstance(stmt.variable, (TupleLiteral, ArrayLiteral)):
            targets_list = [self._normalize_unpack_target(t) for t in stmt.variable.elements]

        # Range-based for loop (stmt.iterable is None)
        if getattr(stmt, 'iterable', None) is None:
            s_pre, stmt.start = self._desugar_expr(stmt.start, known_cols, ref)
            e_pre, stmt.end = self._desugar_expr(stmt.end, known_cols, ref)
            st_pre, stmt.step = self._desugar_expr(stmt.step, known_cols, ref)
            for m_var in modified_in_loop:
                self._clear_var_meta(m_var, known_cols)
            if isinstance(stmt.variable, Variable):
                self._clear_var_meta(stmt.variable.name, known_cols)
            stmt.body = self._desugar_collections_in_stmts(stmt.body, copy.deepcopy(known_cols))
            if getattr(stmt, 'else_body', None):
                stmt.else_body = self._desugar_collections_in_stmts(stmt.else_body, copy.deepcopy(known_cols))
            return self._copy_stmt_meta(s_pre + e_pre + st_pre + [stmt], ref)

        raw_iter = stmt.iterable

        # 1. `for ... in d.items():` / `d.keys()` / `d.values()`
        if (
            isinstance(raw_iter, MethodCallExpr)
            and not raw_iter.args
            and raw_iter.method_name in ('items', 'keys', 'values')
        ):
            obj_pre, obj_expr = self._desugar_expr(raw_iter.object, known_cols, ref)
            if isinstance(obj_expr, Variable):
                dict_var = obj_expr
            else:
                d_tmp = self._next_temp('_dict_iter')
                self._update_known_col_on_assign(d_tmp, obj_expr, known_cols)
                obj_pre.append(AssignmentStatement(variable=Variable(d_tmp), value=obj_expr))
                dict_var = Variable(d_tmp)

            if raw_iter.method_name == 'keys':
                stmt.iterable = dict_var
                return obj_pre + self._desugar_for_statement(stmt, known_cols, ref)

            if raw_iter.method_name == 'values':
                k_var = Variable(self._next_temp('_k'))
                val_access = ArrayAccess(array=dict_var.name, index=k_var)
                head_stmts = self._assign_loop_target_vars(
                    stmt.variable,
                    targets_list,
                    val_access,
                    pack_as_tuple=False,
                )
                stmt.variable = k_var
                stmt.iterable = dict_var
                stmt.body = head_stmts + list(stmt.body)
                return obj_pre + self._desugar_for_statement(stmt, known_cols, ref)

            if raw_iter.method_name == 'items':
                if (
                    targets_list is not None
                    and len(targets_list) == 2
                    and not any(isinstance(t, StarredArg) for t in targets_list)
                ):
                    k_target, v_target = targets_list[0], targets_list[1]
                    if isinstance(k_target, Variable):
                        k_var = k_target
                        k_assigns: List[Statement] = []
                    else:
                        k_var = Variable(self._next_temp('_k'))
                        k_assigns = [UnpackAssignment(targets=[k_target], value=k_var)]
                    val_access = ArrayAccess(array=dict_var.name, index=k_var)
                    v_assigns = self._assign_loop_target_vars(
                        v_target,
                        None if isinstance(v_target, Variable) else [v_target],
                        val_access,
                        pack_as_tuple=False,
                    )
                    stmt.variable = k_var
                    stmt.iterable = dict_var
                    stmt.body = k_assigns + v_assigns + list(stmt.body)
                    return obj_pre + self._desugar_for_statement(stmt, known_cols, ref)
                else:
                    k_var = Variable(self._next_temp('_k'))
                    val_access = ArrayAccess(array=dict_var.name, index=k_var)
                    head_stmts = self._assign_loop_target_vars(
                        stmt.variable,
                        targets_list,
                        [k_var, val_access],
                        pack_as_tuple=True,
                    )
                    stmt.variable = k_var
                    stmt.iterable = dict_var
                    stmt.body = head_stmts + list(stmt.body)
                    return obj_pre + self._desugar_for_statement(stmt, known_cols, ref)

        # 2. `for ... in zip(...):`
        if isinstance(raw_iter, FunctionCall) and raw_iter.module is None and raw_iter.function == 'zip':
            zip_args = raw_iter.args or []
            if not zip_args:
                if getattr(stmt, 'else_body', None):
                    return self._desugar_collections_in_stmts(stmt.else_body, known_cols)
                return []
            # `for ... in zip(*pairs):`
            if len(zip_args) == 1 and isinstance(zip_args[0], StarredArg):
                z_pre, z_val = self._desugar_expr(raw_iter, known_cols, ref)
                stmt.iterable = z_val
                return z_pre + self._desugar_for_statement(stmt, known_cols, ref)

            pre_stmts: List[Statement] = []
            seq_vars: List[Variable] = []
            for za in zip_args:
                z_pre, sv = self._ensure_indexable_seq_var(za, '_zseq', known_cols, ref)
                pre_stmts.extend(z_pre)
                seq_vars.append(sv)

            zip_len_var = self._next_temp('_zip_len')
            if len(seq_vars) == 1:
                len_expr: Any = FunctionCall(module=None, function='len', args=[seq_vars[0]])
            else:
                len_expr = FunctionCall(
                    module=None,
                    function='min',
                    args=[FunctionCall(module=None, function='len', args=[sv]) for sv in seq_vars],
                )
            pre_stmts.append(AssignmentStatement(variable=Variable(zip_len_var), value=len_expr))

            zi_var = self._next_temp('_zi')
            elem_accesses = [ArrayAccess(array=sv.name, index=Variable(zi_var)) for sv in seq_vars]
            head_stmts = self._assign_loop_target_vars(
                stmt.variable,
                targets_list,
                elem_accesses,
                pack_as_tuple=True,
            )
            loop_stmts = self._build_indexed_while_loop(
                idx_var=zi_var,
                start_expr=0,
                end_expr=Variable(zip_len_var),
                step_expr=1,
                head_stmts=head_stmts,
                body_stmts=list(stmt.body),
                known_cols=known_cols,
                ref_stmt=ref,
                else_body=getattr(stmt, 'else_body', None),
            )
            return self._copy_stmt_meta(pre_stmts + loop_stmts, ref)

        # 3. `for ... in enumerate(seq, [start]):`
        if (
            isinstance(raw_iter, FunctionCall)
            and raw_iter.module is None
            and raw_iter.function == 'enumerate'
            and (raw_iter.args or [])
        ):
            enum_args = raw_iter.args
            pre_stmts, seq_var = self._ensure_indexable_seq_var(enum_args[0], '_eseq', known_cols, ref)
            start_expr: Any = 0
            if len(enum_args) >= 2:
                raw_start = (
                    enum_args[1].value
                    if isinstance(enum_args[1], KeywordArgument) and enum_args[1].name == 'start'
                    else enum_args[1]
                )
                st_pre, start_expr = self._desugar_expr(raw_start, known_cols, ref)
                pre_stmts.extend(st_pre)

            ei_var = self._next_temp('_ei')
            idx_val: Any = (
                Variable(ei_var)
                if (isinstance(start_expr, int) and not isinstance(start_expr, bool) and start_expr == 0)
                else Expression(Variable(ei_var), '+', start_expr)
            )
            elem_val = ArrayAccess(array=seq_var.name, index=Variable(ei_var))
            head_stmts = self._assign_loop_target_vars(
                stmt.variable,
                targets_list,
                [idx_val, elem_val],
                pack_as_tuple=True,
            )
            loop_stmts = self._build_indexed_while_loop(
                idx_var=ei_var,
                start_expr=0,
                end_expr=FunctionCall(module=None, function='len', args=[seq_var]),
                step_expr=1,
                head_stmts=head_stmts,
                body_stmts=list(stmt.body),
                known_cols=known_cols,
                ref_stmt=ref,
                else_body=getattr(stmt, 'else_body', None),
            )
            return self._copy_stmt_meta(pre_stmts + loop_stmts, ref)

        # 4. `for ... in reversed(seq):` (both static sequences and runtime arrays)
        if (
            isinstance(raw_iter, FunctionCall)
            and raw_iter.module is None
            and raw_iter.function == 'reversed'
            and len(raw_iter.args or []) == 1
        ):
            rev_arg = raw_iter.args[0]
            arg_modified = isinstance(rev_arg, Variable) and rev_arg.name in modified_in_loop
            static_elems = None if arg_modified else self._extract_static_elements(raw_iter, known_cols)
            if static_elems is not None:
                r_pre, _ = self._desugar_expr(rev_arg, known_cols, ref)
                if not static_elems:
                    if getattr(stmt, 'else_body', None):
                        return self._copy_stmt_meta(
                            r_pre + self._desugar_collections_in_stmts(stmt.else_body, known_cols),
                            ref,
                        )
                    return self._copy_stmt_meta(r_pre, ref)
                stmt.iterable = ArrayLiteral(elements=[copy.deepcopy(e) for e in static_elems])
                return self._copy_stmt_meta(
                    r_pre + self._desugar_for_statement(stmt, known_cols, ref),
                    ref,
                )

            pre_stmts, seq_var = self._ensure_indexable_seq_var(rev_arg, '_rseq', known_cols, ref)
            ri_var = self._next_temp('_ri')
            start_expr = Expression(
                left=FunctionCall(module=None, function='len', args=[seq_var]),
                operator='-',
                right=1,
            )
            elem_val = ArrayAccess(array=seq_var.name, index=Variable(ri_var))
            head_stmts = self._assign_loop_target_vars(
                stmt.variable,
                targets_list,
                elem_val,
                pack_as_tuple=False,
            )
            loop_stmts = self._build_indexed_while_loop(
                idx_var=ri_var,
                start_expr=start_expr,
                end_expr=-1,
                step_expr=-1,
                head_stmts=head_stmts,
                body_stmts=list(stmt.body),
                known_cols=known_cols,
                ref_stmt=ref,
                else_body=getattr(stmt, 'else_body', None),
            )
            return self._copy_stmt_meta(pre_stmts + loop_stmts, ref)

        # Desugar iterable expression
        iter_pre, new_iter = self._desugar_expr(raw_iter, known_cols, ref)
        stmt.iterable = new_iter

        # 5. Multi-target unpacking in ForStatement (`for a, b in pairs:`)
        if targets_list is not None:
            # Check if iterating over a known 2D sequence of uniform-length rows (e.g. `people = [("Tom", 29), ("Bob", 33)]`)
            static_rows = self._extract_static_elements(new_iter, known_cols)
            if static_rows is not None and static_rows and not any(isinstance(t, StarredArg) for t in targets_list):
                parsed_rows = [self._extract_static_elements(r, known_cols) for r in static_rows]
                if all(r is not None and len(r) == len(targets_list) for r in parsed_rows):
                    col_vars: List[Variable] = []
                    for c_idx in range(len(targets_list)):
                        col_name = self._next_temp('_col')
                        col_lit = ArrayLiteral(elements=[copy.deepcopy(r[c_idx]) for r in parsed_rows])
                        known_cols[col_name] = col_lit
                        iter_pre.append(AssignmentStatement(variable=Variable(col_name), value=col_lit))
                        col_vars.append(Variable(col_name))
                    zi_var = self._next_temp('_zi')
                    col_accesses = [ArrayAccess(array=cv.name, index=Variable(zi_var)) for cv in col_vars]
                    head_stmts = self._assign_loop_target_vars(
                        stmt.variable,
                        targets_list,
                        col_accesses,
                        pack_as_tuple=True,
                    )
                    loop_stmts = self._build_indexed_while_loop(
                        idx_var=zi_var,
                        start_expr=0,
                        end_expr=len(parsed_rows),
                        step_expr=1,
                        head_stmts=head_stmts,
                        body_stmts=list(stmt.body),
                        known_cols=known_cols,
                        ref_stmt=ref,
                        else_body=getattr(stmt, 'else_body', None),
                    )
                    return self._copy_stmt_meta(iter_pre + loop_stmts, ref)

            for_item_var = self._next_temp('_for_item')
            stmt.variable = Variable(for_item_var)
            unpack_stmt = UnpackAssignment(targets=targets_list, value=Variable(for_item_var))
            stmt.body = [unpack_stmt] + list(stmt.body)

        for m_var in modified_in_loop:
            self._clear_var_meta(m_var, known_cols)
        for tn in self._extract_target_var_names(stmt.variable):
            self._clear_var_meta(tn, known_cols)

        stmt.body = self._desugar_collections_in_stmts(stmt.body, copy.deepcopy(known_cols))
        if getattr(stmt, 'else_body', None):
            stmt.else_body = self._desugar_collections_in_stmts(stmt.else_body, copy.deepcopy(known_cols))
        return self._copy_stmt_meta(iter_pre + [stmt], ref)
