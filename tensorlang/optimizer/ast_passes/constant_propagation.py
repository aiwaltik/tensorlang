# tensorlang/optimizer/ast_passes/constant_propagation.py
from typing import Any, Dict, Set
from tensorlang.ast import (
    ASTTransformer, Program, AssignmentStatement, Variable, Expression,
    Condition, LogicalCondition, IfStatement, IfElifStatement, WhileStatement,
    ForStatement, FunctionDefStatement, ClassDefStatement, ReturnStatement,
    PrintStatement, FloatLiteral, BooleanLiteral, FunctionCall, FString,
    TryStatement, RaiseStatement
)
from tensorlang.optimizer.base_pass import OptimizationPass


def _collect_assigned_vars(stmts, out: Set[str]):
    for s in stmts or []:
        if isinstance(s, list):
            _collect_assigned_vars(s, out)
        elif isinstance(s, AssignmentStatement):
            out.add(s.variable.name)
        elif isinstance(s, ForStatement):
            out.add(s.variable.name)
            _collect_assigned_vars(s.body, out)
            _collect_assigned_vars(getattr(s, 'else_body', None), out)
        elif isinstance(s, WhileStatement):
            _collect_assigned_vars(s.body, out)
            _collect_assigned_vars(getattr(s, 'else_body', None), out)
        elif isinstance(s, IfStatement):
            _collect_assigned_vars(s.body, out)
            _collect_assigned_vars(s.else_body, out)
        elif isinstance(s, IfElifStatement):
            for b in s.bodies:
                _collect_assigned_vars(b, out)
            _collect_assigned_vars(s.else_body, out)
        elif isinstance(s, TryStatement):
            _collect_assigned_vars(s.body, out)
            for c in s.except_clauses:
                if c.target:
                    out.add(c.target)
                _collect_assigned_vars(c.body, out)
            _collect_assigned_vars(s.else_body, out)
            _collect_assigned_vars(s.finally_body, out)


def _scan_expr_for_addr_taken(expr, addr_taken: Set[str]):
    if expr is None:
        return
    if isinstance(expr, list):
        for e in expr:
            _scan_expr_for_addr_taken(e, addr_taken)
    elif isinstance(expr, FunctionCall):
        if expr.module == 'mem' and expr.function == 'addr':
            for a in expr.args or []:
                if isinstance(a, Variable):
                    addr_taken.add(a.name)
        for a in expr.args or []:
            _scan_expr_for_addr_taken(a, addr_taken)
    elif isinstance(expr, (Expression, Condition, LogicalCondition)):
        _scan_expr_for_addr_taken(expr.left, addr_taken)
        _scan_expr_for_addr_taken(expr.right, addr_taken)
    elif isinstance(expr, FString):
        for p in expr.parts or []:
            _scan_expr_for_addr_taken(p, addr_taken)
    elif hasattr(expr, 'index'):
        _scan_expr_for_addr_taken(expr.index, addr_taken)
    elif hasattr(expr, 'elements'):
        for e in expr.elements or []:
            _scan_expr_for_addr_taken(e, addr_taken)
    elif hasattr(expr, 'keys') and hasattr(expr, 'values'):
        for k in expr.keys or []:
            _scan_expr_for_addr_taken(k, addr_taken)
        for v in expr.values or []:
            _scan_expr_for_addr_taken(v, addr_taken)
    elif hasattr(expr, 'left') and hasattr(expr, 'right'):
        _scan_expr_for_addr_taken(expr.left, addr_taken)
        _scan_expr_for_addr_taken(expr.right, addr_taken)
    elif hasattr(expr, 'args'):
        for a in expr.args or []:
            _scan_expr_for_addr_taken(a, addr_taken)


