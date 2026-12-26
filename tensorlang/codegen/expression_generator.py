"""Backward-compatible facade for expression code generation.

Re-exports ExpressionEmitter and ExpressionGenerator from expr_emitter.
"""

from .expr_emitter import ExpressionEmitter, ExpressionGenerator

__all__ = [
    "ExpressionEmitter",
    "ExpressionGenerator",
]
