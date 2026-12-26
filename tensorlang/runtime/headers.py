# tensorlang/runtime/headers.py
from .asm_repo import ASMRepository

_repo = ASMRepository.get_instance()

PROGRAM_HEADER = _repo.get_header("program_header")
KERNEL_HEADER = _repo.get_header("kernel_header")
BOOT_HEADER = _repo.get_header("boot_header")
