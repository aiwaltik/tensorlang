# tensorlang/frontend/__init__.py
from .parser.base_parser import Parser
from .preprocessor.import_resolver import ImportResolver
from .tnsx import TNSXTranspiler

__all__ = [
    'Parser',
    'ImportResolver',
    'TNSXTranspiler',
]
