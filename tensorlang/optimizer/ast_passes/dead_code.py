# tensorlang/optimizer/ast_passes/dead_code.py
from tensorlang.ast import (
    ASTTransformer, IfStatement, IfElifStatement, WhileStatement, ForStatement,
    Program, FunctionDefStatement, ClassDefStatement, ReturnStatement, BreakStatement,
    ContinueStatement, BooleanLiteral, FloatLiteral, TryStatement, RaiseStatement,
    UnpackAssignment, DelStatement, ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral,
    SliceExpr, CompClause, ListComp, DictComp, TernaryExpr, StarredArg, DoubleStarredArg,
    FunctionCall, MethodCallExpr, Expression,
)
from tensorlang.optimizer.base_pass import OptimizationPass

_TERMINATORS = (ReturnStatement, BreakStatement, ContinueStatement, RaiseStatement)


def _collection_has_side_effects(node) -> bool:
    if isinstance(node, (FunctionCall, MethodCallExpr)):
        return True
    if isinstance(node, Expression):
        return _collection_has_side_effects(node.left) or _collection_has_side_effects(node.right)
    if isinstance(node, (ArrayLiteral, TupleLiteral, SetLiteral)):
        return any(_collection_has_side_effects(e) for e in node.elements)
    if isinstance(node, DictLiteral):
        return (
            any(k is not None and _collection_has_side_effects(k) for k in node.keys)
            or any(_collection_has_side_effects(v) for v in node.values)
        )
    return False


def _const_truthiness(cond):
    if isinstance(cond, BooleanLiteral):
        return bool(cond.value)
    if isinstance(cond, bool):
        return cond
    if isinstance(cond, int):
        return cond != 0
    if isinstance(cond, FloatLiteral):
        return cond.to_float() != 0.0
    if isinstance(cond, str):
        return len(cond) > 0
    if isinstance(cond, (ArrayLiteral, TupleLiteral, SetLiteral)):
        if not any(isinstance(e, StarredArg) for e in cond.elements) and not _collection_has_side_effects(cond):
            return len(cond.elements) > 0
    if isinstance(cond, DictLiteral):
        if (
            not any(k is None or isinstance(k, DoubleStarredArg) for k in cond.keys)
            and not any(isinstance(v, DoubleStarredArg) for v in cond.values)
            and not _collection_has_side_effects(cond)
        ):
            return len(cond.keys) > 0
    return None


