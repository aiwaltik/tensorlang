# tensorlang/semantics/desugar_pkg/partial_eval.py
"""
Partial evaluation and static collection/value tracking mixin for TensorLang AST desugaring.

Provides:
- `PartialEvalMixin`: Compile-time evaluation and static tracking of collections
  (`list`, `tuple`, `set`, `frozenset`, `dict`), numbers (`int`, `float`, `Decimal`),
  strings (delegating to `StringEngine`), timestamps / `struct_time`, and conditions.
- `eval_pure_builtin_or_math`: Whitelist-driven compile-time evaluator for pure
  `math` functions (`hypot`, `copysign`, `fmod`, `ldexp`, `expm1`, `log1p`, `prod`,
  `sqrt`, `pow`, `ceil`, `floor`, `factorial`, `gcd`, `lcm`, `isqrt`, `trig`, `log`, etc.)
  and pure builtins (`divmod`, `bin`, `hex`, `oct`, etc.).
"""

import copy
from decimal import (
    Decimal as _PyDecimal,
    ROUND_05UP,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
)
import math as _py_math
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from tensorlang.ast import (
    ArrayAccess,
    ArrayAssignment,
    ArrayLiteral,
    AssignmentStatement,
    BooleanLiteral,
    Condition,
    DelStatement,
    DictLiteral,
    DoubleStarredArg,
    Expression,
    FloatLiteral,
    ForStatement,
    FunctionCall,
    IfElifStatement,
    IfStatement,
    KeywordArgument,
    ListComp,
    DictComp,
    LogicalCondition,
    MethodCallExpr,
    ModuleAttribute,
    ObjectInstantiation,
    AttributeAccess,
    AttributeAssignment,
    PrintStatement,
    RaiseStatement,
    ReturnStatement,
    SetLiteral,
    SliceExpr,
    StarredArg,
    Statement,
    StringConcat,
    TernaryExpr,
    TryStatement,
    TupleLiteral,
    UnpackAssignment,
    Variable,
    WhileStatement,
    FString,
)
from ..string_engine import StringEngine


# ---------------------------------------------------------------------------
# Whitelists for pure compile-time evaluation
# ---------------------------------------------------------------------------

PURE_MATH_UNARY_FLOAT_FUNCS: Dict[str, Callable[[float], float]] = {
    name: getattr(_py_math, name)
    for name in (
        'sqrt', 'degrees', 'radians',
        'cos', 'sin', 'tan', 'acos', 'asin', 'atan',
        'cosh', 'sinh', 'tanh', 'acosh', 'asinh', 'atanh',
        'exp', 'exp2', 'expm1',
        'log1p', 'log2', 'log10',
        'fabs', 'cbrt',
        'erf', 'erfc', 'gamma', 'lgamma',
    )
    if hasattr(_py_math, name)
}

PURE_MATH_TRIG_FUNCS: Set[str] = {'cos', 'sin', 'tan', 'acos', 'asin', 'atan'}

PURE_MATH_BINARY_FLOAT_FUNCS: Dict[str, Callable[[float, float], float]] = {
    name: getattr(_py_math, name)
    for name in ('pow', 'atan2', 'copysign', 'fmod', 'remainder', 'nextafter')
    if hasattr(_py_math, name)
}

PURE_MATH_UNARY_INT_FUNCS: Dict[str, Callable[[float], int]] = {
    'ceil': lambda x: int(_py_math.ceil(float(x))),
    'floor': lambda x: int(_py_math.floor(float(x))),
    'trunc': lambda x: int(_py_math.trunc(float(x))),
}

PURE_MATH_BOOL_FUNCS: Dict[str, Callable[[float], bool]] = {
    name: getattr(_py_math, name)
    for name in ('isnan', 'isinf', 'isfinite')
    if hasattr(_py_math, name)
}

PURE_BUILTIN_NAMES: Set[str] = {
    'divmod', 'bin', 'hex', 'oct',
    'abs', 'pow', 'round', 'len', 'ord', 'chr',
    'sum', 'min', 'max', 'all', 'any', 'bool', 'int',
}


def _to_ast_number(val: Union[int, float]) -> Union[int, FloatLiteral]:
    """Convert a Python int or float into a TensorLang AST literal (`int` or `FloatLiteral`)."""
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, int):
        return int(val)
    return PartialEvalMixin._make_math_float(float(val))


