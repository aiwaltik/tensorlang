# tensorlang/frontend/preprocessor/import_resolver.py
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from tensorlang.ast import (
    Program, Statement, ImportStatement, IfStatement, IfElifStatement,
    AssignmentStatement, UnpackAssignment, FunctionDefStatement, ClassDefStatement,
    ForStatement, WhileStatement, TryStatement, Variable, Condition, StarredArg
)
from tensorlang.frontend.parser.indentation import validate_indentation
from .namespacer import _FullASTTransformer, NamespaceTransformer, CallRewriteTransformer

_STDLIB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "stdlib"))
_REPO_ROOT_DIR = os.path.abspath(os.path.join(_STDLIB_DIR, "..", ".."))


class _DunderNameTransformer(_FullASTTransformer):
    """
    Evaluates `if __name__ == "__main__":` / `if __name__ != "__main__":` guards
    and replaces remaining `Variable('__name__')` references with the module's `__name__` string.
    """
    def __init__(self, dunder_name_val: str):
        self.dunder_name_val = dunder_name_val
        self._assigned_dunder_name = False

    def _eval_dunder_name_cond(self, cond: Any) -> Optional[bool]:
        if isinstance(cond, Condition) and not self._assigned_dunder_name:
            if isinstance(cond.left, Variable) and cond.left.name == '__name__' and isinstance(cond.right, str):
                if cond.operator == '==':
                    return self.dunder_name_val == cond.right
                if cond.operator == '!=':
                    return self.dunder_name_val != cond.right
            if isinstance(cond.right, Variable) and cond.right.name == '__name__' and isinstance(cond.left, str):
                if cond.operator == '==':
                    return cond.left == self.dunder_name_val
                if cond.operator == '!=':
                    return cond.left != self.dunder_name_val
        return None

    def visit_IfStatement(self, node: IfStatement) -> Any:
        cond_val = self._eval_dunder_name_cond(node.condition)
        if cond_val is True:
            return self._transform_statements(node.body)
        if cond_val is False:
            if node.else_body:
                return self._transform_statements(node.else_body)
            return []
        return super().visit_IfStatement(node)

    def visit_IfElifStatement(self, node: IfElifStatement) -> Any:
        new_conditions = []
        new_bodies = []
        for cond, body in zip(node.conditions, node.bodies):
            cond_val = self._eval_dunder_name_cond(cond)
            if cond_val is True:
                if not new_conditions:
                    return self._transform_statements(body)
                new_conditions.append(self.visit(cond))
                new_bodies.append(self._transform_statements(body))
                node.else_body = None
                break
            elif cond_val is False:
                continue
            else:
                new_conditions.append(self.visit(cond))
                new_bodies.append(self._transform_statements(body))

        if not new_conditions:
            if node.else_body:
                return self._transform_statements(node.else_body)
            return []
        if len(new_conditions) == 1:
            else_b = self._transform_statements(node.else_body) if node.else_body else None
            return IfStatement(condition=new_conditions[0], body=new_bodies[0], else_body=else_b)
        node.conditions = new_conditions
        node.bodies = new_bodies
        if node.else_body:
            node.else_body = self._transform_statements(node.else_body)
        return node

    def visit_AssignmentStatement(self, node: AssignmentStatement) -> AssignmentStatement:
        node.value = self.visit(node.value)
        if isinstance(node.variable, Variable) and node.variable.name == '__name__':
            self._assigned_dunder_name = True
        else:
            node.variable = self.visit(node.variable)
        return node

    def visit_Variable(self, node: Variable) -> Any:
        if node.name == '__name__' and not self._assigned_dunder_name:
            return self.dunder_name_val
        return node


