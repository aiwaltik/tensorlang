# tensorlang/runtime/__init__.py
from .registry import LibraryRegistry, FunctionSignature
from .modules import register_all_modules, MODULE_CONSTANTS
from .asm_repo import ASMRepository
from .linker import RuntimeLinker
from . import headers

# Initialize global default registry
registry = LibraryRegistry()
register_all_modules(registry)

def get_module_constant(module: str, attribute: str, strict: bool = False):
    return registry.get_constant(module, attribute, strict=strict)

__all__ = [
    'LibraryRegistry',
    'FunctionSignature',
    'ASMRepository',
    'RuntimeLinker',
    'registry',
    'MODULE_CONSTANTS',
    'get_module_constant',
    'headers',
]
