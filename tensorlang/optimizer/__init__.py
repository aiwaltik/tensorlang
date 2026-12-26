# tensorlang/optimizer/__init__.py
from .pipeline import OptimizationPipeline
from .base_pass import OptimizationPass
from .ast_passes import ConstantFoldingPass, DeadCodeEliminationPass, StrengthReductionPass
from .asm_passes.peephole import ASMPeepholeOptimizer

__all__ = [
    'OptimizationPipeline',
    'OptimizationPass',
    'ConstantFoldingPass',
    'DeadCodeEliminationPass',
    'StrengthReductionPass',
    'ASMPeepholeOptimizer',
]
