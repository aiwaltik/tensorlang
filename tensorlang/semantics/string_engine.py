"""
Modular String Engine for TensorLang (Chapter 7: Strings).

Provides:
1. AST Escape Codec (`unescape_ast_str`, `escape_to_ast_str`) compatible with
   `ExpressionParser.parse_concatenated_strings` and `DataGenerator.process_escapes`.
2. Compile-time string evaluation and constant propagation for:
   - Indexing (`s[i]`) and slicing (`s[a:b:c]`)
   - Concatenation (`+`), repetition (`*`), and comparisons (`==`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `not in`)
   - Built-ins (`len`, `ord`, `chr`, `str`, `min`, `max`, `__format_spec__`)
   - All 34 standard Python string methods (`upper`, `lower`, `title`, `capitalize`, `swapcase`,
     `strip`, `lstrip`, `rstrip`, `trim`, `ljust`, `rjust`, `center`, `zfill`,
     `startswith`, `endswith`, `isalpha`, `islower`, `isupper`, `isdigit`, `isnumeric`,
     `isalnum`, `isspace`, `find`, `rfind`, `index`, `rindex`, `count`, `replace`,
     `split`, `rsplit`, `splitlines`, `partition`, `rpartition`, `join`, `format`)
   - F-String format specifiers (`f"{val:spec}"`) and `%` string formatting (`"%s %d" % (...)`)
3. Dynamic lowering for runtime `str.format(...)` and `%` formatting into `FString` + `__format_spec__`.
"""

import copy
import re
import string as _py_string
from typing import Any, Dict, List, Optional, Tuple, Union

from ..ast import (
    ArrayAccess,
    ArrayLiteral,
    BooleanLiteral,
    Condition,
    Expression,
    FloatLiteral,
    FString,
    FunctionCall,
    KeywordArgument,
    MethodCallExpr,
    ModuleAttribute,
    RaiseStatement,
    SliceExpr,
    Statement,
    StringConcat,
    TupleLiteral,
    Variable,
)

_IDENT_RE = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_\.]*$')
_PERCENT_FMT_RE = re.compile(r'%(?:%|([+\-0 #]*)(\d*)(?:\.(\d+))?([sdifFeEgGxXobcr]))')

STRING_RETURN_METHODS = (
    'upper', 'lower', 'title', 'capitalize', 'swapcase',
    'trim', 'strip', 'lstrip', 'rstrip',
    'ljust', 'rjust', 'center', 'zfill',
    'replace', 'join', 'format',
)

TUPLE_RETURN_METHODS = (
    'partition', 'rpartition',
)

ARRAY_RETURN_METHODS = (
    'split', 'rsplit', 'splitlines',
)

BOOL_RETURN_METHODS = (
    'startswith', 'endswith',
    'isalpha', 'islower', 'isupper',
    'isdigit', 'isnumeric', 'isalnum', 'isspace',
)

INT_RETURN_METHODS = (
    'find', 'rfind', 'index', 'rindex', 'count',
)

ALL_STRING_METHODS = (
    STRING_RETURN_METHODS
    + TUPLE_RETURN_METHODS
    + ARRAY_RETURN_METHODS
    + BOOL_RETURN_METHODS
    + INT_RETURN_METHODS
)


