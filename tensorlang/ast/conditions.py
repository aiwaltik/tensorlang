# tensorlang/ast/conditions.py
from dataclasses import dataclass
from typing import Any
from .base import ASTNode

@dataclass
class Condition(ASTNode):
    """Comparison condition (left op right, e.g. a == b, x < y)."""
    left: Any
    operator: str
    right: Any

@dataclass
class LogicalCondition(ASTNode):
    """Logical compound condition (cond1 'and'/'or' cond2)."""
    left: Any
    operator: str
    right: Any
