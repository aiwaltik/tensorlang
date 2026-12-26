# tensorlang/semantics/desugar.py
"""
Facade module re-exporting `FunctionDesugaringPass` and desugaring mixins
from `tensorlang.semantics.desugar_pkg`.
"""

from tensorlang.semantics.desugar_pkg import (
    CallSpecializerMixin,
    ClosureLifterMixin,
    DesugarContext,
    FunctionDesugaringPass,
    IteratorLowererMixin,
    KnownCollectionsProxy,
    OOPLowererMixin,
    PartialEvalMixin,
    ScopeValidatorMixin,
    StdlibLoweringMixin,
    VarCompileInfo,
    eval_pure_builtin_or_math,
)

__all__ = [
    "FunctionDesugaringPass",
    "VarCompileInfo",
    "KnownCollectionsProxy",
    "DesugarContext",
    "ScopeValidatorMixin",
    "ClosureLifterMixin",
    "CallSpecializerMixin",
    "IteratorLowererMixin",
    "StdlibLoweringMixin",
    "PartialEvalMixin",
    "OOPLowererMixin",
    "eval_pure_builtin_or_math",
]
