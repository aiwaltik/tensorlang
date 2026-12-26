# tensorlang/ast/visitor.py
from typing import Any, Callable, List, Optional
from .base import ASTNode, Statement
from .statements import (
    Program, PrintStatement, AssignmentStatement, IfStatement,
    IfElifStatement, WhileStatement, ForStatement, BreakStatement, ContinueStatement,
    ImportStatement, FunctionDefStatement, GlobalStatement, NonlocalStatement,
    ReturnStatement, ArrayAssignment, ClassDefStatement, AttributeAssignment,
    ExceptClause, TryStatement, RaiseStatement, UnpackAssignment, DelStatement
)
from .expressions import (
    Variable, KeywordArgument, FunctionCall, Expression, StringConcat, ArrayAccess,
    AttributeAccess, ObjectInstantiation, MethodCallExpr, ModuleAttribute,
    LambdaExpr, StarredArg, DoubleStarredArg, SliceExpr, CompClause, ListComp,
    DictComp, TernaryExpr
)
from .conditions import Condition, LogicalCondition
from .literals import (
    ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral,
    FString, FloatLiteral, BooleanLiteral, ComplexLiteral
)

_METADATA_KEYS = frozenset({
    'location',
    'line_num',
    'source_line',
    'orig_def_class',
    'fallback_cls_var',
    'exc_type_id',
    'exc_class_name',
    'str_func',
    'init_func',
    'match_all',
    'match_ids',
    'target_is_obj',
})


