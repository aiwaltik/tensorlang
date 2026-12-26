from typing import Dict, List, Optional, Set, Tuple
from tensorlang.ast import (
    Program, Statement, AssignmentStatement, FunctionCall, FunctionDefStatement,
    ClassDefStatement, ObjectInstantiation, MethodCallExpr, RaiseStatement,
    PrintStatement, Variable, FString, StringConcat, ArrayLiteral, TupleLiteral,
    DictLiteral, SetLiteral,
)
from tensorlang.ast.visitor import find_nodes
from tensorlang.runtime import registry
from tensorlang.runtime.modules.irq_pkg.isr_codegen import parse_irq_handler_decorator


class ReachabilityAnalyzer:
    """
    Transitive call-graph and Rapid Type Analysis (RTA) reachability analyzer.
    Performs demand-driven BFS from entry roots (__main__ and @irq.handler ISRs)
    using static receiver types (including `self` inside `ClassName_method`,
    instantiation bindings, and `SemanticAnalyzer` type info) and class-hierarchy
    awareness so unreachable classes, unreferenced `class_vars`, and uncalled
    sibling methods cannot pull in dead code.
    """

    def __init__(self):
        self.direct_callees: Dict[str, Set[str]] = {}
        self.address_taken_funcs: Set[str] = set()
        self.isr_installed_funcs: Set[str] = set()
        self.func_has_indirect_call: Set[str] = set()
        self.reachable_from: Dict[str, Set[str]] = {}
        self.instantiated_classes: Set[str] = set()
        self.referenced_classes: Set[str] = set()

    def analyze_call_graph(
        self,
        codegen,
        main_stmts: List[Statement],
        func_stmts: List[Statement],
    ) -> Set[str]:
        user_funcs: Set[str] = set(getattr(codegen, 'user_functions', {}).keys()) if codegen is not None else set()
        func_map: Dict[str, FunctionDefStatement] = {}
        class_map: Dict[str, ClassDefStatement] = {}
        method_to_class: Dict[str, str] = {}

        for stmt in func_stmts:
            if isinstance(stmt, FunctionDefStatement):
                user_funcs.add(stmt.name)
                func_map[stmt.name] = stmt
            elif isinstance(stmt, ClassDefStatement):
                class_map[stmt.name] = stmt
                for m in stmt.methods:
                    user_funcs.add(m.name)
                    func_map[m.name] = m
                    method_to_class[m.name] = stmt.name

        #Also map top-level lowered `ClassName_method` functions back to their owner class if present
        for fn_name in list(user_funcs):
            if fn_name not in method_to_class:
                for cls_name in class_map:
                    if fn_name.startswith(f"{cls_name}_"):
                        method_to_class[fn_name] = cls_name
                        break

        # Build class hierarchy tables (ordered ancestors and transitive subclasses)
        ancestors_ordered: Dict[str, List[str]] = {}
        subclasses: Dict[str, Set[str]] = {c: set() for c in class_map}

        def _collect_ancestors(c_name: str, seen: Optional[Set[str]] = None) -> List[str]:
            if seen is None:
                seen = set()
            if c_name in seen or c_name not in class_map:
                return []
            seen.add(c_name)
            c_stmt = class_map[c_name]
            mro_list = getattr(c_stmt, 'mro', None)
            if mro_list:
                return [a for a in mro_list if a != c_name and a in class_map]
            direct: List[str] = []
            if getattr(c_stmt, 'base_class', None):
                direct.append(c_stmt.base_class)
            for b in getattr(c_stmt, 'base_classes', None) or []:
                if b not in direct:
                    direct.append(b)
            order: List[str] = []
            for b in direct:
                if b in class_map and b not in order:
                    order.append(b)
                for anc in _collect_ancestors(b, seen):
                    if anc not in order:
                        order.append(anc)
            return order

        for c_name in class_map:
            ancs = _collect_ancestors(c_name)
            ancestors_ordered[c_name] = ancs
            for anc in ancs:
                subclasses.setdefault(anc, set()).add(c_name)

        def resolve_method_impl(c_name: str, method_name: str) -> Optional[str]:
            cand = f"{c_name}_{method_name}"
            if cand in user_funcs:
                return cand
            for anc in ancestors_ordered.get(c_name, []):
                anc_cand = f"{anc}_{method_name}"
                if anc_cand in user_funcs:
                    return anc_cand
            return None

        self.direct_callees = {'__main__': set()}
        for fn in user_funcs:
            self.direct_callees[fn] = set()
        self.address_taken_funcs = set()
        self.isr_installed_funcs = set()
        self.func_has_indirect_call = set()
        self.instantiated_classes = set()
        self.referenced_classes = set()

        # Root 1: @irq.handler decorated functions
        irq_roots: Set[str] = set()
        for stmt in func_stmts:
            if isinstance(stmt, FunctionDefStatement) and parse_irq_handler_decorator(getattr(stmt, 'decorators', None)) is not None:
                self.address_taken_funcs.add(stmt.name)
                irq_roots.add(stmt.name)

        instantiated_classes = self.instantiated_classes
        referenced_classes = self.referenced_classes
        scanned_class_vars: Set[str] = set()
        pending_class_var_roots: List[List[Statement]] = []

        untyped_method_sites: Set[Tuple[str, str]] = set()
        typed_method_sites: Dict[str, Set[Tuple[str, str]]] = {}
        scope_var_classes: Dict[str, Dict[str, str]] = {'__main__': {}}
        obj_var_classes: Dict[str, str] = scope_var_classes['__main__']
        printed_classes: Set[str] = set()
        printed_vars: List[Tuple[str, str]] = []

        def mark_class_referenced(cls_name: str) -> None:
            if cls_name not in class_map:
                return
            for target_c in [cls_name] + ancestors_ordered.get(cls_name, []):
                referenced_classes.add(target_c)
                if target_c not in scanned_class_vars:
                    scanned_class_vars.add(target_c)
                    c_stmt = class_map.get(target_c)
                    if c_stmt is not None and getattr(c_stmt, 'class_vars', None):
                        pending_class_var_roots.append(c_stmt.class_vars)

        def add_instantiated_class(cls_name: str) -> List[str]:
            mark_class_referenced(cls_name)
            newly_added: List[str] = []
            if cls_name in class_map and cls_name not in instantiated_classes:
                instantiated_classes.add(cls_name)
                newly_added.append(cls_name)
            elif cls_name not in class_map and cls_name not in instantiated_classes:
                instantiated_classes.add(cls_name)
                newly_added.append(cls_name)
            return newly_added

        def _extract_obj_class_from_tag(tag: object) -> Optional[str]:
            if isinstance(tag, str) and tag.startswith('object:'):
                cname = tag.split(':', 1)[1]
                if cname in class_map:
                    return cname
            return None

        def _is_known_non_object_expr(expr: object) -> bool:
            if isinstance(expr, (str, int, float, bool, FString, StringConcat, ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral)):
                return True
            ev = getattr(expr, 'eval_type', None)
            if ev is not None:
                if getattr(ev, 'is_string', False) or getattr(ev, 'is_collection', False) or getattr(ev, 'is_numeric', False):
                    return True
            return False

        def resolve_receiver_class(scope_name: str, expr: object) -> Optional[str]:
            if isinstance(expr, ObjectInstantiation) and expr.class_name in class_map:
                return expr.class_name
            if isinstance(expr, FunctionCall) and expr.module is None and expr.function in class_map:
                return expr.function
            ev = getattr(expr, 'eval_type', None)
            if ev is not None and getattr(ev, 'is_object', False):
                ev_cls = getattr(ev, 'class_name', None)
                if ev_cls in class_map:
                    return ev_cls
            if isinstance(expr, Variable):
                vname = expr.name
                if vname == 'self' and scope_name in method_to_class:
                    return method_to_class[scope_name]
                local_map = scope_var_classes.get(scope_name, {})
                if vname in local_map:
                    return local_map[vname]
                if scope_name != '__main__' and vname in obj_var_classes:
                    return obj_var_classes[vname]
                sem = getattr(codegen, 'semantic_analyzer', None) if codegen is not None else None
                if sem is not None:
                    if scope_name != '__main__':
                        pt = getattr(sem, 'param_types', {}).get(scope_name, {}).get(vname)
                        c = _extract_obj_class_from_tag(pt)
                        if c:
                            return c
                        f_sc = getattr(sem, 'function_scopes', {}).get(scope_name)
                        if f_sc is not None:
                            sym = f_sc.lookup(vname)
                            if sym is not None:
                                c = _extract_obj_class_from_tag(sym.type_name)
                                if c:
                                    return c
                        vt_local = getattr(sem, 'var_types', {}).get(f"{scope_name}_{vname}")
                        c = _extract_obj_class_from_tag(vt_local)
                        if c:
                            return c
                    vt_glob = getattr(sem, 'var_types', {}).get(vname)
                    c = _extract_obj_class_from_tag(vt_glob)
                    if c:
                        return c
                    g_sc = getattr(sem, 'global_scope', None)
                    if g_sc is not None:
                        gsym = g_sc.lookup(vname, recursive=False)
                        if gsym is not None:
                            c = _extract_obj_class_from_tag(gsym.type_name)
                            if c:
                                return c
                if codegen is not None:
                    cg_vtypes = getattr(codegen, 'variable_types', {}) or {}
                    for key in (f"{scope_name}_{vname}", vname):
                        c = _extract_obj_class_from_tag(cg_vtypes.get(key))
                        if c:
                            return c
            return None

        def _bind_newly_instantiated(newly_classes: List[str]) -> Set[str]:
            discovered_from_inst: Set[str] = set()
            for c in newly_classes:
                for caller_scope, m_seen in list(untyped_method_sites):
                    impl = resolve_method_impl(c, m_seen)
                    if impl:
                        self.direct_callees.setdefault(caller_scope, set()).add(impl)
                        discovered_from_inst.add(impl)
                for caller_scope, m_seen in list(typed_method_sites.get(c, ())):
                    impl = resolve_method_impl(c, m_seen)
                    if impl:
                        self.direct_callees.setdefault(caller_scope, set()).add(impl)
                        discovered_from_inst.add(impl)
            return discovered_from_inst

        def scan_nodes(scope_name: str, nodes_root) -> Set[str]:
            callees = self.direct_callees.setdefault(scope_name, set())
            local_vars = scope_var_classes.setdefault(scope_name, {})
            if scope_name in method_to_class:
                local_vars.setdefault('self', method_to_class[scope_name])
            new_callees: Set[str] = set()

            for node in find_nodes(nodes_root, lambda _: True):
                if isinstance(node, AssignmentStatement) and isinstance(node.variable, Variable):
                    rhs_cls = resolve_receiver_class(scope_name, node.value)
                    if rhs_cls:
                        local_vars[node.variable.name] = rhs_cls
                elif isinstance(node, PrintStatement):
                    vals = getattr(node, 'values', None) or ([node.value] if getattr(node, 'value', None) is not None else [])
                    for v in vals:
                        v_cls = resolve_receiver_class(scope_name, v)
                        if v_cls:
                            printed_classes.add(v_cls)
                            printed_classes.update(subclasses.get(v_cls, set()))
                        elif isinstance(v, Variable):
                            printed_vars.append((scope_name, v.name))
                elif isinstance(node, FunctionCall):
                    if node.module == 'irq' and node.function == 'install' and len(node.args) >= 2 and isinstance(node.args[1], Variable):
                        fn_arg = node.args[1].name
                        self.address_taken_funcs.add(fn_arg)
                        self.isr_installed_funcs.add(fn_arg)
                        callees.add(fn_arg)
                        new_callees.add(fn_arg)
                    if node.module == 'cpu' and node.function == 'func_addr' and len(node.args) >= 1 and isinstance(node.args[0], Variable):
                        fn_arg = node.args[0].name
                        if fn_arg in user_funcs:
                            self.address_taken_funcs.add(fn_arg)
                            callees.add(fn_arg)
                            new_callees.add(fn_arg)
                    if node.module is None:
                        if node.function in class_map:
                            newly = add_instantiated_class(node.function)
                            init_fn = resolve_method_impl(node.function, '__init__')
                            if init_fn:
                                callees.add(init_fn)
                                new_callees.add(init_fn)
                            new_callees |= _bind_newly_instantiated(newly)
                        elif node.function in user_funcs:
                            if node.function in method_to_class:
                                owner_c = method_to_class[node.function]
                                mark_class_referenced(owner_c)
                                if node.function == f"{owner_c}___init__":
                                    newly = add_instantiated_class(owner_c)
                                    new_callees |= _bind_newly_instantiated(newly)
                            callees.add(node.function)
                            new_callees.add(node.function)
                        elif not registry.is_registered(node.module, node.function):
                            self.func_has_indirect_call.add(scope_name)
                elif isinstance(node, ObjectInstantiation):
                    newly = add_instantiated_class(node.class_name)
                    init_fn = getattr(node, 'init_func', None) or resolve_method_impl(node.class_name, '__init__')
                    if init_fn and init_fn in user_funcs:
                        callees.add(init_fn)
                        new_callees.add(init_fn)
                    new_callees |= _bind_newly_instantiated(newly)
                elif isinstance(node, MethodCallExpr):
                    recv_cls = resolve_receiver_class(scope_name, node.object)
                    if recv_cls and recv_cls in class_map:
                        mark_class_referenced(recv_cls)
                        candidate_hierarchy = {recv_cls} | subclasses.get(recv_cls, set())
                        for cand_c in candidate_hierarchy:
                            typed_method_sites.setdefault(cand_c, set()).add((scope_name, node.method_name))
                        active_targets = candidate_hierarchy & instantiated_classes
                        matched_typed = False
                        for cand_c in active_targets:
                            impl = resolve_method_impl(cand_c, node.method_name)
                            if impl:
                                callees.add(impl)
                                new_callees.add(impl)
                                matched_typed = True
                        if not matched_typed:
                            impl = resolve_method_impl(recv_cls, node.method_name)
                            if impl:
                                callees.add(impl)
                                new_callees.add(impl)
                    elif not _is_known_non_object_expr(node.object):
                        untyped_method_sites.add((scope_name, node.method_name))
                        suffix = f"_{node.method_name}"
                        matched_inst = False
                        fallback_fn = None
                        for fn in user_funcs:
                            if fn.endswith(suffix):
                                if fallback_fn is None:
                                    fallback_fn = fn
                                owner_cls = method_to_class.get(fn)
                                if owner_cls is None or owner_cls in instantiated_classes:
                                    callees.add(fn)
                                    new_callees.add(fn)
                                    matched_inst = True
                        for inst_c in instantiated_classes:
                            impl = resolve_method_impl(inst_c, node.method_name)
                            if impl:
                                callees.add(impl)
                                new_callees.add(impl)
                                matched_inst = True
                        if not matched_inst and not instantiated_classes and fallback_fn is not None:
                            callees.add(fallback_fn)
                            new_callees.add(fallback_fn)
                elif isinstance(node, RaiseStatement):
                    str_fn = getattr(node, 'str_func', None)
                    if str_fn and str_fn in user_funcs:
                        owner_c = method_to_class.get(str_fn)
                        if owner_c:
                            newly = add_instantiated_class(owner_c)
                            new_callees |= _bind_newly_instantiated(newly)
                        callees.add(str_fn)
                        new_callees.add(str_fn)
                elif isinstance(node, Variable):
                    if node.name in class_map:
                        mark_class_referenced(node.name)
                    elif node.name.startswith('__clsattr_'):
                        rest_cls = node.name[len('__clsattr_'):]
                        for cname in class_map:
                            if rest_cls.startswith(f"{cname}_"):
                                mark_class_referenced(cname)
                                break
                    if node.name in user_funcs:
                        self.address_taken_funcs.add(node.name)
                        callees.add(node.name)
                        new_callees.add(node.name)
            return new_callees

        # Demand-driven BFS starting from __main__ and @irq.handler roots
        visited_scopes: Set[str] = set()
        queue: List[str] = ['__main__'] + sorted(irq_roots)

        while queue or pending_class_var_roots:
            while pending_class_var_roots:
                cv_batch = pending_class_var_roots.pop(0)
                cv_discovered = scan_nodes('__main__', cv_batch)
                for callee in cv_discovered:
                    if callee not in visited_scopes and callee not in queue:
                        queue.append(callee)

            if not queue:
                break

            scope = queue.pop(0)
            if scope in visited_scopes:
                continue
            visited_scopes.add(scope)

            if scope == '__main__':
                discovered = scan_nodes('__main__', main_stmts)
            else:
                f_stmt = func_map.get(scope)
                if f_stmt is None:
                    continue
                discovered = scan_nodes(scope, f_stmt.body)
                if getattr(f_stmt, 'defaults', None):
                    discovered |= scan_nodes('__main__', list(f_stmt.defaults.values()))

            while pending_class_var_roots:
                cv_batch = pending_class_var_roots.pop(0)
                discovered |= scan_nodes('__main__', cv_batch)

            for callee in discovered:
                if callee not in visited_scopes and callee not in queue:
                    queue.append(callee)

            for p_scope, vn in printed_vars:
                resolved_c = resolve_receiver_class(p_scope, Variable(vn))
                if resolved_c:
                    printed_classes.add(resolved_c)
                    printed_classes.update(subclasses.get(resolved_c, set()))
                elif vn == 'self':
                    printed_classes.update(instantiated_classes)

            # Only retain ___str__ / ___repr__ for classes actually printed in reachable code
            for cls_name in list(printed_classes & instantiated_classes):
                for suffix in ('__str__', '__repr__'):
                    dunder_fn = resolve_method_impl(cls_name, suffix)
                    if dunder_fn:
                        self.direct_callees['__main__'].add(dunder_fn)
                        if dunder_fn not in visited_scopes and dunder_fn not in queue:
                            queue.append(dunder_fn)

        # Compute transitive closure for each visited function (used by can_reenter)
        self.reachable_from = {}
        for start in list(self.direct_callees.keys()):
            visited: Set[str] = set()
            work = list(self.direct_callees.get(start, ()))
            while work:
                curr = work.pop()
                if curr in visited:
                    continue
                visited.add(curr)
                for nxt in self.direct_callees.get(curr, ()):
                    if nxt not in visited:
                        work.append(nxt)
            self.reachable_from[start] = visited

        live_funcs: Set[str] = set(self.reachable_from.get('__main__', set()))
        for fn in self.address_taken_funcs:
            live_funcs.add(fn)
            live_funcs.update(self.reachable_from.get(fn, set()))

        if codegen is not None:
            codegen.direct_callees = self.direct_callees
            codegen.address_taken_funcs = self.address_taken_funcs
            if hasattr(codegen, 'isr_installed_funcs') and isinstance(codegen.isr_installed_funcs, set):
                codegen.isr_installed_funcs.update(self.isr_installed_funcs)
            else:
                codegen.isr_installed_funcs = set(self.isr_installed_funcs)
            codegen.func_has_indirect_call = self.func_has_indirect_call
            codegen._reachable_from = self.reachable_from
        return live_funcs