def _count_all_mutations_and_addr_taken(stmts, assign_counts: Dict[str, int], addr_taken: Set[str]):
    for s in stmts or []:
        if isinstance(s, list):
            _count_all_mutations_and_addr_taken(s, assign_counts, addr_taken)
        elif isinstance(s, AssignmentStatement):
            if isinstance(s.variable, Variable):
                assign_counts[s.variable.name] = assign_counts.get(s.variable.name, 0) + 1
            _scan_expr_for_addr_taken(s.value, addr_taken)
        elif isinstance(s, ForStatement):
            if isinstance(s.variable, Variable):
                assign_counts[s.variable.name] = assign_counts.get(s.variable.name, 0) + 1
            _scan_expr_for_addr_taken(s.start, addr_taken)
            _scan_expr_for_addr_taken(s.end, addr_taken)
            _scan_expr_for_addr_taken(getattr(s, 'step', None), addr_taken)
            _scan_expr_for_addr_taken(getattr(s, 'iterable', None), addr_taken)
            _count_all_mutations_and_addr_taken(s.body, assign_counts, addr_taken)
            _count_all_mutations_and_addr_taken(getattr(s, 'else_body', None), assign_counts, addr_taken)
        elif isinstance(s, WhileStatement):
            _scan_expr_for_addr_taken(s.condition, addr_taken)
            _count_all_mutations_and_addr_taken(s.body, assign_counts, addr_taken)
            _count_all_mutations_and_addr_taken(getattr(s, 'else_body', None), assign_counts, addr_taken)
        elif isinstance(s, IfStatement):
            _scan_expr_for_addr_taken(s.condition, addr_taken)
            _count_all_mutations_and_addr_taken(s.body, assign_counts, addr_taken)
            _count_all_mutations_and_addr_taken(s.else_body, assign_counts, addr_taken)
        elif isinstance(s, IfElifStatement):
            for c in s.conditions or []:
                _scan_expr_for_addr_taken(c, addr_taken)
            for b in s.bodies or []:
                _count_all_mutations_and_addr_taken(b, assign_counts, addr_taken)
            _count_all_mutations_and_addr_taken(s.else_body, assign_counts, addr_taken)
        elif isinstance(s, FunctionDefStatement):
            for p in s.params or []:
                assign_counts[p] = assign_counts.get(p, 0) + 1
            for p in getattr(s, 'pos_only', None) or []:
                assign_counts[p] = assign_counts.get(p, 0) + 1
            for p in getattr(s, 'kw_only', None) or []:
                assign_counts[p] = assign_counts.get(p, 0) + 1
            if getattr(s, 'vararg', None):
                assign_counts[s.vararg] = assign_counts.get(s.vararg, 0) + 1
            if getattr(s, 'kwarg', None):
                assign_counts[s.kwarg] = assign_counts.get(s.kwarg, 0) + 1
            for dv in (getattr(s, 'defaults', None) or {}).values():
                _scan_expr_for_addr_taken(dv, addr_taken)
            _count_all_mutations_and_addr_taken(s.body, assign_counts, addr_taken)
        elif isinstance(s, ClassDefStatement):
            _count_all_mutations_and_addr_taken(getattr(s, 'class_vars', None), assign_counts, addr_taken)
            _count_all_mutations_and_addr_taken(s.methods, assign_counts, addr_taken)
        elif isinstance(s, TryStatement):
            _count_all_mutations_and_addr_taken(s.body, assign_counts, addr_taken)
            for c in s.except_clauses or []:
                if c.target:
                    assign_counts[c.target] = assign_counts.get(c.target, 0) + 1
                _count_all_mutations_and_addr_taken(c.body, assign_counts, addr_taken)
            _count_all_mutations_and_addr_taken(s.else_body, assign_counts, addr_taken)
            _count_all_mutations_and_addr_taken(s.finally_body, assign_counts, addr_taken)
        elif isinstance(s, ReturnStatement):
            _scan_expr_for_addr_taken(s.value, addr_taken)
        elif isinstance(s, PrintStatement):
            for v in s.values or []:
                _scan_expr_for_addr_taken(v, addr_taken)
            if s.value is not None:
                _scan_expr_for_addr_taken(s.value, addr_taken)
        elif isinstance(s, RaiseStatement):
            _scan_expr_for_addr_taken(s.exception, addr_taken)
        elif hasattr(s, 'target') and hasattr(s, 'value'):
            _scan_expr_for_addr_taken(s.target, addr_taken)
            _scan_expr_for_addr_taken(s.value, addr_taken)
        else:
            _scan_expr_for_addr_taken(s, addr_taken)


