# tensorlang/semantics/__init__.py
from .symbol_table import SymbolTable, Symbol, SymbolKind
from .type_checker import TypeChecker, UnifiedTypeChecker
from .analyzer import SemanticAnalyzer, UnifiedSemanticAnalyzer
from .desugar import FunctionDesugaringPass

__all__ = [
    'SymbolTable',
    'Symbol',
    'SymbolKind',
    'TypeChecker',
    'UnifiedTypeChecker',
    'SemanticAnalyzer',
    'UnifiedSemanticAnalyzer',
    'FunctionDesugaringPass',
]
