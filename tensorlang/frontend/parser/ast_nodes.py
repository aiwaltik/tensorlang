# tensorlang/frontend/parser/ast_nodes.py
from typing import Any, Dict, List, Optional
from tensorlang.ast import *
from tensorlang.ast import (
    ASTNode,
    Statement,
    IfElifStatement,
    ClassDefStatement,
    Condition,
    LogicalCondition,
    Variable,
)
from tensorlang.ast.visitor import ASTTransformer


class MatchCase(ASTNode):
    def __init__(
        self,
        patterns: List[Any],
        body: List[Statement],
        guard: Any = None,
        is_wildcard: bool = False,
    ):
        super().__init__()
        self.patterns = patterns if isinstance(patterns, list) else [patterns]
        self.pattern = self.patterns[0] if len(self.patterns) == 1 else self.patterns
        self.body = body
        self.guard = guard
        self.is_wildcard = is_wildcard

    def __repr__(self):
        return f"MatchCase(patterns={self.patterns}, guard={self.guard}, is_wildcard={self.is_wildcard}, body={self.body})"


class MatchStatement(IfElifStatement):
    def __init__(
        self,
        subject: Any,
        cases: List[MatchCase],
        conditions: Optional[List[Any]] = None,
        bodies: Optional[List[List[Statement]]] = None,
        else_body: Optional[List[Statement]] = None,
    ):
        if conditions is None or bodies is None:
            conditions = []
            bodies = []
            for c in cases:
                if c.is_wildcard and c.guard is None:
                    else_body = c.body
                else:
                    pat_conds = []
                    for p in c.patterns:
                        if p == '_' or (isinstance(p, Variable) and p.name in ('_', 'default')):
                            pat_conds.append(Condition(1, '==', 1))
                        else:
                            pat_conds.append(Condition(subject, '==', p))
                    cond = pat_conds[0] if pat_conds else Condition(1, '==', 1)
                    for pc in pat_conds[1:]:
                        cond = LogicalCondition(cond, 'or', pc)
                    if c.guard is not None:
                        cond = LogicalCondition(cond, 'and', c.guard)
                    conditions.append(cond)
                    bodies.append(c.body)
        if not conditions and else_body:
            conditions = [Condition(1, '==', 1)]
            bodies = [else_body]
            else_body = None
        super().__init__(conditions=conditions, bodies=bodies, else_body=else_body)
        self._subject = subject
        self._cases = cases
        self.is_match = True

    @property
    def subject(self) -> Any:
        return self._subject

    @subject.setter
    def subject(self, value: Any) -> None:
        self._subject = value

    @property
    def expr(self) -> Any:
        return self._subject

    @property
    def cases(self) -> List[MatchCase]:
        return self._cases

    @cases.setter
    def cases(self, value: List[MatchCase]) -> None:
        self._cases = value

    def __repr__(self):
        return f"MatchStatement(subject={self._subject}, cases={self._cases})"


class EnumDefStatement(ClassDefStatement):
    def __init__(self, name: str, members: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(name=name, **kwargs)
        self.members = dict(members or {})
        self.is_enum = True

    def __repr__(self):
        return f"EnumDefStatement(name={self.name}, members={self.members})"


ASTTransformer.visit_MatchStatement = ASTTransformer.visit_IfElifStatement
ASTTransformer.visit_EnumDefStatement = ASTTransformer.visit_ClassDefStatement
