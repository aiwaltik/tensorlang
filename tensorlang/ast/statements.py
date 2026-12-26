# tensorlang/ast/statements.py
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union
from .base import ASTNode, Statement

@dataclass
class Program(ASTNode):
    """Root node of a program."""
    statements: List[Statement]

@dataclass
class PrintStatement(Statement):
    """Print statement."""
    value: Any = None
    values: List[Any] = field(default_factory=list)
    sep: str = ' '
    end: str = '\n'

    def __post_init__(self):
        if not self.values and self.value is not None:
            self.values = [self.value]
        elif self.values and self.value is None:
            self.value = self.values[0] if len(self.values) == 1 else self.values

@dataclass
class AssignmentStatement(Statement):
    """Variable assignment statement."""
    variable: Any
    value: Any

@dataclass
class IfStatement(Statement):
    """If statement with an optional else block."""
    condition: Any
    body: List[Statement]
    else_body: Optional[List[Statement]] = None

@dataclass
class IfElifStatement(Statement):
    """If statement with multiple elif branches and optional else."""
    conditions: List[Any]
    bodies: List[List[Statement]]
    else_body: Optional[List[Statement]] = None

@dataclass
class WhileStatement(Statement):
    """While loop statement with optional else block."""
    condition: Any
    body: List[Statement]
    else_body: Optional[List[Statement]] = None

@dataclass
class ForStatement(Statement):
    """For loop statement (range or sequence/string iterable) with optional else block."""
    variable: Any
    start: Any = 0
    end: Any = 0
    body: List[Statement] = field(default_factory=list)
    step: Any = 1
    iterable: Optional[Any] = None
    else_body: Optional[List[Statement]] = None

@dataclass
class BreakStatement(Statement):
    """Break statement inside a loop."""
    pass

@dataclass
class ContinueStatement(Statement):
    """Continue statement inside a loop."""
    pass

@dataclass
class ImportStatement(Statement):
    """Module import statement (import mod or from mod import item)."""
    module_name: str
    specific_items: List[str] = field(default_factory=list)
    is_from_star: bool = False
    alias: Optional[str] = None
    item_aliases: Optional[Dict[str, str]] = field(default_factory=dict)

    def __post_init__(self):
        if self.specific_items is None:
            self.specific_items = []
        if self.item_aliases is None:
            self.item_aliases = {}

@dataclass
class FunctionDefStatement(Statement):
    """User function definition statement."""
    name: str
    params: List[str]
    body: List[Statement]
    return_type: Optional[str] = None
    defaults: dict = field(default_factory=dict)
    pos_only: List[str] = field(default_factory=list)
    kw_only: List[str] = field(default_factory=list)
    vararg: Optional[str] = None
    kwarg: Optional[str] = None
    decorators: List[str] = field(default_factory=list)

@dataclass
class GlobalStatement(Statement):
    """Global variable declaration inside a function: global x, y."""
    names: List[str]

@dataclass
class NonlocalStatement(Statement):
    """Nonlocal variable declaration inside a nested function: nonlocal x, y."""
    names: List[str]

@dataclass
class ReturnStatement(Statement):
    """Return statement."""
    value: Optional[Any] = None

@dataclass
class ArrayAssignment(Statement):
    """Indexed array assignment: arr[idx] = val."""
    target: Any
    value: Any

@dataclass
class ClassDefStatement(Statement):
    """Class definition statement."""
    name: str
    methods: List[FunctionDefStatement]
    attributes: List[str] = field(default_factory=list)
    base_class: Optional[str] = None
    base_classes: List[str] = field(default_factory=list)
    class_vars: List[AssignmentStatement] = field(default_factory=list)
    decorators: List[str] = field(default_factory=list)
    dataclass_fields: List[Tuple[str, str, Any]] = field(default_factory=list)

    def __post_init__(self):
        if self.decorators is None:
            self.decorators = []
        if self.dataclass_fields is None:
            self.dataclass_fields = []

@dataclass
class AttributeAssignment(Statement):
    """Object attribute assignment: obj.attr = val."""
    target: Any
    value: Any

@dataclass
class ExceptClause(ASTNode):
    """Single except clause in a try statement: except [exc_types] [as target]:"""
    exc_types: List[str] = field(default_factory=list)
    target: Optional[str] = None
    body: List[Statement] = field(default_factory=list)
    match_all: bool = False
    match_ids: List[int] = field(default_factory=list)
    target_is_obj: bool = False

@dataclass
class TryStatement(Statement):
    """Try / except / else / finally statement."""
    body: List[Statement]
    except_clauses: List[ExceptClause] = field(default_factory=list)
    else_body: Optional[List[Statement]] = None
    finally_body: Optional[List[Statement]] = None

@dataclass
class RaiseStatement(Statement):
    """Raise exception statement: raise [expr]."""
    exception: Optional[Any] = None
    exc_type_id: int = 2
    exc_class_name: Optional[str] = None
    str_func: Optional[str] = None

@dataclass
class UnpackAssignment(Statement):
    """Destructuring / unpacking assignment: a, *b, c = iterable."""
    targets: List[Any]
    value: Any

@dataclass
class DelStatement(Statement):
    """Delete statement: del arr[i], del arr[a:b], del d[k], del var."""
    target: Any


