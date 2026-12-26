# tensorlang/semantics/desugar_pkg/oop_lowerer.py
import copy
from typing import Any, Dict, List, Optional, Set, Tuple

from tensorlang.ast import (
    Statement, PrintStatement, AssignmentStatement,
    IfStatement, IfElifStatement, WhileStatement, ForStatement,
    FunctionDefStatement, ReturnStatement, ClassDefStatement,
    Expression, Variable, FunctionCall, KeywordArgument, StarredArg, DoubleStarredArg,
    ArrayAccess, ArrayAssignment, StringConcat, FString,
    Condition, LogicalCondition, MethodCallExpr, TupleLiteral, ArrayLiteral, DictLiteral,
    SetLiteral, SliceExpr, DelStatement,
    ObjectInstantiation, AttributeAccess, AttributeAssignment, BooleanLiteral, FloatLiteral,
    TryStatement, RaiseStatement,
)
from tensorlang.ast.visitor import ASTTransformer, any_node, find_nodes


class _PrivateMangler(ASTTransformer):
    """Mangles class-private (`__attr`) attribute accesses and method calls."""

    def __init__(self, cls_name: str) -> None:
        super().__init__()
        self.cls_name = cls_name

    def visit_AttributeAccess(self, node: AttributeAccess) -> AttributeAccess:
        super().visit_AttributeAccess(node)
        if OOPLowererMixin._is_private_ident(node.attribute):
            node.attribute = f"_{self.cls_name}{node.attribute}"
        return node

    def visit_MethodCallExpr(self, node: MethodCallExpr) -> MethodCallExpr:
        super().visit_MethodCallExpr(node)
        if OOPLowererMixin._is_private_ident(node.method_name):
            node.method_name = f"_{self.cls_name}{node.method_name}"
        return node


