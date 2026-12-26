# tensorlang/ast/expressions.py
from dataclasses import dataclass, field
from typing import Any, List, Optional
from .base import ASTNode, Statement

@dataclass
class Variable(ASTNode):
    """Variable reference."""
    name: str

@dataclass
class KeywordArgument(ASTNode):
    """Keyword/named argument in a function call (e.g. end='', sep=' ')."""
    name: str
    value: Any

@dataclass
class FunctionCall(Statement):
    """Function call expression / statement."""
    module: Optional[str]
    function: str
    args: List[Any] = field(default_factory=list)

@dataclass
class Expression(ASTNode):
    """Arithmetic or binary expression."""
    left: Any
    operator: str
    right: Any

@dataclass
class StringConcat(ASTNode):
    """String concatenation expression."""
    left: Any
    right: Any

@dataclass
class ArrayAccess(ASTNode):
    """Array indexing expression: array[index]."""
    array: str
    index: Any

@dataclass
class AttributeAccess(ASTNode):
    """Object attribute access: object.attribute."""
    object: str
    attribute: str

@dataclass
class ObjectInstantiation(ASTNode):
    """Class instantiation: ClassName(args)."""
    class_name: str
    args: List[Any] = field(default_factory=list)

@dataclass
class MethodCallExpr(ASTNode):
    """Method invocation: object.method_name(args)."""
    object: Any
    method_name: str
    args: List[Any] = field(default_factory=list)

@dataclass
class ModuleAttribute(ASTNode):
    """Module attribute/constant: module.attribute."""
    module: str
    attribute: str

@dataclass
class LambdaExpr(ASTNode):
    """Lambda expression: lambda params: body."""
    params: List[str]
    body: Any
    defaults: dict = field(default_factory=dict)

@dataclass
class StarredArg(ASTNode):
    """Unpacked starred argument in a function call, literal, or assignment: *args."""
    value: Any

@dataclass
class DoubleStarredArg(ASTNode):
    """Unpacked double-starred argument in a function call or dict literal: **kwargs."""
    value: Any

@dataclass
class SliceExpr(ASTNode):
    """Slice expression: object[start:stop:step]."""
    object: Any
    start: Optional[Any] = None
    stop: Optional[Any] = None
    step: Optional[Any] = None

@dataclass
class CompClause(ASTNode):
    """Single 'for target in iterable [if cond ...]' clause in a comprehension."""
    target: Any
    iterable: Any
    conditions: List[Any] = field(default_factory=list)

@dataclass
class ListComp(ASTNode):
    """List/Set/Tuple comprehension: [expr for x in iter if cond]."""
    element: Any
    clauses: List[CompClause] = field(default_factory=list)
    comp_type: str = 'list'

@dataclass
class DictComp(ASTNode):
    """Dict comprehension: {k: v for x in iter if cond}."""
    key: Any
    value: Any
    clauses: List[CompClause] = field(default_factory=list)

@dataclass
class TernaryExpr(ASTNode):
    """Conditional expression: true_expr if condition else false_expr."""
    true_expr: Any
    condition: Any
    false_expr: Any

