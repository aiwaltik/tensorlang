# tensorlang/optimizer/base_pass.py
from abc import ABC, abstractmethod
from typing import Any

class OptimizationPass(ABC):
    """Base class for all optimization passes."""
    name: str = "base_pass"

    @abstractmethod
    def run(self, target: Any) -> Any:
        pass
