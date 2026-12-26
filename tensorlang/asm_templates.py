# tensorlang/asm_templates.py
from typing import Dict, List
from tensorlang.runtime.asm_repo import ASMRepository
from tensorlang.runtime.headers import PROGRAM_HEADER, KERNEL_HEADER, BOOT_HEADER

class ASMTemplates:
    """Access to modular assembly templates and headers."""
    _repo = ASMRepository.get_instance()

    PROGRAM_HEADER = PROGRAM_HEADER
    KERNEL_HEADER = KERNEL_HEADER
    BOOT_HEADER = BOOT_HEADER

    STANDARD_FUNCTIONS = _repo.functions

    @classmethod
    def get_function(cls, name: str) -> List[str]:
        return cls._repo.get_function(name)

    @classmethod
    def add_function(cls, name: str, template: List[str]):
        cls._repo.add_function(name, template)