class DeadCodeEliminationPass(OptimizationPass, ASTTransformer):
    """
    Prunes unreachable branches (if 0 / if 1 / elif 0 / elif 1) and statements
    following unconditional jumps (return, break, continue).
    """
    name = "dead_code_elimination"

    def run(self, target):
        return self.visit(target)

    def _clean_statements(self, statements):
        cleaned = []
        for s in statements:
            if s is None:
                continue
            if isinstance(s, list):
                cleaned.extend(self._clean_statements(s))
                if any(isinstance(x, _TERMINATORS) for x in cleaned):
                    break
                continue
            transformed = self.visit(s)
            if transformed is not None:
                if isinstance(transformed, list):
                    cleaned.extend(transformed)
                    if any(isinstance(x, _TERMINATORS) for x in transformed):
                        break
                else:
                    cleaned.append(transformed)
            if isinstance(s, _TERMINATORS):
                break
        return cleaned

    def visit_Program(self, node: Program):
        node.statements = self._clean_statements(node.statements)
        return node

    def visit_FunctionDefStatement(self, node: FunctionDefStatement):
        node.body = self._clean_statements(node.body)
        return node

    def visit_ClassDefStatement(self, node: ClassDefStatement):
        if getattr(node, 'class_vars', None):
            node.class_vars = self._clean_statements(node.class_vars)
        node.methods = [self.visit(m) for m in node.methods]
        return node

    def visit_IfStatement(self, node: IfStatement):
        node.condition = self.visit(node.condition)
        truth = _const_truthiness(node.condition)
        if truth is True:
            return self._clean_statements(node.body)
        if truth is False:
            if node.else_body:
                return self._clean_statements(node.else_body)
            return None

        node.body = self._clean_statements(node.body)
        if node.else_body:
            node.else_body = self._clean_statements(node.else_body)
        return node

    def visit_IfElifStatement(self, node: IfElifStatement):
        new_conditions = []
        new_bodies = []
        new_else = self._clean_statements(node.else_body) if node.else_body else None

        for cond, body in zip(node.conditions, node.bodies):
            visited_cond = self.visit(cond)
            truth = _const_truthiness(visited_cond)
            if truth is False:
                continue
            cleaned_body = self._clean_statements(body)
            if truth is True:
                if not new_conditions:
                    return cleaned_body
                new_else = cleaned_body
                break
            new_conditions.append(visited_cond)
            new_bodies.append(cleaned_body)

        if not new_conditions:
            return new_else
        if len(new_conditions) == 1:
            return IfStatement(condition=new_conditions[0], body=new_bodies[0], else_body=new_else)

        node.conditions = new_conditions
        node.bodies = new_bodies
        node.else_body = new_else
        return node

    def visit_WhileStatement(self, node: WhileStatement):
        node.condition = self.visit(node.condition)
        truth = _const_truthiness(node.condition)
        if truth is False:
            if getattr(node, 'else_body', None):
                return self._clean_statements(node.else_body)
            return None

        node.body = self._clean_statements(node.body)
        if getattr(node, 'else_body', None):
            node.else_body = self._clean_statements(node.else_body)
        return node

    def visit_ForStatement(self, node: ForStatement):
        if isinstance(node.variable, list):
            node.variable = [self.visit(v) if not isinstance(v, str) else v for v in node.variable]
        elif not isinstance(node.variable, str):
            node.variable = self.visit(node.variable)
        if node.start is not None:
            node.start = self.visit(node.start)
        if node.end is not None:
            node.end = self.visit(node.end)
        if getattr(node, 'step', None) is not None:
            node.step = self.visit(node.step)
        if getattr(node, 'iterable', None) is not None:
            node.iterable = self.visit(node.iterable)
        node.body = self._clean_statements(node.body)
        if getattr(node, 'else_body', None):
            node.else_body = self._clean_statements(node.else_body)
        return node

    def visit_UnpackAssignment(self, node: UnpackAssignment):
        node.value = self.visit(node.value)
        return node

    def visit_DelStatement(self, node: DelStatement):
        node.target = self.visit(node.target)
        return node

    def visit_SetLiteral(self, node: SetLiteral):
        node.elements = [self.visit(e) for e in node.elements]
        return node

    def visit_SliceExpr(self, node: SliceExpr):
        if not isinstance(node.object, str):
            node.object = self.visit(node.object)
        if node.start is not None:
            node.start = self.visit(node.start)
        if node.stop is not None:
            node.stop = self.visit(node.stop)
        if node.step is not None:
            node.step = self.visit(node.step)
        return node

    def visit_CompClause(self, node: CompClause):
        node.iterable = self.visit(node.iterable)
        node.conditions = [self.visit(c) for c in node.conditions]
        return node

    def visit_ListComp(self, node: ListComp):
        node.clauses = [self.visit(c) for c in node.clauses]
        node.element = self.visit(node.element)
        return node

    def visit_DictComp(self, node: DictComp):
        node.clauses = [self.visit(c) for c in node.clauses]
        node.key = self.visit(node.key)
        node.value = self.visit(node.value)
        return node

    def visit_TernaryExpr(self, node: TernaryExpr):
        node.condition = self.visit(node.condition)
        node.true_expr = self.visit(node.true_expr)
        node.false_expr = self.visit(node.false_expr)
        truth = _const_truthiness(node.condition)
        if truth is True:
            return node.true_expr
        if truth is False:
            return node.false_expr
        return node

    def visit_StarredArg(self, node: StarredArg):
        if not isinstance(node.value, str):
            node.value = self.visit(node.value)
        return node

    def visit_DoubleStarredArg(self, node: DoubleStarredArg):
        node.value = self.visit(node.value)
        return node

    def visit_RaiseStatement(self, node: RaiseStatement):
        return node

    def visit_TryStatement(self, node: TryStatement):
        node.body = self._clean_statements(node.body)
        for clause in node.except_clauses:
            clause.body = self._clean_statements(clause.body)
        if node.else_body:
            node.else_body = self._clean_statements(node.else_body)
        if node.finally_body:
            node.finally_body = self._clean_statements(node.finally_body)
        return node
