# tensorlang/frontend/preprocessor/namespacer.py
import copy
from typing import Any, Dict, List, Optional, Set, Tuple
from tensorlang.ast import (
    Expression, Variable, FunctionCall, AttributeAccess, ObjectInstantiation,
    MethodCallExpr, ModuleAttribute, AssignmentStatement, FunctionDefStatement,
    ClassDefStatement, AttributeAssignment
)
from tensorlang.runtime import registry
from .ast_namespacer import (
    _FullASTTransformer,
    NamespaceTransformer as _BaseNamespaceTransformer,
    CallRewriteTransformer as _BaseCallRewriteTransformer,
)


def _add_offset(base_off: Any, delta: int) -> Any:
    if delta == 0:
        return copy.deepcopy(base_off)
    if isinstance(base_off, int) and not isinstance(base_off, bool):
        return base_off + delta
    return Expression(copy.deepcopy(base_off), '+', delta)


def _make_struct_read(seg_expr: Any, base_off: Any, foff: int, fsz: int) -> FunctionCall:
    off_expr = _add_offset(base_off, foff)
    if fsz == 1:
        fn = 'read8'
    elif fsz == 4 and registry.is_registered('mem', 'read32'):
        fn = 'read32'
    else:
        fn = 'read16'
    return FunctionCall(module='mem', function=fn, args=[copy.deepcopy(seg_expr), off_expr])


def _make_struct_writes(seg_expr: Any, base_off: Any, foff: int, fsz: int, val_expr: Any) -> List[FunctionCall]:
    off_lo = _add_offset(base_off, foff)
    if fsz == 1:
        return [FunctionCall(module='mem', function='write8', args=[copy.deepcopy(seg_expr), off_lo, val_expr])]
    if fsz == 4:
        if registry.is_registered('mem', 'write32'):
            return [FunctionCall(module='mem', function='write32', args=[copy.deepcopy(seg_expr), off_lo, val_expr])]
        off_hi = _add_offset(base_off, foff + 2)
        if isinstance(val_expr, int) and not isinstance(val_expr, bool):
            lo_val: Any = val_expr & 0xFFFF
            hi_val: Any = (val_expr >> 16) & 0xFFFF
        else:
            lo_val = Expression(val_expr, '&', 0xFFFF)
            hi_val = Expression(Expression(copy.deepcopy(val_expr), '>>', 16), '&', 0xFFFF)
        return [
            FunctionCall(module='mem', function='write16', args=[copy.deepcopy(seg_expr), off_lo, lo_val]),
            FunctionCall(module='mem', function='write16', args=[copy.deepcopy(seg_expr), off_hi, hi_val]),
        ]
    return [FunctionCall(module='mem', function='write16', args=[copy.deepcopy(seg_expr), off_lo, val_expr])]


class NamespaceTransformer(_BaseNamespaceTransformer):
    """NamespaceTransformer preserving @mem.struct metadata and function parameter type annotations."""

    def visit_FunctionDefStatement(self, node: FunctionDefStatement) -> FunctionDefStatement:
        p_types = getattr(node, 'param_types', None)
        prefixed_pt = {self._prefix_name(k): v for k, v in p_types.items()} if p_types else p_types
        res = super().visit_FunctionDefStatement(node)
        if prefixed_pt is not None:
            res.param_types = prefixed_pt
        return res

    def visit_ClassDefStatement(self, node: ClassDefStatement) -> ClassDefStatement:
        is_ms = getattr(node, 'is_mem_struct', False)
        ms_fields = getattr(node, 'struct_fields', None)
        ms_offs = getattr(node, 'struct_offsets', None)
        ms_sizes = getattr(node, 'struct_sizes', None)
        ms_seg = getattr(node, 'struct_seg', None)
        res = super().visit_ClassDefStatement(node)
        if is_ms:
            res.is_mem_struct = True
            res.struct_fields = dict(ms_fields or {})
            res.struct_offsets = dict(ms_offs or {})
            res.struct_sizes = dict(ms_sizes or {})
            res.struct_seg = ms_seg
        return res

    def visit_AssignmentStatement(self, node: AssignmentStatement) -> AssignmentStatement:
        t_ann = getattr(node, 'type_annotation', None)
        res = super().visit_AssignmentStatement(node)
        if t_ann is not None:
            res.type_annotation = t_ann
        return res


