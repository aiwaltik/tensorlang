# tensorlang/semantics/desugar_pkg/__init__.py
"""
Modular AST Desugaring Package for TensorLang.

Assembles `FunctionDesugaringPass` by composing the specialized pass mixins:
- `ScopeValidatorMixin`: Lexical scope and variable binding validation (`NameError` / `UnboundLocalError`).
- `ClosureLifterMixin`: Decorator application (`@decorator`), lambda lifting, nested `def` closure lifting.
- `CallSpecializerMixin`: Default parameter filling, keyword argument binding, `/` and `*` enforcement,
  and `*vararg` / `**kwarg` specialization.
- `IteratorLowererMixin`: Ternary expressions, sequence unpacking (`a, *b = ...`), comprehensions,
  and `for` loop lowering (`range`, `dict.items/keys/values`, `zip`, `enumerate`, `reversed`, 2D unpacking).
- `StdlibLoweringMixin`: Chapter 6 stdlib preprocessing and lowering (`math`, `decimal`, `locale`,
  `random`, `secrets`, `string`, `time`, `timeit`, `sched`, `py_compile`, `dataclasses`).
- `PartialEvalMixin`: Compile-time constant folding, static collection tracking, and `decimal`/`math` evaluation.
- `OOPLowererMixin`: Class hierarchy, `@dataclass`, `@property`, `@staticmethod`, `super()`, name mangling,
  and dunder operator lowering.
"""

import copy
from decimal import (
    ROUND_05UP,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
)
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from tensorlang.ast import (
    ClassDefStatement,
    FunctionDefStatement,
    Program,
    Statement,
)
from tensorlang.semantics.string_engine import StringEngine

from .closures import ClosureLifterMixin
from .context import DesugarContext, KnownCollectionsProxy, VarCompileInfo
from .inliner import FunctionInlinerMixin
from .iterators import IteratorLowererMixin
from .oop_lowerer import OOPLowererMixin
from .partial_eval import (
    PURE_BUILTIN_NAMES,
    PURE_MATH_BINARY_FLOAT_FUNCS,
    PURE_MATH_BOOL_FUNCS,
    PURE_MATH_UNARY_FLOAT_FUNCS,
    PURE_MATH_UNARY_INT_FUNCS,
    PartialEvalMixin,
    eval_pure_builtin_or_math,
)
from .scope_validator import ScopeValidatorMixin
from .specializer import CallSpecializerMixin
from .stdlib_lowering import StdlibLoweringMixin, _Chapter6Rewriter


class _DesugarPassMeta(type):
    """
    Metaclass for `FunctionDesugaringPass` that normalizes redundant mixin base classes
    when test harnesses subclass `(SomeMixin, FunctionDesugaringPass)`.
    """

    def __new__(mcs, name: str, bases: Tuple[type, ...], namespace: Dict[str, Any], **kwargs: Any):
        if len(bases) > 1:
            filtered_bases = tuple(
                b for b in bases
                if not any(
                    b is not other and isinstance(other, type) and issubclass(other, b)
                    for other in bases
                )
            )
            if filtered_bases:
                bases = filtered_bases
        return super().__new__(mcs, name, bases, namespace, **kwargs)


