# tensorlang/frontend/parser/lexer.py
import ast
import re
import operator as py_operator
from typing import Dict, List, Optional, Tuple


def strip_inline_comment(line: str) -> str:
    """
    Удаляет однострочный комментарий '#', учитывая кавычки и экранирование '\\'.
    Сохраняет ведущие пробелы строки, удаляя хвостовые пробелы.
    """
    in_quote: Optional[str] = None
    escape = False
    res: List[str] = []
    for ch in line:
        if escape:
            res.append(ch)
            escape = False
            continue
        if ch == '\\' and in_quote is not None:
            escape = True
            res.append(ch)
            continue
        if ch in ('"', "'"):
            if in_quote is None:
                in_quote = ch
            elif in_quote == ch:
                in_quote = None
            res.append(ch)
        elif ch == '#' and in_quote is None:
            break
        else:
            res.append(ch)
    return ''.join(res).rstrip()


def count_bracket_delta(line: str) -> int:
    """
    Подсчитывает изменение баланса скобок (), [], {} в строке вне кавычек и комментариев.
    """
    in_quote: Optional[str] = None
    escape = False
    delta = 0
    for ch in line:
        if escape:
            escape = False
            continue
        if ch == '\\' and in_quote is not None:
            escape = True
            continue
        if ch in ('"', "'"):
            if in_quote is None:
                in_quote = ch
            elif in_quote == ch:
                in_quote = None
        elif in_quote is None:
            if ch in '([{':
                delta += 1
            elif ch in ')]}':
                delta -= 1
            elif ch == '#':
                break
    return delta


def strip_outer_parens(s: str) -> str:
    """
    Удаляет внешние парные круглые скобки (например, '(a + b)' -> 'a + b'),
    но НЕ удаляет их для кортежей '(1, 2)' или несвязанных групп '(a) + (b)'.
    Корректно учитывает кавычки, экранирование и вложенные скобки [], {}.
    """
    s = s.strip()
    while s.startswith('(') and s.endswith(')'):
        if s == '()':
            break
        depth_paren = 0
        depth_other = 0
        in_quote: Optional[str] = None
        escape = False
        matched_end = True
        has_top_level_comma = False

        for i, ch in enumerate(s):
            if escape:
                escape = False
                continue
            if ch == '\\' and in_quote is not None:
                escape = True
                continue
            if in_quote is not None:
                if ch == in_quote:
                    in_quote = None
                continue
            if ch in ('"', "'"):
                in_quote = ch
                continue

            if ch == '(':
                depth_paren += 1
            elif ch == ')':
                depth_paren -= 1
                if depth_paren == 0 and i < len(s) - 1:
                    matched_end = False
                    break
            elif ch in '[{':
                depth_other += 1
            elif ch in ']}':
                depth_other -= 1
            elif ch == ',' and depth_paren == 1 and depth_other == 0:
                has_top_level_comma = True

        if matched_end and depth_paren == 0 and depth_other == 0 and in_quote is None and not has_top_level_comma:
            s = s[1:-1].strip()
        else:
            break
    return s


def split_top_level(s: str, delimiter: str = ',', max_splits: int = -1) -> List[str]:
    """
    Разбивает строку по разделителю delimiter только на верхнем уровне
    (вне любых скобок (), [], {} и вне строковых литералов).
    """
    parts: List[str] = []
    current: List[str] = []
    in_quote: Optional[str] = None
    escape = False
    depth = 0
    delim_len = len(delimiter)
    i = 0
    n = len(s)
    splits_done = 0

    while i < n:
        ch = s[i]
        if escape:
            current.append(ch)
            escape = False
            i += 1
            continue
        if ch == '\\' and in_quote is not None:
            escape = True
            current.append(ch)
            i += 1
            continue
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
            current.append(ch)
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            current.append(ch)
            i += 1
            continue

        if ch in '([{':
            depth += 1
            current.append(ch)
            i += 1
        elif ch in ')]}':
            depth = max(0, depth - 1)
            current.append(ch)
            i += 1
        elif depth == 0 and (max_splits < 0 or splits_done < max_splits) and s.startswith(delimiter, i):
            parts.append(''.join(current).strip())
            current = []
            splits_done += 1
            i += delim_len
        else:
            current.append(ch)
            i += 1

    tail = ''.join(current).strip()
    if tail or parts:
        parts.append(tail)
    return [p for p in parts if p != '' or max_splits > 0]


