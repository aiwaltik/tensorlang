# tensorlang/frontend/preprocessor/ast_namespacer.py
from typing import Any, Dict, List, Optional, Set
from tensorlang.ast import (
    ASTTransformer, Variable, KeywordArgument, FunctionCall, ArrayAccess,
    AttributeAccess, ObjectInstantiation, MethodCallExpr, ModuleAttribute,
    LambdaExpr, StarredArg, SliceExpr, CompClause,
    AssignmentStatement, IfStatement, IfElifStatement, WhileStatement, ForStatement,
    FunctionDefStatement, GlobalStatement, NonlocalStatement,
    ClassDefStatement, AttributeAssignment, ExceptClause, TryStatement,
    UnpackAssignment
)
from tensorlang.runtime import registry

_PASSTHROUGH_DECORATORS = frozenset({
    'property',
    'staticmethod',
    'abstractmethod',
    'abc.abstractmethod',
    'dataclass',
    'dataclasses.dataclass',
})


class _FullASTTransformer(ASTTransformer):
    """Compatibility alias for the reflective ASTTransformer."""


class NamespaceTransformer(ASTTransformer):
    """
    Prefixes names in an imported module to prevent naming collisions (namespacing).
    e.g. func() -> module_func().
    """

    BUILTIN_NAMES = {
        'self', 'None', 'True', 'False', '__super__', '__name__',
        'int', 'str', 'float', 'complex', 'bool', 'list', 'tuple', 'dict', 'set', 'frozenset',
        'object', 'ABC', 'dataclass', 'field',
        'BaseException', 'Exception', 'ArithmeticError', 'ZeroDivisionError',
        'OverflowError', 'FloatingPointError', 'LookupError', 'IndexError',
        'KeyError', 'ValueError', 'TypeError', 'NameError', 'AttributeError',
        'RuntimeError', 'OSError', 'FileNotFoundError',
    }

    def __init__(self, prefix: str, prefix_all: bool = True, exceptions: Optional[Set[str]] = None):
        super().__init__()
        self.prefix = prefix
        self.prefix_all = prefix_all
        self.exceptions = set(exceptions) if exceptions else set()
        self._class_names: Set[str] = set()

    def should_prefix(self, name: str, is_func: bool = False) -> bool:
        if not self.prefix_all:
            return False
        if not name or not isinstance(name, str):
            return False
        if name in self.exceptions or name in self.BUILTIN_NAMES or name.startswith('__'):
            return False
        if name.startswith(f"{self.prefix}_"):
            return False
        if registry.is_registered(None, name):
            return False
        return True

    def _prefix_name(self, name: str, is_func: bool = False) -> str:
        return f"{self.prefix}_{name}" if self.should_prefix(name, is_func=is_func) else name

    def _prefix_target_item(self, item: Any) -> Any:
        if isinstance(item, str):
            return self._prefix_name(item)
        if isinstance(item, StarredArg):
            item.value = self._prefix_name(item.value) if isinstance(item.value, str) else self.visit(item.value)
            return item
        return self.visit(item)

    def visit_Program(self, node):
        for s in node.statements:
            if isinstance(s, ClassDefStatement):
                self._class_names.add(s.name)
        return super().visit_Program(node)

    def visit_FunctionDefStatement(self, node: FunctionDefStatement) -> FunctionDefStatement:
        node.name = self._prefix_name(node.name, is_func=True)
        node.params = [self._prefix_name(p) for p in node.params]
        if node.defaults:
            node.defaults = {self._prefix_name(k): v for k, v in node.defaults.items()}
        if node.pos_only:
            node.pos_only = [self._prefix_name(p) for p in node.pos_only]
        if node.kw_only:
            node.kw_only = [self._prefix_name(p) for p in node.kw_only]
        if node.vararg:
            node.vararg = self._prefix_name(node.vararg)
        if node.kwarg:
            node.kwarg = self._prefix_name(node.kwarg)
        if node.decorators:
            node.decorators = [
                d if (d in _PASSTHROUGH_DECORATORS or d.endswith('.setter')) else self._prefix_name(d, is_func=True)
                for d in node.decorators
            ]
        return super().visit_FunctionDefStatement(node)

    def visit_GlobalStatement(self, node: GlobalStatement) -> GlobalStatement:
        node.names = [self._prefix_name(n) for n in node.names]
        return node

    def visit_NonlocalStatement(self, node: NonlocalStatement) -> NonlocalStatement:
        node.names = [self._prefix_name(n) for n in node.names]
        return node

    def visit_StarredArg(self, node: StarredArg) -> StarredArg:
        if isinstance(node.value, str):
            node.value = self._prefix_name(node.value)
            return node
        return super().visit_StarredArg(node)

    def visit_ForStatement(self, node: ForStatement) -> ForStatement:
        if isinstance(node.variable, list):
            node.variable = [self._prefix_name(v) if isinstance(v, str) else v for v in node.variable]
        return super().visit_ForStatement(node)

    def visit_UnpackAssignment(self, node: UnpackAssignment) -> UnpackAssignment:
        node.targets = [self._prefix_name(t) if isinstance(t, str) else t for t in node.targets]
        return super().visit_UnpackAssignment(node)

    def visit_ExceptClause(self, node: ExceptClause) -> ExceptClause:
        node.exc_types = [self._prefix_name(et, is_func=True) for et in (node.exc_types or [])]
        if node.target:
            node.target = self._prefix_name(node.target)
        return super().visit_ExceptClause(node)

    def visit_CompClause(self, node: CompClause) -> CompClause:
        if isinstance(node.target, list):
            node.target = [self._prefix_name(t) if isinstance(t, str) else t for t in node.target]
        elif isinstance(node.target, str):
            node.target = self._prefix_name(node.target)
        return super().visit_CompClause(node)

    def visit_LambdaExpr(self, node: LambdaExpr) -> LambdaExpr:
        node.params = [self._prefix_name(p) for p in node.params]
        if node.defaults:
            node.defaults = {self._prefix_name(k): v for k, v in node.defaults.items()}
        return super().visit_LambdaExpr(node)

    def visit_Variable(self, node: Variable) -> Variable:
        node.name = self._prefix_name(node.name)
        return node

    def visit_ArrayAccess(self, node: ArrayAccess) -> ArrayAccess:
        if isinstance(node.array, str):
            node.array = self._prefix_name(node.array)
        return super().visit_ArrayAccess(node)

    def visit_SliceExpr(self, node: SliceExpr) -> SliceExpr:
        if isinstance(node.object, str):
            node.object = self._prefix_name(node.object)
        return super().visit_SliceExpr(node)

    def visit_FunctionCall(self, node: FunctionCall) -> FunctionCall:
        is_cls_call = node.function in self._class_names
        if node.module is None and self.should_prefix(node.function, is_func=True):
            node.function = f"{self.prefix}_{node.function}"
            if not is_cls_call:
                for a in node.args:
                    if isinstance(a, KeywordArgument):
                        a.name = self._prefix_name(a.name)
        return super().visit_FunctionCall(node)

    def visit_ClassDefStatement(self, node: ClassDefStatement) -> ClassDefStatement:
        self._class_names.add(node.name)
        node.name = self._prefix_name(node.name, is_func=True)
        if node.base_class:
            node.base_class = self._prefix_name(node.base_class, is_func=True)
        if node.base_classes:
            node.base_classes = [self._prefix_name(b, is_func=True) for b in node.base_classes]
        for cv in (node.class_vars or []):
            cv.value = self.visit(cv.value)
        if getattr(node, 'dataclass_fields', None):
            node.dataclass_fields = [
                (fname, ftype, self.visit(fdef) if fdef is not None else None)
                for fname, ftype, fdef in node.dataclass_fields
            ]
        for m in node.methods:
            m.name = self._prefix_name(m.name, is_func=True)
            if m.defaults:
                m.defaults = {k: self.visit(v) for k, v in m.defaults.items()}
            saved_exc = set(self.exceptions)
            self.exceptions.update(m.params)
            self.exceptions.update(m.pos_only or [])
            self.exceptions.update(m.kw_only or [])
            if m.vararg:
                self.exceptions.add(m.vararg)
            if m.kwarg:
                self.exceptions.add(m.kwarg)
            m.body = self._transform_statements(m.body)
            self.exceptions = saved_exc
        return node

    def visit_ObjectInstantiation(self, node: ObjectInstantiation) -> ObjectInstantiation:
        node.class_name = self._prefix_name(node.class_name, is_func=True)
        return super().visit_ObjectInstantiation(node)


