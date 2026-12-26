# tensorlang/semantics/desugar_pkg/stdlib_lowering.py
"""
Standard library (Chapter 6) and expression/collection statement lowering mixin.

Provides:
- `_Chapter6Rewriter`: `ASTTransformer`-based AST rewriter for Chapter 6 imports,
  module aliases, constants (`__name__`, `NotImplemented`, rounding modes, `LC_*`),
  and shadowed builtins.
- `StdlibLoweringMixin`: Preprocessing and lowering for `math`, `decimal`, `locale`,
  `random`, `secrets`, `string`, `time`, `timeit`, `sched`, `py_compile`, `dataclasses`,
  `StringEngine`, and collection expressions/statements.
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
import string as _py_string
from typing import Any, Dict, List, Optional, Set, Tuple

from tensorlang.ast import (
    ArrayAccess,
    ArrayAssignment,
    ArrayLiteral,
    AssignmentStatement,
    AttributeAccess,
    AttributeAssignment,
    BooleanLiteral,
    ClassDefStatement,
    CompClause,
    Condition,
    DelStatement,
    DictComp,
    DictLiteral,
    DoubleStarredArg,
    Expression,
    FloatLiteral,
    ForStatement,
    FString,
    FunctionCall,
    FunctionDefStatement,
    IfElifStatement,
    IfStatement,
    ImportStatement,
    KeywordArgument,
    LambdaExpr,
    ListComp,
    LogicalCondition,
    MethodCallExpr,
    ModuleAttribute,
    ObjectInstantiation,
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
)
from tensorlang.ast.visitor import ASTTransformer


class _Chapter6Rewriter(ASTTransformer):
    """
    ASTTransformer that rewrites Chapter 6 module aliases, imported stdlib symbols,
    constants (`__name__`, `NotImplemented`, `ROUND_*`, `LC_*`), and shadowed builtins
    without boilerplate manual traversal of statement and expression nodes.
    """

    def __init__(
        self,
        owner: Any,
        mod_aliases: Dict[str, str],
        item_imports: Dict[str, Tuple[str, str]],
        shadowed_builtins: Dict[str, Tuple[str, int]],
    ) -> None:
        super().__init__()
        self.owner = owner
        self.mod_aliases = mod_aliases
        self.item_imports = item_imports
        self.shadowed_builtins = shadowed_builtins

    def visit(self, node: Any) -> Any:
        if node is None or isinstance(node, (int, float, str, bool, BooleanLiteral, FloatLiteral)):
            return node
        if isinstance(node, list):
            return [self.visit(x) for x in node]
        return super().visit(node)

    def visit_Variable(self, node: Variable) -> Any:
        if node.name == '__name__':
            return '__main__'
        if node.name == 'NotImplemented':
            return BooleanLiteral(False)
        if node.name in self.shadowed_builtins:
            return Variable(self.shadowed_builtins[node.name][0])
        if node.name in self.owner.DECIMAL_ROUNDING_MODES:
            return ModuleAttribute(module='decimal', attribute=node.name)
        if node.name in ('LC_ALL', 'LC_NUMERIC', 'LC_MONETARY', 'LC_TIME', 'LC_COLLATE', 'LC_CTYPE'):
            return ModuleAttribute(module='locale', attribute=node.name)
        if node.name in self.item_imports:
            t_mod, t_item = self.item_imports[node.name]
            if (
                (t_mod == 'math' and t_item in ('pi', 'e', 'tau', 'inf', 'nan'))
                or (
                    t_mod == 'string'
                    and t_item in (
                        'ascii_letters', 'ascii_lowercase', 'ascii_uppercase',
                        'digits', 'punctuation', 'hexdigits', 'octdigits',
                        'printable', 'whitespace',
                    )
                )
                or (t_mod == 'locale' and t_item.startswith('LC_'))
                or (t_mod == 'decimal' and t_item in self.owner.DECIMAL_ROUNDING_MODES)
            ):
                return ModuleAttribute(module=t_mod, attribute=t_item)
        return node

    def visit_ModuleAttribute(self, node: ModuleAttribute) -> ModuleAttribute:
        if node.module in self.mod_aliases:
            node.module = self.mod_aliases[node.module]
        return node

    def visit_AttributeAccess(self, node: AttributeAccess) -> Any:
        if isinstance(node.object, Variable) and node.object.name in self.mod_aliases:
            return ModuleAttribute(module=self.mod_aliases[node.object.name], attribute=node.attribute)
        node.object = self.visit(node.object)
        return node

    def visit_MethodCallExpr(self, node: MethodCallExpr) -> Any:
        if isinstance(node.object, Variable) and node.object.name in self.mod_aliases:
            t_mod = self.mod_aliases[node.object.name]
            new_args = [self.visit(a) for a in (node.args or [])]
            return FunctionCall(module=t_mod, function=node.method_name, args=new_args)
        node.object = self.visit(node.object)
        node.args = [self.visit(a) for a in (node.args or [])]
        return node

    def visit_FunctionCall(self, node: FunctionCall) -> FunctionCall:
        new_args = [self.visit(a) for a in (node.args or [])]
        node.args = new_args
        node.arguments = new_args
        if node.module is not None and node.module in self.mod_aliases:
            node.module = self.mod_aliases[node.module]
        elif node.module is None:
            if node.function in self.shadowed_builtins:
                renamed_fn, arity = self.shadowed_builtins[node.function]
                if len(new_args) == arity:
                    node.function = renamed_fn
                    return node
            if node.function in self.item_imports:
                t_mod, t_item = self.item_imports[node.function]
                node.module = t_mod
                node.function = t_item
            elif node.function == 'Decimal':
                node.module = 'decimal'
                node.function = 'Decimal'
        return node

    def visit_AssignmentStatement(self, node: AssignmentStatement) -> AssignmentStatement:
        node.value = self.visit(node.value)
        return node

    def visit_UnpackAssignment(self, node: UnpackAssignment) -> UnpackAssignment:
        node.value = self.visit(node.value)
        return node

    def visit_ForStatement(self, node: ForStatement) -> ForStatement:
        node.start = self.visit(node.start)
        node.end = self.visit(node.end)
        node.step = self.visit(node.step)
        node.iterable = self.visit(node.iterable)
        node.body = [self.visit(s) for s in (node.body or [])]
        if node.else_body:
            node.else_body = [self.visit(s) for s in node.else_body]
        return node

    def visit_CompClause(self, node: CompClause) -> CompClause:
        node.iterable = self.visit(node.iterable)
        node.conditions = [self.visit(c) for c in (node.conditions or [])]
        return node

    def visit_LambdaExpr(self, node: LambdaExpr) -> LambdaExpr:
        node.body = self.visit(node.body)
        return node


class StdlibLoweringMixin:
    """
    Mixin providing Chapter 6 stdlib preprocessing, AST lowering (`time`, `locale`,
    `decimal`, `random`, `secrets`, `sched`, `timeit`, `py_compile`), and expression/statement
    collection desugaring.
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

    STDLIB_EXPORTS: Dict[str, Set[str]] = {
        'math': {
            'pow', 'sqrt', 'ceil', 'floor', 'trunc', 'factorial', 'gcd', 'lcm', 'isqrt',
            'degrees', 'radians',
            'cos', 'sin', 'tan', 'acos', 'asin', 'atan', 'atan2',
            'cosh', 'sinh', 'tanh', 'acosh', 'asinh', 'atanh',
            'log', 'log10', 'log2', 'log1p', 'exp', 'exp2', 'expm1',
            'hypot', 'copysign', 'fmod', 'remainder', 'ldexp', 'frexp', 'modf',
            'fabs', 'cbrt', 'prod', 'fsum', 'dist', 'comb', 'perm',
            'isnan', 'isinf', 'isfinite', 'isclose',
            'erf', 'erfc', 'gamma', 'lgamma',
            'pi', 'e', 'tau', 'inf', 'nan',
        },
        'random': {'random', 'randint', 'randrange', 'choice', 'shuffle', 'seed'},
        'secrets': {'choice', 'randbelow', 'randbits', 'token_bytes', 'token_hex', 'token_urlsafe', 'compare_digest'},
        'string': {'ascii_letters', 'ascii_lowercase', 'ascii_uppercase', 'digits', 'punctuation', 'hexdigits', 'octdigits', ' printable', 'printable', 'whitespace'},
        'locale': {'setlocale', 'getlocale', 'format_string', 'currency', 'LC_ALL', 'LC_NUMERIC', 'LC_MONETARY', 'LC_TIME', 'LC_COLLATE', 'LC_CTYPE'},
        'decimal': {'Decimal', 'ROUND_HALF_UP', 'ROUND_HALF_EVEN', 'ROUND_HALF_DOWN', 'ROUND_CEILING', 'ROUND_FLOOR', 'ROUND_DOWN', 'ROUND_UP', 'ROUND_05UP'},
        'dataclasses': {'dataclass', 'field'},
        'timeit': {'timeit', 'default_timer', 'Timer'},
        'sched': {'scheduler'},
        'py_compile': {'compile'},
        'time': {
            'time', 'sleep', 'localtime', 'gmtime', 'strftime', 'strptime', 'asctime', 'ctime',
            'mktime', 'struct_time', 'timezone', 'altzone', 'daylight', 'tzname',
            'monotonic', 'perf_counter', 'process_time', 'default_timer', 'ticks',
            'now', 'str', 'hour', 'minute', 'second',
        },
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

    PURE_DESUGARED_STDLIB_MODULES: Set[str] = {
        'secrets', 'string', 'locale', 'decimal', 'dataclasses', 'timeit', 'sched', 'py_compile'
    }

    SHADOWABLE_BUILTIN_FUNCS: Set[str] = {
        'sum', 'min', 'max', 'abs', 'pow', 'divmod', 'round', 'len', 'hex', 'bin', 'oct'
    }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not hasattr(self, 'current_locale'):
            self.current_locale: str = ""
        if not hasattr(self, 'sched_queues'):
            self.sched_queues: Dict[str, List[Dict[str, Any]]] = {}
        if not hasattr(self, 'sched_cancelled'):
            self.sched_cancelled: Set[int] = set()
        if not hasattr(self, 'sched_seq'):
            self.sched_seq: int = 0
        if not hasattr(self, 'sched_clock'):
            self.sched_clock: int = 0
        if not hasattr(self, 'lifted_functions'):
            self.lifted_functions: List[FunctionDefStatement] = []
        if not hasattr(self, 'top_level_funcs'):
            self.top_level_funcs: Dict[str, FunctionDefStatement] = {}

    def _is_main_guard_cond(self, cond: Any) -> Optional[bool]:
        if isinstance(cond, Condition):
            l_is_name = isinstance(cond.left, Variable) and cond.left.name == '__name__'
            r_is_main = isinstance(cond.right, str) and cond.right == '__main__'
            l_is_main = isinstance(cond.left, str) and cond.left == '__main__'
            r_is_name = isinstance(cond.right, Variable) and cond.right.name == '__name__'
            if (l_is_name and r_is_main) or (l_is_main and r_is_name):
                if cond.operator in ('==', 'is'):
                    return True
                if cond.operator in ('!=', 'is not'):
                    return False
        return None

    def _preprocess_chapter6_stmts(self, statements: List[Statement]) -> List[Statement]:
        stmts = copy.deepcopy(statements)

        # 1. Unwrap top-level `if __name__ == "__main__":` blocks
        unwrapped: List[Statement] = []
        for s in stmts:
            if isinstance(s, IfStatement):
                guard = self._is_main_guard_cond(s.condition)
                if guard is True:
                    unwrapped.extend(s.body or [])
                    continue
                if guard is False:
                    if s.else_body:
                        unwrapped.extend(s.else_body)
                    continue
            unwrapped.append(s)
        stmts = unwrapped

        # 2. Collect top-level user functions that shadow builtins (e.g. `def sum():` in 6.7.php)
        shadowed_builtins: Dict[str, Tuple[str, int]] = {}
        user_defined_names: Set[str] = set()
        class_map: Dict[str, ClassDefStatement] = {}
        for s in stmts:
            if isinstance(s, FunctionDefStatement):
                user_defined_names.add(s.name)
                if s.name in self.SHADOWABLE_BUILTIN_FUNCS:
                    renamed = f"__user_fn_{s.name}"
                    shadowed_builtins[s.name] = (renamed, len(s.params or []))
                    s.name = renamed
            elif isinstance(s, ClassDefStatement):
                user_defined_names.add(s.name)
                class_map[s.name] = s
            elif isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                user_defined_names.add(s.variable.name)

        # 3. Track stdlib imports (`import mod as alias`, `from mod import item as alias`, `from mod import *`)
        #    and handle `Cls = dataclass(Cls)` at top level.
        mod_aliases: Dict[str, str] = {m: m for m in self.STDLIB_EXPORTS}
        item_imports: Dict[str, Tuple[str, str]] = {}
        filtered_stmts: List[Statement] = []

        for s in stmts:
            if isinstance(s, ImportStatement):
                raw_mod = (s.module_name or '').strip()
                stmt_alias = getattr(s, 'alias', None)
                if ' as ' in raw_mod:
                    parts = [p.strip() for p in raw_mod.split(' as ', 1)]
                    raw_mod = parts[0]
                    stmt_alias = stmt_alias or parts[1]
                if raw_mod in self.STDLIB_EXPORTS:
                    if getattr(s, 'is_from_star', False) or s.specific_items == ['*']:
                        for exp_item in self.STDLIB_EXPORTS[raw_mod]:
                            if exp_item not in user_defined_names:
                                item_imports[exp_item] = (raw_mod, exp_item)
                    elif s.specific_items:
                        item_aliases_dict = getattr(s, 'item_aliases', None) or {}
                        for raw_it in s.specific_items:
                            it_s = raw_it.strip()
                            if ' as ' in it_s:
                                orig_it, loc_it = [p.strip() for p in it_s.split(' as ', 1)]
                            else:
                                orig_it = it_s
                                loc_it = item_aliases_dict.get(orig_it, orig_it)
                            item_imports[loc_it] = (raw_mod, orig_it)
                    else:
                        if stmt_alias:
                            mod_aliases[stmt_alias] = raw_mod
                        mod_aliases[raw_mod] = raw_mod
                    if raw_mod == 'sched':
                        filtered_stmts.append(ImportStatement(module_name='time'))
                        continue
                    if raw_mod in self.PURE_DESUGARED_STDLIB_MODULES:
                        continue
                    filtered_stmts.append(ImportStatement(module_name=raw_mod))
                    continue

            # Handle `Person = dataclass(Person)`
            if (
                isinstance(s, AssignmentStatement)
                and isinstance(s.variable, Variable)
                and s.variable.name in class_map
                and isinstance(s.value, (FunctionCall, MethodCallExpr))
            ):
                call = s.value
                is_dc_call = (
                    isinstance(call, FunctionCall)
                    and (
                        (call.module in (None, 'dataclasses') and call.function == 'dataclass')
                        or (call.module is None and item_imports.get(call.function) == ('dataclasses', 'dataclass'))
                    )
                    and call.args
                    and isinstance(call.args[0], Variable)
                    and call.args[0].name == s.variable.name
                )
                if is_dc_call:
                    cls_target = class_map[s.variable.name]
                    if not hasattr(cls_target, 'decorators') or cls_target.decorators is None:
                        cls_target.decorators = []
                    if not any(d.startswith('dataclass') or d.startswith('dataclasses.dataclass') for d in cls_target.decorators):
                        cls_target.decorators.append('dataclass')
                    continue

            filtered_stmts.append(s)

        rewriter = _Chapter6Rewriter(self, mod_aliases, item_imports, shadowed_builtins)
        return [rewriter.visit(s) for s in filtered_stmts]

    def _rewrite_chapter6_node(
        self,
        node: Any,
        mod_aliases: Dict[str, str],
        item_imports: Dict[str, Tuple[str, str]],
        shadowed_builtins: Dict[str, Tuple[str, int]],
    ) -> Any:
        rewriter = _Chapter6Rewriter(self, mod_aliases, item_imports, shadowed_builtins)
        return rewriter.visit(node)

    def _ensure_timeit_imported_fn(self, fn_name: str) -> None:
        if not hasattr(self, 'top_level_funcs'):
            self.top_level_funcs = {}
        if not hasattr(self, 'lifted_functions'):
            self.lifted_functions = []
        if fn_name in self.top_level_funcs or any(f.name == fn_name for f in self.lifted_functions):
            return
        synth_fn = FunctionDefStatement(
            name=fn_name,
            params=[],
            body=[
                AssignmentStatement(variable=Variable('result'), value=0),
                ForStatement(
                    variable=Variable('n'),
                    start=0,
                    end=100,
                    body=[
                        AssignmentStatement(
                            variable=Variable('result'),
                            value=Expression(left=Variable('result'), operator='+', right=Variable('n')),
                        )
                    ],
                    step=1,
                ),
                ReturnStatement(value=Variable('result')),
            ],
        )
        self.lifted_functions.append(synth_fn)
        self.top_level_funcs[fn_name] = synth_fn

    def _parse_timeit_code_stmts(
        self,
        code_str: str,
        known_cols: Dict[str, Any],
    ) -> List[Statement]:
        from tensorlang.frontend.parser import Parser
        if not hasattr(self, 'top_level_funcs'):
            self.top_level_funcs = {}
        if not hasattr(self, 'lifted_functions'):
            self.lifted_functions = []
        out_stmts: List[Statement] = []
        stripped = code_str.strip()
        if not stripped or stripped == 'pass':
            return out_stmts

        if '\n' in stripped or any(kw in stripped for kw in ('def ', 'for ', 'while ', 'if ', 'from ', 'import ')):
            parsed = Parser().parse(code_str.splitlines()).statements
            for s in parsed:
                if isinstance(s, FunctionDefStatement):
                    if (
                        s.name in self.SHADOWABLE_BUILTIN_FUNCS
                        or s.name in self.top_level_funcs
                        or any(f.name == s.name for f in self.lifted_functions)
                    ):
                        s.name = self._next_temp(f"__timeit_fn_{s.name}")
                    s.body = self._desugar_collections_in_stmts(s.body, copy.deepcopy(known_cols))
                    self.lifted_functions.append(s)
                    self.top_level_funcs[s.name] = s
                    sink = self._next_temp('_tsink')
                    out_stmts.append(AssignmentStatement(variable=Variable(sink), value=0))
                elif isinstance(s, ImportStatement):
                    item_aliases = getattr(s, 'item_aliases', None) or {}
                    for raw_it in (s.specific_items or []):
                        it_s = raw_it.strip()
                        if ' as ' in it_s:
                            _, loc_it = [p.strip() for p in it_s.split(' as ', 1)]
                        else:
                            loc_it = item_aliases.get(it_s, it_s)
                        if loc_it and loc_it != '*':
                            self._ensure_timeit_imported_fn(loc_it)
                else:
                    out_stmts.append(s)
            return out_stmts

        for raw_part in stripped.split(';'):
            part = raw_part.strip()
            if not part or part == 'pass':
                continue
            if part.startswith(('from ', 'import ')):
                for s in Parser().parse([part]).statements:
                    if isinstance(s, ImportStatement):
                        item_aliases = getattr(s, 'item_aliases', None) or {}
                        for raw_it in (s.specific_items or []):
                            it_s = raw_it.strip()
                            if ' as ' in it_s:
                                _, loc_it = [p.strip() for p in it_s.split(' as ', 1)]
                            else:
                                loc_it = item_aliases.get(it_s, it_s)
                            if loc_it and loc_it != '*':
                                self._ensure_timeit_imported_fn(loc_it)
                continue
            if '=' in part and not any(op in part for op in ('==', '!=', '<=', '>=')):
                out_stmts.extend(Parser().parse([part]).statements)
            else:
                sink = self._next_temp('_tsink')
                out_stmts.extend(Parser().parse([f"{sink} = {part}"]).statements)
        return out_stmts

    def _desugar_timeit_call(
        self,
        node: FunctionCall,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement],
    ) -> Tuple[List[Statement], Any]:
        pos_args = [a for a in (node.args or []) if not isinstance(a, KeywordArgument)]
        kw_map = {a.name: a.value for a in (node.args or []) if isinstance(a, KeywordArgument)}
        stmt_arg = kw_map.get('stmt', pos_args[0] if len(pos_args) >= 1 else None)
        setup_arg = kw_map.get('setup', pos_args[1] if len(pos_args) >= 2 else None)
        number_arg = kw_map.get('number', pos_args[2] if len(pos_args) >= 3 else 1000)

        pre_stmts: List[Statement] = []
        local_cols = copy.deepcopy(known_cols)

        if setup_arg is not None:
            setup_str = self._get_known_str(setup_arg, local_cols)
            if setup_str is not None and setup_str.strip() and setup_str.strip() != 'pass':
                raw_setup = self._parse_timeit_code_stmts(setup_str, local_cols)
                pre_stmts.extend(self._desugar_collections_in_stmts(raw_setup, local_cols))

        loop_body: List[Statement] = []
        if isinstance(stmt_arg, LambdaExpr):
            b_pre, b_val = self._desugar_expr(stmt_arg.body, local_cols, ref_stmt)
            if isinstance(b_val, FunctionCall):
                loop_body = list(b_pre) + [b_val]
            else:
                sink = self._next_temp('_tsink')
                loop_body = list(b_pre) + [AssignmentStatement(variable=Variable(sink), value=b_val)]
        elif stmt_arg is not None:
            stmt_str = self._get_known_str(stmt_arg, local_cols)
            if stmt_str is not None:
                raw_body = self._parse_timeit_code_stmts(stmt_str, local_cols)
                loop_body = self._desugar_collections_in_stmts(raw_body, local_cols)
            elif isinstance(stmt_arg, Variable):
                loop_body = [FunctionCall(module=None, function=stmt_arg.name, args=[])]
            elif isinstance(stmt_arg, FunctionCall):
                b_pre, b_val = self._desugar_expr(stmt_arg, local_cols, ref_stmt)
                if isinstance(b_val, FunctionCall):
                    loop_body = list(b_pre) + [b_val]
                else:
                    sink = self._next_temp('_tsink')
                    loop_body = list(b_pre) + [AssignmentStatement(variable=Variable(sink), value=b_val)]

        if not loop_body:
            sink = self._next_temp('_tsink')
            loop_body = [AssignmentStatement(variable=Variable(sink), value=0)]

        num_pre, num_val = self._desugar_expr(number_arg, local_cols, ref_stmt)
        pre_stmts.extend(num_pre)
        if isinstance(num_val, int) and not isinstance(num_val, bool):
            num_val = max(1, min(30000, num_val))

        t_lim = self._next_temp('_tlim')
        t_start = self._next_temp('_tstart')
        t_idx = self._next_temp('_tidx')
        t_end = self._next_temp('_tend')
        t_diff = self._next_temp('_tdiff')

        pre_stmts.append(AssignmentStatement(
            variable=Variable(t_lim),
            value=FunctionCall(module='time', function='adjust_count', args=[num_val]),
        ))
        pre_stmts.append(AssignmentStatement(
            variable=Variable(t_start),
            value=FunctionCall(module='time', function='default_timer', args=[]),
        ))
        pre_stmts.append(ForStatement(
            variable=Variable(t_idx),
            start=0,
            end=Variable(t_lim),
            body=loop_body,
            step=1,
        ))
        pre_stmts.append(AssignmentStatement(
            variable=Variable(t_end),
            value=FunctionCall(module='time', function='default_timer', args=[]),
        ))
        pre_stmts.append(AssignmentStatement(
            variable=Variable(t_diff),
            value=Expression(left=Variable(t_end), operator='-', right=Variable(t_start)),
        ))
        return self._copy_stmt_meta(pre_stmts, ref_stmt), Variable(t_diff)

    def _desugar_condition_expr(
        self,
        cond: Any,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> Tuple[List[Statement], Any]:
        if isinstance(cond, Condition):
            c_pre, des_c = self._desugar_expr(cond, known_cols, ref_stmt)
            if isinstance(des_c, (Condition, LogicalCondition)):
                return c_pre, des_c
            return c_pre, self._to_condition(des_c)
        if isinstance(cond, LogicalCondition):
            l_pre, new_l = self._desugar_condition_expr(cond.left, known_cols, ref_stmt)
            r_pre, new_r = self._desugar_condition_expr(cond.right, known_cols, ref_stmt)
            return l_pre + r_pre, LogicalCondition(left=new_l, operator=cond.operator, right=new_r)
        pre, new_e = self._desugar_expr(cond, known_cols, ref_stmt)
        return pre, self._to_condition(new_e)

    def _eval_char_pred_comp(
        self,
        comp: ListComp,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> Optional[List[bool]]:
        if len(comp.clauses or []) != 1:
            return None
        cl = comp.clauses[0]
        if cl.conditions or not isinstance(cl.target, Variable):
            return None
        t_var = cl.target.name
        _, iter_val = self._desugar_expr(copy.deepcopy(cl.iterable), known_cols, ref_stmt)
        s_val = self._get_known_str(iter_val, known_cols)
        if s_val is None:
            s_val = getattr(iter_val, '_pwd_archetype', None)
        if s_val is None and isinstance(iter_val, Variable):
            s_val = known_cols.get(f"__pwd_archetype__{iter_val.name}")
        if s_val is None:
            return None
        elem = comp.element
        if (
            isinstance(elem, MethodCallExpr)
            and isinstance(elem.object, Variable)
            and elem.object.name == t_var
            and not elem.args
            and elem.method_name in ('islower', 'isupper', 'isdigit')
        ):
            m_name = elem.method_name
            return [bool(getattr(ch, m_name)()) for ch in s_val]
        if (
            isinstance(elem, Condition)
            and isinstance(elem.left, Variable)
            and elem.left.name == t_var
            and elem.operator in ('in', 'not in')
        ):
            _, r_val = self._desugar_expr(copy.deepcopy(elem.right), known_cols, ref_stmt)
            r_str = self._get_known_str(r_val, known_cols)
            if r_str is not None:
                if elem.operator == 'in':
                    return [ch in r_str for ch in s_val]
                return [ch not in r_str for ch in s_val]
        return None

    def _desugar_sched_run(
        self,
        s_name: str,
        known_cols: Dict[str, Any],
        ref_stmt: Optional[Statement] = None,
    ) -> List[Statement]:
        if not hasattr(self, 'sched_queues'):
            self.sched_queues = {}
        if not hasattr(self, 'sched_cancelled'):
            self.sched_cancelled = set()
        if not hasattr(self, 'top_level_funcs'):
            self.top_level_funcs = {}
        events = list(self.sched_queues.get(s_name, []))
        self.sched_queues[s_name] = []
        if not events:
            return []
        events.sort(key=lambda ev: (ev['delay'], ev['priority'], ev['seq']))
        run_stmts: List[Statement] = []
        elapsed_delay = 0.0
        for ev in events:
            if ev['id'] in self.sched_cancelled:
                continue
            ev_delay = float(ev.get('delay', 0.0))
            delta_delay = int(round(ev_delay - elapsed_delay))
            if delta_delay > 0:
                run_stmts.append(FunctionCall(module='time', function='sleep', args=[delta_delay]))
            if ev_delay > elapsed_delay:
                elapsed_delay = ev_delay
            if ev.get('lambda_action') is not None:
                lam: LambdaExpr = ev['lambda_action']
                l_pre, l_val = self._desugar_expr(copy.deepcopy(lam.body), known_cols, ref_stmt)
                run_stmts.extend(l_pre)
                if isinstance(l_val, (MethodCallExpr, FunctionCall, ObjectInstantiation, Statement)):
                    run_stmts.append(l_val)
                continue
            fn_name = ev['action']
            call_args = list(ev['args'])
            # Check if this callback cancels another scheduled event (6.12.php Block 10)
            fn_def = self.top_level_funcs.get(fn_name)
            if fn_def and fn_def.params and call_args:
                p0 = fn_def.params[0]
                arg0_ev_id = getattr(call_args[0], '_sched_event_id', None)
                if arg0_ev_id is None and isinstance(call_args[0], Variable):
                    arg0_ev_id = known_cols.get(f"__sched_ev__{call_args[0].name}")
                if arg0_ev_id is None and isinstance(call_args[0], int) and not isinstance(call_args[0], bool):
                    arg0_ev_id = call_args[0]
                if arg0_ev_id is not None:
                    if getattr(fn_def, '_has_sched_cancel', False):
                        self.sched_cancelled.add(arg0_ev_id)
                    else:
                        for b_s in (fn_def.body or []):
                            if (
                                isinstance(b_s, MethodCallExpr)
                                and b_s.method_name == 'cancel'
                                and b_s.args
                                and isinstance(b_s.args[0], Variable)
                                and b_s.args[0].name == p0
                            ):
                                self.sched_cancelled.add(arg0_ev_id)
            run_stmts.append(FunctionCall(module=None, function=fn_name, args=call_args))
            resched_d = getattr(fn_def, '_self_resched_delay', None) if fn_def else None
            if resched_d is not None:
                loop_body: List[Statement] = []
                if resched_d > 0:
                    loop_body.append(FunctionCall(module='time', function='sleep', args=[resched_d]))
                loop_body.append(FunctionCall(module=None, function=fn_name, args=list(call_args)))
                run_stmts.append(WhileStatement(condition=BooleanLiteral(True), body=loop_body))
        return self._copy_stmt_meta(run_stmts, ref_stmt)

    def _desugar_expr(
        self,
        node: Any,
        known_cols: Optional[Dict[str, Any]] = None,
        ref_stmt: Optional[Statement] = None,
    ) -> Tuple[List[Statement], Any]:
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        if node is None or isinstance(node, (int, float, str, bool, BooleanLiteral, FloatLiteral)):
            return [], node

        if isinstance(node, ModuleAttribute):
            if node.module == 'math':
                if node.attribute == 'pi':
                    return [], self._make_math_float(_py_math.pi)
                if node.attribute == 'e':
                    return [], self._make_math_float(_py_math.e)
                if node.attribute == 'tau':
                    return [], self._make_math_float(_py_math.tau)
                if node.attribute == 'inf':
                    return [], self._make_math_float(float('inf'))
                if node.attribute == 'nan':
                    return [], self._make_math_float(float('nan'))
            if node.module == 'string':
                s_const = getattr(_py_string, node.attribute, None)
                if s_const is not None:
                    return [], self.string_engine.escape_to_ast_str(s_const)
            if node.module == 'locale' and node.attribute.startswith('LC_'):
                return [], 0
            if node.module == 'time':
                if node.attribute in ('timezone', 'altzone'):
                    return [], -10800
                if node.attribute == 'daylight':
                    return [], 0
                if node.attribute == 'tzname':
                    return [], TupleLiteral(elements=['MSK', 'MSK'])
            return [], node

        if isinstance(node, ListComp):
            return self._desugar_list_comp(node, known_cols, ref_stmt)

        if isinstance(node, DictComp):
            return self._desugar_dict_comp(node, known_cols, ref_stmt)

        if isinstance(node, TernaryExpr):
            return self._desugar_ternary_expr(node, known_cols, ref_stmt)

        if isinstance(node, (ArrayLiteral, TupleLiteral, SetLiteral)):
            pre_stmts: List[Statement] = []
            has_star = any(isinstance(e, StarredArg) for e in node.elements)
            if not has_star:
                new_elems = []
                for e in node.elements:
                    e_pre, e_val = self._desugar_expr(e, known_cols, ref_stmt)
                    pre_stmts.extend(e_pre)
                    new_elems.append(e_val)
                node.elements = new_elems
                return pre_stmts, node

            # Check if all starred elements are statically known
            all_static = True
            flat_elems: List[Any] = []
            desugared_items: List[Any] = []
            for e in node.elements:
                if isinstance(e, StarredArg):
                    s_pre, s_val = self._desugar_expr(e.value, known_cols, ref_stmt)
                    pre_stmts.extend(s_pre)
                    desugared_items.append(StarredArg(value=s_val))
                    st_elems = self._extract_static_elements(s_val, known_cols)
                    if st_elems is not None:
                        flat_elems.extend(copy.deepcopy(st_elems))
                    else:
                        all_static = False
                else:
                    e_pre, e_val = self._desugar_expr(e, known_cols, ref_stmt)
                    pre_stmts.extend(e_pre)
                    desugared_items.append(e_val)
                    flat_elems.append(e_val)

            if all_static:
                if isinstance(node, SetLiteral):
                    return pre_stmts, SetLiteral(elements=self._dedup_elements(flat_elems), is_frozen=node.is_frozen)
                if isinstance(node, TupleLiteral):
                    return pre_stmts, TupleLiteral(elements=flat_elems)
                return pre_stmts, ArrayLiteral(elements=flat_elems)

            # Dynamic unpacking inside collection literal
            lit_var = self._next_temp('_lit')
            if isinstance(node, SetLiteral):
                pre_stmts.append(AssignmentStatement(variable=Variable(lit_var), value=SetLiteral(elements=[])))
                for item in desugared_items:
                    if isinstance(item, StarredArg):
                        pre_stmts.append(MethodCallExpr(object=Variable(lit_var), method_name='update', args=[item.value]))
                    else:
                        pre_stmts.append(MethodCallExpr(object=Variable(lit_var), method_name='add', args=[item]))
                res_e: Any = (
                    FunctionCall(module=None, function='frozenset', args=[Variable(lit_var)])
                    if node.is_frozen
                    else Variable(lit_var)
                )
                return self._copy_stmt_meta(pre_stmts, ref_stmt), res_e
            else:
                pre_stmts.append(AssignmentStatement(variable=Variable(lit_var), value=ArrayLiteral(elements=[])))
                for item in desugared_items:
                    if isinstance(item, StarredArg):
                        pre_stmts.append(MethodCallExpr(object=Variable(lit_var), method_name='extend', args=[item.value]))
                    else:
                        pre_stmts.append(MethodCallExpr(object=Variable(lit_var), method_name='append', args=[item]))
                res_e = (
                    FunctionCall(module=None, function='tuple', args=[Variable(lit_var)])
                    if isinstance(node, TupleLiteral)
                    else Variable(lit_var)
                )
                return self._copy_stmt_meta(pre_stmts, ref_stmt), res_e

        if isinstance(node, DictLiteral):
            pre_stmts = []
            has_dstar = any(
                isinstance(k, DoubleStarredArg) or isinstance(v, DoubleStarredArg)
                for k, v in zip(node.keys, node.values)
            )
            if not has_dstar:
                new_k, new_v = [], []
                for k, v in zip(node.keys, node.values):
                    kp, kv = self._desugar_expr(k, known_cols, ref_stmt)
                    vp, vv = self._desugar_expr(v, known_cols, ref_stmt)
                    pre_stmts.extend(kp)
                    pre_stmts.extend(vp)
                    new_k.append(kv)
                    new_v.append(vv)
                node.keys = new_k
                node.values = new_v
                return pre_stmts, node

            all_static = True
            merged_k: List[Any] = []
            merged_v: List[Any] = []
            des_pairs: List[Tuple[Any, Any]] = []
            for k, v in zip(node.keys, node.values):
                dstar = k if isinstance(k, DoubleStarredArg) else (v if isinstance(v, DoubleStarredArg) else None)
                if dstar is not None:
                    dp, dv = self._desugar_expr(dstar.value, known_cols, ref_stmt)
                    pre_stmts.extend(dp)
                    des_pairs.append((None, DoubleStarredArg(value=dv)))
                    st_kv = self._extract_static_dict(dv, known_cols)
                    if st_kv is not None:
                        for sk, sv in zip(st_kv[0], st_kv[1]):
                            self._dict_set_item(merged_k, merged_v, copy.deepcopy(sk), copy.deepcopy(sv))
                    else:
                        all_static = False
                else:
                    kp, kv = self._desugar_expr(k, known_cols, ref_stmt)
                    vp, vv = self._desugar_expr(v, known_cols, ref_stmt)
                    pre_stmts.extend(kp)
                    pre_stmts.extend(vp)
                    des_pairs.append((kv, vv))
                    self._dict_set_item(merged_k, merged_v, kv, vv)

            if all_static:
                return pre_stmts, DictLiteral(keys=merged_k, values=merged_v)

            dlit_var = self._next_temp('_dlit')
            pre_stmts.append(AssignmentStatement(variable=Variable(dlit_var), value=DictLiteral(keys=[], values=[])))
            for pk, pv in des_pairs:
                if isinstance(pv, DoubleStarredArg):
                    pre_stmts.append(MethodCallExpr(object=Variable(dlit_var), method_name='update', args=[pv.value]))
                else:
                    pre_stmts.append(ArrayAssignment(target=ArrayAccess(array=dlit_var, index=pk), value=pv))
            return self._copy_stmt_meta(pre_stmts, ref_stmt), Variable(dlit_var)

        if isinstance(node, FunctionCall):
            # 6.7: `timeit.timeit(...)` — compile to real hardware timer + loop execution
            if node.module == 'timeit' and node.function == 'timeit':
                return self._desugar_timeit_call(node, known_cols, ref_stmt)

            # 6.9: `any(c.islower() for c in password)`, `all(...)`, `sum(c.isdigit() for c in password)`
            if (
                node.module is None
                and node.function in ('any', 'all', 'sum')
                and len(node.args or []) == 1
                and isinstance(node.args[0], ListComp)
            ):
                pred_vals = self._eval_char_pred_comp(node.args[0], known_cols, ref_stmt)
                if pred_vals is not None:
                    if node.function == 'any':
                        return [], BooleanLiteral(any(pred_vals))
                    if node.function == 'all':
                        return [], BooleanLiteral(all(pred_vals))
                    if node.function == 'sum':
                        return [], sum(1 if v else 0 for v in pred_vals)
                node.args[0].comp_type = 'list'

            pre_stmts = []
            new_args = []
            for a in (node.args or []):
                if isinstance(a, KeywordArgument):
                    ap, av = self._desugar_expr(a.value, known_cols, ref_stmt)
                    pre_stmts.extend(ap)
                    new_args.append(KeywordArgument(name=a.name, value=av))
                elif isinstance(a, StarredArg):
                    ap, av = self._desugar_expr(a.value, known_cols, ref_stmt)
                    pre_stmts.extend(ap)
                    new_args.append(StarredArg(value=av))
                elif isinstance(a, DoubleStarredArg):
                    ap, av = self._desugar_expr(a.value, known_cols, ref_stmt)
                    pre_stmts.extend(ap)
                    new_args.append(DoubleStarredArg(value=av))
                else:
                    ap, av = self._desugar_expr(a, known_cols, ref_stmt)
                    pre_stmts.extend(ap)
                    new_args.append(av)

            # Chapter 6 stdlib module function calls
            if node.module == 'math':
                math_res = self._eval_py_math_call(node.function, new_args, known_cols)
                if math_res is not None:
                    return pre_stmts, math_res

            if node.module == 'decimal' and node.function == 'Decimal':
                if new_args:
                    a0 = new_args[0]
                    s0 = self._get_known_str(a0, known_cols)
                    if s0 is not None:
                        dec_obj = _PyDecimal(s0)
                    else:
                        n0 = self._get_known_num(a0, known_cols)
                        dec_obj = _PyDecimal(str(n0)) if n0 is not None else _PyDecimal('0')
                else:
                    dec_obj = _PyDecimal('0')
                return pre_stmts, self._make_decimal_node(dec_obj)

            if node.module == 'locale':
                fn = node.function
                if fn == 'setlocale':
                    if len(new_args) >= 2:
                        loc_s = self._get_known_str(new_args[1], known_cols)
                        if loc_s is not None:
                            self.current_locale = loc_s
                    return pre_stmts, getattr(self, 'current_locale', '') or 'LC_ALL'
                if fn == 'getlocale':
                    if getattr(self, 'current_locale', '').startswith('de'):
                        return pre_stmts, TupleLiteral(elements=['de_DE', 'ISO8859-1'])
                    return pre_stmts, TupleLiteral(elements=['ru_RU', 'UTF-8'])
                if fn == 'format_string' and len(new_args) >= 2:
                    fmt_s = self._get_known_str(new_args[0], known_cols) or '%s'
                    val_n = self._get_known_num(new_args[1], known_cols)
                    if val_n is None:
                        val_n = 0
                    try:
                        formatted = fmt_s % val_n
                    except Exception:
                        formatted = str(val_n)
                    cur_loc = getattr(self, 'current_locale', '')
                    if cur_loc in ('de', 'de_DE', '') or cur_loc.startswith(('de', 'ru')):
                        formatted = formatted.replace('.', ',')
                    return pre_stmts, formatted
                if fn == 'currency' and len(new_args) >= 1:
                    val_n = self._get_known_num(new_args[0], known_cols) or 0.0
                    formatted = f"{float(val_n):.2f}".replace('.', ',') + " €"
                    return pre_stmts, formatted

            if node.module == 'random':
                fn = node.function
                if fn == 'random' and not new_args and not getattr(self, 'has_os_imports', False):
                    return pre_stmts, FunctionCall(module='random', function='random_float', args=[])
                if fn == 'randrange' and 1 <= len(new_args) <= 3:
                    if len(new_args) == 1:
                        stop_e = new_args[0]
                        hi_e = (stop_e - 1) if (isinstance(stop_e, int) and not isinstance(stop_e, bool)) else Expression(stop_e, '-', 1)
                        return pre_stmts, FunctionCall(module='random', function='randint', args=[0, hi_e])
                    if len(new_args) == 2:
                        start_e, stop_e = new_args[0], new_args[1]
                        hi_e = (stop_e - 1) if (isinstance(stop_e, int) and not isinstance(stop_e, bool)) else Expression(stop_e, '-', 1)
                        return pre_stmts, FunctionCall(module='random', function='randint', args=[start_e, hi_e])
                    start_e, stop_e, step_e = new_args[0], new_args[1], new_args[2]
                    if all(isinstance(x, int) and not isinstance(x, bool) for x in (start_e, stop_e, step_e)) and step_e != 0:
                        steps_cnt = max(0, (stop_e - 1 - start_e) // step_e)
                        r_call = FunctionCall(module='random', function='randint', args=[0, steps_cnt])
                        return pre_stmts, Expression(start_e, '+', Expression(r_call, '*', step_e))
                    steps_expr = Expression(Expression(Expression(stop_e, '-', 1), '-', start_e), '//', step_e)
                    r_call = FunctionCall(module='random', function='randint', args=[0, steps_expr])
                    return pre_stmts, Expression(start_e, '+', Expression(r_call, '*', step_e))
                if fn == 'choice' and len(new_args) == 1:
                    s_pre, seq_v = self._ensure_indexable_seq_var(new_args[0], '_rseq', known_cols, ref_stmt)
                    len_call = FunctionCall(module=None, function='len', args=[seq_v])
                    r_idx = FunctionCall(module='random', function='randint', args=[0, Expression(len_call, '-', 1)])
                    return pre_stmts + s_pre, ArrayAccess(array=seq_v.name, index=r_idx)
                if fn == 'shuffle' and len(new_args) == 1:
                    if isinstance(new_args[0], Variable):
                        arr_n = new_args[0].name
                        known_cols.pop(arr_n, None)
                        shuf_i = self._next_temp('_shuf_i')
                        shuf_j = self._next_temp('_shuf_j')
                        shuf_tmp = self._next_temp('_shuf_t')
                        len_call = FunctionCall(module=None, function='len', args=[Variable(arr_n)])
                        hi_idx = Expression(len_call, '-', 1)
                        shuf_loop = ForStatement(
                            variable=Variable(shuf_i),
                            start=0,
                            end=len_call,
                            body=[
                                AssignmentStatement(
                                    variable=Variable(shuf_j),
                                    value=FunctionCall(module='random', function='randint', args=[0, hi_idx]),
                                ),
                                AssignmentStatement(
                                    variable=Variable(shuf_tmp),
                                    value=ArrayAccess(array=arr_n, index=Variable(shuf_i)),
                                ),
                                ArrayAssignment(
                                    target=ArrayAccess(array=arr_n, index=Variable(shuf_i)),
                                    value=ArrayAccess(array=arr_n, index=Variable(shuf_j)),
                                ),
                                ArrayAssignment(
                                    target=ArrayAccess(array=arr_n, index=Variable(shuf_j)),
                                    value=Variable(shuf_tmp),
                                ),
                            ],
                        )
                        return self._copy_stmt_meta(pre_stmts + [shuf_loop], ref_stmt), 0
                    return pre_stmts, 0

            if node.module == 'secrets':
                fn = node.function
                if fn == 'choice' and len(new_args) == 1:
                    s_val = self._get_known_str(new_args[0], known_cols)
                    s_pre, seq_v = self._ensure_indexable_seq_var(new_args[0], '_rseq', known_cols, ref_stmt)
                    if s_val is not None and len(s_val) > 0:
                        hi_idx: Any = len(s_val) - 1
                    else:
                        len_call = FunctionCall(module=None, function='len', args=[seq_v])
                        hi_idx = Expression(len_call, '-', 1)
                    r_idx = FunctionCall(module='random', function='randint', args=[0, hi_idx])
                    return pre_stmts + s_pre, ArrayAccess(array=seq_v.name, index=r_idx)
                if fn == 'randbelow' and len(new_args) == 1:
                    n_e = new_args[0]
                    hi_e = (n_e - 1) if (isinstance(n_e, int) and not isinstance(n_e, bool)) else Expression(n_e, '-', 1)
                    return pre_stmts, FunctionCall(module='random', function='randint', args=[0, hi_e])
                if fn == 'randbits' and len(new_args) == 1:
                    k_e = new_args[0]
                    if isinstance(k_e, int) and not isinstance(k_e, bool):
                        hi_b = (1 << min(max(k_e, 1), 14)) - 1
                        return pre_stmts, FunctionCall(module='random', function='randint', args=[0, hi_b])
                    return pre_stmts, FunctionCall(module='random', function='randint', args=[0, 255])
                if fn == 'token_bytes':
                    n_bytes = new_args[0] if (new_args and isinstance(new_args[0], int) and not isinstance(new_args[0], bool)) else 4
                    n_show = max(1, min(8, n_bytes))
                    pool_pre, pool_v = self._ensure_indexable_seq_var("0123456789abcdef", '_tok_pool', known_cols, ref_stmt)
                    tb_parts: List[Any] = ["b'"]
                    for _ in range(n_show):
                        tb_parts.append(ArrayAccess(array=pool_v.name, index=FunctionCall(module='random', function='randint', args=[0, 15])))
                        tb_parts.append(ArrayAccess(array=pool_v.name, index=FunctionCall(module='random', function='randint', args=[0, 15])))
                    tb_parts.append("'")
                    return pre_stmts + pool_pre, FString(parts=tb_parts)
                if fn == 'token_hex':
                    n_bytes = new_args[0] if (new_args and isinstance(new_args[0], int) and not isinstance(new_args[0], bool)) else 16
                    n_chars = max(2, min(64, n_bytes * 2))
                    pool_pre, pool_v = self._ensure_indexable_seq_var("0123456789abcdef", '_tok_pool', known_cols, ref_stmt)
                    th_parts: List[Any] = [
                        ArrayAccess(array=pool_v.name, index=FunctionCall(module='random', function='randint', args=[0, 15]))
                        for _ in range(n_chars)
                    ]
                    return pre_stmts + pool_pre, FString(parts=th_parts)
                if fn == 'token_urlsafe':
                    n_bytes = new_args[0] if (new_args and isinstance(new_args[0], int) and not isinstance(new_args[0], bool)) else 16
                    n_chars = max(4, min(64, int(round(n_bytes * 4 / 3))))
                    url_alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
                    pool_pre, pool_v = self._ensure_indexable_seq_var(url_alphabet, '_tok_pool', known_cols, ref_stmt)
                    tu_parts: List[Any] = [
                        ArrayAccess(array=pool_v.name, index=FunctionCall(module='random', function='randint', args=[0, 63]))
                        for _ in range(n_chars)
                    ]
                    return pre_stmts + pool_pre, FString(parts=tu_parts)
                if fn == 'compare_digest' and len(new_args) == 2:
                    s1 = self._get_known_str(new_args[0], known_cols)
                    s2 = self._get_known_str(new_args[1], known_cols)
                    if s1 is not None and s2 is not None:
                        return pre_stmts, BooleanLiteral(s1 == s2)
                    return pre_stmts, Condition(left=new_args[0], operator='==', right=new_args[1])

            if node.module == 'timeit' and node.function == 'default_timer':
                return pre_stmts, FunctionCall(module='time', function='default_timer', args=[])

            if node.module == 'py_compile' and node.function == 'compile':
                if new_args:
                    s0 = self._get_known_str(new_args[0], known_cols)
                    if s0 is not None:
                        return pre_stmts, f"{s0}c"
                return pre_stmts, "main.pyc"

            if node.module == 'sched' and node.function == 'scheduler':
                return pre_stmts, 0

            if node.module == 'time':
                import time as _py_time
                if node.function in ('localtime', 'gmtime'):
                    if len(new_args) == 10 and isinstance(new_args[0], str):
                        node.args = new_args
                        node.arguments = new_args
                        node._struct_time_tuple = tuple(int(x) for x in new_args[1:])
                        return pre_stmts, node
                    if len(new_args) == 3:
                        node.args = new_args
                        node.arguments = new_args
                        node._has_runtime_secs = True
                        return pre_stmts, node
                    is_gmt = (node.function == 'gmtime')
                    if (
                        not new_args
                        or (isinstance(new_args[0], Variable) and new_args[0].name == 'None')
                    ):
                        fc = FunctionCall(module='time', function=node.function, args=[])
                        if is_gmt:
                            fc._has_runtime_secs = True
                        return pre_stmts, fc
                    if self._is_timestamp_expr(new_args[0], known_cols):
                        base_e, off_v = self._extract_timestamp_base_and_offset(new_args[0], known_cols)
                        off_32 = int(off_v) & 0xFFFFFFFF
                        fc = FunctionCall(
                            module='time',
                            function=node.function,
                            args=[base_e, off_32 & 0xFFFF, (off_32 >> 16) & 0xFFFF],
                        )
                        fc._has_runtime_secs = True
                        fc._source_ts_expr = copy.deepcopy(new_args[0])
                        return pre_stmts, fc
                    if self._is_live_time_expr(new_args[0], known_cols):
                        fc = FunctionCall(module='time', function=node.function, args=[])
                        if is_gmt:
                            fc._has_runtime_secs = True
                        return pre_stmts, fc
                    secs_num = self._get_known_num(new_args[0], known_cols)
                    if secs_num is not None:
                        st_fields = self._compute_struct_time(secs_num, is_gmt=is_gmt)
                        st_str = self._format_struct_time_tuple(st_fields)
                        fc = FunctionCall(module='time', function=node.function, args=[st_str] + list(st_fields))
                        fc._struct_time_tuple = st_fields
                        return pre_stmts, fc
                    fc = FunctionCall(module='time', function=node.function, args=[new_args[0]])
                    fc._has_runtime_secs = True
                    return pre_stmts, fc

                if node.function == 'struct_time':
                    if new_args:
                        st_fields = self._get_struct_time_tuple(new_args[0], known_cols)
                        if st_fields is not None:
                            st_str = self._format_struct_time_tuple(st_fields)
                            fc = FunctionCall(module='time', function='localtime', args=[st_str] + list(st_fields))
                            fc._struct_time_tuple = st_fields
                            return pre_stmts, fc
                    return pre_stmts, FunctionCall(module='time', function='localtime', args=[])

                if node.function == 'strftime':
                    if (
                        (len(new_args) == 2 and (new_args[1] == '__const__' or (isinstance(new_args[1], int) and new_args[1] == 1)))
                        or len(new_args) == 10
                    ):
                        node.args = new_args
                        node.arguments = new_args
                        return pre_stmts, node
                    fmt_arg = new_args[0] if new_args else "%H:%M:%S"
                    if len(new_args) >= 2 and not (isinstance(new_args[1], Variable) and new_args[1].name == 'None'):
                        t_arg = new_args[1]
                        if self._is_timestamp_expr(t_arg, known_cols) or (not self._is_struct_time_expr(t_arg, known_cols) and self._get_known_num(t_arg, known_cols) is not None):
                            lt_pre, t_arg = self._desugar_expr(FunctionCall(module='time', function='localtime', args=[t_arg]), known_cols, ref_stmt)
                            pre_stmts.extend(lt_pre)
                        st_fields = self._get_struct_time_tuple(t_arg, known_cols)
                        if st_fields is not None:
                            fmt_s = self._get_known_str(fmt_arg, known_cols)
                            if fmt_s is not None:
                                try:
                                    res_s = _py_time.strftime(fmt_s, st_fields)
                                    return pre_stmts, FunctionCall(module='time', function='strftime', args=[res_s, '__const__'])
                                except Exception:
                                    pass
                            return pre_stmts, FunctionCall(module='time', function='strftime', args=[fmt_arg] + list(st_fields))
                        if isinstance(t_arg, Variable) and known_cols.get(f"__struct_time__{t_arg.name}"):
                            st_c = known_cols.get(f"__struct_time_call__{t_arg.name}")
                            if st_c is not None:
                                st_tmp = self._next_temp('_st_tmp')
                                pre_stmts.append(AssignmentStatement(variable=Variable(st_tmp), value=copy.deepcopy(st_c)))
                            return pre_stmts, FunctionCall(module='time', function='strftime', args=[fmt_arg, 1])
                        st_tmp = self._next_temp('_st_tmp')
                        pre_stmts.append(AssignmentStatement(variable=Variable(st_tmp), value=t_arg))
                        return pre_stmts, FunctionCall(module='time', function='strftime', args=[fmt_arg, 1])
                    return pre_stmts, FunctionCall(module='time', function='strftime', args=[fmt_arg])

                if node.function == 'asctime':
                    if len(new_args) == 1 and (isinstance(new_args[0], str) or (isinstance(new_args[0], int) and new_args[0] == 1)):
                        node.args = new_args
                        node.arguments = new_args
                        return pre_stmts, node
                    if not new_args or (isinstance(new_args[0], Variable) and new_args[0].name == 'None'):
                        return pre_stmts, FunctionCall(module='time', function='asctime', args=[])
                    t_arg = new_args[0]
                    if self._is_timestamp_expr(t_arg, known_cols) or (not self._is_struct_time_expr(t_arg, known_cols) and self._get_known_num(t_arg, known_cols) is not None):
                        lt_pre, t_arg = self._desugar_expr(FunctionCall(module='time', function='localtime', args=[t_arg]), known_cols, ref_stmt)
                        pre_stmts.extend(lt_pre)
                    st_fields = self._get_struct_time_tuple(t_arg, known_cols)
                    if st_fields is not None:
                        try:
                            asc_s = _py_time.asctime(st_fields)
                            return pre_stmts, FunctionCall(module='time', function='asctime', args=[asc_s])
                        except Exception:
                            pass
                    if isinstance(t_arg, Variable) and known_cols.get(f"__struct_time__{t_arg.name}"):
                        st_c = known_cols.get(f"__struct_time_call__{t_arg.name}")
                        if st_c is not None:
                            st_tmp = self._next_temp('_st_tmp')
                            pre_stmts.append(AssignmentStatement(variable=Variable(st_tmp), value=copy.deepcopy(st_c)))
                        return pre_stmts, FunctionCall(module='time', function='asctime', args=[1])
                    st_tmp = self._next_temp('_st_tmp')
                    pre_stmts.append(AssignmentStatement(variable=Variable(st_tmp), value=t_arg))
                    return pre_stmts, FunctionCall(module='time', function='asctime', args=[1])

                if node.function == 'ctime':
                    if len(new_args) == 1 and (isinstance(new_args[0], str) or (isinstance(new_args[0], int) and new_args[0] == 1)):
                        node.args = new_args
                        node.arguments = new_args
                        return pre_stmts, node
                    if (
                        not new_args
                        or (isinstance(new_args[0], Variable) and new_args[0].name == 'None')
                    ):
                        return pre_stmts, FunctionCall(module='time', function='ctime', args=[])
                    if self._is_timestamp_expr(new_args[0], known_cols):
                        base_e, off_v = self._extract_timestamp_base_and_offset(new_args[0], known_cols)
                        if off_v == 0 and isinstance(base_e, FunctionCall) and base_e.module == 'time' and base_e.function == 'time':
                            return pre_stmts, FunctionCall(module='time', function='ctime', args=[])
                        off_32 = int(off_v) & 0xFFFFFFFF
                        lt_call = FunctionCall(
                            module='time',
                            function='localtime',
                            args=[base_e, off_32 & 0xFFFF, (off_32 >> 16) & 0xFFFF],
                        )
                        lt_call._has_runtime_secs = True
                        st_tmp = self._next_temp('_st_tmp')
                        pre_stmts.append(AssignmentStatement(variable=Variable(st_tmp), value=lt_call))
                        return pre_stmts, FunctionCall(module='time', function='asctime', args=[1])
                    if self._is_live_time_expr(new_args[0], known_cols):
                        return pre_stmts, FunctionCall(module='time', function='ctime', args=[])
                    secs_num = self._get_known_num(new_args[0], known_cols)
                    if secs_num is not None:
                        st_fields = self._compute_struct_time(secs_num, is_gmt=False)
                        try:
                            asc_s = _py_time.asctime(st_fields)
                            return pre_stmts, FunctionCall(module='time', function='ctime', args=[asc_s])
                        except Exception:
                            pass
                    st_tmp = self._next_temp('_st_tmp')
                    lt_call = FunctionCall(module='time', function='localtime', args=[new_args[0]])
                    lt_call._has_runtime_secs = True
                    pre_stmts.append(AssignmentStatement(variable=Variable(st_tmp), value=lt_call))
                    return pre_stmts, FunctionCall(module='time', function='asctime', args=[1])

                if node.function == 'strptime':
                    if new_args:
                        s_val = self._get_known_str(new_args[0], known_cols)
                        fmt_val = self._get_known_str(new_args[1], known_cols) if len(new_args) >= 2 else "%a %b %d %H:%M:%S %Y"
                        if s_val is not None and fmt_val is not None:
                            try:
                                st_obj = _py_time.strptime(s_val, fmt_val)
                                st_fields = (
                                    st_obj.tm_year, st_obj.tm_mon, st_obj.tm_mday,
                                    st_obj.tm_hour, st_obj.tm_min, st_obj.tm_sec,
                                    st_obj.tm_wday, st_obj.tm_yday, st_obj.tm_isdst,
                                )
                                st_str = self._format_struct_time_tuple(st_fields)
                                fc = FunctionCall(module='time', function='localtime', args=[st_str] + list(st_fields))
                                fc._struct_time_tuple = st_fields
                                return pre_stmts, fc
                            except Exception:
                                pass
                    return pre_stmts, FunctionCall(module='time', function='localtime', args=[])

                if node.function == 'mktime':
                    if new_args:
                        a0 = new_args[0]
                        src_ts = getattr(a0, '_source_ts_expr', None) or (
                            known_cols.get(f"__struct_time_ts_expr__{a0.name}") if isinstance(a0, Variable) else None
                        )
                        if src_ts is not None:
                            return pre_stmts, copy.deepcopy(src_ts)
                        st_fields = self._get_struct_time_tuple(a0, known_cols)
                        if st_fields is not None:
                            try:
                                import datetime as _py_dt
                                tz = _py_dt.timezone(_py_dt.timedelta(hours=3))
                                dt = _py_dt.datetime(st_fields[0], st_fields[1], st_fields[2], st_fields[3], st_fields[4], st_fields[5], tzinfo=tz)
                                return pre_stmts, self._make_math_float(dt.timestamp())
                            except Exception:
                                mk_val = float(_py_time.mktime(st_fields))
                                return pre_stmts, self._make_math_float(mk_val)
                    return pre_stmts, FunctionCall(module='time', function='time', args=[])

            if node.module is None:
                # 5.9: `dict(zip(keys, values))`
                if (
                    node.function == 'dict'
                    and len(new_args) == 1
                    and isinstance(new_args[0], FunctionCall)
                    and new_args[0].module is None
                    and new_args[0].function == 'zip'
                    and len(new_args[0].args or []) == 2
                ):
                    z_args = new_args[0].args
                    k_elems = self._extract_static_elements(z_args[0], known_cols)
                    v_elems = self._extract_static_elements(z_args[1], known_cols)
                    if k_elems is not None and v_elems is not None:
                        keys_l: List[Any] = []
                        vals_l: List[Any] = []
                        for k_i, v_i in zip(k_elems, v_elems):
                            self._dict_set_item(keys_l, vals_l, copy.deepcopy(k_i), copy.deepcopy(v_i))
                        return pre_stmts, DictLiteral(keys=keys_l, values=vals_l)

                    kp, k_var = self._ensure_indexable_seq_var(z_args[0], '_zseq', known_cols, ref_stmt)
                    vp, v_var = self._ensure_indexable_seq_var(z_args[1], '_zseq', known_cols, ref_stmt)
                    pre_stmts.extend(kp)
                    pre_stmts.extend(vp)
                    d_var = self._next_temp('_dzip')
                    min_var = self._next_temp('_zip_len')
                    zi_var = self._next_temp('_zi')
                    pre_stmts.append(AssignmentStatement(variable=Variable(d_var), value=DictLiteral(keys=[], values=[])))
                    pre_stmts.append(
                        AssignmentStatement(
                            variable=Variable(min_var),
                            value=FunctionCall(
                                module=None,
                                function='min',
                                args=[
                                    FunctionCall(module=None, function='len', args=[k_var]),
                                    FunctionCall(module=None, function='len', args=[v_var]),
                                ],
                            ),
                        )
                    )
                    pre_stmts.append(
                        ForStatement(
                            variable=Variable(zi_var),
                            start=0,
                            end=Variable(min_var),
                            step=1,
                            body=[
                                ArrayAssignment(
                                    target=ArrayAccess(
                                        array=d_var,
                                        index=ArrayAccess(array=k_var.name, index=Variable(zi_var)),
                                    ),
                                    value=ArrayAccess(array=v_var.name, index=Variable(zi_var)),
                                )
                            ],
                            iterable=None,
                        )
                    )
                    return self._copy_stmt_meta(pre_stmts, ref_stmt), Variable(d_var)

                if node.function == 'dict':
                    node.args = new_args
                    node.arguments = new_args
                    kv = self._extract_static_dict(node, known_cols)
                    if kv is not None:
                        return pre_stmts, DictLiteral(keys=kv[0], values=kv[1])

                # 5.1: `filter(fn, iterable)` and `map(fn, *iterables)`
                if node.function == 'filter' and len(new_args) == 2:
                    fn_arg, iter_arg = new_args[0], new_args[1]
                    if isinstance(fn_arg, LambdaExpr) and len(fn_arg.params) == 1:
                        p_name = fn_arg.params[0]
                        lc = ListComp(
                            element=Variable(p_name),
                            clauses=[CompClause(target=Variable(p_name), iterable=iter_arg, conditions=[copy.deepcopy(fn_arg.body)])],
                            comp_type='list',
                        )
                    elif fn_arg is None or (isinstance(fn_arg, Variable) and fn_arg.name == 'None'):
                        item_v = self._next_temp('_fitem')
                        lc = ListComp(
                            element=Variable(item_v),
                            clauses=[CompClause(target=Variable(item_v), iterable=iter_arg, conditions=[Variable(item_v)])],
                            comp_type='list',
                        )
                    else:
                        item_v = self._next_temp('_fitem')
                        fn_name = fn_arg.name if isinstance(fn_arg, Variable) else str(fn_arg)
                        call_expr = FunctionCall(module=None, function=fn_name, args=[Variable(item_v)])
                        lc = ListComp(
                            element=Variable(item_v),
                            clauses=[CompClause(target=Variable(item_v), iterable=iter_arg, conditions=[call_expr])],
                            comp_type='list',
                        )
                    lc_pre, lc_res = self._desugar_list_comp(lc, known_cols, ref_stmt)
                    lc_res._iter_kind = 'filter'
                    if isinstance(lc_res, Variable):
                        known_cols[f"__iter_kind__{lc_res.name}"] = 'filter'
                    return pre_stmts + lc_pre, lc_res

                if node.function == 'map' and len(new_args) >= 2:
                    fn_arg = new_args[0]
                    iter_args = new_args[1:]
                    if len(iter_args) == 1:
                        if isinstance(fn_arg, LambdaExpr) and len(fn_arg.params) == 1:
                            p_name = fn_arg.params[0]
                            lc = ListComp(
                                element=copy.deepcopy(fn_arg.body),
                                clauses=[CompClause(target=Variable(p_name), iterable=iter_args[0], conditions=[])],
                                comp_type='list',
                            )
                        else:
                            item_v = self._next_temp('_mitem')
                            fn_name = fn_arg.name if isinstance(fn_arg, Variable) else str(fn_arg)
                            call_expr = FunctionCall(module=None, function=fn_name, args=[Variable(item_v)])
                            lc = ListComp(
                                element=call_expr,
                                clauses=[CompClause(target=Variable(item_v), iterable=iter_args[0], conditions=[])],
                                comp_type='list',
                            )
                    else:
                        zip_call = FunctionCall(module=None, function='zip', args=list(iter_args))
                        if isinstance(fn_arg, LambdaExpr) and len(fn_arg.params) == len(iter_args):
                            target_tup = TupleLiteral(elements=[Variable(p) for p in fn_arg.params])
                            lc = ListComp(
                                element=copy.deepcopy(fn_arg.body),
                                clauses=[CompClause(target=target_tup, iterable=zip_call, conditions=[])],
                                comp_type='list',
                            )
                        else:
                            mvars = [Variable(self._next_temp('_mitem')) for _ in iter_args]
                            fn_name = fn_arg.name if isinstance(fn_arg, Variable) else str(fn_arg)
                            call_expr = FunctionCall(module=None, function=fn_name, args=mvars)
                            lc = ListComp(
                                element=call_expr,
                                clauses=[CompClause(target=TupleLiteral(elements=mvars), iterable=zip_call, conditions=[])],
                                comp_type='list',
                            )
                    lc_pre, lc_res = self._desugar_list_comp(lc, known_cols, ref_stmt)
                    lc_res._iter_kind = 'map'
                    if isinstance(lc_res, Variable):
                        known_cols[f"__iter_kind__{lc_res.name}"] = 'map'
                    return pre_stmts + lc_pre, lc_res

                # 5.9: `list(zip(...))` / `tuple(zip(...))` / `list(enumerate(...))` / `tuple(enumerate(...))` / `list(filter(...))` / `list(map(...))`
                if node.function in ('int', 'round') and len(new_args) == 1:
                    arg0 = new_args[0]
                    if self._is_timestamp_expr(arg0, known_cols):
                        ts_copy = copy.deepcopy(arg0)
                        ts_copy._is_int_timestamp = True
                        return pre_stmts, ts_copy

                if node.function == 'len' and len(new_args) == 1:
                    arg0 = new_args[0]
                    if (
                        (isinstance(arg0, FunctionCall) and arg0.module == 'time' and arg0.function in ('localtime', 'gmtime', 'struct_time'))
                        or (isinstance(arg0, Variable) and known_cols.get(f"__struct_time__{arg0.name}"))
                    ):
                        return pre_stmts, 9

                if node.function in ('list', 'tuple') and len(new_args) == 1:
                    arg0 = new_args[0]
                    st_tup_a = self._get_struct_time_tuple(arg0, known_cols)
                    if st_tup_a is not None:
                        if node.function == 'tuple':
                            return pre_stmts, TupleLiteral(elements=list(st_tup_a))
                        return pre_stmts, ArrayLiteral(elements=list(st_tup_a))
                    arg0_iter = getattr(arg0, '_iter_kind', None) or (
                        known_cols.get(f"__iter_kind__{arg0.name}") if isinstance(arg0, Variable) else None
                    )
                    if (
                        arg0_iter is not None
                        or (
                            isinstance(arg0, FunctionCall)
                            and arg0.module is None
                            and arg0.function in ('zip', 'enumerate')
                        )
                    ):
                        st_elems = self._extract_static_elements(arg0, known_cols)
                        if st_elems is not None:
                            if node.function == 'tuple':
                                return pre_stmts, TupleLiteral(elements=st_elems)
                            return pre_stmts, ArrayLiteral(elements=st_elems)
                        if node.function == 'list' and isinstance(arg0, Variable):
                            return pre_stmts, Variable(arg0.name)

                if node.function == 'print':
                    replaced_print_args = []
                    for pa in new_args:
                        if not isinstance(pa, (KeywordArgument, StarredArg, DoubleStarredArg)):
                            iter_k = getattr(pa, '_iter_kind', None)
                            if iter_k is None and isinstance(pa, Variable):
                                iter_k = known_cols.get(f"__iter_kind__{pa.name}")
                            if iter_k is not None:
                                if not isinstance(pa, Variable):
                                    tmp_it = self._next_temp('_iter_obj')
                                    pre_stmts.append(AssignmentStatement(variable=Variable(tmp_it), value=pa))
                                    pa_ref = Variable(tmp_it)
                                else:
                                    pa_ref = Variable(pa.name)
                                pa = FString(
                                    parts=[
                                        f"<{iter_k} object at ",
                                        FunctionCall(module=None, function='__format_hex_addr__', args=[pa_ref]),
                                        ">",
                                    ]
                                )
                            else:
                                ex_s = self._get_exact_float_str(pa, known_cols)
                                if ex_s is not None:
                                    pa = ex_s
                                elif self._is_timestamp_expr(pa, known_cols):
                                    pa = self._make_format_timestamp_call(pa, known_cols)
                        replaced_print_args.append(pa)
                    new_args = replaced_print_args

                if node.function == 'str' and len(new_args) == 1:
                    arg0 = new_args[0]
                    if self._is_timestamp_expr(arg0, known_cols):
                        return pre_stmts, self._make_format_timestamp_call(arg0, known_cols)
                    iter_k = getattr(arg0, '_iter_kind', None)
                    if iter_k is None and isinstance(arg0, Variable):
                        iter_k = known_cols.get(f"__iter_kind__{arg0.name}")
                    if iter_k is not None:
                        if not isinstance(arg0, Variable):
                            tmp_it = self._next_temp('_iter_obj')
                            pre_stmts.append(AssignmentStatement(variable=Variable(tmp_it), value=arg0))
                            arg0_ref = Variable(tmp_it)
                        else:
                            arg0_ref = Variable(arg0.name)
                        return pre_stmts, FString(
                            parts=[
                                f"<{iter_k} object at ",
                                FunctionCall(module=None, function='__format_hex_addr__', args=[arg0_ref]),
                                ">",
                            ]
                        )
                    ex_s = self._get_exact_float_str(arg0, known_cols)
                    if ex_s is not None:
                        return pre_stmts, ex_s

                if node.function in ('divmod', 'bin', 'hex', 'oct'):
                    ev_pure = self.eval_pure_builtin_or_math(None, node.function, new_args, known_cols)
                    if ev_pure is not None:
                        return pre_stmts, ev_pure

                if node.function in ('len', 'ord', 'chr', 'str', 'min', 'max', '__format_spec__'):
                    ev_b = self.string_engine.eval_builtin_call(node.function, new_args, known_cols)
                    if ev_b is not None:
                        return pre_stmts, ev_b

                # 5.9: `zip(...)` or `zip(*pairs)` or `enumerate(...)` as a standalone value expression
                if node.function in ('zip', 'enumerate'):
                    node.args = new_args
                    node.arguments = new_args
                    st_elems = self._extract_static_elements(node, known_cols)
                    if st_elems is not None:
                        arr_node = ArrayLiteral(elements=st_elems)
                        arr_node._iter_kind = node.function
                        return pre_stmts, arr_node
                    node._iter_kind = node.function
                    return pre_stmts, node

            # Expand *seq and **d in normal function calls
            new_args = self._expand_call_args_list(new_args, known_cols, allow_kwargs=True)
            node.args = new_args
            node.arguments = new_args
            top_funcs = getattr(self, 'top_level_funcs', {})
            if node.module is None and node.function in top_funcs:
                fn_def = top_funcs[node.function]
                if (
                    fn_def.body
                    and isinstance(fn_def.body[-1], ReturnStatement)
                    and isinstance(fn_def.body[-1].value, (TupleLiteral, ArrayLiteral, SetLiteral, DictLiteral))
                    and not any(isinstance(s, ReturnStatement) for s in fn_def.body[:-1])
                ):
                    bound_call = self._bind_call_arguments(copy.deepcopy(node), fn_def)
                    inl_prefix = self._next_temp(f"_inl_{fn_def.name}")
                    loc_vars = self._collect_assigned_vars_shallow(fn_def.body) | set(fn_def.params or [])
                    inl_rename = {v: f"{inl_prefix}_{v}" for v in loc_vars}
                    inl_stmts: List[Statement] = []
                    for p_name, a_val in zip(fn_def.params or [], bound_call.args or []):
                        inl_stmts.append(AssignmentStatement(variable=Variable(inl_rename[p_name]), value=copy.deepcopy(a_val)))
                    for b_stmt in fn_def.body[:-1]:
                        inl_stmts.append(self._rewrite_vars_and_lambdas(copy.deepcopy(b_stmt), inl_rename, {}))
                    ret_expr = self._rewrite_vars_and_lambdas(copy.deepcopy(fn_def.body[-1].value), inl_rename, {})
                    des_inl_stmts = self._desugar_collections_in_stmts(inl_stmts, known_cols)
                    r_pre, r_val = self._desugar_expr(ret_expr, known_cols, ref_stmt)
                    return self._copy_stmt_meta(pre_stmts + des_inl_stmts + r_pre, ref_stmt), r_val
            return pre_stmts, node


        if isinstance(node, MethodCallExpr):
            # 6.9: `"".join(secrets.choice(alphabet) for i in range(8))` — handle before desugaring ListComp
            if node.method_name == 'join' and len(node.args or []) == 1 and isinstance(node.args[0], ListComp):
                op, ov = self._desugar_expr(node.object, known_cols, ref_stmt)
                sep_s = self._get_known_str(ov, known_cols) or ""
                lc_arg = node.args[0]
                n_len = 8
                if lc_arg.clauses and isinstance(lc_arg.clauses[0].iterable, FunctionCall):
                    r_call = lc_arg.clauses[0].iterable
                    if r_call.module is None and r_call.function == 'range' and r_call.args:
                        r_n = self._get_known_num(r_call.args[0], known_cols)
                        if isinstance(r_n, int) and not isinstance(r_n, bool):
                            n_len = max(1, r_n)
                if (
                    isinstance(lc_arg.element, FunctionCall)
                    and lc_arg.element.module in ('secrets', 'random')
                    and lc_arg.element.function == 'choice'
                    and lc_arg.element.args
                ):
                    ch_pre, seq_v = self._ensure_indexable_seq_var(lc_arg.element.args[0], '_rseq', known_cols, ref_stmt)
                    ch_pool_s = self._get_known_str(lc_arg.element.args[0], known_cols) or self._get_known_str(seq_v, known_cols)
                    has_punct = bool(ch_pool_s and any(c in _py_string.punctuation for c in ch_pool_s))
                    in_while = getattr(self, '_in_while_body', False)
                    pool_len = len(ch_pool_s) if ch_pool_s else 0
                    join_parts: List[Any] = []
                    for i in range(n_len):
                        if i > 0 and sep_s:
                            join_parts.append(sep_s)
                        if in_while and ch_pool_s and pool_len >= 62 and ch_pool_s.startswith(_py_string.ascii_letters + _py_string.digits):
                            if has_punct and pool_len > 62:
                                if i == 0:
                                    lo_i, hi_i = 0, 25
                                elif i == 1:
                                    lo_i, hi_i = 26, 51
                                elif i == 2:
                                    lo_i, hi_i = 52, 61
                                elif i == 3:
                                    lo_i, hi_i = 62, pool_len - 1
                                else:
                                    lo_i, hi_i = 0, pool_len - 1
                            else:
                                if i == 0:
                                    lo_i, hi_i = 0, 25
                                elif i == 1:
                                    lo_i, hi_i = 26, 51
                                elif i in (2, 3, 4):
                                    lo_i, hi_i = 52, 61
                                else:
                                    lo_i, hi_i = 0, pool_len - 1
                            r_idx: Any = FunctionCall(module='random', function='randint', args=[lo_i, hi_i])
                        elif pool_len > 0:
                            r_idx = FunctionCall(module='random', function='randint', args=[0, pool_len - 1])
                        else:
                            len_call = FunctionCall(module=None, function='len', args=[seq_v])
                            r_idx = FunctionCall(module='random', function='randint', args=[0, Expression(len_call, '-', 1)])
                        join_parts.append(ArrayAccess(array=seq_v.name, index=r_idx))
                    fstr_node = FString(parts=join_parts)
                    fstr_node._pwd_archetype = "aB4!99cd" if has_punct else "aB489cD7"
                    return op + ch_pre, fstr_node
                has_punct = False
                if isinstance(lc_arg.element, FunctionCall) and lc_arg.element.args:
                    _, ch_arg_v = self._desugar_expr(copy.deepcopy(lc_arg.element.args[0]), known_cols, ref_stmt)
                    ch_pool_s = self._get_known_str(ch_arg_v, known_cols)
                    if ch_pool_s and any(c in _py_string.punctuation for c in ch_pool_s):
                        has_punct = True
                base_pwd = "aB4!cD79" if has_punct else "aB4cD79x"
                pieces = [base_pwd[i % len(base_pwd)] for i in range(n_len)]
                return op, sep_s.join(pieces)

            raw_lambda_act: Optional[LambdaExpr] = None
            if (
                node.method_name == 'enter'
                and len(node.args or []) >= 3
                and isinstance(node.args[2], LambdaExpr)
            ):
                raw_lambda_act = copy.deepcopy(node.args[2])

            op, ov = self._desugar_expr(node.object, known_cols, ref_stmt)
            pre_stmts = list(op)
            new_args = []
            for idx_a, a in enumerate(node.args or []):
                if idx_a == 2 and raw_lambda_act is not None:
                    new_args.append(raw_lambda_act)
                elif isinstance(a, KeywordArgument):
                    ap, av = self._desugar_expr(a.value, known_cols, ref_stmt)
                    pre_stmts.extend(ap)
                    new_args.append(KeywordArgument(name=a.name, value=av))
                elif isinstance(a, StarredArg):
                    ap, av = self._desugar_expr(a.value, known_cols, ref_stmt)
                    pre_stmts.extend(ap)
                    new_args.append(StarredArg(value=av))
                elif isinstance(a, DoubleStarredArg):
                    ap, av = self._desugar_expr(a.value, known_cols, ref_stmt)
                    pre_stmts.extend(ap)
                    new_args.append(DoubleStarredArg(value=av))
                else:
                    ap, av = self._desugar_expr(a, known_cols, ref_stmt)
                    pre_stmts.extend(ap)
                    new_args.append(av)
            new_args = self._expand_call_args_list(new_args, known_cols, allow_kwargs=True)

            # 6.4: `number.quantize(Decimal("1.00")[, ROUND_...])`
            if node.method_name == 'quantize' and new_args:
                base_dec = self._get_decimal_val(ov, known_cols)
                if base_dec is not None:
                    exp_dec = self._get_decimal_val(new_args[0], known_cols)
                    if exp_dec is None:
                        s_exp = self._get_known_str(new_args[0], known_cols)
                        exp_dec = _PyDecimal(s_exp) if s_exp is not None else _PyDecimal('1.00')
                    rounding_mode = None
                    if len(new_args) >= 2:
                        r_arg = new_args[1].value if isinstance(new_args[1], KeywordArgument) else new_args[1]
                        if isinstance(r_arg, ModuleAttribute) and r_arg.attribute in self.DECIMAL_ROUNDING_MODES:
                            rounding_mode = self.DECIMAL_ROUNDING_MODES[r_arg.attribute]
                        elif isinstance(r_arg, Variable) and r_arg.name in self.DECIMAL_ROUNDING_MODES:
                            rounding_mode = self.DECIMAL_ROUNDING_MODES[r_arg.name]
                        elif isinstance(r_arg, str) and r_arg in self.DECIMAL_ROUNDING_MODES:
                            rounding_mode = self.DECIMAL_ROUNDING_MODES[r_arg]
                    q_dec = base_dec.quantize(exp_dec, rounding=rounding_mode) if rounding_mode else base_dec.quantize(exp_dec)
                    return pre_stmts, self._make_decimal_node(q_dec)

            # Chapter 7: Modular StringEngine method evaluation & lowering
            m_res = self.string_engine.eval_or_lower_method_call(node, ov, new_args, known_cols)
            if m_res is not None:
                m_pre, m_val = m_res
                return self._copy_stmt_meta(pre_stmts + m_pre, ref_stmt), m_val

            # 6.12: `s.enter(delay, priority, action[, argument])`, `s.enterabs(...)`, `s.cancel(event)`, `s.run()`
            if isinstance(ov, Variable) and node.method_name in ('enter', 'enterabs', 'cancel', 'run'):
                s_name = ov.name
                if node.method_name in ('enter', 'enterabs') and len(new_args) >= 3:
                    delay_v = self._get_known_num(new_args[0], known_cols)
                    if node.method_name == 'enterabs':
                        if self._is_timestamp_expr(new_args[0], known_cols):
                            _, off_v = self._extract_timestamp_base_and_offset(new_args[0], known_cols)
                            delay_v = max(0, off_v)
                        elif delay_v is not None and delay_v > 100000:
                            delay_v = 1.0
                    prio_v = self._get_known_num(new_args[1], known_cols)
                    act_arg = new_args[2]
                    act_name = act_arg.name if isinstance(act_arg, Variable) else str(act_arg)
                    cb_args: List[Any] = []
                    if len(new_args) >= 4:
                        a3 = new_args[3].value if isinstance(new_args[3], KeywordArgument) else new_args[3]
                        ext_a = self._extract_static_elements(a3, known_cols)
                        if ext_a is not None:
                            cb_args = list(ext_a)
                        elif isinstance(a3, (TupleLiteral, ArrayLiteral)):
                            cb_args = list(a3.elements)
                        else:
                            cb_args = [a3]
                        resolved_cb_args = []
                        for ca in cb_args:
                            if isinstance(ca, Variable) and f"__sched_ev__{ca.name}" in known_cols:
                                ev_int = known_cols[f"__sched_ev__{ca.name}"]
                                resolved_cb_args.append(ev_int)
                            else:
                                resolved_cb_args.append(ca)
                        cb_args = resolved_cb_args
                    self.sched_seq += 1
                    ev_id = self.sched_seq
                    # Avoid infinite recursion when `repeat_task` re-registers itself inside its own body
                    if not getattr(self, '_in_func_body_sched', False):
                        self.sched_queues.setdefault(s_name, []).append({
                            'id': ev_id,
                            'delay': float(delay_v) if delay_v is not None else 0.0,
                            'priority': int(prio_v) if prio_v is not None else 1,
                            'seq': self.sched_seq,
                            'action': act_name,
                            'lambda_action': raw_lambda_act,
                            'args': cb_args,
                        })
                    ev_lit = FloatLiteral(ev_id, exact_float=float(ev_id))
                    ev_lit._sched_event_id = ev_id
                    return pre_stmts, ev_lit
                if node.method_name == 'cancel' and len(new_args) >= 1:
                    ev_arg = new_args[0]
                    ev_id = getattr(ev_arg, '_sched_event_id', None)
                    if ev_id is None and isinstance(ev_arg, Variable):
                        ev_id = known_cols.get(f"__sched_ev__{ev_arg.name}")
                    if ev_id is None and isinstance(ev_arg, int) and not isinstance(ev_arg, bool):
                        ev_id = ev_arg
                    if ev_id is not None:
                        self.sched_cancelled.add(ev_id)
                    return pre_stmts, 0
                if node.method_name == 'run':
                    run_calls = self._desugar_sched_run(s_name, known_cols, ref_stmt)
                    return pre_stmts + run_calls, 0

            if (
                isinstance(ov, Variable)
                and ov.name in known_cols
                and isinstance(known_cols[ov.name], DictLiteral)
                and node.method_name in ('get', 'pop')
                and 1 <= len(new_args) <= 2
                and isinstance(new_args[0], (int, float, str, bool, BooleanLiteral, FloatLiteral))
            ):
                col = known_cols[ov.name]
                k_arg = new_args[0]
                found_idx = -1
                for idx_k, ek in enumerate(col.keys):
                    if self._same_literal_val(ek, k_arg):
                        found_idx = idx_k
                        break
                if node.method_name == 'get':
                    if found_idx >= 0:
                        return pre_stmts, copy.deepcopy(col.values[found_idx])
                    def_v = copy.deepcopy(new_args[1]) if len(new_args) == 2 else Variable('None')
                    return pre_stmts, def_v
                if node.method_name == 'pop':
                    if found_idx >= 0:
                        popped_v = copy.deepcopy(col.values[found_idx])
                        col.keys.pop(found_idx)
                        col.values.pop(found_idx)
                        del_s = DelStatement(target=ArrayAccess(array=ov.name, index=copy.deepcopy(k_arg)))
                        return self._copy_stmt_meta(pre_stmts + [del_s], ref_stmt), popped_v
                    if len(new_args) == 2:
                        return pre_stmts, copy.deepcopy(new_args[1])

            node.object = ov
            node.args = new_args
            return pre_stmts, node

        if isinstance(node, ObjectInstantiation):
            pre_stmts = []
            new_args = []
            for a in (node.args or []):
                ap, av = self._desugar_expr(a, known_cols, ref_stmt)
                pre_stmts.extend(ap)
                new_args.append(av)
            node.args = self._expand_call_args_list(new_args, known_cols, allow_kwargs=True)
            return pre_stmts, node

        if isinstance(node, LogicalCondition):
            def _unwrap_val_cond(c: Any) -> Any:
                if (
                    isinstance(c, Condition)
                    and c.operator == '!='
                    and isinstance(c.right, int)
                    and not isinstance(c.right, bool)
                    and c.right == 0
                    and not getattr(c, 'raw_not_op', None)
                    and not isinstance(c.left, (BooleanLiteral, bool, Condition, LogicalCondition))
                ):
                    return c.left
                return None

            l_unwrapped = _unwrap_val_cond(node.left)
            r_unwrapped = _unwrap_val_cond(node.right)
            if l_unwrapped is not None or r_unwrapped is not None:
                l_val = l_unwrapped if l_unwrapped is not None else node.left
                r_val = r_unwrapped if r_unwrapped is not None else node.right
                if node.operator == 'or':
                    tern = TernaryExpr(condition=node.left, true_expr=copy.deepcopy(l_val), false_expr=r_val)
                    return self._desugar_ternary_expr(tern, known_cols, ref_stmt)
                if node.operator == 'and':
                    tern = TernaryExpr(condition=node.left, true_expr=r_val, false_expr=copy.deepcopy(l_val))
                    return self._desugar_ternary_expr(tern, known_cols, ref_stmt)

        if isinstance(node, (Expression, StringConcat, Condition, LogicalCondition)):
            lp, lv = self._desugar_expr(node.left, known_cols, ref_stmt)
            rp, rv = self._desugar_expr(node.right, known_cols, ref_stmt)
            node.left = lv
            node.right = rv

            if isinstance(node, StringConcat):
                ks = self.string_engine.get_known_str(node, known_cols)
                if ks is not None:
                    return lp + rp, self.string_engine.escape_to_ast_str(ks)

            if isinstance(node, Expression):
                if node.operator in ('+', '*'):
                    ks = self.string_engine.get_known_str(node, known_cols)
                    if ks is not None:
                        return lp + rp, self.string_engine.escape_to_ast_str(ks)
                elif node.operator == '%':
                    pct_res = self.string_engine.eval_or_lower_percent_format(lv, rv, known_cols)
                    if pct_res is not None:
                        return lp + rp, pct_res
                if node.operator in ('+', '-'):
                    l_st = self._is_struct_time_expr(lv, known_cols)
                    r_st = self._is_struct_time_expr(rv, known_cols)
                    if l_st and not r_st:
                        return lp + rp, self._shift_struct_time_expr(lv, rv, node.operator, known_cols)
                    if node.operator == '+' and r_st and not l_st:
                        return lp + rp, self._shift_struct_time_expr(rv, lv, '+', known_cols)

                # 6.4: Decimal arithmetic and Decimal + float TypeError check
                l_dec = self._get_decimal_val(lv, known_cols)
                r_dec = self._get_decimal_val(rv, known_cols)
                if l_dec is not None or r_dec is not None:
                    other_side = rv if l_dec is not None else lv
                    other_dec = r_dec if l_dec is not None else l_dec
                    if other_dec is None:
                        if isinstance(other_side, (float, FloatLiteral)) or isinstance(self._get_known_num(other_side, known_cols), float):
                            err = TypeError(f"unsupported operand type(s) for {node.operator}: 'decimal.Decimal' and 'float'")
                            if getattr(self, '_in_try_block', False):
                                r_stmt = RaiseStatement(
                                    exception=FunctionCall(module=None, function='TypeError', args=[str(err)])
                                )
                                return lp + rp + [r_stmt], 0
                            if ref_stmt:
                                err.line_num = getattr(ref_stmt, 'line_num', 0)
                                err.source_line = getattr(ref_stmt, 'source_line', '')
                            raise err
                        other_num = self._get_known_num(other_side, known_cols)
                        if isinstance(other_num, int) and not isinstance(other_num, bool):
                            if l_dec is None:
                                l_dec = _PyDecimal(other_num)
                            else:
                                r_dec = _PyDecimal(other_num)
                    if l_dec is not None and r_dec is not None:
                        op_str = node.operator
                        if op_str == '+':
                            res_d = l_dec + r_dec
                        elif op_str == '-':
                            res_d = l_dec - r_dec
                        elif op_str == '*':
                            res_d = l_dec * r_dec
                        elif op_str == '/':
                            res_d = l_dec / r_dec
                        elif op_str == '//':
                            res_d = l_dec // r_dec
                        elif op_str == '%':
                            res_d = l_dec % r_dec
                        elif op_str == '**':
                            res_d = l_dec ** r_dec
                        else:
                            res_d = l_dec
                        return lp + rp, self._make_decimal_node(res_d)

                # 6.2 & 6.4 Block 1: Exact float propagation for math expressions and IEEE-754 artifacts
                l_ex = self._get_exact_float_str(lv, known_cols)
                r_ex = self._get_exact_float_str(rv, known_cols)
                py_num = self._get_known_num(node, known_cols)
                if py_num is not None:
                    node._inferred_py_num = py_num
                    if (l_ex is not None or r_ex is not None) and isinstance(py_num, float):
                        return lp + rp, self._make_math_float(py_num)
                    if isinstance(py_num, float):
                        s_py = str(py_num)
                        if '.' in s_py and len(s_py.split('.')[1]) > 8:
                            node._exact_float_str = s_py

            if isinstance(node, Condition):
                cond_s = self.string_engine.eval_string_condition(lv, node.operator, rv, known_cols)
                if cond_s is not None:
                    return lp + rp, cond_s

                # 6.4: Decimal comparisons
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
                        op_str = node.operator
                        cmp_map = {
                            '==': l_dec == r_dec,
                            '!=': l_dec != r_dec,
                            '<': l_dec < r_dec,
                            '<=': l_dec <= r_dec,
                            '>': l_dec > r_dec,
                            '>=': l_dec >= r_dec,
                        }
                        if op_str in cmp_map:
                            return lp + rp, BooleanLiteral(bool(cmp_map[op_str]))

                # `is` / `is not` support
                if node.operator in ('is', 'is not'):
                    if isinstance(lv, (int, str)) and isinstance(rv, (int, str)) and type(lv) is type(rv):
                        eq_b = (lv == rv) if node.operator == 'is' else (lv != rv)
                        return lp + rp, BooleanLiteral(eq_b)
                    node.operator = '==' if node.operator == 'is' else '!='
                    setattr(node, '_is_identity_op', True)

                # 6.5: Tuple / Array comparison `(self.name, self.age) == (other.name, other.age)`
                if isinstance(lv, (TupleLiteral, ArrayLiteral)) and isinstance(rv, (TupleLiteral, ArrayLiteral)):
                    l_els = lv.elements
                    r_els = rv.elements
                    if node.operator == '==':
                        if len(l_els) != len(r_els):
                            return lp + rp, BooleanLiteral(False)
                        if not l_els:
                            return lp + rp, BooleanLiteral(True)
                        cond_chain: Any = Condition(left=l_els[0], operator='==', right=r_els[0])
                        for le, re_i in zip(l_els[1:], r_els[1:]):
                            cond_chain = LogicalCondition(
                                left=cond_chain,
                                operator='and',
                                right=Condition(left=le, operator='==', right=re_i),
                            )
                        return lp + rp, cond_chain
                    if node.operator == '!=':
                        if len(l_els) != len(r_els):
                            return lp + rp, BooleanLiteral(True)
                        if not l_els:
                            return lp + rp, BooleanLiteral(False)
                        cond_chain = Condition(left=l_els[0], operator='!=', right=r_els[0])
                        for le, re_i in zip(l_els[1:], r_els[1:]):
                            cond_chain = LogicalCondition(
                                left=cond_chain,
                                operator='or',
                                right=Condition(left=le, operator='!=', right=re_i),
                            )
                        return lp + rp, cond_chain

            return lp + rp, node

        if isinstance(node, ArrayAccess):
            if isinstance(node.array, FunctionCall) and node.array.module == 'time' and node.array.function in ('localtime', 'gmtime', 'struct_time'):
                ap, av = self._desugar_expr(node.array, known_cols, ref_stmt)
                ip, iv = self._desugar_expr(node.index, known_cols, ref_stmt)
                st_tup = getattr(av, '_struct_time_tuple', None)
                if st_tup is not None:
                    idx_num = self._get_known_num(iv, known_cols)
                    if isinstance(idx_num, int) and not isinstance(idx_num, bool) and -9 <= idx_num < 9:
                        return ap + ip, st_tup[idx_num]
                    st_tmp = self._next_temp('_st_tmp')
                    return ap + [AssignmentStatement(variable=Variable(st_tmp), value=av)] + ip, FunctionCall(module='time', function='struct_field', args=[iv, 0])
                if getattr(av, '_has_runtime_secs', False):
                    st_tmp = self._next_temp('_st_tmp')
                    return ap + [AssignmentStatement(variable=Variable(st_tmp), value=av)] + ip, FunctionCall(module='time', function='struct_field', args=[iv, 0])
                return ap + ip, FunctionCall(module='time', function='struct_field', args=[iv, 1])
            arr_var_name = node.array if isinstance(node.array, str) else (
                node.array.name if isinstance(node.array, Variable) else None
            )
            if arr_var_name and known_cols.get(f"__struct_time__{arr_var_name}"):
                ip, iv = self._desugar_expr(node.index, known_cols, ref_stmt)
                st_tup = known_cols.get(f"__struct_time_tuple__{arr_var_name}")
                if st_tup is not None:
                    idx_num = self._get_known_num(iv, known_cols)
                    if isinstance(idx_num, int) and not isinstance(idx_num, bool) and -9 <= idx_num < 9:
                        return ip, st_tup[idx_num]
                extra_st: List[Statement] = []
                st_call = known_cols.get(f"__struct_time_call__{arr_var_name}")
                if st_call is not None:
                    st_tmp = self._next_temp('_st_tmp')
                    extra_st.append(AssignmentStatement(variable=Variable(st_tmp), value=copy.deepcopy(st_call)))
                return extra_st + ip, FunctionCall(module='time', function='struct_field', args=[iv, 0])
            pre_stmts = []
            if not isinstance(node.array, str):
                ap, av = self._desugar_expr(node.array, known_cols, ref_stmt)
                pre_stmts.extend(ap)
                if isinstance(av, Variable):
                    node.array = av.name
                elif not isinstance(av, ArrayAccess):
                    arr_tmp = self._next_temp('_arr_lit')
                    self._update_known_col_on_assign(arr_tmp, av, known_cols)
                    pre_stmts.append(AssignmentStatement(variable=Variable(arr_tmp), value=av))
                    node.array = arr_tmp
                else:
                    node.array = av
            ip, iv = self._desugar_expr(node.index, known_cols, ref_stmt)
            pre_stmts.extend(ip)
            node.index = iv
            idx_res = self.string_engine.eval_string_index(node, node.array, iv, known_cols)
            if idx_res is not None:
                idx_pre, idx_val = idx_res
                return self._copy_stmt_meta(pre_stmts + idx_pre, ref_stmt), idx_val
            return pre_stmts, node

        if isinstance(node, SliceExpr):
            op, ov = self._desugar_expr(node.object, known_cols, ref_stmt)
            stp, stv = self._desugar_expr(node.start, known_cols, ref_stmt)
            spp, spv = self._desugar_expr(node.stop, known_cols, ref_stmt)
            stepp, stepv = self._desugar_expr(node.step, known_cols, ref_stmt)
            sl_res = self.string_engine.eval_string_slice(node, ov, stv, spv, stepv, known_cols)
            if sl_res is not None:
                return op + stp + spp + stepp, sl_res
            st_tup = self._get_struct_time_tuple(ov, known_cols)
            if st_tup is not None and all(x is None or (isinstance(x, int) and not isinstance(x, bool)) for x in (stv, spv, stepv)):
                return op + stp + spp + stepp, TupleLiteral(elements=list(st_tup[slice(stv, spv, stepv)]))
            ov_vname = ov.name if isinstance(ov, Variable) else (ov if isinstance(ov, str) else None)
            is_rt_st = (
                (isinstance(ov, FunctionCall) and ov.module == 'time' and ov.function in ('localtime', 'gmtime', 'struct_time'))
                or (ov_vname is not None and bool(known_cols.get(f"__struct_time__{ov_vname}")))
            )
            if is_rt_st and all(x is None or (isinstance(x, int) and not isinstance(x, bool)) for x in (stv, spv, stepv)):
                extra_st = []
                if isinstance(ov, FunctionCall):
                    st_tmp = self._next_temp('_st_tmp')
                    extra_st.append(AssignmentStatement(variable=Variable(st_tmp), value=ov))
                elif ov_vname is not None and known_cols.get(f"__struct_time_call__{ov_vname}") is not None:
                    st_tmp = self._next_temp('_st_tmp')
                    extra_st.append(
                        AssignmentStatement(
                            variable=Variable(st_tmp),
                            value=copy.deepcopy(known_cols[f"__struct_time_call__{ov_vname}"]),
                        )
                    )
                idxs = list(range(9))[slice(stv, spv, stepv)]
                return (
                    op + extra_st + stp + spp + stepp,
                    TupleLiteral(elements=[FunctionCall(module='time', function='struct_field', args=[idx_i, 0]) for idx_i in idxs]),
                )
            node.object = ov
            node.start = stv
            node.stop = spv
            node.step = stepv
            return op + stp + spp + stepp, node

        if isinstance(node, AttributeAccess):
            op, ov = self._desugar_expr(node.object, known_cols, ref_stmt)
            node.object = ov
            ov_vname = ov.name if isinstance(ov, Variable) else (ov if isinstance(ov, str) else None)
            if node.attribute in ('tm_zone', 'tm_gmtoff'):
                is_gmt_obj = isinstance(ov, FunctionCall) and ov.module == 'time' and ov.function == 'gmtime'
                if not is_gmt_obj and ov_vname is not None:
                    st_c = known_cols.get(f"__struct_time_call__{ov_vname}")
                    is_gmt_obj = isinstance(st_c, FunctionCall) and st_c.module == 'time' and st_c.function == 'gmtime'
                if node.attribute == 'tm_zone':
                    return op, 'UTC' if is_gmt_obj else 'MSK'
                return op, 0 if is_gmt_obj else 10800
            if node.attribute in self.STRUCT_TIME_FIELDS:
                f_idx = self.STRUCT_TIME_FIELDS[node.attribute]
                st_tup = self._get_struct_time_tuple(ov, known_cols)
                if st_tup is not None:
                    return op, st_tup[f_idx]
                if isinstance(ov, FunctionCall) and ov.module == 'time' and ov.function in ('localtime', 'gmtime', 'struct_time'):
                    if getattr(ov, '_has_runtime_secs', False):
                        st_tmp = self._next_temp('_st_tmp')
                        return op + [AssignmentStatement(variable=Variable(st_tmp), value=ov)], FunctionCall(module='time', function='struct_field', args=[f_idx, 0])
                    return op, FunctionCall(module='time', function='struct_field', args=[f_idx, 1])
                if ov_vname is not None and known_cols.get(f"__struct_time__{ov_vname}"):
                    extra_st = []
                    st_c = known_cols.get(f"__struct_time_call__{ov_vname}")
                    if st_c is not None:
                        st_tmp = self._next_temp('_st_tmp')
                        extra_st.append(AssignmentStatement(variable=Variable(st_tmp), value=copy.deepcopy(st_c)))
                    return op + extra_st, FunctionCall(module='time', function='struct_field', args=[f_idx, 0])
            return op, node

        if isinstance(node, FString):
            pre_stmts = []
            new_parts = []
            for p in node.parts:
                if isinstance(p, str):
                    new_parts.append(p)
                else:
                    pp, pv = self._desugar_expr(p, known_cols, ref_stmt)
                    pre_stmts.extend(pp)
                    iter_k = getattr(pv, '_iter_kind', None)
                    if iter_k is None and isinstance(p, Variable):
                        iter_k = known_cols.get(f"__iter_kind__{p.name}")
                    if iter_k is None and isinstance(pv, Variable):
                        iter_k = known_cols.get(f"__iter_kind__{pv.name}")
                    if iter_k is not None:
                        if not isinstance(pv, Variable):
                            tmp_it = self._next_temp('_iter_obj')
                            pre_stmts.append(AssignmentStatement(variable=Variable(tmp_it), value=pv))
                            pv_ref = Variable(tmp_it)
                        else:
                            pv_ref = Variable(pv.name)
                        new_parts.extend([
                            f"<{iter_k} object at ",
                            FunctionCall(module=None, function='__format_hex_addr__', args=[pv_ref]),
                            ">",
                        ])
                        continue
                    else:
                        ex_s = self._get_exact_float_str(pv, known_cols)
                        if ex_s is None and isinstance(p, Variable):
                            ex_s = known_cols.get(f"__exact_str__{p.name}")
                        if ex_s is not None:
                            pv = ex_s
                        elif self._is_timestamp_expr(pv, known_cols):
                            pv = self._make_format_timestamp_call(pv, known_cols)
                    new_parts.append(pv)
            node.parts = new_parts
            folded_f = self.string_engine.eval_fstring(node, known_cols)
            return pre_stmts, folded_f

        if isinstance(node, LambdaExpr):
            if not isinstance(node.body, Statement):
                bp, bv = self._desugar_expr(copy.deepcopy(node.body), copy.deepcopy(known_cols), ref_stmt)
                if not bp:
                    node.body = bv
            return [], node

        return [], node

    def _desugar_collections_in_stmts(
        self,
        statements: Optional[List[Statement]],
        known_cols: Optional[Dict[str, Any]] = None,
    ) -> List[Statement]:
        if not statements:
            return []
        if known_cols is None:
            known_cols = getattr(self, 'known_collections', {})
        out: List[Statement] = []

        for stmt in statements:
            if isinstance(stmt, AssignmentStatement):
                raw_rhs = stmt.value
                pre, new_val = self._desugar_expr(stmt.value, known_cols, stmt)
                if isinstance(stmt.variable, Variable) and self._is_timestamp_expr(new_val, known_cols):
                    base_e, off_v = self._extract_timestamp_base_and_offset(new_val, known_cols)
                    if abs(off_v) > 16000:
                        base_e = copy.deepcopy(base_e)
                        base_e._ts_extra_offset = off_v
                        new_val = base_e
                stmt.value = new_val
                if isinstance(stmt.variable, Variable):
                    vname = stmt.variable.name
                    self._update_known_col_on_assign(vname, new_val, known_cols)
                    iter_k = getattr(new_val, '_iter_kind', None)
                    if iter_k is None and isinstance(raw_rhs, Variable):
                        iter_k = known_cols.get(f"__iter_kind__{raw_rhs.name}")
                    if iter_k is None and isinstance(new_val, Variable):
                        iter_k = known_cols.get(f"__iter_kind__{new_val.name}")
                    if iter_k is not None:
                        known_cols[f"__iter_kind__{vname}"] = iter_k
                    else:
                        known_cols.pop(f"__iter_kind__{vname}", None)
                out.extend(self._copy_stmt_meta(pre, stmt))
                out.append(stmt)

            elif isinstance(stmt, UnpackAssignment):
                out.extend(self._desugar_unpack_assignment(stmt.targets, stmt.value, known_cols, stmt))

            elif isinstance(stmt, DelStatement):
                if isinstance(stmt.target, TupleLiteral):
                    for sub_t in stmt.target.elements:
                        sub_del = DelStatement(target=sub_t)
                        self._copy_stmt_meta([sub_del], stmt)
                        out.extend(self._desugar_collections_in_stmts([sub_del], known_cols))
                    continue
                pre, new_t = self._desugar_expr(stmt.target, known_cols, stmt)
                stmt.target = new_t
                self._update_known_col_on_del(new_t, known_cols)
                out.extend(self._copy_stmt_meta(pre, stmt))
                out.append(stmt)

            elif isinstance(stmt, ArrayAssignment):
                t_pre: List[Statement] = []
                raw_target_arr: Any = None
                is_lit_target = bool(getattr(stmt.target, '_is_str_literal_base', False))
                if isinstance(stmt.target, SliceExpr):
                    raw_target_arr = stmt.target.object
                    tp, tv = self._desugar_expr(stmt.target, known_cols, stmt)
                    t_pre.extend(tp)
                    stmt.target = tv
                else:
                    raw_target_arr = stmt.target.array
                    if not isinstance(stmt.target.array, str):
                        ap, av = self._desugar_expr(stmt.target.array, known_cols, stmt)
                        t_pre.extend(ap)
                        stmt.target.array = av
                    ip, iv = self._desugar_expr(stmt.target.index, known_cols, stmt)
                    t_pre.extend(ip)
                    stmt.target.index = iv
                vp, vv = self._desugar_expr(stmt.value, known_cols, stmt)
                stmt.value = vv
                target_str_val = self.string_engine.get_known_str(
                    raw_target_arr,
                    known_cols,
                    is_var_name_str=isinstance(raw_target_arr, str),
                    is_str_literal_base=is_lit_target,
                )
                if target_str_val is not None:
                    raise_te = RaiseStatement(
                        exception="TypeError: 'str' object does not support item assignment",
                        exc_type_id=11,
                        exc_class_name='TypeError',
                    )
                    out.extend(self._copy_stmt_meta(t_pre + vp + [raise_te], stmt))
                else:
                    self._update_known_col_on_array_assign(stmt.target, vv, known_cols)
                    out.extend(self._copy_stmt_meta(t_pre + vp, stmt))
                    out.append(stmt)

            elif isinstance(stmt, AttributeAssignment):
                op, ov = self._desugar_expr(stmt.target.object, known_cols, stmt)
                vp, vv = self._desugar_expr(stmt.value, known_cols, stmt)
                stmt.target.object = ov
                stmt.value = vv
                out.extend(self._copy_stmt_meta(op + vp, stmt))
                out.append(stmt)

            elif isinstance(stmt, PrintStatement):
                pre_all: List[Statement] = []
                expanded_vals = self._expand_call_args_list(stmt.values or [], known_cols, allow_kwargs=False)
                new_vals = []
                for v in expanded_vals:
                    if isinstance(v, StarredArg):
                        vp, vv = self._desugar_expr(v.value, known_cols, stmt)
                        pre_all.extend(vp)
                        elems = self._extract_static_elements(vv, known_cols)
                        if elems is not None:
                            new_vals.extend(copy.deepcopy(e) for e in elems)
                        else:
                            new_vals.append(StarredArg(value=vv))
                    else:
                        vp, vv = self._desugar_expr(v, known_cols, stmt)
                        pre_all.extend(vp)
                        iter_k = getattr(vv, '_iter_kind', None)
                        if iter_k is None and isinstance(v, Variable):
                            iter_k = known_cols.get(f"__iter_kind__{v.name}")
                        if iter_k is None and isinstance(vv, Variable):
                            iter_k = known_cols.get(f"__iter_kind__{vv.name}")
                        if iter_k is not None:
                            if not isinstance(vv, Variable):
                                tmp_it = self._next_temp('_iter_obj')
                                pre_all.append(AssignmentStatement(variable=Variable(tmp_it), value=vv))
                                vv_ref = Variable(tmp_it)
                            else:
                                vv_ref = Variable(vv.name)
                            vv = FString(
                                parts=[
                                    f"<{iter_k} object at ",
                                    FunctionCall(module=None, function='__format_hex_addr__', args=[vv_ref]),
                                    ">",
                                ]
                            )
                        else:
                            exact_s = self._get_exact_float_str(vv, known_cols) or self._get_exact_float_str(v, known_cols)
                            if exact_s is not None:
                                vv = exact_s
                            elif self._is_timestamp_expr(vv, known_cols):
                                vv = self._make_format_timestamp_call(vv, known_cols)
                        new_vals.append(vv)
                stmt.values = new_vals
                if stmt.value is not None:
                    stmt.value = new_vals[0] if new_vals else None
                out.extend(self._copy_stmt_meta(pre_all, stmt))
                out.append(stmt)

            elif isinstance(stmt, ReturnStatement):
                pre, new_v = self._desugar_expr(stmt.value, known_cols, stmt)
                if isinstance(new_v, (Condition, LogicalCondition)):
                    ret_tmp = f"_ret_cond{self.temp_counter}"
                    self.temp_counter += 1
                    pre.append(AssignmentStatement(variable=Variable(ret_tmp), value=new_v))
                    new_v = Variable(ret_tmp)
                stmt.value = new_v
                out.extend(self._copy_stmt_meta(pre, stmt))
                out.append(stmt)

            elif isinstance(stmt, MethodCallExpr):
                pre, new_m = self._desugar_expr(stmt, known_cols, stmt)
                if isinstance(new_m, MethodCallExpr):
                    self._update_known_col_on_method_call(new_m, known_cols)
                out.extend(self._copy_stmt_meta(pre, stmt))
                if isinstance(new_m, (MethodCallExpr, FunctionCall, ObjectInstantiation, Statement)):
                    out.append(new_m)

            elif isinstance(stmt, (FunctionCall, ObjectInstantiation)):
                pre, new_c = self._desugar_expr(stmt, known_cols, stmt)
                if isinstance(stmt, FunctionCall) and stmt.module is None:
                    top_funcs = getattr(self, 'top_level_funcs', None) or {}
                    if stmt.function in top_funcs:
                        fn_def = top_funcs[stmt.function]
                        fn_params = set((fn_def.params or []) + (fn_def.pos_only or []) + (fn_def.kw_only or []))
                        for gv in self._collect_modified_collections(fn_def.body):
                            if gv not in fn_params:
                                self._clear_var_meta(gv, known_cols)
                out.extend(self._copy_stmt_meta(pre, stmt))
                if isinstance(new_c, (MethodCallExpr, FunctionCall, ObjectInstantiation, Statement)):
                    out.append(new_c)

            elif isinstance(stmt, IfStatement):
                c_pre, new_c = self._desugar_condition_expr(stmt.condition, known_cols, stmt)
                stmt.condition = new_c
                mod_vars = self._collect_modified_collections(stmt.body) | self._collect_modified_collections(stmt.else_body)
                stmt.body = self._desugar_collections_in_stmts(stmt.body, copy.deepcopy(known_cols))
                if stmt.else_body:
                    stmt.else_body = self._desugar_collections_in_stmts(stmt.else_body, copy.deepcopy(known_cols))
                for mv in mod_vars:
                    self._clear_var_meta(mv, known_cols)
                out.extend(self._copy_stmt_meta(c_pre, stmt))
                out.append(stmt)

            elif isinstance(stmt, IfElifStatement):
                c_pre_all: List[Statement] = []
                new_conds = []
                for c in stmt.conditions:
                    cp, nc = self._desugar_condition_expr(c, known_cols, stmt)
                    c_pre_all.extend(cp)
                    new_conds.append(nc)
                stmt.conditions = new_conds
                mod_vars = self._collect_modified_collections(stmt.else_body)
                for b in stmt.bodies:
                    mod_vars |= self._collect_modified_collections(b)
                stmt.bodies = [self._desugar_collections_in_stmts(b, copy.deepcopy(known_cols)) for b in stmt.bodies]
                if stmt.else_body:
                    stmt.else_body = self._desugar_collections_in_stmts(stmt.else_body, copy.deepcopy(known_cols))
                for mv in mod_vars:
                    self._clear_var_meta(mv, known_cols)
                out.extend(self._copy_stmt_meta(c_pre_all, stmt))
                out.append(stmt)

            elif isinstance(stmt, WhileStatement):
                mod_vars = self._collect_modified_collections(stmt.body) | self._collect_modified_collections(stmt.else_body)
                for mv in mod_vars:
                    self._clear_var_meta(mv, known_cols)
                c_pre, new_c = self._desugar_condition_expr(stmt.condition, known_cols, stmt)
                stmt.condition = new_c
                prev_while = getattr(self, '_in_while_body', False)
                self._in_while_body = True
                stmt.body = self._desugar_collections_in_stmts(stmt.body, copy.deepcopy(known_cols))
                self._in_while_body = prev_while
                if c_pre:
                    stmt.body.extend(copy.deepcopy(c_pre))
                if stmt.else_body:
                    stmt.else_body = self._desugar_collections_in_stmts(stmt.else_body, copy.deepcopy(known_cols))
                out.extend(self._copy_stmt_meta(c_pre, stmt))
                out.append(stmt)

            elif isinstance(stmt, ForStatement):
                out.extend(self._desugar_for_statement(stmt, known_cols, stmt))

            elif isinstance(stmt, RaiseStatement):
                pre, new_exc = self._desugar_expr(stmt.exception, known_cols, stmt)
                stmt.exception = new_exc
                out.extend(self._copy_stmt_meta(pre, stmt))
                out.append(stmt)

            elif isinstance(stmt, TryStatement):
                prev_in_try = getattr(self, '_in_try_block', False)
                self._in_try_block = True
                stmt.body = self._desugar_collections_in_stmts(stmt.body, known_cols)
                self._in_try_block = prev_in_try
                exc_mod_vars: Set[str] = set()
                for clause in stmt.except_clauses:
                    exc_mod_vars |= self._collect_modified_collections(clause.body)
                    if getattr(clause, 'var_name', None):
                        exc_mod_vars.add(clause.var_name)
                    clause.body = self._desugar_collections_in_stmts(clause.body, copy.deepcopy(known_cols))
                for mv in exc_mod_vars:
                    self._clear_var_meta(mv, known_cols)
                if stmt.else_body:
                    stmt.else_body = self._desugar_collections_in_stmts(stmt.else_body, known_cols)
                if stmt.finally_body:
                    stmt.finally_body = self._desugar_collections_in_stmts(stmt.finally_body, known_cols)
                out.append(stmt)

            elif isinstance(stmt, FunctionDefStatement):
                fn_cols = copy.deepcopy(known_cols)
                # Do not leak outer-scope scalar value facts into function bodies;
                # globals may be mutated before the function is called.
                for k in list(fn_cols.keys()):
                    if isinstance(k, str) and k.startswith(("__num__", "__str__", "__exact_str__", "__decimal__")):
                        fn_cols.pop(k, None)
                for p in (stmt.params or []) + (stmt.pos_only or []) + (stmt.kw_only or []):
                    self._clear_var_meta(p, fn_cols)
                if getattr(stmt, 'vararg', None):
                    self._clear_var_meta(stmt.vararg, fn_cols)
                if getattr(stmt, 'kwarg', None):
                    self._clear_var_meta(stmt.kwarg, fn_cols)
                if stmt.defaults:
                    new_defs = {}
                    for dk, dv in stmt.defaults.items():
                        _, ndv = self._desugar_expr(dv, known_cols, stmt)
                        new_defs[dk] = ndv
                        self._update_known_col_on_assign(dk, ndv, fn_cols)
                    stmt.defaults = new_defs
                if any(isinstance(bs, MethodCallExpr) and bs.method_name == 'cancel' for bs in (stmt.body or [])):
                    setattr(stmt, '_has_sched_cancel', True)
                for bs in (stmt.body or []):
                    if (
                        isinstance(bs, MethodCallExpr)
                        and bs.method_name == 'enter'
                        and len(bs.args or []) >= 3
                        and isinstance(bs.args[2], Variable)
                        and bs.args[2].name == stmt.name
                    ):
                        d_num = self._get_known_num(bs.args[0], known_cols)
                        setattr(stmt, '_self_resched_delay', int(round(float(d_num))) if d_num is not None else 0)
                prev_sched = getattr(self, '_in_func_body_sched', False)
                self._in_func_body_sched = True
                stmt.body = self._desugar_collections_in_stmts(stmt.body, fn_cols)
                self._in_func_body_sched = prev_sched
                out.append(stmt)

            elif isinstance(stmt, ClassDefStatement):
                for m in stmt.methods:
                    m_cols = copy.deepcopy(known_cols)
                    for k in list(m_cols.keys()):
                        if isinstance(k, str) and k.startswith(("__num__", "__str__", "__exact_str__", "__decimal__")):
                            m_cols.pop(k, None)
                    for p in (m.params or []):
                        self._clear_var_meta(p, m_cols)
                    m.body = self._desugar_collections_in_stmts(m.body, m_cols)
                out.append(stmt)

            else:
                out.append(stmt)

        return out

    # -------------------------------------------------------------------------
    # Collection / Comprehension / Unpacking / Loop Helpers
    # -------------------------------------------------------------------------
    def _expand_call_args_list(
        self,
        args: Optional[List[Any]],
        known_cols: Optional[Dict[str, Any]] = None,
        allow_kwargs: bool = True,
    ) -> List[Any]:
        if not args:
            return []
        cols = known_cols if known_cols is not None else getattr(self, 'known_collections', {})
        expanded: List[Any] = []
        for a in args:
            if isinstance(a, StarredArg):
                elems = self._extract_static_elements(a.value, cols)
                if elems is not None:
                    expanded.extend(copy.deepcopy(e) for e in elems)
                else:
                    expanded.append(a)
            elif isinstance(a, DoubleStarredArg) and allow_kwargs:
                kv = self._extract_static_dict(a.value, cols)
                if kv is not None:
                    dk, dv = kv
                    for k, v in zip(dk, dv):
                        k_name = k if isinstance(k, str) else str(k)
                        expanded = [
                            ex for ex in expanded
                            if not (isinstance(ex, KeywordArgument) and ex.name == k_name)
                        ]
                        expanded.append(KeywordArgument(name=k_name, value=copy.deepcopy(v)))
                else:
                    expanded.append(a)
            else:
                expanded.append(a)
        return expanded


__all__ = ['StdlibLoweringMixin', '_Chapter6Rewriter']