class ConstantPropagationPass(OptimizationPass, ASTTransformer):
    """
    Propagates known constants into arithmetic expressions, conditions,
    pure conversion/formatting calls, and return statements within basic blocks
    while invalidating variables mutated inside loops or conditional branches.
    """
    name = "constant_propagation"

    def __init__(self):
        self.env: Dict[str, Any] = {}
        self.global_int_consts: Dict[str, int] = {}
        self._in_expr_or_cond = False
        self._in_try_depth = 0

    def run(self, target):
        self.env = {}
        self.global_int_consts = {}
        self._in_expr_or_cond = False
        return self.visit(target)

    def _process_block(self, stmts):
        res = []
        for s in stmts or []:
            if isinstance(s, list):
                res.extend(self._process_block(s))
                continue
            res.append(self.visit(s))
        return res

    def visit_Program(self, node: Program):
        assign_counts: Dict[str, int] = {}
        addr_taken: Set[str] = set()
        _count_all_mutations_and_addr_taken(node.statements, assign_counts, addr_taken)

        candidates: Dict[str, int] = {}
        for s in node.statements or []:
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                name = s.variable.name
                if len(name) >= 2 and name.isupper() and isinstance(s.value, int) and not isinstance(s.value, bool):
                    candidates[name] = s.value

        self.global_int_consts = {
            name: val
            for name, val in candidates.items()
            if assign_counts.get(name, 0) == 1 and name not in addr_taken
        }
        self.env = dict(self.global_int_consts)
        node.statements = self._process_block(node.statements)
        return node

    def visit_FunctionDefStatement(self, node: FunctionDefStatement):
        saved_env = dict(self.env)
        self.env = dict(self.global_int_consts)
        for p in node.params or []:
            self.env.pop(p, None)
        node.body = self._process_block(node.body)
        self.env = saved_env
        return node

    def visit_ClassDefStatement(self, node: ClassDefStatement):
        node.methods = [self.visit(m) for m in node.methods]
        return node

    def visit_AssignmentStatement(self, node: AssignmentStatement):
        from .constant_folding import ConstantFoldingPass
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = isinstance(
            node.value, (Expression, Condition, LogicalCondition, FunctionCall, FString)
        )
        node.value = self.visit(node.value)
        if self._in_expr_or_cond:
            node.value = ConstantFoldingPass(in_try_depth=self._in_try_depth).visit(node.value)
        self._in_expr_or_cond = old_flag

        var_name = node.variable.name
        if var_name.startswith('__clsattr_'):
            self.env.pop(var_name, None)
        elif isinstance(node.value, (int, str, FloatLiteral, BooleanLiteral)):
            self.env[var_name] = node.value
        else:
            self.env.pop(var_name, None)
        return node

    def visit_AttributeAssignment(self, node):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.value = self.visit(node.value)
        self._in_expr_or_cond = old_flag
        return node

    def visit_PrintStatement(self, node: PrintStatement):
        # Preserve top-level Variable references inside print(...) so runtime formatting
        # and variable type checks work identically, while propagating inside sub-expressions.
        if node.values:
            new_vals = []
            for v in node.values:
                if isinstance(v, Variable):
                    new_vals.append(v)
                else:
                    new_vals.append(self.visit(v))
            node.values = new_vals
        if node.value is not None and not isinstance(node.value, Variable):
            node.value = self.visit(node.value)
        return node

    def visit_FunctionCall(self, node: FunctionCall):
        old_flag = self._in_expr_or_cond
        is_mem_addr = (node.module == 'mem' and node.function == 'addr')
        if node.module is None and node.function in ('round', 'int', 'float', 'str', '__format_bin__', '__format_spec__'):
            self._in_expr_or_cond = True
            node.args = [self.visit(a) for a in node.args]
        else:
            new_args = []
            for a in node.args:
                if isinstance(a, Variable):
                    if not is_mem_addr and a.name in self.global_int_consts:
                        new_args.append(self.global_int_consts[a.name])
                    else:
                        new_args.append(a)
                else:
                    new_args.append(self.visit(a))
            node.args = new_args
        node.arguments = node.args
        self._in_expr_or_cond = old_flag
        return node

    def visit_FString(self, node: FString):
        new_parts = []
        for p in node.parts:
            if isinstance(p, (str, Variable)):
                new_parts.append(p)
            else:
                new_parts.append(self.visit(p))
        node.parts = new_parts
        return node

    def visit_ReturnStatement(self, node: ReturnStatement):
        if node.value is not None:
            old_flag = self._in_expr_or_cond
            self._in_expr_or_cond = True
            node.value = self.visit(node.value)
            self._in_expr_or_cond = old_flag
        return node

    def visit_Expression(self, node: Expression):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        self._in_expr_or_cond = old_flag
        return node

    def visit_Condition(self, node: Condition):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        self._in_expr_or_cond = old_flag
        return node

    def visit_LogicalCondition(self, node: LogicalCondition):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        self._in_expr_or_cond = old_flag
        return node

    def visit_Variable(self, node: Variable):
        if self._in_expr_or_cond and node.name in self.env:
            return self.env[node.name]
        return node

    def visit_ArrayAccess(self, node):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.index = self.visit(node.index)
        self._in_expr_or_cond = old_flag
        return node

    def visit_ArrayAssignment(self, node):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.target = self.visit(node.target)
        node.value = self.visit(node.value)
        self._in_expr_or_cond = old_flag
        return node

    def visit_ArrayLiteral(self, node):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.elements = [self.visit(e) for e in node.elements]
        self._in_expr_or_cond = old_flag
        return node

    def visit_TupleLiteral(self, node):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.elements = [self.visit(e) for e in node.elements]
        self._in_expr_or_cond = old_flag
        return node

    def visit_DictLiteral(self, node):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.keys = [self.visit(k) for k in node.keys]
        node.values = [self.visit(v) for v in node.values]
        self._in_expr_or_cond = old_flag
        return node

    def visit_IfStatement(self, node: IfStatement):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.condition = self.visit(node.condition)
        self._in_expr_or_cond = old_flag

        mutated: Set[str] = set()
        _collect_assigned_vars(node.body, mutated)
        _collect_assigned_vars(node.else_body, mutated)

        base_env = dict(self.env)
        self.env = dict(base_env)
        node.body = self._process_block(node.body)
        if node.else_body:
            self.env = dict(base_env)
            node.else_body = self._process_block(node.else_body)

        self.env = base_env
        for v in mutated:
            self.env.pop(v, None)
        return node

    def visit_IfElifStatement(self, node: IfElifStatement):
        mutated: Set[str] = set()
        for b in node.bodies:
            _collect_assigned_vars(b, mutated)
        _collect_assigned_vars(node.else_body, mutated)

        base_env = dict(self.env)
        new_conds = []
        new_bodies = []
        for cond, body in zip(node.conditions, node.bodies):
            self.env = dict(base_env)
            old_flag = self._in_expr_or_cond
            self._in_expr_or_cond = True
            new_conds.append(self.visit(cond))
            self._in_expr_or_cond = old_flag
            new_bodies.append(self._process_block(body))
        node.conditions = new_conds
        node.bodies = new_bodies

        if node.else_body:
            self.env = dict(base_env)
            node.else_body = self._process_block(node.else_body)

        self.env = base_env
        for v in mutated:
            self.env.pop(v, None)
        return node

    def visit_WhileStatement(self, node: WhileStatement):
        mutated: Set[str] = set()
        _collect_assigned_vars(node.body, mutated)
        for v in mutated:
            self.env.pop(v, None)

        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.condition = self.visit(node.condition)
        self._in_expr_or_cond = old_flag

        base_env = dict(self.env)
        node.body = self._process_block(node.body)
        self.env = base_env
        for v in mutated:
            self.env.pop(v, None)
        return node

    def visit_ForStatement(self, node: ForStatement):
        old_flag = self._in_expr_or_cond
        self._in_expr_or_cond = True
        node.start = self.visit(node.start)
        node.end = self.visit(node.end)
        if getattr(node, 'step', None) is not None:
            node.step = self.visit(node.step)
        self._in_expr_or_cond = old_flag

        mutated: Set[str] = {node.variable.name}
        _collect_assigned_vars(node.body, mutated)
        for v in mutated:
            self.env.pop(v, None)

        base_env = dict(self.env)
        node.body = self._process_block(node.body)
        self.env = base_env
        for v in mutated:
            self.env.pop(v, None)
        return node

    def visit_RaiseStatement(self, node: RaiseStatement):
        if node.exception is not None:
            old_flag = self._in_expr_or_cond
            self._in_expr_or_cond = True
            node.exception = self.visit(node.exception)
            self._in_expr_or_cond = old_flag
        return node

    def visit_TryStatement(self, node: TryStatement):
        mutated: Set[str] = set()
        _collect_assigned_vars([node], mutated)
        base_env = dict(self.env)
        self._in_try_depth += 1
        self.env = dict(base_env)
        node.body = self._process_block(node.body)
        for clause in node.except_clauses:
            self.env = dict(base_env)
            if clause.target:
                self.env.pop(clause.target, None)
            clause.body = self._process_block(clause.body)
        if node.else_body:
            self.env = dict(base_env)
            node.else_body = self._process_block(node.else_body)
        if node.finally_body:
            self.env = dict(base_env)
            for v in mutated:
                self.env.pop(v, None)
            node.finally_body = self._process_block(node.finally_body)
        self._in_try_depth -= 1
        self.env = base_env
        for v in mutated:
            self.env.pop(v, None)
        return node