class StringEngine:
    """Compile-time string evaluator and AST lowering engine."""

    def __init__(self, desugar_pass: Any = None) -> None:
        self.desugar_pass = desugar_pass

    # ------------------------------------------------------------------
    # 1. AST Escape Codec
    # ------------------------------------------------------------------

    @staticmethod
    def unescape_ast_str(s: str) -> str:
        """
        Convert an AST string literal (which retains 2-char escape sequences like
        `\\n`, `\\t`, `\\\\`, `\\"`, `\\'` for `DataGenerator.process_escapes`)
        into a real Python string.
        Unrecognized escapes like `\\p` in `"C:\\python\\name.txt"` remain `'\\\\' + 'p'`,
        matching Python and `DataGenerator.process_escapes`.
        """
        if '\\' not in s:
            return s
        out: List[str] = []
        i = 0
        n = len(s)
        while i < n:
            if s[i] == '\\' and i + 1 < n:
                nxt = s[i + 1]
                if nxt == 'n':
                    out.append('\n')
                elif nxt == 't':
                    out.append('\t')
                elif nxt == 'r':
                    out.append('\r')
                elif nxt == '\\':
                    out.append('\\')
                elif nxt == '"':
                    out.append('"')
                elif nxt == "'":
                    out.append("'")
                elif nxt == '0':
                    out.append('\uE000')
                elif nxt == 'x' and i + 3 < n:
                    hex_str = s[i + 2:i + 4]
                    try:
                        bval = int(hex_str, 16)
                        if 0x20 <= bval <= 0x7E:
                            out.append(chr(bval))
                        elif 0x80 <= bval <= 0xFE:
                            out.append(bytes([bval]).decode('cp866'))
                        else:
                            out.append(chr(0xE000 + bval))
                        i += 4
                        continue
                    except ValueError:
                        out.append('\\')
                        out.append(nxt)
                else:
                    out.append('\\')
                    out.append(nxt)
                i += 2
            else:
                out.append(s[i])
                i += 1
        return ''.join(out)

    @staticmethod
    def escape_to_ast_str(s: str) -> str:
        """
        Convert a real Python string back into the AST string representation
        expected by `DataGenerator.process_escapes`.
        """
        escaped = (
            s.replace('\\', '\\\\')
            .replace('\n', '\\n')
            .replace('\r', '\\r')
            .replace('\t', '\\t')
        )
        if any(0xE000 <= ord(c) <= 0xE0FF for c in escaped):
            escaped = ''.join(
                f"\\x{ord(c) - 0xE000:02X}" if 0xE000 <= ord(c) <= 0xE0FF else c
                for c in escaped
            )
        return escaped

    # ------------------------------------------------------------------
    # 2. Static Value Resolution
    # ------------------------------------------------------------------

    def get_known_str(
        self,
        expr: Any,
        known_cols: Dict[str, Any],
        is_var_name_str: bool = False,
        is_str_literal_base: bool = False,
    ) -> Optional[str]:
        """
        Return the unescaped Python `str` if `expr` is statically known at compile time,
        or `None` if `expr` is dynamic or non-string.
        """
        if isinstance(expr, str):
            if is_var_name_str:
                if f"__str__{expr}" in known_cols:
                    return known_cols[f"__str__{expr}"]
                if expr in known_cols or f"__num__{expr}" in known_cols:
                    return None
                if is_str_literal_base or not _IDENT_RE.match(expr):
                    return self.unescape_ast_str(expr)
                return None
            return self.unescape_ast_str(expr)

        if isinstance(expr, Variable):
            return known_cols.get(f"__str__{expr.name}")

        if isinstance(expr, ModuleAttribute) and expr.module == 'string':
            val = getattr(_py_string, expr.attribute, None)
            return val if isinstance(val, str) else None

        if isinstance(expr, StringConcat):
            ls = self.get_known_str(expr.left, known_cols)
            rs = self.get_known_str(expr.right, known_cols)
            if ls is not None and rs is not None:
                return ls + rs
            return None

        if isinstance(expr, Expression):
            if expr.operator == '+':
                ls = self.get_known_str(expr.left, known_cols)
                rs = self.get_known_str(expr.right, known_cols)
                if ls is not None and rs is not None:
                    return ls + rs
            elif expr.operator == '*':
                ls = self.get_known_str(expr.left, known_cols)
                ri = self.get_known_int(expr.right, known_cols)
                if ls is not None and ri is not None:
                    return ls * max(0, ri)
                li = self.get_known_int(expr.left, known_cols)
                rs = self.get_known_str(expr.right, known_cols)
                if li is not None and rs is not None:
                    return max(0, li) * rs
            elif expr.operator == '%':
                res = self.eval_or_lower_percent_format(expr.left, expr.right, known_cols)
                if isinstance(res, str):
                    return self.unescape_ast_str(res)
            return None

        if isinstance(expr, FString):
            res = self.eval_fstring(expr, known_cols)
            if isinstance(res, str):
                return self.unescape_ast_str(res)
            return None

        if isinstance(expr, FunctionCall) and expr.module is None:
            args = expr.args or []
            if expr.function == '__format_spec__' and len(args) == 2:
                res = self.eval_format_spec_call(args[0], args[1], known_cols)
                if isinstance(res, str):
                    return self.unescape_ast_str(res)
            elif expr.function == 'chr' and len(args) == 1:
                iv = self.get_known_int(args[0], known_cols)
                if iv is not None and 0 <= iv <= 0x10FFFF:
                    return chr(iv)
            elif expr.function == 'str' and len(args) == 1:
                ok, val = self.get_known_val(args[0], known_cols)
                if ok:
                    return str(val)

        return None

    def get_known_int(self, expr: Any, known_cols: Dict[str, Any]) -> Optional[int]:
        if isinstance(expr, BooleanLiteral):
            return 1 if expr.value else 0
        if isinstance(expr, bool):
            return 1 if expr else 0
        if isinstance(expr, int):
            return expr
        if self.desugar_pass is not None:
            kn = self.desugar_pass._get_known_num(expr, known_cols)
            if isinstance(kn, int) and not isinstance(kn, bool):
                return kn
            if isinstance(kn, bool):
                return 1 if kn else 0
        return None

    def get_known_val(self, expr: Any, known_cols: Dict[str, Any]) -> Tuple[bool, Any]:
        ks = self.get_known_str(expr, known_cols)
        if ks is not None:
            return True, ks
        if isinstance(expr, BooleanLiteral):
            return True, bool(expr.value)
        if isinstance(expr, bool):
            return True, expr
        if isinstance(expr, int):
            return True, expr
        if isinstance(expr, float):
            return True, expr
        if isinstance(expr, FloatLiteral):
            if getattr(expr, '_decimal_val', None) is not None:
                return True, expr._decimal_val
            if getattr(expr, '_exact_py_float', None) is not None:
                return True, expr._exact_py_float
            return True, expr.to_float()
        if self.desugar_pass is not None:
            dec_v = self.desugar_pass._get_decimal_val(expr, known_cols)
            if dec_v is not None:
                return True, dec_v
            kn = self.desugar_pass._get_known_num(expr, known_cols)
            if kn is not None:
                return True, kn
        return False, None

    # ------------------------------------------------------------------
    # 3. Formatting Helpers (`__format_spec__`, `FString`, `%`, `.format`)
    # ------------------------------------------------------------------

    @staticmethod
    def format_value(val: Any, spec: str) -> Optional[str]:
        try:
            return format(val, spec)
        except Exception:
            try:
                if spec.endswith('d') and isinstance(val, float):
                    return format(int(val), spec)
                if spec and spec[-1] in ('f', 'F', 'e', 'E', 'g', 'G', '%') and isinstance(val, int):
                    return format(float(val), spec)
            except Exception:
                pass
            return None

    def eval_format_spec_call(
        self,
        val_expr: Any,
        spec_expr: Any,
        known_cols: Dict[str, Any],
    ) -> Optional[str]:
        spec_s = self.get_known_str(spec_expr, known_cols)
        if spec_s is None:
            return None
        ok, val = self.get_known_val(val_expr, known_cols)
        if not ok:
            return None
        res = self.format_value(val, spec_s)
        if res is not None:
            return self.escape_to_ast_str(res)
        return None

    def eval_fstring(self, node: FString, known_cols: Dict[str, Any]) -> Union[str, FString]:
        new_parts: List[Any] = []
        for p in node.parts:
            if isinstance(p, str):
                new_parts.append(p)
                continue
            if (
                isinstance(p, FunctionCall)
                and p.module is None
                and p.function == '__format_spec__'
                and len(p.args or []) == 2
            ):
                ev = self.eval_format_spec_call(p.args[0], p.args[1], known_cols)
                if ev is not None:
                    new_parts.append(ev)
                    continue
                new_parts.append(p)
                continue

            ks = self.get_known_str(p, known_cols)
            if ks is not None:
                new_parts.append(self.escape_to_ast_str(ks))
                continue

            if self.desugar_pass is not None:
                ex_s = self.desugar_pass._get_exact_float_str(p, known_cols)
                if ex_s is not None:
                    new_parts.append(self.escape_to_ast_str(ex_s))
                    continue

            ok, val = self.get_known_val(p, known_cols)
            if ok:
                new_parts.append(self.escape_to_ast_str(str(val)))
            else:
                new_parts.append(p)

        merged = self._merge_fstring_parts(new_parts)
        if not merged:
            return ""
        if len(merged) == 1 and isinstance(merged[0], str):
            return merged[0]
        res_f = FString(parts=merged)
        if getattr(node, '_pwd_archetype', None) is not None:
            res_f._pwd_archetype = node._pwd_archetype
        return res_f

    @staticmethod
    def _merge_fstring_parts(parts: List[Any]) -> List[Any]:
        merged: List[Any] = []
        for p in parts:
            if isinstance(p, str):
                if p == "" and merged:
                    continue
                if merged and isinstance(merged[-1], str):
                    merged[-1] = merged[-1] + p
                else:
                    merged.append(p)
            else:
                merged.append(p)
        if len(merged) > 1:
            merged = [p for p in merged if not (isinstance(p, str) and p == "")]
        return merged

    def eval_or_lower_percent_format(
        self,
        left_expr: Any,
        right_expr: Any,
        known_cols: Dict[str, Any],
    ) -> Optional[Union[str, FString]]:
        fmt_s = self.get_known_str(left_expr, known_cols)
        if fmt_s is None:
            return None

        if isinstance(right_expr, TupleLiteral):
            arg_exprs = list(right_expr.elements)
            is_tuple_rhs = True
        elif isinstance(right_expr, Variable) and isinstance(known_cols.get(right_expr.name), TupleLiteral):
            arg_exprs = list(known_cols[right_expr.name].elements)
            is_tuple_rhs = True
        else:
            arg_exprs = [right_expr]
            is_tuple_rhs = False

        known_args = [self.get_known_val(a, known_cols) for a in arg_exprs]
        if all(ok for ok, _ in known_args):
            py_vals = tuple(v for _, v in known_args) if is_tuple_rhs else known_args[0][1]
            try:
                res = fmt_s % py_vals
                return self.escape_to_ast_str(res)
            except Exception:
                pass

        # Lower dynamic `%` formatting into FString + __format_spec__
        f_parts: List[Any] = []
        last_idx = 0
        arg_idx = 0
        for m in _PERCENT_FMT_RE.finditer(fmt_s):
            if m.start() > last_idx:
                f_parts.append(self.escape_to_ast_str(fmt_s[last_idx:m.start()]))
            last_idx = m.end()
            full_match = m.group(0)
            if full_match == '%%':
                f_parts.append('%')
                continue
            if arg_idx >= len(arg_exprs):
                return None
            arg_e = arg_exprs[arg_idx]
            ok_a, val_a = known_args[arg_idx]
            arg_idx += 1
            if ok_a:
                try:
                    f_parts.append(self.escape_to_ast_str(full_match % val_a))
                    continue
                except Exception:
                    pass
            flags, width, prec, conv = m.group(1) or '', m.group(2) or '', m.group(3), m.group(4)
            if not flags and not width and prec is None and conv in ('s', 'd', 'i', 'r'):
                f_parts.append(copy.deepcopy(arg_e))
            else:
                conv_spec = 'd' if conv == 'i' else ('' if conv in ('s', 'r') else conv)
                spec_str = f"{flags}{width}{'.' + prec if prec is not None else ''}{conv_spec}"
                f_parts.append(
                    FunctionCall(
                        module=None,
                        function='__format_spec__',
                        args=[copy.deepcopy(arg_e), self.escape_to_ast_str(spec_str)],
                    )
                )
        if last_idx < len(fmt_s):
            f_parts.append(self.escape_to_ast_str(fmt_s[last_idx:]))

        merged = self._merge_fstring_parts(f_parts)
        if not merged:
            return ""
        if len(merged) == 1 and isinstance(merged[0], str):
            return merged[0]
        return FString(parts=merged)

    # ------------------------------------------------------------------
    # 4. Indexing, Slicing, Concatenation, Repetition, Conditions
    # ------------------------------------------------------------------

    def eval_string_index(
        self,
        node: ArrayAccess,
        arr_obj: Any,
        idx_obj: Any,
        known_cols: Dict[str, Any],
    ) -> Optional[Tuple[List[Statement], Any]]:
        is_var_str = isinstance(arr_obj, str)
        is_lit_base = bool(getattr(node, '_is_str_literal_base', False))
        s = self.get_known_str(
            arr_obj,
            known_cols,
            is_var_name_str=is_var_str,
            is_str_literal_base=is_lit_base,
        )
        if s is None:
            return None
        idx = self.get_known_int(idx_obj, known_cols)
        if idx is None:
            return None
        if -len(s) <= idx < len(s):
            return [], self.escape_to_ast_str(s[idx])
        return [
            RaiseStatement(
                exception="IndexError: string index out of range",
                exc_type_id=8,
                exc_class_name='IndexError',
            )
        ], ""

    def eval_string_slice(
        self,
        node: SliceExpr,
        obj: Any,
        start: Any,
        stop: Any,
        step: Any,
        known_cols: Dict[str, Any],
    ) -> Optional[str]:
        is_var_str = isinstance(obj, str)
        is_lit_base = bool(getattr(node, '_is_str_literal_base', False))
        s = self.get_known_str(
            obj,
            known_cols,
            is_var_name_str=is_var_str,
            is_str_literal_base=is_lit_base,
        )
        if s is None:
            return None

        bounds: List[Optional[int]] = []
        for b in (start, stop, step):
            if b is None:
                bounds.append(None)
            else:
                bi = self.get_known_int(b, known_cols)
                if bi is None:
                    return None
                bounds.append(bi)
        if bounds[2] == 0:
            return None
        res = s[slice(bounds[0], bounds[1], bounds[2])]
        return self.escape_to_ast_str(res)

    def eval_string_condition(
        self,
        left: Any,
        op: str,
        right: Any,
        known_cols: Dict[str, Any],
    ) -> Optional[BooleanLiteral]:
        if op not in ('==', '!=', '<', '<=', '>', '>=', 'in', 'not in'):
            return None
        ls = self.get_known_str(left, known_cols)
        rs = self.get_known_str(right, known_cols)
        if ls is None or rs is None:
            return None
        if op == '==':
            return BooleanLiteral(ls == rs)
        if op == '!=':
            return BooleanLiteral(ls != rs)
        if op == '<':
            return BooleanLiteral(ls < rs)
        if op == '<=':
            return BooleanLiteral(ls <= rs)
        if op == '>':
            return BooleanLiteral(ls > rs)
        if op == '>=':
            return BooleanLiteral(ls >= rs)
        if op == 'in':
            return BooleanLiteral(ls in rs)
        if op == 'not in':
            return BooleanLiteral(ls not in rs)
        return None

    # ------------------------------------------------------------------
    # 5. Built-in Function Calls (`len`, `ord`, `chr`, `str`, `min`, `max`, `__format_spec__`)
    # ------------------------------------------------------------------

    def eval_builtin_call(
        self,
        fn_name: str,
        args: List[Any],
        known_cols: Dict[str, Any],
    ) -> Optional[Any]:
        if fn_name == '__format_spec__' and len(args) == 2:
            return self.eval_format_spec_call(args[0], args[1], known_cols)
        if len(args) != 1:
            return None
        arg0 = args[0]
        if isinstance(arg0, KeywordArgument):
            return None
        if fn_name == 'len':
            s = self.get_known_str(arg0, known_cols)
            if s is not None:
                return len(s)
        elif fn_name == 'ord':
            s = self.get_known_str(arg0, known_cols)
            if s is not None and len(s) == 1:
                return ord(s)
        elif fn_name == 'chr':
            iv = self.get_known_int(arg0, known_cols)
            if iv is not None and 0 <= iv <= 0x10FFFF:
                return self.escape_to_ast_str(chr(iv))
        elif fn_name == 'str':
            s = self.get_known_str(arg0, known_cols)
            if s is not None:
                return self.escape_to_ast_str(s)
            ok, val = self.get_known_val(arg0, known_cols)
            if ok:
                if isinstance(val, bool):
                    return "True" if val else "False"
                return self.escape_to_ast_str(str(val))
        elif fn_name in ('min', 'max'):
            s = self.get_known_str(arg0, known_cols)
            if s is not None and len(s) > 0:
                ch = min(s) if fn_name == 'min' else max(s)
                return self.escape_to_ast_str(ch)
        return None

    # ------------------------------------------------------------------
    # 6. String Methods (`MethodCallExpr`)
    # ------------------------------------------------------------------

    def eval_or_lower_method_call(
        self,
        node: MethodCallExpr,
        ov: Any,
        new_args: List[Any],
        known_cols: Dict[str, Any],
    ) -> Optional[Tuple[List[Statement], Any]]:
        m_name = node.method_name
        if m_name not in ALL_STRING_METHODS:
            return None

        s = self.get_known_str(ov, known_cols)
        if s is None:
            return None

        # 1. `sep.join(iterable)`
        if m_name == 'join' and len(new_args) == 1:
            arg0 = new_args[0]
            arg_s = self.get_known_str(arg0, known_cols)
            if arg_s is not None:
                return [], self.escape_to_ast_str(s.join(arg_s))
            if self.desugar_pass is not None:
                st_elems = self.desugar_pass._extract_static_elements(arg0, known_cols)
                if st_elems is not None:
                    elem_strs = [self.get_known_str(x, known_cols) for x in st_elems]
                    if all(es is not None for es in elem_strs):
                        return [], self.escape_to_ast_str(s.join(elem_strs))  # type: ignore[arg-type]
            return None

        # 2. `s.format(*pos_args, **kw_args)`
        if m_name == 'format':
            return self._eval_or_lower_str_format(s, new_args, known_cols)

        # Reject unexpected KeywordArguments for standard positional methods
        # (except split/rsplit which accept sep= and maxsplit=)
        if m_name not in ('split', 'rsplit') and any(isinstance(a, KeywordArgument) for a in new_args):
            return None

        # 3. 0-arg Case Conversion
        if m_name in ('upper', 'lower', 'title', 'capitalize', 'swapcase'):
            if len(new_args) == 0:
                return [], self.escape_to_ast_str(getattr(s, m_name)())
            return None

        # 4. Stripping (`strip`, `lstrip`, `rstrip`, `trim`)
        if m_name in ('strip', 'lstrip', 'rstrip', 'trim'):
            py_m = 'strip' if m_name == 'trim' else m_name
            if len(new_args) == 0:
                return [], self.escape_to_ast_str(getattr(s, py_m)())
            if len(new_args) == 1:
                chars_s = self.get_known_str(new_args[0], known_cols)
                if chars_s is not None:
                    return [], self.escape_to_ast_str(getattr(s, py_m)(chars_s))
            return None

        # 5. Padding & Alignment (`ljust`, `rjust`, `center`, `zfill`)
        if m_name == 'zfill' and len(new_args) == 1:
            w = self.get_known_int(new_args[0], known_cols)
            if w is not None:
                return [], self.escape_to_ast_str(s.zfill(w))
            return None

        if m_name in ('ljust', 'rjust', 'center') and 1 <= len(new_args) <= 2:
            w = self.get_known_int(new_args[0], known_cols)
            if w is None:
                return None
            if len(new_args) == 1:
                return [], self.escape_to_ast_str(getattr(s, m_name)(w))
            fc = self.get_known_str(new_args[1], known_cols)
            if fc is not None and len(fc) == 1:
                return [], self.escape_to_ast_str(getattr(s, m_name)(w, fc))
            return None

        # 6. Character Predicates
        if m_name in ('isalpha', 'islower', 'isupper', 'isdigit', 'isnumeric', 'isalnum', 'isspace'):
            if len(new_args) == 0:
                return [], BooleanLiteral(bool(getattr(s, m_name)()))
            return None

        # 7. `startswith` / `endswith`
        if m_name in ('startswith', 'endswith') and 1 <= len(new_args) <= 3:
            sub_arg = new_args[0]
            sub_val: Any = self.get_known_str(sub_arg, known_cols)
            if sub_val is None and self.desugar_pass is not None:
                st_elems = self.desugar_pass._extract_static_elements(sub_arg, known_cols)
                if st_elems is not None:
                    tup_s = [self.get_known_str(x, known_cols) for x in st_elems]
                    if all(x is not None for x in tup_s):
                        sub_val = tuple(tup_s)
            if sub_val is None:
                return None
            bounds_se: List[Optional[int]] = []
            for b_arg in new_args[1:]:
                if b_arg is None or (isinstance(b_arg, Variable) and b_arg.name == 'None'):
                    bounds_se.append(None)
                else:
                    bi = self.get_known_int(b_arg, known_cols)
                    if bi is None:
                        return None
                    bounds_se.append(bi)
            return [], BooleanLiteral(bool(getattr(s, m_name)(sub_val, *bounds_se)))

        # 8. Search & Count (`find`, `rfind`, `index`, `rindex`, `count`)
        if m_name in ('find', 'rfind', 'index', 'rindex', 'count') and 1 <= len(new_args) <= 3:
            sub_s = self.get_known_str(new_args[0], known_cols)
            if sub_s is None:
                return None
            bounds_sc: List[Optional[int]] = []
            for b_arg in new_args[1:]:
                if b_arg is None or (isinstance(b_arg, Variable) and b_arg.name == 'None'):
                    bounds_sc.append(None)
                else:
                    bi = self.get_known_int(b_arg, known_cols)
                    if bi is None:
                        return None
                    bounds_sc.append(bi)
            if m_name in ('find', 'rfind', 'count'):
                return [], int(getattr(s, m_name)(sub_s, *bounds_sc))
            try:
                idx_res = int(getattr(s, m_name)(sub_s, *bounds_sc))
                return [], idx_res
            except ValueError:
                return [
                    RaiseStatement(
                        exception="ValueError: substring not found",
                        exc_type_id=2,
                        exc_class_name='ValueError',
                    )
                ], 0

        # 9. `replace(old, new[, count])`
        if m_name == 'replace' and 2 <= len(new_args) <= 3:
            old_s = self.get_known_str(new_args[0], known_cols)
            new_s = self.get_known_str(new_args[1], known_cols)
            if old_s is None or new_s is None:
                return None
            if len(new_args) == 2:
                return [], self.escape_to_ast_str(s.replace(old_s, new_s))
            cnt = self.get_known_int(new_args[2], known_cols)
            if cnt is not None:
                return [], self.escape_to_ast_str(s.replace(old_s, new_s, cnt))
            return None

        # 10. `split([sep[, maxsplit]])` and `rsplit([sep[, maxsplit]])`
        if m_name in ('split', 'rsplit') and len(new_args) <= 2:
            sep_val: Optional[str] = None
            has_sep = False
            maxsplit_val: int = -1
            pos_idx = 0
            for a in new_args:
                if isinstance(a, KeywordArgument):
                    if a.name == 'sep':
                        if a.value is None or (isinstance(a.value, Variable) and a.value.name == 'None'):
                            sep_val = None
                        else:
                            sep_val = self.get_known_str(a.value, known_cols)
                            if sep_val is None:
                                return None
                        has_sep = True
                    elif a.name == 'maxsplit':
                        ms = self.get_known_int(a.value, known_cols)
                        if ms is None:
                            return None
                        maxsplit_val = ms
                    else:
                        return None
                else:
                    if pos_idx == 0:
                        if a is None or (isinstance(a, Variable) and a.name == 'None'):
                            sep_val = None
                        else:
                            sep_val = self.get_known_str(a, known_cols)
                            if sep_val is None:
                                return None
                        has_sep = True
                    elif pos_idx == 1:
                        ms = self.get_known_int(a, known_cols)
                        if ms is None:
                            return None
                        maxsplit_val = ms
                    pos_idx += 1
            if sep_val == "":
                return None
            parts = getattr(s, m_name)(sep_val, maxsplit_val) if has_sep or maxsplit_val != -1 else getattr(s, m_name)()
            return [], ArrayLiteral(elements=[self.escape_to_ast_str(p) for p in parts])

        # 11. `splitlines([keepends])`
        if m_name == 'splitlines' and len(new_args) <= 1:
            if len(new_args) == 0:
                parts = s.splitlines()
                return [], ArrayLiteral(elements=[self.escape_to_ast_str(p) for p in parts])
            ke = self.get_known_int(new_args[0], known_cols)
            if ke is not None:
                parts = s.splitlines(bool(ke))
                return [], ArrayLiteral(elements=[self.escape_to_ast_str(p) for p in parts])
            return None

        # 12. `partition(sep)` and `rpartition(sep)`
        if m_name in ('partition', 'rpartition') and len(new_args) == 1:
            sep_s = self.get_known_str(new_args[0], known_cols)
            if sep_s is not None and len(sep_s) > 0:
                parts_t = getattr(s, m_name)(sep_s)
                return [], TupleLiteral(elements=[self.escape_to_ast_str(p) for p in parts_t])
            return None

        return None

    def _eval_or_lower_str_format(
        self,
        s: str,
        new_args: List[Any],
        known_cols: Dict[str, Any],
    ) -> Optional[Tuple[List[Statement], Any]]:
        pos_args: List[Any] = []
        kw_args: Dict[str, Any] = {}
        for a in new_args:
            if isinstance(a, KeywordArgument):
                kw_args[a.name] = a.value
            else:
                pos_args.append(a)

        pos_known = [self.get_known_val(a, known_cols) for a in pos_args]
        kw_known = {k: self.get_known_val(v, known_cols) for k, v in kw_args.items()}

        if all(ok for ok, _ in pos_known) and all(ok for ok, _ in kw_known.values()):
            py_pos = [v for _, v in pos_known]
            py_kw = {k: v for k, (_, v) in kw_known.items()}
            try:
                res = s.format(*py_pos, **py_kw)
                return [], self.escape_to_ast_str(res)
            except Exception:
                pass

        # Parse `{field_name:format_spec}` and lower into FString + __format_spec__
        f_parts: List[Any] = []
        auto_idx = 0
        try:
            parsed_fields = list(_py_string.Formatter().parse(s))
        except Exception:
            return None

        for literal_text, field_name, format_spec, _conversion in parsed_fields:
            if literal_text:
                f_parts.append(self.escape_to_ast_str(literal_text))
            if field_name is None:
                continue
            if field_name == '':
                if auto_idx >= len(pos_args):
                    return None
                arg_node = pos_args[auto_idx]
                ok_a, val_a = pos_known[auto_idx]
                auto_idx += 1
            elif field_name.isdigit():
                f_idx = int(field_name)
                if f_idx >= len(pos_args):
                    return None
                arg_node = pos_args[f_idx]
                ok_a, val_a = pos_known[f_idx]
            else:
                if field_name not in kw_args:
                    return None
                arg_node = kw_args[field_name]
                ok_a, val_a = kw_known[field_name]

            spec_str = format_spec or ''
            if ok_a:
                formatted_v = self.format_value(val_a, spec_str)
                if formatted_v is not None:
                    f_parts.append(self.escape_to_ast_str(formatted_v))
                    continue

            if spec_str:
                f_parts.append(
                    FunctionCall(
                        module=None,
                        function='__format_spec__',
                        args=[copy.deepcopy(arg_node), self.escape_to_ast_str(spec_str)],
                    )
                )
            else:
                f_parts.append(copy.deepcopy(arg_node))

        merged = self._merge_fstring_parts(f_parts)
        if not merged:
            return [], ""
        if len(merged) == 1 and isinstance(merged[0], str):
            return [], merged[0]
        return [], FString(parts=merged)
