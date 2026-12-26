# parser/statement_parser.py
import copy
import re
from typing import Any, Dict, List, Optional, Tuple, Union
from tensorlang.ast import *
from .ast_nodes import MatchCase, MatchStatement, EnumDefStatement
from .expression_parser import ExpressionParser
from .pratt_expr_parser import parse_string_literal
from .condition_parser import ConditionParser
from .block_parser import BlockParser
from .lexer import strip_inline_comment, split_top_level, extract_parentheses, count_bracket_delta
from tensorlang.runtime import registry, MODULE_CONSTANTS

try:
    from tensorlang.runtime.modules import pmode_mod
    pmode_mod.register_module(registry)
except Exception:
    pass


_FORBIDDEN_ANNOT_NAMES = frozenset({
    'if', 'elif', 'else', 'while', 'for', 'def', 'class', 'try', 'except', 'finally',
    'match', 'case', 'default', 'return', 'raise', 'del', 'import', 'from', 'global',
    'nonlocal', 'pass', 'break', 'continue', 'with', 'async', 'await', 'yield',
    'assert', 'lambda', 'and', 'or', 'not', 'in', 'is',
})

_TYPE_ANNOT_RE = re.compile(
    r'^[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*(?:\s*\[.+\])?'
    r'(?:\s*\|\s*[a-zA-Z_][a-zA-Z0-9_\.\[\],\s]*)*$'
)


def _add_struct_offset(base_off: Any, delta: int) -> Any:
    if delta == 0:
        return copy.deepcopy(base_off)
    if isinstance(base_off, int) and not isinstance(base_off, bool):
        return base_off + delta
    return Expression(copy.deepcopy(base_off), '+', delta)


def _build_struct_read_expr(seg_expr: Any, base_off: Any, foff: int, fsz: int) -> FunctionCall:
    off_expr = _add_struct_offset(base_off, foff)
    if fsz == 1:
        fn = 'read8'
    elif fsz == 4 and registry.is_registered('mem', 'read32'):
        fn = 'read32'
    else:
        fn = 'read16'
    return FunctionCall(module='mem', function=fn, args=[copy.deepcopy(seg_expr), off_expr])


def _build_struct_write_stmts(seg_expr: Any, base_off: Any, foff: int, fsz: int, val_expr: Any) -> List[FunctionCall]:
    off_lo = _add_struct_offset(base_off, foff)
    if fsz == 1:
        return [FunctionCall(module='mem', function='write8', args=[copy.deepcopy(seg_expr), off_lo, val_expr])]
    if fsz == 4:
        if registry.is_registered('mem', 'write32'):
            return [FunctionCall(module='mem', function='write32', args=[copy.deepcopy(seg_expr), off_lo, val_expr])]
        off_hi = _add_struct_offset(base_off, foff + 2)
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


