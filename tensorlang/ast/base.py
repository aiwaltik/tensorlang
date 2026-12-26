# tensorlang/ast/base.py
from typing import Optional
from tensorlang.core.source_loc import SourceLocation

class ASTNode:
    """Base class for all AST nodes."""
    def __init__(self, location: Optional[SourceLocation] = None):
        self.location = location

class Statement(ASTNode):
    """Base class for statement nodes."""
    pass

class ExpressionNode(ASTNode):
    """Base class for expression nodes."""
    pass
