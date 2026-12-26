# tensorlang/optimizer/pipeline.py
from typing import List
from tensorlang.ast import Program
from .ast_passes import (
    ConstantFoldingPass,
    ConstantPropagationPass,
    DeadCodeEliminationPass,
    StrengthReductionPass,
)
from .asm_passes.peephole import ASMPeepholeOptimizer


class OptimizationPipeline:
    """
    Orchestrates multi-level optimization passes (AST-level and ASM-level)
    according to requested optimization level (0, 1, 2).
    """
    def __init__(self, opt_level: int = 1):
        self.opt_level = opt_level
        self.ast_passes = []
        self.asm_passes = []

        if opt_level >= 1:
            self.ast_passes.extend([
                ConstantFoldingPass(),
                ConstantPropagationPass(),
                ConstantFoldingPass(),
                StrengthReductionPass(),
                DeadCodeEliminationPass()
            ])
            self.asm_passes.append(ASMPeepholeOptimizer())

        if opt_level >= 2:
            self.ast_passes.extend([
                ConstantPropagationPass(),
                ConstantFoldingPass(),
                StrengthReductionPass(),
                DeadCodeEliminationPass()
            ])

    def optimize_ast(self, ast: Program) -> Program:
        """Executes all AST optimization passes sequentially."""
        current = ast
        for p in self.ast_passes:
            current = p.run(current)
        return current

    def optimize_asm(self, asm_lines: List[str]) -> List[str]:
        """Executes all ASM peephole and instruction optimization passes."""
        current = asm_lines
        for p in self.asm_passes:
            current = p.run(current)
        return current