class StatementParser:
    def __init__(self, parent_parser):
        self.parent = parent_parser
        self.expression_parser = ExpressionParser(parent_parser)
        self.condition_parser = ConditionParser(parent_parser, self.expression_parser)
        self.block_parser = BlockParser(parent_parser, self)
        self._enum_auto_counter = 0
        self._current_enum_vars = {}
        self._pending_extra_stmts: List[Tuple[Statement, int]] = []

    def _make_syntax_error(self, line: str) -> SyntaxError:
        filename = getattr(self.parent, 'filename', None) or "<string>"
        line_num = self.parent.get_line_num() if hasattr(self.parent, 'get_line_num') else getattr(self.parent, 'line_num', 1)
        if not line_num or line_num < 1:
            line_num = 1
        err = SyntaxError(f"{filename}:{line_num}: SyntaxError: invalid syntax: {line.strip()}")
        err.line_num = line_num
        err.source_line = line.rstrip('\r\n')
        return err

    def _parse_del(self, stripped: str) -> Optional[DelStatement]:
        if stripped.startswith('del '):
            target_str = stripped[4:].strip()
            if not target_str:
                raise SyntaxError("Пустое выражение в del")
            parts = [p.strip() for p in split_top_level(target_str, ',') if p.strip()]
            if len(parts) == 1:
                target = self._parse_right_side(parts[0])
                if target is None:
                    raise SyntaxError(f"Неверная цель del: {target_str}")
                return DelStatement(target=target)
            targets = []
            for p in parts:
                t = self._parse_right_side(p)
                if t is None:
                    raise SyntaxError(f"Неверная цель del: {p}")
                targets.append(t)
            return DelStatement(target=TupleLiteral(elements=targets))
        return None

    def _parse_unpack_assignment(self, stripped: str) -> Optional[UnpackAssignment]:
        if '=' not in stripped or stripped.startswith(('if ', 'if(', 'while ', 'while(', 'elif ', 'elif(', 'for ', 'def ', 'class ', 'return ')):
            return None
        parts = split_top_level(stripped, '=', max_splits=1)
        if len(parts) != 2:
            return None
        left, right = parts[0].strip(), parts[1].strip()
        if not left or not right:
            return None
        if left.endswith(('!', '<', '>', '=', '+', '-', '*', '/', '%', '&', '|', '^')) or right.startswith('='):
            return None

        has_top_comma = len(split_top_level(left, ',')) > 1 or left.endswith(',')
        is_bracketed_unpack = (
            self.expression_parser._is_enclosed_by_matching_brackets(left, '(', ')')
            or self.expression_parser._is_enclosed_by_matching_brackets(left, '[', ']')
        ) and (',' in left or '*' in left)
        starts_with_star = left.startswith('*') and not left.startswith('**')

        if not (has_top_comma or is_bracketed_unpack or starts_with_star):
            return None

        targets = self.expression_parser.parse_unpack_targets(left)
        if not targets:
            return None

        rhs_val = self._parse_right_side(right)
        if rhs_val is None:
            raise SyntaxError(f"Неверное значение: {right}")
        return UnpackAssignment(targets=targets, value=rhs_val)

    def _parse_array_assignment(self, stripped: str) -> Optional[ArrayAssignment]:
        if '=' not in stripped:
            return None
        # Check compound assignment on array element: arr[i] += val
        compound_match = re.match(r'^(.+?\]\s*)(\+=|-=|\*\*=|//=|\*=|/=|%=|&=|\|=|\^=|<<=|>>=)\s*(.+)$', stripped)
        if compound_match:
            left_str, op_assign, right_str = compound_match.group(1).strip(), compound_match.group(2), compound_match.group(3).strip()
            arr_access = self.expression_parser.parse_array_access(left_str)
            if arr_access is not None:
                rhs_val = self._parse_right_side(right_str)
                if rhs_val is None:
                    raise SyntaxError(f"Неверное значение: {right_str}")
                op = op_assign[:-1]
                return ArrayAssignment(target=arr_access, value=Expression(arr_access, op, rhs_val))

        parts = split_top_level(stripped, '=', max_splits=1)
        if len(parts) != 2:
            return None
        left, right = parts[0].strip(), parts[1].strip()
        if left.endswith(('!', '<', '>', '=')) or right.startswith('='):
            return None
        arr_access = self.expression_parser.parse_array_access(left)
        if arr_access is None:
            return None
        value = self._parse_right_side(right)
        if value is None:
            raise SyntaxError(f"Неверное значение: {right}")
        return ArrayAssignment(target=arr_access, value=value)

    def _try_emit_struct_ptr_write(self, attr_node: AttributeAccess, val: Any, op: Optional[str] = None) -> Optional[Statement]:
        if not isinstance(attr_node.object, Variable):
            return None
        vname = attr_node.object.name
        fname = attr_node.attribute
        ptr_vars = getattr(self.parent, '_struct_ptr_vars', {})
        if vname not in ptr_vars:
            return None
        st_name, seg_expr = ptr_vars[vname]
        cls_map = getattr(self.parent, 'classes', {})
        if st_name not in cls_map or not cls_map[st_name].get('is_mem_struct'):
            return None
        st_offs = cls_map[st_name].get('struct_offsets', {})
        if fname not in st_offs or fname == 'SIZE':
            return None
        foff = st_offs[fname]
        fsz = cls_map[st_name].get('struct_sizes', {}).get(fname, 2)
        write_val = Expression(_build_struct_read_expr(seg_expr, Variable(vname), foff, fsz), op, val) if op else val
        stmts = _build_struct_write_stmts(seg_expr, Variable(vname), foff, fsz, write_val)
        for extra in stmts[1:]:
            self._pending_extra_stmts.append((extra, 1))
        return stmts[0]

    def _parse_attribute_assignment(self, stripped: str) -> Optional[Statement]:
        compound_match = re.match(r'^([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+)\s*(\+=|-=|\*\*=|//=|\*=|/=|%=|&=|\|=|\^=|<<=|>>=)\s*(.+)$', stripped)
        if compound_match:
            left, op_assign, right = compound_match.group(1).strip(), compound_match.group(2), compound_match.group(3).strip()
            attr_node = self.expression_parser.parse_attribute_access(left)
            if attr_node:
                val = self._parse_right_side(right)
                if val is not None:
                    st_write = self._try_emit_struct_ptr_write(attr_node, val, op=op_assign[:-1])
                    if st_write is not None:
                        return st_write
                    return AttributeAssignment(target=attr_node, value=Expression(attr_node, op_assign[:-1], val))

        match = re.match(r'^([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+)\s*=\s*([^=].*)$', stripped)
        if match:
            left, right = match.group(1).strip(), match.group(2).strip()
            attr_node = self.expression_parser.parse_attribute_access(left)
            if attr_node:
                val = self._parse_right_side(right)
                if val is not None:
                    st_write = self._try_emit_struct_ptr_write(attr_node, val)
                    if st_write is not None:
                        return st_write
                    return AttributeAssignment(target=attr_node, value=val)
        return None

    def _parse_struct_set_statement(self, stripped: str) -> Optional[Statement]:
        m = re.match(r'^([a-zA-Z_][a-zA-Z0-9_]*)\.set_([a-zA-Z_][a-zA-Z0-9_]*)\s*\((.*)\)$', stripped)
        if not m:
            return None
        open_p = stripped.find('(')
        if open_p != -1:
            try:
                _, close_p = extract_parentheses(stripped, open_p)
                if close_p != len(stripped) - 1:
                    return None
            except ValueError:
                return None
        cls_name, fname, args_str = m.group(1), m.group(2), m.group(3).strip()
        cls_map = getattr(self.parent, 'classes', {})
        if cls_name not in cls_map or not cls_map[cls_name].get('is_mem_struct'):
            return None
        st_offs = cls_map[cls_name].get('struct_offsets', {})
        if fname not in st_offs or fname == 'SIZE':
            return None
        p_args = self._parse_args_list(args_str) if args_str else []
        if len(p_args) not in (2, 3):
            return None
        st_seg = cls_map[cls_name].get('struct_seg')
        def_seg = st_seg if st_seg is not None else FunctionCall(module='cpu', function='ds', args=[])
        seg_e, base_e, val_e = (def_seg, p_args[0], p_args[1]) if len(p_args) == 2 else (p_args[0], p_args[1], p_args[2])
        foff = st_offs[fname]
        fsz = cls_map[cls_name].get('struct_sizes', {}).get(fname, 2)
        stmts = _build_struct_write_stmts(seg_e, base_e, foff, fsz, val_e)
        for extra in stmts[1:]:
            self._pending_extra_stmts.append((extra, 1))
        return stmts[0]

    def _is_valid_type_annotation(self, type_str: str) -> bool:
        t = type_str.strip()
        if not t or count_bracket_delta(t) != 0:
            return False
        return bool(_TYPE_ANNOT_RE.match(t))

    def _bind_struct_ptr_from_call(self, var_name: str, right_side: str) -> Optional[Any]:
        m = re.match(r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*\((.*)\)$', right_side.strip())
        if not m:
            return None
        open_p = right_side.strip().find('(')
        try:
            _, close_p = extract_parentheses(right_side.strip(), open_p)
            if close_p != len(right_side.strip()) - 1:
                return None
        except ValueError:
            return None
        cls_name, args_str = m.group(1), m.group(2).strip()
        cls_map = getattr(self.parent, 'classes', {})
        if cls_name not in cls_map or not cls_map[cls_name].get('is_mem_struct'):
            return None
        args = self._parse_args_list(args_str) if args_str else []
        if len(args) not in (1, 2):
            return None
        ptr_vars = getattr(self.parent, '_struct_ptr_vars', None)
        if ptr_vars is None:
            ptr_vars = {}
            self.parent._struct_ptr_vars = ptr_vars
        st_seg = cls_map[cls_name].get('struct_seg')
        def_seg = st_seg if st_seg is not None else FunctionCall(module='cpu', function='ds', args=[])
        if len(args) == 1:
            ptr_vars[var_name] = (cls_name, def_seg)
            return args[0]
        ptr_vars[var_name] = (cls_name, args[0])
        return args[1]

    def _bind_struct_ptr_from_type(self, var_name: str, type_str: str) -> None:
        t = type_str.strip()
        cls_map = getattr(self.parent, 'classes', {})
        if t in cls_map and cls_map[t].get('is_mem_struct'):
            ptr_vars = getattr(self.parent, '_struct_ptr_vars', None)
            if ptr_vars is None:
                ptr_vars = {}
                self.parent._struct_ptr_vars = ptr_vars
            if var_name not in ptr_vars:
                st_seg = cls_map[t].get('struct_seg')
                def_seg = st_seg if st_seg is not None else FunctionCall(module='cpu', function='ds', args=[])
                ptr_vars[var_name] = (t, def_seg)

    def _parse_type_annotation_statement(self, stripped: str) -> Tuple[Optional[Statement], bool]:
        if ':' not in stripped:
            return None, False
        colon_parts = split_top_level(stripped, ':', max_splits=1)
        if len(colon_parts) != 2:
            return None, False
        lhs = colon_parts[0].strip()
        after_colon = colon_parts[1].strip()
        if not lhs or not after_colon:
            return None, False

        is_ident = bool(re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', lhs)) and lhs not in _FORBIDDEN_ANNOT_NAMES
        is_attr = False
        if not is_ident and re.match(r'^[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+$', lhs):
            if lhs.split('.', 1)[0] not in _FORBIDDEN_ANNOT_NAMES:
                is_attr = True
        if not is_ident and not is_attr:
            return None, False

        eq_parts = split_top_level(after_colon, '=', max_splits=1)
        if (
            len(eq_parts) == 2
            and not eq_parts[0].rstrip().endswith(('!', '<', '>', '=', '+', '-', '*', '/', '%', '&', '|', '^'))
            and not eq_parts[1].lstrip().startswith('=')
        ):
            type_str = eq_parts[0].strip()
            rhs_str = eq_parts[1].strip()
            if not self._is_valid_type_annotation(type_str) or not rhs_str:
                return None, False
            if is_attr:
                attr_node = self.expression_parser.parse_attribute_access(lhs)
                val = self._parse_right_side(rhs_str)
                if attr_node is None or val is None:
                    raise self._make_syntax_error(stripped)
                st_write = self._try_emit_struct_ptr_write(attr_node, val)
                if st_write is not None:
                    return st_write, True
                stmt_a = AttributeAssignment(target=attr_node, value=val)
                stmt_a.type_annotation = type_str
                return stmt_a, True

            var_annots = getattr(self.parent, '_var_annotations', None)
            if var_annots is None:
                var_annots = {}
                self.parent._var_annotations = var_annots
            var_annots[lhs] = type_str

            bound_val = self._bind_struct_ptr_from_call(lhs, rhs_str)
            if bound_val is not None:
                rhs_val = bound_val
            else:
                self._bind_struct_ptr_from_type(lhs, type_str)
                rhs_val = self._parse_right_side(rhs_str)
            if rhs_val is None:
                raise self._make_syntax_error(stripped)
            inferred = self.expression_parser.infer_type(rhs_val)
            if inferred != 'unknown':
                self.parent.variable_types[lhs] = inferred
            stmt_v = AssignmentStatement(variable=Variable(lhs), value=rhs_val)
            stmt_v.type_annotation = type_str
            return stmt_v, True

        if not self._is_valid_type_annotation(after_colon):
            return None, False
        if is_attr:
            for p_attr in lhs.split('.')[1:]:
                self.parent.register_attribute(p_attr)
        else:
            var_annots = getattr(self.parent, '_var_annotations', None)
            if var_annots is None:
                var_annots = {}
                self.parent._var_annotations = var_annots
            var_annots[lhs] = after_colon
            self._bind_struct_ptr_from_type(lhs, after_colon)
        return None, True

    def parse_statement_with_block(self, lines: List[str], start_idx: int) -> Tuple[Optional[Statement], int]:
        self.parent.line_num = start_idx + 1
        if self._pending_extra_stmts:
            stmt, pending_consumed = self._pending_extra_stmts.pop(0)
            if not getattr(stmt, 'line_num', None):
                stmt.line_num = start_idx + 1
            if not getattr(stmt, 'source_line', None) and 0 <= start_idx < len(lines):
                stmt.source_line = lines[start_idx].rstrip('\r\n')
            return stmt, (0 if self._pending_extra_stmts else pending_consumed)

        try:
            stmt, consumed = self._parse_statement_with_block_inner(lines, start_idx)
        except SyntaxError as err:
            if not getattr(err, 'line_num', None):
                err.line_num = self.parent.get_line_num() if hasattr(self.parent, 'get_line_num') else (start_idx + 1)
            if not getattr(err, 'source_line', None) and 0 <= (err.line_num - 1) < len(lines):
                err.source_line = lines[err.line_num - 1].rstrip('\r\n')
            raise
        if stmt is not None:
            if not getattr(stmt, 'line_num', None):
                stmt.line_num = start_idx + 1
            if not getattr(stmt, 'source_line', None) and 0 <= start_idx < len(lines):
                stmt.source_line = lines[start_idx].rstrip('\r\n')
            if self._pending_extra_stmts:
                final_consumed = consumed if consumed > 0 else 1
                self._pending_extra_stmts = [(s, final_consumed) for s, _ in self._pending_extra_stmts]
                return stmt, 0
        return stmt, consumed

    def _parse_statement_with_block_inner(self, lines: List[str], start_idx: int) -> Tuple[Optional[Statement], int]:
        line = lines[start_idx].strip()
        if line.startswith("'''") or line.startswith('"""'):
            quote = line[:3]
            if quote in line[3:]:
                return None, 1
            j = start_idx + 1
            while j < len(lines):
                if quote in lines[j]:
                    return None, j - start_idx + 1
                j += 1
            return None, len(lines) - start_idx
        if line.startswith('@') and re.match(r'^@[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*(?:\s*\(.*\))?$', strip_inline_comment(lines[start_idx]).strip()):
            decorators = []
            j = start_idx
            while j < len(lines):
                cur_s = strip_inline_comment(lines[j]).strip()
                if not cur_s:
                    j += 1
                    continue
                if cur_s.startswith('@'):
                    if not re.match(r'^@[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*(?:\s*\(.*\))?$', cur_s):
                        self.parent.line_num = j + 1
                        raise self._make_syntax_error(lines[j])
                    dec_name = cur_s[1:].strip()
                    decorators.append(dec_name)
                    j += 1
                    continue
                if cur_s.startswith('def '):
                    stmt, consumed = self.block_parser.parse_def_statement(lines, j, decorators=decorators)
                    return stmt, (j - start_idx) + consumed
                if cur_s.startswith('class '):
                    stmt, consumed = self._parse_class_with_enum(lines, j, decorators=decorators)
                    return stmt, (j - start_idx) + consumed
                err = SyntaxError(f"Ожидается def или class после декоратора @{decorators[-1]} в строке {j + 1}")
                err.line_num = j + 1
                err.source_line = lines[j].rstrip('\r\n')
                raise err
            err_eof = SyntaxError(f"Незавершенный декоратор в строке {start_idx + 1}")
            err_eof.line_num = start_idx + 1
            err_eof.source_line = lines[start_idx].rstrip('\r\n')
            raise err_eof
        if line.startswith('class '):
            return self._parse_class_with_enum(lines, start_idx)
        if line.startswith('def '):
            return self.block_parser.parse_def_statement(lines, start_idx)
        if line.startswith('if ') or line.startswith('if('):
            return self.block_parser.parse_if_statement(lines, start_idx)
        elif line.startswith('elif ') or line.startswith('elif('):
            raise SyntaxError(f"elif без if: строка {start_idx + 1}")
        elif line.startswith('while ') or line.startswith('while('):
            return self.block_parser.parse_while_statement(lines, start_idx)
        elif line.startswith('for '):
            return self.block_parser.parse_for_statement(lines, start_idx)
        elif (line.startswith('match ') or line.startswith('match(')) and strip_inline_comment(line).strip().endswith(':'):
            return self._parse_match_statement(lines, start_idx)
        elif line.startswith('case ') or line.startswith('case(') or line == 'case _:':
            raise SyntaxError(f"case без match: строка {start_idx + 1}")
        elif line == 'try:' or line.startswith('try:'):
            return self.block_parser.parse_try_statement(lines, start_idx)
        elif line == 'except:' or line.startswith('except ') or line.startswith('except('):
            raise SyntaxError(f"except без try: строка {start_idx + 1}")
        elif line == 'finally:' or line.startswith('finally:'):
            raise SyntaxError(f"finally без try: строка {start_idx + 1}")
        if '=' in line:
            top_eq = split_top_level(line, '=', max_splits=1)
            if len(top_eq) == 2:
                left, right = top_eq[0], top_eq[1]
                r_strip = right.strip()
                ml_prefixes = ("'''", '"""', "r'''", 'r"""', "R'''", 'R"""')
                for pref in ml_prefixes:
                    if r_strip.startswith(pref):
                        is_raw = pref.lower().startswith('r')
                        quote = pref[-3:]
                        content_after = r_strip[len(pref):]
                        if quote in content_after:
                            pos = content_after.index(quote)
                            content = content_after[:pos]
                            if is_raw:
                                content = content.replace('\\', '\\\\')
                            stmt = AssignmentStatement(variable=Variable(left.strip()), value=content)
                            self.parent.variable_types[left.strip()] = 'string'
                            return stmt, 1
                        else:
                            raw_first_eq = split_top_level(lines[start_idx].rstrip('\r\n'), '=', max_splits=1)
                            first_after = raw_first_eq[1].lstrip()[len(pref):] if len(raw_first_eq) == 2 else content_after
                            collected = [first_after]
                            i = start_idx + 1
                            while i < len(lines):
                                cur = lines[i].rstrip('\r\n')
                                if quote in cur:
                                    pos = cur.index(quote)
                                    collected.append(cur[:pos])
                                    i += 1
                                    break
                                else:
                                    collected.append(cur)
                                    i += 1
                            full_content = "\n".join(collected)
                            if is_raw:
                                full_content = full_content.replace('\\', '\\\\')
                            stmt = AssignmentStatement(variable=Variable(left.strip()), value=full_content)
                            self.parent.variable_types[left.strip()] = 'string'
                            return stmt, i - start_idx

        clean_first = strip_inline_comment(lines[start_idx]).strip()
        if clean_first.startswith('import ') and ',' in clean_first:
            imp_rest = clean_first[7:].strip().rstrip(';').strip()
            imp_parts = [p.strip() for p in split_top_level(imp_rest, ',') if p.strip()]
            if len(imp_parts) > 1 and all(
                re.match(r'^([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*)(?:\s+as\s+([a-zA-Z_]\w*))?$', p)
                for p in imp_parts
            ):
                raw_l = lines[start_idx]
                indent = raw_l[:len(raw_l) - len(raw_l.lstrip())]
                lines[start_idx:start_idx + 1] = [f"{indent}import {p}" for p in imp_parts]
                clean_first = strip_inline_comment(lines[start_idx]).strip()

        delta = count_bracket_delta(clean_first)
        if delta > 0:
            collected = [clean_first]
            i = start_idx + 1
            balance = delta
            while i < len(lines) and balance > 0:
                next_line = strip_inline_comment(lines[i].rstrip('\r\n')).strip()
                balance += count_bracket_delta(next_line)
                if next_line:
                    collected.append(next_line)
                i += 1
            if balance > 0:
                raise self._make_syntax_error(lines[start_idx])
            stmt = self.parse_single_statement(' '.join(collected))
            return stmt, i - start_idx

        stmt = self.parse_single_statement(lines[start_idx])
        return stmt, 1 if stmt else 0

    def parse_single_statement(self, line: str) -> Optional[Statement]:
        stripped = strip_inline_comment(line).strip().rstrip(';').strip()
        if not stripped:
            return None

        if stripped == 'break':
            return BreakStatement()
        if stripped == 'continue':
            return ContinueStatement()
        if stripped in ('pass', '...'):
            return None
        if parse_string_literal(stripped) is not None or self.expression_parser.parse_fstring_literal(stripped) is not None:
            return None
        if stripped.startswith('global '):
            names = [n.strip() for n in stripped[7:].split(',') if n.strip()]
            return GlobalStatement(names=names)
        if stripped.startswith('nonlocal '):
            names = [n.strip() for n in stripped[9:].split(',') if n.strip()]
            return NonlocalStatement(names=names)

        ann_stmt, ann_handled = self._parse_type_annotation_statement(stripped)
        if ann_handled:
            return ann_stmt

        stmts = [
            self._parse_import,
            self._parse_return,
            self._parse_raise,
            self._parse_del,
            self._parse_unpack_assignment,
            self._parse_assignment,
            self._parse_array_assignment,
            self._parse_attribute_assignment,
            self._parse_struct_set_statement,
            self._parse_function_call
        ]

        for parser_func in stmts:
            stmt = parser_func(stripped)
            if stmt:
                return stmt

        raise self._make_syntax_error(line)

    def _parse_args_list(self, args_str: str) -> list:
        if not args_str.strip():
            return []
        raw_args = self._split_args(args_str)
        args = []
        for arg in raw_args:
            arg_s = arg.strip()
            if arg_s.startswith('**'):
                dstar_val = self._parse_right_side(arg_s[2:].strip())
                if dstar_val is None:
                    raise SyntaxError(f"Неверный аргумент распаковки словаря: {arg}")
                args.append(DoubleStarredArg(value=dstar_val))
                continue
            if arg_s.startswith('*') and not arg_s.startswith('**'):
                star_val = self._parse_right_side(arg_s[1:].strip())
                if star_val is None:
                    raise SyntaxError(f"Неверный аргумент распаковки: {arg}")
                args.append(StarredArg(value=star_val))
                continue
            kw_match = re.match(r'^([a-zA-Z_]\w*)\s*=\s*([^=].*)$', arg_s)
            if kw_match:
                kw_name = kw_match.group(1)
                kw_val = self._parse_right_side(kw_match.group(2).strip())
                if kw_val is None:
                    raise SyntaxError(f"Неверный аргумент: {arg}")
                args.append(KeywordArgument(name=kw_name, value=kw_val))
            else:
                val = self._parse_right_side(arg_s)
                if val is None:
                    raise SyntaxError(f"Неверный аргумент: {arg}")
                args.append(val)
        return args

    def _parse_raise(self, stripped: str) -> Optional[RaiseStatement]:
        if stripped == 'raise':
            return RaiseStatement(exception=None)
        if stripped.startswith('raise '):
            expr_str = stripped[6:].strip()
            val = self._parse_right_side(expr_str)
            if val is None:
                raise SyntaxError(f"Неверное выражение в raise: {expr_str}")
            return RaiseStatement(exception=val)
        return None

    def _parse_import(self, stripped: str) -> Optional[ImportStatement]:
        # from module import * | from module import item1 [as alias1], item2 [as alias2]
        from_match = re.match(
            r'^from\s+(\.+[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*|\.+|[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*)\s+import\s+(.+)$',
            stripped
        )
        if from_match:
            module_name = from_match.group(1).strip()
            rest = from_match.group(2).strip()
            if rest.startswith('(') and rest.endswith(')'):
                rest = rest[1:-1].strip()
            self.parent.imported_modules.add(module_name)
            if '.' in module_name and not module_name.startswith('.'):
                self.parent.imported_modules.add(module_name.split('.')[0])
            if rest == '*':
                return ImportStatement(module_name=module_name, is_from_star=True)

            raw_items = [i.strip() for i in rest.split(',') if i.strip()]
            specific_items: List[str] = []
            item_aliases = {}
            for item_str in raw_items:
                as_m = re.match(r'^([a-zA-Z_]\w*)\s+as\s+([a-zA-Z_]\w*)$', item_str)
                if as_m:
                    orig_name, alias_name = as_m.group(1), as_m.group(2)
                    specific_items.append(orig_name)
                    item_aliases[orig_name] = alias_name
                    if module_name.startswith('.'):
                        self.parent.imported_modules.add(alias_name)
                else:
                    specific_items.append(item_str)
                    if module_name.startswith('.'):
                        self.parent.imported_modules.add(item_str)
            return ImportStatement(
                module_name=module_name,
                specific_items=specific_items,
                item_aliases=item_aliases
            )

        # import module [as alias] [, mod2 [as alias2] ...]
        import_match = re.match(r'^import\s+(.+)$', stripped)
        if import_match:
            rest = import_match.group(1).strip()
            parts = [p.strip() for p in split_top_level(rest, ',') if p.strip()]
            if not parts:
                return None
            parsed_mods: List[Tuple[str, Optional[str]]] = []
            for p in parts:
                m = re.match(r'^([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*)(?:\s+as\s+([a-zA-Z_]\w*))?$', p)
                if not m:
                    return None
                mod_name = m.group(1)
                alias_name = m.group(2)
                self.parent.imported_modules.add(mod_name)
                if '.' in mod_name:
                    self.parent.imported_modules.add(mod_name.split('.')[0])
                if alias_name:
                    self.parent.imported_modules.add(alias_name)
                parsed_mods.append((mod_name, alias_name))
            first_mod, first_alias = parsed_mods[0]
            return ImportStatement(module_name=first_mod, alias=first_alias)

        return None

    def _parse_function_call(self, s: str) -> Optional[FunctionCall]:
        s = s.strip()
        if s.startswith('super'):
            method_call = self.expression_parser.parse_method_call(s)
            if method_call:
                return method_call
        match = re.match(r'^((([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*)\.)?([a-zA-Z_]\w*))\s*\((.*)\)$', s)
        if not match:
            return self.expression_parser.parse_method_call(s)
        open_paren = s.find('(')
        if open_paren != -1:
            _, close_idx = extract_parentheses(s, open_paren)
            if close_idx != len(s) - 1:
                return self.expression_parser.parse_method_call(s)
        module, func, args_str = match.group(3), match.group(4), match.group(5).strip()

        if registry.is_registered(module, func):
            if module is not None and module not in self.parent.imported_modules:
                raise NameError(f"Модуль '{module}' не импортирован!")
            args = self._parse_args_list(args_str)
            return FunctionCall(module=module, function=func, args=args)

        elif module is not None and module in self.parent.imported_modules:
            args = self._parse_args_list(args_str)
            return FunctionCall(module=module, function=func, args=args)

        elif module is None:
            args = self._parse_args_list(args_str)
            if func in self.parent.classes:
                if self.parent.classes[func].get('is_mem_struct') and len(args) in (1, 2):
                    return args[-1]
                return ObjectInstantiation(class_name=func, args=args)
            return FunctionCall(module=None, function=func, args=args)

        method_call = self.expression_parser.parse_method_call(s)
        if method_call:
            return method_call

        return None

    def _split_args(self, args_str: str) -> List[str]:
        parts = split_top_level(args_str, ',')
        merged: List[str] = []
        i = 0
        while i < len(parts):
            curr = parts[i]
            if re.match(r'^\s*lambda\b', curr) and ':' not in curr:
                while i + 1 < len(parts) and ':' not in curr:
                    i += 1
                    curr = curr + ',' + parts[i]
            merged.append(curr)
            i += 1
        return merged

    def _parse_fstring_content(self, text: str) -> FString:
        parts = []
        buf = []
        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            if ch == '{':
                if i + 1 < n and text[i + 1] == '{':
                    buf.append('{')
                    i += 2
                    continue
                if buf:
                    parts.append("".join(buf))
                    buf = []
                # Find matching '}' taking quotes and nested braces into account
                j = i + 1
                depth = 1
                in_q = None
                while j < n and depth > 0:
                    c = text[j]
                    if in_q:
                        if c == '\\':
                            j += 2
                            continue
                        elif c == in_q:
                            in_q = None
                    else:
                        if c in ('"', "'"):
                            in_q = c
                        elif c == '{':
                            depth += 1
                        elif c == '}':
                            depth -= 1
                            if depth == 0:
                                break
                    j += 1
                if depth != 0:
                    raise SyntaxError(f"Unclosed '{{' in f-string: {text}")
                expr = text[i + 1:j].strip()
                fmt_spec = None
                if ':' in expr and not expr.startswith('lambda'):
                    colon_parts = split_top_level(expr, ':', max_splits=1)
                    if len(colon_parts) == 2:
                        expr, fmt_spec = colon_parts[0].strip(), colon_parts[1].strip()
                parsed = self._parse_right_side(expr)
                if parsed is None:
                    raise SyntaxError(f"Invalid expression in f-string: {expr}")
                if fmt_spec in ('0b', 'b'):
                    parsed = FunctionCall(module=None, function='__format_bin__', args=[parsed])
                elif fmt_spec:
                    parsed = FunctionCall(module=None, function='__format_spec__', args=[parsed, fmt_spec])
                parts.append(parsed)
                i = j + 1
            elif ch == '}' and i + 1 < n and text[i + 1] == '}':
                buf.append('}')
                i += 2
            else:
                buf.append(ch)
                i += 1
        if buf:
            parts.append("".join(buf))
        return FString(parts)

    def _parse_assignment(self, stripped: str):
        # 1. Compound assignment: x += 1, x -= 2, x *= 3, x /= 4, x //= 2, x **= 2, etc.
        comp_match = re.match(r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*(\+=|-=|\*\*=|//=|\*=|/=|%=|&=|\|=|\^=|<<=|>>=)\s*(.+)$', stripped)
        if comp_match:
            var_name, op_assign, right_side = comp_match.group(1), comp_match.group(2), comp_match.group(3).strip()
            op = op_assign[:-1]
            rhs_val = self._parse_right_side(right_side)
            if rhs_val is not None:
                var_node = Variable(var_name)
                if op == '+' and (
                    self.parent.variable_types.get(var_name) in ('string', 'str_ptr')
                    or self.expression_parser.infer_type(rhs_val) == 'string'
                ):
                    combined = StringConcat(var_node, rhs_val)
                    self.parent.variable_types[var_name] = 'string'
                else:
                    combined = Expression(var_node, op, rhs_val)
                    inferred = self.expression_parser.infer_type(combined)
                    if inferred != 'unknown' and var_name not in self.parent.variable_types:
                        self.parent.variable_types[var_name] = inferred
                return AssignmentStatement(variable=var_node, value=combined)

        # 2. Standard assignment: x = expr (ignoring ==, !=, <=, >=)
        match = re.match(r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*([^=].*|)$', stripped)
        if match and not stripped.startswith(('if ', 'if(', 'while ', 'while(', 'elif ', 'elif(')):
            var_name, right_side = match.group(1), match.group(2).strip()
            if not right_side:
                return None
            bound_val = self._bind_struct_ptr_from_call(var_name, right_side)
            value = bound_val if bound_val is not None else self._parse_right_side(right_side)
            if value is not None:
                inferred = self.expression_parser.infer_type(value)
                if inferred != 'unknown':
                    self.parent.variable_types[var_name] = inferred
                stmt_v = AssignmentStatement(variable=Variable(var_name), value=value)
                prior_ann = getattr(self.parent, '_var_annotations', {}).get(var_name)
                if prior_ann:
                    stmt_v.type_annotation = prior_ann
                return stmt_v
        return None

    def _parse_right_side(self, s: str):
        s = s.strip()
        if s in ('auto()', 'enum.auto()'):
            self._enum_auto_counter += 1
            return self._enum_auto_counter

        lam = self.expression_parser.parse_lambda(s)
        if lam is not None:
            return lam

        # Implicit tuple packing: e.g. tom = "Tom", 23 or return name, age
        top_commas = split_top_level(s, ',')
        if len(top_commas) > 1 or (len(top_commas) == 1 and s.endswith(',')):
            return TupleLiteral(elements=self.expression_parser._parse_collection_elements(s))

        if s.startswith('(') and s.endswith(')'):
            tup_lit = self.expression_parser.parse_tuple_literal(s)
            if tup_lit is not None:
                return tup_lit

        comp = self.expression_parser._try_parse_comprehension(s, comp_type='tuple')
        if comp is not None:
            return comp

        tern = self.expression_parser.parse_ternary(s)
        if tern is not None:
            return tern

        fstr = self.expression_parser.parse_fstring_literal(s)
        if fstr is not None:
            return fstr

        module_attr_match = re.match(r'^([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*)\.([a-zA-Z_]\w*)$', s)
        if module_attr_match:
            mod, attr = module_attr_match.group(1), module_attr_match.group(2)
            cls_map = getattr(self.parent, 'classes', {})
            if mod in cls_map and attr in cls_map[mod].get('struct_offsets', {}):
                return cls_map[mod]['struct_offsets'][attr]
            if mod in cls_map and attr == 'SEG' and cls_map[mod].get('struct_seg') is not None:
                return cls_map[mod]['struct_seg']
            if mod in cls_map and attr in cls_map[mod].get('class_vars', {}):
                cv_val = cls_map[mod]['class_vars'][attr]
                if isinstance(cv_val, (int, str)) and not isinstance(cv_val, bool):
                    return cv_val
            ptr_vars = getattr(self.parent, '_struct_ptr_vars', {})
            if mod in ptr_vars and ptr_vars[mod][0] in cls_map:
                st_name, seg_expr = ptr_vars[mod]
                st_info = cls_map[st_name]
                if attr == 'SEG' and st_info.get('struct_seg') is not None:
                    return st_info['struct_seg']
                if attr == 'SIZE' and 'SIZE' in st_info.get('struct_offsets', {}):
                    return st_info['struct_offsets']['SIZE']
                if attr in st_info.get('struct_offsets', {}):
                    foff = st_info['struct_offsets'][attr]
                    fsz = st_info.get('struct_sizes', {}).get(attr, 2)
                    return _build_struct_read_expr(seg_expr, Variable(mod), foff, fsz)
            if mod in self.parent.imported_modules or mod in MODULE_CONSTANTS:
                return ModuleAttribute(mod, attr)
            else:
                return self.expression_parser.parse_attribute_access(s)

        arr_lit = self.expression_parser.parse_array_literal(s)
        if arr_lit is not None:
            return arr_lit

        tup_lit = self.expression_parser.parse_tuple_literal(s)
        if tup_lit is not None:
            return tup_lit

        dict_lit = self.expression_parser.parse_dict_literal(s)
        if dict_lit is not None:
            return dict_lit

        cond_expr = self.condition_parser.try_parse_condition_expr(s)
        if cond_expr is not None:
            return cond_expr

        simple = self.expression_parser.parse_simple_value(s)
        if simple is not None:
            return simple

        func_call = self._parse_function_call(s)
        if func_call:
            return func_call

        method_call = self.expression_parser.parse_method_call(s)
        if method_call:
            return method_call

        expr = self.expression_parser.parse_expression(s)
        if expr:
            return expr

        is_not_m = re.match(r'^(.+?)\s+is\s+not\s+(.+)$', s)
        if is_not_m:
            l_val = self._parse_right_side(is_not_m.group(1).strip())
            r_val = self._parse_right_side(is_not_m.group(2).strip())
            if l_val is not None and r_val is not None:
                return Condition(l_val, '!=', r_val)
        is_m = re.match(r'^(.+?)\s+is\s+(.+)$', s)
        if is_m:
            l_val = self._parse_right_side(is_m.group(1).strip())
            r_val = self._parse_right_side(is_m.group(2).strip())
            if l_val is not None and r_val is not None:
                return Condition(l_val, '==', r_val)
        return None

    def _parse_return(self, stripped: str) -> Optional[ReturnStatement]:
        if stripped == 'return':
            return ReturnStatement(None)
        if stripped.startswith('return '):
            value = self._parse_right_side(stripped[7:])
            if value is None:
                raise self._make_syntax_error(stripped)
            return ReturnStatement(value)
        return None

    def _eval_enum_const(self, node, env: dict):
        if isinstance(node, (int, str)) and not isinstance(node, bool):
            return node
        if isinstance(node, Variable) and node.name in env:
            return env[node.name]
        if isinstance(node, Expression):
            l_val = self._eval_enum_const(node.left, env) if node.left is not None else None
            r_val = self._eval_enum_const(node.right, env) if node.right is not None else None
            if node.operator == 'unary_-' and isinstance(r_val, int):
                return -r_val
            if node.operator == 'unary_~' and isinstance(r_val, int):
                return ~r_val
            if isinstance(l_val, int) and isinstance(r_val, int):
                op = node.operator
                if op == '+':
                    return l_val + r_val
                if op == '-':
                    return l_val - r_val
                if op == '*':
                    return l_val * r_val
                if op in ('//', '/') and r_val != 0:
                    return l_val // r_val
                if op == '%' and r_val != 0:
                    return l_val % r_val
                if op == '|':
                    return l_val | r_val
                if op == '&':
                    return l_val & r_val
                if op == '^':
                    return l_val ^ r_val
                if op == '<<':
                    return l_val << r_val
                if op == '>>':
                    return l_val >> r_val
        return node

    def _parse_class_with_enum(self, lines: List[str], start_idx: int, decorators=None):
        self._enum_auto_counter = 0
        self._current_enum_vars = {}

        raw_first = lines[start_idx].rstrip('\r\n')
        clean_first = strip_inline_comment(raw_first).strip()
        colon_parts = split_top_level(clean_first, ':', max_splits=1)

        if len(colon_parts) == 2 and colon_parts[1].strip():
            base_indent = raw_first[:len(raw_first) - len(raw_first.lstrip())]
            header_line = f"{base_indent}{colon_parts[0].strip()}:"
            inline_stmts = [p.strip() for p in split_top_level(colon_parts[1].strip(), ';') if p.strip()]
            expanded_lines = (
                lines[:start_idx]
                + [header_line]
                + [f"{base_indent}    {s}" for s in inline_stmts]
                + lines[start_idx + 1:]
            )
            stmt, exp_consumed = self.block_parser.parse_class_statement(expanded_lines, start_idx, decorators=decorators)
            consumed = max(1, exp_consumed - len(inline_stmts))
        else:
            base_indent_lvl = self.block_parser._get_indent_level(lines[start_idx])
            extra_lines = 0
            expanded_body = []
            k = start_idx + 1
            while k < len(lines):
                raw_k = lines[k].rstrip('\r\n')
                clean_k = strip_inline_comment(raw_k).strip()
                if not clean_k:
                    expanded_body.append(lines[k])
                    k += 1
                    continue
                if self.block_parser._get_indent_level(lines[k]) <= base_indent_lvl:
                    break
                semi_parts = [p.strip() for p in split_top_level(clean_k, ';') if p.strip()]
                if len(semi_parts) > 1 and not clean_k.startswith(('def ', 'if ', 'for ', 'while ', 'try:', 'match ')):
                    k_indent = raw_k[:len(raw_k) - len(raw_k.lstrip())]
                    for sp in semi_parts:
                        expanded_body.append(f"{k_indent}{sp}")
                    extra_lines += len(semi_parts) - 1
                else:
                    expanded_body.append(lines[k])
                k += 1

            if extra_lines > 0:
                expanded_lines = lines[:start_idx + 1] + expanded_body + lines[k:]
                stmt, exp_consumed = self.block_parser.parse_class_statement(expanded_lines, start_idx, decorators=decorators)
                consumed = max(1, exp_consumed - extra_lines)
            else:
                stmt, consumed = self.block_parser.parse_class_statement(lines, start_idx, decorators=decorators)

        if stmt is None:
            return None, consumed

        enum_bases = {'Enum', 'IntEnum', 'Flag', 'IntFlag', 'enum.Enum', 'enum.IntEnum', 'enum.Flag', 'enum.IntFlag'}
        is_explicit_enum = (
            any(b in enum_bases for b in (stmt.base_classes or []))
            or any(d in ('enum', 'Enum', 'IntEnum', 'unique', 'enum.unique') for d in (stmt.decorators or []))
        )
        has_cls_mutation = any(
            re.match(rf'^\s*{re.escape(stmt.name)}\.[a-zA-Z_]\w*\s*[+\-*/%&|^]?=(?!=)', strip_inline_comment(l))
            for l in lines
        )
        is_const_cls = is_explicit_enum or (
            not stmt.methods and not stmt.dataclass_fields and bool(stmt.class_vars) and not has_cls_mutation
        )

        if is_const_cls:
            cls_entry = self.parent.classes.setdefault(
                stmt.name,
                {'methods': [], 'base': stmt.base_class, 'bases': stmt.base_classes, 'class_vars': {}, 'struct_offsets': {}, 'is_struct': False}
            )
            cls_entry.setdefault('struct_offsets', {})
            cls_entry.setdefault('class_vars', {})
            for cv in stmt.class_vars:
                if isinstance(cv, AssignmentStatement) and isinstance(cv.variable, Variable):
                    eval_v = self._eval_enum_const(cv.value, self._current_enum_vars)
                    cv.value = eval_v
                    if isinstance(eval_v, (int, str)) and not isinstance(eval_v, bool):
                        self._current_enum_vars[cv.variable.name] = eval_v
                        cls_entry['struct_offsets'][cv.variable.name] = eval_v
                        cls_entry['class_vars'][cv.variable.name] = eval_v

        if is_explicit_enum:
            clean_bases = [b for b in (stmt.base_classes or []) if b not in enum_bases]
            stmt.base_classes = clean_bases
            stmt.base_class = clean_bases[0] if clean_bases else None
            if stmt.name in self.parent.classes:
                self.parent.classes[stmt.name]['base'] = stmt.base_class
                self.parent.classes[stmt.name]['bases'] = clean_bases
            if not stmt.methods and 'mem.struct' not in (stmt.decorators or []):
                stmt.decorators = list(stmt.decorators or []) + ['mem.struct']
                if stmt.name in self.parent.classes:
                    self.parent.classes[stmt.name]['is_struct'] = True
            members = dict(self.parent.classes.get(stmt.name, {}).get('struct_offsets', {}))
            enum_stmt = EnumDefStatement(
                name=stmt.name,
                members=members,
                base_class=stmt.base_class,
                methods=stmt.methods,
                base_classes=stmt.base_classes,
                class_vars=stmt.class_vars,
                decorators=stmt.decorators,
                dataclass_fields=stmt.dataclass_fields,
            )
            return enum_stmt, consumed

        return stmt, consumed

    @staticmethod
    def _split_case_guard(pat_and_guard: str) -> Tuple[str, Optional[str]]:
        in_q = None
        depth = 0
        n = len(pat_and_guard)
        i = 0
        while i < n:
            ch = pat_and_guard[i]
            if in_q:
                if ch == '\\':
                    i += 2
                    continue
                elif ch == in_q:
                    in_q = None
            else:
                if ch in ('"', "'"):
                    in_q = ch
                elif ch in ('(', '[', '{'):
                    depth += 1
                elif ch in (')', ']', '}'):
                    depth = max(0, depth - 1)
                elif depth == 0 and pat_and_guard[i:i + 4] == ' if ':
                    return pat_and_guard[:i].strip(), pat_and_guard[i + 4:].strip()
            i += 1
        return pat_and_guard.strip(), None

    def _parse_match_statement(self, lines: List[str], start_idx: int) -> Tuple[MatchStatement, int]:
        header = self.block_parser._clean_header(lines[start_idx])
        subject_str = header[5:].strip() if header.startswith('match') else header.strip()
        if not subject_str:
            raise SyntaxError(f"Пустое выражение в match: строка {start_idx + 1}")
        subject = self._parse_right_side(subject_str)
        if subject is None:
            raise SyntaxError(f"Неверное выражение в match: {subject_str}")

        match_indent = self.block_parser._get_indent_level(lines[start_idx])
        cases: List[MatchCase] = []
        i = start_idx + 1

        while i < len(lines):
            raw_line = lines[i].rstrip('\r\n')
            clean_line = strip_inline_comment(raw_line).strip()
            if not clean_line:
                i += 1
                continue
            cur_indent = self.block_parser._get_indent_level(lines[i])
            if cur_indent <= match_indent:
                break

            if not (
                clean_line.startswith('case ')
                or clean_line.startswith('case(')
                or clean_line.startswith('default:')
                or clean_line == 'default'
            ):
                raise SyntaxError(f"Ожидается case внутри match в строке {i + 1}: {clean_line}")

            colon_parts = split_top_level(clean_line, ':', max_splits=1)
            if len(colon_parts) < 2 and not clean_line.endswith(':'):
                raise SyntaxError(f"Ожидается ':' после case в строке {i + 1}")

            case_hdr = colon_parts[0].strip()
            inline_body_str = colon_parts[1].strip() if len(colon_parts) > 1 else ""

            if case_hdr == 'default':
                pat_and_guard = '_'
            elif case_hdr.startswith('case'):
                pat_and_guard = case_hdr[4:].strip()
            else:
                pat_and_guard = case_hdr

            pat_str, guard_str = self._split_case_guard(pat_and_guard)
            guard_cond = self.condition_parser.parse_condition_with_logical(guard_str) if guard_str else None

            if pat_str.startswith('(') and pat_str.endswith(')'):
                try:
                    inner, close_idx = extract_parentheses(pat_str, 0)
                    if close_idx == len(pat_str) - 1 and (len(split_top_level(inner, '|')) > 1 or len(split_top_level(inner, ',')) == 1):
                        pat_str = inner.strip()
                except Exception:
                    pass

            raw_patterns = split_top_level(pat_str, '|')
            parsed_patterns = []
            is_wildcard = False

            for p_raw in raw_patterns:
                p_s = p_raw.strip()
                if not p_s:
                    continue
                if p_s in ('_', 'default', '*'):
                    is_wildcard = True
                    parsed_patterns.append('_')
                else:
                    p_val = self._parse_right_side(p_s)
                    if isinstance(p_val, AttributeAccess) and isinstance(p_val.object, Variable) and p_val.object.name in self.parent.classes:
                        cls_info = self.parent.classes[p_val.object.name]
                        if p_val.attribute in cls_info.get('struct_offsets', {}):
                            p_val = cls_info['struct_offsets'][p_val.attribute]
                        elif p_val.attribute in cls_info.get('class_vars', {}):
                            p_val = cls_info['class_vars'][p_val.attribute]
                    if isinstance(p_val, Variable) and p_val.name in ('_', 'default'):
                        is_wildcard = True
                    parsed_patterns.append(p_val)

            case_body: List[Statement] = []
            if inline_body_str:
                for s_part in split_top_level(inline_body_str, ';'):
                    s_part = s_part.strip()
                    if not s_part or s_part in ('pass', '...'):
                        continue
                    st = self.parse_single_statement(s_part)
                    if st is not None:
                        case_body.append(st)
                    while self._pending_extra_stmts:
                        case_body.append(self._pending_extra_stmts.pop(0)[0])
                i += 1
            else:
                i += 1
                while i < len(lines):
                    sub_raw = lines[i].rstrip('\r\n')
                    sub_clean = strip_inline_comment(sub_raw).strip()
                    if not sub_clean:
                        i += 1
                        continue
                    sub_indent = self.block_parser._get_indent_level(lines[i])
                    if sub_indent <= cur_indent:
                        break
                    sub_stmt, sub_consumed = self.parse_statement_with_block(lines, i)
                    if sub_stmt is not None:
                        if isinstance(sub_stmt, list):
                            case_body.extend(sub_stmt)
                        else:
                            case_body.append(sub_stmt)
                        i += sub_consumed
                    else:
                        i += sub_consumed if sub_consumed > 0 else 1

            cases.append(MatchCase(patterns=parsed_patterns, body=case_body, guard=guard_cond, is_wildcard=is_wildcard))

        if not cases:
            raise SyntaxError(f"Пустой блок match в строке {start_idx + 1}")

        return MatchStatement(subject=subject, cases=cases), i - start_idx

    @staticmethod
    def _extract_parentheses(line: str, start_pos: int) -> tuple[str, int]:
        return extract_parentheses(line, start_pos)
