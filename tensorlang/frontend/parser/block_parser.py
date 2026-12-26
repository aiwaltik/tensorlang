# parser/block_parser.py
import re
from typing import Any, Dict, List, Tuple, Optional, Union
from tensorlang.ast import *
from .condition_parser import ConditionParser
from .expression_parser import ExpressionParser
from .lexer import strip_inline_comment, split_top_level, extract_parentheses, count_bracket_delta


class BlockParser:
    """Парсер блоков кода (if/while/for/def/class)"""

    def __init__(self, parent_parser, statement_parser):
        self.parent = parent_parser
        self.statement_parser = statement_parser
        self.expression_parser = getattr(statement_parser, 'expression_parser', None) or ExpressionParser(parent_parser)
        self.condition_parser = getattr(statement_parser, 'condition_parser', None) or ConditionParser(parent_parser, self.expression_parser)

    def _clean_header(self, line: str) -> str:
        cleaned = strip_inline_comment(line).strip()
        return cleaned.rstrip(':').strip()

    def _collect_header(self, lines: List[str], start_idx: int) -> Tuple[str, int]:
        first_clean = strip_inline_comment(lines[start_idx]).strip()
        delta = count_bracket_delta(first_clean)
        if delta <= 0:
            return self._clean_header(lines[start_idx]), 1
        collected = [first_clean]
        j = start_idx + 1
        balance = delta
        while j < len(lines) and balance > 0:
            nxt = strip_inline_comment(lines[j].rstrip('\r\n')).strip()
            balance += count_bracket_delta(nxt)
            if nxt:
                collected.append(nxt)
            j += 1
        joined = ' '.join(collected)
        return joined.rstrip(':').strip(), j - start_idx

    def parse_if_statement(self, lines: List[str], start_idx: int) -> Tuple[Union[IfStatement, IfElifStatement], int]:
        line, header_consumed = self._collect_header(lines, start_idx)
        if line.startswith('if '):
            condition_str = line[3:].strip()
        else:
            condition_match = re.match(r'if\s*(.+)$', line)
            condition_str = condition_match.group(1).strip()

        condition = self.condition_parser.parse_condition(condition_str)
        indent_level = self._get_indent_level(lines[start_idx])

        conditions = [condition]
        bodies = [[]]
        else_body = None
        i = start_idx + header_consumed
        current_body_idx = 0

        while i < len(lines):
            current_line = lines[i].rstrip('\n')

            if not current_line.strip() or current_line.strip().startswith('#'):
                i += 1
                continue

            current_indent = self._get_indent_level(lines[i])
            if current_indent < indent_level:
                break

            if current_indent == indent_level:
                stripped_line = self._clean_header(current_line)
                if stripped_line.startswith('elif ') or stripped_line.startswith('elif('):
                    elif_header, elif_consumed = self._collect_header(lines, i)
                    elif_condition_str = elif_header[4:].strip()
                    elif_condition = self.condition_parser.parse_condition(elif_condition_str)
                    conditions.append(elif_condition)
                    bodies.append([])
                    current_body_idx = len(bodies) - 1
                    i += elif_consumed
                    continue
                elif stripped_line == 'else':
                    current_body_idx = -1
                    i += 1
                    continue
                else:
                    break

            if current_indent > indent_level:
                if current_body_idx == -1:
                    if else_body is None:
                        else_body = []
                    stmt, consumed = self.statement_parser.parse_statement_with_block(lines, i)
                    if stmt:
                        else_body.append(stmt)
                        i += consumed
                    else:
                        i += consumed if consumed > 0 else 1
                else:
                    stmt, consumed = self.statement_parser.parse_statement_with_block(lines, i)
                    if stmt:
                        bodies[current_body_idx].append(stmt)
                        i += consumed
                    else:
                        i += consumed if consumed > 0 else 1
                continue
            i += 1

        if len(conditions) > 1:
            return IfElifStatement(conditions, bodies, else_body), i - start_idx
        else:
            return IfStatement(conditions[0], bodies[0], else_body), i - start_idx

    def _parse_optional_else_block(self, lines: List[str], next_i: int, header_indent: int) -> Tuple[Optional[List[Statement]], int]:
        j = next_i
        while j < len(lines):
            cur = lines[j].rstrip('\n')
            if not cur.strip() or cur.strip().startswith('#'):
                j += 1
                continue
            if self._get_indent_level(lines[j]) == header_indent and self._clean_header(cur) == 'else':
                else_body, after_else = self._parse_indented_block(lines, j)
                return else_body, after_else
            break
        return None, next_i

    def parse_while_statement(self, lines: List[str], start_idx: int) -> Tuple[WhileStatement, int]:
        line = self._clean_header(lines[start_idx])
        if line.startswith('while '):
            condition_str = line[6:].strip()
        else:
            condition_match = re.match(r'while\s*(.+)$', line)
            condition_str = condition_match.group(1).strip()

        condition = self.condition_parser.parse_condition(condition_str)
        header_indent = self._get_indent_level(lines[start_idx])
        body, next_i = self._parse_indented_block(lines, start_idx)
        else_body, next_i = self._parse_optional_else_block(lines, next_i, header_indent)
        return WhileStatement(condition, body, else_body=else_body), next_i - start_idx

    def parse_for_statement(self, lines: List[str], start_idx: int) -> Tuple[ForStatement, int]:
        line = self._clean_header(lines[start_idx])
        header_indent = self._get_indent_level(lines[start_idx])
        header_match = re.match(r'^for\s+([a-zA-Z_][a-zA-Z0-9_]*)\s+in\s+range\s*\((.*)\)$', line)
        if header_match:
            var_name = header_match.group(1)
            range_args_str = header_match.group(2).strip()
            range_args = split_top_level(range_args_str, ',')

            if len(range_args) == 1:
                start = 0
                end = self._parse_value(range_args[0])
                step = 1
            elif len(range_args) == 2:
                start = self._parse_value(range_args[0])
                end = self._parse_value(range_args[1])
                step = 1
            elif len(range_args) == 3:
                start = self._parse_value(range_args[0])
                end = self._parse_value(range_args[1])
                step = self._parse_value(range_args[2])
            else:
                raise SyntaxError(
                    f"Неверное число аргументов range() в строке {start_idx + 1}: {len(range_args)}"
                )

            self.parent.variable_types[var_name] = 'number'
            body, next_i = self._parse_indented_block(lines, start_idx)
            else_body, next_i = self._parse_optional_else_block(lines, next_i, header_indent)
            return ForStatement(Variable(var_name), start, end, body, step=step, else_body=else_body), next_i - start_idx

        if line.startswith('for '):
            rest = line[4:].strip()
            in_tokens = self.expression_parser._find_top_level_keywords(rest, ['in'])
            if in_tokens:
                in_pos = in_tokens[0][0]
                target_str = rest[:in_pos].strip()
                iter_expr_str = rest[in_pos + 2:].strip()
                parsed_targets = self.expression_parser.parse_unpack_targets(target_str)
                if parsed_targets and iter_expr_str:
                    iterable = self._parse_value(iter_expr_str)
                    if len(parsed_targets) == 1 and isinstance(parsed_targets[0], str):
                        var_name = parsed_targets[0]
                        iter_type = self.expression_parser.infer_type(iterable)
                        if iter_type in ('string', 'str_ptr', 'array:string', 'tuple:string', 'set:string'):
                            self.parent.variable_types[var_name] = 'string'
                        else:
                            self.parent.variable_types[var_name] = 'number'
                        loop_var = Variable(var_name)
                    else:
                        loop_var = parsed_targets
                    body, next_i = self._parse_indented_block(lines, start_idx)
                    else_body, next_i = self._parse_optional_else_block(lines, next_i, header_indent)
                    return ForStatement(loop_var, 0, 0, body, step=1, iterable=iterable, else_body=else_body), next_i - start_idx

        raise SyntaxError(
            f"Неверный синтаксис for в строке {start_idx + 1}. "
            f"Ожидается: for var in range(...) или for var in iterable"
        )

    def _parse_indented_block(self, lines: List[str], start_idx: int, header_consumed: int = 1) -> Tuple[List[Statement], int]:
        body: List[Statement] = []
        i = start_idx + header_consumed
        indent_level = self._get_indent_level(lines[start_idx])

        while i < len(lines):
            current_line = lines[i].rstrip('\n')
            if not current_line.strip() or current_line.strip().startswith('#'):
                i += 1
                continue

            current_indent = self._get_indent_level(lines[i])
            if current_indent <= indent_level:
                break
            stmt, consumed = self.statement_parser.parse_statement_with_block(lines, i)
            if stmt:
                body.append(stmt)
                i += consumed
            else:
                i += consumed if consumed > 0 else 1
        return body, i

    def _parse_value(self, s: str) -> Union[int, Variable, Expression, FunctionCall]:
        s = s.strip()
        val = self.statement_parser._parse_right_side(s)
        if val is not None:
            return val
        raise SyntaxError(f"Неверное значение в range: {s}")

    def _get_indent_level(self, line: str) -> int:
        expanded = line.expandtabs(4)
        return len(expanded) - len(expanded.lstrip(' '))

    def _parse_param_list(self, params_str: str):
        params: List[str] = []
        defaults = {}
        pos_only: List[str] = []
        kw_only: List[str] = []
        vararg: Optional[str] = None
        kwarg: Optional[str] = None
        param_types: Dict[str, str] = {}
        in_kw_only = False

        if params_str:
            for raw_p in split_top_level(params_str, ','):
                p = raw_p.strip()
                if not p:
                    continue
                if p == '/':
                    pos_only = list(params)
                    continue
                if p == '*':
                    in_kw_only = True
                    continue
                if p.startswith('**'):
                    kw_part = p[2:].strip()
                    if ':' in kw_part:
                        kw_n, kw_t = split_top_level(kw_part, ':', max_splits=1)
                        kwarg = kw_n.strip()
                        if kw_t.strip():
                            param_types[kwarg] = kw_t.strip()
                    else:
                        kwarg = kw_part
                    continue
                if p.startswith('*') and not p.startswith('**'):
                    var_part = p[1:].strip()
                    if ':' in var_part:
                        var_n, var_t = split_top_level(var_part, ':', max_splits=1)
                        vararg = var_n.strip()
                        if var_t.strip():
                            param_types[vararg] = var_t.strip()
                    else:
                        vararg = var_part
                    in_kw_only = True
                    continue
                if '=' in p:
                    p_parts = split_top_level(p, '=', max_splits=1)
                    p_name = p_parts[0].strip()
                    if ':' in p_name:
                        ann_parts = split_top_level(p_name, ':', max_splits=1)
                        p_name = ann_parts[0].strip()
                        if ann_parts[1].strip():
                            param_types[p_name] = ann_parts[1].strip()
                    p_def = self.statement_parser._parse_right_side(p_parts[1].strip())
                    params.append(p_name)
                    defaults[p_name] = p_def
                    if in_kw_only:
                        kw_only.append(p_name)
                    def_type = self.expression_parser.infer_type(p_def)
                    if def_type in ('string', 'str_ptr'):
                        self.parent.variable_types[p_name] = 'str_ptr'
                else:
                    if ':' in p:
                        ann_parts = split_top_level(p, ':', max_splits=1)
                        p_name = ann_parts[0].strip()
                        if ann_parts[1].strip():
                            param_types[p_name] = ann_parts[1].strip()
                    else:
                        p_name = p
                    params.append(p_name)
                    if in_kw_only:
                        kw_only.append(p_name)
        self._last_param_types = param_types
        return params, defaults, pos_only, kw_only, vararg, kwarg

    def parse_def_statement(self, lines: List[str], start_idx: int, decorators: Optional[List[str]] = None) -> Tuple[FunctionDefStatement, int]:
        line, header_consumed = self._collect_header(lines, start_idx)

        hdr_m = re.match(r'^def\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(', line)
        if not hdr_m:
            raise SyntaxError(f"Неверный синтаксис функции в строке {start_idx + 1}")

        func_name = hdr_m.group(1)
        open_idx = line.find('(', hdr_m.end() - 1)
        try:
            params_inner, close_idx = extract_parentheses(line, open_idx)
        except ValueError:
            raise SyntaxError(f"Неверный синтаксис функции в строке {start_idx + 1}")

        params_str = params_inner.strip()
        after_parens = line[close_idx + 1:].strip()
        return_type: Optional[str] = None
        if after_parens:
            if after_parens.startswith('->'):
                return_type = after_parens[2:].strip() or None
            else:
                raise SyntaxError(f"Неверный синтаксис функции в строке {start_idx + 1}")

        params, defaults, pos_only, kw_only, vararg, kwarg = self._parse_param_list(params_str)
        param_types: Dict[str, str] = dict(getattr(self, '_last_param_types', None) or {})

        self.parent.user_functions[func_name] = params
        if vararg:
            self.parent.variable_types[vararg] = 'tuple:number'
        if kwarg:
            self.parent.variable_types[kwarg] = 'dict:number'

        ptr_vars = getattr(self.parent, '_struct_ptr_vars', None)
        if ptr_vars is None:
            ptr_vars = {}
            self.parent._struct_ptr_vars = ptr_vars
        saved_ptr_vars = dict(ptr_vars)
        mem_structs = getattr(self.parent, '_mem_structs', {})
        for p_n, p_t in param_types.items():
            if p_t in mem_structs:
                st_seg = mem_structs[p_t].get('seg')
                def_seg = st_seg if st_seg is not None else FunctionCall(module='cpu', function='ds', args=[])
                ptr_vars[p_n] = (p_t, def_seg)

        try:
            body, next_i = self._parse_indented_block(lines, start_idx, header_consumed=header_consumed)
        finally:
            self.parent._struct_ptr_vars = saved_ptr_vars

        fn_stmt = FunctionDefStatement(
            name=func_name,
            params=params,
            body=body,
            return_type=return_type,
            defaults=defaults,
            pos_only=pos_only,
            kw_only=kw_only,
            vararg=vararg,
            kwarg=kwarg,
            decorators=list(decorators) if decorators else []
        )
        fn_stmt.param_types = param_types
        return fn_stmt, next_i - start_idx

    def parse_class_statement(self, lines: List[str], start_idx: int, decorators: Optional[List[str]] = None) -> Tuple[ClassDefStatement, int]:
        line = self._clean_header(lines[start_idx])

        match = re.match(r'^class\s+([a-zA-Z_][a-zA-Z0-9_]*)(?:\s*\(\s*(.*?)\s*\))?$', line)
        if not match:
            raise SyntaxError(f"Неверный синтаксис класса в строке {start_idx + 1}")

        class_name = match.group(1)
        bases_raw = match.group(2).strip() if match.group(2) else ''
        base_classes: List[str] = []
        if bases_raw:
            for b in split_top_level(bases_raw, ','):
                b_clean = b.strip()
                if b_clean:
                    base_classes.append(b_clean)
        base_class = base_classes[0] if base_classes else None

        cls_decorators = list(decorators) if decorators else []
        is_dataclass = any(
            d in ('dataclass', 'dataclasses.dataclass')
            or d.startswith(('dataclass(', 'dataclasses.dataclass('))
            for d in cls_decorators
        )
        struct_seg: Optional[int] = None
        is_mem_struct = False
        for d in cls_decorators:
            d_s = d.strip()
            if d_s in ('mem.struct', 'struct', 'packed'):
                is_mem_struct = True
            else:
                m_seg = re.match(r'^(?:mem\.struct|struct|packed)\s*\((.*)\)$', d_s)
                if m_seg:
                    is_mem_struct = True
                    inner_d = m_seg.group(1).strip()
                    if inner_d:
                        for arg_p in split_top_level(inner_d, ','):
                            arg_p = arg_p.strip()
                            if '=' in arg_p:
                                k_s, v_s = [x.strip() for x in arg_p.split('=', 1)]
                                if k_s in ('seg', 'segment'):
                                    struct_seg = int(v_s, 0)
                            elif arg_p:
                                struct_seg = int(arg_p, 0)
        if is_mem_struct and not any(d in ('mem.struct', 'packed') for d in cls_decorators):
            cls_decorators.append('mem.struct')

        self.parent.classes[class_name] = {
            'base': base_class,
            'bases': base_classes,
            'methods': {},
            'prop_getters': {},
            'prop_setters': {},
            'static_methods': set(),
            'abstract_methods': set(),
            'class_vars': {},
            'decorators': cls_decorators,
            'dataclass_fields': [],
            'struct_offsets': {},
            'struct_sizes': {},
            'struct_fields': {},
            'struct_seg': struct_seg,
            'is_mem_struct': is_mem_struct,
        }

        methods = []
        class_vars = []
        dataclass_fields = []
        i = start_idx + 1
        indent_level = self._get_indent_level(lines[start_idx])
        pending_decorators: List[str] = []

        while i < len(lines):
            current_line = lines[i].rstrip('\n')

            if not current_line.strip() or current_line.strip().startswith('#'):
                i += 1
                continue

            current_indent = self._get_indent_level(lines[i])
            if current_indent <= indent_level:
                break

            stripped = strip_inline_comment(current_line).strip()
            if stripped in ('pass', '...'):
                i += 1
                continue
            if stripped.startswith("'''") or stripped.startswith('"""'):
                quote = stripped[:3]
                if quote in stripped[3:]:
                    i += 1
                    continue
                i += 1
                while i < len(lines):
                    if quote in lines[i]:
                        i += 1
                        break
                    i += 1
                continue
            if stripped.startswith('@'):
                pending_decorators.append(stripped[1:].strip())
                i += 1
                continue
            if stripped.startswith('def '):
                had_prev_uf = False
                prev_uf_val = None
                m_hdr = re.match(r'^def\s+([a-zA-Z_][a-zA-Z0-9_]*)', stripped)
                if m_hdr and m_hdr.group(1) in self.parent.user_functions:
                    had_prev_uf = True
                    prev_uf_val = self.parent.user_functions[m_hdr.group(1)]

                func_stmt, consumed = self.parse_def_statement(lines, i, decorators=pending_decorators)
                orig_func_name = func_stmt.name

                if had_prev_uf:
                    self.parent.user_functions[orig_func_name] = prev_uf_val
                elif orig_func_name in self.parent.user_functions:
                    del self.parent.user_functions[orig_func_name]

                if 'property' in pending_decorators:
                    m_name = f"{class_name}__prop_get_{orig_func_name}"
                    self.parent.classes[class_name]['prop_getters'][orig_func_name] = (class_name, func_stmt.params)
                elif any(d.endswith('.setter') for d in pending_decorators):
                    m_name = f"{class_name}__prop_set_{orig_func_name}"
                    self.parent.classes[class_name]['prop_setters'][orig_func_name] = (class_name, func_stmt.params)
                else:
                    m_name = f"{class_name}_{orig_func_name}"
                    self.parent.classes[class_name]['methods'][orig_func_name] = (class_name, func_stmt.params)
                    if 'staticmethod' in pending_decorators:
                        self.parent.classes[class_name]['static_methods'].add(orig_func_name)
                    if any(d in ('abstractmethod', 'abc.abstractmethod') for d in pending_decorators):
                        self.parent.classes[class_name]['abstract_methods'].add(orig_func_name)

                pending_decorators = []
                self.parent.user_functions[m_name] = func_stmt.params
                func_stmt.name = m_name
                methods.append(func_stmt)
                i += consumed
            else:
                pending_decorators = []
                annot_match = re.match(r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*(.+)$', stripped)
                if annot_match and not stripped.startswith(('if ', 'if(', 'elif ', 'elif(', 'else', 'while ', 'while(', 'for ', 'try', 'except', 'finally')):
                    field_name = annot_match.group(1)
                    rest = annot_match.group(2).strip()
                    eq_parts = split_top_level(rest, '=', max_splits=1)
                    if len(eq_parts) == 2:
                        type_str = eq_parts[0].strip()
                        default_expr = self.statement_parser._parse_right_side(eq_parts[1].strip())
                    else:
                        type_str = rest
                        default_expr = None
                    dataclass_fields.append((field_name, type_str, default_expr))
                    self.parent.classes[class_name]['dataclass_fields'].append((field_name, type_str, default_expr))
                    self.parent.register_attribute(field_name)
                    if default_expr is not None and not is_dataclass:
                        assign_stmt = AssignmentStatement(variable=Variable(field_name), value=default_expr)
                        class_vars.append(assign_stmt)
                        self.parent.classes[class_name]['class_vars'][field_name] = default_expr
                    i += 1
                    continue

                stmt = self.statement_parser.parse_single_statement(current_line)
                if isinstance(stmt, AssignmentStatement):
                    class_vars.append(stmt)
                    self.parent.classes[class_name]['class_vars'][stmt.variable.name] = stmt.value
                i += 1

        struct_fields: Dict[str, Tuple[int, int, str]] = {}
        if is_mem_struct:
            self.parent.imported_modules.add('mem')
            cur_offset = 0
            class_vars.clear()
            for field_name, type_str, default_expr in dataclass_fields:
                if isinstance(default_expr, int) and not isinstance(default_expr, bool):
                    field_offset = default_expr
                else:
                    field_offset = cur_offset
                norm_t = type_str.strip()
                if norm_t in ('u8', 'i8', 'byte', 'uint8', 'int8'):
                    f_size = 1
                elif norm_t in ('u32', 'i32', 'dword', 'uint32', 'int32', 'far_ptr'):
                    f_size = 4
                else:
                    f_size = 2
                if field_offset + f_size > cur_offset:
                    cur_offset = field_offset + f_size
                struct_fields[field_name] = (field_offset, f_size, norm_t)
                self.parent.classes[class_name]['struct_offsets'][field_name] = field_offset
                self.parent.classes[class_name]['struct_sizes'][field_name] = f_size
                self.parent.classes[class_name]['class_vars'][field_name] = field_offset
                class_vars.append(AssignmentStatement(variable=Variable(field_name), value=field_offset))

            self.parent.classes[class_name]['struct_offsets']['SIZE'] = cur_offset
            self.parent.classes[class_name]['class_vars']['SIZE'] = cur_offset
            self.parent.classes[class_name]['struct_fields'] = dict(struct_fields)
            if struct_seg is not None:
                self.parent.classes[class_name]['class_vars']['SEG'] = struct_seg
            class_vars.append(AssignmentStatement(variable=Variable('SIZE'), value=cur_offset))

            mem_structs = getattr(self.parent, '_mem_structs', None)
            if mem_structs is None:
                mem_structs = {}
                self.parent._mem_structs = mem_structs
            mem_structs[class_name] = {
                'fields': dict(struct_fields),
                'offsets': dict(self.parent.classes[class_name]['struct_offsets']),
                'sizes': dict(self.parent.classes[class_name]['struct_sizes']),
                'size': cur_offset,
                'seg': struct_seg,
            }

        for b_cls in base_classes:
            if b_cls in self.parent.classes:
                parent_info = self.parent.classes[b_cls]
                for m_name, (def_class, params) in parent_info['methods'].items():
                    if m_name not in self.parent.classes[class_name]['methods']:
                        self.parent.classes[class_name]['methods'][m_name] = (def_class, params)
                        self.parent.user_functions[f"{def_class}_{m_name}"] = params
                for p_name, (def_class, params) in parent_info.get('prop_getters', {}).items():
                    if p_name not in self.parent.classes[class_name]['prop_getters']:
                        self.parent.classes[class_name]['prop_getters'][p_name] = (def_class, params)
                for p_name, (def_class, params) in parent_info.get('prop_setters', {}).items():
                    if p_name not in self.parent.classes[class_name]['prop_setters']:
                        self.parent.classes[class_name]['prop_setters'][p_name] = (def_class, params)
                for sm in parent_info.get('static_methods', set()):
                    self.parent.classes[class_name]['static_methods'].add(sm)
                for cv_name, cv_val in parent_info.get('class_vars', {}).items():
                    if cv_name not in self.parent.classes[class_name]['class_vars']:
                        self.parent.classes[class_name]['class_vars'][cv_name] = cv_val

        cls_stmt = ClassDefStatement(
            name=class_name,
            base_class=base_class,
            methods=methods,
            base_classes=base_classes,
            class_vars=class_vars,
            decorators=cls_decorators,
            dataclass_fields=dataclass_fields
        )
        if is_mem_struct:
            cls_stmt.is_mem_struct = True
            cls_stmt.struct_fields = dict(struct_fields)
            cls_stmt.struct_offsets = dict(self.parent.classes[class_name]['struct_offsets'])
            cls_stmt.struct_sizes = dict(self.parent.classes[class_name]['struct_sizes'])
            cls_stmt.struct_seg = struct_seg
        return cls_stmt, i - start_idx

    def _parse_except_header(self, header: str) -> Tuple[List[str], Optional[str]]:
        if header == 'except':
            return [], None
        rest = header[6:].strip()
        target = None
        as_match = re.match(r'^(.+?)\s+as\s+([a-zA-Z_][a-zA-Z0-9_]*)$', rest)
        if as_match:
            type_part = as_match.group(1).strip()
            target = as_match.group(2).strip()
        else:
            type_part = rest
        if type_part.startswith('(') and type_part.endswith(')'):
            inner = type_part[1:-1].strip()
            exc_types = [t.strip() for t in split_top_level(inner, ',') if t.strip()]
        else:
            exc_types = [type_part] if type_part else []
        return exc_types, target

    def parse_try_statement(self, lines: List[str], start_idx: int) -> Tuple[TryStatement, int]:
        indent_level = self._get_indent_level(lines[start_idx])
        try_body: List[Statement] = []
        except_clauses: List[ExceptClause] = []
        else_body: Optional[List[Statement]] = None
        finally_body: Optional[List[Statement]] = None
        section = 'try'
        i = start_idx + 1

        while i < len(lines):
            current_line = lines[i].rstrip('\n')
            if not current_line.strip() or current_line.strip().startswith('#'):
                i += 1
                continue
            current_indent = self._get_indent_level(lines[i])
            if current_indent < indent_level:
                break
            if current_indent == indent_level:
                stripped_line = self._clean_header(current_line)
                if stripped_line == 'except' or stripped_line.startswith('except ') or stripped_line.startswith('except('):
                    exc_types, target = self._parse_except_header(stripped_line)
                    if target:
                        if len(exc_types) == 1 and exc_types[0] in self.parent.classes:
                            self.parent.variable_types[target] = f"object:{exc_types[0]}"
                        else:
                            self.parent.variable_types[target] = 'str_ptr'
                    except_clauses.append(ExceptClause(exc_types=exc_types, target=target, body=[]))
                    section = 'except'
                    i += 1
                    continue
                elif stripped_line == 'else':
                    else_body = []
                    section = 'else'
                    i += 1
                    continue
                elif stripped_line == 'finally':
                    finally_body = []
                    section = 'finally'
                    i += 1
                    continue
                else:
                    break
            if current_indent > indent_level:
                stmt, consumed = self.statement_parser.parse_statement_with_block(lines, i)
                if stmt:
                    if section == 'try':
                        try_body.append(stmt)
                    elif section == 'except':
                        except_clauses[-1].body.append(stmt)
                    elif section == 'else':
                        else_body.append(stmt)
                    elif section == 'finally':
                        finally_body.append(stmt)
                    i += consumed
                else:
                    i += consumed if consumed > 0 else 1
                continue
            i += 1

        return TryStatement(
            body=try_body,
            except_clauses=except_clauses,
            else_body=else_body,
            finally_body=finally_body
        ), i - start_idx
