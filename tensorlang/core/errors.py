# tensorlang/core/errors.py
from typing import Optional
from .source_loc import SourceLocation

class TensorLangError(Exception):
    """Base exception for all TensorLang compiler errors."""
    def __init__(self, message: str, location: Optional[SourceLocation] = None):
        self.message = message
        self.location = location
        loc_str = f" [{location}]" if location else ""
        super().__init__(f"{message}{loc_str}")

class CompileError(TensorLangError):
    """General compilation error."""
    pass

class ParseError(TensorLangError):
    """Syntax and parsing error."""
    pass

class TypeCheckError(TensorLangError):
    """Type checking and semantic error."""
    pass

class CodegenError(TensorLangError):
    """Code generation error."""
    pass

class LinkerError(TensorLangError):
    """Runtime assembly linking / resolution error."""
    pass
