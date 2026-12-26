# parser/base_parser.py
import re
from typing import Dict, List, Optional, Set
from tensorlang.ast import (
    AssignmentStatement,
    AttributeAccess,
    AttributeAssignment,
    ClassDefStatement,
    FunctionCall,
    FunctionDefStatement,
    ObjectInstantiation,
    Program,
    Variable,
)
from tensorlang.ast.visitor import find_nodes
from .statement_parser import StatementParser
from .indentation import validate_indentation
from .lexer import strip_inline_comment, count_bracket_delta, split_top_level


_BUILTIN_EXC_BASES: frozenset = frozenset({
    'BaseException', 'Exception', 'ArithmeticError', 'ZeroDivisionError',
    'OverflowError', 'FloatingPointError', 'LookupError', 'IndexError',
    'KeyError', 'ValueError', 'TypeError', 'NameError', 'UnboundLocalError',
    'AttributeError', 'RuntimeError', 'OSError', 'FileNotFoundError',
})


class Parser:
    """Основной класс парсера - координирует работу всех подпарсеров"""

    def __init__(self):
        self.line_num = 0
        self.variable_types = {}
        self.imported_modules = set()
        self.user_functions = {}
        self.classes = {}
        self.global_attributes_map: Dict[str, int] = {}
        self.class_attribute_maps: Dict[str, Dict[str, int]] = {}
        self.class_slot_sizes: Dict[str, int] = {}
        self.max_object_slot_size: int = 128
        self._registered_attr_order: List[str] = []
        self._parsed_class_stmts: Dict[str, ClassDefStatement] = {}
        self.statement_parser = StatementParser(self)
        self.condition_parser = self.statement_parser.condition_parser
        self.expression_parser = self.statement_parser.expression_parser
        self.block_parser = self.statement_parser.block_parser

    def register_attribute(self, attr_name: str) -> int:
        if attr_name not in self._registered_attr_order:
            self._registered_attr_order.append(attr_name)
        if attr_name not in self.global_attributes_map:
            self.global_attributes_map[attr_name] = 2 + len(self.global_attributes_map) * 4
        return self.global_attributes_map[attr_name]

    def get_class_attr_offset(self, class_name: Optional[str], attr_name: str) -> Optional[int]:
        if class_name and class_name in self.class_attribute_maps:
            cmap = self.class_attribute_maps[class_name]
            if attr_name in cmap:
                return cmap[attr_name]
        return self.global_attributes_map.get(attr_name)

    def infer_type(self, node) -> str:
        return self.expression_parser.infer_type(node)

    @staticmethod
    def _preprocess_lines(source_lines: List[str]) -> List[str]:
        joined_lines: List[str] = []
        in_ml: Optional[str] = None
        idx_l = 0
        while idx_l < len(source_lines):
            raw_line = source_lines[idx_l]
            line = raw_line.rstrip('\r\n')
            if in_ml:
                joined_lines.append(raw_line)
                if in_ml in line:
                    in_ml = None
                idx_l += 1
                continue
            clean_l = strip_inline_comment(line)
            for q in ("'''", '"""'):
                if q in clean_l:
                    q_pos = clean_l.find(q)
                    if q not in clean_l[q_pos + 3:]:
                        in_ml = q
                        break
            if not in_ml and clean_l.rstrip().endswith('\\'):
                acc = clean_l.rstrip()[:-1].rstrip()
                idx_l += 1
                while idx_l < len(source_lines):
                    nxt_raw = source_lines[idx_l].rstrip('\r\n')
                    nxt_clean = strip_inline_comment(nxt_raw).strip()
                    if nxt_clean.endswith('\\'):
                        acc = f"{acc} {nxt_clean[:-1].rstrip()}"
                        idx_l += 1
                    else:
                        acc = f"{acc} {nxt_clean}"
                        idx_l += 1
                        break
                joined_lines.append(acc)
            else:
                joined_lines.append(raw_line)
                idx_l += 1
        source_lines = joined_lines

        result: List[str] = []
        in_multiline: Optional[str] = None
        open_brackets = 0

        for raw_line in source_lines:
            line = raw_line.rstrip('\r\n')
            stripped = line.strip()

            if in_multiline:
                result.append(raw_line)
                if in_multiline in line:
                    in_multiline = None
                continue

            if not stripped or stripped.startswith('#'):
                result.append(raw_line)
                continue

            if stripped.startswith(("'''", '"""')):
                quote = stripped[:3]
                result.append(raw_line)
                if quote not in stripped[3:]:
                    in_multiline = quote
                continue

            clean = strip_inline_comment(line)
            for q in ("'''", '"""'):
                if q in clean:
                    q_pos = clean.find(q)
                    if q not in clean[q_pos + 3:]:
                        in_multiline = q
                        break
            if in_multiline:
                result.append(raw_line)
                continue

            if open_brackets > 0:
                open_brackets += count_bracket_delta(clean)
                result.append(raw_line)
                continue

            open_brackets += count_bracket_delta(clean)
            if open_brackets > 0:
                result.append(raw_line)
                continue

            expanded = line.expandtabs(4)
            indent_len = len(expanded) - len(expanded.lstrip(' '))
            indent_str = ' ' * indent_len
            clean_stripped = clean.strip()

            if any(
                clean_stripped.startswith(kw)
                for kw in ('def ', 'class ', 'if ', 'if(', 'elif ', 'elif(', 'while ', 'while(', 'for ', 'try:', 'except:', 'except ', 'except(', 'finally:')
            ) or re.match(r'^else\s*:', clean_stripped):
                colon_parts = split_top_level(clean_stripped, ':', max_splits=1)
                if len(colon_parts) == 2 and colon_parts[1].strip():
                    header_part = colon_parts[0].strip()
                    body_part = colon_parts[1].strip()
                    result.append(f"{indent_str}{header_part}:")
                    for sub_stmt in split_top_level(body_part, ';'):
                        if sub_stmt.strip():
                            result.append(f"{indent_str}    {sub_stmt.strip()}")
                    continue

            if clean_stripped.startswith('del '):
                del_targets = [t.strip() for t in split_top_level(clean_stripped[4:], ',') if t.strip()]
                if len(del_targets) > 1:
                    for dt in del_targets:
                        result.append(f"{indent_str}del {dt}")
                    continue

            if '=' in clean_stripped and not clean_stripped.startswith(('if ', 'if(', 'elif ', 'elif(', 'while ', 'while(', 'for ', 'def ', 'class ', 'return ')):
                eq_parts = split_top_level(clean_stripped, '=', max_splits=1)
                if len(eq_parts) == 2 and not eq_parts[0].rstrip().endswith(('!', '<', '>', '=', '+', '-', '*', '/', '%', '&', '|', '^')) and not eq_parts[1].lstrip().startswith('=') and ',' in eq_parts[0]:
                    lhs_raw = eq_parts[0].strip()
                    if not lhs_raw.startswith(('(', '[')):
                        lhs_vars = [v.strip() for v in split_top_level(lhs_raw, ',') if v.strip()]
                        rhs_vals = [v.strip() for v in split_top_level(eq_parts[1], ',') if v.strip()]
                        if (
                            len(lhs_vars) > 1
                            and len(lhs_vars) == len(rhs_vals)
                            and all(re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', lv) for lv in lhs_vars)
                        ):
                            has_swap_dep = any(
                                re.search(rf'\b{re.escape(lv)}\b', rv)
                                for idx_l, lv in enumerate(lhs_vars)
                                for rv in rhs_vals[idx_l + 1:]
                            )
                            if has_swap_dep:
                                for idx_l, rv in enumerate(rhs_vals):
                                    result.append(f"{indent_str}__swap_tmp_{idx_l} = {rv}")
                                for idx_l, lv in enumerate(lhs_vars):
                                    result.append(f"{indent_str}{lv} = __swap_tmp_{idx_l}")
                            else:
                                for lv, rv in zip(lhs_vars, rhs_vals):
                                    result.append(f"{indent_str}{lv} = {rv}")
                            continue

            if ';' in clean_stripped:
                semi_parts = [p.strip() for p in split_top_level(clean_stripped, ';') if p.strip()]
                if semi_parts:
                    for p in semi_parts:
                        result.append(f"{indent_str}{p}")
                    continue

            result.append(raw_line)

        return result

    def parse(self, source_lines: List[str], validate: bool = True) -> Program:
        """Парсинг исходного кода в AST"""
        if validate:
            validate_indentation(source_lines)
        source_lines = self._preprocess_lines(source_lines)
        statements = []
        i = 0
        while i < len(source_lines):
            line = source_lines[i].rstrip('\n')
            self.line_num = i + 1

            # Пропускаем пустые строки и комментарии
            if not line.strip() or line.strip().startswith('#'):
                i += 1
                continue

            # Проверяем составные конструкции
            stmt, consumed = self.statement_parser.parse_statement_with_block(source_lines, i)
            if stmt:
                statements.append(stmt)
                i += consumed
            else:
                i += consumed if consumed > 0 else 1

        program = Program(statements)
        self._finalize_attribute_layouts(program)
        return program

    def _finalize_attribute_layouts(self, program: Program) -> None:
        """
        Assign object attribute byte offsets per class hierarchy (2 + idx * 4),
        preserving inherited parent offsets first in subclasses, reusing compact
        offsets across unrelated classes, computing dynamic slot sizes (>128 bytes)
        for classes with >30 attributes, and keeping `global_attributes_map`
        populated when offsets agree across classes.
        """
        for stmt in program.statements:
            if isinstance(stmt, ClassDefStatement):
                decs = getattr(stmt, 'decorators', None) or []
                if not any(d in ('mem.struct', 'packed') for d in decs):
                    self._parsed_class_stmts[stmt.name] = stmt

        oop_classes = dict(self._parsed_class_stmts)
        if not oop_classes:
            program.class_attribute_maps = dict(self.class_attribute_maps)
            program.class_slot_sizes = dict(self.class_slot_sizes)
            program.max_object_slot_size = self.max_object_slot_size
            return

        class_bases: Dict[str, List[str]] = {}
        own_methods: Dict[str, Set[str]] = {}
        own_props: Dict[str, Set[str]] = {}

        for cls_name, cls_stmt in oop_classes.items():
            bases: List[str] = []
            if getattr(cls_stmt, 'base_class', None):
                bases.append(cls_stmt.base_class)
            for b in getattr(cls_stmt, 'base_classes', None) or []:
                if b not in bases and b != 'object':
                    bases.append(b)
            class_bases[cls_name] = [b for b in bases if b != 'object']

            m_names: Set[str] = set()
            p_names: Set[str] = set()
            cls_meta = self.classes.get(cls_name, {})
            if isinstance(cls_meta, dict):
                m_names.update((cls_meta.get('methods') or {}).keys())
                p_names.update((cls_meta.get('prop_getters') or {}).keys())
                p_names.update((cls_meta.get('prop_setters') or {}).keys())

            for m_stmt in getattr(cls_stmt, 'methods', None) or []:
                m_full = m_stmt.name
                prefix_get = f"{cls_name}__prop_get_"
                prefix_set = f"{cls_name}__prop_set_"
                prefix_m = f"{cls_name}_"
                if m_full.startswith(prefix_get):
                    p_names.add(m_full[len(prefix_get):])
                elif m_full.startswith(prefix_set):
                    p_names.add(m_full[len(prefix_set):])
                elif m_full.startswith(prefix_m):
                    m_names.add(m_full[len(prefix_m):])
                else:
                    m_names.add(m_full)

            own_methods[cls_name] = m_names
            own_props[cls_name] = p_names

        def get_hierarchy_excluded(c_name: str, seen: Optional[Set[str]] = None) -> Set[str]:
            if seen is None:
                seen = set()
            if c_name in seen or c_name not in oop_classes:
                return set()
            seen.add(c_name)
            excl = {'__class__'} | set(own_methods.get(c_name, set())) | set(own_props.get(c_name, set()))
            for b in class_bases.get(c_name, []):
                excl |= get_hierarchy_excluded(b, seen)
            return excl

        ext_class_attrs: Dict[str, List[str]] = {c: [] for c in oop_classes}
        untyped_assigned_attrs: List[str] = []

        def scan_scope_for_external_attrs(stmts: List, init_var_cls: Optional[Dict[str, str]] = None) -> None:
            var_cls: Dict[str, str] = dict(init_var_cls or {})
            for s in stmts or []:
                if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                    vname = s.variable.name
                    rhs = s.value
                    if isinstance(rhs, ObjectInstantiation) and rhs.class_name in oop_classes:
                        var_cls[vname] = rhs.class_name
                    elif isinstance(rhs, FunctionCall) and rhs.module is None and rhs.function in oop_classes:
                        var_cls[vname] = rhs.function
                for aa in find_nodes(s, lambda x: isinstance(x, AttributeAssignment)):
                    if isinstance(aa.target.object, Variable):
                        oname = aa.target.object.name
                        attr_n = aa.target.attribute
                        if oname == 'self' or oname in oop_classes or oname in self.imported_modules:
                            continue
                        if oname in var_cls:
                            owner_c = var_cls[oname]
                            if attr_n not in ext_class_attrs[owner_c]:
                                ext_class_attrs[owner_c].append(attr_n)
                        else:
                            if attr_n not in untyped_assigned_attrs:
                                untyped_assigned_attrs.append(attr_n)

        top_non_defs = [s for s in program.statements if not isinstance(s, (ClassDefStatement, FunctionDefStatement))]
        scan_scope_for_external_attrs(top_non_defs)
        for s in program.statements:
            if isinstance(s, FunctionDefStatement):
                scan_scope_for_external_attrs(s.body)

        computed_maps: Dict[str, Dict[str, int]] = {}

        def compute_layout(cls_name: str, visiting: Optional[Set[str]] = None) -> Dict[str, int]:
            if cls_name in computed_maps:
                return computed_maps[cls_name]
            if visiting is None:
                visiting = set()
            if cls_name in visiting or cls_name not in oop_classes:
                return {}
            visiting = visiting | {cls_name}

            cmap: Dict[str, int] = {}
            bases = class_bases.get(cls_name, [])
            if bases:
                b0 = bases[0]
                if b0 in oop_classes:
                    cmap.update(compute_layout(b0, visiting))
                elif b0 in _BUILTIN_EXC_BASES:
                    cmap['_exc_msg'] = 2
                next_off = (max(cmap.values()) + 4) if cmap else 2
                for b_extra in bases[1:]:
                    if b_extra in oop_classes:
                        b_map = compute_layout(b_extra, visiting)
                    elif b_extra in _BUILTIN_EXC_BASES:
                        b_map = {'_exc_msg': 2}
                    else:
                        b_map = {}
                    for k, _ in sorted(b_map.items(), key=lambda kv: kv[1]):
                        if k not in cmap:
                            cmap[k] = next_off
                            next_off += 4
            else:
                next_off = 2

            cls_stmt = oop_classes[cls_name]
            excluded = get_hierarchy_excluded(cls_name)
            candidates: List[str] = []

            for a in getattr(cls_stmt, 'attributes', None) or []:
                if isinstance(a, str):
                    candidates.append(a)
            for df in getattr(cls_stmt, 'dataclass_fields', None) or []:
                if isinstance(df, (tuple, list)) and df and isinstance(df[0], str):
                    candidates.append(df[0])
            for cv in getattr(cls_stmt, 'class_vars', None) or []:
                if isinstance(getattr(cv, 'variable', None), Variable):
                    candidates.append(cv.variable.name)

            for m_stmt in getattr(cls_stmt, 'methods', None) or []:
                for aa in find_nodes(m_stmt.body, lambda x: isinstance(x, AttributeAssignment)):
                    if isinstance(aa.target.object, Variable) and aa.target.object.name == 'self':
                        candidates.append(aa.target.attribute)
            for m_stmt in getattr(cls_stmt, 'methods', None) or []:
                for ac in find_nodes(m_stmt.body, lambda x: isinstance(x, AttributeAccess)):
                    if isinstance(ac.object, Variable) and ac.object.name == 'self':
                        candidates.append(ac.attribute)

            candidates.extend(ext_class_attrs.get(cls_name, []))

            for attr in candidates:
                if not attr or attr in excluded:
                    continue
                if attr.startswith('__') and not attr.endswith('__'):
                    mangled = f"_{cls_name}{attr}"
                    if mangled in excluded:
                        continue
                    if attr in cmap:
                        cmap.setdefault(mangled, cmap[attr])
                        continue
                    if mangled in cmap:
                        cmap.setdefault(attr, cmap[mangled])
                        continue
                    cmap[attr] = next_off
                    cmap[mangled] = next_off
                    next_off += 4
                else:
                    priv_prefix = f"_{cls_name}__"
                    if attr.startswith(priv_prefix) and not attr.endswith('__'):
                        unmangled = attr[len(cls_name) + 1:]
                        if unmangled in cmap:
                            cmap[attr] = cmap[unmangled]
                            continue
                    if attr not in cmap:
                        cmap[attr] = next_off
                        next_off += 4

            computed_maps[cls_name] = cmap
            return cmap

        slot_sizes: Dict[str, int] = {}
        for cls_name, cls_stmt in oop_classes.items():
            cmap = compute_layout(cls_name)
            distinct_offs = set(cmap.values())
            needed = (max(distinct_offs) + 4) if distinct_offs else 2
            num_slots = len(distinct_offs)
            if needed <= 128 and num_slots <= 30:
                slot_sz = 128
            else:
                min_req = max(needed, 132 if num_slots > 30 else needed)
                slot_sz = ((min_req + 31) // 32) * 32
            slot_sizes[cls_name] = slot_sz
            cls_stmt.attribute_offsets = dict(cmap)
            cls_stmt.slot_size = slot_sz

        for inst in find_nodes(program.statements, lambda x: isinstance(x, ObjectInstantiation)):
            if inst.class_name in slot_sizes:
                inst.slot_size = slot_sizes[inst.class_name]

        attr_to_offsets: Dict[str, Set[int]] = {}
        for cmap in computed_maps.values():
            for attr, off in cmap.items():
                attr_to_offsets.setdefault(attr, set()).add(off)

        agreed_global: Dict[str, int] = {}
        for attr, offs in attr_to_offsets.items():
            if len(offs) == 1:
                agreed_global[attr] = next(iter(offs))

        max_cls_off = max((off for cmap in computed_maps.values() for off in cmap.values()), default=-2)
        dyn_off = max(2, max_cls_off + 4)
        for attr in untyped_assigned_attrs:
            if attr not in attr_to_offsets:
                agreed_global[attr] = dyn_off
                dyn_off += 4

        max_slot = max([128] + list(slot_sizes.values()))
        if dyn_off > 128:
            max_slot = max(max_slot, ((dyn_off + 31) // 32) * 32)

        self.class_attribute_maps = computed_maps
        self.class_slot_sizes = slot_sizes
        self.max_object_slot_size = max_slot
        self.global_attributes_map.clear()
        self.global_attributes_map.update(agreed_global)

        program.class_attribute_maps = dict(computed_maps)
        program.class_slot_sizes = dict(slot_sizes)
        program.max_object_slot_size = max_slot

    def get_line_num(self) -> int:
        """Получить текущий номер строки"""
        return self.line_num
