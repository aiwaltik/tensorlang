# tensorlang/core/source_loc.py
from dataclasses import dataclass
from typing import Optional

@dataclass
class SourceLocation:
    """Represents a location in a source file."""
    file_path: Optional[str] = None
    line: int = 1
    column: int = 1

    def __str__(self) -> str:
        loc = f"{self.line}:{self.column}"
        if self.file_path:
            return f"{self.file_path}:{loc}"
        return loc