class FunctionDesugaringPass(
    ScopeValidatorMixin,
    ClosureLifterMixin,
    CallSpecializerMixin,
    FunctionInlinerMixin,
    IteratorLowererMixin,
    StdlibLoweringMixin,
    PartialEvalMixin,
    OOPLowererMixin,
    metaclass=_DesugarPassMeta,
):
    """
    Performs high-level AST desugaring prior to semantic analysis and code generation:
    1. Chapter 6 stdlib preprocessing and static collection/expression partial evaluation.
    2. Object-oriented lowering (classes, inheritance, properties, dataclasses, operator overloading).
    3. Decorator application (`@decorator`) with `*args` and `args[i]` expansion.
    4. Lambda lifting and nested function / closure lifting with `global` and `nonlocal` binding.
    5. Lexical scope validation (`NameError` / `UnboundLocalError`) and global shadowing isolation.
    6. Call normalization (defaults, keyword arguments, `/` and `*` checks, `*vararg` and `**kwarg` specialization).
    """

    BUILTIN_MODULES: Set[str] = {
        'vga', 'color', 'keyb', 'mouse', 'net', 'cpu', 'os', 'time', 'random', 'math',
        're', 'gui', 'tcss', 'keyboard', 'string', 'secrets', 'locale', 'decimal',
        'dataclasses', 'timeit', 'sched', 'py_compile', 'abc',
        'mem', 'irq', 'bios', 'boot', 'serial', 'cmos', 'speaker', 'pci', 'pic', 'pit', 'sync', 'alloc', 'vram',
    }

    BUILTIN_FUNCTIONS: Set[str] = {
        'print', 'len', 'range', 'int', 'float', 'str', 'bool', 'chr', 'ord', 'round',
        'type', 'id', 'repr', 'hash', 'list', 'tuple', 'dict', 'set', 'frozenset',
        'sorted', 'reversed', 'zip', 'enumerate', 'all', 'any', 'filter', 'map',
        'slice', 'copy', 'deepcopy', 'input', 'input_num', 'abs', 'min', 'max', 'sum',
        'pow', 'divmod', 'hex', 'bin', 'oct', 'isinstance', 'super', 'object',
        'property', 'staticmethod', 'abstractmethod',
        '__format_bin__', '__format_spec__', '__format_hex_addr__',
        'getch', 'check_key', 'pop_char', 'cpu_idle', 'ctrl_pressed', 'ustr',
        'button_frame', 'fill_rect', 'rect', 'circle', 'grid', 'update_mouse',
        'syscall', 'syscall0', 'syscall1', 'syscall2', 'syscall3',
        'inb', 'outb', 'inw', 'outw', 'asm', 'peek', 'poke', 'peek16', 'poke16', 'peek32', 'poke32',
        'malloc', 'free', 'realloc', 'memcpy', 'memset', 'memcmp',
    }

    STD_EXCEPTIONS: Set[str] = {
        'BaseException', 'Exception', 'ArithmeticError', 'ZeroDivisionError',
        'OverflowError', 'FloatingPointError', 'LookupError', 'IndexError',
        'KeyError', 'ValueError', 'TypeError', 'NameError', 'UnboundLocalError',
        'AttributeError', 'RuntimeError', 'OSError', 'FileNotFoundError',
    }

    BUILTIN_SYMBOLS: Set[str] = set(ScopeValidatorMixin.BUILTIN_SYMBOLS)

    TEMP_VAR_PREFIXES: Tuple[str, ...] = tuple(
        dict.fromkeys(list(ScopeValidatorMixin.TEMP_VAR_PREFIXES) + ['_ri_'])
    )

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

    STDLIB_EXPORTS: Dict[str, Set[str]] = StdlibLoweringMixin.STDLIB_EXPORTS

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

    RU_MONTH_ABBR: Tuple[str, ...] = (
        "", "янв", "фев", "мар", "апр", "май", "июн",
        "июл", "авг", "сен", "окт", "ноя", "дек",
    )
    RU_MONTH_FULL: Tuple[str, ...] = (
        "", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
        "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
    )
    RU_WDAY_ABBR: Tuple[str, ...] = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
    RU_WDAY_FULL: Tuple[str, ...] = (
        "понедельник", "вторник", "среда", "четверг",
        "пятница", "суббота", "воскресенье",
    )
    EN_MONTH_ABBR: Tuple[str, ...] = (
        "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    )
    EN_MONTH_FULL: Tuple[str, ...] = (
        "", "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    )
    EN_WDAY_ABBR: Tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    EN_WDAY_FULL: Tuple[str, ...] = (
        "Monday", "Tuesday", "Wednesday", "Thursday",
        "Friday", "Saturday", "Sunday",
    )

    PURE_DESUGARED_STDLIB_MODULES: Set[str] = {
        'secrets', 'string', 'locale', 'decimal', 'dataclasses', 'timeit', 'sched', 'py_compile',
    }

    SHADOWABLE_BUILTIN_FUNCS: Set[str] = {
        'sum', 'min', 'max', 'abs', 'pow', 'divmod', 'round', 'len', 'hex', 'bin', 'oct',
    }

    # Resolve MRO overrides where CallSpecializerMixin defines standalone fallback stubs
    _desugar_collections_in_stmts = StdlibLoweringMixin._desugar_collections_in_stmts
    _extract_static_elements = PartialEvalMixin._extract_static_elements
    _extract_static_dict = PartialEvalMixin._extract_static_dict

    def _copy_stmt_meta(self, stmts: List[Statement], ref_stmt: Optional[Statement]) -> List[Statement]:
        return PartialEvalMixin._copy_stmt_meta(self, stmts, ref_stmt)

    @staticmethod
    def _clear_var_meta(var_name: str, known_cols: Dict[str, Any]) -> None:
        PartialEvalMixin._clear_var_meta(var_name, known_cols)

    def __init__(self) -> None:
        self.lambda_counter: int = 0
        self.temp_counter: int = 0
        self.lifted_functions: List[FunctionDefStatement] = []
        self.vararg_specializations: Dict[Any, FunctionDefStatement] = {}
        self.top_level_funcs: Dict[str, FunctionDefStatement] = {}
        self.has_os_imports: bool = False
        self.top_level_assigned: Set[str] = set()
        self.global_defined_symbols: Set[str] = set()
        self.known_collections: Dict[str, Any] = KnownCollectionsProxy()
        self.current_locale: str = ""
        self.sched_queues: Dict[str, List[Dict[str, Any]]] = {}
        self.sched_cancelled: Set[int] = set()
        self.sched_seq: int = 0
        self.sched_clock: int = 0
        self.classes: Dict[str, ClassDefStatement] = {}
        self.class_attrs: Dict[str, Dict[str, Any]] = {}
        self.class_methods: Dict[str, Dict[str, FunctionDefStatement]] = {}
        self.class_properties: Dict[str, Set[str]] = {}
        self.class_bases: Dict[str, List[str]] = {}
        self.dataclass_fields: Dict[str, List[Tuple[str, str, Any]]] = {}
        self.class_attribute_maps: Dict[str, Dict[str, int]] = {}
        self.class_slot_sizes: Dict[str, int] = {}
        self.max_object_slot_size: int = 128
        self.string_engine: StringEngine = StringEngine(self)

    def _next_temp(self, prefix: str = "_tmp") -> str:
        self.temp_counter += 1
        return f"{prefix}_{self.temp_counter}"

    def desugar(self, statements: Union[Program, List[Statement]]) -> List[Statement]:
        """Desugar a list of AST statements (or a `Program`) and return the desugared statements."""
        if isinstance(statements, Program):
            return self.run(statements).statements
        return self.run(Program(statements=list(statements))).statements

    def run(self, program: Program) -> Program:
        if not isinstance(program, Program):
            return program
        if getattr(program, "_already_desugared", False):
            return program

        self.lambda_counter = 0
        self.temp_counter = 0
        self.lifted_functions = []
        self.vararg_specializations = {}
        self.top_level_funcs = {}
        self.known_collections = KnownCollectionsProxy()
        self.current_locale = ""
        self.sched_queues = {}
        self.sched_cancelled = set()
        self.sched_seq = 0
        self.sched_clock = 0
        self.class_attribute_maps = dict(getattr(program, "class_attribute_maps", {}) or {})
        self.class_slot_sizes = dict(getattr(program, "class_slot_sizes", {}) or {})
        self.max_object_slot_size = getattr(program, "max_object_slot_size", 128)
        self.has_os_imports = self._detect_os_imports(program.statements)
        pre_statements = self._preprocess_chapter6_stmts(program.statements)
        self.top_level_assigned = self._collect_assigned_vars_shallow(pre_statements)

        # Collect top-level function definitions
        for stmt in pre_statements:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs[stmt.name] = stmt

        # Preliminary Chapter 5/6/7 collection & expression desugaring
        statements = self._desugar_collections_in_stmts(pre_statements, self.known_collections)
        if self.lifted_functions:
            statements = list(self.lifted_functions) + statements
            self.lifted_functions = []
        self.top_level_assigned = self._collect_assigned_vars_shallow(statements)
        self.top_level_funcs = {}
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs[stmt.name] = stmt

        # Step 0: Object-oriented desugaring (classes, inheritance, properties, operator overloading)
        statements = self._desugar_oop(statements)
        self.top_level_assigned = self._collect_assigned_vars_shallow(statements)
        self.top_level_funcs = {}
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs[stmt.name] = stmt

        # Step 1: Collect/strip @inline decorators and apply remaining function decorators
        inline_fn_names = self._collect_and_strip_inline_decorators(statements)
        statements = self._apply_decorators(statements)

        # Second pass of collection/expression desugaring after OOP and decorator expansion
        statements = self._desugar_collections_in_stmts(statements, self.known_collections)
        if self.lifted_functions:
            statements = list(self.lifted_functions) + statements
            self.lifted_functions = []
        self.top_level_assigned = self._collect_assigned_vars_shallow(statements)

        # Refresh top-level function table after decorators
        self.top_level_funcs = {}
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs[stmt.name] = stmt

        # Step 2: Validate lexical scopes and lift nested functions, closures, and lambdas
        self.global_defined_symbols = self._collect_global_defined_symbols(statements)
        if not self.has_os_imports:
            top_initial = (
                set(self.BUILTIN_SYMBOLS)
                | set(self.top_level_funcs.keys())
                | self._collect_global_assigned_in_funcs(statements)
            )
            for s in statements:
                if isinstance(s, ClassDefStatement):
                    top_initial.add(s.name)
            self._validate_scope_statements(
                [s for s in statements if not isinstance(s, (FunctionDefStatement, ClassDefStatement))],
                defined_so_far=top_initial,
                outer_visible=set(self.BUILTIN_SYMBOLS) | set(self.top_level_funcs.keys()),
                local_shadowed=set(),
                scope_name="<module>",
            )

        processed_stmts: List[Statement] = []
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement):
                desugared_fn = self._process_function_def(stmt, enclosing_env={})
                processed_stmts.append(desugared_fn)
            elif isinstance(stmt, ClassDefStatement):
                cls_copy = copy.deepcopy(stmt)
                cls_copy.methods = [self._process_function_def(m, enclosing_env={}) for m in cls_copy.methods]
                processed_stmts.append(cls_copy)
            else:
                processed_stmts.append(self._desugar_lambdas_in_node(stmt, enclosing_env={}))

        # Prepend all lifted nested functions and lambdas
        all_stmts = list(self.lifted_functions) + processed_stmts

        # Refresh function table (including class methods)
        self.top_level_funcs = {}
        for stmt in all_stmts:
            if isinstance(stmt, FunctionDefStatement):
                self.top_level_funcs[stmt.name] = stmt
            elif isinstance(stmt, ClassDefStatement):
                for m in stmt.methods:
                    self.top_level_funcs[m.name] = m

        # Step 3: Normalize function calls (defaults, kwargs, pos_only, kw_only, *vararg, **kwarg)
        normalized_stmts = [self._normalize_calls_in_node(s) for s in all_stmts]

        # Strip unspecialized *vararg / **kwarg templates and prepend concrete specializations
        normalized_stmts = [
            s for s in normalized_stmts
            if not (
                isinstance(s, FunctionDefStatement)
                and (getattr(s, 'vararg', None) is not None or getattr(s, 'kwarg', None) is not None)
            )
        ]
        if self.vararg_specializations:
            normalized_stmts = list(self.vararg_specializations.values()) + normalized_stmts

        # Step 4: Expand @inline pure helper functions at call sites
        if inline_fn_names:
            normalized_stmts = self._apply_inline_functions(normalized_stmts, inline_fn_names)

        program.statements = normalized_stmts
        program._already_desugared = True
        program.class_attribute_maps = dict(self.class_attribute_maps)
        program.class_slot_sizes = dict(self.class_slot_sizes)
        program.max_object_slot_size = self.max_object_slot_size
        return program


__all__ = [
    "FunctionDesugaringPass",
    "VarCompileInfo",
    "KnownCollectionsProxy",
    "DesugarContext",
    "ScopeValidatorMixin",
    "ClosureLifterMixin",
    "CallSpecializerMixin",
    "FunctionInlinerMixin",
    "IteratorLowererMixin",
    "StdlibLoweringMixin",
    "PartialEvalMixin",
    "OOPLowererMixin",
    "_Chapter6Rewriter",
    "eval_pure_builtin_or_math",
    "PURE_MATH_UNARY_FLOAT_FUNCS",
    "PURE_MATH_BINARY_FLOAT_FUNCS",
    "PURE_MATH_UNARY_INT_FUNCS",
    "PURE_MATH_BOOL_FUNCS",
    "PURE_BUILTIN_NAMES",
]