class CallRewriteTransformer(ASTTransformer):
    """
    Rewrites references to local module attributes, aliases, and imported symbols:
    - module.func() / alias.func() / pkg.submod.func() -> prefix_func()
    - module.attr / alias.attr / pkg.submod.attr -> prefix_attr
    - imported_func() / item_alias() -> prefix_func()
    - imported_var / item_alias -> prefix_var
    """

    def __init__(
        self,
        local_modules: Set[str],
        module_bindings: Optional[Dict[str, Dict[str, str]]] = None,
        module_prefixes: Optional[Dict[str, str]] = None,
        direct_symbols: Optional[Dict[str, str]] = None,
        symbol_to_prefix: Optional[Dict[str, str]] = None,
        local_classes: Optional[Set[str]] = None,
    ):
        super().__init__()
        self.local_modules = set(local_modules) if local_modules else set()
        self.module_bindings = dict(module_bindings) if module_bindings else {}
        self.module_prefixes = dict(module_prefixes) if module_prefixes else {}
        self.direct_symbols = dict(direct_symbols) if direct_symbols else {}
        self.symbol_to_prefix = dict(symbol_to_prefix) if symbol_to_prefix else {}
        self.local_classes = set(local_classes) if local_classes else set()
        self._shadowed_locals: Set[str] = set()

    @classmethod
    def _extract_dotted_name(cls, node: Any) -> Optional[str]:
        if isinstance(node, Variable):
            return node.name
        if isinstance(node, ModuleAttribute):
            return f"{node.module}.{node.attribute}"
        if isinstance(node, AttributeAccess):
            base = cls._extract_dotted_name(node.object)
            if base:
                return f"{base}.{node.attribute}"
        return None

    def _is_known_module(self, mod_name: Optional[str]) -> bool:
        if not mod_name:
            return False
        return (
            mod_name in self.module_bindings
            or mod_name in self.module_prefixes
            or mod_name in self.local_modules
        )

    def _resolve_module_member(self, mod_name: Optional[str], attr: str) -> Optional[str]:
        if not mod_name or not self._is_known_module(mod_name):
            return None
        if mod_name in self.module_bindings and attr in self.module_bindings[mod_name]:
            return self.module_bindings[mod_name][attr]
        if mod_name in self.module_prefixes:
            return f"{self.module_prefixes[mod_name]}_{attr}"
        if mod_name in self.local_modules:
            clean_mod = mod_name.lstrip('.').replace('.', '_')
            return f"{clean_mod}_{attr}"
        return None

    def _rewrite_str_ref(self, name: str, check_shadowed: bool = True) -> str:
        if name in self.direct_symbols and (not check_shadowed or name not in self._shadowed_locals):
            return self.direct_symbols[name]
        if '.' in name:
            mod, attr = name.rsplit('.', 1)
            target = self._resolve_module_member(mod, attr)
            if target:
                return target
        return name

    def _rewrite_kwargs_for_target(self, args: List[Any], target_func: str) -> None:
        if target_func in self.local_classes:
            return
        mod_prefix = self.symbol_to_prefix.get(target_func)
        if not mod_prefix:
            return
        for a in args:
            if isinstance(a, KeywordArgument) and not a.name.startswith(f"{mod_prefix}_"):
                a.name = f"{mod_prefix}_{a.name}"

    @classmethod
    def _collect_func_locals(cls, stmts: List[Any], globals_set: Set[str], out: Set[str]) -> None:
        for s in stmts or []:
            if isinstance(s, GlobalStatement):
                globals_set.update(s.names)
            elif isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                out.add(s.variable.name)
            elif isinstance(s, UnpackAssignment):
                for t in s.targets:
                    if isinstance(t, str):
                        out.add(t)
                    elif isinstance(t, StarredArg) and isinstance(t.value, str):
                        out.add(t.value)
            elif isinstance(s, ForStatement):
                if isinstance(s.variable, Variable):
                    out.add(s.variable.name)
                elif isinstance(s.variable, list):
                    for t in s.variable:
                        if isinstance(t, str):
                            out.add(t)
                        elif isinstance(t, StarredArg) and isinstance(t.value, str):
                            out.add(t.value)
                cls._collect_func_locals(s.body, globals_set, out)
                cls._collect_func_locals(s.else_body, globals_set, out)
            elif isinstance(s, (IfStatement, WhileStatement)):
                cls._collect_func_locals(s.body, globals_set, out)
                cls._collect_func_locals(s.else_body, globals_set, out)
            elif isinstance(s, IfElifStatement):
                for b in s.bodies:
                    cls._collect_func_locals(b, globals_set, out)
                cls._collect_func_locals(s.else_body, globals_set, out)
            elif isinstance(s, TryStatement):
                cls._collect_func_locals(s.body, globals_set, out)
                for cl in s.except_clauses:
                    if cl.target:
                        out.add(cl.target)
                    cls._collect_func_locals(cl.body, globals_set, out)
                cls._collect_func_locals(s.else_body, globals_set, out)
                cls._collect_func_locals(s.finally_body, globals_set, out)

    def visit_FunctionDefStatement(self, node: FunctionDefStatement) -> FunctionDefStatement:
        if node.defaults:
            node.defaults = {k: self.visit(v) for k, v in node.defaults.items()}
        old_shadowed = set(self._shadowed_locals)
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
        self._shadowed_locals |= local_vars
        node.body = self._transform_statements(node.body)
        self._shadowed_locals = old_shadowed
        return node

    def visit_GlobalStatement(self, node: GlobalStatement) -> GlobalStatement:
        node.names = [self.direct_symbols.get(n, n) for n in node.names]
        return node

    def visit_ClassDefStatement(self, node: ClassDefStatement) -> ClassDefStatement:
        if node.base_class:
            node.base_class = self._rewrite_str_ref(node.base_class, check_shadowed=False)
        if node.base_classes:
            node.base_classes = [self._rewrite_str_ref(b, check_shadowed=False) for b in node.base_classes]
        for cv in (node.class_vars or []):
            cv.value = self.visit(cv.value)
        if getattr(node, 'dataclass_fields', None):
            node.dataclass_fields = [
                (fname, ftype, self.visit(fdef) if fdef is not None else None)
                for fname, ftype, fdef in node.dataclass_fields
            ]
        node.methods = [self.visit(m) for m in node.methods]
        return node

    def visit_ModuleAttribute(self, node: ModuleAttribute):
        target = self._resolve_module_member(node.module, node.attribute)
        if target:
            return Variable(name=target)
        return node

    def visit_AttributeAccess(self, node: AttributeAccess):
        dotted_mod = self._extract_dotted_name(node.object)
        if dotted_mod and self._is_known_module(dotted_mod):
            target = self._resolve_module_member(dotted_mod, node.attribute)
            if target:
                return Variable(name=target)
        return super().visit_AttributeAccess(node)

    def visit_AttributeAssignment(self, node: AttributeAssignment):
        if isinstance(node.target, ModuleAttribute):
            target = self._resolve_module_member(node.target.module, node.target.attribute)
            if target:
                return AssignmentStatement(variable=Variable(name=target), value=self.visit(node.value))
        elif isinstance(node.target, AttributeAccess):
            dotted_mod = self._extract_dotted_name(node.target.object)
            if dotted_mod and self._is_known_module(dotted_mod):
                target = self._resolve_module_member(dotted_mod, node.target.attribute)
                if target:
                    return AssignmentStatement(variable=Variable(name=target), value=self.visit(node.value))
        return super().visit_AttributeAssignment(node)

    def visit_FunctionCall(self, node: FunctionCall):
        super().visit_FunctionCall(node)
        if node.module is not None:
            target = self._resolve_module_member(node.module, node.function)
            if target:
                node.function = target
                node.module = None
                self._rewrite_kwargs_for_target(node.args, target)
                if target in self.local_classes:
                    return ObjectInstantiation(class_name=target, args=node.args)
                return node
        else:
            if node.function in self.direct_symbols and node.function not in self._shadowed_locals:
                target = self.direct_symbols[node.function]
                node.function = target
                self._rewrite_kwargs_for_target(node.args, target)
                if target in self.local_classes:
                    return ObjectInstantiation(class_name=target, args=node.args)
                return node
            elif node.function in self.symbol_to_prefix:
                self._rewrite_kwargs_for_target(node.args, node.function)
        return node

    def visit_MethodCallExpr(self, node: MethodCallExpr):
        dotted_mod = self._extract_dotted_name(node.object)
        if dotted_mod and self._is_known_module(dotted_mod):
            target = self._resolve_module_member(dotted_mod, node.method_name)
            if target:
                args = [self.visit(a) for a in node.args]
                self._rewrite_kwargs_for_target(args, target)
                if target in self.local_classes:
                    return ObjectInstantiation(class_name=target, args=args)
                return FunctionCall(module=None, function=target, args=args)
        return super().visit_MethodCallExpr(node)

    def visit_ObjectInstantiation(self, node: ObjectInstantiation) -> ObjectInstantiation:
        super().visit_ObjectInstantiation(node)
        node.class_name = self._rewrite_str_ref(node.class_name)
        return node

    def visit_Variable(self, node: Variable) -> Variable:
        if node.name in self.direct_symbols and node.name not in self._shadowed_locals:
            return Variable(name=self.direct_symbols[node.name])
        return node

    def visit_ArrayAccess(self, node: ArrayAccess) -> ArrayAccess:
        if isinstance(node.array, str):
            node.array = self._rewrite_str_ref(node.array)
        return super().visit_ArrayAccess(node)

    def visit_SliceExpr(self, node: SliceExpr) -> SliceExpr:
        if isinstance(node.object, str):
            node.object = self._rewrite_str_ref(node.object)
        return super().visit_SliceExpr(node)


Namespacer = NamespaceTransformer

__all__ = [
    '_FullASTTransformer',
    'NamespaceTransformer',
    'CallRewriteTransformer',
    'Namespacer',
]
