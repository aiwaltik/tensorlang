# tensorlang/optimizer/ast_passes/__init__.py
from .constant_folding import ConstantFoldingPass
from .constant_propagation import ConstantPropagationPass
from .dead_code import DeadCodeEliminationPass
from .strength_reduction import StrengthReductionPass

__all__ = [
    'ConstantFoldingPass',
    'ConstantPropagationPass',
    'DeadCodeEliminationPass',
    'StrengthReductionPass',
]