def split_top_level_keywords(s: str, keywords: List[str]) -> Optional[Tuple[str, str, str]]:
    """
    Ищет последнее вхождение одного из ключевых слов/операторов из keywords
    на верхнем уровне (вне скобок и кавычек) и возвращает (left, op, right).
    """
    depth = 0
    in_quote: Optional[str] = None
    escape = False
    i = 0
    n = len(s)
    last_split_idx = -1
    last_op = ""

    while i < n:
        ch = s[i]
        if escape:
            escape = False
            i += 1
            continue
        if ch == '\\' and in_quote is not None:
            escape = True
            i += 1
            continue
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i += 1
            continue
        if ch in '([{':
            depth += 1
            i += 1
            continue
        if ch in ')]}':
            depth = max(0, depth - 1)
            i += 1
            continue

        if depth == 0:
            matched_kw = None
            for kw in keywords:
                if s.startswith(kw, i):
                    if kw[0].isalpha() or kw[-1].isalpha():
                        prev_ok = (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == '_'))
                        next_idx = i + len(kw)
                        next_ok = (next_idx == n or not (s[next_idx].isalnum() or s[next_idx] == '_'))
                        if prev_ok and next_ok:
                            matched_kw = kw
                            break
                    else:
                        matched_kw = kw
                        break
            if matched_kw is not None:
                last_split_idx = i
                last_op = matched_kw
                i += len(matched_kw)
                continue
        i += 1

    if last_split_idx != -1:
        left = s[:last_split_idx].strip()
        right = s[last_split_idx + len(last_op):].strip()
        return left, last_op, right
    return None


def find_top_level_operator(expr_str: str, op: str, right_associative: bool = False) -> Optional[Tuple[str, str]]:
    """
    Находит бинарный оператор `op` на верхнем уровне (вне скобок (), [], {} и кавычек)
    справа налево (для левой ассоциативности) или слева направо (если right_associative=True).
    Корректно пропускает унарные +/-, составные операторы (<<, >>, <=, >=, ==, !=, **, //)
    и экспоненциальную запись чисел (1e-3, 3.9e+3).
    """
    res = find_top_level_operators(expr_str, [op], right_associative=right_associative)
    if res is not None:
        return res[0], res[2]
    return None


def find_top_level_operators(
    expr_str: str,
    ops: List[str],
    right_associative: bool = False
) -> Optional[Tuple[str, str, str]]:
    """
    Находит один из бинарных операторов `ops` одинакового приоритета на верхнем уровне
    справа налево (для левой ассоциативности) или слева направо (для правой ассоциативности).
    Возвращает (left, op, right).
    """
    n = len(expr_str)
    if n < 2 or not ops:
        return None

    in_quote: Optional[str] = None
    escape = False
    depth = 0
    top_level = [False] * n

    for idx, ch in enumerate(expr_str):
        if escape:
            escape = False
            continue
        if ch == '\\' and in_quote is not None:
            escape = True
            continue
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            continue
        if ch in '([{':
            depth += 1
            continue
        if ch in ')]}':
            depth = max(0, depth - 1)
            continue
        if depth == 0:
            top_level[idx] = True

    sorted_ops = sorted(ops, key=len, reverse=True)
    indices = range(1, n - 1) if right_associative else range(n - 2, 0, -1)

    for i in indices:
        for op in sorted_ops:
            op_len = len(op)
            if i + op_len > n:
                continue
            if not all(top_level[i + k] for k in range(op_len)):
                continue
            if expr_str[i:i + op_len] != op:
                continue

            if op == '*' and (
                (i > 0 and expr_str[i - 1] == '*')
                or (i + 1 < n and expr_str[i + 1] == '*')
            ):
                continue
            if op == '/' and (
                (i > 0 and expr_str[i - 1] == '/')
                or (i + 1 < n and expr_str[i + 1] == '/')
            ):
                continue

            if op in ('<', '>') and (
                (i > 0 and expr_str[i - 1] in '<>=!')
                or (i + 1 < n and expr_str[i + 1] in '<>=')
            ):
                continue
            if op == '=' and (
                (i > 0 and expr_str[i - 1] in '<>=!+-*/%')
                or (i + 1 < n and expr_str[i + 1] == '=')
            ):
                continue

            if op in ('+', '-') and i > 0 and expr_str[i - 1] in ('e', 'E'):
                if i >= 2 and (expr_str[i - 2].isdigit() or expr_str[i - 2] == '.'):
                    continue

            if op in ('+', '-'):
                prev_non_space = i - 1
                while prev_non_space >= 0 and expr_str[prev_non_space].isspace():
                    prev_non_space -= 1
                if prev_non_space < 0 or expr_str[prev_non_space] in '+-*/%&|^><=,([{':
                    continue

            left = expr_str[:i].strip()
            right = expr_str[i + op_len:].strip()
            if left and right:
                return left, op, right

    return None