class ASTVisitor:
    """Base AST visitor class with reflective generic traversal."""

    METADATA_KEYS = _METADATA_KEYS

    def visit(self, node: Any) -> Any:
        if node is None:
            return None
        method_name = f"visit_{node.__class__.__name__}"
        visitor = getattr(self, method_name, self.generic_visit)
        return visitor(node)

    def _visit_child(self, value: Any) -> None:
        if isinstance(value, ASTNode):
            self.visit(value)
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, (ASTNode, list, tuple, dict)):
                    self._visit_child(item)
        elif isinstance(value, dict):
            for v in value.values():
                if isinstance(v, (ASTNode, list, tuple, dict)):
                    self._visit_child(v)

    def generic_visit(self, node: Any) -> Any:
        if isinstance(node, ASTNode):
            node_vars = vars(node)
            for key, value in node_vars.items():
                if key.startswith('_') or key in _METADATA_KEYS:
                    continue
                if isinstance(node, PrintStatement) and key == 'value' and node_vars.get('values'):
                    continue
                if isinstance(node, FunctionCall) and key == 'arguments' and 'args' in node_vars:
                    continue
                self._visit_child(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                self._visit_child(item)
        return None


class ASTTransformer(ASTVisitor):
    """Base AST transformer that walks the tree and returns modified nodes."""

    def _transform_statements(self, statements: List[Any]) -> List[Any]:
        result = []
        for s in statements:
            if s is not None:
                if isinstance(s, list):
                    result.extend(self._transform_statements(s))
                    continue
                transformed = self.visit(s)
                if transformed is not None:
                    if isinstance(transformed, list):
                        result.extend(transformed)
                    else:
                        result.append(transformed)
        return result

    def _transform_child(self, value: Any) -> Any:
        if isinstance(value, ASTNode):
            return self.visit(value)
        elif isinstance(value, list):
            result = []
            for item in value:
                if isinstance(item, ASTNode):
                    transformed = self.visit(item)
                    if transformed is not None:
                        if isinstance(transformed, list):
                            result.extend(transformed)
                        else:
                            result.append(transformed)
                elif isinstance(item, (list, tuple, dict)):
                    result.append(self._transform_child(item))
                else:
                    result.append(item)
            return result
        elif isinstance(value, tuple):
            return tuple(
                self._transform_child(item) if isinstance(item, (ASTNode, list, tuple, dict)) else item
                for item in value
            )
        elif isinstance(value, dict):
            return {
                k: (self._transform_child(v) if isinstance(v, (ASTNode, list, tuple, dict)) else v)
                for k, v in value.items()
            }
        return value

    def visit_Program(self, node: Program) -> Program:
        node.statements = self._transform_statements(node.statements)
        return node

    def visit_FunctionDefStatement(self, node: FunctionDefStatement) -> FunctionDefStatement:
        if getattr(node, 'defaults', None):
            node.defaults = {k: self.visit(v) for k, v in node.defaults.items()}
        node.body = self._transform_statements(node.body)
        return node

    def visit_IfStatement(self, node: IfStatement) -> IfStatement:
        node.condition = self.visit(node.condition)
        node.body = self._transform_statements(node.body)
        if node.else_body:
            node.else_body = self._transform_statements(node.else_body)
        return node

    def visit_IfElifStatement(self, node: IfElifStatement) -> IfElifStatement:
        node.conditions = [self.visit(c) for c in node.conditions]
        node.bodies = [self._transform_statements(b) for b in node.bodies]
        if node.else_body:
            node.else_body = self._transform_statements(node.else_body)
        return node

    def visit_WhileStatement(self, node: WhileStatement) -> WhileStatement:
        node.condition = self.visit(node.condition)
        node.body = self._transform_statements(node.body)
        if getattr(node, 'else_body', None):
            node.else_body = self._transform_statements(node.else_body)
        return node

    def visit_ForStatement(self, node: ForStatement) -> ForStatement:
        if isinstance(node.variable, list):
            node.variable = [self.visit(v) if not isinstance(v, str) else v for v in node.variable]
        else:
            node.variable = self.visit(node.variable)
        if node.start is not None:
            node.start = self.visit(node.start)
        if node.end is not None:
            node.end = self.visit(node.end)
        if node.step is not None:
            node.step = self.visit(node.step)
        if getattr(node, 'iterable', None) is not None:
            node.iterable = self.visit(node.iterable)
        node.body = self._transform_statements(node.body)
        if getattr(node, 'else_body', None):
            node.else_body = self._transform_statements(node.else_body)
        return node

    def visit_BreakStatement(self, node: BreakStatement) -> BreakStatement:
        return node

    def visit_ContinueStatement(self, node: ContinueStatement) -> ContinueStatement:
        return node

    def visit_GlobalStatement(self, node: GlobalStatement) -> GlobalStatement:
        return node

    def visit_NonlocalStatement(self, node: NonlocalStatement) -> NonlocalStatement:
        return node

    def visit_AssignmentStatement(self, node: AssignmentStatement) -> AssignmentStatement:
        node.variable = self.visit(node.variable)
        node.value = self.visit(node.value)
        return node

    def visit_ArrayAssignment(self, node: ArrayAssignment) -> ArrayAssignment:
        node.target = self.visit(node.target)
        node.value = self.visit(node.value)
        return node

    def visit_UnpackAssignment(self, node: UnpackAssignment) -> UnpackAssignment:
        node.targets = [self.visit(t) if not isinstance(t, str) else t for t in node.targets]
        node.value = self.visit(node.value)
        return node

    def visit_DelStatement(self, node: DelStatement) -> DelStatement:
        node.target = self.visit(node.target)
        return node

    def visit_PrintStatement(self, node: PrintStatement) -> PrintStatement:
        if node.values:
            node.values = [self.visit(v) for v in node.values]
            if len(node.values) == 1:
                node.value = node.values[0]
            else:
                node.value = node.values
        elif node.value is not None:
            node.value = self.visit(node.value)
            node.values = [node.value]
        return node

    def visit_ReturnStatement(self, node: ReturnStatement) -> ReturnStatement:
        if node.value is not None:
            node.value = self.visit(node.value)
        return node

    def visit_ExceptClause(self, node: ExceptClause) -> ExceptClause:
        node.body = self._transform_statements(node.body)
        return node

    def visit_TryStatement(self, node: TryStatement) -> TryStatement:
        node.body = self._transform_statements(node.body)
        node.except_clauses = [self.visit(clause) for clause in node.except_clauses]
        if node.else_body:
            node.else_body = self._transform_statements(node.else_body)
        if node.finally_body:
            node.finally_body = self._transform_statements(node.finally_body)
        return node

    def visit_RaiseStatement(self, node: RaiseStatement) -> RaiseStatement:
        if node.exception is not None:
            node.exception = self.visit(node.exception)
        return node

    def visit_Expression(self, node: Expression) -> Expression:
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        return node

    def visit_Condition(self, node: Condition) -> Condition:
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        return node

    def visit_LogicalCondition(self, node: LogicalCondition) -> LogicalCondition:
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        return node

    def visit_StringConcat(self, node: StringConcat) -> StringConcat:
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        return node

    def visit_FString(self, node: FString) -> FString:
        node.parts = [self.visit(p) for p in node.parts]
        return node

    def visit_ArrayLiteral(self, node: ArrayLiteral) -> ArrayLiteral:
        node.elements = [self.visit(e) for e in node.elements]
        return node

    def visit_TupleLiteral(self, node: TupleLiteral) -> TupleLiteral:
        node.elements = [self.visit(e) for e in node.elements]
        return node

    def visit_SetLiteral(self, node: SetLiteral) -> SetLiteral:
        node.elements = [self.visit(e) for e in node.elements]
        return node

    def visit_DictLiteral(self, node: DictLiteral) -> DictLiteral:
        node.keys = [self.visit(k) if k is not None else None for k in node.keys]
        node.values = [self.visit(v) for v in node.values]
        return node

    def visit_ArrayAccess(self, node: ArrayAccess) -> ArrayAccess:
        if not isinstance(node.array, str):
            node.array = self.visit(node.array)
        node.index = self.visit(node.index)
        return node

    def visit_AttributeAccess(self, node: AttributeAccess) -> AttributeAccess:
        if not isinstance(node.object, str):
            node.object = self.visit(node.object)
        return node

    def visit_KeywordArgument(self, node: KeywordArgument) -> KeywordArgument:
        node.value = self.visit(node.value)
        return node

    def visit_FunctionCall(self, node: FunctionCall) -> FunctionCall:
        if not node.args and getattr(node, 'arguments', None):
            node.args = list(node.arguments)
        node.args = [self.visit(a) for a in node.args]
        if hasattr(node, 'arguments'):
            node.arguments = node.args
        return node

    def visit_MethodCallExpr(self, node: MethodCallExpr) -> MethodCallExpr:
        if node.object is not None and not isinstance(node.object, str):
            node.object = self.visit(node.object)
        node.args = [self.visit(a) for a in node.args]
        return node

    def visit_ClassDefStatement(self, node: ClassDefStatement) -> ClassDefStatement:
        if getattr(node, 'class_vars', None):
            node.class_vars = self._transform_statements(node.class_vars)
        if getattr(node, 'dataclass_fields', None):
            node.dataclass_fields = [
                (fname, ftype, self.visit(fdef) if fdef is not None else None)
                for fname, ftype, fdef in node.dataclass_fields
            ]
        node.methods = [self.visit(m) for m in node.methods]
        return node

    def visit_AttributeAssignment(self, node: AttributeAssignment) -> AttributeAssignment:
        node.target = self.visit(node.target)
        node.value = self.visit(node.value)
        return node

    def visit_ObjectInstantiation(self, node: ObjectInstantiation) -> ObjectInstantiation:
        node.args = [self.visit(a) for a in node.args]
        return node

    def visit_LambdaExpr(self, node: LambdaExpr) -> LambdaExpr:
        if getattr(node, 'defaults', None):
            node.defaults = {k: self.visit(v) for k, v in node.defaults.items()}
        node.body = self.visit(node.body)
        return node

    def visit_StarredArg(self, node: StarredArg) -> StarredArg:
        if not isinstance(node.value, str):
            node.value = self.visit(node.value)
        return node

    def visit_DoubleStarredArg(self, node: DoubleStarredArg) -> DoubleStarredArg:
        node.value = self.visit(node.value)
        return node

    def visit_SliceExpr(self, node: SliceExpr) -> SliceExpr:
        if not isinstance(node.object, str):
            node.object = self.visit(node.object)
        if node.start is not None:
            node.start = self.visit(node.start)
        if node.stop is not None:
            node.stop = self.visit(node.stop)
        if node.step is not None:
            node.step = self.visit(node.step)
        return node

    def visit_CompClause(self, node: CompClause) -> CompClause:
        if isinstance(node.target, list):
            node.target = [self.visit(t) if not isinstance(t, str) else t for t in node.target]
        elif not isinstance(node.target, str):
            node.target = self.visit(node.target)
        node.iterable = self.visit(node.iterable)
        node.conditions = [self.visit(c) for c in node.conditions]
        return node

    def visit_ListComp(self, node: ListComp) -> ListComp:
        node.clauses = [self.visit(c) for c in node.clauses]
        node.element = self.visit(node.element)
        return node

    def visit_DictComp(self, node: DictComp) -> DictComp:
        node.clauses = [self.visit(c) for c in node.clauses]
        node.key = self.visit(node.key)
        node.value = self.visit(node.value)
        return node

    def visit_TernaryExpr(self, node: TernaryExpr) -> TernaryExpr:
        node.condition = self.visit(node.condition)
        node.true_expr = self.visit(node.true_expr)
        node.false_expr = self.visit(node.false_expr)
        return node

    def visit_FloatLiteral(self, node: FloatLiteral) -> FloatLiteral:
        return node

    def visit_ComplexLiteral(self, node: ComplexLiteral) -> ComplexLiteral:
        return node

    def visit_BooleanLiteral(self, node: BooleanLiteral) -> BooleanLiteral:
        return node

    def generic_visit(self, node: Any) -> Any:
        if isinstance(node, ASTNode):
            node_vars = vars(node)
            for key, value in list(node_vars.items()):
                if key.startswith('_') or key in _METADATA_KEYS:
                    continue
                if isinstance(node, PrintStatement) and key == 'value' and node_vars.get('values'):
                    continue
                if isinstance(node, FunctionCall) and key == 'arguments' and 'args' in node_vars:
                    continue
                if isinstance(value, list) and key in ('statements', 'body', 'else_body', 'finally_body'):
                    setattr(node, key, self._transform_statements(value))
                elif isinstance(value, list) and key == 'bodies':
                    setattr(node, key, [
                        self._transform_statements(b) if isinstance(b, list) else self.visit(b)
                        for b in value
                    ])
                elif isinstance(value, (ASTNode, list, tuple, dict)):
                    setattr(node, key, self._transform_child(value))
            if isinstance(node, FunctionCall) and hasattr(node, 'arguments'):
                node.arguments = node.args
            elif isinstance(node, PrintStatement) and getattr(node, 'values', None):
                node.value = node.values[0] if len(node.values) == 1 else node.values
        return node


class HoistingASTTransformer(ASTTransformer):
    """
    AST transformer that maintains a stack of statement buffers for hoisting
    auxiliary statements (such as temporary assignments) immediately before
    the currently visited statement.
    """

    def __init__(self) -> None:
        super().__init__()
        self._hoist_stack: List[List[Statement]] = []
        self._temp_counter: int = 0
        self._current_stmt: Optional[Statement] = None

    def _ensure_hoist_state(self) -> None:
        if not hasattr(self, '_hoist_stack') or self._hoist_stack is None:
            self._hoist_stack = []
        if not hasattr(self, '_temp_counter') or self._temp_counter is None:
            self._temp_counter = 0

    def alloc_temp(self, prefix: str = "_tmp") -> str:
        self._ensure_hoist_state()
        sep = "" if prefix.endswith("_") else "_"
        name = f"{prefix}{sep}{self._temp_counter}"
        self._temp_counter += 1
        return name

    def emit(self, stmt: Statement) -> None:
        self._ensure_hoist_state()
        if not self._hoist_stack:
            self._hoist_stack.append([])
        if stmt is not None:
            self._hoist_stack[-1].append(stmt)

    def emit_many(self, stmts: List[Statement]) -> None:
        for stmt in stmts:
            self.emit(stmt)

    def emit_temp(
        self,
        value_expr: Any,
        prefix: str = "_tmp",
        ref_stmt: Optional[Statement] = None
    ) -> Variable:
        tmp = Variable(self.alloc_temp(prefix))
        assign = AssignmentStatement(variable=tmp, value=value_expr)
        source_ref = ref_stmt if ref_stmt is not None else getattr(self, '_current_stmt', None)
        if source_ref is not None:
            if hasattr(source_ref, 'line_num'):
                assign.line_num = source_ref.line_num
            if hasattr(source_ref, 'source_line'):
                assign.source_line = source_ref.source_line
            if getattr(source_ref, 'location', None) is not None:
                assign.location = source_ref.location
        self.emit(assign)
        return Variable(tmp.name)

    def _transform_statements(self, statements: List[Any]) -> List[Any]:
        self._ensure_hoist_state()
        result: List[Any] = []
        for s in statements:
            if s is None:
                continue
            if isinstance(s, list):
                result.extend(self._transform_statements(s))
                continue
            pre_stmts: List[Statement] = []
            self._hoist_stack.append(pre_stmts)
            prev_stmt = getattr(self, '_current_stmt', None)
            if isinstance(s, Statement):
                self._current_stmt = s
            try:
                transformed = self.visit(s)
            finally:
                self._current_stmt = prev_stmt
                self._hoist_stack.pop()
            result.extend(pre_stmts)
            if transformed is not None:
                if isinstance(transformed, list):
                    result.extend(transformed)
                else:
                    result.append(transformed)
        return result


class ASTCollector(ASTVisitor):
    """Reflective AST visitor that collects nodes matching a predicate."""

    def __init__(self, predicate: Optional[Callable[[Any], bool]] = None) -> None:
        super().__init__()
        self.predicate: Callable[[Any], bool] = predicate or (lambda n: isinstance(n, ASTNode))
        self.nodes: List[Any] = []

    @property
    def results(self) -> List[Any]:
        return self.nodes

    def visit(self, node: Any) -> Any:
        if node is None:
            return None
        if isinstance(node, (list, tuple)):
            for item in node:
                self.visit(item)
            return self.nodes
        if self.predicate(node):
            self.nodes.append(node)
        super().visit(node)
        return self.nodes

    def collect(self, root: Any) -> List[Any]:
        self.nodes = []
        self.visit(root)
        return self.nodes


class _ShortCircuitFinder(ASTVisitor):
    def __init__(self, predicate: Callable[[Any], bool]) -> None:
        super().__init__()
        self.predicate = predicate
        self.found = False

    def visit(self, node: Any) -> Any:
        if self.found or node is None:
            return None
        if isinstance(node, (list, tuple)):
            for item in node:
                if self.found:
                    break
                self.visit(item)
            return None
        if self.predicate(node):
            self.found = True
            return None
        return super().visit(node)


class _BottomUpTransformer(ASTTransformer):
    def __init__(self, fn: Callable[[Any], Any]) -> None:
        super().__init__()
        self.fn = fn

    def visit(self, node: Any) -> Any:
        if node is None:
            return None
        if isinstance(node, list):
            return self._transform_statements(node)
        transformed = super().visit(node)
        if isinstance(transformed, ASTNode):
            return self.fn(transformed)
        return transformed


def find_nodes(root: Any, predicate: Callable[[Any], bool]) -> List[Any]:
    """Return all AST nodes in `root` matching `predicate` in pre-order traversal."""
    return ASTCollector(predicate).collect(root)


def any_node(root: Any, predicate: Callable[[Any], bool]) -> bool:
    """Return True if any AST node in `root` matches `predicate`."""
    finder = _ShortCircuitFinder(predicate)
    finder.visit(root)
    return finder.found


def transform_bottom_up(root: Any, fn: Callable[[Any], Any]) -> Any:
    """Transform `root` in bottom-up (post-order) fashion by applying `fn` to each ASTNode."""
    return _BottomUpTransformer(fn).visit(root)


__all__ = [
    'ASTVisitor',
    'ASTTransformer',
    'HoistingASTTransformer',
    'ASTCollector',
    'find_nodes',
    'any_node',
    'transform_bottom_up',
]
