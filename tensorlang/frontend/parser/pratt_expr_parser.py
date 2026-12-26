# tensorlang/frontend/parser/pratt_expr_parser.py
import re
from typing import Any, Dict, List, Optional, Tuple, Union
from tensorlang.ast import (
    Expression, Variable, ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral, ArrayAccess, StringConcat,
    FunctionCall, MethodCallExpr, FloatLiteral, ModuleAttribute, FString, AttributeAccess, ObjectInstantiation,
    BooleanLiteral, ComplexLiteral, LambdaExpr, Condition, LogicalCondition, StarredArg, DoubleStarredArg,
    SliceExpr, CompClause, ListComp, DictComp, TernaryExpr, KeywordArgument
)
from tensorlang.runtime import registry, MODULE_CONSTANTS
from .lexer import strip_outer_parens, split_top_level, split_top_level_keywords, find_top_level_operator, find_top_level_operators, extract_parentheses

_IDENT_RE, _DOTTED_IDENT_RE = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_]*$'), re.compile(r'^[a-zA-Z_][a-zA-Z0-9_\.]*$')
_FLOAT_RE, _DEC_RE = re.compile(r'^[+-]?(?:(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+)$'), re.compile(r'^[+-]?\d+(?:px)?$')
_PURE_COMPLEX_RE = re.compile(r'^\(?\s*([+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)))[jJ]\s*\)?$')
_FULL_COMPLEX_RE = re.compile(r'^\(?\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([+-])\s*(\d+(?:\.\d*)?|\.\d+)[jJ]\s*\)?$')
_INT_BASE_PATTERNS = ((re.compile(r'^([+-]?)0[bB]([01]+)$'), 2), (re.compile(r'^([+-]?)0[oO]([0-7]+)$'), 8), (re.compile(r'^([+-]?)0[xX]([0-9a-fA-F]+)$'), 16))
BINARY_PRECEDENCE_TABLE: List[Tuple[List[str], bool]] = [(['|'], False), (['^'], False), (['&'], False), (['<<', '>>'], False), (['+', '-'], False), (['*', '//', '/', '%'], False), (['**'], True)]
UNARY_PREFIX_TABLE = {'~': lambda inner: Expression(-1, '^', inner), '-': lambda inner: Expression(0, '-', inner), '+': lambda inner: inner}
SYMBOLIC_CMP_OPS = ('==', '!=', '<=', '>=', '<', '>')
KEYWORD_CMP_PATTERNS = ((re.compile(r'^not\s+in\b'), 'not in'), (re.compile(r'^is\s+not\b'), 'is not'), (re.compile(r'^in\b'), 'in'), (re.compile(r'^is\b'), 'is'))
CMP_OP_NORMALIZE, INVERT_CMP_OPS = {'is': '==', 'is not': '!='}, {'==': '!=', '!=': '==', '<': '>=', '<=': '>', '>': '<=', '>=': '<', 'in': 'not in', 'not in': 'in'}
_FORBIDDEN_POSTFIX_BASE = frozenset({'not', 'and', 'or', 'in', 'is', 'if', 'else', 'for', 'while', 'return', 'del', 'raise', 'lambda'})
_ARITH_BITWISE_OPS = ('+', '-', '**', '*', '//', '/', '%', '<<', '>>', '&', '|', '^', '~')
_STR_METHODS = frozenset({'upper', 'lower', 'title', 'capitalize', 'swapcase', 'trim', 'strip', 'lstrip', 'rstrip', 'ljust', 'rjust', 'center', 'zfill', 'replace', 'join', 'format'})
_METHOD_RETURN_TYPES: Dict[str, str] = {
    **{m: 'string' for m in _STR_METHODS}, 'partition': 'tuple:string', 'rpartition': 'tuple:string', 'split': 'array:string', 'rsplit': 'array:string', 'splitlines': 'array:string',
    **{m: 'bool' for m in ('startswith', 'endswith', 'isalpha', 'islower', 'isupper', 'isdigit', 'isnumeric', 'isalnum', 'isspace')},
    **{m: 'number' for m in ('find', 'rfind', 'index', 'rindex', 'count')},
}
_FLUENT_METHODS = frozenset({'padding', 'padding_vh', 'padding_trbl', 'margin', 'margin_vh', 'margin_trbl', 'size', 'width', 'height', 'pos', 'bg', 'fg', 'border', 'align', 'cls', 'id', 'grow', 'span', 'bounds', 'gap', 'justify', 'align_items'})
_STR_BUILTIN_FUNCS = frozenset({'__format_bin__', '__format_spec__', '__format_hex_addr__', 'hex', 'str', 'chr'})
_STATIC_NODE_TYPES = {FloatLiteral: 'float', ComplexLiteral: 'complex', LambdaExpr: 'function', int: 'number'}

def parse_concatenated_strings(s: str) -> Optional[str]:
    s, pos, pieces = strip_outer_parens(s.strip()), 0, []
    n = len(s)
    while pos < n:
        while pos < n and s[pos].isspace(): pos += 1
        if pos >= n: break
        is_raw = s[pos] in 'rR' and pos + 1 < n and s[pos + 1] in ('"', "'")
        pos += 1 if is_raw else 0
        if pos >= n or s[pos] not in ('"', "'"): return None
        quote = s[pos:pos + 3] if s[pos:pos + 3] in ('"""', "'''") else s[pos]
        q_len, pos, start = len(quote), pos + len(quote), pos + len(quote)
        while pos < n and s[pos:pos + q_len] != quote: pos += 2 if s[pos] == '\\' else 1
        if pos >= n or s[pos:pos + q_len] != quote: return None
        pieces.append(s[start:pos].replace('\\', '\\\\') if is_raw else s[start:pos]); pos += q_len
    return "".join(pieces) if pieces else None

parse_string_literal = parse_concatenated_strings