class OOPLowererMixin:
    """Mixin for OOP and exception lowering (Chapter 3 OOP & exceptions)."""

    temp_counter: int = 0

    @staticmethod
    def _is_private_ident(name: str) -> bool:
        return name.startswith('__') and not name.endswith('__')

    def _mangle_private_in_node(self, node: Any, cls_name: str) -> Any:
        if node is None or isinstance(node, (int, float, str, bool)):
            return node
        mangler = _PrivateMangler(cls_name)
        if isinstance(node, list):
            return mangler._transform_statements(node)
        return mangler.visit(node)

    def _collect_self_assigned_attrs(self, node: Any, out: Set[str]) -> None:
        for n in find_nodes(node, lambda x: isinstance(x, AttributeAssignment)):
            if isinstance(n.target.object, Variable) and n.target.object.name == 'self':
                out.add(n.target.attribute)

    def _collect_external_instance_attrs(self, node: Any, class_names: Set[str], out: Set[str]) -> None:
        for n in find_nodes(node, lambda x: isinstance(x, AttributeAssignment)):
            if isinstance(n.target.object, Variable):
                obj_n = n.target.object.name
                if obj_n not in class_names and obj_n != 'self':
                    out.add(n.target.attribute)

    @staticmethod
    def _eval_const_cond(cond: Any, const_env: Optional[Dict[str, Any]] = None) -> Optional[bool]:
        if isinstance(cond, BooleanLiteral):
            return bool(cond.value)
        if isinstance(cond, Condition):
            left = cond.left
            right = cond.right
            if const_env:
                if isinstance(left, Variable) and left.name in const_env:
                    left = const_env[left.name]
                if isinstance(right, Variable) and right.name in const_env:
                    right = const_env[right.name]
            if isinstance(left, BooleanLiteral) and right == 0:
                if cond.operator == '!=':
                    return bool(left.value)
                if cond.operator == '==':
                    return not bool(left.value)
            if isinstance(left, (int, str)) and isinstance(right, (int, str)) and type(left) is type(right):
                if cond.operator == '==':
                    return left == right
                if cond.operator == '!=':
                    return left != right
        return None

    @classmethod
    def _has_try_or_raise(cls, node: Any) -> bool:
        return any_node(node, lambda x: isinstance(x, (TryStatement, RaiseStatement)))

    def _desugar_oop(self, statements: List[Statement]) -> List[Statement]:
        BUILTIN_EXC_PARENTS = {
            'BaseException': None,
            'Exception': 'BaseException',
            'ArithmeticError': 'Exception',
            'ZeroDivisionError': 'ArithmeticError',
            'OverflowError': 'ArithmeticError',
            'FloatingPointError': 'ArithmeticError',
            'LookupError': 'Exception',
            'IndexError': 'LookupError',
            'KeyError': 'LookupError',
            'ValueError': 'Exception',
            'TypeError': 'Exception',
            'NameError': 'Exception',
            'AttributeError': 'Exception',
            'RuntimeError': 'Exception',
            'OSError': 'Exception',
            'FileNotFoundError': 'OSError',
        }
        BUILTIN_EXC_IDS = {
            'BaseException': 1,
            'Exception': 2,
            'ArithmeticError': 3,
            'ZeroDivisionError': 4,
            'OverflowError': 5,
            'FloatingPointError': 6,
            'LookupError': 7,
            'IndexError': 8,
            'KeyError': 9,
            'ValueError': 10,
            'TypeError': 11,
            'NameError': 12,
            'AttributeError': 13,
            'RuntimeError': 14,
            'OSError': 15,
            'FileNotFoundError': 16,
        }

        statements = [
            s for s in statements
            if not (
                isinstance(s, ClassDefStatement)
                and any(d in ('mem.struct', 'packed') for d in (getattr(s, 'decorators', None) or []))
            )
        ]

        class_stmts: Dict[str, ClassDefStatement] = {}
        for s in statements:
            if isinstance(s, ClassDefStatement):
                class_stmts[s.name] = s
        if not class_stmts and not self._has_try_or_raise(statements):
            return statements

        statements = copy.deepcopy(statements)
        class_stmts = {s.name: s for s in statements if isinstance(s, ClassDefStatement)}
        synth_exc_stmts: List[ClassDefStatement] = []
        for s in list(statements):
            if isinstance(s, ClassDefStatement):
                for b in (s.base_classes or []):
                    if b in BUILTIN_EXC_IDS and b not in class_stmts:
                        synth_cls = ClassDefStatement(
                            name=b,
                            base_class=None,
                            base_classes=[],
                            methods=[
                                FunctionDefStatement(
                                    name=f"{b}___init__",
                                    params=['self', 'msg'],
                                    defaults={'msg': ''},
                                    body=[
                                        AttributeAssignment(
                                            target=AttributeAccess(object=Variable('self'), attribute='_exc_msg'),
                                            value=Variable('msg')
                                        )
                                    ]
                                ),
                                FunctionDefStatement(
                                    name=f"{b}___str__",
                                    params=['self'],
                                    body=[
                                        ReturnStatement(
                                            value=AttributeAccess(object=Variable('self'), attribute='_exc_msg')
                                        )
                                    ]
                                )
                            ]
                        )
                        class_stmts[b] = synth_cls
                        synth_exc_stmts.append(synth_cls)
        if synth_exc_stmts:
            statements = synth_exc_stmts + list(statements)
        class_info: Dict[str, Dict[str, Any]] = {}

        # 0.5 Synthesize @dataclass methods (__init__, __repr__, __eq__, ordering, __hash__)
        for cls_name, cls_stmt in class_stmts.items():
            decs = list(cls_stmt.decorators or [])
            is_dc = any(
                d == 'dataclass' or d.startswith('dataclass(') or d.startswith('dataclasses.dataclass')
                for d in decs
            )
            if not is_dc:
                continue
            dc_init = not any('init=False' in d for d in decs)
            dc_repr = not any('repr=False' in d for d in decs)
            dc_eq = not any('eq=False' in d for d in decs)
            dc_order = any('order=True' in d for d in decs)
            dc_unsafe_hash = any('unsafe_hash=True' in d for d in decs)
            dc_frozen = any('frozen=True' in d for d in decs)

            raw_fields: List[Tuple[str, str, Any]] = []
            for b in (cls_stmt.base_classes or []):
                if b in class_stmts and class_stmts[b].dataclass_fields:
                    for bf in class_stmts[b].dataclass_fields:
                        raw_fields.append((bf[0], bf[1] if len(bf) > 1 else 'Any', bf[2] if len(bf) > 2 else None))
            for cf in (cls_stmt.dataclass_fields or []):
                raw_fields.append((cf[0], cf[1] if len(cf) > 1 else 'Any', cf[2] if len(cf) > 2 else None))

            cv_map = {cv.variable.name: cv.value for cv in (cls_stmt.class_vars or []) if isinstance(cv.variable, Variable)}
            dc_fields_by_name: Dict[str, Tuple[str, str, Any]] = {}
            dc_field_order: List[str] = []
            for f_n, f_t, f_d in raw_fields:
                if f_d is None and f_n in cv_map:
                    f_d = cv_map[f_n]
                if f_n not in dc_fields_by_name:
                    dc_field_order.append(f_n)
                dc_fields_by_name[f_n] = (f_n, f_t, f_d)
            dc_fields = [dc_fields_by_name[fn] for fn in dc_field_order]
            cls_stmt.dataclass_fields = list(dc_fields)

            for f_n, f_t, f_d in dc_fields:
                if f_d is not None and f_n not in cv_map:
                    cls_stmt.class_vars.append(AssignmentStatement(variable=Variable(f_n), value=copy.deepcopy(f_d)))

            existing_m_names = {
                m.name[len(cls_name) + 1:]
                for m in cls_stmt.methods
                if m.name.startswith(cls_name + '_')
            }

            if dc_init and '__init__' not in existing_m_names:
                init_params = ['self'] + [f[0] for f in dc_fields]
                init_defaults = {f[0]: copy.deepcopy(f[2]) for f in dc_fields if f[2] is not None}
                init_body: List[Statement] = [
                    AttributeAssignment(
                        target=AttributeAccess(object=Variable('self'), attribute=f[0]),
                        value=Variable(f[0]),
                    )
                    for f in dc_fields
                ]
                if '__post_init__' in existing_m_names:
                    init_body.append(MethodCallExpr(object=Variable('self'), method_name='__post_init__', args=[]))
                cls_stmt.methods.append(
                    FunctionDefStatement(
                        name=f"{cls_name}___init__",
                        params=init_params,
                        defaults=init_defaults,
                        body=init_body or [AssignmentStatement(variable=Variable('_dc_cmp'), value=0)],
                    )
                )

            if dc_repr and '__repr__' not in existing_m_names:
                if not dc_fields:
                    repr_val: Any = f"{cls_name}()"
                else:
                    f_parts: List[Any] = [f"{cls_name}("]
                    for idx_f, (f_n, f_t, f_d) in enumerate(dc_fields):
                        if idx_f > 0:
                            f_parts.append(", ")
                        is_str_f = (f_t in ('str', 'string')) or isinstance(f_d, str)
                        if is_str_f:
                            f_parts.append(f"{f_n}='")
                            f_parts.append(AttributeAccess(object=Variable('self'), attribute=f_n))
                            f_parts.append("'")
                        else:
                            f_parts.append(f"{f_n}=")
                            f_parts.append(AttributeAccess(object=Variable('self'), attribute=f_n))
                    f_parts.append(")")
                    repr_val = FString(parts=f_parts)
                cls_stmt.methods.append(
                    FunctionDefStatement(
                        name=f"{cls_name}___repr__",
                        params=['self'],
                        body=[ReturnStatement(value=repr_val)],
                    )
                )

            if dc_eq and '__eq__' not in existing_m_names:
                if not dc_fields:
                    eq_body: List[Statement] = [ReturnStatement(value=BooleanLiteral(True))]
                else:
                    eq_cond: Any = Condition(
                        left=AttributeAccess(object=Variable('self'), attribute=dc_fields[0][0]),
                        operator='==',
                        right=AttributeAccess(object=Variable('other'), attribute=dc_fields[0][0]),
                    )
                    for f_n, _, _ in dc_fields[1:]:
                        eq_cond = LogicalCondition(
                            left=eq_cond,
                            operator='and',
                            right=Condition(
                                left=AttributeAccess(object=Variable('self'), attribute=f_n),
                                operator='==',
                                right=AttributeAccess(object=Variable('other'), attribute=f_n),
                            ),
                        )
                    eq_body = [
                        AssignmentStatement(variable=Variable('_dc_cmp'), value=eq_cond),
                        ReturnStatement(value=Variable('_dc_cmp')),
                    ]
                cls_stmt.methods.append(
                    FunctionDefStatement(
                        name=f"{cls_name}___eq__",
                        params=['self', 'other'],
                        return_type='bool',
                        body=eq_body,
                    )
                )

            if dc_order:
                for dunder_n, cmp_op in (('__lt__', '<'), ('__le__', '<='), ('__gt__', '>'), ('__ge__', '>=')):
                    if dunder_n not in existing_m_names:
                        if not dc_fields:
                            ord_body: List[Statement] = [ReturnStatement(value=BooleanLiteral(cmp_op in ('<=', '>=')))]
                        else:
                            ord_body = []
                            for f_n, _, _ in dc_fields[:-1]:
                                ord_body.append(
                                    IfStatement(
                                        condition=Condition(
                                            left=AttributeAccess(object=Variable('self'), attribute=f_n),
                                            operator='!=',
                                            right=AttributeAccess(object=Variable('other'), attribute=f_n),
                                        ),
                                        body=[
                                            AssignmentStatement(
                                                variable=Variable('_dc_cmp'),
                                                value=Condition(
                                                    left=AttributeAccess(object=Variable('self'), attribute=f_n),
                                                    operator=cmp_op,
                                                    right=AttributeAccess(object=Variable('other'), attribute=f_n),
                                                ),
                                            ),
                                            ReturnStatement(value=Variable('_dc_cmp')),
                                        ],
                                    )
                                )
                            last_f = dc_fields[-1][0]
                            ord_body.extend([
                                AssignmentStatement(
                                    variable=Variable('_dc_cmp'),
                                    value=Condition(
                                        left=AttributeAccess(object=Variable('self'), attribute=last_f),
                                        operator=cmp_op,
                                        right=AttributeAccess(object=Variable('other'), attribute=last_f),
                                    ),
                                ),
                                ReturnStatement(value=Variable('_dc_cmp')),
                            ])
                        cls_stmt.methods.append(
                            FunctionDefStatement(
                                name=f"{cls_name}_{dunder_n}",
                                params=['self', 'other'],
                                return_type='bool',
                                body=ord_body,
                            )
                        )

            if (dc_unsafe_hash or dc_frozen) and '__hash__' not in existing_m_names:
                cls_stmt.methods.append(
                    FunctionDefStatement(
                        name=f"{cls_name}___hash__",
                        params=['self'],
                        body=[ReturnStatement(value=12345)],
                    )
                )

        # 1. Name mangling and initial class table
        for cls_name, cls_stmt in class_stmts.items():
            for cv in cls_stmt.class_vars:
                if self._is_private_ident(cv.variable.name):
                    cv.variable.name = f"_{cls_name}{cv.variable.name}"
                cv.value = self._mangle_private_in_node(cv.value, cls_name)

            own_methods: Dict[str, FunctionDefStatement] = {}
            own_prop_getters: Dict[str, FunctionDefStatement] = {}
            own_prop_setters: Dict[str, FunctionDefStatement] = {}
            own_static: Set[str] = set()
            own_abstract: Set[str] = set()

            for m in cls_stmt.methods:
                m.orig_def_class = cls_name
                m.body = self._mangle_private_in_node(m.body, cls_name)
                if m.defaults:
                    m.defaults = {k: self._mangle_private_in_node(v, cls_name) for k, v in m.defaults.items()}
                decs = list(m.decorators or [])
                m.decorators = []

                if m.name.startswith(f"{cls_name}__prop_get_"):
                    p_name = m.name[len(f"{cls_name}__prop_get_"):]
                    own_prop_getters[p_name] = m
                elif m.name.startswith(f"{cls_name}__prop_set_"):
                    p_name = m.name[len(f"{cls_name}__prop_set_"):]
                    own_prop_setters[p_name] = m
                else:
                    orig_m = m.name[len(cls_name) + 1:]
                    if self._is_private_ident(orig_m):
                        orig_m = f"_{cls_name}{orig_m}"
                        m.name = f"{cls_name}_{orig_m}"
                    own_methods[orig_m] = m
                    if 'staticmethod' in decs:
                        own_static.add(orig_m)
                    if any(d in ('abstractmethod', 'abc.abstractmethod') for d in decs):
                        own_abstract.add(orig_m)

            bases = [b for b in (cls_stmt.base_classes or []) if b not in ('object', 'ABC', 'abc.ABC')]
            is_abc = any(b in ('ABC', 'abc.ABC') for b in (cls_stmt.base_classes or []))
            class_info[cls_name] = {
                'stmt': cls_stmt,
                'bases': bases,
                'is_abc': is_abc,
                'own_methods': own_methods,
                'own_prop_getters': own_prop_getters,
                'own_prop_setters': own_prop_setters,
                'own_static': own_static,
                'own_abstract': own_abstract,
                'own_class_vars': {cv.variable.name: cv.value for cv in cls_stmt.class_vars},
            }

        # 2. Compute MRO (C3 linearization with DFS fallback), inherit methods/properties/class_vars, synthesize __str__
        def dfs_mro(c_name: str, visited: Optional[Set[str]] = None) -> List[str]:
            if visited is None:
                visited = set()
            if c_name in visited or c_name not in class_info:
                return []
            visited.add(c_name)
            res = [c_name]
            for b in class_info[c_name]['bases']:
                for anc in dfs_mro(b, visited):
                    if anc not in res:
                        res.append(anc)
            return res

        def c3_mro(c_name: str, visiting: Optional[Set[str]] = None) -> List[str]:
            if c_name not in class_info:
                return []
            if visiting is None:
                visiting = set()
            if c_name in visiting:
                raise ValueError(f"Cycle in inheritance hierarchy for {c_name}")
            visiting.add(c_name)
            bases = [b for b in class_info[c_name]['bases'] if b in class_info]
            seqs: List[List[str]] = [c3_mro(b, set(visiting)) for b in bases]
            if bases:
                seqs.append(list(bases))
            res = [c_name]
            seqs = [s for s in seqs if s]
            while seqs:
                candidate = None
                for s in seqs:
                    head = s[0]
                    if not any(head in t[1:] for t in seqs):
                        candidate = head
                        break
                if candidate is None:
                    raise ValueError(f"Inconsistent MRO for {c_name}")
                res.append(candidate)
                seqs = [[x for x in s if x != candidate] for s in seqs]
                seqs = [s for s in seqs if s]
            return res

        def compute_mro(c_name: str) -> List[str]:
            try:
                return c3_mro(c_name)
            except ValueError:
                return dfs_mro(c_name)

        for cls_name, info in class_info.items():
            mro = compute_mro(cls_name)
            info['mro'] = mro
            info['stmt'].mro = mro

            unimpl: Set[str] = set()
            for anc in reversed(mro):
                anc_info = class_info[anc]
                unimpl |= anc_info['own_abstract']
                concrete = set(anc_info['own_methods'].keys()) - anc_info['own_abstract']
                unimpl -= concrete
            info['unimplemented_abstract'] = unimpl

            eff_methods = dict(info['own_methods'])
            eff_getters = dict(info['own_prop_getters'])
            eff_setters = dict(info['own_prop_setters'])
            eff_static = set(info['own_static'])
            eff_class_vars: Dict[str, str] = {k: cls_name for k in info['own_class_vars']}

            cls_stmt = info['stmt']
            for anc in mro[1:]:
                anc_info = class_info[anc]
                for m_name, m_stmt in anc_info['own_methods'].items():
                    if m_name not in eff_methods:
                        cloned_m = copy.deepcopy(m_stmt)
                        cloned_m.name = f"{cls_name}_{m_name}"
                        cloned_m.orig_def_class = getattr(m_stmt, 'orig_def_class', anc)
                        eff_methods[m_name] = cloned_m
                        cls_stmt.methods.append(cloned_m)
                        if m_name in anc_info['own_static']:
                            eff_static.add(m_name)
                for p_name, g_stmt in anc_info['own_prop_getters'].items():
                    if p_name not in eff_getters:
                        cloned_g = copy.deepcopy(g_stmt)
                        cloned_g.name = f"{cls_name}__prop_get_{p_name}"
                        cloned_g.orig_def_class = getattr(g_stmt, 'orig_def_class', anc)
                        eff_getters[p_name] = cloned_g
                        cls_stmt.methods.append(cloned_g)
                for p_name, s_stmt in anc_info['own_prop_setters'].items():
                    if p_name not in eff_setters:
                        cloned_s = copy.deepcopy(s_stmt)
                        cloned_s.name = f"{cls_name}__prop_set_{p_name}"
                        cloned_s.orig_def_class = getattr(s_stmt, 'orig_def_class', anc)
                        eff_setters[p_name] = cloned_s
                        cls_stmt.methods.append(cloned_s)
                for cv_name in anc_info['own_class_vars']:
                    if cv_name not in eff_class_vars:
                        eff_class_vars[cv_name] = anc

            if '__str__' not in eff_methods:
                if '__repr__' in eff_methods:
                    cloned_repr = copy.deepcopy(eff_methods['__repr__'])
                    cloned_repr.name = f"{cls_name}___str__"
                    eff_methods['__str__'] = cloned_repr
                    cls_stmt.methods.append(cloned_repr)
                else:
                    default_str_m = FunctionDefStatement(
                        name=f"{cls_name}___str__",
                        params=['self'],
                        body=[
                            ReturnStatement(
                                value=FString(
                                    parts=[
                                        f"<__main__.{cls_name} object at ",
                                        FunctionCall(module=None, function='__format_hex_addr__', args=[Variable('self')]),
                                        ">"
                                    ]
                                )
                            )
                        ],
                    )
                    eff_methods['__str__'] = default_str_m
                    cls_stmt.methods.append(default_str_m)

            info['methods'] = eff_methods
            info['prop_getters'] = eff_getters
            info['prop_setters'] = eff_setters
            info['static_methods'] = eff_static
            info['class_vars'] = eff_class_vars

        # 3. Collect defined attributes and class var initializers
        cls_var_init_stmts: List[Statement] = []
        for cls_name, info in class_info.items():
            for cv_name, cv_val in info['own_class_vars'].items():
                cls_var_init_stmts.append(
                    AssignmentStatement(variable=Variable(f"__clsattr_{cls_name}_{cv_name}"), value=copy.deepcopy(cv_val))
                )

        external_inst_attrs: Set[str] = set()
        self._collect_external_instance_attrs(statements, set(class_info.keys()), external_inst_attrs)

        for cls_name, info in class_info.items():
            defined_attrs: Set[str] = set(info['class_vars'].keys()) | set(info['prop_getters'].keys())
            self_assigned: Set[str] = set()
            for anc in info['mro']:
                for m_stmt in class_info[anc]['own_methods'].values():
                    self._collect_self_assigned_attrs(m_stmt.body, self_assigned)
            for m_stmt in info['stmt'].methods:
                self._collect_self_assigned_attrs(m_stmt.body, self_assigned)
            self_assigned -= set(info['prop_setters'].keys())
            self_assigned -= set(info['prop_getters'].keys())
            defined_attrs |= self_assigned
            info['defined_attrs'] = defined_attrs
            info['self_assigned_attrs'] = self_assigned

        all_instance_assigned_attrs: Set[str] = set(external_inst_attrs)
        for info in class_info.values():
            all_instance_assigned_attrs |= info['self_assigned_attrs']

        # 3.5 Per-class hierarchy attribute offset layout & dynamic slot sizes
        class_attribute_maps: Dict[str, Dict[str, int]] = {}
        class_slot_sizes: Dict[str, int] = {}

        def _recompute_slot_size(c_name: str, cmap: Dict[str, int]) -> int:
            distinct_offs = set(cmap.values())
            needed = (max(distinct_offs) + 4) if distinct_offs else 2
            num_slots = len(distinct_offs)
            if needed <= 128 and num_slots <= 30:
                slot_sz = 128
            else:
                min_req = max(needed, 132 if num_slots > 30 else needed)
                slot_sz = ((min_req + 31) // 32) * 32
            class_slot_sizes[c_name] = slot_sz
            if c_name in class_info:
                class_info[c_name]['stmt'].attribute_offsets = dict(cmap)
                class_info[c_name]['stmt'].slot_size = slot_sz
            return slot_sz

        def _compute_cls_offsets(c_name: str, visiting: Optional[Set[str]] = None) -> Dict[str, int]:
            if c_name in class_attribute_maps:
                return class_attribute_maps[c_name]
            if visiting is None:
                visiting = set()
            if c_name in visiting or c_name not in class_info:
                return {}
            visiting = visiting | {c_name}

            c_info = class_info[c_name]
            c_stmt = c_info['stmt']
            cmap: Dict[str, int] = {}
            bases = [b for b in c_info['bases'] if b in class_info]
            if bases:
                cmap.update(_compute_cls_offsets(bases[0], visiting))
                next_off = (max(cmap.values()) + 4) if cmap else 2
                for b_extra in bases[1:]:
                    b_map = _compute_cls_offsets(b_extra, visiting)
                    for k, _ in sorted(b_map.items(), key=lambda kv: kv[1]):
                        if k not in cmap:
                            cmap[k] = next_off
                            next_off += 4
            else:
                next_off = 2

            excluded = (
                {'__class__'}
                | set(c_info['methods'].keys())
                | set(c_info['prop_getters'].keys())
                | set(c_info['prop_setters'].keys())
            )
            candidates: List[str] = []
            for a in getattr(c_stmt, 'attributes', None) or []:
                if isinstance(a, str):
                    candidates.append(a)
            for df in getattr(c_stmt, 'dataclass_fields', None) or []:
                if isinstance(df, (tuple, list)) and df and isinstance(df[0], str):
                    candidates.append(df[0])
            for cv_name in c_info['own_class_vars'].keys():
                candidates.append(cv_name)
            for m_stmt in c_info['own_methods'].values():
                for aa in find_nodes(m_stmt.body, lambda x: isinstance(x, AttributeAssignment)):
                    if isinstance(aa.target.object, Variable) and aa.target.object.name == 'self':
                        candidates.append(aa.target.attribute)
            for m_stmt in c_info['own_methods'].values():
                for ac in find_nodes(m_stmt.body, lambda x: isinstance(x, AttributeAccess)):
                    if isinstance(ac.object, Variable) and ac.object.name == 'self':
                        candidates.append(ac.attribute)

            for attr in candidates:
                if not attr or attr in excluded:
                    continue
                if attr not in cmap:
                    cmap[attr] = next_off
                    next_off += 4

            class_attribute_maps[c_name] = cmap
            _recompute_slot_size(c_name, cmap)
            return cmap

        for cls_name in class_info:
            _compute_cls_offsets(cls_name)

        self.class_attribute_maps = class_attribute_maps
        self.class_slot_sizes = class_slot_sizes
        self.max_object_slot_size = max([128] + list(class_slot_sizes.values()))

        # Track methods returning objects (e.g. Counter.__add__ returning Counter(...))
        func_return_obj: Dict[str, str] = {}
        for cls_name, info in class_info.items():
            for m_stmt in info['stmt'].methods:
                for b_s in m_stmt.body:
                    if isinstance(b_s, ReturnStatement) and isinstance(b_s.value, ObjectInstantiation):
                        func_return_obj[m_stmt.name] = b_s.value.class_name

        top_user_funcs: Dict[str, FunctionDefStatement] = {
            s.name: s for s in statements if isinstance(s, FunctionDefStatement)
        }
        specialized_user_funcs: Dict[Tuple[str, Tuple[Tuple[int, str], ...]], FunctionDefStatement] = {}
        specialized_template_names: Set[str] = set()
        getitem_specializations: Dict[Tuple[str, Any], str] = {}

        BIN_OP_DUNDERS = {
            '+': '__add__',
            '-': '__sub__',
            '*': '__mul__',
            '/': '__truediv__',
            '//': '__floordiv__',
            '%': '__mod__',
        }
        CMP_OP_DUNDERS = {
            '==': '__eq__',
            '!=': '__ne__',
            '<': '__lt__',
            '>': '__gt__',
            '<=': '__le__',
            '>=': '__ge__',
        }

        user_exc_ids: Dict[str, int] = {}
        for idx_c, c_name in enumerate(class_info.keys()):
            if c_name in BUILTIN_EXC_IDS:
                user_exc_ids[c_name] = BUILTIN_EXC_IDS[c_name]
            else:
                user_exc_ids[c_name] = 100 + idx_c

        def get_matching_exc_ids(target_type: str) -> Tuple[bool, List[int]]:
            if target_type in ('BaseException', 'Exception'):
                return True, []
            matched: Set[int] = set()
            for b_name, b_id in BUILTIN_EXC_IDS.items():
                cur = b_name
                while cur is not None:
                    if cur == target_type:
                        matched.add(b_id)
                        break
                    cur = BUILTIN_EXC_PARENTS.get(cur)
            for c_name, c_info in class_info.items():
                for anc in c_info['mro']:
                    if anc == target_type:
                        matched.add(user_exc_ids[c_name])
                        break
                    if anc in BUILTIN_EXC_IDS:
                        cur = anc
                        while cur is not None:
                            if cur == target_type:
                                matched.add(user_exc_ids[c_name])
                                break
                            cur = BUILTIN_EXC_PARENTS.get(cur)
            return False, sorted(matched)

        def infer_expr_obj_class(
            expr: Any,
            scope_objs: Dict[str, str],
            scope_seq_objs: Optional[Dict[str, str]] = None,
        ) -> Optional[str]:
            if isinstance(expr, Variable):
                return scope_objs.get(expr.name)
            if isinstance(expr, ObjectInstantiation):
                return expr.class_name
            if isinstance(expr, FunctionCall) and expr.module is None:
                if expr.function in class_info and expr.function not in BUILTIN_EXC_IDS:
                    return expr.function
                if isinstance(expr.function, str) and expr.function in scope_objs:
                    c_n = scope_objs[expr.function]
                    if c_n in class_info and '__call__' in class_info[c_n]['methods']:
                        return func_return_obj.get(f"{c_n}___call__")
                return func_return_obj.get(expr.function)
            if isinstance(expr, ArrayAccess) and scope_seq_objs:
                arr_n = expr.array if isinstance(expr.array, str) else (expr.array.name if isinstance(expr.array, Variable) else None)
                if arr_n and arr_n in scope_seq_objs:
                    return scope_seq_objs[arr_n]
            if isinstance(expr, Expression) and expr.operator in BIN_OP_DUNDERS:
                l_cls = infer_expr_obj_class(expr.left, scope_objs, scope_seq_objs)
                if l_cls and l_cls in class_info:
                    dunder = BIN_OP_DUNDERS[expr.operator]
                    m_fn = f"{l_cls}_{dunder}"
                    return func_return_obj.get(m_fn)
            return None

        def get_specialized_getitem(cls_name: str, lit_val: Any) -> str:
            key = (cls_name, lit_val)
            if key in getitem_specializations:
                return getitem_specializations[key]
            orig_m = class_info[cls_name]['methods']['__getitem__']
            spec_idx = len(getitem_specializations)
            spec_name = f"{cls_name}___getitem____lit_{spec_idx}"
            getitem_specializations[key] = spec_name

            cloned = copy.deepcopy(orig_m)
            cloned.name = spec_name
            param_name = cloned.params[1] if len(cloned.params) >= 2 else None
            const_env = {param_name: lit_val} if param_name else {}
            s_objs = {'self': cls_name}
            s_attrs = {'self': set(class_info[cls_name]['defined_attrs'])}
            cloned.body = lower_block(cloned.body, s_objs, s_attrs, owner_cls=cls_name, orig_def_cls=getattr(orig_m, 'orig_def_class', cls_name), const_env=const_env)
            class_info[cls_name]['stmt'].methods.append(cloned)
            return spec_name

        def lower_expr(
            node: Any,
            scope_objs: Dict[str, str],
            scope_attrs: Dict[str, Set[str]],
            owner_cls: Optional[str] = None,
            orig_def_cls: Optional[str] = None,
            in_cond_context: bool = False,
            const_env: Optional[Dict[str, Any]] = None,
        ) -> Any:
            if node is None or isinstance(node, (int, float, str, bool, BooleanLiteral, FloatLiteral)):
                return node
            if isinstance(node, list):
                return [lower_expr(item, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env) for item in node]

            if isinstance(node, ObjectInstantiation):
                c_name = node.class_name
                if c_name in class_info:
                    unimpl = class_info[c_name]['unimplemented_abstract']
                    if unimpl:
                        first_abs = sorted(unimpl)[0]
                        raise TypeError(f"Can't instantiate abstract class {c_name} with abstract method {first_abs}")
                    if '__init__' in class_info[c_name]['methods']:
                        node.init_func = f"{c_name}___init__"
                    node.slot_size = class_slot_sizes.get(c_name, 128)
                node.args = [lower_expr(a, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env) for a in node.args]
                return node

            if isinstance(node, AttributeAccess):
                node.object = lower_expr(node.object, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                attr = node.attribute
                if isinstance(node.object, Variable) and node.object.name in class_info:
                    c_name = node.object.name
                    if attr == '__class__':
                        return "<class 'type'>"
                    if attr in class_info[c_name]['class_vars']:
                        def_c = class_info[c_name]['class_vars'][attr]
                        return Variable(f"__clsattr_{def_c}_{attr}")
                    raise AttributeError(f"type object '{c_name}' has no attribute '{attr}'")

                obj_cls = infer_expr_obj_class(node.object, scope_objs)
                if obj_cls and obj_cls in class_info:
                    if attr == '__class__':
                        return f"<class '__main__.{obj_cls}'>"
                    c_info = class_info[obj_cls]
                    if attr in c_info['prop_getters']:
                        return FunctionCall(module=None, function=f"{obj_cls}__prop_get_{attr}", args=[node.object])
                    known_attrs = scope_attrs.get(node.object.name, c_info['defined_attrs']) if isinstance(node.object, Variable) else c_info['defined_attrs']
                    if attr not in known_attrs:
                        raise AttributeError(f"'{obj_cls}' object has no attribute '{attr}'")
                    if attr in c_info['class_vars']:
                        def_c = c_info['class_vars'][attr]
                        if attr not in all_instance_assigned_attrs:
                            return Variable(f"__clsattr_{def_c}_{attr}")
                        node.fallback_cls_var = f"__clsattr_{def_c}_{attr}"
                    node.owner_class = obj_cls
                    if attr in class_attribute_maps.get(obj_cls, {}):
                        node.attr_offset = class_attribute_maps[obj_cls][attr]
                return node

            if isinstance(node, MethodCallExpr):
                if isinstance(node.object, Variable) and node.object.name == '__super__':
                    args = [lower_expr(a, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env) for a in node.args]
                    if owner_cls and owner_cls in class_info:
                        mro = class_info[owner_cls]['mro']
                        start_c = orig_def_cls or owner_cls
                        idx = mro.index(start_c) if start_c in mro else 0
                        for parent_c in mro[idx + 1:]:
                            if node.method_name in class_info[parent_c]['own_methods']:
                                return FunctionCall(module=None, function=f"{parent_c}_{node.method_name}", args=[Variable('self')] + args)
                    raise AttributeError(f"'super' object has no attribute '{node.method_name}'")

                node.object = lower_expr(node.object, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                args = [lower_expr(a, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env) for a in node.args]
                node.args = args

                if isinstance(node.object, Variable) and node.object.name in class_info:
                    c_name = node.object.name
                    if node.method_name in class_info[c_name]['methods']:
                        return FunctionCall(module=None, function=f"{c_name}_{node.method_name}", args=args)
                    raise AttributeError(f"type object '{c_name}' has no attribute '{node.method_name}'")

                obj_cls = infer_expr_obj_class(node.object, scope_objs)
                if obj_cls and obj_cls in class_info:
                    c_info = class_info[obj_cls]
                    if node.method_name in c_info['static_methods']:
                        return FunctionCall(module=None, function=f"{obj_cls}_{node.method_name}", args=args)
                    if node.method_name in c_info['methods']:
                        return FunctionCall(module=None, function=f"{obj_cls}_{node.method_name}", args=[node.object] + args)
                    raise AttributeError(f"'{obj_cls}' object has no attribute '{node.method_name}'")
                return node

            if isinstance(node, FunctionCall):
                if node.module is None and node.function in class_info and node.function not in BUILTIN_EXC_IDS:
                    return lower_expr(ObjectInstantiation(class_name=node.function, args=node.args), scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                if node.module is None and node.function == 'isinstance' and len(node.args) == 2:
                    arg0 = lower_expr(node.args[0], scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    arg1 = node.args[1]
                    obj_cls = infer_expr_obj_class(arg0, scope_objs)
                    if obj_cls and obj_cls in class_info and isinstance(arg1, Variable):
                        target_cls = arg1.name
                        is_inst = target_cls in class_info[obj_cls]['mro']
                        return BooleanLiteral(is_inst)

                orig_arg_classes = [
                    None if isinstance(a, KeywordArgument) else infer_expr_obj_class(a, scope_objs)
                    for a in node.args
                ]
                args = [lower_expr(a, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env) for a in node.args]

                if node.module is None and node.function == 'print':
                    new_args = []
                    for idx, a in enumerate(args):
                        if isinstance(a, KeywordArgument):
                            new_args.append(a)
                        else:
                            a_cls = orig_arg_classes[idx] or infer_expr_obj_class(a, scope_objs)
                            if a_cls and a_cls in class_info:
                                a = FunctionCall(module=None, function=f"{a_cls}___str__", args=[a])
                            new_args.append(a)
                    node.args = new_args
                    node.arguments = new_args
                    return node

                node.args = args
                node.arguments = args

                if node.module is None and node.function == 'str' and len(args) == 1:
                    obj_cls = orig_arg_classes[0] or infer_expr_obj_class(args[0], scope_objs)
                    if obj_cls and obj_cls in class_info:
                        return FunctionCall(module=None, function=f"{obj_cls}___str__", args=[args[0]])

                if node.module is None and node.function == 'repr' and len(args) == 1:
                    obj_cls = orig_arg_classes[0] or infer_expr_obj_class(args[0], scope_objs)
                    if obj_cls and obj_cls in class_info:
                        target_m = '__repr__' if '__repr__' in class_info[obj_cls]['methods'] else '__str__'
                        return FunctionCall(module=None, function=f"{obj_cls}_{target_m}", args=[args[0]])

                if node.module is None and node.function == 'hash' and len(args) == 1:
                    obj_cls = orig_arg_classes[0] or infer_expr_obj_class(args[0], scope_objs)
                    if obj_cls and obj_cls in class_info:
                        if '__hash__' in class_info[obj_cls]['methods']:
                            return FunctionCall(module=None, function=f"{obj_cls}___hash__", args=[args[0]])
                        if '__eq__' in class_info[obj_cls]['methods']:
                            raise TypeError(f"unhashable type: '{obj_cls}'")
                        return 12345

                if node.module is None and node.function == 'bool' and len(args) == 1:
                    obj_cls = orig_arg_classes[0] or infer_expr_obj_class(args[0], scope_objs)
                    if obj_cls and obj_cls in class_info and '__bool__' in class_info[obj_cls]['methods']:
                        return FunctionCall(module=None, function=f"{obj_cls}___bool__", args=[args[0]])

                if node.module is None and node.function == 'len' and len(args) == 1:
                    obj_cls = orig_arg_classes[0] or infer_expr_obj_class(args[0], scope_objs)
                    if obj_cls and obj_cls in class_info and '__len__' in class_info[obj_cls]['methods']:
                        return FunctionCall(module=None, function=f"{obj_cls}___len__", args=[args[0]])

                if node.module is None and isinstance(node.function, str) and node.function in scope_objs:
                    obj_cls = scope_objs[node.function]
                    if obj_cls in class_info and '__call__' in class_info[obj_cls]['methods']:
                        return FunctionCall(module=None, function=f"{obj_cls}___call__", args=[Variable(node.function)] + args)

                if node.module is None and node.function in top_user_funcs:
                    obj_arg_sig = []
                    for idx, a in enumerate(args):
                        a_cls = infer_expr_obj_class(a, scope_objs)
                        if a_cls:
                            obj_arg_sig.append((idx, a_cls))
                    if obj_arg_sig:
                        sig_tuple = tuple(obj_arg_sig)
                        spec_key = (node.function, sig_tuple)
                        specialized_template_names.add(node.function)
                        if spec_key not in specialized_user_funcs:
                            orig_fn = top_user_funcs[node.function]
                            suffix = "_".join(f"{i}_{c}" for i, c in sig_tuple)
                            spec_fn_name = f"{node.function}__obj_{suffix}"
                            spec_fn = copy.deepcopy(orig_fn)
                            spec_fn.name = spec_fn_name
                            specialized_user_funcs[spec_key] = spec_fn
                            fn_objs: Dict[str, str] = {}
                            fn_attrs: Dict[str, Set[str]] = {}
                            for i, c in sig_tuple:
                                if i < len(spec_fn.params):
                                    p_n = spec_fn.params[i]
                                    fn_objs[p_n] = c
                                    fn_attrs[p_n] = set(class_info[c]['defined_attrs'])
                            spec_fn.body = lower_block(spec_fn.body, fn_objs, fn_attrs)
                        node.function = specialized_user_funcs[spec_key].name
                return node

            if isinstance(node, Expression):
                l_cls = infer_expr_obj_class(node.left, scope_objs)
                node.left = lower_expr(node.left, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                node.right = lower_expr(node.right, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                if l_cls and l_cls in class_info and node.operator in BIN_OP_DUNDERS:
                    dunder = BIN_OP_DUNDERS[node.operator]
                    if dunder in class_info[l_cls]['methods']:
                        return FunctionCall(module=None, function=f"{l_cls}_{dunder}", args=[node.left, node.right])
                return node

            if isinstance(node, Condition):
                raw_not_op = getattr(node, 'raw_not_op', None)
                is_id_op = getattr(node, '_is_identity_op', False)
                l_cls = infer_expr_obj_class(node.left, scope_objs)
                r_cls = infer_expr_obj_class(node.right, scope_objs)
                node.left = lower_expr(node.left, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                node.right = lower_expr(node.right, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)

                # Membership: x in obj / x not in obj
                if node.operator in ('in', 'not in') and r_cls and r_cls in class_info:
                    if '__contains__' in class_info[r_cls]['methods']:
                        call = FunctionCall(module=None, function=f"{r_cls}___contains__", args=[node.right, node.left])
                        if node.operator == 'not in':
                            return Condition(call, '==', 0)
                        return Condition(call, '!=', 0) if in_cond_context else call

                # Truthiness: if obj: / if not obj:
                if l_cls and l_cls in class_info and isinstance(node.right, int) and node.right == 0 and node.operator in ('!=', '==') and not raw_not_op and not is_id_op:
                    if '__bool__' in class_info[l_cls]['methods']:
                        call = FunctionCall(module=None, function=f"{l_cls}___bool__", args=[node.left])
                        if node.operator == '==':
                            return Condition(call, '==', 0)
                        return Condition(call, '!=', 0) if in_cond_context else call

                # Comparisons: ==, !=, <, >, <=, >=
                if not is_id_op and l_cls and l_cls in class_info and node.operator in CMP_OP_DUNDERS:
                    c_methods = class_info[l_cls]['methods']
                    if raw_not_op and raw_not_op in CMP_OP_DUNDERS and CMP_OP_DUNDERS[raw_not_op] in c_methods:
                        dunder = CMP_OP_DUNDERS[raw_not_op]
                        call = FunctionCall(module=None, function=f"{l_cls}_{dunder}", args=[node.left, node.right])
                        return Condition(call, '==', 0)
                    dunder = CMP_OP_DUNDERS[node.operator]
                    if dunder in c_methods:
                        call = FunctionCall(module=None, function=f"{l_cls}_{dunder}", args=[node.left, node.right])
                        return Condition(call, '!=', 0) if in_cond_context else call
                    if node.operator == '!=' and '__eq__' in c_methods:
                        call = FunctionCall(module=None, function=f"{l_cls}___eq__", args=[node.left, node.right])
                        return Condition(call, '==', 0)
                return node

            if isinstance(node, LogicalCondition):
                node.left = lower_expr(node.left, scope_objs, scope_attrs, owner_cls, orig_def_cls, True, const_env)
                node.right = lower_expr(node.right, scope_objs, scope_attrs, owner_cls, orig_def_cls, True, const_env)
                return node

            if isinstance(node, ArrayAccess):
                node.index = lower_expr(node.index, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                if isinstance(node.array, str) and node.array in scope_objs:
                    c_name = scope_objs[node.array]
                    if c_name in class_info and '__getitem__' in class_info[c_name]['methods']:
                        if isinstance(node.index, (int, str)):
                            spec_fn = get_specialized_getitem(c_name, node.index)
                            return FunctionCall(module=None, function=spec_fn, args=[Variable(node.array), node.index])
                        return FunctionCall(module=None, function=f"{c_name}___getitem__", args=[Variable(node.array), node.index])
                return node

            if isinstance(node, FString):
                new_parts = []
                for p in node.parts:
                    if isinstance(p, str):
                        new_parts.append(p)
                    else:
                        p_cls = infer_expr_obj_class(p, scope_objs)
                        low_p = lower_expr(p, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                        if p_cls and p_cls in class_info:
                            low_p = FunctionCall(module=None, function=f"{p_cls}___str__", args=[low_p])
                        new_parts.append(low_p)
                node.parts = new_parts
                return node

            if isinstance(node, StringConcat):
                node.left = lower_expr(node.left, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                node.right = lower_expr(node.right, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                return node

            if isinstance(node, KeywordArgument):
                node.value = lower_expr(node.value, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                return node

            if isinstance(node, (StarredArg, DoubleStarredArg)):
                node.value = lower_expr(node.value, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                return node

            if isinstance(node, SliceExpr):
                node.object = lower_expr(node.object, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                node.start = lower_expr(node.start, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                node.stop = lower_expr(node.stop, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                node.step = lower_expr(node.step, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                return node

            if isinstance(node, (ArrayLiteral, TupleLiteral, SetLiteral)):
                node.elements = [lower_expr(e, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env) for e in node.elements]
                return node

            if isinstance(node, DictLiteral):
                node.keys = [lower_expr(k, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env) for k in node.keys]
                node.values = [lower_expr(v, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env) for v in node.values]
                return node

            return node

        def lower_block(
            stmts: Optional[List[Statement]],
            scope_objs: Dict[str, str],
            scope_attrs: Dict[str, Set[str]],
            owner_cls: Optional[str] = None,
            orig_def_cls: Optional[str] = None,
            local_del_list: Optional[List[Tuple[str, str]]] = None,
            const_env: Optional[Dict[str, Any]] = None,
            scope_seq_objs: Optional[Dict[str, str]] = None,
        ) -> List[Statement]:
            if not stmts:
                return []
            if scope_seq_objs is None:
                scope_seq_objs = {}
            out: List[Statement] = []
            for stmt in stmts:
                if isinstance(stmt, AssignmentStatement) and isinstance(stmt.variable, Variable):
                    v_name = stmt.variable.name
                    rhs_cls = infer_expr_obj_class(stmt.value, scope_objs, scope_seq_objs)
                    stmt.value = lower_expr(stmt.value, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    if rhs_cls is None:
                        rhs_cls = infer_expr_obj_class(stmt.value, scope_objs, scope_seq_objs)
                    if rhs_cls and rhs_cls in class_info:
                        scope_objs[v_name] = rhs_cls
                        scope_attrs.setdefault(v_name, set(class_info[rhs_cls]['defined_attrs']))
                        if (
                            local_del_list is not None
                            and isinstance(stmt.value, ObjectInstantiation)
                            and '__del__' in class_info[rhs_cls]['methods']
                            and (v_name, rhs_cls) not in local_del_list
                        ):
                            local_del_list.append((v_name, rhs_cls))
                    elif isinstance(stmt.value, (ArrayLiteral, TupleLiteral, SetLiteral)) and stmt.value.elements:
                        elem_classes = [infer_expr_obj_class(e, scope_objs, scope_seq_objs) for e in stmt.value.elements]
                        if elem_classes[0] and elem_classes[0] in class_info and all(c == elem_classes[0] for c in elem_classes):
                            scope_seq_objs[v_name] = elem_classes[0]
                    elif isinstance(stmt.value, Variable) and stmt.value.name in scope_seq_objs:
                        scope_seq_objs[v_name] = scope_seq_objs[stmt.value.name]
                    elif isinstance(stmt.value, SliceExpr):
                        s_obj = stmt.value.object.name if isinstance(stmt.value.object, Variable) else (stmt.value.object if isinstance(stmt.value.object, str) else None)
                        if s_obj and s_obj in scope_seq_objs:
                            scope_seq_objs[v_name] = scope_seq_objs[s_obj]
                    elif isinstance(stmt.value, FunctionCall) and stmt.value.module is None and stmt.value.function in ('list', 'tuple', 'set', 'frozenset', 'reversed', 'sorted') and stmt.value.args:
                        a0 = stmt.value.args[0]
                        if isinstance(a0, Variable) and a0.name in scope_seq_objs:
                            scope_seq_objs[v_name] = scope_seq_objs[a0.name]
                    out.append(stmt)

                elif isinstance(stmt, DelStatement):
                    stmt.target = lower_expr(stmt.target, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    out.append(stmt)

                elif isinstance(stmt, AttributeAssignment):
                    val = lower_expr(stmt.value, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    target_obj = stmt.target.object
                    attr = stmt.target.attribute

                    if isinstance(target_obj, Variable) and target_obj.name in class_info:
                        c_name = target_obj.name
                        def_c = class_info[c_name]['class_vars'].get(attr, c_name)
                        class_info[c_name]['class_vars'][attr] = def_c
                        class_info[c_name]['defined_attrs'].add(attr)
                        out.append(AssignmentStatement(variable=Variable(f"__clsattr_{def_c}_{attr}"), value=val))
                        continue

                    obj_cls = infer_expr_obj_class(target_obj, scope_objs)
                    if obj_cls and obj_cls in class_info:
                        c_info = class_info[obj_cls]
                        if attr in c_info['prop_setters']:
                            out.append(FunctionCall(module=None, function=f"{obj_cls}__prop_set_{attr}", args=[target_obj, val]))
                            continue
                        if attr in c_info['prop_getters']:
                            raise AttributeError(f"property '{attr}' of '{obj_cls}' object has no setter")
                        if isinstance(target_obj, Variable):
                            scope_attrs.setdefault(target_obj.name, set(c_info['defined_attrs'])).add(attr)
                        cmap = class_attribute_maps.setdefault(obj_cls, {})
                        if attr not in cmap:
                            next_off = (max(cmap.values()) + 4) if cmap else 2
                            cmap[attr] = next_off
                            new_sz = _recompute_slot_size(obj_cls, cmap)
                            if new_sz > self.max_object_slot_size:
                                self.max_object_slot_size = new_sz
                        stmt.target.owner_class = obj_cls
                        stmt.target.attr_offset = cmap[attr]
                    stmt.value = val
                    out.append(stmt)

                elif isinstance(stmt, ArrayAssignment):
                    val = lower_expr(stmt.value, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    if isinstance(stmt.target, SliceExpr):
                        stmt.target = lower_expr(stmt.target, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                        stmt.value = val
                        out.append(stmt)
                    else:
                        idx = lower_expr(stmt.target.index, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                        arr_name = stmt.target.array
                        if isinstance(arr_name, str) and arr_name in scope_objs:
                            c_name = scope_objs[arr_name]
                            if c_name in class_info and '__setitem__' in class_info[c_name]['methods']:
                                out.append(FunctionCall(module=None, function=f"{c_name}___setitem__", args=[Variable(arr_name), idx, val]))
                                continue
                        stmt.target.index = idx
                        stmt.value = val
                        out.append(stmt)

                elif isinstance(stmt, PrintStatement):
                    new_vals = []
                    for v in (stmt.values or []):
                        v_cls = infer_expr_obj_class(v, scope_objs)
                        low_v = lower_expr(v, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                        if v_cls is None:
                            v_cls = infer_expr_obj_class(low_v, scope_objs)
                        if v_cls and v_cls in class_info:
                            low_v = FunctionCall(module=None, function=f"{v_cls}___str__", args=[low_v])
                        new_vals.append(low_v)
                    stmt.values = new_vals
                    if stmt.value is not None:
                        stmt.value = new_vals[0] if new_vals else None
                    out.append(stmt)

                elif isinstance(stmt, ReturnStatement):
                    stmt.value = lower_expr(stmt.value, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    if isinstance(stmt.value, (Condition, LogicalCondition)):
                        ret_tmp = f"_ret_cond{self.temp_counter}"
                        self.temp_counter += 1
                        out.append(AssignmentStatement(variable=Variable(ret_tmp), value=stmt.value))
                        stmt.value = Variable(ret_tmp)
                    out.append(stmt)
                    break

                elif isinstance(stmt, (FunctionCall, MethodCallExpr, ObjectInstantiation)):
                    if isinstance(stmt, MethodCallExpr) and stmt.method_name in ('append', 'add') and isinstance(stmt.object, Variable) and stmt.args:
                        item_cls = infer_expr_obj_class(stmt.args[0], scope_objs, scope_seq_objs)
                        if item_cls and item_cls in class_info:
                            scope_seq_objs[stmt.object.name] = item_cls
                    low_s = lower_expr(stmt, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    out.append(low_s)

                elif isinstance(stmt, IfStatement):
                    low_cond = lower_expr(stmt.condition, scope_objs, scope_attrs, owner_cls, orig_def_cls, True, const_env)
                    const_res = self._eval_const_cond(low_cond, const_env)
                    if const_res is True:
                        sub_stmts = lower_block(stmt.body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                        out.extend(sub_stmts)
                        if sub_stmts and isinstance(sub_stmts[-1], ReturnStatement):
                            break
                    elif const_res is False:
                        if stmt.else_body:
                            sub_stmts = lower_block(stmt.else_body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                            out.extend(sub_stmts)
                            if sub_stmts and isinstance(sub_stmts[-1], ReturnStatement):
                                break
                    else:
                        if isinstance(low_cond, FunctionCall):
                            low_cond = Condition(low_cond, '!=', 0)
                        stmt.condition = low_cond
                        stmt.body = lower_block(stmt.body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                        if stmt.else_body:
                            stmt.else_body = lower_block(stmt.else_body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                        out.append(stmt)

                elif isinstance(stmt, IfElifStatement):
                    if getattr(stmt, 'is_match', False):
                        new_conds = []
                        new_bodies = []
                        for c, b in zip(stmt.conditions, stmt.bodies):
                            low_c = lower_expr(c, scope_objs, scope_attrs, owner_cls, orig_def_cls, True, const_env)
                            if isinstance(low_c, FunctionCall):
                                low_c = Condition(low_c, '!=', 0)
                            new_conds.append(low_c)
                            new_bodies.append(lower_block(b, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs))
                        stmt.conditions = new_conds
                        stmt.bodies = new_bodies
                        if stmt.else_body:
                            stmt.else_body = lower_block(stmt.else_body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                        out.append(stmt)
                        continue
                    kept_conds = []
                    kept_bodies = []
                    resolved_else = stmt.else_body
                    matched_true = False
                    for c, b in zip(stmt.conditions, stmt.bodies):
                        low_c = lower_expr(c, scope_objs, scope_attrs, owner_cls, orig_def_cls, True, const_env)
                        c_res = self._eval_const_cond(low_c, const_env)
                        if c_res is False:
                            continue
                        if c_res is True:
                            low_b = lower_block(b, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                            if not kept_conds:
                                out.extend(low_b)
                                matched_true = True
                            else:
                                resolved_else = low_b
                            break
                        if isinstance(low_c, FunctionCall):
                            low_c = Condition(low_c, '!=', 0)
                        kept_conds.append(low_c)
                        kept_bodies.append(lower_block(b, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs))

                    if matched_true:
                        if out and isinstance(out[-1], ReturnStatement):
                            break
                        continue

                    if not kept_conds:
                        if resolved_else:
                            sub_stmts = lower_block(resolved_else, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                            out.extend(sub_stmts)
                            if sub_stmts and isinstance(sub_stmts[-1], ReturnStatement):
                                break
                    elif len(kept_conds) == 1:
                        low_else = lower_block(resolved_else, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs) if resolved_else else None
                        out.append(IfStatement(kept_conds[0], kept_bodies[0], low_else))
                    else:
                        low_else = lower_block(resolved_else, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs) if resolved_else else None
                        out.append(IfElifStatement(kept_conds, kept_bodies, low_else))

                elif isinstance(stmt, WhileStatement):
                    low_cond = lower_expr(stmt.condition, scope_objs, scope_attrs, owner_cls, orig_def_cls, True, const_env)
                    if isinstance(low_cond, FunctionCall):
                        low_cond = Condition(low_cond, '!=', 0)
                    stmt.condition = low_cond
                    stmt.body = lower_block(stmt.body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                    if stmt.else_body:
                        stmt.else_body = lower_block(stmt.else_body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                    out.append(stmt)

                elif isinstance(stmt, ForStatement):
                    stmt.start = lower_expr(stmt.start, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    stmt.end = lower_expr(stmt.end, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    stmt.step = lower_expr(stmt.step, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    stmt.iterable = lower_expr(stmt.iterable, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    if isinstance(stmt.variable, Variable):
                        if isinstance(stmt.iterable, Variable) and stmt.iterable.name in scope_seq_objs:
                            it_cls = scope_seq_objs[stmt.iterable.name]
                            scope_objs[stmt.variable.name] = it_cls
                            scope_attrs.setdefault(stmt.variable.name, set(class_info[it_cls]['defined_attrs']))
                        else:
                            scope_objs.pop(stmt.variable.name, None)
                            scope_attrs.pop(stmt.variable.name, None)
                    stmt.body = lower_block(stmt.body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                    if stmt.else_body:
                        stmt.else_body = lower_block(stmt.else_body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env, scope_seq_objs)
                    out.append(stmt)

                elif isinstance(stmt, RaiseStatement):
                    if stmt.exception is None:
                        out.append(stmt)
                        break
                    exc_expr = stmt.exception
                    if isinstance(exc_expr, FunctionCall) and exc_expr.module is None and exc_expr.function in class_info and exc_expr.function not in BUILTIN_EXC_IDS:
                        exc_expr = ObjectInstantiation(class_name=exc_expr.function, args=exc_expr.args)
                    elif isinstance(exc_expr, Variable) and exc_expr.name in class_info and exc_expr.name not in BUILTIN_EXC_IDS:
                        exc_expr = ObjectInstantiation(class_name=exc_expr.name, args=[])
                    obj_cls = infer_expr_obj_class(exc_expr, scope_objs)
                    if obj_cls and obj_cls in class_info and obj_cls not in BUILTIN_EXC_IDS:
                        low_exc = lower_expr(exc_expr, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                        stmt.exception = low_exc
                        stmt.exc_type_id = user_exc_ids.get(obj_cls, 100)
                        stmt.exc_class_name = obj_cls
                        stmt.str_func = f"{obj_cls}___str__"
                        out.append(stmt)
                        break
                    if isinstance(exc_expr, FunctionCall) and exc_expr.module is None and exc_expr.function in BUILTIN_EXC_IDS:
                        b_name = exc_expr.function
                        stmt.exc_type_id = BUILTIN_EXC_IDS[b_name]
                        stmt.exc_class_name = b_name
                        stmt.str_func = None
                        if exc_expr.args:
                            stmt.exception = lower_expr(exc_expr.args[0], scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                        else:
                            stmt.exception = b_name
                        out.append(stmt)
                        break
                    if isinstance(exc_expr, ObjectInstantiation) and exc_expr.class_name in BUILTIN_EXC_IDS:
                        b_name = exc_expr.class_name
                        stmt.exc_type_id = BUILTIN_EXC_IDS[b_name]
                        stmt.exc_class_name = b_name
                        stmt.str_func = None
                        if exc_expr.args:
                            stmt.exception = lower_expr(exc_expr.args[0], scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                        else:
                            stmt.exception = b_name
                        out.append(stmt)
                        break
                    if isinstance(exc_expr, Variable) and exc_expr.name in BUILTIN_EXC_IDS:
                        b_name = exc_expr.name
                        stmt.exc_type_id = BUILTIN_EXC_IDS[b_name]
                        stmt.exc_class_name = b_name
                        stmt.str_func = None
                        stmt.exception = b_name
                        out.append(stmt)
                        break
                    stmt.exception = lower_expr(exc_expr, scope_objs, scope_attrs, owner_cls, orig_def_cls, False, const_env)
                    out.append(stmt)
                    break

                elif isinstance(stmt, TryStatement):
                    stmt.body = lower_block(stmt.body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env)
                    for clause in stmt.except_clauses:
                        if not clause.exc_types:
                            clause.match_all = True
                            clause.match_ids = []
                        else:
                            m_all = False
                            m_ids: Set[int] = set()
                            for et in clause.exc_types:
                                is_all, ids = get_matching_exc_ids(et)
                                if is_all:
                                    m_all = True
                                m_ids.update(ids)
                            clause.match_all = m_all
                            clause.match_ids = sorted(m_ids)

                        clause_objs = dict(scope_objs)
                        clause_attrs = {k: set(v) for k, v in scope_attrs.items()}
                        if clause.target:
                            if len(clause.exc_types) == 1 and clause.exc_types[0] in class_info and clause.exc_types[0] not in BUILTIN_EXC_IDS:
                                u_cls = clause.exc_types[0]
                                clause.target_is_obj = True
                                clause_objs[clause.target] = u_cls
                                clause_attrs[clause.target] = set(class_info[u_cls]['defined_attrs'])
                            else:
                                clause.target_is_obj = False
                                clause_objs.pop(clause.target, None)
                                clause_attrs.pop(clause.target, None)
                        clause.body = lower_block(clause.body, clause_objs, clause_attrs, owner_cls, orig_def_cls, local_del_list, const_env)
                    if stmt.else_body:
                        stmt.else_body = lower_block(stmt.else_body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env)
                    if stmt.finally_body:
                        stmt.finally_body = lower_block(stmt.finally_body, scope_objs, scope_attrs, owner_cls, orig_def_cls, local_del_list, const_env)
                    out.append(stmt)

                else:
                    out.append(stmt)
            return out

        # 4. Lower all class methods
        BINARY_DUNDER_SUFFIXES = (
            '___add__', '___sub__', '___mul__', '___truediv__', '___floordiv__', '___mod__',
            '___eq__', '___ne__', '___lt__', '___gt__', '___le__', '___ge__'
        )
        for cls_name, info in class_info.items():
            for m_stmt in list(info['stmt'].methods):
                m_objs: Dict[str, str] = {}
                m_attrs: Dict[str, Set[str]] = {}
                if m_stmt.params and m_stmt.params[0] == 'self':
                    m_objs['self'] = cls_name
                    m_attrs['self'] = set(info['defined_attrs'])
                if any(m_stmt.name.endswith(sfx) for sfx in BINARY_DUNDER_SUFFIXES) and len(m_stmt.params) >= 2:
                    other_p = m_stmt.params[1]
                    m_objs[other_p] = cls_name
                    m_attrs[other_p] = set(info['defined_attrs'])
                orig_def = getattr(m_stmt, 'orig_def_class', cls_name)
                m_stmt.body = lower_block(m_stmt.body, m_objs, m_attrs, owner_cls=cls_name, orig_def_cls=orig_def)

        # 5. Lower top-level statements and user functions
        global_objs: Dict[str, str] = {}
        global_attrs: Dict[str, Set[str]] = {}
        global_del_objs: List[Tuple[str, str]] = []

        non_class_func_stmts = [
            s for s in statements if not isinstance(s, (ClassDefStatement, FunctionDefStatement))
        ]
        lowered_top = lower_block(
            non_class_func_stmts,
            global_objs,
            global_attrs,
            local_del_list=global_del_objs,
        )

        # Lower non-specialized user functions (e.g. create_person)
        final_user_funcs: List[FunctionDefStatement] = []
        for fn_name, fn_stmt in top_user_funcs.items():
            if fn_name in specialized_template_names:
                continue
            fn_objs: Dict[str, str] = {}
            fn_attrs: Dict[str, Set[str]] = {}
            fn_del_objs: List[Tuple[str, str]] = []
            fn_stmt.body = lower_block(fn_stmt.body, fn_objs, fn_attrs, local_del_list=fn_del_objs)
            for v_n, c_n in fn_del_objs:
                fn_stmt.body.append(FunctionCall(module=None, function=f"{c_n}___del__", args=[Variable(v_n)]))
            final_user_funcs.append(fn_stmt)

        final_user_funcs.extend(specialized_user_funcs.values())

        # Remove unspecialized __getitem__ if specialized versions were created
        specialized_getitem_classes = {c for (c, _) in getitem_specializations}
        for c_name in specialized_getitem_classes:
            c_stmt = class_info[c_name]['stmt']
            c_stmt.methods = [m for m in c_stmt.methods if m.name != f"{c_name}___getitem__"]

        for v_n, c_n in global_del_objs:
            lowered_top.append(FunctionCall(module=None, function=f"{c_n}___del__", args=[Variable(v_n)]))

        result_stmts: List[Statement] = []
        for s in statements:
            if isinstance(s, ClassDefStatement):
                result_stmts.append(s)
        result_stmts.extend(final_user_funcs)
        result_stmts.extend(cls_var_init_stmts)
        result_stmts.extend(lowered_top)
        for inst in find_nodes(result_stmts, lambda x: isinstance(x, ObjectInstantiation)):
            if inst.class_name in class_slot_sizes:
                inst.slot_size = class_slot_sizes[inst.class_name]
        return result_stmts
