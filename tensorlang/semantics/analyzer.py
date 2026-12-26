# tensorlang/semantics/analyzer.py
"""
Facade module re-exporting `SemanticAnalyzer` (`UnifiedSemanticAnalyzer`)
from `tensorlang.semantics.type_inference`.
"""

from tensorlang.semantics.type_inference import (
    SemanticAnalyzer,
    UnifiedSemanticAnalyzer,
)

__all__ = [
    "SemanticAnalyzer",
    "UnifiedSemanticAnalyzer",
]
