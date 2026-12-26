"""Core 16-bit x86 Real Mode code generator facade.

Re-exports CodeGenerator (and alias CoreGenerator) with Wave C1 ReachabilityAnalyzer
and Wave C2 PeepholeOptimizer / JumpThreadingOptimizer integration.
"""

from .code_generator import CodeGenerator

CoreGenerator = CodeGenerator

__all__ = [
    "CodeGenerator",
    "CoreGenerator",
]
