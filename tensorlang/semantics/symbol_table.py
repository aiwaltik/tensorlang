# tensorlang/semantics/symbol_table.py
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional

class SymbolKind(Enum):
    VARIABLE = auto()
    FUNCTION = auto()
    CLASS = auto()
    MODULE = auto()
    CONSTANT = auto()

@dataclass
class Symbol:
    name: str
    kind: SymbolKind
    type_name: str = 'unknown'
    params: List[str] = field(default_factory=list)
    id: int = 0
    size: int = 2
    label: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

class SymbolTable:
    """
    Hierarchical symbol table supporting nested scopes (global, function, block).
    """
    def __init__(self, parent: Optional['SymbolTable'] = None, name: str = 'global'):
        self.parent = parent
        self.name = name
        self.symbols: Dict[str, Symbol] = {}

    def define(self, symbol: Symbol):
        self.symbols[symbol.name] = symbol

    def lookup(self, name: str, recursive: bool = True) -> Optional[Symbol]:
        sym = self.symbols.get(name)
        if sym is not None:
            return sym
        if recursive and self.parent is not None:
            return self.parent.lookup(name, recursive=True)
        return None

    def exists(self, name: str, recursive: bool = True) -> bool:
        return self.lookup(name, recursive=recursive) is not None

    def create_child(self, name: str) -> 'SymbolTable':
        return SymbolTable(parent=self, name=name)