class ImportResolver:
    """
    Recursively discovers and merges ASTs of locally imported .tns and .py files/packages,
    applying namespacing to prevent identifier collisions and handling `__name__`.
    """
    def __init__(self, parser_factory, transpiler_factory):
        self.parser_factory = parser_factory
        self.transpiler_factory = transpiler_factory
        self._root_dir: str = ""
        self._module_cache: Dict[str, Dict[str, Any]] = {}
        self._loading_or_loaded: Set[str] = set()
        self._pkg_index_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._export_scan_cache: Dict[str, Tuple[float, Dict[str, Tuple[str, str]]]] = {}
        self._mem_structs: Dict[str, Dict[str, Any]] = {}

    def _compute_module_prefix(self, file_path: str, mod_short_name: str) -> str:
        abs_file = os.path.abspath(file_path)
        try:
            rel_std = os.path.relpath(abs_file, _STDLIB_DIR)
            if not rel_std.startswith('..'):
                rel_no_ext = os.path.splitext(rel_std)[0]
                parts = [p for p in re.split(r'[\\/]+', rel_no_ext) if p and p != '__init__']
                if parts:
                    return '_'.join(parts)
        except ValueError:
            pass
        if self._root_dir:
            abs_root = os.path.abspath(self._root_dir)
            try:
                rel = os.path.relpath(abs_file, abs_root)
                if not rel.startswith('..'):
                    rel_no_ext = os.path.splitext(rel)[0]
                    parts = [p for p in re.split(r'[\\/]+', rel_no_ext) if p and p != '__init__']
                    if parts:
                        return '_'.join(parts)
            except ValueError:
                pass
        return mod_short_name

    def _find_module_file(self, module_name: str, base_dir: str) -> Optional[str]:
        if not module_name:
            return None

        # Relative imports: ., .mod, ..pkg.mod
        if module_name.startswith('.'):
            dots = len(module_name) - len(module_name.lstrip('.'))
            rem = module_name[dots:]
            rel_base = base_dir
            for _ in range(dots - 1):
                rel_base = os.path.join(rel_base, '..')
            if not rem:
                for ext in ('.tns', '.py'):
                    init_c = os.path.join(rel_base, f"__init__{ext}")
                    if os.path.isfile(init_c):
                        return init_c
                return None
            rel_path = os.path.join(*rem.split('.'))
            for ext in ('.tns', '.py'):
                c1 = os.path.join(rel_base, f"{rel_path}{ext}")
                if os.path.isfile(c1):
                    return c1
                c2 = os.path.join(rel_base, rel_path, f"__init__{ext}")
                if os.path.isfile(c2):
                    return c2
            return None

        parts = [p for p in module_name.split('.') if p]
        if not parts:
            return None
        rel_path = os.path.join(*parts)

        search_roots = [base_dir]
        if self._root_dir and os.path.abspath(self._root_dir) != os.path.abspath(base_dir):
            search_roots.append(self._root_dir)
        search_roots.append(os.path.join(base_dir, ".."))

        candidates: List[str] = []
        for root in search_roots:
            for ext in ('.tns', '.py'):
                candidates.append(os.path.join(root, f"{rel_path}{ext}"))
                candidates.append(os.path.join(root, rel_path, f"__init__{ext}"))
                if len(parts) == 1:
                    candidates.append(os.path.join(root, module_name, f"{module_name}{ext}"))

        for prog_sub in ("lama_os", os.path.join("lama_os", "kernel"), os.path.join("lama_os", "programs"), "programs"):
            for prog_root in (prog_sub, os.path.join(_REPO_ROOT_DIR, prog_sub)):
                for ext in ('.tns', '.py'):
                    candidates.append(os.path.join(prog_root, f"{rel_path}{ext}"))
                    candidates.append(os.path.join(prog_root, rel_path, f"{parts[-1]}{ext}"))
                    candidates.append(os.path.join(prog_root, rel_path, f"__init__{ext}"))

        if os.path.isdir(_STDLIB_DIR):
            for ext in ('.tns', '.py'):
                candidates.append(os.path.join(_STDLIB_DIR, f"{rel_path}{ext}"))
                candidates.append(os.path.join(_STDLIB_DIR, rel_path, f"__init__{ext}"))
                if len(parts) == 1:
                    candidates.append(os.path.join(_STDLIB_DIR, module_name, f"{module_name}{ext}"))

        for c in candidates:
            if os.path.isfile(c):
                return c
        return None

    def _find_submodule_file(self, pkg_module_name: str, sub_item: str, base_dir: str) -> Optional[str]:
        if pkg_module_name.startswith('.'):
            dots = len(pkg_module_name) - len(pkg_module_name.lstrip('.'))
            rem = pkg_module_name[dots:]
            sub_spec = f"{'.' * dots}{rem}.{sub_item}" if rem else f"{'.' * dots}{sub_item}"
            return self._find_module_file(sub_spec, base_dir)
        return self._find_module_file(f"{pkg_module_name}.{sub_item}", base_dir)

    @classmethod
    def _collect_top_level_symbols(cls, stmts: List[Statement], syms: Set[str], classes: Set[str]) -> None:
        for s in stmts or []:
            if isinstance(s, FunctionDefStatement):
                syms.add(s.name)
            elif isinstance(s, ClassDefStatement):
                syms.add(s.name)
                if not getattr(s, 'is_mem_struct', False):
                    classes.add(s.name)
            elif isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                syms.add(s.variable.name)
            elif isinstance(s, UnpackAssignment):
                for t in s.targets:
                    if isinstance(t, str):
                        syms.add(t)
                    elif isinstance(t, StarredArg) and isinstance(t.value, str):
                        syms.add(t.value)
            elif isinstance(s, (IfStatement, WhileStatement, ForStatement)):
                if isinstance(s, ForStatement):
                    if isinstance(s.variable, Variable):
                        syms.add(s.variable.name)
                    elif isinstance(s.variable, list):
                        for t in s.variable:
                            if isinstance(t, str):
                                syms.add(t)
                            elif isinstance(t, StarredArg) and isinstance(t.value, str):
                                syms.add(t.value)
                cls._collect_top_level_symbols(s.body, syms, classes)
                cls._collect_top_level_symbols(s.else_body, syms, classes)
            elif isinstance(s, IfElifStatement):
                for b in s.bodies:
                    cls._collect_top_level_symbols(b, syms, classes)
                cls._collect_top_level_symbols(s.else_body, syms, classes)
            elif isinstance(s, TryStatement):
                cls._collect_top_level_symbols(s.body, syms, classes)
                for cl in s.except_clauses:
                    if cl.target:
                        syms.add(cl.target)
                    cls._collect_top_level_symbols(cl.body, syms, classes)
                cls._collect_top_level_symbols(s.else_body, syms, classes)
                cls._collect_top_level_symbols(s.finally_body, syms, classes)

    def _parse_module_ast_raw(self, file_path: str) -> Tuple[Program, str]:
        if os.path.basename(file_path) in ('__init__.tns', '__init__.py'):
            mod_short_name = os.path.basename(os.path.dirname(os.path.abspath(file_path)))
        else:
            mod_short_name = os.path.splitext(os.path.basename(file_path))[0]

        with open(file_path, 'r', encoding='utf-8') as f:
            mod_lines = f.readlines()

        validate_indentation(mod_lines, file_path)

        mod_dir = os.path.dirname(os.path.abspath(file_path))
        transpiler = self.transpiler_factory(base_dir=mod_dir)
        mod_lines = transpiler.transpile(mod_lines)

        mod_parser = self.parser_factory()
        mod_parser.filename = file_path
        mod_ast = mod_parser.parse(mod_lines, validate=False)
        mod_ast = _DunderNameTransformer(mod_short_name).visit(mod_ast)
        return mod_ast, mod_short_name

    def _scan_module_exports(self, file_path: str, visited: Optional[Set[str]] = None) -> Dict[str, Tuple[str, str]]:
        """
        Lightweight top-level export scanner mapping `symbol_name -> (defining_file, orig_symbol_name)`
        without loading or merging unused submodules into `imported_stmts`.
        """
        abs_path = os.path.normcase(os.path.abspath(file_path))
        try:
            mtime = os.path.getmtime(file_path)
        except OSError:
            mtime = 0.0

        cached = self._export_scan_cache.get(abs_path)
        if cached is not None and cached[0] == mtime:
            return cached[1]

        if visited is None:
            visited = set()
        if abs_path in visited:
            return {}
        visited.add(abs_path)

        mod_ast, _ = self._parse_module_ast_raw(file_path)
        mod_dir = os.path.dirname(os.path.abspath(file_path))

        export_map: Dict[str, Tuple[str, str]] = {}
        for s in mod_ast.statements:
            if isinstance(s, ImportStatement):
                if s.is_from_star:
                    sub_p = self._find_module_file(s.module_name, mod_dir)
                    if sub_p and os.path.isfile(sub_p):
                        for sym, target_pair in self._scan_module_exports(sub_p, visited).items():
                            export_map[sym] = target_pair
                elif s.specific_items:
                    base_p = self._find_module_file(s.module_name, mod_dir)
                    aliases = s.item_aliases or {}
                    for it in s.specific_items:
                        it_alias = aliases.get(it, it)
                        sub_c = self._find_submodule_file(s.module_name, it, mod_dir)
                        if sub_c and os.path.isfile(sub_c):
                            continue
                        if base_p and os.path.isfile(base_p):
                            sub_exps = self._scan_module_exports(base_p, visited)
                            export_map[it_alias] = sub_exps.get(it, (base_p, it))

        own_syms: Set[str] = set()
        own_classes: Set[str] = set()
        self._collect_top_level_symbols(mod_ast.statements, own_syms, own_classes)
        for sym in own_syms:
            export_map[sym] = (file_path, sym)

        self._export_scan_cache[abs_path] = (mtime, export_map)
        return export_map

    def _get_package_export_index(self, pkg_file: str) -> Dict[str, Any]:
        """
        Builds & caches a package `__init__` re-export index mapping exported symbol names
        to their defining submodule files without eagerly loading all submodules.
        """
        abs_pkg = os.path.normcase(os.path.abspath(pkg_file))
        try:
            mtime = os.path.getmtime(pkg_file)
        except OSError:
            mtime = 0.0

        cached = self._pkg_index_cache.get(abs_pkg)
        if cached is not None and cached[0] == mtime:
            return cached[1]

        pkg_ast, pkg_short = self._parse_module_ast_raw(pkg_file)
        pkg_dir = os.path.dirname(os.path.abspath(pkg_file))

        own_non_imports = [s for s in pkg_ast.statements if not isinstance(s, ImportStatement)]
        own_syms: Set[str] = set()
        own_classes: Set[str] = set()
        self._collect_top_level_symbols(own_non_imports, own_syms, own_classes)

        reexports: Dict[str, Tuple[str, str]] = {}
        submodule_reexports: Dict[str, str] = {}

        for s in pkg_ast.statements:
            if not isinstance(s, ImportStatement):
                continue
            if s.is_from_star:
                sub_p = self._find_module_file(s.module_name, pkg_dir)
                if sub_p and os.path.isfile(sub_p):
                    for sym, target_pair in self._scan_module_exports(sub_p, {abs_pkg}).items():
                        reexports[sym] = target_pair
            elif s.specific_items:
                base_p = self._find_module_file(s.module_name, pkg_dir)
                aliases = s.item_aliases or {}
                for it in s.specific_items:
                    it_alias = aliases.get(it, it)
                    sub_c = self._find_submodule_file(s.module_name, it, pkg_dir)
                    if sub_c and os.path.isfile(sub_c):
                        submodule_reexports[it_alias] = sub_c
                    elif base_p and os.path.isfile(base_p):
                        sub_exps = self._scan_module_exports(base_p, {abs_pkg})
                        reexports[it_alias] = sub_exps.get(it, (base_p, it))
            else:
                sub_p = self._find_module_file(s.module_name, pkg_dir)
                if sub_p and os.path.isfile(sub_p):
                    b_name = s.alias if s.alias else s.module_name.split('.')[-1]
                    submodule_reexports[b_name] = sub_p

        index = {
            'short_name': pkg_short,
            'own_syms': own_syms,
            'own_classes': own_classes,
            'reexports': reexports,
            'submodule_reexports': submodule_reexports,
            'ast': pkg_ast,
        }
        self._pkg_index_cache[abs_pkg] = (mtime, index)
        return index

    def _load_package_init_own_only(self, pkg_file: str, parsed_files: Set[str]) -> Tuple[List[Statement], Dict[str, Any]]:
        """
        Loads ONLY non-reexport statements of `__init__` when an own symbol of `__init__`
        is imported via `from pkg import OWN_CONST`, skipping unused submodule star re-exports.
        """
        own_key = f"__init_own__:{os.path.normcase(os.path.abspath(pkg_file))}"
        if own_key in self._module_cache:
            return [], self._module_cache[own_key]

        pkg_index = self._get_package_export_index(pkg_file)
        pkg_short = pkg_index['short_name']
        pkg_prefix = self._compute_module_prefix(pkg_file, pkg_short)
        pkg_dir = os.path.dirname(os.path.abspath(pkg_file))

        filtered_stmts: List[Statement] = []
        for s in pkg_index['ast'].statements:
            if isinstance(s, ImportStatement):
                sub_p = self._find_module_file(s.module_name, pkg_dir)
                if sub_p and os.path.isfile(sub_p):
                    continue
            filtered_stmts.append(s)

        info: Dict[str, Any] = {
            'prefix': pkg_prefix,
            'short_name': pkg_short,
            'exports': {},
            'submodules': {},
            'classes': set(),
            'symbol_to_prefix': {},
            'mem_structs': {},
        }
        self._module_cache[own_key] = info

        imp_stmts, rewritten_own, reexp, submods, imp_targets, sym_to_pfx, imp_classes, imp_structs = (
            self._resolve_statements(filtered_stmts, pkg_dir, parsed_files)
        )
        transformer = NamespaceTransformer(pkg_prefix, prefix_all=True, exceptions=imp_targets)
        own_prog = transformer.visit(Program(statements=rewritten_own))

        exports = dict(reexp)
        symbol_to_prefix = dict(sym_to_pfx)
        classes = set(imp_classes)
        mem_structs = dict(imp_structs)

        for sym in pkg_index['own_syms']:
            namespaced = f"{pkg_prefix}_{sym}" if transformer.should_prefix(sym, is_func=True) else sym
            exports[sym] = namespaced
            symbol_to_prefix[namespaced] = pkg_prefix

        for cls_name in pkg_index['own_classes']:
            namespaced_cls = f"{pkg_prefix}_{cls_name}" if transformer.should_prefix(cls_name, is_func=True) else cls_name
            classes.add(namespaced_cls)

        for s in own_prog.statements:
            if isinstance(s, ClassDefStatement) and getattr(s, 'is_mem_struct', False):
                mem_structs[s.name] = {
                    'fields': dict(getattr(s, 'struct_fields', {})),
                    'offsets': dict(getattr(s, 'struct_offsets', {})),
                    'sizes': dict(getattr(s, 'struct_sizes', {})),
                    'size': getattr(s, 'struct_offsets', {}).get('SIZE', 0),
                    'seg': getattr(s, 'struct_seg', None),
                }

        self._mem_structs.update(mem_structs)
        info['exports'] = exports
        info['submodules'] = submods
        info['classes'] = classes
        info['symbol_to_prefix'] = symbol_to_prefix
        info['mem_structs'] = mem_structs
        return imp_stmts + own_prog.statements, info

    def _load_local_module(self, file_path: str, parsed_files: Set[str]) -> Tuple[List[Statement], Dict[str, Any]]:
        abs_path = os.path.normcase(os.path.abspath(file_path))
        if abs_path in self._module_cache and abs_path in self._loading_or_loaded:
            parsed_files.add(file_path)
            parsed_files.add(abs_path)
            return [], self._module_cache[abs_path]

        already_loading = abs_path in self._loading_or_loaded
        self._loading_or_loaded.add(abs_path)
        parsed_files.add(file_path)
        parsed_files.add(abs_path)

        if os.path.basename(file_path) in ('__init__.tns', '__init__.py'):
            mod_short_name = os.path.basename(os.path.dirname(os.path.abspath(file_path)))
        else:
            mod_short_name = os.path.splitext(os.path.basename(file_path))[0]

        mod_prefix = self._compute_module_prefix(file_path, mod_short_name)

        placeholder_info: Dict[str, Any] = {
            'prefix': mod_prefix,
            'short_name': mod_short_name,
            'exports': {},
            'submodules': {},
            'classes': set(),
            'symbol_to_prefix': {},
            'mem_structs': {},
        }
        self._module_cache[abs_path] = placeholder_info

        if already_loading:
            return [], placeholder_info

        mod_ast, _ = self._parse_module_ast_raw(file_path)
        mod_dir = os.path.dirname(os.path.abspath(file_path))

        own_syms: Set[str] = set()
        own_classes: Set[str] = set()
        self._collect_top_level_symbols(mod_ast.statements, own_syms, own_classes)

        # Resolve imports inside this module
        (
            imported_stmts,
            rewritten_own_stmts,
            reexported_syms,
            submodules,
            imported_targets,
            sym_to_pfx,
            imp_classes,
            imp_mem_structs,
        ) = self._resolve_statements(mod_ast.statements, mod_dir, parsed_files)

        # Namespace this module's own statements, excluding symbols already resolved from child imports
        transformer = NamespaceTransformer(mod_prefix, prefix_all=True, exceptions=imported_targets)
        own_prog = transformer.visit(Program(statements=rewritten_own_stmts))

        exports: Dict[str, str] = dict(reexported_syms)
        symbol_to_prefix: Dict[str, str] = dict(sym_to_pfx)
        classes: Set[str] = set(imp_classes)
        mem_structs: Dict[str, Dict[str, Any]] = dict(imp_mem_structs)

        for sym in own_syms:
            namespaced = f"{mod_prefix}_{sym}" if transformer.should_prefix(sym, is_func=True) else sym
            exports[sym] = namespaced
            symbol_to_prefix[namespaced] = mod_prefix

        for cls_name in own_classes:
            namespaced_cls = f"{mod_prefix}_{cls_name}" if transformer.should_prefix(cls_name, is_func=True) else cls_name
            classes.add(namespaced_cls)

        for s in own_prog.statements:
            if isinstance(s, ClassDefStatement) and getattr(s, 'is_mem_struct', False):
                mem_structs[s.name] = {
                    'fields': dict(getattr(s, 'struct_fields', {})),
                    'offsets': dict(getattr(s, 'struct_offsets', {})),
                    'sizes': dict(getattr(s, 'struct_sizes', {})),
                    'size': getattr(s, 'struct_offsets', {}).get('SIZE', 0),
                    'seg': getattr(s, 'struct_seg', None),
                }

        self._mem_structs.update(mem_structs)
        placeholder_info['exports'] = exports
        placeholder_info['submodules'] = submodules
        placeholder_info['classes'] = classes
        placeholder_info['symbol_to_prefix'] = symbol_to_prefix
        placeholder_info['mem_structs'] = mem_structs

        return imported_stmts + own_prog.statements, placeholder_info

    def _bind_module_and_submodules(
        self,
        bind_name: str,
        mod_info: Dict[str, Any],
        local_modules: Set[str],
        module_bindings: Dict[str, Dict[str, str]],
        module_prefixes: Dict[str, str],
        symbol_to_prefix: Dict[str, str],
        local_classes: Set[str],
        mem_structs: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> None:
        local_modules.add(bind_name)
        module_bindings[bind_name] = mod_info['exports']
        module_prefixes[bind_name] = mod_info['prefix']
        symbol_to_prefix.update(mod_info.get('symbol_to_prefix', {}))
        local_classes.update(mod_info.get('classes', set()))
        if mem_structs is not None:
            mem_structs.update(mod_info.get('mem_structs', {}))
        for sub_name, sub_info in mod_info.get('submodules', {}).items():
            qualified = f"{bind_name}.{sub_name}"
            self._bind_module_and_submodules(
                qualified, sub_info, local_modules, module_bindings,
                module_prefixes, symbol_to_prefix, local_classes, mem_structs
            )

    def _resolve_statements(
        self,
        statements: List[Statement],
        base_dir: str,
        parsed_files: Set[str]
    ) -> Tuple[
        List[Statement],
        List[Statement],
        Dict[str, str],
        Dict[str, Dict[str, Any]],
        Set[str],
        Dict[str, str],
        Set[str],
        Dict[str, Dict[str, Any]],
    ]:
        imported_stmts: List[Statement] = []
        own_stmts: List[Statement] = []

        local_modules: Set[str] = set()
        module_bindings: Dict[str, Dict[str, str]] = {}
        module_prefixes: Dict[str, str] = {}
        direct_symbols: Dict[str, str] = {}
        reexported_symbols: Dict[str, str] = {}
        submodules: Dict[str, Dict[str, Any]] = {}
        imported_targets: Set[str] = set()
        symbol_to_prefix: Dict[str, str] = {}
        local_classes: Set[str] = set()
        mem_structs: Dict[str, Dict[str, Any]] = {}
        struct_ptr_vars: Dict[str, Tuple[str, Any]] = {}

        # Also collect local @mem.struct definitions already parsed in this module
        for s in statements:
            if isinstance(s, ClassDefStatement) and getattr(s, 'is_mem_struct', False):
                mem_structs[s.name] = {
                    'fields': dict(getattr(s, 'struct_fields', {})),
                    'offsets': dict(getattr(s, 'struct_offsets', {})),
                    'sizes': dict(getattr(s, 'struct_sizes', {})),
                    'size': getattr(s, 'struct_offsets', {}).get('SIZE', 0),
                    'seg': getattr(s, 'struct_seg', None),
                }

        def make_rewriter() -> CallRewriteTransformer:
            return CallRewriteTransformer(
                local_modules=local_modules,
                module_bindings=module_bindings,
                module_prefixes=module_prefixes,
                direct_symbols=direct_symbols,
                symbol_to_prefix=symbol_to_prefix,
                local_classes=local_classes,
                mem_structs=mem_structs,
                struct_ptr_vars=struct_ptr_vars,
            )

        def _append_rewritten(rewritten_res: Any) -> None:
            if rewritten_res is None:
                return
            if isinstance(rewritten_res, list):
                own_stmts.extend(rewritten_res)
            else:
                own_stmts.append(rewritten_res)

        for stmt in statements:
            if isinstance(stmt, ImportStatement):
                mod_name = stmt.module_name
                item_aliases = getattr(stmt, 'item_aliases', None) or {}
                mod_alias = getattr(stmt, 'alias', None)

                # Symbol-level / submodule-level resolution for `from pkg import item1, item2`
                if stmt.specific_items and not stmt.is_from_star:
                    pkg_file = self._find_module_file(mod_name, base_dir)
                    is_pkg_init = bool(
                        pkg_file
                        and os.path.exists(pkg_file)
                        and os.path.basename(pkg_file) in ('__init__.tns', '__init__.py')
                    )

                    if is_pkg_init:
                        assert pkg_file is not None
                        parsed_files.add(pkg_file)
                        parsed_files.add(os.path.normcase(os.path.abspath(pkg_file)))
                        pkg_index = self._get_package_export_index(pkg_file)
                        full_pkg_info: Optional[Dict[str, Any]] = None

                        for item in stmt.specific_items:
                            local_alias = item_aliases.get(item, item)
                            sub_file = (
                                self._find_submodule_file(mod_name, item, base_dir)
                                or pkg_index['submodule_reexports'].get(item)
                            )
                            if sub_file and os.path.exists(sub_file):
                                sub_stmts, sub_info = self._load_local_module(sub_file, parsed_files)
                                imported_stmts.extend(sub_stmts)
                                self._bind_module_and_submodules(
                                    local_alias, sub_info, local_modules, module_bindings,
                                    module_prefixes, symbol_to_prefix, local_classes, mem_structs
                                )
                                submodules[local_alias] = sub_info
                                imported_targets.update(sub_info['exports'].values())
                            elif item in pkg_index['reexports'] and item not in pkg_index['own_syms']:
                                def_file, orig_sym = pkg_index['reexports'][item]
                                sub_stmts, sub_info = self._load_local_module(def_file, parsed_files)
                                imported_stmts.extend(sub_stmts)
                                symbol_to_prefix.update(sub_info.get('symbol_to_prefix', {}))
                                local_classes.update(sub_info.get('classes', set()))
                                mem_structs.update(sub_info.get('mem_structs', {}))
                                imported_targets.update(sub_info['exports'].values())
                                target_sym = sub_info['exports'].get(orig_sym, f"{sub_info['prefix']}_{orig_sym}")
                                direct_symbols[local_alias] = target_sym
                                reexported_symbols[local_alias] = target_sym
                                imported_targets.add(target_sym)
                            elif item in pkg_index['own_syms']:
                                init_stmts, init_info = self._load_package_init_own_only(pkg_file, parsed_files)
                                imported_stmts.extend(init_stmts)
                                symbol_to_prefix.update(init_info.get('symbol_to_prefix', {}))
                                local_classes.update(init_info.get('classes', set()))
                                mem_structs.update(init_info.get('mem_structs', {}))
                                imported_targets.update(init_info['exports'].values())
                                target_sym = init_info['exports'].get(item, f"{init_info['prefix']}_{item}")
                                direct_symbols[local_alias] = target_sym
                                reexported_symbols[local_alias] = target_sym
                                imported_targets.add(target_sym)
                            else:
                                if full_pkg_info is None:
                                    mod_stmts, full_pkg_info = self._load_local_module(pkg_file, parsed_files)
                                    imported_stmts.extend(mod_stmts)
                                    symbol_to_prefix.update(full_pkg_info.get('symbol_to_prefix', {}))
                                    local_classes.update(full_pkg_info.get('classes', set()))
                                    mem_structs.update(full_pkg_info.get('mem_structs', {}))
                                    imported_targets.update(full_pkg_info['exports'].values())
                                target_sym = full_pkg_info['exports'].get(item, f"{full_pkg_info['prefix']}_{item}")
                                direct_symbols[local_alias] = target_sym
                                reexported_symbols[local_alias] = target_sym
                                imported_targets.add(target_sym)
                                if item in full_pkg_info.get('submodules', {}):
                                    s_info = full_pkg_info['submodules'][item]
                                    self._bind_module_and_submodules(
                                        local_alias, s_info, local_modules, module_bindings,
                                        module_prefixes, symbol_to_prefix, local_classes, mem_structs
                                    )
                                    submodules[local_alias] = s_info
                        continue

                    pkg_info = None
                    if pkg_file and os.path.exists(pkg_file):
                        mod_stmts, pkg_info = self._load_local_module(pkg_file, parsed_files)
                        imported_stmts.extend(mod_stmts)
                        symbol_to_prefix.update(pkg_info.get('symbol_to_prefix', {}))
                        local_classes.update(pkg_info.get('classes', set()))
                        mem_structs.update(pkg_info.get('mem_structs', {}))
                        imported_targets.update(pkg_info['exports'].values())

                    any_resolved = pkg_info is not None
                    for item in stmt.specific_items:
                        local_alias = item_aliases.get(item, item)
                        sub_file = self._find_submodule_file(mod_name, item, base_dir)
                        if sub_file and os.path.exists(sub_file):
                            any_resolved = True
                            sub_stmts, sub_info = self._load_local_module(sub_file, parsed_files)
                            imported_stmts.extend(sub_stmts)
                            self._bind_module_and_submodules(
                                local_alias, sub_info, local_modules, module_bindings,
                                module_prefixes, symbol_to_prefix, local_classes, mem_structs
                            )
                            submodules[local_alias] = sub_info
                            imported_targets.update(sub_info['exports'].values())
                        elif pkg_info is not None:
                            target_sym = pkg_info['exports'].get(item, f"{pkg_info['prefix']}_{item}")
                            direct_symbols[local_alias] = target_sym
                            reexported_symbols[local_alias] = target_sym
                            imported_targets.add(target_sym)
                            if item in pkg_info.get('submodules', {}):
                                sub_info = pkg_info['submodules'][item]
                                self._bind_module_and_submodules(
                                    local_alias, sub_info, local_modules, module_bindings,
                                    module_prefixes, symbol_to_prefix, local_classes, mem_structs
                                )
                                submodules[local_alias] = sub_info

                    if not any_resolved:
                        own_stmts.append(stmt)
                    continue

                file_path = None if mod_name == 'boot' else self._find_module_file(mod_name, base_dir)
                if file_path and os.path.exists(file_path):
                    mod_stmts, mod_info = self._load_local_module(file_path, parsed_files)
                    imported_stmts.extend(mod_stmts)
                    symbol_to_prefix.update(mod_info.get('symbol_to_prefix', {}))
                    local_classes.update(mod_info.get('classes', set()))
                    mem_structs.update(mod_info.get('mem_structs', {}))
                    imported_targets.update(mod_info['exports'].values())

                    if stmt.is_from_star:
                        for exp_name, target_sym in mod_info['exports'].items():
                            direct_symbols[exp_name] = target_sym
                            reexported_symbols[exp_name] = target_sym
                        for sub_name, sub_info in mod_info.get('submodules', {}).items():
                            self._bind_module_and_submodules(
                                sub_name, sub_info, local_modules, module_bindings,
                                module_prefixes, symbol_to_prefix, local_classes, mem_structs
                            )
                            submodules[sub_name] = sub_info
                    else:
                        bind_name = mod_alias if mod_alias else mod_name
                        self._bind_module_and_submodules(
                            bind_name, mod_info, local_modules, module_bindings,
                            module_prefixes, symbol_to_prefix, local_classes, mem_structs
                        )
                        if not mod_alias:
                            # Also bind mod_name if dotted
                            submodules[mod_name.split('.')[-1]] = mod_info
                        else:
                            submodules[mod_alias] = mod_info
                else:
                    # Standard/builtin module
                    own_stmts.append(stmt)
            else:
                # Non-import statement: handle top-level shadowing and rewrite calls/symbols
                if isinstance(stmt, FunctionDefStatement):
                    if stmt.name in direct_symbols:
                        del direct_symbols[stmt.name]
                    _append_rewritten(make_rewriter().visit_top_stmt(stmt))
                elif isinstance(stmt, ClassDefStatement):
                    if stmt.name in direct_symbols:
                        del direct_symbols[stmt.name]
                    _append_rewritten(make_rewriter().visit_top_stmt(stmt))
                elif isinstance(stmt, AssignmentStatement) and isinstance(stmt.variable, Variable):
                    make_rewriter().bind_top_level_assignment(stmt)
                    if stmt.variable.name in direct_symbols:
                        del direct_symbols[stmt.variable.name]
                    own_stmts.append(stmt)
                elif isinstance(stmt, UnpackAssignment):
                    stmt.value = make_rewriter().visit(stmt.value)
                    for t in stmt.targets:
                        t_name = t if isinstance(t, str) else (t.value if isinstance(t, StarredArg) and isinstance(t.value, str) else None)
                        if t_name and t_name in direct_symbols:
                            del direct_symbols[t_name]
                    own_stmts.append(stmt)
                else:
                    _append_rewritten(make_rewriter().visit_top_stmt(stmt))

        # Final pass with module_bindings in case functions defined before an import referenced module.attr
        if local_modules or module_bindings:
            final_mod_rewriter = CallRewriteTransformer(
                local_modules=local_modules,
                module_bindings=module_bindings,
                module_prefixes=module_prefixes,
                direct_symbols={},
                symbol_to_prefix=symbol_to_prefix,
                local_classes=local_classes,
                mem_structs=mem_structs,
                struct_ptr_vars=struct_ptr_vars,
            )
            final_own: List[Statement] = []
            for s in own_stmts:
                res_s = final_mod_rewriter.visit_top_stmt(s)
                if res_s is None:
                    continue
                if isinstance(res_s, list):
                    final_own.extend(res_s)
                else:
                    final_own.append(res_s)
            own_stmts = final_own

        return (
            imported_stmts,
            own_stmts,
            reexported_symbols,
            submodules,
            imported_targets,
            symbol_to_prefix,
            local_classes,
            mem_structs,
        )

    def resolve(
        self,
        ast: Program,
        base_dir: str,
        parsed_files: Optional[Set[str]] = None,
        is_root: bool = True
    ) -> Tuple[Program, Set[str]]:
        if parsed_files is None:
            parsed_files = set()
            is_root = True
        if is_root:
            self._root_dir = base_dir
            self._module_cache = {}
            self._loading_or_loaded = set(parsed_files)
            self._mem_structs = {}
            ast = _DunderNameTransformer("__main__").visit(ast)

        imported_stmts, own_stmts, _, _, _, _, _, _ = self._resolve_statements(
            ast.statements, base_dir, parsed_files
        )
        ast.statements = imported_stmts + own_stmts
        return ast, parsed_files
