# tensorlang/ast/literals.py
from dataclasses import dataclass
from typing import Any, List
from .base import ASTNode

@dataclass
class BooleanLiteral(ASTNode):
    """Boolean literal: True or False."""
    value: bool

@dataclass
class ArrayLiteral(ASTNode):
    """Array literal: [elem1, elem2, ...]."""
    elements: List[Any]

@dataclass
class TupleLiteral(ASTNode):
    """Tuple literal: (elem1, elem2, ...)."""
    elements: List[Any]

@dataclass
class DictLiteral(ASTNode):
    """Dictionary literal: {key1: val1, ...}."""
    keys: List[Any]
    values: List[Any]

@dataclass
class SetLiteral(ASTNode):
    """Set literal: {elem1, elem2, ...} or set()/frozenset()."""
    elements: List[Any]
    is_frozen: bool = False

@dataclass
class FString(ASTNode):
    """Formatted string literal: f"hello {name}!"."""
    parts: List[Any]

@dataclass
class FloatLiteral(ASTNode):
    """Floating point literal (fixed point 16.16)."""
    value: int
    exact_float: float = None

    @staticmethod
    def from_float(f: float) -> 'FloatLiteral':
        scaled = round(f * 65536)
        return FloatLiteral(scaled, exact_float=float(f))

    def to_float(self) -> float:
        if self.exact_float is not None:
            return self.exact_float
        return self.value / 65536.0

@dataclass
class ComplexLiteral(ASTNode):
    """Complex number literal: e.g. 1+2j, 2j."""
    real: float
    imag: float

    def __str__(self):
        r = int(self.real) if self.real == int(self.real) else self.real
        i = int(self.imag) if self.imag == int(self.imag) else self.imag
        if self.real != 0:
            sign = "+" if self.imag >= 0 else ""
            return f"({r}{sign}{i}j)"
        else:
            return f"{i}j"