def extract_parentheses(line: str, start_pos: int = 0) -> Tuple[str, int]:
    """
    Извлекает содержимое первой пары круглых скобок начиная со start_pos,
    учитывая кавычки и экранирование. Возвращает (inner_str, close_paren_index).
    """
    pos = line.find('(', start_pos)
    if pos == -1:
        return "", -1
    balance = 0
    in_quote: Optional[str] = None
    escape = False
    for i in range(pos, len(line)):
        ch = line[i]
        if escape:
            escape = False
            continue
        if ch == '\\' and in_quote is not None:
            escape = True
            continue
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
        else:
            if ch in ('"', "'"):
                in_quote = ch
            elif ch == '(':
                balance += 1
            elif ch == ')':
                balance -= 1
                if balance == 0:
                    return line[pos + 1:i].strip(), i
    return "", -1


_SAFE_BIN_OPS = {
    ast.Add: py_operator.add,
    ast.Sub: py_operator.sub,
    ast.Mult: py_operator.mul,
    ast.FloorDiv: py_operator.floordiv,
    ast.Div: py_operator.floordiv,
    ast.Mod: py_operator.mod,
    ast.Pow: py_operator.pow,
    ast.BitOr: py_operator.or_,
    ast.BitXor: py_operator.xor,
    ast.BitAnd: py_operator.and_,
    ast.LShift: py_operator.lshift,
    ast.RShift: py_operator.rshift,
}

_SAFE_UNARY_OPS = {
    ast.UAdd: py_operator.pos,
    ast.USub: py_operator.neg,
    ast.Invert: py_operator.invert,
}


def safe_eval_int(expr_str: str, env: Optional[Dict[str, int]] = None) -> Optional[int]:
    """
    Безопасно вычисляет целочисленное арифметическое выражение без использования eval().
    Поддерживает константы и переменные из словаря env.
    Возвращает int или None, если выражение содержит неизвестные переменные/конструкции.
    """
    env = env or {}
    expr_str = re.sub(r'(\d+)px\b', r'\1', expr_str.strip())
    if not expr_str:
        return None
    try:
        tree = ast.parse(expr_str, mode='eval')
    except SyntaxError:
        return None

    def _eval_node(node: ast.AST) -> int:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return int(node.value)
        if isinstance(node, ast.Name):
            if node.id in env and isinstance(env[node.id], (int, float)):
                return int(env[node.id])
            raise ValueError(f"Unknown identifier: {node.id}")
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
            return int(_SAFE_UNARY_OPS[type(node.op)](_eval_node(node.operand)))
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
            left_val = _eval_node(node.left)
            right_val = _eval_node(node.right)
            return int(_SAFE_BIN_OPS[type(node.op)](left_val, right_val))
        raise ValueError(f"Unsupported AST node: {type(node).__name__}")

    try:
        return _eval_node(tree)
    except Exception:
        return None
