"""
TensorLang OS Compiler & Toolchain
"""

__version__ = "1.0.0"

from .compiler import TensorLangCompiler
from .assembler import Assembler
from .asm_templates import ASMTemplates
from .library import registry, MODULE_CONSTANTS, get_module_constant

__all__ = [
    'TensorLangCompiler',
    'Assembler',
    'ASMTemplates',
    'registry',
    'MODULE_CONSTANTS',
    'get_module_constant',
]
