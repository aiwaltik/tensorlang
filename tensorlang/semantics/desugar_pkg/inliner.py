# tensorlang/semantics/desugar_pkg/inliner.py
"""
AST inlining pass for `@inline`-decorated pure helper functions.

Supports:
- Single-expression bodies:
    @inline
    def add2(a: int, b: int) -> int:
        return a + b
- Conditional return chains (compiled to nested TernaryExpr):
    @inline
    def clamp(v: int, lo: int, hi: int) -> int:
        if v < lo:
            return lo
        if v > hi:
            return hi
        return v

Prevents infinite expansion on self-recursive or mutually recursive calls.
"""

import copy
from typing import Any, Dict, List, Optional, Set, Tuple

from tensorlang.ast import (
    FunctionCall,
    FunctionDefStatement,
    IfStatement,
    ReturnStatement,
    Statement,
    TernaryExpr,
    Variable,
)
from tensorlang.ast.visitor import ASTTransformer


def _is_inline_decorator(dec: Any) -> bool:
    return isinstance(dec, str) and dec.strip() in ("inline", "@inline")


def _extract_inline_template(fn: FunctionDefStatement) -> Optional[Tuple[List[str], Any]]:
    """Return (param_names, template_expr) if `fn` is safe to inline as an expression."""
    params = list(getattr(fn, "params", None) or [])
    if getattr(fn, "vararg", None) or getattr(fn, "kwarg", None):
        return None
    body = list(getattr(fn, "body", None) or [])
    if not body:
        return None

    # Case 1: single `return expr`
    if len(body) == 1 and isinstance(body[0], ReturnStatement) and body[0].value is not None:
        return (params, copy.deepcopy(body[0].value))

    # Case 2: chain of `if cond: return expr` ending with `return default_expr`
    if len(body) >= 2 and isinstance(body[-1], ReturnStatement) and body[-1].value is not None:
        branches: List[Tuple[Any, Any]] = []
        ok = True
        for st in body[:-1]:
            if isinstance(st, IfStatement):
                then_b = list(getattr(st, "body", None) or getattr(st, "then_body", None) or [])
                else_b = list(getattr(st, "else_body", None) or [])
                elif_b = list(getattr(st, "elif_blocks", None) or getattr(st, "elif_branches", None) or [])
                if (
                    not else_b
                    and not elif_b
                    and len(then_b) == 1
                    and isinstance(then_b[0], ReturnStatement)
                    and then_b[0].value is not None
                ):
                    branches.append((st.condition, then_b[0].value))
                elif (
                    len(then_b) == 1
                    and isinstance(then_b[0], ReturnStatement)
                    and then_b[0].value is not None
                    and len(else_b) == 1
                    and isinstance(else_b[0], ReturnStatement)
                    and else_b[0].value is not None
                    and st is body[-2]
                ):
                    branches.append((st.condition, then_b[0].value))
                else:
                    ok = False
                    break
            else:
                ok = False
                break
        if ok and branches:
            expr = copy.deepcopy(body[-1].value)
            for cond, true_val in reversed(branches):
                expr = TernaryExpr(
                    condition=copy.deepcopy(cond),
                    true_expr=copy.deepcopy(true_val),
                    false_expr=expr,
                )
            return (params, expr)

    return None


class _ParamSubstitutor(ASTTransformer):
    """Substitutes parameter Variable references with deep-copied argument expressions."""

    def __init__(self, param_map: Dict[str, Any]) -> None:
        super().__init__()
        self.param_map = param_map

    def visit_Variable(self, node: Variable) -> Any:
        if node.name in self.param_map:
            return copy.deepcopy(self.param_map[node.name])
        return node


class _InlineCallRewriter(ASTTransformer):
    """Rewrites calls to registered `@inline` functions with their expanded AST templates."""

    def __init__(self, templates: Dict[str, Tuple[List[str], Any]], active_stack: Optional[Set[str]] = None) -> None:
        super().__init__()
        self.templates = templates
        self.active_stack: Set[str] = set(active_stack or ())
        self.inlined_count = 0

    def visit_FunctionDefStatement(self, node: FunctionDefStatement) -> FunctionDefStatement:
        prev = node.name in self.active_stack
        self.active_stack.add(node.name)
        try:
            node.body = [self.visit(st) for st in (node.body or [])]
        finally:
            if not prev:
                self.active_stack.discard(node.name)
        return node

    def visit_FunctionCall(self, node: FunctionCall) -> Any:
        # First rewrite argument sub-expressions
        if node.args:
            node.args = [self.visit(a) for a in node.args]
            node.arguments = node.args
        elif getattr(node, "arguments", None):
            node.arguments = [self.visit(a) for a in node.arguments]
            node.args = node.arguments

        if node.module is not None:
            return node
        fn_name = node.function
        if fn_name not in self.templates or fn_name in self.active_stack:
            return node

        params, tmpl_expr = self.templates[fn_name]
        call_args = list(node.args or [])
        if len(call_args) != len(params):
            return node

        param_map = {p: a for p, a in zip(params, call_args)}
        expanded = _ParamSubstitutor(param_map).visit(copy.deepcopy(tmpl_expr))
        self.active_stack.add(fn_name)
        try:
            expanded = self.visit(expanded)
        finally:
            self.active_stack.discard(fn_name)
        self.inlined_count += 1
        return expanded


class FunctionInlinerMixin:
    """Mixin adding `@inline` decorator extraction and call-site expansion."""

    def _collect_and_strip_inline_decorators(self, statements: List[Statement]) -> Set[str]:
        inline_names: Set[str] = set()
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement):
                decs = list(getattr(stmt, "decorators", None) or [])
                if any(_is_inline_decorator(d) for d in decs):
                    inline_names.add(stmt.name)
                    stmt.decorators = [d for d in decs if not _is_inline_decorator(d)]
                    stmt._is_inline = True
        return inline_names

    def _apply_inline_functions(
        self,
        statements: List[Statement],
        inline_names: Set[str],
    ) -> List[Statement]:
        if not inline_names:
            return statements

        templates: Dict[str, Tuple[List[str], Any]] = {}
        for stmt in statements:
            if isinstance(stmt, FunctionDefStatement) and stmt.name in inline_names:
                tmpl = _extract_inline_template(stmt)
                if tmpl is not None:
                    templates[stmt.name] = tmpl

        if not templates:
            return statements

        rewriter = _InlineCallRewriter(templates)
        out: List[Statement] = []
        for stmt in statements:
            out.append(rewriter.visit(stmt))
        return out
