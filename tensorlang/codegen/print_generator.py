"""Backward-compatible facade for print statement code generation.

Re-exports PrintEmitter and PrintGenerator from print_emitter.
"""

from .print_emitter import PrintEmitter, PrintGenerator

__all__ = [
    "PrintEmitter",
    "PrintGenerator",
]
