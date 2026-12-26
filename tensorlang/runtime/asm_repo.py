# tensorlang/runtime/asm_repo.py
import os
from typing import Dict, List, Optional

class ASMRepository:
    """
    Manages loading and indexing of modular assembly templates and headers.
    Automatically discovers and reads .asm files from tensorlang/runtime/asm/.
    """
    _instance: Optional['ASMRepository'] = None

    def __init__(self):
        self.base_dir = os.path.join(os.path.dirname(__file__), "asm")
        self._functions: Dict[str, List[str]] = {}
        self._headers: Dict[str, List[str]] = {}
        self._loaded = False

    @classmethod
    def get_instance(cls) -> 'ASMRepository':
        if cls._instance is None:
            cls._instance = ASMRepository()
            cls._instance.load_all()
        return cls._instance

    def load_all(self):
        """Discovers and caches all assembly routines from disk."""
        if self._loaded:
            return

        if not os.path.exists(self.base_dir):
            return

        for root, dirs, files in os.walk(self.base_dir):
            for file in files:
                if not file.endswith(".asm"):
                    continue

                full_path = os.path.join(root, file)
                name = os.path.splitext(file)[0]

                try:
                    with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                        lines = [line.rstrip("\r\n") for line in f.readlines()]
                except Exception as e:
                    print(f"[-] Warning: Failed to read {full_path}: {e}")
                    continue

                rel_dir = os.path.relpath(root, self.base_dir)
                if rel_dir == "headers":
                    self._headers[name] = lines
                else:
                    self._functions[name] = lines

        self._loaded = True

    def get_function(self, name: str) -> List[str]:
        """Returns the assembly lines for the given function name."""
        return self._functions.get(name, [])

    def add_function(self, name: str, lines: List[str]):
        """Dynamically registers or overrides a function template."""
        self._functions[name] = lines

    def get_header(self, header_name: str) -> List[str]:
        """Returns lines for a named header (e.g. 'kernel_header', 'program_header', 'boot_header')."""
        return self._headers.get(header_name, [])

    @property
    def functions(self) -> Dict[str, List[str]]:
        return self._functions

    @property
    def headers(self) -> Dict[str, List[str]]:
        return self._headers
