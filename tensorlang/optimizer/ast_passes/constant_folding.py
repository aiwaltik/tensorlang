from tensorlang.ast import (
    ASTTransformer, Expression, StringConcat, Condition, LogicalCondition,
    BooleanLiteral, FloatLiteral, FunctionCall, MethodCallExpr, FString,
    ComplexLiteral, ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral,
    StarredArg, DoubleStarredArg, SliceExpr, CompClause, ListComp, DictComp,
    TernaryExpr, UnpackAssignment, DelStatement, ForStatement, WhileStatement
)
from tensorlang.optimizer.base_pass import OptimizationPass
from tensorlang.semantics.string_engine import StringEngine


def _literal_python_type(node):
    if isinstance(node, (str, FString, StringConcat)):
        return 'str'
    if isinstance(node, BooleanLiteral) or (isinstance(node, bool) and not isinstance(node, int)):
        return 'bool'
    if isinstance(node, int):
        return 'int'
    if isinstance(node, FloatLiteral):
        return 'float'
    if isinstance(node, ComplexLiteral):
        return 'complex'
    if isinstance(node, ArrayLiteral):
        return 'list'
    if isinstance(node, TupleLiteral):
        return 'tuple'
    if isinstance(node, DictLiteral):
        return 'dict'
    if isinstance(node, SetLiteral):
        return 'set'
    return None


def _has_side_effects(node) -> bool:
    if isinstance(node, (FunctionCall, MethodCallExpr)):
        return True
    if isinstance(node, (Expression, StringConcat, Condition, LogicalCondition)):
        return _has_side_effects(node.left) or _has_side_effects(node.right)
    if isinstance(node, TernaryExpr):
        return _has_side_effects(node.condition) or _has_side_effects(node.true_expr) or _has_side_effects(node.false_expr)
    return False


def _unsigned_bit_width(*nodes):
    for n in nodes:
        ev = getattr(n, 'eval_type', None)
        if ev is not None and getattr(ev, 'is_unsigned', False):
            return getattr(ev, 'bit_width', None) or 16
    return None