class CallRewriteTransformer(_BaseCallRewriteTransformer):
    """CallRewriteTransformer with cross-module @mem.struct field/pointer/getter/setter lowering."""

    def __init__(
        self,
        local_modules: Set[str],
        module_bindings: Optional[Dict[str, Dict[str, str]]] = None,
        module_prefixes: Optional[Dict[str, str]] = None,
        direct_symbols: Optional[Dict[str, str]] = None,
        symbol_to_prefix: Optional[Dict[str, str]] = None,
        local_classes: Optional[Set[str]] = None,
        mem_structs: Optional[Dict[str, Dict[str, Any]]] = None,
        struct_ptr_vars: Optional[Dict[str, Tuple[str, Any]]] = None,
    ):
        super().__init__(
            local_modules=local_modules,
            module_bindings=module_bindings,
            module_prefixes=module_prefixes,
            direct_symbols=direct_symbols,
            symbol_to_prefix=symbol_to_prefix,
            local_classes=local_classes,
        )
        self.mem_structs: Dict[str, Dict[str, Any]] = dict(mem_structs) if mem_structs else {}
        self._struct_ptr_vars: Dict[str, Tuple[str, Any]] = struct_ptr_vars if struct_ptr_vars is not None else {}
        self._at_stmt_level: bool = False

    def _transform_statements(self, stmts: Optional[List[Any]]) -> List[Any]:
        if not self.mem_structs:
            return super()._transform_statements(stmts)
        if not stmts:
            return []
        out: List[Any] = []
        for s in stmts:
            prev = self._at_stmt_level
            self._at_stmt_level = True
            try:
                res = self.visit(s)
            finally:
                self._at_stmt_level = prev
            if res is None:
                continue
            if isinstance(res, list):
                out.extend(res)
            else:
                out.append(res)
        return out

    def visit_top_stmt(self, stmt: Any) -> Any:
        if not self.mem_structs:
            return self.visit(stmt)
        prev = self._at_stmt_level
        self._at_stmt_level = True
        try:
            return self.visit(stmt)
        finally:
            self._at_stmt_level = prev

    def _default_seg_for(self, st_meta: Dict[str, Any]) -> Any:
        st_seg = st_meta.get('seg')
        return st_seg if st_seg is not None else FunctionCall(module='cpu', function='ds', args=[])

    def _resolve_struct_target(self, ref: Any, check_shadowed: bool = True) -> Optional[str]:
        if not self.mem_structs:
            return None
        if isinstance(ref, str):
            cand = self._rewrite_str_ref(ref.strip(), check_shadowed=check_shadowed)
            return cand if cand in self.mem_structs else None
        if isinstance(ref, Variable):
            if check_shadowed and ref.name in self._shadowed_locals:
                return None
            cand = self.direct_symbols.get(ref.name, ref.name)
            return cand if cand in self.mem_structs else None
        dotted = self._extract_dotted_name(ref)
        if dotted:
            if '.' in dotted:
                mod_p, attr_p = dotted.rsplit('.', 1)
                cand = self._resolve_module_member(mod_p, attr_p)
                if cand and cand in self.mem_structs:
                    return cand
            elif not (check_shadowed and dotted in self._shadowed_locals):
                cand = self.direct_symbols.get(dotted, dotted)
                if cand in self.mem_structs:
                    return cand
        return None

    def _try_extract_struct_ctor(self, rhs_node: Any) -> Optional[Tuple[str, List[Any]]]:
        if isinstance(rhs_node, ObjectInstantiation):
            st_t = self._resolve_struct_target(rhs_node.class_name)
            if st_t and len(rhs_node.args) in (1, 2):
                return st_t, rhs_node.args
        elif isinstance(rhs_node, FunctionCall):
            if rhs_node.module is None:
                st_t = self._resolve_struct_target(rhs_node.function)
            else:
                cand = self._resolve_module_member(rhs_node.module, rhs_node.function)
                st_t = cand if (cand and cand in self.mem_structs) else None
            if st_t and len(rhs_node.args) in (1, 2):
                return st_t, rhs_node.args
        elif isinstance(rhs_node, MethodCallExpr):
            dotted = self._extract_dotted_name(rhs_node.object)
            if dotted and self._is_known_module(dotted):
                cand = self._resolve_module_member(dotted, rhs_node.method_name)
                if cand and cand in self.mem_structs and len(rhs_node.args) in (1, 2):
                    return cand, rhs_node.args
        return None

    def _bind_var_struct_rhs(self, vname: str, stmt: AssignmentStatement, check_shadowed: bool = True) -> None:
        prev = self._at_stmt_level
        self._at_stmt_level = False
        try:
            ctor = self._try_extract_struct_ctor(stmt.value)
            if ctor is not None:
                st_t, raw_args = ctor
                v_args = [self.visit(a) for a in raw_args]
                def_seg = self._default_seg_for(self.mem_structs[st_t])
                if len(v_args) == 1:
                    self._struct_ptr_vars[vname] = (st_t, def_seg)
                    stmt.value = v_args[0]
                else:
                    self._struct_ptr_vars[vname] = (st_t, v_args[0])
                    stmt.value = v_args[1]
                return

            stmt.value = self.visit(stmt.value)
            t_ann = getattr(stmt, 'type_annotation', None)
            if t_ann:
                st_t = self._resolve_struct_target(t_ann, check_shadowed=check_shadowed)
                if st_t:
                    stmt.type_annotation = st_t
                    if vname not in self._struct_ptr_vars:
                        self._struct_ptr_vars[vname] = (st_t, self._default_seg_for(self.mem_structs[st_t]))
        finally:
            self._at_stmt_level = prev

    def bind_top_level_assignment(self, stmt: AssignmentStatement) -> AssignmentStatement:
        if not self.mem_structs or not isinstance(stmt.variable, Variable):
            stmt.value = self.visit(stmt.value)
            return stmt
        self._bind_var_struct_rhs(stmt.variable.name, stmt, check_shadowed=False)
        return stmt

    def visit_AssignmentStatement(self, node: AssignmentStatement) -> AssignmentStatement:
        if not self.mem_structs:
            return super().visit_AssignmentStatement(node)
        if isinstance(node.variable, Variable):
            vname = node.variable.name
            self._bind_var_struct_rhs(vname, node, check_shadowed=True)
            node.variable = self.visit(node.variable)
            if isinstance(node.variable, Variable) and node.variable.name != vname and vname in self._struct_ptr_vars:
                self._struct_ptr_vars[node.variable.name] = self._struct_ptr_vars[vname]
            return node
        prev = self._at_stmt_level
        self._at_stmt_level = False
        try:
            return super().visit_AssignmentStatement(node)
        finally:
            self._at_stmt_level = prev

    def visit_FunctionDefStatement(self, node: FunctionDefStatement) -> FunctionDefStatement:
        if not self.mem_structs:
            return super().visit_FunctionDefStatement(node)
        prev_stmt = self._at_stmt_level
        self._at_stmt_level = False
        try:
            if node.defaults:
                node.defaults = {k: self.visit(v) for k, v in node.defaults.items()}
            old_shadowed = set(self._shadowed_locals)
            saved_ptrs = dict(self._struct_ptr_vars)
            globals_set: Set[str] = set()
            assigned_set: Set[str] = set()
            self._collect_func_locals(node.body, globals_set, assigned_set)
            local_vars = (
                set(node.params)
                | set(node.pos_only or [])
                | set(node.kw_only or [])
                | (assigned_set - globals_set)
            )
            if node.vararg:
                local_vars.add(node.vararg)
            if node.kwarg:
                local_vars.add(node.kwarg)
            for lv in local_vars:
                self._struct_ptr_vars.pop(lv, None)
            p_types = getattr(node, 'param_types', None)
            if p_types:
                new_pt: Dict[str, str] = {}
                for p_n, p_t in p_types.items():
                    st_t = self._resolve_struct_target(p_t, check_shadowed=False)
                    if st_t:
                        new_pt[p_n] = st_t
                        self._struct_ptr_vars[p_n] = (st_t, self._default_seg_for(self.mem_structs[st_t]))
                    else:
                        new_pt[p_n] = self._rewrite_str_ref(p_t, check_shadowed=False)
                node.param_types = new_pt
            self._shadowed_locals |= local_vars
            node.body = self._transform_statements(node.body)
            self._shadowed_locals = old_shadowed
            self._struct_ptr_vars = saved_ptrs
            return node
        finally:
            self._at_stmt_level = prev_stmt

    def _try_struct_const_or_ptr_read(self, obj_node: Any, attr: str) -> Optional[Any]:
        st_t = self._resolve_struct_target(obj_node)
        if st_t:
            st_meta = self.mem_structs[st_t]
            if attr == 'SEG' and st_meta.get('seg') is not None:
                return st_meta['seg']
            if attr in st_meta['offsets']:
                return st_meta['offsets'][attr]
        if isinstance(obj_node, Variable):
            vname = obj_node.name
            rewritten_v = self.direct_symbols.get(vname, vname) if vname not in self._shadowed_locals else vname
            ptr_entry = self._struct_ptr_vars.get(vname) or self._struct_ptr_vars.get(rewritten_v)
            if ptr_entry is not None:
                st_name, seg_e = ptr_entry
                st_meta = self.mem_structs[st_name]
                if attr == 'SEG' and st_meta.get('seg') is not None:
                    return st_meta['seg']
                if attr == 'SIZE' and 'SIZE' in st_meta['offsets']:
                    return st_meta['offsets']['SIZE']
                if attr in st_meta['offsets']:
                    foff = st_meta['offsets'][attr]
                    fsz = st_meta['sizes'].get(attr, 2)
                    return _make_struct_read(seg_e, Variable(name=rewritten_v), foff, fsz)
        return None

    def visit_ModuleAttribute(self, node: ModuleAttribute):
        if self.mem_structs:
            res = self._try_struct_const_or_ptr_read(Variable(name=node.module), node.attribute)
            if res is not None:
                return res
        return super().visit_ModuleAttribute(node)

    def visit_AttributeAccess(self, node: AttributeAccess):
        if self.mem_structs:
            res = self._try_struct_const_or_ptr_read(node.object, node.attribute)
            if res is not None:
                return res
        return super().visit_AttributeAccess(node)

    def visit_AttributeAssignment(self, node: AttributeAssignment):
        if self.mem_structs and isinstance(node.target, AttributeAccess) and isinstance(node.target.object, Variable):
            vname = node.target.object.name
            rewritten_v = self.direct_symbols.get(vname, vname) if vname not in self._shadowed_locals else vname
            ptr_entry = self._struct_ptr_vars.get(vname) or self._struct_ptr_vars.get(rewritten_v)
            if ptr_entry is not None:
                st_name, seg_e = ptr_entry
                st_meta = self.mem_structs[st_name]
                fname = node.target.attribute
                if fname in st_meta['offsets'] and fname != 'SIZE':
                    prev = self._at_stmt_level
                    self._at_stmt_level = False
                    try:
                        val_e = self.visit(node.value)
                    finally:
                        self._at_stmt_level = prev
                    foff = st_meta['offsets'][fname]
                    fsz = st_meta['sizes'].get(fname, 2)
                    stmts = _make_struct_writes(seg_e, Variable(name=rewritten_v), foff, fsz, val_e)
                    return stmts[0] if len(stmts) == 1 else stmts
        prev = self._at_stmt_level
        self._at_stmt_level = False
        try:
            return super().visit_AttributeAssignment(node)
        finally:
            self._at_stmt_level = prev

    def _try_lower_struct_get_set(self, st_t: str, method_name: str, raw_args: List[Any], as_stmt: bool) -> Optional[Any]:
        st_meta = self.mem_structs[st_t]
        st_offs = st_meta['offsets']
        st_sizes = st_meta['sizes']
        prev = self._at_stmt_level
        self._at_stmt_level = False
        try:
            v_args = [self.visit(a) for a in raw_args]
        finally:
            self._at_stmt_level = prev
        def_seg = self._default_seg_for(st_meta)
        if method_name.startswith('get_') and method_name[4:] in st_offs and len(v_args) in (1, 2):
            fname = method_name[4:]
            seg_e, base_e = (def_seg, v_args[0]) if len(v_args) == 1 else (v_args[0], v_args[1])
            return _make_struct_read(seg_e, base_e, st_offs[fname], st_sizes.get(fname, 2))
        if method_name.startswith('set_') and method_name[4:] in st_offs and len(v_args) in (2, 3):
            fname = method_name[4:]
            seg_e, base_e, val_e = (def_seg, v_args[0], v_args[1]) if len(v_args) == 2 else (v_args[0], v_args[1], v_args[2])
            stmts = _make_struct_writes(seg_e, base_e, st_offs[fname], st_sizes.get(fname, 2), val_e)
            if as_stmt and len(stmts) > 1:
                return stmts
            return stmts[0]
        return None

    def visit_MethodCallExpr(self, node: MethodCallExpr):
        if self.mem_structs:
            as_stmt = self._at_stmt_level
            st_t = self._resolve_struct_target(node.object)
            if st_t:
                lowered = self._try_lower_struct_get_set(st_t, node.method_name, node.args, as_stmt)
                if lowered is not None:
                    return lowered
            dotted_mod = self._extract_dotted_name(node.object)
            if dotted_mod and self._is_known_module(dotted_mod):
                target = self._resolve_module_member(dotted_mod, node.method_name)
                if target and target in self.mem_structs and len(node.args) in (1, 2):
                    prev = self._at_stmt_level
                    self._at_stmt_level = False
                    try:
                        v_args = [self.visit(a) for a in node.args]
                    finally:
                        self._at_stmt_level = prev
                    return v_args[-1]
        prev = self._at_stmt_level
        self._at_stmt_level = False
        try:
            return super().visit_MethodCallExpr(node)
        finally:
            self._at_stmt_level = prev

    def visit_FunctionCall(self, node: FunctionCall):
        if self.mem_structs:
            as_stmt = self._at_stmt_level
            if node.module is not None:
                st_t = self._resolve_struct_target(Variable(name=node.module))
                if st_t:
                    lowered = self._try_lower_struct_get_set(st_t, node.function, node.args, as_stmt)
                    if lowered is not None:
                        return lowered
                target = self._resolve_module_member(node.module, node.function)
                if target and target in self.mem_structs and len(node.args) in (1, 2):
                    prev = self._at_stmt_level
                    self._at_stmt_level = False
                    try:
                        v_args = [self.visit(a) for a in node.args]
                    finally:
                        self._at_stmt_level = prev
                    return v_args[-1]
            else:
                st_t = self._resolve_struct_target(node.function)
                if st_t and len(node.args) in (1, 2):
                    prev = self._at_stmt_level
                    self._at_stmt_level = False
                    try:
                        v_args = [self.visit(a) for a in node.args]
                    finally:
                        self._at_stmt_level = prev
                    return v_args[-1]
        prev = self._at_stmt_level
        self._at_stmt_level = False
        try:
            return super().visit_FunctionCall(node)
        finally:
            self._at_stmt_level = prev

    def visit_ObjectInstantiation(self, node: ObjectInstantiation):
        if self.mem_structs:
            st_t = self._resolve_struct_target(node.class_name)
            if st_t and len(node.args) in (1, 2):
                prev = self._at_stmt_level
                self._at_stmt_level = False
                try:
                    v_args = [self.visit(a) for a in node.args]
                finally:
                    self._at_stmt_level = prev
                return v_args[-1]
        prev = self._at_stmt_level
        self._at_stmt_level = False
        try:
            return super().visit_ObjectInstantiation(node)
        finally:
            self._at_stmt_level = prev


Namespacer = NamespaceTransformer

__all__ = [
    '_FullASTTransformer',
    'NamespaceTransformer',
    'CallRewriteTransformer',
    'Namespacer',
]
