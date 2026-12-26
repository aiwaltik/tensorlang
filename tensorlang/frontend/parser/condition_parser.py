# parser/condition_parser.py
import re
from typing import Union, Optional, List
from tensorlang.ast import (
    Condition, LogicalCondition, Variable, Expression, FunctionCall,
    ArrayAccess, ModuleAttribute, BooleanLiteral, FloatLiteral
)
from .expression_parser import ExpressionParser
from .lexer import strip_outer_parens, split_top_level_keywords, find_top_level_operator


class ConditionParser:
    def __init__(self, parent_parser, expression_parser: Optional[ExpressionParser] = None):
        self.parent = parent_parser
        self.expression_parser = expression_parser or ExpressionParser(parent_parser)

    def _strip_outer_parens(self, s: str) -> str:
        return strip_outer_parens(s)

    def _split_top_level(self, condition_str: str, keywords: List[str]) -> Optional[tuple]:
        res = split_top_level_keywords(condition_str, keywords)
        if res is not None:
            left, _, right = res
            return left, right
        return None

    @staticmethod
    def _is_literal_val(val) -> bool:
        return isinstance(val, (int, str, BooleanLiteral, FloatLiteral))

    @staticmethod
    def _literal_truthy(val) -> bool:
        if isinstance(val, BooleanLiteral):
            return bool(val.value)
        if isinstance(val, FloatLiteral):
            return val.to_float() != 0.0
        if isinstance(val, int):
            return val != 0
        if isinstance(val, str):
            return len(val) > 0
        return bool(val)

    def try_parse_condition_expr(self, expr_str: str):
        """
        Пытается распарсить строку как условное или логическое выражение (с поддержкой
        short-circuit для литералов в `and`/`or`, операторов сравнения, `not`, `in`, `not in`).
        Возвращает None, если строка не является условным/логическим выражением.
        """
        s = self._strip_outer_parens(expr_str.strip())
        if not s:
            return None

        # Short-circuit OR на верхнем уровне для литерального левого операнда (например `4 or "w"`, `0 or "w"`)
        res_or = self._split_top_level(s, ['or', '||'])
        if res_or:
            left_str, right_str = res_or
            left_simple = self.expression_parser.parse_simple_value(self._strip_outer_parens(left_str.strip()))
            if self._is_literal_val(left_simple) and not self._has_top_level_cond_syntax(left_str):
                if self._literal_truthy(left_simple):
                    return left_simple
                right_cond = self.try_parse_condition_expr(right_str)
                if right_cond is not None:
                    return right_cond
                return self.expression_parser._parse_operand(right_str.strip())

        # Short-circuit AND на верхнем уровне для литерального левого операнда (например `4 and "w"`, `0 and "w"`)
        res_and = self._split_top_level(s, ['and', '&&'])
        if res_and:
            left_str, right_str = res_and
            left_simple = self.expression_parser.parse_simple_value(self._strip_outer_parens(left_str.strip()))
            if self._is_literal_val(left_simple) and not self._has_top_level_cond_syntax(left_str):
                if not self._literal_truthy(left_simple):
                    return left_simple
                right_cond = self.try_parse_condition_expr(right_str)
                if right_cond is not None:
                    return right_cond
                return self.expression_parser._parse_operand(right_str.strip())

        if not self._has_top_level_cond_syntax(s):
            return None

        try:
            return self.parse_condition(s)
        except SyntaxError:
            return None

    def _has_top_level_cond_syntax(self, s: str) -> bool:
        s = self._strip_outer_parens(s.strip())
        if s.startswith('not ') or (s.startswith('!') and not s.startswith('!=')):
            return True
        norm_s = re.sub(r'\bnot\s+in\b', 'not in', s)
        if split_top_level_keywords(norm_s, ['or', '||', 'and', '&&', 'not in', 'in']) is not None:
            return True
        for op in ['==', '!=', '<=', '>=', '<', '>']:
            if find_top_level_operator(s, op) is not None:
                return True
        return False

    def parse_condition(self, condition_str: str) -> Union[Condition, LogicalCondition]:
        condition_str = self._strip_outer_parens(condition_str)

        # 1. Приоритет оператора OR ('or' или '||')
        res_or = self._split_top_level(condition_str, ['or', '||'])
        if res_or:
            left_str, right_str = res_or
            return LogicalCondition(
                left=self.parse_condition(left_str),
                operator='or',
                right=self.parse_condition(right_str)
            )

        # 2. Приоритет оператора AND ('and' или '&&')
        res_and = self._split_top_level(condition_str, ['and', '&&'])
        if res_and:
            left_str, right_str = res_and
            return LogicalCondition(
                left=self.parse_condition(left_str),
                operator='and',
                right=self.parse_condition(right_str)
            )

        # 3. Оператор NOT ('not ' или '!')
        # Важно: не путать `a not in b` с унарным `not`
        norm_cond = re.sub(r'\bnot\s+in\b', 'not in', condition_str)
        if (condition_str.startswith('not ') or (condition_str.startswith('!') and not condition_str.startswith('!='))) and split_top_level_keywords(norm_cond, ['not in', 'in']) is None:
            inner_str = condition_str[4:].strip() if condition_str.startswith('not ') else condition_str[1:].strip()
            inner_str = self._strip_outer_parens(inner_str)
            invert_ops = {
                '==': '!=', '!=': '==', '<': '>=', '<=': '>', '>': '<=', '>=': '<',
                'in': 'not in', 'not in': 'in'
            }
            for op in ['==', '!=', '<=', '>=', '<', '>']:
                cond = self._parse_with_operator(inner_str, op)
                if cond and isinstance(cond, Condition):
                    cond.raw_not_op = cond.operator
                    cond.operator = invert_ops[cond.operator]
                    return cond
            in_cond = self._parse_in_operator(inner_str)
            if in_cond:
                in_cond.operator = invert_ops[in_cond.operator]
                return in_cond
            simple = self.parse_comparison_value(inner_str)
            if simple is not None:
                if isinstance(simple, BooleanLiteral):
                    return Condition(1 if simple.value else 0, '==', 0)
                return Condition(simple, '==', 0)

        return self._parse_simple_condition(condition_str)

    def _parse_in_operator(self, condition_str: str) -> Optional[Condition]:
        norm_str = re.sub(r'\bnot\s+in\b', 'not in', condition_str)
        res = split_top_level_keywords(norm_str, ['not in', 'in'])
        if res is not None:
            left_str, op, right_str = res
            left_val = self.parse_comparison_value(left_str)
            right_val = self.parse_comparison_value(right_str)
            if left_val is not None and right_val is not None:
                return Condition(left_val, op, right_val)
        return None

    def _parse_simple_condition(self, condition_str: str) -> Condition:
        for op in ['==', '!=', '<=', '>=', '<', '>']:
            condition = self._parse_with_operator(condition_str, op)
            if condition:
                return condition

        in_cond = self._parse_in_operator(condition_str)
        if in_cond:
            return in_cond

        simple = self.parse_comparison_value(condition_str)
        if simple is not None:
            if isinstance(simple, BooleanLiteral):
                return Condition(1 if simple.value else 0, '!=', 0)
            return Condition(simple, '!=', 0)

        raise SyntaxError(f"Неподдерживаемое условие: {condition_str}")

    def _parse_with_operator(self, condition_str: str, op: str) -> Optional[Union[Condition, LogicalCondition]]:
        split_res = find_top_level_operator(condition_str, op)
        if split_res:
            left_str, right_str = split_res
            left_value = self.parse_comparison_value(left_str)
            right_value = self.parse_comparison_value(right_str)
            if left_value is not None and right_value is not None:
                return Condition(left_value, op, right_value)
            if left_value is None and right_value is not None:
                for op2 in ['==', '!=', '<=', '>=', '<', '>']:
                    sub_split = find_top_level_operator(left_str, op2)
                    if sub_split:
                        _, mid_str = sub_split
                        mid_val = self.parse_comparison_value(mid_str)
                        if mid_val is not None:
                            left_cond = self._parse_simple_condition(left_str)
                            return LogicalCondition(
                                left=left_cond,
                                operator='and',
                                right=Condition(mid_val, op, right_value)
                            )
                        break
            if left_value is not None and right_value is None:
                for op2 in ['==', '!=', '<=', '>=', '<', '>']:
                    sub_split = find_top_level_operator(right_str, op2)
                    if sub_split:
                        mid_str, _ = sub_split
                        mid_val = self.parse_comparison_value(mid_str)
                        if mid_val is not None:
                            right_cond = self._parse_simple_condition(right_str)
                            return LogicalCondition(
                                left=Condition(left_value, op, mid_val),
                                operator='and',
                                right=right_cond
                            )
                        break
        return None

    def parse_comparison_value(self, s: str) -> Union[Variable, int, str, Expression, FunctionCall, ArrayAccess, ModuleAttribute, None]:
        s = self._strip_outer_parens(s.strip())

        simple_val = self.expression_parser.parse_simple_value(s)
        if simple_val is not None:
            return simple_val

        if self.expression_parser.contains_operator(s):
            expr_val = self.expression_parser.parse_expression(s)
            if expr_val is not None and not isinstance(expr_val, (Condition, LogicalCondition)):
                return expr_val

        cond_expr = self.try_parse_condition_expr(s)
        if cond_expr is not None and not isinstance(cond_expr, (Condition, LogicalCondition)):
            return cond_expr

        return None