class PartialEvalMixin:
    """
    Mixin providing compile-time partial evaluation, static collection extraction,
    and variable metadata tracking for `FunctionDesugaringPass`.
    """

    DECIMAL_ROUNDING_MODES: Dict[str, str] = {
        'ROUND_HALF_UP': ROUND_HALF_UP,
        'ROUND_HALF_EVEN': ROUND_HALF_EVEN,
        'ROUND_HALF_DOWN': ROUND_HALF_DOWN,
        'ROUND_CEILING': ROUND_CEILING,
        'ROUND_FLOOR': ROUND_FLOOR,
        'ROUND_DOWN': ROUND_DOWN,
        'ROUND_UP': ROUND_UP,
        'ROUND_05UP': ROUND_05UP,
    }

    STRUCT_TIME_FIELDS: Dict[str, int] = {
        'tm_year': 0,
        'tm_mon': 1,
        'tm_mday': 2,
        'tm_hour': 3,
        'tm_min': 4,
        'tm_sec': 5,
        'tm_wday': 6,
        'tm_yday': 7,
        'tm_isdst': 8,
    }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not hasattr(self, 'temp_counter'):
            self.temp_counter: int = 0
        if not hasattr(self, 'known_collections'):
            self.known_collections: Dict[str, Any] = {}
        if not hasattr(self, 'has_os_imports'):
            self.has_os_imports: bool = False
        if '_string_engine' not in self.__dict__:
            self.__dict__['_string_engine'] = StringEngine(self)

    @property
    def string_engine(self) -> StringEngine:
        se = self.__dict__.get('_string_engine')
        if se is None:
            se = StringEngine(self)
            self.__dict__['_string_engine'] = se
        return se

    @string_engine.setter
    def string_engine(self, value: StringEngine) -> None:
        self.__dict__['_string_engine'] = value

    def _next_temp(self, prefix: str) -> str:
        cnt = getattr(self, 'temp_counter', 0) + 1
        self.temp_counter = cnt
        return f"{prefix}_{cnt}"

    # ------------------------------------------------------------------
    # Statement & Condition Utilities
    # ------------------------------------------------------------------

    def _copy_stmt_meta(self, stmts: List[Statement], ref_stmt: Optional[Statement]) -> List[Statement]:
        if ref_stmt is None:
            return stmts
        ln = getattr(ref_stmt, 'line_num', 0)
        sl = getattr(ref_stmt, 'source_line', '')
        for s in stmts:
            if ln and not getattr(s, 'line_num', 0):
                s.line_num = ln
            if sl and not getattr(s, 'source_line', ''):
                s.source_line = sl
        return stmts

    def _to_condition(self, cond: Any) -> Any:
        if isinstance(cond, (Condition, LogicalCondition)):
            return cond
        if isinstance(cond, Expression):
            if cond.operator in ('and', 'or'):
                return LogicalCondition(
                    left=self._to_condition(cond.left),
                    operator=cond.operator,
                    right=self._to_condition(cond.right),
                )
            if cond.operator in ('==', '!=', '<', '<=', '>', '>=', 'in', 'not in', 'is', 'is not'):
                return Condition(left=cond.left, operator=cond.operator, right=cond.right)
        return Condition(left=cond, operator='!=', right=0)

    @staticmethod
    def _same_literal_val(a: Any, b: Any) -> bool:
        if isinstance(a, BooleanLiteral) and isinstance(b, BooleanLiteral):
            return a.value == b.value
        if isinstance(a, FloatLiteral) and isinstance(b, FloatLiteral):
            return a.value == b.value
        if type(a) is type(b) and isinstance(a, (int, float, str, bool)):
            return a == b
        return False

    def _dict_set_item(self, keys: List[Any], vals: List[Any], k: Any, v: Any) -> None:
        for idx, ek in enumerate(keys):
            if self._same_literal_val(ek, k):
                vals[idx] = v
                return
        keys.append(k)
        vals.append(v)

    def _dedup_elements(self, elems: List[Any]) -> List[Any]:
        res: List[Any] = []
        for e in elems:
            if not any(self._same_literal_val(existing, e) for existing in res):
                res.append(e)
        return res

    # ------------------------------------------------------------------
    # Static Collection Extraction
    # ------------------------------------------------------------------

    def _extract_static_elements(
        self,
        expr: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> Optional[List[Any]]:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if expr is None:
            return None
        if isinstance(expr, (ArrayLiteral, TupleLiteral, SetLiteral)):
            out: List[Any] = []
            for e in expr.elements:
                if isinstance(e, StarredArg):
                    sub = self._extract_static_elements(e.value, known_cols)
                    if sub is None:
                        return None
                    out.extend(copy.deepcopy(sub))
                else:
                    out.append(copy.deepcopy(e))
            return self._dedup_elements(out) if isinstance(expr, SetLiteral) else out
        if isinstance(expr, DictLiteral):
            kv = self._extract_static_dict(expr, known_cols)
            return list(kv[0]) if kv is not None else None
        if isinstance(expr, str):
            u_str = self.string_engine.unescape_ast_str(expr)
            return [self.string_engine.escape_to_ast_str(ch) for ch in u_str]
        st_tup_e = getattr(expr, '_struct_time_tuple', None)
        if st_tup_e is not None:
            return list(st_tup_e)
        if isinstance(expr, Variable):
            if f"__struct_time_tuple__{expr.name}" in known_cols:
                return list(known_cols[f"__struct_time_tuple__{expr.name}"])
            if f"__str__{expr.name}" in known_cols:
                return [self.string_engine.escape_to_ast_str(ch) for ch in known_cols[f"__str__{expr.name}"]]
            if expr.name in known_cols:
                return self._extract_static_elements(known_cols[expr.name], known_cols)
            return None
        if isinstance(expr, SliceExpr):
            base_obj = Variable(expr.object) if isinstance(expr.object, str) else expr.object
            base_elems = self._extract_static_elements(base_obj, known_cols)
            if base_elems is not None:
                st = expr.start
                sp = expr.stop
                stp = expr.step
                if all(x is None or (isinstance(x, int) and not isinstance(x, bool)) for x in (st, sp, stp)):
                    if stp == 0:
                        return None
                    return [copy.deepcopy(x) for x in base_elems[slice(st, sp, stp)]]
            return None
        if isinstance(expr, MethodCallExpr):
            if isinstance(expr.object, Variable) and expr.object.name in known_cols:
                col = known_cols[expr.object.name]
                if isinstance(col, DictLiteral) and not expr.args:
                    if expr.method_name == 'keys':
                        return [copy.deepcopy(k) for k in col.keys]
                    if expr.method_name == 'values':
                        return [copy.deepcopy(v) for v in col.values]
                    if expr.method_name == 'items':
                        return [
                            TupleLiteral(elements=[copy.deepcopy(k), copy.deepcopy(v)])
                            for k, v in zip(col.keys, col.values)
                        ]
                if isinstance(col, (ArrayLiteral, TupleLiteral, SetLiteral)) and expr.method_name == 'copy' and not expr.args:
                    return [copy.deepcopy(e) for e in col.elements]
            return None
        if isinstance(expr, FunctionCall) and expr.module is None:
            fn = expr.function
            args = expr.args or []
            if fn == 'divmod' and len(args) == 2:
                dm = self.eval_pure_builtin_or_math(None, 'divmod', args, known_cols)
                if isinstance(dm, TupleLiteral):
                    return [copy.deepcopy(e) for e in dm.elements]
            if fn == 'range' and 1 <= len(args) <= 3:
                if all(isinstance(a, int) and not isinstance(a, bool) for a in args):
                    if len(args) == 1:
                        r = range(args[0])
                    elif len(args) == 2:
                        r = range(args[0], args[1])
                    else:
                        if args[2] == 0:
                            return None
                        r = range(args[0], args[1], args[2])
                    if len(r) <= 256:
                        return list(r)
            if fn in ('list', 'tuple', 'set', 'frozenset') and len(args) == 0:
                return []
            if fn in ('list', 'tuple') and len(args) == 1:
                return self._extract_static_elements(args[0], known_cols)
            if fn in ('set', 'frozenset') and len(args) == 1:
                sub = self._extract_static_elements(args[0], known_cols)
                return self._dedup_elements(sub) if sub is not None else None
            if fn == 'reversed' and len(args) == 1:
                sub = self._extract_static_elements(args[0], known_cols)
                return list(reversed(sub)) if sub is not None else None
            if fn == 'sorted' and len(args) >= 1:
                has_key = any(isinstance(a, KeywordArgument) and a.name == 'key' for a in args)
                if not has_key:
                    rev = False
                    for a in args[1:]:
                        if isinstance(a, KeywordArgument) and a.name == 'reverse':
                            if isinstance(a.value, BooleanLiteral):
                                rev = bool(a.value.value)
                            elif isinstance(a.value, (bool, int)):
                                rev = bool(a.value)
                    sub = self._extract_static_elements(args[0], known_cols)
                    if sub is not None and all(isinstance(x, (int, float, str)) for x in sub):
                        try:
                            return sorted(sub, reverse=rev)
                        except Exception:
                            return None
            if fn == 'zip':
                if not args:
                    return []
                if len(args) == 1 and isinstance(args[0], StarredArg):
                    outer_rows = self._extract_static_elements(args[0].value, known_cols)
                    if outer_rows is not None:
                        matrix = [self._extract_static_elements(r, known_cols) for r in outer_rows]
                        if all(r is not None for r in matrix):
                            if not matrix:
                                return []
                            min_c = min(len(r) for r in matrix)
                            return [
                                TupleLiteral(elements=[copy.deepcopy(r[c]) for r in matrix])
                                for c in range(min_c)
                            ]
                    return None
                cols = [self._extract_static_elements(a, known_cols) for a in args]
                if all(c is not None for c in cols):
                    min_l = min(len(c) for c in cols)
                    return [
                        TupleLiteral(elements=[copy.deepcopy(c[i]) for c in cols])
                        for i in range(min_l)
                    ]
                return None
            if fn == 'enumerate' and 1 <= len(args) <= 2:
                seq_elems = self._extract_static_elements(args[0], known_cols)
                if seq_elems is None:
                    return None
                start_val = 0
                if len(args) == 2:
                    s_arg = args[1].value if isinstance(args[1], KeywordArgument) and args[1].name == 'start' else args[1]
                    if isinstance(s_arg, int) and not isinstance(s_arg, bool):
                        start_val = s_arg
                    else:
                        return None
                return [
                    TupleLiteral(elements=[start_val + i, copy.deepcopy(e)])
                    for i, e in enumerate(seq_elems)
                ]
        return None

    def _extract_static_dict(
        self,
        expr: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> Optional[Tuple[List[Any], List[Any]]]:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if expr is None:
            return None
        if isinstance(expr, DictLiteral):
            keys: List[Any] = []
            vals: List[Any] = []
            for k, v in zip(expr.keys, expr.values):
                dstar = k if isinstance(k, DoubleStarredArg) else (v if isinstance(v, DoubleStarredArg) else None)
                if dstar is not None:
                    sub_kv = self._extract_static_dict(dstar.value, known_cols)
                    if sub_kv is None:
                        return None
                    for sk, sv in zip(sub_kv[0], sub_kv[1]):
                        self._dict_set_item(keys, vals, copy.deepcopy(sk), copy.deepcopy(sv))
                else:
                    self._dict_set_item(keys, vals, copy.deepcopy(k), copy.deepcopy(v))
            return keys, vals
        if isinstance(expr, Variable):
            if expr.name in known_cols and isinstance(known_cols[expr.name], DictLiteral):
                return self._extract_static_dict(known_cols[expr.name], known_cols)
            return None
        if isinstance(expr, MethodCallExpr):
            if expr.method_name == 'copy' and not expr.args and isinstance(expr.object, Variable):
                return self._extract_static_dict(expr.object, known_cols)
            return None
        if isinstance(expr, FunctionCall) and expr.module is None and expr.function == 'dict':
            args = expr.args or []
            if not args:
                return [], []
            if all(isinstance(a, KeywordArgument) for a in args):
                keys, vals = [], []
                for a in args:
                    self._dict_set_item(keys, vals, a.name, copy.deepcopy(a.value))
                return keys, vals
            if len(args) == 1 and not isinstance(args[0], KeywordArgument):
                sub_d = self._extract_static_dict(args[0], known_cols)
                if sub_d is not None:
                    return sub_d
                pairs = self._extract_static_elements(args[0], known_cols)
                if pairs is not None:
                    keys, vals = [], []
                    for p in pairs:
                        p_elems = self._extract_static_elements(p, known_cols)
                        if p_elems is None or len(p_elems) != 2:
                            return None
                        self._dict_set_item(keys, vals, copy.deepcopy(p_elems[0]), copy.deepcopy(p_elems[1]))
                    return keys, vals
        return None

    def _extract_static_dict_pairs(
        self,
        expr: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> Optional[List[Tuple[Any, Any]]]:
        """Extract static dictionary entries as a list of `(key, value)` pairs."""
        kv = self._extract_static_dict(expr, known_cols)
        if kv is None:
            return None
        return list(zip(kv[0], kv[1]))

    # ------------------------------------------------------------------
    # Static Number, Decimal, String & Whitelist-Driven Pure Evaluation
    # ------------------------------------------------------------------

    @staticmethod
    def _make_math_float(py_val: float) -> FloatLiteral:
        if _py_math.isinf(py_val):
            fl = FloatLiteral(0x7FFFFFFF if py_val > 0 else -0x7FFFFFFF, exact_float=py_val)
        elif _py_math.isnan(py_val):
            fl = FloatLiteral(0, exact_float=py_val)
        else:
            fl = FloatLiteral.from_float(float(py_val))
        fl._exact_float_str = str(float(py_val))
        fl._exact_py_float = float(py_val)
        return fl

    @staticmethod
    def _make_decimal_node(dec_val: _PyDecimal) -> FloatLiteral:
        if not isinstance(dec_val, _PyDecimal):
            dec_val = _PyDecimal(str(dec_val))
        try:
            fl = FloatLiteral.from_float(float(dec_val))
        except Exception:
            fl = FloatLiteral(0)
        fl._decimal_val = dec_val
        fl._exact_float_str = str(dec_val)
        return fl

    @staticmethod
    def _get_decimal_val(expr: Any, known_cols: Optional[Dict[str, Any]] = None) -> Optional[_PyDecimal]:
        if isinstance(expr, _PyDecimal):
            return expr
        dec = getattr(expr, '_decimal_val', None)
        if dec is not None:
            return dec
        if isinstance(expr, Variable) and known_cols is not None:
            return known_cols.get(f"__decimal__{expr.name}")
        if isinstance(expr, FunctionCall) and expr.module in ('decimal', None) and expr.function == 'Decimal':
            args = expr.args or []
            if not args:
                return _PyDecimal('0')
            a0 = args[0]
            if isinstance(a0, str):
                try:
                    return _PyDecimal(StringEngine.unescape_ast_str(a0))
                except Exception:
                    return None
            if isinstance(a0, Variable) and known_cols is not None:
                if f"__str__{a0.name}" in known_cols:
                    try:
                        return _PyDecimal(known_cols[f"__str__{a0.name}"])
                    except Exception:
                        return None
                if f"__num__{a0.name}" in known_cols:
                    return _PyDecimal(str(known_cols[f"__num__{a0.name}"]))
            if isinstance(a0, (int, float)) and not isinstance(a0, bool):
                return _PyDecimal(str(a0))
        return None

    @staticmethod
    def _get_exact_float_str(expr: Any, known_cols: Optional[Dict[str, Any]] = None) -> Optional[str]:
        s = getattr(expr, '_exact_float_str', None)
        if s is not None:
            return s
        if isinstance(expr, Variable) and known_cols is not None:
            return known_cols.get(f"__exact_str__{expr.name}")
        return None

    def _get_known_str(self, expr: Any, known_cols: Optional[Dict[str, Any]] = None) -> Optional[str]:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if isinstance(expr, FunctionCall) and expr.module is None and expr.function in ('bin', 'hex', 'oct'):
            ev = self.eval_pure_builtin_or_math(None, expr.function, expr.args or [], known_cols)
            if isinstance(ev, str):
                return self.string_engine.unescape_ast_str(ev)
        return self.string_engine.get_known_str(expr, known_cols)

    def _get_known_num(self, expr: Any, known_cols: Optional[Dict[str, Any]] = None) -> Optional[Union[int, float]]:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if isinstance(expr, int) and not isinstance(expr, bool):
            return expr
        if isinstance(expr, float):
            return expr
        if isinstance(expr, FloatLiteral):
            if getattr(expr, '_decimal_val', None) is not None:
                return None
            if getattr(expr, '_exact_py_float', None) is not None:
                return expr._exact_py_float
            return expr.to_float()
        if isinstance(expr, Variable):
            if f"__decimal__{expr.name}" in known_cols:
                return None
            return known_cols.get(f"__num__{expr.name}")
        if isinstance(expr, ModuleAttribute) and expr.module == 'math':
            if expr.attribute == 'pi':
                return _py_math.pi
            if expr.attribute == 'e':
                return _py_math.e
            if expr.attribute == 'tau':
                return _py_math.tau
            if expr.attribute == 'inf':
                return float('inf')
            if expr.attribute == 'nan':
                return float('nan')
        inferred = getattr(expr, '_inferred_py_num', None)
        if inferred is not None:
            return inferred
        if isinstance(expr, Expression):
            l_n = self._get_known_num(expr.left, known_cols)
            r_n = self._get_known_num(expr.right, known_cols)
            if l_n is not None and r_n is not None:
                try:
                    op = expr.operator
                    if op == '+':
                        return l_n + r_n
                    if op == '-':
                        return l_n - r_n
                    if op == '*':
                        return l_n * r_n
                    if op == '/' and r_n != 0:
                        return l_n / r_n
                    if op == '//' and r_n != 0:
                        return l_n // r_n
                    if op == '%' and r_n != 0:
                        return l_n % r_n
                    if op == '**':
                        return l_n ** r_n
                    if op == '<<' and isinstance(l_n, int) and isinstance(r_n, int) and 0 <= r_n <= 64:
                        return l_n << r_n
                    if op == '>>' and isinstance(l_n, int) and isinstance(r_n, int) and r_n >= 0:
                        return l_n >> r_n
                    if op == '&' and isinstance(l_n, int) and isinstance(r_n, int):
                        return l_n & r_n
                    if op == '|' and isinstance(l_n, int) and isinstance(r_n, int):
                        return l_n | r_n
                    if op == '^' and isinstance(l_n, int) and isinstance(r_n, int):
                        return l_n ^ r_n
                except Exception:
                    return None
        if isinstance(expr, FunctionCall) and expr.module == 'math':
            ev = self._eval_py_math_call(expr.function, expr.args or [], known_cols)
            if isinstance(ev, int) and not isinstance(ev, bool):
                return ev
            if isinstance(ev, FloatLiteral):
                return getattr(ev, '_exact_py_float', ev.to_float())
        return None

    def eval_pure_builtin_or_math(
        self,
        first: Any,
        second: Any = None,
        third: Any = None,
        fourth: Any = None,
    ) -> Any:
        """
        Whitelist-driven compile-time evaluator for pure `math` functions and pure builtins.

        Supports flexible calling conventions:
        1. `eval_pure_builtin_or_math(call_node: FunctionCall, known_cols=None)`
        2. `eval_pure_builtin_or_math(module: Optional[str], func_name: str, args: List[Any], known_cols=None)`
        3. `eval_pure_builtin_or_math(func_name: str, args: List[Any], known_cols=None)`
        """
        if isinstance(first, FunctionCall):
            module = first.module
            fn = first.function
            raw_args = list(first.args or [])
            known_cols = second if isinstance(second, dict) else getattr(self, 'known_collections', {})
        elif (first is None or isinstance(first, str)) and isinstance(second, str):
            module = None if first in (None, 'builtins') else first
            fn = second
            raw_args = list(third or [])
            known_cols = fourth if isinstance(fourth, dict) else getattr(self, 'known_collections', {})
        elif isinstance(first, str) and isinstance(second, (list, tuple)):
            if '.' in first:
                mod_part, fn = first.split('.', 1)
                module = None if mod_part in ('', 'builtins') else mod_part
            elif first in PURE_BUILTIN_NAMES and first not in ('pow',):
                module = None
                fn = first
            elif hasattr(_py_math, first):
                module = 'math'
                fn = first
            else:
                module = None
                fn = first
            raw_args = list(second)
            known_cols = third if isinstance(third, dict) else getattr(self, 'known_collections', {})
        else:
            return None

        # Reject calls with dynamic StarredArg / DoubleStarredArg that haven't been expanded
        expanded_args: List[Any] = []
        for a in raw_args:
            if isinstance(a, StarredArg):
                elems = self._extract_static_elements(a.value, known_cols)
                if elems is None:
                    return None
                expanded_args.extend(elems)
            elif isinstance(a, DoubleStarredArg):
                kv = self._extract_static_dict(a.value, known_cols)
                if kv is None:
                    return None
                for k, v in zip(kv[0], kv[1]):
                    expanded_args.append(KeywordArgument(name=str(k), value=v))
            else:
                expanded_args.append(a)

        pos_args = [a for a in expanded_args if not isinstance(a, KeywordArgument)]
        kw_args = {a.name: a.value for a in expanded_args if isinstance(a, KeywordArgument)}

        # ------------------------------------------------------------------
        # 1. Pure `math` module functions
        # ------------------------------------------------------------------
        if module == 'math':
            try:
                # Sequence/iterable-based math functions (`prod`, `fsum`, `dist`)
                if fn == 'prod':
                    if not pos_args:
                        return None
                    start_e = kw_args.get('start', pos_args[1] if len(pos_args) == 2 else 1)
                    start_n = self._get_known_num(start_e, known_cols)
                    if start_n is None:
                        return None
                    seq_elems = self._extract_static_elements(pos_args[0], known_cols)
                    if seq_elems is not None and len(pos_args) <= 2:
                        elem_nums = [self._get_known_num(e, known_cols) for e in seq_elems]
                        if any(n is None for n in elem_nums):
                            return None
                        res_p = _py_math.prod(elem_nums, start=start_n)
                        return _to_ast_number(res_p)
                    # Fallback if called as math.prod(n1, n2, ...) with direct numeric args
                    if not kw_args:
                        all_nums = [self._get_known_num(a, known_cols) for a in pos_args]
                        if all(n is not None for n in all_nums):
                            return _to_ast_number(_py_math.prod(all_nums))
                    return None

                if fn == 'fsum' and len(pos_args) == 1 and not kw_args:
                    seq_elems = self._extract_static_elements(pos_args[0], known_cols)
                    if seq_elems is None:
                        return None
                    elem_nums = [self._get_known_num(e, known_cols) for e in seq_elems]
                    if any(n is None for n in elem_nums):
                        return None
                    return self._make_math_float(_py_math.fsum(float(n) for n in elem_nums))

                if fn == 'dist' and len(pos_args) == 2 and not kw_args:
                    p_elems = self._extract_static_elements(pos_args[0], known_cols)
                    q_elems = self._extract_static_elements(pos_args[1], known_cols)
                    if p_elems is None or q_elems is None:
                        return None
                    p_nums = [self._get_known_num(e, known_cols) for e in p_elems]
                    q_nums = [self._get_known_num(e, known_cols) for e in q_elems]
                    if any(n is None for n in p_nums) or any(n is None for n in q_nums):
                        return None
                    return self._make_math_float(
                        _py_math.dist([float(n) for n in p_nums], [float(n) for n in q_nums])
                    )

                # Numeric-argument math functions
                nums = [self._get_known_num(a, known_cols) for a in pos_args]
                if any(n is None for n in nums):
                    return None

                if fn == 'isclose' and len(nums) == 2:
                    rel_tol = 1e-9
                    abs_tol = 0.0
                    if 'rel_tol' in kw_args:
                        rt = self._get_known_num(kw_args['rel_tol'], known_cols)
                        if rt is None:
                            return None
                        rel_tol = float(rt)
                    if 'abs_tol' in kw_args:
                        at = self._get_known_num(kw_args['abs_tol'], known_cols)
                        if at is None:
                            return None
                        abs_tol = float(at)
                    return BooleanLiteral(
                        bool(_py_math.isclose(float(nums[0]), float(nums[1]), rel_tol=rel_tol, abs_tol=abs_tol))
                    )

                if kw_args:
                    return None

                if fn in PURE_MATH_UNARY_INT_FUNCS and len(nums) == 1:
                    return PURE_MATH_UNARY_INT_FUNCS[fn](float(nums[0]))

                if fn == 'factorial' and len(nums) == 1:
                    n0 = nums[0]
                    if isinstance(n0, int) or (isinstance(n0, float) and n0.is_integer()):
                        i0 = int(n0)
                        if 0 <= i0 <= 1000:
                            return int(_py_math.factorial(i0))
                    return None

                if fn == 'isqrt' and len(nums) == 1:
                    n0 = nums[0]
                    if isinstance(n0, int) and n0 >= 0:
                        return int(_py_math.isqrt(n0))
                    return None

                if fn == 'gcd':
                    if not nums:
                        return 0
                    if all(isinstance(n, int) for n in nums):
                        return int(_py_math.gcd(*(int(n) for n in nums)))
                    return None

                if fn == 'lcm' and hasattr(_py_math, 'lcm'):
                    if not nums:
                        return 1
                    if all(isinstance(n, int) for n in nums):
                        return int(_py_math.lcm(*(int(n) for n in nums)))
                    return None

                if fn == 'comb' and len(nums) == 2 and all(isinstance(n, int) for n in nums):
                    return int(_py_math.comb(int(nums[0]), int(nums[1])))

                if fn == 'perm' and len(nums) in (1, 2) and all(isinstance(n, int) for n in nums):
                    if len(nums) == 1:
                        return int(_py_math.perm(int(nums[0])))
                    return int(_py_math.perm(int(nums[0]), int(nums[1])))

                if fn == 'ldexp' and len(nums) == 2:
                    n1 = nums[1]
                    if isinstance(n1, int) or (isinstance(n1, float) and n1.is_integer()):
                        return self._make_math_float(_py_math.ldexp(float(nums[0]), int(n1)))
                    return None

                if fn == 'hypot':
                    return self._make_math_float(_py_math.hypot(*(float(n) for n in nums)))

                if fn == 'log' and len(nums) in (1, 2):
                    res_l = (
                        _py_math.log(float(nums[0]))
                        if len(nums) == 1
                        else _py_math.log(float(nums[0]), float(nums[1]))
                    )
                    return self._make_math_float(res_l)

                if fn in PURE_MATH_BINARY_FLOAT_FUNCS and len(nums) == 2:
                    return self._make_math_float(PURE_MATH_BINARY_FLOAT_FUNCS[fn](float(nums[0]), float(nums[1])))

                if fn in PURE_MATH_UNARY_FLOAT_FUNCS and len(nums) == 1:
                    if fn in PURE_MATH_TRIG_FUNCS:
                        if getattr(self, 'has_os_imports', False) and not (
                            isinstance(pos_args[0], FloatLiteral) or isinstance(nums[0], float)
                        ):
                            return None
                    return self._make_math_float(PURE_MATH_UNARY_FLOAT_FUNCS[fn](float(nums[0])))

                if fn in PURE_MATH_BOOL_FUNCS and len(nums) == 1:
                    return BooleanLiteral(bool(PURE_MATH_BOOL_FUNCS[fn](float(nums[0]))))

                if fn == 'modf' and len(nums) == 1:
                    frac, whole = _py_math.modf(float(nums[0]))
                    return TupleLiteral(elements=[self._make_math_float(frac), self._make_math_float(whole)])

                if fn == 'frexp' and len(nums) == 1:
                    mant, exp_i = _py_math.frexp(float(nums[0]))
                    return TupleLiteral(elements=[self._make_math_float(mant), int(exp_i)])

            except Exception:
                return None
            return None

        # ------------------------------------------------------------------
        # 2. Pure Builtin Functions (`module is None`)
        # ------------------------------------------------------------------
        if module is None:
            try:
                if fn == 'divmod' and len(pos_args) == 2 and not kw_args:
                    l_dec = self._get_decimal_val(pos_args[0], known_cols)
                    r_dec = self._get_decimal_val(pos_args[1], known_cols)
                    if l_dec is not None or r_dec is not None:
                        if l_dec is None:
                            ln = self._get_known_num(pos_args[0], known_cols)
                            if isinstance(ln, int):
                                l_dec = _PyDecimal(ln)
                        if r_dec is None:
                            rn = self._get_known_num(pos_args[1], known_cols)
                            if isinstance(rn, int):
                                r_dec = _PyDecimal(rn)
                        if l_dec is not None and r_dec is not None and r_dec != 0:
                            q_d, r_d = divmod(l_dec, r_dec)
                            return TupleLiteral(
                                elements=[self._make_decimal_node(q_d), self._make_decimal_node(r_d)]
                            )
                        return None
                    n0 = self._get_known_num(pos_args[0], known_cols)
                    n1 = self._get_known_num(pos_args[1], known_cols)
                    if n0 is not None and n1 is not None and n1 != 0:
                        q_v, r_v = divmod(n0, n1)
                        return TupleLiteral(elements=[_to_ast_number(q_v), _to_ast_number(r_v)])
                    return None

                if fn in ('bin', 'hex', 'oct') and len(pos_args) == 1 and not kw_args:
                    a0 = pos_args[0]
                    if isinstance(a0, BooleanLiteral):
                        i_val: Optional[int] = 1 if a0.value else 0
                    elif isinstance(a0, bool):
                        i_val = 1 if a0 else 0
                    else:
                        n0 = self._get_known_num(a0, known_cols)
                        i_val = n0 if (isinstance(n0, int) and not isinstance(n0, bool)) else None
                    if i_val is not None:
                        py_fn = {'bin': bin, 'hex': hex, 'oct': oct}[fn]
                        return self.string_engine.escape_to_ast_str(py_fn(i_val))
                    return None

                if fn in ('ord', 'chr', '__format_spec__'):
                    return self.string_engine.eval_builtin_call(fn, expanded_args, known_cols)

                if fn == 'abs' and len(pos_args) == 1 and not kw_args:
                    dec_v = self._get_decimal_val(pos_args[0], known_cols)
                    if dec_v is not None:
                        return self._make_decimal_node(abs(dec_v))
                    n0 = self._get_known_num(pos_args[0], known_cols)
                    if n0 is not None:
                        return _to_ast_number(abs(n0))
                    return None

                if fn == 'pow' and len(pos_args) in (2, 3) and not kw_args:
                    nums = [self._get_known_num(a, known_cols) for a in pos_args]
                    if all(n is not None for n in nums):
                        res_pow = pow(nums[0], nums[1]) if len(nums) == 2 else pow(int(nums[0]), int(nums[1]), int(nums[2]))
                        return _to_ast_number(res_pow)
                    return None

                if fn == 'round' and len(pos_args) in (1, 2) and not kw_args:
                    n0 = self._get_known_num(pos_args[0], known_cols)
                    if n0 is None:
                        return None
                    if len(pos_args) == 1:
                        return int(round(n0))
                    n1 = self._get_known_num(pos_args[1], known_cols)
                    if isinstance(n1, int) and not isinstance(n1, bool):
                        return _to_ast_number(round(n0, n1))
                    return None

                if fn == 'len' and len(pos_args) == 1 and not kw_args:
                    s_res = self.string_engine.eval_builtin_call('len', expanded_args, known_cols)
                    if s_res is not None:
                        return s_res
                    elems = self._extract_static_elements(pos_args[0], known_cols)
                    if elems is not None:
                        return len(elems)
                    kv = self._extract_static_dict(pos_args[0], known_cols)
                    if kv is not None:
                        return len(kv[0])
                    return None

                if fn == 'sum' and len(pos_args) in (1, 2):
                    elems = self._extract_static_elements(pos_args[0], known_cols)
                    if elems is None:
                        return None
                    start_e = kw_args.get('start', pos_args[1] if len(pos_args) == 2 else 0)
                    start_n = self._get_known_num(start_e, known_cols)
                    if start_n is None:
                        return None
                    e_nums = [self._get_known_num(e, known_cols) for e in elems]
                    if all(n is not None for n in e_nums):
                        return _to_ast_number(sum(e_nums, start_n))
                    return None

                if fn in ('min', 'max') and pos_args and not kw_args:
                    s_res = self.string_engine.eval_builtin_call(fn, expanded_args, known_cols)
                    if s_res is not None:
                        return s_res
                    items = (
                        self._extract_static_elements(pos_args[0], known_cols)
                        if len(pos_args) == 1
                        else list(pos_args)
                    )
                    if items:
                        i_nums = [self._get_known_num(x, known_cols) for x in items]
                        if all(n is not None for n in i_nums):
                            best = min(i_nums) if fn == 'min' else max(i_nums)
                            return _to_ast_number(best)
                    return None

                if fn in ('all', 'any') and len(pos_args) == 1 and not kw_args:
                    elems = self._extract_static_elements(pos_args[0], known_cols)
                    if elems is None:
                        return None
                    bools = [self._eval_static_condition(e, known_cols) for e in elems]
                    if all(b is not None for b in bools):
                        return BooleanLiteral(all(bools) if fn == 'all' else any(bools))
                    return None

                if fn == 'int' and len(pos_args) in (1, 2) and not kw_args:
                    if len(pos_args) == 1:
                        s0 = self._get_known_str(pos_args[0], known_cols)
                        if s0 is not None:
                            return int(s0.strip())
                        n0 = self._get_known_num(pos_args[0], known_cols)
                        if n0 is not None:
                            return int(n0)
                    else:
                        s0 = self._get_known_str(pos_args[0], known_cols)
                        b0 = self._get_known_num(pos_args[1], known_cols)
                        if s0 is not None and isinstance(b0, int):
                            return int(s0.strip(), b0)
                    return None

                if fn == 'bool' and len(pos_args) == 1 and not kw_args:
                    b_res = self._eval_static_condition(pos_args[0], known_cols)
                    if b_res is not None:
                        return BooleanLiteral(b_res)
                    return None

            except Exception:
                return None

        return None

    def _eval_py_math_call(
        self,
        fn_or_node: Any,
        args: Optional[List[Any]] = None,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Evaluate a `math.<fn>(...)` call at compile time if its arguments are statically known."""
        if isinstance(fn_or_node, FunctionCall):
            cols = args if isinstance(args, dict) else (known_cols if known_cols is not None else getattr(self, 'known_collections', {}))
            return self.eval_pure_builtin_or_math('math', fn_or_node.function, list(fn_or_node.args or []), cols)
        cols = known_cols if known_cols is not None else getattr(self, 'known_collections', {})
        return self.eval_pure_builtin_or_math('math', str(fn_or_node), list(args or []), cols)

    def _eval_static_condition(
        self,
        cond: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> Optional[bool]:
        """Evaluate a condition or truthiness expression at compile time if statically known."""
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if cond is None:
            return None
        if isinstance(cond, BooleanLiteral):
            return bool(cond.value)
        if isinstance(cond, bool):
            return cond

        if isinstance(cond, LogicalCondition):
            l_val = self._eval_static_condition(cond.left, known_cols)
            if cond.operator == 'and':
                if l_val is False:
                    return False
                r_val = self._eval_static_condition(cond.right, known_cols)
                if l_val is True and r_val is not None:
                    return bool(r_val)
                if r_val is False and l_val is not None:
                    return False
                return None
            if cond.operator == 'or':
                if l_val is True:
                    return True
                r_val = self._eval_static_condition(cond.right, known_cols)
                if l_val is False and r_val is not None:
                    return bool(r_val)
                if r_val is True and l_val is not None:
                    return True
                return None
            return None

        if isinstance(cond, Condition):
            lv, rv, op = cond.left, cond.right, cond.operator

            # 1. BooleanLiteral != 0 / == 0
            if isinstance(lv, BooleanLiteral) and isinstance(rv, int) and not isinstance(rv, bool) and rv == 0:
                if op == '!=':
                    return bool(lv.value)
                if op == '==':
                    return not bool(lv.value)

            # 2. String condition
            s_cond = self.string_engine.eval_string_condition(lv, op, rv, known_cols)
            if isinstance(s_cond, BooleanLiteral):
                return bool(s_cond.value)

            # 3. Decimal comparison
            l_dec = self._get_decimal_val(lv, known_cols)
            r_dec = self._get_decimal_val(rv, known_cols)
            if l_dec is not None or r_dec is not None:
                if l_dec is None:
                    ln = self._get_known_num(lv, known_cols)
                    if isinstance(ln, int):
                        l_dec = _PyDecimal(ln)
                if r_dec is None:
                    rn = self._get_known_num(rv, known_cols)
                    if isinstance(rn, int):
                        r_dec = _PyDecimal(rn)
                if l_dec is not None and r_dec is not None:
                    cmp_map = {
                        '==': l_dec == r_dec,
                        '!=': l_dec != r_dec,
                        '<': l_dec < r_dec,
                        '<=': l_dec <= r_dec,
                        '>': l_dec > r_dec,
                        '>=': l_dec >= r_dec,
                    }
                    if op in cmp_map:
                        return bool(cmp_map[op])

            # 4. Numeric comparison
            l_num = self._get_known_num(lv, known_cols)
            r_num = self._get_known_num(rv, known_cols)
            if l_num is not None and r_num is not None:
                num_cmp = {
                    '==': l_num == r_num,
                    '!=': l_num != r_num,
                    '<': l_num < r_num,
                    '<=': l_num <= r_num,
                    '>': l_num > r_num,
                    '>=': l_num >= r_num,
                    'is': l_num == r_num and type(l_num) is type(r_num),
                    'is not': not (l_num == r_num and type(l_num) is type(r_num)),
                }
                if op in num_cmp:
                    return bool(num_cmp[op])

            # 5. Membership in static collection (`in`, `not in`)
            if op in ('in', 'not in'):
                r_elems = self._extract_static_elements(rv, known_cols)
                if r_elems is not None:
                    l_resolved: Any = lv
                    if l_num is not None:
                        l_resolved = l_num
                    else:
                        l_str = self._get_known_str(lv, known_cols)
                        if l_str is not None:
                            l_resolved = self.string_engine.escape_to_ast_str(l_str)
                    if isinstance(l_resolved, (int, float, str, bool, BooleanLiteral, FloatLiteral)):
                        found = any(self._same_literal_val(l_resolved, e) for e in r_elems)
                        return found if op == 'in' else (not found)

            return self._eval_const_cond(cond, known_cols)

        # Truthiness of known scalar or collection
        kn = self._get_known_num(cond, known_cols)
        if kn is not None:
            return bool(kn)
        ks = self._get_known_str(cond, known_cols)
        if ks is not None:
            return bool(ks)
        dec = self._get_decimal_val(cond, known_cols)
        if dec is not None:
            return bool(dec)
        elems = self._extract_static_elements(cond, known_cols)
        if elems is not None:
            return len(elems) > 0
        kv = self._extract_static_dict(cond, known_cols)
        if kv is not None:
            return len(kv[0]) > 0
        return None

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

    # ------------------------------------------------------------------
    # Static `time` / `struct_time` / Timestamp Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_struct_time(secs_val: Union[int, float], is_gmt: bool = False) -> Tuple[int, ...]:
        import datetime as _py_dt
        import time as _py_time
        try:
            st = _py_time.gmtime(float(secs_val)) if is_gmt else _py_time.localtime(float(secs_val))
            return (
                st.tm_year, st.tm_mon, st.tm_mday,
                st.tm_hour, st.tm_min, st.tm_sec,
                st.tm_wday, st.tm_yday, st.tm_isdst,
            )
        except Exception:
            tz = _py_dt.timezone.utc if is_gmt else _py_dt.timezone(_py_dt.timedelta(hours=3))
            dt = _py_dt.datetime.fromtimestamp(float(secs_val), tz=tz)
            tt = dt.timetuple()
            return (
                tt.tm_year, tt.tm_mon, tt.tm_mday,
                tt.tm_hour, tt.tm_min, tt.tm_sec,
                tt.tm_wday, tt.tm_yday, 0,
            )

    @staticmethod
    def _format_struct_time_tuple(fields: Tuple[int, ...]) -> str:
        return (
            f"time.struct_time(tm_year={fields[0]}, tm_mon={fields[1]}, tm_mday={fields[2]}, "
            f"tm_hour={fields[3]}, tm_min={fields[4]}, tm_sec={fields[5]}, "
            f"tm_wday={fields[6]}, tm_yday={fields[7]}, tm_isdst={fields[8]})"
        )

    def _get_struct_time_tuple(
        self,
        expr: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> Optional[Tuple[int, ...]]:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        st_tup = getattr(expr, '_struct_time_tuple', None)
        if st_tup is not None:
            return st_tup
        if isinstance(expr, (Variable, str)):
            v_n = expr.name if isinstance(expr, Variable) else expr
            st_tup = known_cols.get(f"__struct_time_tuple__{v_n}")
            if st_tup is not None:
                return st_tup
        elems = self._extract_static_elements(expr, known_cols)
        if elems is not None and len(elems) == 9 and all(isinstance(x, int) and not isinstance(x, bool) for x in elems):
            return tuple(int(x) for x in elems)
        return None

    def _is_struct_time_expr(self, expr: Any, known_cols: Optional[Dict[str, Any]] = None) -> bool:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if getattr(expr, '_struct_time_tuple', None) is not None or getattr(expr, '_has_runtime_secs', False):
            return True
        if isinstance(expr, FunctionCall) and expr.module == 'time' and expr.function in ('localtime', 'gmtime', 'struct_time', 'strptime'):
            return True
        if isinstance(expr, Variable) and bool(known_cols.get(f"__struct_time__{expr.name}")):
            return True
        return False

    def _shift_struct_time_expr(
        self,
        st_expr: Any,
        off_expr: Any,
        op: str,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> FunctionCall:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        import calendar as _py_cal
        fn_name = 'localtime'
        if isinstance(st_expr, FunctionCall) and st_expr.module == 'time' and st_expr.function == 'gmtime':
            fn_name = 'gmtime'
        elif isinstance(st_expr, Variable):
            st_c_var = known_cols.get(f"__struct_time_call__{st_expr.name}")
            if isinstance(st_c_var, FunctionCall) and st_c_var.module == 'time' and st_c_var.function == 'gmtime':
                fn_name = 'gmtime'
        is_gmt = (fn_name == 'gmtime')
        st_fields = self._get_struct_time_tuple(st_expr, known_cols)
        off_num = self._get_known_num(off_expr, known_cols)

        if st_fields is not None:
            try:
                base_epoch = int(_py_cal.timegm(st_fields)) if is_gmt else int(_py_cal.timegm(st_fields)) - 10800
            except Exception:
                base_epoch = 0
            if off_num is not None:
                delta = float(off_num) if op == '+' else -float(off_num)
                shifted_fields = self._compute_struct_time(base_epoch + delta, is_gmt=is_gmt)
                st_str = self._format_struct_time_tuple(shifted_fields)
                fc = FunctionCall(module='time', function=fn_name, args=[st_str] + list(shifted_fields))
                fc._struct_time_tuple = shifted_fields
                return fc
            fc = FunctionCall(module='time', function=fn_name, args=[Expression(base_epoch, op, off_expr)])
            fc._has_runtime_secs = True
            return fc

        if isinstance(st_expr, Variable) and isinstance(known_cols.get(f"__struct_time_call__{st_expr.name}"), FunctionCall):
            st_call = copy.deepcopy(known_cols[f"__struct_time_call__{st_expr.name}"])
        elif isinstance(st_expr, FunctionCall):
            st_call = copy.deepcopy(st_expr)
        else:
            st_call = FunctionCall(module='time', function=fn_name, args=[])

        c_args = st_call.args or []
        if len(c_args) == 1 and not isinstance(c_args[0], str):
            new_sec_expr = Expression(c_args[0], op, off_expr)
            fc = FunctionCall(module='time', function=fn_name, args=[new_sec_expr])
            fc._has_runtime_secs = True
            return fc

        if len(c_args) == 3:
            base_e = c_args[0]
            raw_32 = (int(c_args[1]) & 0xFFFF) | ((int(c_args[2]) & 0xFFFF) << 16)
            existing_off = (raw_32 - 0x100000000) if (raw_32 & 0x80000000) else raw_32
        else:
            base_e = FunctionCall(module='time', function='time', args=[])
            existing_off = 0

        if off_num is not None:
            delta_int = int(round(float(off_num))) if op == '+' else -int(round(float(off_num)))
            total_off = existing_off + delta_int
            off_32 = int(total_off) & 0xFFFFFFFF
            fc = FunctionCall(
                module='time',
                function=fn_name,
                args=[base_e, off_32 & 0xFFFF, (off_32 >> 16) & 0xFFFF],
            )
            fc._has_runtime_secs = True
            return fc

        new_base = Expression(base_e, op, off_expr)
        off_32 = int(existing_off) & 0xFFFFFFFF
        fc = FunctionCall(
            module='time',
            function=fn_name,
            args=[new_base, off_32 & 0xFFFF, (off_32 >> 16) & 0xFFFF],
        )
        fc._has_runtime_secs = True
        return fc

    def _is_timestamp_expr(self, expr: Any, known_cols: Optional[Dict[str, Any]] = None) -> bool:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if isinstance(expr, FunctionCall) and expr.module == 'time' and expr.function == 'time':
            return True
        if isinstance(expr, Variable) and known_cols.get(f"__is_timestamp__{expr.name}", False):
            return True
        if isinstance(expr, Expression) and expr.operator in ('+', '-'):
            l_ts = self._is_timestamp_expr(expr.left, known_cols)
            r_ts = self._is_timestamp_expr(expr.right, known_cols)
            if expr.operator == '+' and (l_ts != r_ts):
                return True
            if expr.operator == '-' and l_ts and not r_ts:
                return True
        return False

    def _extract_timestamp_base_and_offset(
        self,
        expr: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Any, int]:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        extra_attr = getattr(expr, '_ts_extra_offset', None)
        if isinstance(expr, FunctionCall) and expr.module == 'time' and expr.function == 'time':
            return expr, int(extra_attr or 0)
        if isinstance(expr, Variable) and known_cols.get(f"__is_timestamp__{expr.name}", False):
            off = known_cols.get(f"__ts_extra_offset__{expr.name}", 0)
            return expr, int(off)
        if isinstance(expr, Expression) and expr.operator in ('+', '-'):
            l_ts = self._is_timestamp_expr(expr.left, known_cols)
            r_ts = self._is_timestamp_expr(expr.right, known_cols)
            if expr.operator == '+' and l_ts and not r_ts:
                r_n = self._get_known_num(expr.right, known_cols)
                if r_n is not None:
                    base_e, sub_off = self._extract_timestamp_base_and_offset(expr.left, known_cols)
                    return base_e, sub_off + int(round(float(r_n)))
            elif expr.operator == '+' and r_ts and not l_ts:
                l_n = self._get_known_num(expr.left, known_cols)
                if l_n is not None:
                    base_e, sub_off = self._extract_timestamp_base_and_offset(expr.right, known_cols)
                    return base_e, sub_off + int(round(float(l_n)))
            elif expr.operator == '-' and l_ts and not r_ts:
                r_n = self._get_known_num(expr.right, known_cols)
                if r_n is not None:
                    base_e, sub_off = self._extract_timestamp_base_and_offset(expr.left, known_cols)
                    return base_e, sub_off - int(round(float(r_n)))
        return expr, int(extra_attr or 0)

    def _is_int_timestamp_expr(self, expr: Any, known_cols: Optional[Dict[str, Any]] = None) -> bool:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if getattr(expr, '_is_int_timestamp', False):
            return True
        if isinstance(expr, Variable) and known_cols.get(f"__is_int_timestamp__{expr.name}", False):
            return True
        if isinstance(expr, Expression) and expr.operator in ('+', '-'):
            l_int = self._is_int_timestamp_expr(expr.left, known_cols)
            r_int = self._is_int_timestamp_expr(expr.right, known_cols)
            if l_int and isinstance(expr.right, int) and not isinstance(expr.right, bool):
                return True
            if r_int and isinstance(expr.left, int) and not isinstance(expr.left, bool):
                return True
        return False

    def _make_format_timestamp_call(
        self,
        expr: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> FunctionCall:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        base_e, off_val = self._extract_timestamp_base_and_offset(expr, known_cols)
        off_32 = int(off_val) & 0xFFFFFFFF
        is_int = 1 if self._is_int_timestamp_expr(expr, known_cols) else 0
        return FunctionCall(
            module='time',
            function='format_timestamp',
            args=[base_e, off_32 & 0xFFFF, (off_32 >> 16) & 0xFFFF, is_int],
        )

    @staticmethod
    def _is_live_time_expr(expr: Any, known_cols: Optional[Dict[str, Any]] = None) -> bool:
        if isinstance(expr, FunctionCall) and expr.module == 'time' and expr.function in ('time', 'default_timer', 'monotonic', 'perf_counter'):
            return True
        if isinstance(expr, Variable) and known_cols is not None and (
            known_cols.get(f"__is_time_now__{expr.name}", False)
            or known_cols.get(f"__is_timestamp__{expr.name}", False)
        ):
            return True
        return False

    # ------------------------------------------------------------------
    # Variable & Collection Metadata Tracking
    # ------------------------------------------------------------------

    @staticmethod
    def _clear_var_meta(var_name: str, known_cols: Dict[str, Any]) -> None:
        known_cols.pop(var_name, None)
        known_cols.pop(f"__num__{var_name}", None)
        known_cols.pop(f"__str__{var_name}", None)
        known_cols.pop(f"__exact_str__{var_name}", None)
        known_cols.pop(f"__decimal__{var_name}", None)
        known_cols.pop(f"__sched_ev__{var_name}", None)
        known_cols.pop(f"__pwd_archetype__{var_name}", None)
        known_cols.pop(f"__struct_time__{var_name}", None)
        known_cols.pop(f"__struct_time_tuple__{var_name}", None)
        known_cols.pop(f"__struct_time_ts_expr__{var_name}", None)
        known_cols.pop(f"__struct_time_call__{var_name}", None)
        known_cols.pop(f"__is_time_now__{var_name}", None)
        known_cols.pop(f"__is_timestamp__{var_name}", None)
        known_cols.pop(f"__is_int_timestamp__{var_name}", None)
        known_cols.pop(f"__ts_extra_offset__{var_name}", None)

    def _update_known_col_on_assign(
        self,
        var_name: str,
        val: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> None:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        # Track Decimal, exact float strings, known numbers, known strings, and scheduler events
        pwd_arch = getattr(val, '_pwd_archetype', None) or (
            known_cols.get(f"__pwd_archetype__{val.name}") if isinstance(val, Variable) else None
        )
        if pwd_arch is not None:
            known_cols[f"__pwd_archetype__{var_name}"] = pwd_arch
        else:
            known_cols.pop(f"__pwd_archetype__{var_name}", None)
        if isinstance(val, (float, FloatLiteral)):
            known_cols[f"__was_float__{var_name}"] = True
        dec_v = self._get_decimal_val(val, known_cols)
        if dec_v is not None:
            known_cols[f"__decimal__{var_name}"] = dec_v
            known_cols[f"__exact_str__{var_name}"] = str(dec_v)
            known_cols.pop(f"__num__{var_name}", None)
            known_cols.pop(f"__str__{var_name}", None)
        else:
            known_cols.pop(f"__decimal__{var_name}", None)
            kn = self._get_known_num(val, known_cols)
            if isinstance(kn, float):
                known_cols[f"__was_float__{var_name}"] = True
            if kn is not None:
                known_cols[f"__num__{var_name}"] = kn
            else:
                known_cols.pop(f"__num__{var_name}", None)

            ex_str = self._get_exact_float_str(val, known_cols)
            if ex_str is not None:
                known_cols[f"__exact_str__{var_name}"] = ex_str
            elif isinstance(kn, int) and not isinstance(kn, bool) and known_cols.get(f"__was_float__{var_name}"):
                known_cols[f"__exact_str__{var_name}"] = str(kn)
            else:
                known_cols.pop(f"__exact_str__{var_name}", None)

            ks = self._get_known_str(val, known_cols)
            if ks is not None:
                known_cols[f"__str__{var_name}"] = ks
            else:
                known_cols.pop(f"__str__{var_name}", None)

        sched_ev = getattr(val, '_sched_event_id', None) or (
            known_cols.get(f"__sched_ev__{val.name}") if isinstance(val, Variable) else None
        )
        if sched_ev is not None:
            known_cols[f"__sched_ev__{var_name}"] = sched_ev
        else:
            known_cols.pop(f"__sched_ev__{var_name}", None)

        is_st = (
            (isinstance(val, FunctionCall) and val.module == 'time' and val.function in ('localtime', 'gmtime', 'struct_time'))
            or (isinstance(val, Variable) and known_cols.get(f"__struct_time__{val.name}", False))
        )
        if is_st:
            known_cols[f"__struct_time__{var_name}"] = True
            if isinstance(val, FunctionCall):
                known_cols[f"__struct_time_call__{var_name}"] = copy.deepcopy(val)
            elif isinstance(val, Variable) and f"__struct_time_call__{val.name}" in known_cols:
                known_cols[f"__struct_time_call__{var_name}"] = copy.deepcopy(known_cols[f"__struct_time_call__{val.name}"])
        else:
            known_cols.pop(f"__struct_time__{var_name}", None)
            known_cols.pop(f"__struct_time_call__{var_name}", None)

        st_tup = getattr(val, '_struct_time_tuple', None) or (
            known_cols.get(f"__struct_time_tuple__{val.name}") if isinstance(val, Variable) else None
        )
        if st_tup is not None:
            known_cols[f"__struct_time_tuple__{var_name}"] = st_tup
        else:
            known_cols.pop(f"__struct_time_tuple__{var_name}", None)

        st_ts_expr = getattr(val, '_source_ts_expr', None) or (
            known_cols.get(f"__struct_time_ts_expr__{val.name}") if isinstance(val, Variable) else None
        )
        if st_ts_expr is not None:
            known_cols[f"__struct_time_ts_expr__{var_name}"] = st_ts_expr
        else:
            known_cols.pop(f"__struct_time_ts_expr__{var_name}", None)

        is_t_now = self._is_live_time_expr(val, known_cols)
        if is_t_now:
            known_cols[f"__is_time_now__{var_name}"] = True
        else:
            known_cols.pop(f"__is_time_now__{var_name}", None)

        is_ts = self._is_timestamp_expr(val, known_cols)
        if is_ts:
            known_cols[f"__is_timestamp__{var_name}"] = True
            known_cols[f"__ts_extra_offset__{var_name}"] = int(getattr(val, '_ts_extra_offset', 0) or 0)
            if self._is_int_timestamp_expr(val, known_cols):
                known_cols[f"__is_int_timestamp__{var_name}"] = True
            else:
                known_cols.pop(f"__is_int_timestamp__{var_name}", None)
        else:
            known_cols.pop(f"__is_timestamp__{var_name}", None)
            known_cols.pop(f"__is_int_timestamp__{var_name}", None)
            known_cols.pop(f"__ts_extra_offset__{var_name}", None)

        if isinstance(val, (ArrayLiteral, TupleLiteral, SetLiteral)):
            elems = self._extract_static_elements(val, known_cols)
            if elems is not None:
                if isinstance(val, ArrayLiteral):
                    known_cols[var_name] = ArrayLiteral(elements=elems)
                elif isinstance(val, TupleLiteral):
                    known_cols[var_name] = TupleLiteral(elements=elems)
                else:
                    known_cols[var_name] = SetLiteral(elements=elems, is_frozen=getattr(val, 'is_frozen', False))
                return
        if isinstance(val, DictLiteral):
            kv = self._extract_static_dict(val, known_cols)
            if kv is not None:
                known_cols[var_name] = DictLiteral(keys=kv[0], values=kv[1])
                return
        if isinstance(val, Variable) and val.name in known_cols:
            known_cols[var_name] = copy.deepcopy(known_cols[val.name])
            return
        if isinstance(val, FunctionCall) and val.module is None:
            if val.function == 'list':
                elems = self._extract_static_elements(val, known_cols)
                if elems is not None:
                    known_cols[var_name] = ArrayLiteral(elements=elems)
                    return
            elif val.function in ('tuple', 'divmod'):
                elems = self._extract_static_elements(val, known_cols)
                if elems is not None:
                    known_cols[var_name] = TupleLiteral(elements=elems)
                    return
            elif val.function in ('set', 'frozenset'):
                elems = self._extract_static_elements(val, known_cols)
                if elems is not None:
                    known_cols[var_name] = SetLiteral(elements=elems, is_frozen=(val.function == 'frozenset'))
                    return
            elif val.function == 'dict':
                kv = self._extract_static_dict(val, known_cols)
                if kv is not None:
                    known_cols[var_name] = DictLiteral(keys=kv[0], values=kv[1])
                    return
            elif val.function in ('zip', 'enumerate', 'reversed', 'sorted', 'range'):
                elems = self._extract_static_elements(val, known_cols)
                if elems is not None:
                    known_cols[var_name] = ArrayLiteral(elements=elems)
                    return
        if isinstance(val, SliceExpr):
            sl_str_base = self.string_engine.get_known_str(
                val.object,
                known_cols,
                is_var_name_str=isinstance(val.object, str),
                is_str_literal_base=bool(getattr(val, '_is_str_literal_base', False)),
            )
            if sl_str_base is None:
                elems = self._extract_static_elements(val, known_cols)
                if elems is not None:
                    obj_col = (
                        known_cols.get(val.object.name) if isinstance(val.object, Variable)
                        else (known_cols.get(val.object) if isinstance(val.object, str) else val.object)
                    )
                    if isinstance(obj_col, TupleLiteral):
                        known_cols[var_name] = TupleLiteral(elements=elems)
                    else:
                        known_cols[var_name] = ArrayLiteral(elements=elems)
                    return
        if isinstance(val, MethodCallExpr) and isinstance(val.object, Variable) and val.object.name in known_cols:
            col = known_cols[val.object.name]
            if val.method_name == 'copy' and not val.args:
                known_cols[var_name] = copy.deepcopy(col)
                return
        known_cols.pop(var_name, None)

    def _update_known_col_on_array_assign(
        self,
        target: Any,
        val: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> None:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if isinstance(target, SliceExpr):
            arr_name = target.object.name if isinstance(target.object, Variable) else (
                target.object if isinstance(target.object, str) else None
            )
            if arr_name:
                known_cols.pop(arr_name, None)
            return
        arr_name = target.array if isinstance(target.array, str) else (
            target.array.name if isinstance(target.array, Variable) else None
        )
        if not arr_name or arr_name not in known_cols:
            return
        col = known_cols[arr_name]
        idx = target.index
        if isinstance(col, DictLiteral):
            if isinstance(idx, (int, float, str, bool, BooleanLiteral, FloatLiteral)):
                self._dict_set_item(col.keys, col.values, copy.deepcopy(idx), copy.deepcopy(val))
            else:
                known_cols.pop(arr_name, None)
        elif isinstance(col, ArrayLiteral):
            if isinstance(idx, int) and not isinstance(idx, bool):
                pos = idx if idx >= 0 else len(col.elements) + idx
                if 0 <= pos < len(col.elements):
                    col.elements[pos] = copy.deepcopy(val)
                else:
                    known_cols.pop(arr_name, None)
            else:
                known_cols.pop(arr_name, None)
        else:
            known_cols.pop(arr_name, None)

    def _update_known_col_on_method_call(
        self,
        stmt: MethodCallExpr,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> None:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if not isinstance(stmt.object, Variable) or stmt.object.name not in known_cols:
            return
        name = stmt.object.name
        col = known_cols[name]
        m = stmt.method_name
        args = stmt.args or []
        if isinstance(col, ArrayLiteral):
            if m == 'append' and len(args) == 1:
                col.elements.append(copy.deepcopy(args[0]))
            elif m == 'extend' and len(args) == 1:
                ext = self._extract_static_elements(args[0], known_cols)
                if ext is not None:
                    col.elements.extend(copy.deepcopy(ext))
                else:
                    known_cols.pop(name, None)
            elif m == 'insert' and len(args) == 2 and isinstance(args[0], int) and not isinstance(args[0], bool):
                col.elements.insert(args[0], copy.deepcopy(args[1]))
            elif m == 'clear' and not args:
                col.elements.clear()
            elif m == 'reverse' and not args:
                col.elements.reverse()
            elif m == 'pop':
                if not args and col.elements:
                    col.elements.pop()
                elif len(args) == 1 and isinstance(args[0], int) and not isinstance(args[0], bool):
                    pos = args[0] if args[0] >= 0 else len(col.elements) + args[0]
                    if 0 <= pos < len(col.elements):
                        col.elements.pop(pos)
                    else:
                        known_cols.pop(name, None)
                else:
                    known_cols.pop(name, None)
            elif m in ('remove', 'sort'):
                known_cols.pop(name, None)
        elif isinstance(col, SetLiteral):
            if m == 'add' and len(args) == 1:
                if not any(self._same_literal_val(e, args[0]) for e in col.elements):
                    col.elements.append(copy.deepcopy(args[0]))
            elif m == 'update':
                ok = True
                for a in args:
                    ext = self._extract_static_elements(a, known_cols)
                    if ext is not None:
                        for item in ext:
                            if not any(self._same_literal_val(e, item) for e in col.elements):
                                col.elements.append(copy.deepcopy(item))
                    else:
                        ok = False
                if not ok:
                    known_cols.pop(name, None)
            elif m in ('discard', 'remove') and len(args) == 1:
                col.elements = [e for e in col.elements if not self._same_literal_val(e, args[0])]
            elif m == 'clear' and not args:
                col.elements.clear()
            elif m == 'pop':
                if col.elements:
                    col.elements.pop(0)
                else:
                    known_cols.pop(name, None)
            elif m in ('intersection_update', 'difference_update', 'symmetric_difference_update'):
                known_cols.pop(name, None)
        elif isinstance(col, DictLiteral):
            if m == 'update':
                ok = True
                for a in args:
                    if isinstance(a, KeywordArgument):
                        self._dict_set_item(col.keys, col.values, a.name, copy.deepcopy(a.value))
                    else:
                        kv = self._extract_static_dict(a, known_cols)
                        if kv is not None:
                            for sk, sv in zip(kv[0], kv[1]):
                                self._dict_set_item(col.keys, col.values, copy.deepcopy(sk), copy.deepcopy(sv))
                        else:
                            ok = False
                if not ok:
                    known_cols.pop(name, None)
            elif m == 'setdefault' and 1 <= len(args) <= 2:
                def_v = args[1] if len(args) == 2 else Variable('None')
                if not any(self._same_literal_val(ek, args[0]) for ek in col.keys):
                    self._dict_set_item(col.keys, col.values, copy.deepcopy(args[0]), copy.deepcopy(def_v))
            elif m == 'pop' and 1 <= len(args) <= 2:
                new_k, new_v = [], []
                for ek, ev in zip(col.keys, col.values):
                    if not self._same_literal_val(ek, args[0]):
                        new_k.append(ek)
                        new_v.append(ev)
                col.keys, col.values = new_k, new_v
            elif m == 'popitem' and not args:
                if col.keys:
                    col.keys.pop()
                    col.values.pop()
                else:
                    known_cols.pop(name, None)
            elif m == 'clear' and not args:
                col.keys.clear()
                col.values.clear()

    def _update_known_col_on_del(
        self,
        target: Any,
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> None:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if isinstance(target, Variable):
            known_cols.pop(target.name, None)
        elif isinstance(target, ArrayAccess):
            arr_name = target.array if isinstance(target.array, str) else (
                target.array.name if isinstance(target.array, Variable) else None
            )
            if arr_name and arr_name in known_cols:
                col = known_cols[arr_name]
                idx = target.index
                if isinstance(col, DictLiteral):
                    new_k, new_v = [], []
                    for ek, ev in zip(col.keys, col.values):
                        if not self._same_literal_val(ek, idx):
                            new_k.append(ek)
                            new_v.append(ev)
                    col.keys, col.values = new_k, new_v
                elif isinstance(col, ArrayLiteral) and isinstance(idx, int) and not isinstance(idx, bool):
                    pos = idx if idx >= 0 else len(col.elements) + idx
                    if 0 <= pos < len(col.elements):
                        col.elements.pop(pos)
                    else:
                        known_cols.pop(arr_name, None)
                else:
                    known_cols.pop(arr_name, None)
        elif isinstance(target, SliceExpr) and isinstance(target.object, (Variable, str)):
            arr_name = target.object.name if isinstance(target.object, Variable) else target.object
            if arr_name in known_cols and isinstance(known_cols[arr_name], ArrayLiteral):
                col = known_cols[arr_name]
                st, sp, stp = target.start, target.stop, target.step
                if all(x is None or (isinstance(x, int) and not isinstance(x, bool)) for x in (st, sp, stp)) and stp != 0:
                    del col.elements[slice(st, sp, stp)]
                else:
                    known_cols.pop(arr_name, None)

    def _extract_target_var_names(self, target: Any) -> Set[str]:
        names: Set[str] = set()
        if target is None:
            return names
        if isinstance(target, Variable):
            names.add(target.name)
        elif isinstance(target, str):
            names.add(target)
        elif isinstance(target, StarredArg):
            names |= self._extract_target_var_names(target.value)
        elif isinstance(target, (TupleLiteral, ArrayLiteral)):
            for e in target.elements:
                names |= self._extract_target_var_names(e)
        elif isinstance(target, list):
            for e in target:
                names |= self._extract_target_var_names(e)
        return names

    def _collect_modified_collections(self, stmts: Optional[List[Statement]], _visited_funcs: Optional[Set[str]] = None) -> Set[str]:
        modified: Set[str] = set()
        if _visited_funcs is None:
            _visited_funcs = set()
        for s in stmts or []:
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                modified.add(s.variable.name)
            elif isinstance(s, UnpackAssignment):
                modified |= self._extract_target_var_names(s.targets)
            elif isinstance(s, ArrayAssignment):
                if isinstance(s.target, SliceExpr):
                    arr_n = s.target.object if isinstance(s.target.object, str) else (
                        s.target.object.name if isinstance(s.target.object, Variable) else None
                    )
                else:
                    arr_n = s.target.array if isinstance(s.target.array, str) else (
                        s.target.array.name if isinstance(s.target.array, Variable) else None
                    )
                if arr_n:
                    modified.add(arr_n)
            elif isinstance(s, DelStatement):
                if isinstance(s.target, Variable):
                    modified.add(s.target.name)
                elif isinstance(s.target, ArrayAccess):
                    arr_n = s.target.array if isinstance(s.target.array, str) else (
                        s.target.array.name if isinstance(s.target.array, Variable) else None
                    )
                    if arr_n:
                        modified.add(arr_n)
                elif isinstance(s.target, SliceExpr) and isinstance(s.target.object, (Variable, str)):
                    modified.add(s.target.object.name if isinstance(s.target.object, Variable) else s.target.object)
            elif isinstance(s, MethodCallExpr) and isinstance(s.object, Variable):
                if s.method_name in (
                    'append', 'extend', 'insert', 'remove', 'pop', 'clear', 'sort', 'reverse',
                    'add', 'discard', 'update', 'setdefault', 'popitem',
                    'intersection_update', 'difference_update', 'symmetric_difference_update'
                ):
                    modified.add(s.object.name)
            elif isinstance(s, FunctionCall) and s.module is None:
                top_funcs = getattr(self, 'top_level_funcs', None) or {}
                if s.function in top_funcs and s.function not in _visited_funcs:
                    _visited_funcs.add(s.function)
                    fn_def = top_funcs[s.function]
                    fn_params = set((fn_def.params or []) + (fn_def.pos_only or []) + (fn_def.kw_only or []))
                    for gv in self._collect_modified_collections(fn_def.body, _visited_funcs):
                        if gv not in fn_params:
                            modified.add(gv)
            elif isinstance(s, (IfStatement, WhileStatement, ForStatement)):
                modified |= self._collect_modified_collections(getattr(s, 'body', None), _visited_funcs)
                modified |= self._collect_modified_collections(getattr(s, 'else_body', None), _visited_funcs)
            elif isinstance(s, IfElifStatement):
                for b in s.bodies:
                    modified |= self._collect_modified_collections(b, _visited_funcs)
                modified |= self._collect_modified_collections(s.else_body, _visited_funcs)
            elif isinstance(s, TryStatement):
                modified |= self._collect_modified_collections(s.body, _visited_funcs)
                for c in s.except_clauses:
                    modified |= self._collect_modified_collections(c.body, _visited_funcs)
                modified |= self._collect_modified_collections(s.else_body, _visited_funcs)
                modified |= self._collect_modified_collections(s.finally_body, _visited_funcs)
        return modified

    def _expr_mentions_var(self, node: Any, var_name: str) -> bool:
        if node is None:
            return False
        if isinstance(node, Variable):
            return node.name == var_name
        if isinstance(node, (Expression, StringConcat, Condition, LogicalCondition)):
            return self._expr_mentions_var(node.left, var_name) or self._expr_mentions_var(node.right, var_name)
        if isinstance(node, FunctionCall):
            if node.function == var_name and node.module is None:
                return True
            return any(self._expr_mentions_var(a, var_name) for a in (node.args or []))
        if isinstance(node, KeywordArgument):
            return self._expr_mentions_var(node.value, var_name)
        if isinstance(node, (StarredArg, DoubleStarredArg)):
            return self._expr_mentions_var(node.value, var_name)
        if isinstance(node, ArrayAccess):
            return (
                node.array == var_name
                or self._expr_mentions_var(node.array, var_name)
                or self._expr_mentions_var(node.index, var_name)
            )
        if isinstance(node, SliceExpr):
            return (
                node.object == var_name
                or self._expr_mentions_var(node.object, var_name)
                or self._expr_mentions_var(node.start, var_name)
                or self._expr_mentions_var(node.stop, var_name)
                or self._expr_mentions_var(node.step, var_name)
            )
        if isinstance(node, TernaryExpr):
            return (
                self._expr_mentions_var(node.condition, var_name)
                or self._expr_mentions_var(node.true_expr, var_name)
                or self._expr_mentions_var(node.false_expr, var_name)
            )
        if isinstance(node, ListComp):
            return (
                self._expr_mentions_var(node.element, var_name)
                or any(
                    self._expr_mentions_var(cl.iterable, var_name)
                    or any(self._expr_mentions_var(c, var_name) for c in (cl.conditions or []))
                    for cl in (node.clauses or [])
                )
            )
        if isinstance(node, DictComp):
            return (
                self._expr_mentions_var(node.key, var_name)
                or self._expr_mentions_var(node.value, var_name)
                or any(
                    self._expr_mentions_var(cl.iterable, var_name)
                    or any(self._expr_mentions_var(c, var_name) for c in (cl.conditions or []))
                    for cl in (node.clauses or [])
                )
            )
        if isinstance(node, MethodCallExpr):
            return self._expr_mentions_var(node.object, var_name) or any(self._expr_mentions_var(a, var_name) for a in (node.args or []))
        if isinstance(node, AttributeAccess):
            return self._expr_mentions_var(node.object, var_name)
        if isinstance(node, ObjectInstantiation):
            return any(self._expr_mentions_var(a, var_name) for a in (node.args or []))
        if isinstance(node, FString):
            return any(self._expr_mentions_var(p, var_name) for p in node.parts if not isinstance(p, str))
        if isinstance(node, (ArrayLiteral, TupleLiteral, SetLiteral)):
            return any(self._expr_mentions_var(e, var_name) for e in node.elements)
        if isinstance(node, DictLiteral):
            return any(self._expr_mentions_var(k, var_name) for k in node.keys) or any(self._expr_mentions_var(v, var_name) for v in node.values)
        return False

    def _stmt_mentions_var(self, stmt: Statement, var_name: str) -> bool:
        if isinstance(stmt, AssignmentStatement):
            return self._expr_mentions_var(stmt.value, var_name) or self._expr_mentions_var(stmt.variable, var_name)
        if isinstance(stmt, UnpackAssignment):
            return self._expr_mentions_var(stmt.value, var_name) or var_name in self._extract_target_var_names(stmt.targets)
        if isinstance(stmt, DelStatement):
            return self._expr_mentions_var(stmt.target, var_name)
        if isinstance(stmt, (ArrayAssignment, AttributeAssignment)):
            return self._expr_mentions_var(stmt.target, var_name) or self._expr_mentions_var(stmt.value, var_name)
        if isinstance(stmt, PrintStatement):
            return any(self._expr_mentions_var(v, var_name) for v in (stmt.values or []))
        if isinstance(stmt, ReturnStatement):
            return self._expr_mentions_var(stmt.value, var_name)
        if isinstance(stmt, (FunctionCall, MethodCallExpr)):
            return self._expr_mentions_var(stmt, var_name)
        if isinstance(stmt, IfStatement):
            return (
                self._expr_mentions_var(stmt.condition, var_name)
                or any(self._stmt_mentions_var(s, var_name) for s in stmt.body)
                or any(self._stmt_mentions_var(s, var_name) for s in (stmt.else_body or []))
            )
        if isinstance(stmt, IfElifStatement):
            return (
                any(self._expr_mentions_var(c, var_name) for c in stmt.conditions)
                or any(any(self._stmt_mentions_var(s, var_name) for s in b) for b in stmt.bodies)
                or any(self._stmt_mentions_var(s, var_name) for s in (stmt.else_body or []))
            )
        if isinstance(stmt, WhileStatement):
            return (
                self._expr_mentions_var(stmt.condition, var_name)
                or any(self._stmt_mentions_var(s, var_name) for s in stmt.body)
            )
        if isinstance(stmt, ForStatement):
            return (
                self._expr_mentions_var(stmt.start, var_name)
                or self._expr_mentions_var(stmt.end, var_name)
                or self._expr_mentions_var(stmt.iterable, var_name)
                or any(self._stmt_mentions_var(s, var_name) for s in stmt.body)
            )
        if isinstance(stmt, RaiseStatement):
            return self._expr_mentions_var(stmt.exception, var_name)
        if isinstance(stmt, TryStatement):
            return (
                any(self._stmt_mentions_var(s, var_name) for s in stmt.body)
                or any(any(self._stmt_mentions_var(s, var_name) for s in c.body) for c in stmt.except_clauses)
                or any(self._stmt_mentions_var(s, var_name) for s in (stmt.else_body or []))
                or any(self._stmt_mentions_var(s, var_name) for s in (stmt.finally_body or []))
            )
        return False


_DEFAULT_EVAL_MIXIN = PartialEvalMixin()


def eval_pure_builtin_or_math(
    first: Any,
    second: Any = None,
    third: Any = None,
    fourth: Any = None,
) -> Any:
    """Module-level convenience function delegating to `PartialEvalMixin.eval_pure_builtin_or_math`."""
    return _DEFAULT_EVAL_MIXIN.eval_pure_builtin_or_math(first, second, third, fourth)


__all__ = [
    'PartialEvalMixin',
    'eval_pure_builtin_or_math',
    'PURE_MATH_UNARY_FLOAT_FUNCS',
    'PURE_MATH_BINARY_FLOAT_FUNCS',
    'PURE_MATH_UNARY_INT_FUNCS',
    'PURE_MATH_BOOL_FUNCS',
    'PURE_BUILTIN_NAMES',
]
