# tensorlang/optimizer/asm_passes/peephole.py
from typing import List
from tensorlang.codegen.optimizer.peephole import PeepholeOptimizer


class ASMPeepholeOptimizer(PeepholeOptimizer):
    """
    Unified alias/pass-through wrapper around PeepholeOptimizer.
    When `skip_when_chained` is True (enabled by CodeGenerator when
    PeepholeOptimizer runs immediately afterward), `run`/`optimize` acts as a
    zero-cost pass-through so regex peephole passes do not execute twice.
    """
    name = "asm_peephole"

    def __init__(self, skip_when_chained: bool = False):
        super().__init__()
        self.skip_when_chained = skip_when_chained

    def optimize(self, asm_lines: List[str]) -> List[str]:
        if self.skip_when_chained:
            return asm_lines
        return super().optimize(asm_lines)

    def run(self, asm_lines: List[str]) -> List[str]:
        if self.skip_when_chained:
            return asm_lines
        return super().optimize(asm_lines)