class ConstantFoldingPass(OptimizationPass, ASTTransformer):
    """
    Evaluates constant expressions, string concatenations, built-in pure functions
    (len, ord, chr on literals), and conditions at compile time.
    """
    name = "constant_folding"

    def __init__(self, in_try_depth: int = 0):
        self._in_try_depth = in_try_depth

    def run(self, target):
        return self.visit(target)

    def visit_TryStatement(self, node):
        self._in_try_depth += 1
        node.body = self._transform_statements(node.body)
        for clause in node.except_clauses:
            clause.body = self._transform_statements(clause.body)
        if node.else_body:
            node.else_body = self._transform_statements(node.else_body)
        if node.finally_body:
            node.finally_body = self._transform_statements(node.finally_body)
        self._in_try_depth -= 1
        return node

    def visit_WhileStatement(self, node: WhileStatement):
        node.condition = self.visit(node.condition)
        node.body = self._transform_statements(node.body)
        if getattr(node, 'else_body', None):
            node.else_body = self._transform_statements(node.else_body)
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
        node.body = self._transform_statements(node.body)
        if getattr(node, 'else_body', None):
            node.else_body = self._transform_statements(node.else_body)
        return node

    def visit_UnpackAssignment(self, node: UnpackAssignment):
        node.value = self.visit(node.value)
        return node

    def visit_DelStatement(self, node: DelStatement):
        node.target = self.visit(node.target)
        return node

    def visit_StarredArg(self, node: StarredArg):
        if not isinstance(node.value, str):
            node.value = self.visit(node.value)
        return node

    def visit_DoubleStarredArg(self, node: DoubleStarredArg):
        node.value = self.visit(node.value)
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
        if isinstance(node.condition, BooleanLiteral):
            return node.true_expr if node.condition.value else node.false_expr
        if isinstance(node.condition, int) and not isinstance(node.condition, bool):
            return node.true_expr if node.condition != 0 else node.false_expr
        return node

    def visit_Expression(self, node: Expression):
        orig_left, orig_right = node.left, node.right
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)

        lt = _literal_python_type(node.left)
        rt = _literal_python_type(node.right)
        if lt == 'str' or rt == 'str':
            if node.operator == '+':
                if lt == 'str' and rt is not None and rt != 'str':
                    raise TypeError(f'can only concatenate str (not "{rt}") to str')
                if rt == 'str' and lt is not None and lt != 'str':
                    raise TypeError(f"unsupported operand type(s) for +: '{lt}' and 'str'")
            elif node.operator == '*' and (lt, rt) in (('str', 'int'), ('int', 'str'), ('str', 'bool'), ('bool', 'str')):
                pass
            elif node.operator == '%' and lt == 'str':
                pass
            elif lt is not None and rt is not None:
                raise TypeError(f"unsupported operand type(s) for {node.operator}: '{lt}' and '{rt}'")

        if isinstance(node.left, str) and isinstance(node.right, str) and node.operator == '+':
            return node.left + node.right

        if node.operator == '*':
            if isinstance(node.left, str) and isinstance(node.right, (int, BooleanLiteral)):
                mult = (1 if node.right.value else 0) if isinstance(node.right, BooleanLiteral) else node.right
                return StringEngine.escape_to_ast_str(StringEngine.unescape_ast_str(node.left) * max(0, mult))
            if isinstance(node.right, str) and isinstance(node.left, (int, BooleanLiteral)):
                mult = (1 if node.left.value else 0) if isinstance(node.left, BooleanLiteral) else node.left
                return StringEngine.escape_to_ast_str(max(0, mult) * StringEngine.unescape_ast_str(node.right))

        left_is_int = isinstance(node.left, int) and not isinstance(node.left, bool)
        right_is_int = isinstance(node.right, int) and not isinstance(node.right, bool)

        if left_is_int and right_is_int:
            op = node.operator
            if op in ('/', '//', '%') and node.right == 0:
                if getattr(self, '_in_try_depth', 0) > 0:
                    return node
                if op == '/':
                    raise ZeroDivisionError("division by zero")
                raise ZeroDivisionError("integer division or modulo by zero")
            try:
                if op == '+':
                    return node.left + node.right
                elif op == '-':
                    return node.left - node.right
                elif op == '*':
                    return node.left * node.right
                elif op == '/' and node.right != 0:
                    return FloatLiteral.from_float(node.left / node.right)
                elif op == '//' and node.right != 0:
                    u_bw = _unsigned_bit_width(node, orig_left, orig_right, node.left, node.right)
                    if u_bw is not None and (node.left < 0 or node.right < 0):
                        mask = (1 << u_bw) - 1
                        ur = node.right & mask
                        if ur != 0:
                            return (node.left & mask) // ur
                        return node
                    return node.left // node.right
                elif op == '**':
                    if node.right >= 0:
                        return int(node.left ** node.right)
                    return FloatLiteral.from_float(node.left ** node.right)
                elif op == '%' and node.right != 0:
                    u_bw = _unsigned_bit_width(node, orig_left, orig_right, node.left, node.right)
                    if u_bw is not None and (node.left < 0 or node.right < 0):
                        mask = (1 << u_bw) - 1
                        ur = node.right & mask
                        if ur != 0:
                            return (node.left & mask) % ur
                        return node
                    return node.left % node.right
                elif op == '&':
                    return node.left & node.right
                elif op == '|':
                    return node.left | node.right
                elif op == '^':
                    return node.left ^ node.right
                elif op == '<<' and node.right >= 0:
                    return node.left << node.right
                elif op == '>>' and node.right >= 0:
                    u_bw = _unsigned_bit_width(node, orig_left, node.left)
                    if u_bw is not None:
                        mask = (1 << u_bw) - 1
                        return (node.left & mask) >> node.right
                    return node.left >> node.right
            except ZeroDivisionError:
                raise
            except Exception:
                pass

        if (isinstance(node.left, FloatLiteral) or left_is_int) and (isinstance(node.right, FloatLiteral) or right_is_int):
            if isinstance(node.left, FloatLiteral) or isinstance(node.right, FloatLiteral):
                lv = node.left.to_float() if isinstance(node.left, FloatLiteral) else float(node.left)
                rv = node.right.to_float() if isinstance(node.right, FloatLiteral) else float(node.right)
                op = node.operator
                if op in ('/', '//', '%') and rv == 0.0:
                    if getattr(self, '_in_try_depth', 0) > 0:
                        return node
                    raise ZeroDivisionError("float division by zero")
                try:
                    if op == '+':
                        return FloatLiteral.from_float(lv + rv)
                    elif op == '-':
                        return FloatLiteral.from_float(lv - rv)
                    elif op == '*':
                        return FloatLiteral.from_float(lv * rv)
                    elif op == '/' and rv != 0.0:
                        return FloatLiteral.from_float(lv / rv)
                    elif op == '//' and rv != 0.0:
                        return FloatLiteral.from_float(lv // rv)
                    elif op == '**':
                        return FloatLiteral.from_float(lv ** rv)
                    elif op == '%' and rv != 0.0:
                        return FloatLiteral.from_float(lv % rv)
                except ZeroDivisionError:
                    raise
                except Exception:
                    pass

        if (isinstance(node.left, (ComplexLiteral, FloatLiteral)) or left_is_int) and (isinstance(node.right, (ComplexLiteral, FloatLiteral)) or right_is_int):
            if isinstance(node.left, ComplexLiteral) or isinstance(node.right, ComplexLiteral):
                def _to_cplx(x):
                    if isinstance(x, ComplexLiteral):
                        return complex(x.real, x.imag)
                    if isinstance(x, FloatLiteral):
                        return complex(x.to_float(), 0.0)
                    return complex(float(x), 0.0)

                lc = _to_cplx(node.left)
                rc = _to_cplx(node.right)
                op = node.operator
                try:
                    if op == '+':
                        res = lc + rc
                        return ComplexLiteral(res.real, res.imag)
                    elif op == '-':
                        res = lc - rc
                        return ComplexLiteral(res.real, res.imag)
                    elif op == '*':
                        res = lc * rc
                        return ComplexLiteral(res.real, res.imag)
                    elif op == '/' and rc != 0:
                        res = lc / rc
                        return ComplexLiteral(res.real, res.imag)
                    elif op == '**':
                        res = lc ** rc
                        return ComplexLiteral(res.real, res.imag)
                except Exception:
                    pass

        return node

    def visit_StringConcat(self, node: StringConcat):
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)
        lt = _literal_python_type(node.left)
        rt = _literal_python_type(node.right)
        if lt == 'str' and rt is not None and rt != 'str':
            raise TypeError(f'can only concatenate str (not "{rt}") to str')
        if rt == 'str' and lt is not None and lt != 'str':
            raise TypeError(f"unsupported operand type(s) for +: '{lt}' and 'str'")
        if isinstance(node.left, str) and isinstance(node.right, str):
            return node.left + node.right
        return node

    def _unused_visit_StringConcat(self, node: StringConcat):
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)

        if isinstance(node.left, str) and isinstance(node.right, str):
            return node.left + node.right
        return node

    def visit_ArrayAccess(self, node):
        if not isinstance(node.array, str):
            node.array = self.visit(node.array)
        node.index = self.visit(node.index)
        return node

    def visit_ArrayAssignment(self, node):
        node.target = self.visit(node.target)
        node.value = self.visit(node.value)
        return node

    def visit_ArrayLiteral(self, node):
        node.elements = [self.visit(e) for e in node.elements]
        return node

    def visit_TupleLiteral(self, node):
        node.elements = [self.visit(e) for e in node.elements]
        return node

    def visit_SetLiteral(self, node):
        node.elements = [self.visit(e) for e in node.elements]
        return node

    def visit_DictLiteral(self, node):
        node.keys = [self.visit(k) if k is not None else None for k in node.keys]
        node.values = [self.visit(v) for v in node.values]
        return node

    def visit_FunctionCall(self, node: FunctionCall):
        node.args = [self.visit(a) for a in node.args]
        node.arguments = node.args
        if node.module is None:
            if len(node.args) == 0 and node.function == 'complex':
                return ComplexLiteral(0.0, 0.0)
            if len(node.args) == 1:
                arg = node.args[0]
                if node.function == 'complex':
                    if isinstance(arg, ComplexLiteral):
                        return arg
                    if isinstance(arg, BooleanLiteral):
                        return ComplexLiteral(1.0 if arg.value else 0.0, 0.0)
                    if isinstance(arg, FloatLiteral):
                        return ComplexLiteral(arg.to_float(), 0.0)
                    if isinstance(arg, int) and not isinstance(arg, bool):
                        return ComplexLiteral(float(arg), 0.0)
                    if isinstance(arg, str):
                        try:
                            c = complex(arg.strip())
                            return ComplexLiteral(c.real, c.imag)
                        except ValueError:
                            if getattr(self, '_in_try_depth', 0) > 0:
                                return node
                            raise ValueError("complex() arg is a malformed string")
                if node.function == 'len':
                    if isinstance(arg, str):
                        return len(StringEngine.unescape_ast_str(arg))
                    if isinstance(arg, (ArrayLiteral, TupleLiteral)) and not any(isinstance(e, StarredArg) for e in arg.elements):
                        return len(arg.elements)
                    if (
                        isinstance(arg, DictLiteral)
                        and not any(k is None or isinstance(k, DoubleStarredArg) for k in arg.keys)
                        and not any(isinstance(v, DoubleStarredArg) for v in arg.values)
                    ):
                        if len(set(k for k in arg.keys if isinstance(k, (int, str)))) == len(arg.keys):
                            return len(arg.keys)
                if node.function == 'ord' and isinstance(arg, str):
                    u_arg = StringEngine.unescape_ast_str(arg)
                    if len(u_arg) >= 1:
                        return ord(u_arg[0])
                if node.function == 'chr' and isinstance(arg, int) and 0 <= arg <= 255:
                    return StringEngine.escape_to_ast_str(chr(arg))
                if node.function == '__format_bin__' and isinstance(arg, int) and not isinstance(arg, bool):
                    return format(arg, 'b')
                if node.function == 'round':
                    if isinstance(arg, FloatLiteral):
                        return int(round(arg.to_float()))
                    if isinstance(arg, int) and not isinstance(arg, bool):
                        return arg
                if node.function == 'int':
                    if isinstance(arg, BooleanLiteral):
                        return 1 if arg.value else 0
                    if isinstance(arg, FloatLiteral):
                        return int(arg.to_float())
                    if isinstance(arg, int) and not isinstance(arg, bool):
                        return arg
                    if isinstance(arg, str):
                        try:
                            return int(arg.strip())
                        except ValueError:
                            if getattr(self, '_in_try_depth', 0) > 0:
                                return node
                            raise ValueError(f"invalid literal for int() with base 10: '{arg}'")
                if node.function == 'float':
                    if isinstance(arg, BooleanLiteral):
                        return FloatLiteral.from_float(1.0 if arg.value else 0.0)
                    if isinstance(arg, FloatLiteral):
                        return arg
                    if isinstance(arg, int) and not isinstance(arg, bool):
                        return FloatLiteral.from_float(float(arg))
                    if isinstance(arg, str):
                        try:
                            return FloatLiteral.from_float(float(arg.strip()))
                        except ValueError:
                            if getattr(self, '_in_try_depth', 0) > 0:
                                return node
                            raise ValueError(f"could not convert string to float: '{arg}'")
                if node.function == 'str':
                    if isinstance(arg, BooleanLiteral):
                        return 'True' if arg.value else 'False'
                    if isinstance(arg, FloatLiteral):
                        return str(arg.to_float())
                    if isinstance(arg, ComplexLiteral):
                        return str(arg)
                    if isinstance(arg, int) and not isinstance(arg, bool):
                        return str(arg)
                    if isinstance(arg, str):
                        return arg
                if node.function == 'abs':
                    if isinstance(arg, ComplexLiteral):
                        return FloatLiteral.from_float(abs(complex(arg.real, arg.imag)))
                    if isinstance(arg, FloatLiteral):
                        return FloatLiteral.from_float(abs(arg.to_float()))
                    if isinstance(arg, int) and not isinstance(arg, bool):
                        return abs(arg)
            elif len(node.args) == 2 and node.function == 'round':
                arg, ndigits = node.args[0], node.args[1]
                if isinstance(ndigits, int) and not isinstance(ndigits, bool):
                    if isinstance(arg, FloatLiteral):
                        return FloatLiteral.from_float(round(arg.to_float(), ndigits))
                    if isinstance(arg, int) and not isinstance(arg, bool):
                        return FloatLiteral.from_float(round(float(arg), ndigits))
            elif len(node.args) == 2 and node.function == 'complex':
                a0, a1 = node.args[0], node.args[1]
                if isinstance(a0, str):
                    if getattr(self, '_in_try_depth', 0) > 0:
                        return node
                    raise TypeError("complex() can't take second arg if first is a string")
                if isinstance(a1, str):
                    if getattr(self, '_in_try_depth', 0) > 0:
                        return node
                    raise TypeError("complex() second arg can't be a string")

                def _to_py_complex(v):
                    if isinstance(v, ComplexLiteral):
                        return complex(v.real, v.imag)
                    if isinstance(v, FloatLiteral):
                        return complex(v.to_float(), 0.0)
                    if isinstance(v, BooleanLiteral):
                        return complex(1.0 if v.value else 0.0, 0.0)
                    if isinstance(v, bool):
                        return complex(1.0 if v else 0.0, 0.0)
                    if isinstance(v, int):
                        return complex(float(v), 0.0)
                    return None

                c0 = _to_py_complex(a0)
                c1 = _to_py_complex(a1)
                if c0 is not None and c1 is not None:
                    res = c0 + c1 * 1j
                    return ComplexLiteral(res.real, res.imag)
        return node

    def visit_MethodCallExpr(self, node: MethodCallExpr):
        if node.object is not None and not isinstance(node.object, str):
            node.object = self.visit(node.object)
        node.args = [self.visit(a) for a in node.args]
        if isinstance(node.object, str) and len(node.args) == 0:
            raw_s = StringEngine.unescape_ast_str(node.object)
            if node.method_name == 'upper':
                return StringEngine.escape_to_ast_str(raw_s.upper())
            if node.method_name == 'lower':
                return StringEngine.escape_to_ast_str(raw_s.lower())
            if node.method_name in ('strip', 'trim'):
                return StringEngine.escape_to_ast_str(raw_s.strip())
            if node.method_name == 'lstrip':
                return StringEngine.escape_to_ast_str(raw_s.lstrip())
            if node.method_name == 'rstrip':
                return StringEngine.escape_to_ast_str(raw_s.rstrip())
        return node

    def visit_FString(self, node):
        visited_parts = [self.visit(p) for p in node.parts]
        merged = []
        for p in visited_parts:
            piece_str = None
            if isinstance(p, str):
                piece_str = p
            elif isinstance(p, BooleanLiteral):
                piece_str = 'True' if p.value else 'False'
            elif isinstance(p, FloatLiteral):
                piece_str = str(p.to_float())
            elif isinstance(p, int) and not isinstance(p, bool):
                piece_str = str(p)

            if piece_str is not None:
                if merged and isinstance(merged[-1], str):
                    merged[-1] = merged[-1] + piece_str
                else:
                    merged.append(piece_str)
            else:
                merged.append(p)
        node.parts = merged
        if len(node.parts) == 0:
            return ""
        if len(node.parts) == 1 and isinstance(node.parts[0], str):
            return node.parts[0]
        return node

    def visit_Condition(self, node: Condition):
        orig_left, orig_right = node.left, node.right
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)

        def _num_val(v):
            if isinstance(v, BooleanLiteral):
                return 1 if v.value else 0
            if isinstance(v, FloatLiteral):
                return v.to_float()
            if isinstance(v, int) and not isinstance(v, bool):
                return v
            return None

        val_left = _num_val(node.left)
        val_right = _num_val(node.right)

        if val_left is not None and val_right is not None:
            u_bw = _unsigned_bit_width(node, orig_left, orig_right, node.left, node.right)
            if u_bw is not None and isinstance(val_left, int) and isinstance(val_right, int):
                mask = (1 << u_bw) - 1
                val_left = val_left & mask
                val_right = val_right & mask
            op = node.operator
            if op == '==':
                return BooleanLiteral(val_left == val_right)
            elif op == '!=':
                return BooleanLiteral(val_left != val_right)
            elif op == '<':
                return BooleanLiteral(val_left < val_right)
            elif op == '<=':
                return BooleanLiteral(val_left <= val_right)
            elif op == '>':
                return BooleanLiteral(val_left > val_right)
            elif op == '>=':
                return BooleanLiteral(val_left >= val_right)

        if isinstance(node.left, str) and isinstance(node.right, str):
            l_s = StringEngine.unescape_ast_str(node.left)
            r_s = StringEngine.unescape_ast_str(node.right)
            op = node.operator
            if op == '==':
                return BooleanLiteral(l_s == r_s)
            elif op == '!=':
                return BooleanLiteral(l_s != r_s)
            elif op == '<':
                return BooleanLiteral(l_s < r_s)
            elif op == '<=':
                return BooleanLiteral(l_s <= r_s)
            elif op == '>':
                return BooleanLiteral(l_s > r_s)
            elif op == '>=':
                return BooleanLiteral(l_s >= r_s)
            elif op == 'in':
                return BooleanLiteral(l_s in r_s)
            elif op == 'not in':
                return BooleanLiteral(l_s not in r_s)
        return node

    def visit_LogicalCondition(self, node: LogicalCondition):
        node.left = self.visit(node.left)
        node.right = self.visit(node.right)

        left_val = int(node.left.value) if isinstance(node.left, BooleanLiteral) else (node.left if isinstance(node.left, int) else None)
        right_val = int(node.right.value) if isinstance(node.right, BooleanLiteral) else (node.right if isinstance(node.right, int) else None)

        if left_val is not None and right_val is not None:
            if node.operator in ('and', '&&'):
                return BooleanLiteral(bool(left_val != 0 and right_val != 0))
            elif node.operator in ('or', '||'):
                return BooleanLiteral(bool(left_val != 0 or right_val != 0))

        if left_val is not None:
            if node.operator in ('and', '&&'):
                if left_val == 0:
                    return BooleanLiteral(False)
                return node.right
            elif node.operator in ('or', '||'):
                if left_val != 0:
                    return BooleanLiteral(True)
                return node.right

        if right_val is not None and not _has_side_effects(node.left):
            if node.operator in ('and', '&&'):
                if right_val == 0:
                    return BooleanLiteral(False)
                return node.left
            elif node.operator in ('or', '||'):
                if right_val != 0:
                    return BooleanLiteral(True)
                return node.left

        return node
