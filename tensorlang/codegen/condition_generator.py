"""Backward-compatible facade for condition code generation.

Re-exports ConditionEmitter and ConditionGenerator from cond_emitter.
"""

from .cond_emitter import (
    ConditionEmitter,
    ConditionGenerator,
    _FLOAT_REL_JUMP_TABLE,
    _INT_FALSE_JUMP_TABLE,
    _LEX_FALSE_JUMP_TABLE,
)

__all__ = [
    "ConditionEmitter",
    "ConditionGenerator",
    "_FLOAT_REL_JUMP_TABLE",
    "_INT_FALSE_JUMP_TABLE",
    "_LEX_FALSE_JUMP_TABLE",
]
