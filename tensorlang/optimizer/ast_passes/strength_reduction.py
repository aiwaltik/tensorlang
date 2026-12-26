# tensorlang/optimizer/ast_passes/strength_reduction.py
from tensorlang.ast import (
    ASTTransformer, Expression, FunctionCall, MethodCallExpr,
    FString, StringConcat, ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral,
    ListComp, DictComp, FloatLiteral, ComplexLiteral, BooleanLiteral,
    TernaryExpr, Condition, LogicalCondition,
)
from tensorlang.optimizer.base_pass import OptimizationPass

_NON_INT_AST_TYPES = (
    str, FString, StringConcat,
    ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral,
    ListComp, DictComp, FloatLiteral, ComplexLiteral,
)


def _has_side_effects(node) -> bool:
    if isinstance(node, (FunctionCall, MethodCallExpr)):
        return True
    if isinstance(node, (Expression, StringConcat, Condition, LogicalCondition)):
        return _has_side_effects(node.left) or _has_side_effects(node.right)
    if isinstance(node, TernaryExpr):
        return (
            _has_side_effects(node.condition)
            or _has_side_effects(node.true_expr)
            or _has_side_effects(node.false_expr)
        )
    return False


def _is_non_scalar_or_float(node) -> bool:
    if isinstance(node, _NON_INT_AST_TYPES):
        return True
    ev = getattr(node, 'eval_type', None)
    if ev is not None:
        if (
            getattr(ev, 'is_string', False)
            or getattr(ev, 'is_collection', False)
            or getattr(ev, 'is_float', False)
            or getattr(ev, 'is_complex', False)
        ):
            return True
    return False


def _can_shift_reduce_int(operand, expr_node: Expression) -> bool:
    if isinstance(operand, bool) or isinstance(operand, BooleanLiteral):
        return False
    if _is_non_scalar_or_float(operand) or _is_non_scalar_or_float(expr_node):
        return False
    for target in (operand, expr_node):
        ev = getattr(target, 'eval_type', None)
        if ev is not None and not getattr(ev, 'is_unknown', True):
            if not getattr(ev, 'is_int', False):
                return False
    return True


def _is_unsigned_int_expr(operand, expr_node: Expression) -> bool:
    if not _can_shift_reduce_int(operand, expr_node):
        return False
    for target in (operand, expr_node):
        ev = getattr(target, 'eval_type', None)
        if ev is not None and getattr(ev, 'is_unsigned', False) and getattr(ev, 'is_int', False):
            return True
    return False


def _is_plain_int_const(val) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


class StrengthReductionPass(OptimizationPass, ASTTransformer):
    """
    Replaces expensive operations with cheaper equivalents and algebraic identities:
    - x + 0 -> x, 0 + x -> x
    - x - 0 -> x
    - x * 0 -> 0, 0 * x -> 0 (when integer & side-effect free)
    - x * 1 -> x, 1 * x -> x
    - x * (2**n) -> x << n, (2**n) * x -> x << n (where integer-safe)
    - x // (2**n) -> x >> n, x % (2**n) -> x & (2**n - 1) (when unsigned)
    - x / 1 -> x, x // 1 -> x, x ** 1 -> x
    - x | 0 -> x, 0 | x -> x
    - x ^ 0 -> x, 0 ^ x -> x
    - x & 0 -> 0, 0 & x -> 0 (when side-effect free)
    - x << 0 -> x, x >> 0 -> x
    - 0 << x -> 0, 0 >> x -> 0 (when side-effect free)
    """
    name = "strength_reduction"

    def run(self, target):
        return self.visit(target)

    def visit_Expression(self, node: Expression):
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)

        op = node.operator

        if op == '+':
            if _is_plain_int_const(node.right) and node.right == 0 and not _is_non_scalar_or_float(node.left):
                return node.left
            if _is_plain_int_const(node.left) and node.left == 0 and not _is_non_scalar_or_float(node.right):
                return node.right
        elif op == '-':
            if _is_plain_int_const(node.right) and node.right == 0 and not _is_non_scalar_or_float(node.left):
                return node.left
        elif op == '*':
            if (
                _is_plain_int_const(node.right)
                and node.right == 0
                and _can_shift_reduce_int(node.left, node)
                and not _has_side_effects(node.left)
            ) or (
                _is_plain_int_const(node.left)
                and node.left == 0
                and _can_shift_reduce_int(node.right, node)
                and not _has_side_effects(node.right)
            ):
                return 0
            if _is_plain_int_const(node.right) and node.right == 1:
                return node.left
            if _is_plain_int_const(node.left) and node.left == 1:
                return node.right
            if (
                _is_plain_int_const(node.right)
                and node.right > 0
                and (node.right & (node.right - 1)) == 0
                and _can_shift_reduce_int(node.left, node)
            ):
                shift = node.right.bit_length() - 1
                if shift > 0:
                    node.operator = '<<'
                    node.right = shift
                    return node
            if (
                _is_plain_int_const(node.left)
                and node.left > 0
                and (node.left & (node.left - 1)) == 0
                and _can_shift_reduce_int(node.right, node)
            ):
                shift = node.left.bit_length() - 1
                if shift > 0:
                    node.left = node.right
                    node.operator = '<<'
                    node.right = shift
                    return node
        elif op == '/':
            if _is_plain_int_const(node.right) and node.right == 1:
                return node.left
        elif op == '//':
            if _is_plain_int_const(node.right) and node.right == 1 and _can_shift_reduce_int(node.left, node):
                return node.left
            if (
                _is_plain_int_const(node.left)
                and node.left == 0
                and _is_plain_int_const(node.right)
                and node.right != 0
            ):
                return 0
            if (
                _is_plain_int_const(node.right)
                and node.right > 0
                and (node.right & (node.right - 1)) == 0
                and _is_unsigned_int_expr(node.left, node)
            ):
                shift = node.right.bit_length() - 1
                if shift > 0:
                    node.operator = '>>'
                    node.right = shift
                    return node
        elif op == '%':
            if _is_plain_int_const(node.right) and node.right == 1 and _can_shift_reduce_int(node.left, node) and not _has_side_effects(node.left):
                return 0
            if (
                _is_plain_int_const(node.right)
                and node.right > 1
                and (node.right & (node.right - 1)) == 0
                and _is_unsigned_int_expr(node.left, node)
            ):
                node.operator = '&'
                node.right = node.right - 1
                return node
        elif op == '**':
            if _is_plain_int_const(node.right) and node.right == 1:
                return node.left
            if _is_plain_int_const(node.right) and node.right == 0 and _can_shift_reduce_int(node.left, node) and not _has_side_effects(node.left):
                return 1
        elif op in ('|', '^'):
            if _is_plain_int_const(node.right) and node.right == 0:
                return node.left
            if _is_plain_int_const(node.left) and node.left == 0:
                return node.right
        elif op == '&':
            if (
                (_is_plain_int_const(node.right) and node.right == 0 and not _has_side_effects(node.left))
                or (_is_plain_int_const(node.left) and node.left == 0 and not _has_side_effects(node.right))
            ):
                return 0
        elif op in ('<<', '>>'):
            if _is_plain_int_const(node.right) and node.right == 0:
                return node.left
            if _is_plain_int_const(node.left) and node.left == 0 and not _has_side_effects(node.right):
                return 0

        return node
