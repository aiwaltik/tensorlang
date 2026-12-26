# tensorlang/semantics/type_checker.py
"""
Facade module re-exporting `TypeChecker` (`UnifiedTypeChecker`)
from `tensorlang.semantics.type_inference`.
"""

from tensorlang.semantics.type_inference import (
    TypeChecker,
    UnifiedTypeChecker,
)

__all__ = [
    "TypeChecker",
    "UnifiedTypeChecker",
]