def parse_complex(s: str) -> Optional[ComplexLiteral]:
    if m := _PURE_COMPLEX_RE.match(s := s.strip()): return ComplexLiteral(real=0.0, imag=float(m.group(1)))
    return ComplexLiteral(real=float(m.group(1)), imag=(-1.0 if m.group(2) == '-' else 1.0) * float(m.group(3))) if (m := _FULL_COMPLEX_RE.match(s)) else None

class _FallbackParent:
    def __init__(self):
        self.line_num, self.variable_types, self.imported_modules = 0, {}, set()
        self.user_functions, self.classes, self.global_attributes_map = {}, {}, {}
    def register_attribute(self, attr_name: str) -> int:
        if attr_name not in self.global_attributes_map: self.global_attributes_map[attr_name] = 2 + len(self.global_attributes_map) * 4
        return self.global_attributes_map[attr_name]

class PrattExpressionParser:
    def __init__(self, parent_parser=None):
        self.parent = parent_parser if parent_parser is not None else _FallbackParent()
    def contains_operator(self, s: str) -> bool: return any(op in s for op in _ARITH_BITWISE_OPS)
    @staticmethod
    def _first(s: str, fns):
        for fn in fns:
            if (res := fn(s)) is not None: return res
        return None
    @staticmethod
    def _top_level_mask(s: str) -> Tuple[List[bool], bool]:
        depth, in_q, esc, top = 0, None, False, [False] * len(s)
        for idx, ch in enumerate(s):
            if esc: esc = False
            elif ch == '\\' and in_q is not None: esc = True
            elif in_q is not None: in_q = None if ch == in_q else in_q
            elif ch in ('"', "'"): in_q = ch
            elif ch in '([{':
                if depth == 0: top[idx] = True
                depth += 1
            elif ch in ')]}':
                depth -= 1
                if depth < 0: return top, False
            elif depth == 0: top[idx] = True
        return top, (depth == 0 and in_q is None)
    @staticmethod
    def _rfind_top_level_char(s: str, target_chars: str) -> int:
        top, ok = PrattExpressionParser._top_level_mask(s)
        return max((i for i, ch in enumerate(s) if top[i] and ch in target_chars), default=-1) if ok else -1
    @staticmethod
    def _is_enclosed_by_matching_brackets(s: str, open_ch: str, close_ch: str) -> bool:
        return len(s := s.strip()) >= 2 and s[0] == open_ch and s[-1] == close_ch and PrattExpressionParser._rfind_top_level_char(s, '([{') == 0
    @staticmethod
    def _is_valid_postfix_base(base_str: str) -> bool:
        if not (base_str := base_str.strip()) or base_str in _FORBIDDEN_POSTFIX_BASE: return False
        top, ok = PrattExpressionParser._top_level_mask(s := re.sub(r'\s+(?=[(\[{])', '', base_str))
        if not ok: return False
        collapsed = "".join(ch if (top[i] and ch not in '([{') else 'a' for i, ch in enumerate(s))
        return all(bool(_IDENT_RE.match(p.strip())) for p in collapsed.split('.'))
    @staticmethod
    def _find_top_level_keywords(s: str, kw_list: List[str]) -> List[Tuple[int, str]]:
        top, _ = PrattExpressionParser._top_level_mask(s)
        n, i, matches, sorted_kws = len(s), 0, [], sorted(kw_list, key=len, reverse=True)
        while i < n:
            if top[i]:
                for kw in sorted_kws:
                    if s.startswith(kw, i):
                        prev_ok = i == 0 or not (s[i - 1].isalnum() or s[i - 1] in ('_', '.'))
                        nxt = i + len(kw)
                        if prev_ok and (nxt == n or not (s[nxt].isalnum() or s[nxt] == '_')) and not (kw == 'in' and re.search(r'\bnot\s+$', s[:i])):
                            matches.append((i, kw)); i += len(kw) - 1; break
            i += 1
        return matches
    @staticmethod
    def _split_top_level_comparisons(s: str) -> Optional[Tuple[List[str], List[str]]]:
        if PrattExpressionParser._find_top_level_keywords(s, ['for', 'if', 'else']): return None
        top, _ = PrattExpressionParser._top_level_mask(s)
        n, i, last_pos, operands, ops = len(s), 1, 0, [], []
        while i < n:
            if top[i]:
                matched_op, op_len, ch = None, 0, s[i]
                if i + 1 < n and top[i + 1] and s[i:i + 2] in ('==', '!=', '<=', '>='): matched_op, op_len = s[i:i + 2], 2
                elif ch in ('<', '>') and s[i - 1] not in '<>=!' and (i + 1 == n or s[i + 1] not in '<>='): matched_op, op_len = ch, 1
                elif not (s[i - 1].isalnum() or s[i - 1] in ('_', '.')):
                    for pat, canon_op in KEYWORD_CMP_PATTERNS:
                        if m := pat.match(s[i:]): matched_op, op_len = canon_op, m.end(); break
                if matched_op is not None:
                    operands.append(s[last_pos:i].strip()); ops.append(matched_op); i += op_len; last_pos = i; continue
            i += 1
        if not ops: return None
        operands.append(s[last_pos:].strip())
        return (operands, ops) if all(operands) else None
    def parse_unpack_targets(self, target_str: str) -> Optional[List[Union[str, StarredArg]]]:
        if not (t_str := target_str.strip()): return None
        if self._is_enclosed_by_matching_brackets(t_str, '(', ')') or self._is_enclosed_by_matching_brackets(t_str, '[', ']'): t_str = t_str[1:-1].strip()
        if not (parts := [p.strip() for p in split_top_level(t_str, ',') if p.strip()]): return None
        targets: List[Union[str, StarredArg]] = []
        for p in parts:
            is_star = p.startswith('*') and not p.startswith('**')
            if not _IDENT_RE.match(v_name := (p[1:].strip() if is_star else p)): return None
            targets.append(StarredArg(value=v_name) if is_star else v_name)
        return targets
    def _has_top_level_cond_syntax(self, s: str) -> bool:
        if not (s := strip_outer_parens(s.strip())) or self._find_top_level_keywords(s, ['for', 'if', 'else']): return False
        if s.startswith('not ') or (s.startswith('!') and not s.startswith('!=')): return True
        return split_top_level_keywords(s, ['or', '||', 'and', '&&']) is not None or self._split_top_level_comparisons(s) is not None
    @staticmethod
    def _is_literal_val(val) -> bool: return isinstance(val, (int, str, BooleanLiteral, FloatLiteral))
    @staticmethod
    def _literal_truthy(val) -> bool:
        return bool(val.value) if isinstance(val, BooleanLiteral) else (val.to_float() != 0.0 if isinstance(val, FloatLiteral) else (len(val) > 0 if isinstance(val, str) else bool(val)))
    def try_parse_condition_expr(self, expr_str: str):
        if not (s := strip_outer_parens(expr_str.strip())): return None
        for kws, is_or in ((['or', '||'], True), (['and', '&&'], False)):
            if res := split_top_level_keywords(s, kws):
                left_str, _, right_str = res
                left_simple = self.parse_simple_value(strip_outer_parens(left_str.strip()))
                if self._is_literal_val(left_simple) and not self._has_top_level_cond_syntax(left_str):
                    if self._literal_truthy(left_simple) == is_or: return left_simple
                    return right_cond if (right_cond := self.try_parse_condition_expr(right_str)) is not None else self._parse_operand(right_str.strip())
        if not self._has_top_level_cond_syntax(s): return None
        try: return self.parse_condition(s)
        except SyntaxError: return None
    def _build_comparison_chain(self, operands: List[str], ops: List[str]) -> Optional[Union[Condition, LogicalCondition]]:
        vals = [self._parse_comparison_operand(op_s) for op_s in operands]
        if any(v is None for v in vals): return None
        conds = [Condition(left=vals[i], operator=CMP_OP_NORMALIZE.get(ops[i], ops[i]), right=vals[i + 1]) for i in range(len(ops))]
        result: Union[Condition, LogicalCondition] = conds[0]
        for c in conds[1:]: result = LogicalCondition(left=result, operator='and', right=c)
        return result
    def _parse_comparison_operand(self, s: str):
        if (simple := self.parse_simple_value(s := strip_outer_parens(s.strip()))) is not None: return simple
        return expr if ((expr := self.parse_expression(s)) is not None and not isinstance(expr, (Condition, LogicalCondition))) else None
    def _negate_condition(self, cond: Union[Condition, LogicalCondition]) -> Union[Condition, LogicalCondition]:
        if isinstance(cond, LogicalCondition): return LogicalCondition(self._negate_condition(cond.left), 'or' if cond.operator == 'and' else 'and', self._negate_condition(cond.right))
        if isinstance(cond, Condition) and cond.operator in INVERT_CMP_OPS: cond.operator = INVERT_CMP_OPS[cond.operator]
        return cond
    def parse_condition(self, condition_str: str) -> Union[Condition, LogicalCondition]:
        condition_str = strip_outer_parens(condition_str.strip())
        for kws, canon_op in ((['or', '||'], 'or'), (['and', '&&'], 'and')):
            if res := split_top_level_keywords(condition_str, kws): return LogicalCondition(left=self.parse_condition(res[0]), operator=canon_op, right=self.parse_condition(res[2]))
        norm_cond = re.sub(r'\bnot\s+in\b', 'not in', condition_str)
        if (condition_str.startswith('not ') or (condition_str.startswith('!') and not condition_str.startswith('!='))) and split_top_level_keywords(norm_cond, ['not in']) is None:
            inner_str = strip_outer_parens(condition_str[4:].strip() if condition_str.startswith('not ') else condition_str[1:].strip())
            if (cmp_split := self._split_top_level_comparisons(inner_str)) and len(cmp_split[1]) == 1:
                if isinstance(cond := self._build_comparison_chain(*cmp_split), Condition) and cond.operator in INVERT_CMP_OPS:
                    if cmp_split[1][0] in SYMBOLIC_CMP_OPS: cond.raw_not_op = cond.operator
                    cond.operator = INVERT_CMP_OPS[cond.operator]; return cond
            if self._has_top_level_cond_syntax(inner_str): return self._negate_condition(self.parse_condition(inner_str))
            if (simple := self._parse_comparison_operand(inner_str)) is not None: return Condition(1 if simple.value else 0, '==', 0) if isinstance(simple, BooleanLiteral) else Condition(simple, '==', 0)
        if (cmp_split := self._split_top_level_comparisons(condition_str)) and (chain := self._build_comparison_chain(*cmp_split)) is not None: return chain
        if (simple := self._parse_comparison_operand(condition_str)) is not None: return Condition(1 if simple.value else 0, '!=', 0) if isinstance(simple, BooleanLiteral) else Condition(simple, '!=', 0)
        raise SyntaxError(f"Неподдерживаемое условие: {condition_str}")
    def _parse_condition_or_expr(self, s: str):
        if not (s := s.strip()): return None
        cond = self.try_parse_condition_expr(s) or (self.parent.condition_parser.try_parse_condition_expr(s) if getattr(self.parent, 'condition_parser', None) else None)
        return cond if cond is not None else self._parse_full_expr(s)
    def _parse_full_expr(self, s: str):
        if not (s := s.strip()): return None
        res = self.parent.statement_parser._parse_right_side(s) if getattr(self.parent, 'statement_parser', None) else None
        return res if res is not None else self._parse_operand(s)
    def _parse_comp_clauses(self, clauses_str: str) -> Optional[List[CompClause]]:
        if not (for_tokens := self._find_top_level_keywords(clauses_str := clauses_str.strip(), ['for'])) or for_tokens[0][0] != 0: return None
        clauses: List[CompClause] = []
        for idx, (f_pos, _) in enumerate(for_tokens):
            segment = clauses_str[f_pos + 3:(for_tokens[idx + 1][0] if idx + 1 < len(for_tokens) else len(clauses_str))].strip()
            if not (in_tokens := self._find_top_level_keywords(segment, ['in'])): return None
            target_str, after_in = segment[:in_tokens[0][0]].strip(), segment[in_tokens[0][0] + 2:].strip()
            if not (parsed_targets := (self.parse_unpack_targets(target_str) if (target_str and after_in) else None)): return None
            target = parsed_targets[0] if (len(parsed_targets) == 1 and isinstance(parsed_targets[0], str)) else parsed_targets
            unpaired_ifs: List[int] = []
            for pos, kw in self._find_top_level_keywords(after_in, ['if', 'else']):
                if kw == 'if': unpaired_ifs.append(pos)
                elif unpaired_ifs: unpaired_ifs.pop()
            iterable_str = after_in[:unpaired_ifs[0]].strip() if unpaired_ifs else after_in.strip()
            cond_strs = [after_in[unpaired_ifs[j] + 2:(unpaired_ifs[j + 1] if j + 1 < len(unpaired_ifs) else len(after_in))].strip() for j in range(len(unpaired_ifs))]
            if not iterable_str or any(not c for c in cond_strs): return None
            iterable, conditions = self._parse_full_expr(iterable_str), [self._parse_condition_or_expr(c_s) for c_s in cond_strs]
            if iterable is None or any(c is None for c in conditions): return None
            clauses.append(CompClause(target=target, iterable=iterable, conditions=conditions))
        return clauses
    def _try_parse_comprehension(self, inner: str, comp_type: str = 'list') -> Optional[Union[ListComp, DictComp]]:
        if not (for_tokens := self._find_top_level_keywords(inner := inner.strip(), ['for'])) or for_tokens[0][0] == 0: return None
        head_str, clauses_str = inner[:for_tokens[0][0]].strip(), inner[for_tokens[0][0]:].strip()
        if not (clauses := (self._parse_comp_clauses(clauses_str) if head_str else None)): return None
        if comp_type == 'dict_or_set':
            if len(colon_parts := split_top_level(head_str, ':', max_splits=1)) == 2 and not head_str.startswith('lambda'):
                k_expr, v_expr = self._parse_full_expr(colon_parts[0].strip()), self._parse_full_expr(colon_parts[1].strip())
                return DictComp(key=k_expr, value=v_expr, clauses=clauses) if (k_expr is not None and v_expr is not None) else None
            comp_type = 'set'
        return ListComp(element=elem_expr, clauses=clauses, comp_type=comp_type) if (elem_expr := self._parse_full_expr(head_str)) is not None else None
    def parse_ternary(self, s: str) -> Optional[TernaryExpr]:
        if not (s := strip_outer_parens(s.strip())) or s.startswith('lambda') or self._find_top_level_keywords(s, ['for']): return None
        if len(tokens := self._find_top_level_keywords(s, ['if', 'else'])) < 2 or tokens[0][1] != 'if' or tokens[0][0] == 0: return None
        if_pos, depth_if, else_pos = tokens[0][0], 0, -1
        for pos, kw in tokens:
            depth_if += 1 if kw == 'if' else -1
            if depth_if == 0: else_pos = pos; break
        if else_pos == -1 or not all((t_s := s[:if_pos].strip(), c_s := s[if_pos + 2:else_pos].strip(), f_s := s[else_pos + 4:].strip())): return None
        t_e, c_e, f_e = self._parse_full_expr(t_s), self._parse_condition_or_expr(c_s), self._parse_full_expr(f_s)
        return TernaryExpr(true_expr=t_e, condition=c_e, false_expr=f_e) if (t_e is not None and c_e is not None and f_e is not None) else None
    def is_string_value(self, value) -> bool:
        return isinstance(value, (str, StringConcat, FString)) or (isinstance(value, Variable) and self.parent.variable_types.get(value.name) in ('string', 'str_ptr'))
    def _is_string_like(self, val) -> bool:
        if val is None or self.is_string_value(val): return val is not None
        if isinstance(val, ArrayAccess): return getattr(val, '_is_str_literal_base', False) or (isinstance(val.array, str) and self.parent.variable_types.get(val.array) in ('array:string', 'tuple:string', 'dict:string', 'string', 'str_ptr'))
        if isinstance(val, (SliceExpr, Expression, FunctionCall)): return self.infer_type(val) in ('string', 'str_ptr')
        return isinstance(val, MethodCallExpr) and (val.method_name in _STR_METHODS or val.method_name == 'split')
    def parse_string_concat(self, expr_str: str) -> Optional[StringConcat]:
        expr_str = strip_outer_parens(expr_str.strip())
        if any(find_top_level_operator(expr_str, op) is not None for op in ('|', '^', '&', '>>', '<<', '-')) or not (split_res := find_top_level_operator(expr_str, '+')): return None
        left_val, right_val = self._parse_operand(split_res[0]), self._parse_operand(split_res[1])
        return StringConcat(left_val, right_val) if (left_val is not None and right_val is not None and (self._is_string_like(left_val) or self._is_string_like(right_val))) else None
    def _strip_outer_parentheses(self, s: str) -> str: return strip_outer_parens(s)
    def parse_lambda(self, s: str) -> Optional[LambdaExpr]:
        if not ((s := strip_outer_parens(s.strip())).startswith('lambda:') or s.startswith('lambda ')) or len(parts := split_top_level(s[6:].strip(), ':', max_splits=1)) != 2: return None
        params_str, body_str, params, defaults = parts[0].strip(), parts[1].strip(), [], {}
        for p in (rp.strip() for rp in split_top_level(params_str, ',') if params_str and rp.strip()):
            if '=' in p:
                k, v = split_top_level(p, '=', max_splits=1)
                params.append(k.strip()); defaults[k.strip()] = self._parse_full_expr(v.strip())
            else: params.append(p)
        return LambdaExpr(params=params, body=body, defaults=defaults) if (body := self._parse_full_expr(body_str)) is not None else None
    def _parse_fstring_content(self, text: str) -> FString:
        if getattr(self.parent, 'statement_parser', None) is not None: return self.parent.statement_parser._parse_fstring_content(text)
        parts, buf, i, n = [], [], 0, len(text)
        while i < n:
            if text[i:i + 2] in ('{{', '}}'): buf.append(text[i]); i += 2
            elif text[i] == '{':
                if buf: parts.append("".join(buf)); buf = []
                j, depth, in_q = i + 1, 1, None
                while j < n and depth > 0:
                    c = text[j]
                    if in_q:
                        j += 1 if c == '\\' else 0
                        if c == in_q and text[j] == in_q: in_q = None
                    elif c in ('"', "'"): in_q = c
                    elif c in '{}':
                        depth += 1 if c == '{' else -1
                        if depth == 0: break
                    j += 1
                if depth != 0: raise SyntaxError(f"Unclosed '{{' in f-string: {text}")
                expr, fmt_spec = text[i + 1:j].strip(), None
                if ':' in expr and not expr.startswith('lambda') and len(cp := split_top_level(expr, ':', max_splits=1)) == 2: expr, fmt_spec = cp[0].strip(), cp[1].strip()
                if (parsed := self._parse_full_expr(expr)) is None: raise SyntaxError(f"Invalid expression in f-string: {expr}")
                parts.append(FunctionCall(None, '__format_bin__', [parsed]) if fmt_spec in ('0b', 'b') else (FunctionCall(None, '__format_spec__', [parsed, fmt_spec]) if fmt_spec else parsed)); i = j + 1
            else: buf.append(text[i]); i += 1
        if buf: parts.append("".join(buf))
        return FString(parts)
    def parse_fstring_literal(self, s: str) -> Optional[FString]:
        if len(s := strip_outer_parens(s.strip())) < 3: return None
        pos, n, segments, has_f = 0, len(s), [], False
        while pos < n:
            while pos < n and s[pos].isspace(): pos += 1
            if pos >= n: break
            is_f = is_raw = False
            while pos < n and s[pos] in 'fFrR': is_f, is_raw, pos = is_f or s[pos] in 'fF', is_raw or s[pos] in 'rR', pos + 1
            if pos >= n or s[pos] not in ('"', "'"): return None
            quote, pos, start, brace_depth, inner_q, closed = s[pos], pos + 1, pos + 1, 0, None, False
            while pos < n:
                ch = s[pos]
                if is_f and brace_depth > 0:
                    if inner_q is not None: pos += 2 if ch == '\\' else 1; inner_q = None if ch == inner_q else inner_q; continue
                    inner_q = ch if ch in ('"', "'") else inner_q
                    brace_depth += (1 if ch == '{' else -1) if ch in '{}' else 0; pos += 1
                elif (ch == '\\' and not is_raw) or (is_f and s[pos:pos + 2] in ('{{', '}}')): pos += 2
                elif is_f and ch == '{': brace_depth, pos = 1, pos + 1
                elif ch == quote: closed = True; break
                else: pos += 1
            if not closed or brace_depth != 0 or inner_q is not None: return None
            content, pos = s[start:pos], pos + 1
            segments.append((is_f, content.replace('\\', '\\\\') if (is_raw and not is_f) else content)); has_f = has_f or is_f
        if not segments or not has_f: return None
        combined = []
        for is_f, content in segments: combined.extend(self._parse_fstring_content(content).parts if is_f else ([content] if content else []))
        return FString(combined)
    def _parse_operand(self, s: str):
        return self._first(s.strip(), (self.parse_lambda, self.parse_fstring_literal, self.parse_simple_value, self.parse_expression))
    def parse(self, expr_str: str): return self._parse_operand(expr_str)
    def parse_expression(self, expr_str: str):
        if not (raw_s := expr_str.strip()): return None
        if raw_s.startswith('(') and raw_s.endswith(')') and self._is_enclosed_by_matching_brackets(raw_s, '(', ')') and (tup_comp := self.parse_tuple_literal(raw_s)) is not None: return tup_comp
        expr_str = strip_outer_parens(raw_s)
        if (node := self._first(expr_str, (self.parse_lambda, lambda s: self._try_parse_comprehension(s, comp_type='tuple'), self.parse_ternary))) is not None: return node
        if self._has_top_level_cond_syntax(expr_str) and (cond_node := self.try_parse_condition_expr(expr_str)) is not None: return cond_node
        if (simple := self.parse_simple_value(expr_str)) is not None: return simple
        for ops, right_assoc in BINARY_PRECEDENCE_TABLE:
            if (res := find_top_level_operators(expr_str, ops, right_associative=right_assoc)) is not None:
                left_expr, right_expr = self._parse_operand(res[0]), self._parse_operand(res[2])
                if left_expr is not None and right_expr is not None: return Expression(left_expr, res[1], right_expr)
        if expr_str and expr_str[0] in UNARY_PREFIX_TABLE and (inner := self._parse_operand(expr_str[1:].strip())) is not None:
            return UNARY_PREFIX_TABLE[expr_str[0]](inner)
        return None
    def _parse_with_operator(self, expr_str: str, op: str) -> Optional[Expression]:
        if not (split_res := find_top_level_operator(expr_str, op)): return None
        left_expr, right_expr = self._parse_operand(split_res[0]), self._parse_operand(split_res[1])
        return Expression(left_expr, op, right_expr) if (left_expr is not None and right_expr is not None) else None
    def parse_simple_value(self, s: str):
        if (raw_s := s.strip()).startswith('(') and raw_s.endswith(')') and (tup_lit := self.parse_tuple_literal(raw_s)) is not None: return tup_lit
        if not (s := strip_outer_parens(raw_s)) or self._find_top_level_keywords(s, ['for', 'if', 'else']): return None
        if (val := self._first(s, (self.parse_array_literal, self.parse_tuple_literal, self.parse_dict_literal, self.parse_fstring_literal, parse_complex))) is not None: return val
        if _FLOAT_RE.match(s):
            try: return FloatLiteral.from_float(float(s))
            except ValueError: pass
        for pat, base in _INT_BASE_PATTERNS:
            if m := pat.match(s): return (-1 if m.group(1) == '-' else 1) * int(m.group(2), base)
        if _DEC_RE.match(s): return int(s[:-2]) if s.endswith('px') else int(s)
        if (val := self._first(s, (parse_string_literal, self.parse_array_access))) is not None: return val
        if s in ('True', 'true', 'False', 'false'): return BooleanLiteral(s in ('True', 'true'))
        if _IDENT_RE.match(s): return Variable(s)
        if (mod_m := re.match(r'^([a-zA-Z_][a-zA-Z0-9_]*)\.([a-zA-Z_][a-zA-Z0-9_]*)$', s)):
            cls_map, obj_n, attr_n = getattr(self.parent, 'classes', {}), mod_m.group(1), mod_m.group(2)
            if obj_n in cls_map and (attr_n in cls_map[obj_n].get('struct_offsets', {}) or (attr_n == 'SEG' and cls_map[obj_n].get('struct_seg') is not None)):
                return cls_map[obj_n]['struct_seg'] if attr_n == 'SEG' else cls_map[obj_n]['struct_offsets'][attr_n]
            if obj_n in (ptr_map := getattr(self.parent, '_struct_ptr_vars', {})) and (st_n := ptr_map[obj_n][0]) in cls_map and attr_n in cls_map[st_n].get('struct_offsets', {}):
                foff, fsz = cls_map[st_n]['struct_offsets'][attr_n], cls_map[st_n].get('struct_sizes', {}).get(attr_n, 2)
                if attr_n == 'SIZE': return foff
                fn = 'read8' if fsz == 1 else ('read32' if fsz == 4 and registry.is_registered('mem', 'read32') else 'read16')
                return FunctionCall('mem', fn, [ptr_map[obj_n][1], Expression(Variable(obj_n), '+', foff) if foff > 0 else Variable(obj_n)])
            if obj_n in self.parent.imported_modules or obj_n in MODULE_CONSTANTS:
                return ModuleAttribute(obj_n, attr_n)
        return self.parse_attribute_access(s) or self._parse_function_call(s) or self.parse_method_call(s)
    def _parse_args_list(self, args_str: str) -> list:
        if getattr(self.parent, 'statement_parser', None) is not None: return self.parent.statement_parser._parse_args_list(args_str)
        if not args_str.strip(): return []
        parts, merged, i = split_top_level(args_str, ','), [], 0
        while i < len(parts):
            curr = parts[i]
            while re.match(r'^\s*lambda\b', curr) and ':' not in curr and i + 1 < len(parts): i += 1; curr += ',' + parts[i]
            merged.append(curr); i += 1
        args = []
        for arg_s in (r.strip() for r in merged if r.strip()):
            if arg_s.startswith('*'):
                is_dstar = arg_s.startswith('**')
                if (val := self._parse_full_expr(arg_s[2 if is_dstar else 1:].strip())) is None: raise SyntaxError(f"Неверный аргумент распаковки: {arg_s}")
                args.append(DoubleStarredArg(value=val) if is_dstar else StarredArg(value=val))
            else:
                kw_m = re.match(r'^([a-zA-Z_]\w*)\s*=\s*([^=].*)$', arg_s)
                if (val := self._parse_full_expr(kw_m.group(2).strip() if kw_m else arg_s)) is None: raise SyntaxError(f"Неверный аргумент: {arg_s}")
                args.append(KeywordArgument(name=kw_m.group(1), value=val) if kw_m else val)
        return args
    def _parse_function_call(self, s: str):
        if getattr(self.parent, 'statement_parser', None) is not None: return self.parent.statement_parser._parse_function_call(s)
        m = None if (s := s.strip()).startswith('super') else re.match(r'^((([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*)\.)?([a-zA-Z_]\w*))\s*\((.*)\)$', s)
        if not m or (s.find('(') != -1 and extract_parentheses(s, s.find('('))[1] != len(s) - 1): return self.parse_method_call(s)
        module, func, args_str = m.group(3), m.group(4), m.group(5).strip()
        if registry.is_registered(module, func):
            if module is not None and module not in self.parent.imported_modules: raise NameError(f"Модуль '{module}' не импортирован!")
            return FunctionCall(module=module, function=func, args=self._parse_args_list(args_str))
        if module is not None and module in self.parent.imported_modules: return FunctionCall(module=module, function=func, args=self._parse_args_list(args_str))
        if module is None:
            args = self._parse_args_list(args_str)
            if func in self.parent.classes and self.parent.classes[func].get('is_mem_struct') and len(args) in (1, 2): return args[-1]
            return ObjectInstantiation(class_name=func, args=args) if func in self.parent.classes else FunctionCall(module=None, function=func, args=args)
        return self.parse_method_call(s)
    def parse_attribute_access(self, s: str) -> Optional[AttributeAccess]:
        if '.' not in (s := s.strip()) or s.startswith(('0x', '0X', '0b', '0B', '0o', '0O')) or _FLOAT_RE.match(s) or self.contains_operator(s): return None
        if not any(ch in s for ch in '()[]"\''):
            if len(parts := [p.strip() for p in s.split('.')]) < 2 or not all(_IDENT_RE.match(p) for p in parts): return None
            curr: Any = Variable(parts[0])
            for attr in parts[1:]: self.parent.register_attribute(attr); curr = AttributeAccess(object=curr, attribute=attr)
            return curr
        if (last_dot := self._rfind_top_level_char(s, '.')) <= 0: return None
        base_str, attr = s[:last_dot].strip(), s[last_dot + 1:].strip()
        if not _IDENT_RE.match(attr) or not self._is_valid_postfix_base(base_str) or (base_node := self._parse_full_expr(base_str)) is None: return None
        self.parent.register_attribute(attr); return AttributeAccess(object=base_node, attribute=attr)
    def _parse_collection_elements(self, inner: str) -> list:
        if not inner: return []
        elements = []
        for part in (r.strip() for r in split_top_level(inner, ',') if r.strip()):
            is_star = part.startswith('*') and not part.startswith('**')
            if (val := self._parse_full_expr(part[1:].strip() if is_star else part)) is None: raise SyntaxError(f"Неверный элемент коллекции: {part}")
            elements.append(StarredArg(value=val) if is_star else val)
        return elements
    def parse_array_literal(self, s: str):
        if (mult_m := re.match(r'^(\[.*\])\s*\*\s*(\d+)$', s := s.strip())) and self._is_enclosed_by_matching_brackets(mult_m.group(1).strip(), '[', ']'):
            if not (inner := mult_m.group(1).strip()[1:-1].strip()): return ArrayLiteral(elements=[])
            if not self._find_top_level_keywords(inner, ['for']): return ArrayLiteral(self._parse_collection_elements(inner) * int(mult_m.group(2)))
        if s.startswith('[') and s.endswith(']') and self._is_enclosed_by_matching_brackets(s, '[', ']'):
            return ArrayLiteral(elements=[]) if not (inner := s[1:-1].strip()) else (self._try_parse_comprehension(inner, comp_type='list') or ArrayLiteral(self._parse_collection_elements(inner)))
        return None
    def parse_tuple_literal(self, s: str):
        if (s := s.strip()).startswith('(') and s.endswith(')') and self._is_enclosed_by_matching_brackets(s, '(', ')'):
            if s == '()': return TupleLiteral(elements=[])
            if (comp := self._try_parse_comprehension(inner := s[1:-1].strip(), comp_type='tuple')) is not None: return comp
            return None if (len(split_top_level(inner, ',')) < 2 and not inner.endswith(',')) else TupleLiteral(self._parse_collection_elements(inner))
        return None
    def parse_dict_literal(self, s: str):
        if not ((s := s.strip()).startswith('{') and s.endswith('}') and self._is_enclosed_by_matching_brackets(s, '{', '}')): return None
        if not (inner := s[1:-1].strip()): return DictLiteral(keys=[], values=[])
        if (comp := self._try_parse_comprehension(inner, comp_type='dict_or_set')) is not None: return comp
        raw_items = [it.strip() for it in split_top_level(inner, ',') if it.strip()]
        if not any(it.startswith('**') or len(split_top_level(it, ':', max_splits=1)) == 2 for it in raw_items): return SetLiteral(elements=self._parse_collection_elements(inner))
        keys, values = [], []
        for item in raw_items:
            if item.startswith('**'):
                if (dstar := self._parse_full_expr(item[2:].strip())) is None: raise SyntaxError(f"Неверное выражение распаковки словаря: {item}")
                keys.append(None); values.append(DoubleStarredArg(value=dstar))
            else:
                parts = split_top_level(item, ':', max_splits=1)
                k, v = (self._parse_full_expr(parts[0].strip()), self._parse_full_expr(parts[1].strip())) if len(parts) == 2 else (None, None)
                if k is None or v is None: raise SyntaxError(f"Неверный элемент словаря: {item}")
                keys.append(k); values.append(v)
        return DictLiteral(keys=keys, values=values)
    def parse_array_access(self, s: str):
        if (last_open := (self._rfind_top_level_char(s := s.strip(), '[') if s.endswith(']') else -1)) <= 0: return None
        base_str, idx_str = s[:last_open].strip(), s[last_open + 1:-1].strip()
        if not self._is_valid_postfix_base(base_str): return None
        is_ident_base = bool(_DOTTED_IDENT_RE.match(base_str))
        if (base := (base_str if is_ident_base else self._parse_full_expr(base_str))) is None: return None
        if len(colon_parts := split_top_level(idx_str, ':', max_splits=2)) >= 2:
            start = self._parse_full_expr(colon_parts[0].strip()) if colon_parts[0].strip() else None
            stop = self._parse_full_expr(colon_parts[1].strip()) if colon_parts[1].strip() else None
            step = self._parse_full_expr(colon_parts[2].strip()) if (len(colon_parts) >= 3 and colon_parts[2].strip()) else None
            sl_node = SliceExpr(object=base, start=start, stop=stop, step=step)
            if not is_ident_base and isinstance(base, str): sl_node._is_str_literal_base = True
            return sl_node
        if not idx_str: return None
        if (idx := self._parse_full_expr(idx_str)) is None: raise SyntaxError(f"Неверный индекс массива: {idx_str}")
        acc_node = ArrayAccess(base, idx)
        if not is_ident_base and isinstance(base, str): acc_node._is_str_literal_base = True
        return acc_node
    def _infer_collection_type(self, elements: list, prefix: str) -> str:
        if not elements: return prefix
        has_float, has_bool = False, True
        for el in elements:
            if 'string' in (el_t := self.infer_type(el.value if isinstance(el, StarredArg) else el)) or el_t == 'str_ptr': return f'{prefix}:string'
            has_float, has_bool = has_float or ('float' in el_t), has_bool and ('bool' in el_t and 'float' not in el_t)
        return f'{prefix}:float' if has_float else (f'{prefix}:bool' if has_bool else f'{prefix}:number')
    def infer_type(self, node) -> str:
        if isinstance(node, (BooleanLiteral, Condition, LogicalCondition)) or (isinstance(node, bool) and not isinstance(node, int)): return 'bool'
        if type(node) in _STATIC_NODE_TYPES: return _STATIC_NODE_TYPES[type(node)]
        if isinstance(node, (str, FString, StringConcat)): return 'string'
        if isinstance(node, Variable): return self.parent.variable_types.get(node.name, 'function' if node.name in getattr(self.parent, 'user_functions', {}) else 'unknown')
        if isinstance(node, TernaryExpr): return t_type if (t_type := self.infer_type(node.true_expr)) != 'unknown' else self.infer_type(node.false_expr)
        if isinstance(node, Expression):
            lt, rt = self.infer_type(node.left), self.infer_type(node.right)
            if (node.operator in ('+', '*') and (lt in ('string', 'str_ptr') or rt in ('string', 'str_ptr'))) or (node.operator == '%' and lt in ('string', 'str_ptr')): return 'string'
            return 'complex' if 'complex' in (lt, rt) else ('float' if ('float' in (lt, rt) or (node.operator == '/' and isinstance(node.left, int) and isinstance(node.right, int))) else 'number')
        if isinstance(node, ArrayAccess):
            if getattr(node, '_is_str_literal_base', False): return 'string'
            arr_t = self.parent.variable_types.get(node.array, 'unknown') if isinstance(node.array, str) else self.infer_type(node.array)
            return 'string' if arr_t in ('array:string', 'tuple:string', 'dict:string', 'string', 'str_ptr') else ('number' if arr_t in ('array:number', 'tuple:number', 'dict:number') else 'unknown')
        if isinstance(node, SliceExpr):
            return 'string' if getattr(node, '_is_str_literal_base', False) else (self.parent.variable_types.get(node.object, 'unknown') if isinstance(node.object, str) else self.infer_type(node.object))
        if isinstance(node, (ArrayLiteral, TupleLiteral, SetLiteral)):
            return self._infer_collection_type(node.elements, 'array' if isinstance(node, ArrayLiteral) else ('tuple' if isinstance(node, TupleLiteral) else 'set'))
        if isinstance(node, DictLiteral): return self._infer_collection_type(node.values, 'dict')
        if isinstance(node, ListComp):
            el_t, prefix = self.infer_type(node.element), {'list': 'array', 'tuple': 'tuple', 'set': 'set'}.get(node.comp_type, 'array')
            return f'{prefix}:string' if el_t in ('string', 'str_ptr') else (f'{prefix}:float' if el_t == 'float' else f'{prefix}:number')
        if isinstance(node, DictComp): return 'dict:string' if self.infer_type(node.value) in ('string', 'str_ptr') else 'dict:number'
        if isinstance(node, MethodCallExpr):
            if node.method_name in _METHOD_RETURN_TYPES: return _METHOD_RETURN_TYPES[node.method_name]
            if node.method_name in _FLUENT_METHODS and (obj_t := self.infer_type(node.object)).startswith('object:'): return obj_t
            return 'unknown'
        if isinstance(node, ObjectInstantiation): return f"object:{node.class_name}"
        if isinstance(node, FunctionCall):
            if node.module is None:
                if node.function == 'abs' and node.args: return 'float' if self.infer_type(node.args[0]) in ('float', 'complex') else 'number'
                if node.function == 'round': return 'float' if len(node.args) >= 2 else 'number'
                if node.function in ('float', 'complex'): return node.function
                if node.function in _STR_BUILTIN_FUNCS: return 'string'
                if hasattr(self.parent, 'function_return_types') and node.function in self.parent.function_return_types: return self.parent.function_return_types[node.function]
            return registry.get_return_type(node.module, node.function)
        return 'unknown'
    def parse_method_call(self, s: str):
        if (last_open_paren := (self._rfind_top_level_char(s := s.strip(), '(') if s.endswith(')') else -1)) <= 0: return None
        prefix, args_str = s[:last_open_paren].strip(), s[last_open_paren + 1:-1].strip()
        if (last_dot := self._rfind_top_level_char(prefix, '.')) <= 0: return None
        obj_str, method = prefix[:last_dot].strip(), prefix[last_dot + 1:].strip()
        if not _IDENT_RE.match(method) or not self._is_valid_postfix_base(obj_str): return None
        cls_map = getattr(self.parent, 'classes', {})
        if obj_str in cls_map and cls_map[obj_str].get('struct_offsets'):
            st_offs, st_sizes, st_seg = cls_map[obj_str]['struct_offsets'], cls_map[obj_str].get('struct_sizes', {}), cls_map[obj_str].get('struct_seg')
            p_args, def_seg = (self._parse_args_list(args_str) if args_str else []), (st_seg if st_seg is not None else FunctionCall('cpu', 'ds', []))
            if method.startswith('get_') and (fname := method[4:]) in st_offs and len(p_args) in (1, 2):
                seg_e, base_e = (def_seg, p_args[0]) if len(p_args) == 1 else (p_args[0], p_args[1])
                foff, fsz = st_offs[fname], st_sizes.get(fname, 2)
                fn = 'read8' if fsz == 1 else ('read32' if fsz == 4 and registry.is_registered('mem', 'read32') else 'read16')
                return FunctionCall('mem', fn, [seg_e, (base_e + foff if isinstance(base_e, int) and not isinstance(base_e, bool) else Expression(base_e, '+', foff)) if foff > 0 else base_e])
            if method.startswith('set_') and (fname := method[4:]) in st_offs and len(p_args) in (2, 3):
                seg_e, base_e, val_e = (def_seg, p_args[0], p_args[1]) if len(p_args) == 2 else (p_args[0], p_args[1], p_args[2])
                foff, fsz = st_offs[fname], st_sizes.get(fname, 2)
                fn = 'write8' if fsz == 1 else ('write32' if fsz == 4 and registry.is_registered('mem', 'write32') else 'write16')
                return FunctionCall('mem', fn, [seg_e, (base_e + foff if isinstance(base_e, int) and not isinstance(base_e, bool) else Expression(base_e, '+', foff)) if foff > 0 else base_e, val_e])
        obj_node = Variable('__super__') if re.match(r'^super\s*\(\s*\)$', obj_str) else (Variable(obj_str) if _IDENT_RE.match(obj_str) else self._parse_full_expr(obj_str))
        return MethodCallExpr(object=obj_node, method_name=method, args=self._parse_args_list(args_str) if args_str else []) if obj_node is not None else None

ExpressionParser = PrattExpressionParser
__all__ = ['PrattExpressionParser', 'ExpressionParser', 'BINARY_PRECEDENCE_TABLE', 'UNARY_PREFIX_TABLE', 'parse_string_literal', 'parse_concatenated_strings', 'parse_complex']
