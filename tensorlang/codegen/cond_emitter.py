# tensorlang/codegen/cond_emitter.py
from typing import Callable, Dict, Optional, Tuple, Union
from tensorlang.ast import (
    Condition, LogicalCondition, Variable, Expression, FunctionCall,
    ArrayAccess, FloatLiteral, BooleanLiteral, ArrayLiteral, TupleLiteral,
    DictLiteral, SetLiteral, SliceExpr, ListComp, DictComp, MethodCallExpr,
    FString, StringConcat, AttributeAccess, TernaryExpr
)
from tensorlang.semantics.types import TensorType
from tensorlang.core.compiler_warnings import warn_if_16bit_cmp_overflow
from .base_generator import BaseGenerator


# Table-driven jump maps for condition code generation (jump to false_label when condition is FALSE)
_INT_FALSE_JUMP_TABLE: Dict[str, str] = {
    '==': 'jne',
    '!=': 'je',
    '>': 'jle',
    '<': 'jge',
    '>=': 'jl',
    '<=': 'jg',
    'is': 'jne',
    'is not': 'je',
}

_UINT_FALSE_JUMP_TABLE: Dict[str, str] = {
    '==': 'jne',
    '!=': 'je',
    '>': 'jbe',
    '<': 'jae',
    '>=': 'jb',
    '<=': 'ja',
    'is': 'jne',
    'is not': 'je',
}

_UNSIGNED_TYPES = frozenset({
    'u8', 'u16', 'u32', 'uint8', 'uint16', 'uint32', 'uint', 'word', 'byte',
})

# Lexicographical comparison: strcmp_lex returns <0, 0, >0 in ax
_LEX_FALSE_JUMP_TABLE: Dict[str, str] = {
    '<': 'jge',
    '<=': 'jg',
    '>': 'jle',
    '>=': 'jl',
}

# 32-bit fixed-point (dx:ax vs cx:bx) relational jump table:
# Maps operator -> (hi_true_jmp, hi_false_jmp, lo_false_unsigned_jmp)
_FLOAT_REL_JUMP_TABLE: Dict[str, Tuple[str, str, str]] = {
    '>': ('jg', 'jl', 'jbe'),
    '<': ('jl', 'jg', 'jae'),
    '>=': ('jg', 'jl', 'jb'),
    '<=': ('jl', 'jg', 'ja'),
}

# Peephole optimization table for ord(ch) range checks in `and` conditions
_ORD_RANGE_METHOD_MAP: Dict[Tuple[int, int], str] = {
    (97, 122): 'islower',
    (65, 90): 'isupper',
    (48, 57): 'isdigit',
}

_COLLECTION_TYPES = ('array', 'tuple', 'set', 'frozenset', 'dict', 'range')
_SEQUENCE_TYPES = ('array', 'tuple', 'set', 'frozenset')
_STRING_TYPES = ('string', 'str_ptr', 'char')


class ConditionEmitter(BaseGenerator):
    """Refactored table-driven condition code generator."""

    _INT_FALSE_JUMP_TABLE = _INT_FALSE_JUMP_TABLE
    _UINT_FALSE_JUMP_TABLE = _UINT_FALSE_JUMP_TABLE
    _LEX_FALSE_JUMP_TABLE = _LEX_FALSE_JUMP_TABLE
    _FLOAT_REL_JUMP_TABLE = _FLOAT_REL_JUMP_TABLE
    _ORD_RANGE_METHOD_MAP = _ORD_RANGE_METHOD_MAP

    def __init__(self, parent):
        super().__init__(parent)
        self._logical_dispatch: Dict[str, Callable[[LogicalCondition, str], None]] = {
            'and': self._emit_logical_and,
            '&&': self._emit_logical_and,
            'or': self._emit_logical_or,
            '||': self._emit_logical_or,
            'not': self._emit_logical_not,
            '!': self._emit_logical_not,
        }

    def generate_condition_value(
        self,
        condition: Union[Condition, LogicalCondition, BooleanLiteral, int],
        target_reg: str = 'ax',
    ) -> str:
        if isinstance(condition, BooleanLiteral):
            self.parent.asm_code.append(f"    mov {target_reg}, {1 if condition.value else 0}")
            return target_reg
        if isinstance(condition, int):
            self.parent.asm_code.append(f"    mov {target_reg}, {1 if condition != 0 else 0}")
            return target_reg

        lbl_id = self.parent.get_new_label_id()
        false_lbl = f".cond_val_false_{lbl_id}"
        done_lbl = f".cond_val_done_{lbl_id}"
        self.generate_condition_check(condition, false_lbl)
        self.parent.asm_code.extend([
            f"    mov {target_reg}, 1",
            f"    jmp {done_lbl}",
            f"{false_lbl}:",
            f"    xor {target_reg}, {target_reg}",
            f"{done_lbl}:",
        ])
        return target_reg

    def generate_condition_check(
        self,
        condition: Union[Condition, LogicalCondition, BooleanLiteral, int],
        false_label: str,
    ):
        if isinstance(condition, BooleanLiteral):
            if not condition.value:
                self.parent.asm_code.append(f"    jmp {false_label}")
            return
        if isinstance(condition, int):
            if condition == 0:
                self.parent.asm_code.append(f"    jmp {false_label}")
            return
        if isinstance(condition, LogicalCondition):
            handler = self._logical_dispatch.get(condition.operator)
            if handler is not None:
                handler(condition, false_label)
                return
        if getattr(condition, 'inverted', False):
            inv_id = self.parent.get_new_label_id()
            inner_false_lbl = f".inv_false_{inv_id}"
            clone = Condition(condition.left, condition.operator, condition.right)
            self._generate_simple_condition_check(clone, inner_false_lbl)
            self.parent.asm_code.extend([f"    jmp {false_label}", f"{inner_false_lbl}:"])
            return
        self._generate_simple_condition_check(condition, false_label)

    def _try_emit_ord_range_peephole(self, left: Condition, right: Condition, false_label: str) -> bool:
        if not (isinstance(left, Condition) and isinstance(right, Condition)):
            return False
        if not (
            isinstance(left.left, FunctionCall)
            and left.left.module is None
            and left.left.function == 'ord'
            and len(left.left.args) == 1
            and isinstance(right.left, FunctionCall)
            and right.left.module is None
            and right.left.function == 'ord'
            and len(right.left.args) == 1
            and left.operator == '>='
            and right.operator == '<='
        ):
            return False
        method_name = _ORD_RANGE_METHOD_MAP.get((left.right, right.right))
        if method_name is None:
            return False
        mc = MethodCallExpr(object=left.left.args[0], method_name=method_name, args=[])
        self._generate_simple_condition_check(Condition(left=mc, operator='==', right=1), false_label)
        return True

    def _emit_logical_and(self, condition: LogicalCondition, false_label: str):
        conds = getattr(condition, 'conditions', None) or [condition.left, condition.right]
        conds = [c for c in conds if c is not None]
        if len(conds) == 2 and self._try_emit_ord_range_peephole(conds[0], conds[1], false_label):
            return
        for sub in conds:
            self.generate_condition_check(sub, false_label)

    def _emit_logical_or(self, condition: LogicalCondition, false_label: str):
        conds = getattr(condition, 'conditions', None) or [condition.left, condition.right]
        conds = [c for c in conds if c is not None]
        if not conds:
            return
        true_label = f".or_true_{self.parent.get_new_label_id()}"
        for sub in conds[:-1]:
            next_label = f".or_next_{self.parent.get_new_label_id()}"
            self.generate_condition_check(sub, next_label)
            self.parent.asm_code.extend([f"    jmp {true_label}", f"{next_label}:"])
        self.generate_condition_check(conds[-1], false_label)
        self.parent.asm_code.append(f"{true_label}:")

    def _emit_logical_not(self, condition: LogicalCondition, false_label: str):
        conds = getattr(condition, 'conditions', None)
        target = conds[0] if conds else condition.left
        inner_false_label = f".not_false_{self.parent.get_new_label_id()}"
        self.generate_condition_check(target, inner_false_label)
        self.parent.asm_code.extend([f"    jmp {false_label}", f"{inner_false_label}:"])

    def _is_32bit(self, node) -> bool:
        if isinstance(node, FloatLiteral):
            return True
        if isinstance(node, Variable) and (node.name in self.parent.current_var_types or node.name in self.parent.variables):
            var_info = self.parent.data_gen.get_variable(node.name)
            return var_info.get('size', 1) == 4 or self.parent.expr_gen._get_expr_type(node) == 'float'
        if isinstance(node, (Expression, ArrayAccess, FunctionCall, AttributeAccess, MethodCallExpr, TernaryExpr)):
            return self.parent.expr_gen._get_expr_type(node) == 'float'
        eval_type = getattr(node, 'eval_type', None)
        if isinstance(eval_type, TensorType) and not eval_type.is_unknown:
            return eval_type.is_float
        if isinstance(node, Variable):
            var_info = self.parent.data_gen.get_variable(node.name)
            return var_info.get('size', 1) == 4 or self.parent.expr_gen._get_expr_type(node) == 'float'
        return False

    def _is_string_operand(self, node) -> bool:
        if isinstance(node, (str, FString, StringConcat)):
            return True
        if isinstance(node, Variable) and (node.name in self.parent.current_var_types or node.name in self.parent.variables):
            if node.name == 'None':
                return False
            return self.parent.expr_gen._get_expr_type(node) in _STRING_TYPES
        if isinstance(node, (FunctionCall, MethodCallExpr, ArrayAccess, AttributeAccess, SliceExpr, Expression, TernaryExpr)):
            return self.parent.expr_gen._get_expr_type(node) in _STRING_TYPES
        eval_type = getattr(node, 'eval_type', None)
        if isinstance(eval_type, TensorType) and not eval_type.is_unknown:
            return eval_type.is_string or eval_type.is_char
        if isinstance(node, Variable):
            if node.name == 'None':
                return False
            return self.parent.expr_gen._get_expr_type(node) in _STRING_TYPES
        return False

    def _resolve_collection_info(self, node):
        if isinstance(node, Variable):
            return self.parent.data_gen.get_variable(node.name)
        return self.parent.expr_gen._materialize_temp_collection(node)

    def _emit_found_epilogue(self, found_lbl: str, not_found_lbl: str, done_lbl: str, false_label: str, negate: bool):
        if negate:
            self.parent.asm_code.extend([f"{found_lbl}:", f"    jmp {false_label}", f"{not_found_lbl}:"])
        else:
            self.parent.asm_code.extend([
                f"{found_lbl}:",
                f"    jmp {done_lbl}",
                f"{not_found_lbl}:",
                f"    jmp {false_label}",
                f"{done_lbl}:",
            ])

    def _emit_dict_in_check(
        self,
        dict_info,
        key_node,
        false_label: str,
        negate: bool = False,
        base_ptr_reg: Optional[str] = None,
    ):
        lbl = self.parent.get_new_label_id()
        label = dict_info.get('label', '')
        k_size = dict_info.get('key_size', 64)
        if base_ptr_reg:
            base_tmp = self.parent.data_gen.get_variable(f"__din_base_{lbl}", 'number', 2)
            self.parent.asm_code.append(f"    mov [var_{base_tmp['id']}], {base_ptr_reg}")

        found_lbl = f".din_found_{lbl}"
        not_found_lbl = f".din_not_found_{lbl}"
        done_lbl = f".din_done_{lbl}"

        if k_size == 64:
            self.parent.used_functions.add('strcmp')
            self.parent.expr_gen._load_string_arg(key_node, 'si')
            self.parent.asm_code.append("    mov dx, si")
            ptr_reg = 'di'
            if base_ptr_reg:
                self.parent.asm_code.extend([f"    mov {ptr_reg}, [var_{base_tmp['id']}]", f"    mov cx, [{ptr_reg}]"])
            else:
                self.parent.asm_code.extend([f"    mov cx, [{label}]"])
            self.parent.asm_code.extend([
                "    cmp cx, 0",
                f"    je {not_found_lbl}",
                *([f"    mov {ptr_reg}, {label}"] if not base_ptr_reg else []),
                f"    add {ptr_reg}, 4",
                f".din_loop_{lbl}:",
                "    push cx", "    push dx", "    push di",
                "    mov si, dx", "    call strcmp",
                "    pop di", "    pop dx", "    pop cx",
                "    or ax, ax",
                f"    jz {found_lbl}",
                "    add di, 64", "    dec cx",
                f"    jnz .din_loop_{lbl}",
                f"    jmp {not_found_lbl}",
            ])
        else:
            self.parent.expr_gen._generate_value_to_reg(key_node, 'ax')
            if base_ptr_reg:
                self.parent.asm_code.extend([f"    mov si, [var_{base_tmp['id']}]", "    mov cx, [si]"])
            else:
                self.parent.asm_code.extend([f"    mov cx, [{label}]"])
            self.parent.asm_code.extend([
                "    cmp cx, 0",
                f"    je {not_found_lbl}",
                *([f"    mov si, {label}"] if not base_ptr_reg else []),
                "    add si, 4",
                f".din_loop_{lbl}:",
                "    cmp [si], ax",
                f"    je {found_lbl}",
                "    add si, 2", "    dec cx",
                f"    jnz .din_loop_{lbl}",
                f"    jmp {not_found_lbl}",
            ])

        self._emit_found_epilogue(found_lbl, not_found_lbl, done_lbl, false_label, negate)

    def _emit_sequence_comparison(self, op: str, left_info, right_info, false_label: str):
        lbl = self.parent.get_new_label_id()
        l_lbl, r_lbl = left_info['label'], right_info['label']
        l_es, r_es = left_info.get('element_size', 2), right_info.get('element_size', 2)
        true_lbl = f".seq_cmp_true_{lbl}"

        if op in ('==', '!='):
            mismatch_target = true_lbl if op == '!=' else false_label
            match_target = false_label if op == '!=' else true_lbl
            self.parent.asm_code.extend([
                f"    mov cx, [{l_lbl}]", f"    cmp cx, [{r_lbl}]",
                f"    jne {mismatch_target}",
                "    cmp cx, 0", f"    je {match_target}",
                f"    mov si, {l_lbl}", "    add si, 2",
                f"    mov di, {r_lbl}", "    add di, 2",
                f".seq_eq_loop_{lbl}:",
            ])
            if l_es == 64 and r_es == 64:
                self.parent.used_functions.add('strcmp')
                self.parent.asm_code.extend([
                    "    push cx", "    push si", "    push di",
                    "    call strcmp",
                    "    pop di", "    pop si", "    pop cx",
                    "    or ax, ax", f"    jnz {mismatch_target}",
                    "    add si, 64", "    add di, 64",
                ])
            elif l_es == 4 and r_es == 4:
                self.parent.asm_code.extend([
                    "    mov ax, [si]", "    cmp ax, [di]", f"    jne {mismatch_target}",
                    "    mov ax, [si+2]", "    cmp ax, [di+2]", f"    jne {mismatch_target}",
                    "    add si, 4", "    add di, 4",
                ])
            elif l_es == 2 and r_es == 2:
                self.parent.asm_code.extend([
                    "    mov ax, [si]", "    cmp ax, [di]", f"    jne {mismatch_target}",
                    "    add si, 2", "    add di, 2",
                ])
            else:
                self.parent.asm_code.append(f"    jmp {mismatch_target}")
            self.parent.asm_code.extend([
                "    dec cx", f"    jnz .seq_eq_loop_{lbl}",
                f"    jmp {match_target}", f"{true_lbl}:",
            ])
            return

        self.parent.asm_code.extend([
            f"    mov cx, [{l_lbl}]", f"    cmp cx, [{r_lbl}]",
            f"    jle .seq_lex_min_{lbl}", f"    mov cx, [{r_lbl}]",
            f".seq_lex_min_{lbl}:",
            "    cmp cx, 0", f"    je .seq_lex_prefix_{lbl}",
            f"    mov si, {l_lbl}", "    add si, 2",
            f"    mov di, {r_lbl}", "    add di, 2",
            f".seq_lex_loop_{lbl}:",
        ])
        if l_es == 64 and r_es == 64:
            self.parent.used_functions.add('strcmp_lex')
            self.parent.asm_code.extend([
                "    push cx", "    push si", "    push di",
                "    call strcmp_lex",
                "    pop di", "    pop si", "    pop cx",
                "    cmp ax, 0",
                f"    jl .seq_lex_lt_{lbl}", f"    jg .seq_lex_gt_{lbl}",
                "    add si, 64", "    add di, 64",
            ])
        elif l_es == 4 and r_es == 4:
            self.parent.asm_code.extend([
                "    mov ax, [si+2]", "    cmp ax, [di+2]",
                f"    jl .seq_lex_lt_{lbl}", f"    jg .seq_lex_gt_{lbl}",
                "    mov ax, [si]", "    cmp ax, [di]",
                f"    jb .seq_lex_lt_{lbl}", f"    ja .seq_lex_gt_{lbl}",
                "    add si, 4", "    add di, 4",
            ])
        else:
            self.parent.asm_code.extend([
                "    mov ax, [si]", "    cmp ax, [di]",
                f"    jl .seq_lex_lt_{lbl}", f"    jg .seq_lex_gt_{lbl}",
                "    add si, 2", "    add di, 2",
            ])
        self.parent.asm_code.extend([
            "    dec cx", f"    jnz .seq_lex_loop_{lbl}",
            f".seq_lex_prefix_{lbl}:",
            f"    mov ax, [{l_lbl}]", f"    cmp ax, [{r_lbl}]",
            f"    {_LEX_FALSE_JUMP_TABLE[op]} {false_label}",
            f"    jmp {true_lbl}",
            f".seq_lex_lt_{lbl}:",
            *([] if op in ('<', '<=') else [f"    jmp {false_label}"]),
            f"    jmp {true_lbl}",
            f".seq_lex_gt_{lbl}:",
            *([] if op in ('>', '>=') else [f"    jmp {false_label}"]),
            f"{true_lbl}:",
        ])

    def _emit_dict_equality(self, op: str, d1_info, d2_info, false_label: str):
        lbl = self.parent.get_new_label_id()
        l1, l2 = d1_info['label'], d2_info['label']
        k1_s, k2_s = d1_info.get('key_size', 64), d2_info.get('key_size', 64)
        v1_s, v2_s = d1_info.get('value_size', 2), d2_info.get('value_size', 2)
        vo1 = d1_info.get('val_offset', 4 + d1_info.get('capacity', 16) * k1_s)
        vo2 = d2_info.get('val_offset', 4 + d2_info.get('capacity', 16) * k2_s)

        true_lbl = f".dict_eq_true_{lbl}"
        mismatch_target = true_lbl if op == '!=' else false_label
        match_target = false_label if op == '!=' else true_lbl

        if k1_s != k2_s:
            self.parent.asm_code.extend([f"    jmp {mismatch_target}", f"{true_lbl}:"])
            return

        idx1 = self.parent.data_gen.get_variable(f"__deq_i1_{lbl}", 'number', 2)
        idx2 = self.parent.data_gen.get_variable(f"__deq_i2_{lbl}", 'number', 2)
        self.parent.asm_code.extend([
            f"    mov ax, [{l1}]", f"    cmp ax, [{l2}]", f"    jne {mismatch_target}",
            "    cmp ax, 0", f"    je {match_target}",
            f"    mov word [var_{idx1['id']}], 0",
            f".deq_outer_{lbl}:",
            f"    mov bx, [var_{idx1['id']}]", f"    cmp bx, [{l1}]", f"    jge {match_target}",
            f"    mov word [var_{idx2['id']}], 0",
            f".deq_inner_{lbl}:",
            f"    mov cx, [var_{idx2['id']}]", f"    cmp cx, [{l2}]", f"    jge {mismatch_target}",
        ])
        if k1_s == 64:
            self.parent.used_functions.add('strcmp')
            self.parent.asm_code.extend([
                f"    mov ax, [var_{idx1['id']}]", "    shl ax, 6",
                f"    mov si, {l1}", "    add si, 4", "    add si, ax",
                f"    mov ax, [var_{idx2['id']}]", "    shl ax, 6",
                f"    mov di, {l2}", "    add di, 4", "    add di, ax",
                "    call strcmp", "    or ax, ax", f"    jz .deq_kmatch_{lbl}",
            ])
        else:
            self.parent.asm_code.extend([
                f"    mov bx, [var_{idx1['id']}]", "    shl bx, 1",
                f"    mov si, {l1}", "    add si, 4", "    add si, bx", "    mov ax, [si]",
                f"    mov bx, [var_{idx2['id']}]", "    shl bx, 1",
                f"    mov di, {l2}", "    add di, 4", "    add di, bx",
                "    cmp ax, [di]", f"    je .deq_kmatch_{lbl}",
            ])
        self.parent.asm_code.extend([
            f"    inc word [var_{idx2['id']}]", f"    jmp .deq_inner_{lbl}",
            f".deq_kmatch_{lbl}:",
        ])
        if v1_s == 64 and v2_s == 64:
            self.parent.used_functions.add('strcmp')
            self.parent.asm_code.extend([
                f"    mov ax, [var_{idx1['id']}]", "    shl ax, 6",
                f"    mov si, {l1}", f"    add si, {vo1}", "    add si, ax",
                f"    mov ax, [var_{idx2['id']}]", "    shl ax, 6",
                f"    mov di, {l2}", f"    add di, {vo2}", "    add di, ax",
                "    call strcmp", "    or ax, ax", f"    jnz {mismatch_target}",
            ])
        elif v1_s == 2 and v2_s == 2:
            self.parent.asm_code.extend([
                f"    mov bx, [var_{idx1['id']}]", "    shl bx, 1",
                f"    mov si, {l1}", f"    add si, {vo1}", "    add si, bx", "    mov ax, [si]",
                f"    mov bx, [var_{idx2['id']}]", "    shl bx, 1",
                f"    mov di, {l2}", f"    add di, {vo2}", "    add di, bx",
                "    cmp ax, [di]", f"    jne {mismatch_target}",
            ])
        self.parent.asm_code.extend([
            f"    inc word [var_{idx1['id']}]", f"    jmp .deq_outer_{lbl}",
            f"{true_lbl}:",
        ])

    def _emit_membership_check(self, condition: Condition, false_label: str):
        negate = condition.operator == 'not in'
        right = condition.right

        if isinstance(right, FunctionCall) and right.module is None and right.function == 'range':
            rng_tmp = f"__in_rng_{self.parent.get_new_label_id()}"
            r_info = self.parent.collection_gen.generate_range_creation(rng_tmp, right.args, target_reg='none')
            self.parent.collection_gen.generate_range_in_check(condition.left, r_info, target_reg='ax', negate=negate)
            self.parent.asm_code.extend(["    cmp ax, 0", f"    je {false_label}"])
            return

        if isinstance(right, Variable):
            cand = self.parent.data_gen.get_variable(right.name)
            if cand.get('type') == 'range':
                self.parent.collection_gen.generate_range_in_check(condition.left, cand, target_reg='ax', negate=negate)
                self.parent.asm_code.extend(["    cmp ax, 0", f"    je {false_label}"])
                return
            if cand.get('type') == 'dict':
                self._emit_dict_in_check(cand, condition.left, false_label, negate=negate)
                return

        if isinstance(right, (DictLiteral, DictComp)):
            d_info = self.parent.expr_gen._materialize_temp_collection(right)
            self._emit_dict_in_check(d_info, condition.left, false_label, negate=negate)
            return

        if isinstance(right, ArrayAccess) and self.parent.expr_gen._get_expr_type(right) == 'dict':
            outer_name = right.array
            outer_info = self.parent.data_gen.get_variable(outer_name) if isinstance(outer_name, str) else {}
            tmpl = outer_info.get('inner_template', {})
            self.parent.expr_gen.generate_array_access(right, 'si')
            self._emit_dict_in_check(tmpl, condition.left, false_label, negate=negate, base_ptr_reg='si')
            return

        seq_info = None
        if isinstance(right, (ArrayLiteral, TupleLiteral, SetLiteral, SliceExpr, ListComp, MethodCallExpr, FunctionCall, Expression)):
            if self.parent.expr_gen._get_expr_type(right) in _SEQUENCE_TYPES:
                seq_info = self.parent.expr_gen._materialize_temp_collection(right)
        elif isinstance(right, Variable):
            cand = self.parent.data_gen.get_variable(right.name)
            if cand.get('type') in _SEQUENCE_TYPES:
                seq_info = cand

        if seq_info is not None:
            self._emit_seq_in_check(seq_info, condition.left, false_label, negate)
            return

        self._emit_substring_in_check(condition.left, right, false_label, negate)

    def _emit_seq_in_check(self, seq_info, left_node, false_label: str, negate: bool):
        lbl = self.parent.get_new_label_id()
        label = seq_info['label']
        elem_type = seq_info.get('element_type', 'number')
        elem_size = seq_info.get('element_size', 2)
        left_t = self.parent.expr_gen._get_expr_type(left_node)
        found_lbl = f".in_seq_found_{lbl}"
        not_found_lbl = f".in_seq_not_found_{lbl}"
        done_lbl = f".in_seq_done_{lbl}"

        if elem_size == 64 and left_t in ('int', 'number', 'bool'):
            self.parent.expr_gen._generate_value_to_reg(left_node, 'ax')
            self.parent.asm_code.extend([
                f"    mov cx, [{label}]", "    cmp cx, 0", f"    je {not_found_lbl}",
                f"    mov si, {label}", "    add si, 2",
                f".in_seq_loop_{lbl}:",
                "    cmp byte [si+58], 0", f"    je .in_seq_mnext_{lbl}",
                "    cmp [si+60], ax", f"    je {found_lbl}",
                f".in_seq_mnext_{lbl}:",
                "    add si, 64", "    dec cx", f"    jnz .in_seq_loop_{lbl}",
                f"    jmp {not_found_lbl}",
            ])
        elif elem_type == 'string' or elem_size == 64:
            self.parent.used_functions.add('strcmp')
            self.parent.expr_gen._load_string_arg(left_node, 'si')
            self.parent.asm_code.extend([
                "    mov dx, si",
                f"    mov cx, [{label}]", "    cmp cx, 0", f"    je {not_found_lbl}",
                f"    mov di, {label}", "    add di, 2",
                f".in_seq_loop_{lbl}:",
                "    push cx", "    push dx", "    push di",
                "    mov si, dx", "    call strcmp",
                "    pop di", "    pop dx", "    pop cx",
                "    or ax, ax", f"    jz {found_lbl}",
                "    add di, 64", "    dec cx", f"    jnz .in_seq_loop_{lbl}",
                f"    jmp {not_found_lbl}",
            ])
        elif elem_size == 4:
            self.parent.expr_gen._load_float_operand(left_node, 'dx:ax')
            self.parent.asm_code.extend([
                f"    mov cx, [{label}]", "    cmp cx, 0", f"    je {not_found_lbl}",
                f"    mov si, {label}", "    add si, 2",
                f".in_seq_loop_{lbl}:",
                "    cmp [si], ax", f"    jne .in_seq_next_{lbl}",
                "    cmp [si+2], dx", f"    je {found_lbl}",
                f".in_seq_next_{lbl}:",
                "    add si, 4", "    dec cx", f"    jnz .in_seq_loop_{lbl}",
                f"    jmp {not_found_lbl}",
            ])
        else:
            self.parent.expr_gen._generate_value_to_reg(left_node, 'ax')
            self.parent.asm_code.extend([
                f"    mov cx, [{label}]", "    cmp cx, 0", f"    je {not_found_lbl}",
                f"    mov si, {label}", "    add si, 2",
                f".in_seq_loop_{lbl}:",
                "    cmp [si], ax", f"    je {found_lbl}",
                "    add si, 2", "    dec cx", f"    jnz .in_seq_loop_{lbl}",
                f"    jmp {not_found_lbl}",
            ])

        self._emit_found_epilogue(found_lbl, not_found_lbl, done_lbl, false_label, negate)

    def _emit_substring_in_check(self, left_node, right_node, false_label: str, negate: bool):
        if isinstance(left_node, FunctionCall):
            self.parent.expr_gen.generate_function_call(left_node, 'si')
        else:
            self.parent.expr_gen._load_string_arg(left_node, 'si')
        self.parent.asm_code.append("    push si")

        if isinstance(right_node, FunctionCall):
            self.parent.expr_gen.generate_function_call(right_node, 'si')
            self.parent.asm_code.append("    mov di, si")
        else:
            self.parent.expr_gen._load_string_arg(right_node, 'di')
        self.parent.asm_code.append("    pop si")

        lbl = self.parent.get_new_label_id()
        found_lbl = f".in_str_found_{lbl}"
        not_found_lbl = f".in_str_not_found_{lbl}"
        done_lbl = f".in_str_done_{lbl}"
        self.parent.asm_code.extend([
            "    cmp byte [si], 0", f"    je {found_lbl}",
            f".in_str_outer_{lbl}:",
            "    cmp byte [di], 0", f"    je {not_found_lbl}",
            "    push si", "    push di",
            f".in_str_inner_{lbl}:",
            "    mov al, [si]", "    or al, al", f"    jz .in_str_match_{lbl}",
            "    cmp al, [di]", f"    jne .in_str_next_{lbl}",
            "    inc si", "    inc di", f"    jmp .in_str_inner_{lbl}",
            f".in_str_next_{lbl}:",
            "    pop di", "    pop si", "    inc di", f"    jmp .in_str_outer_{lbl}",
            f".in_str_match_{lbl}:",
            "    pop di", "    pop si",
        ])
        self._emit_found_epilogue(found_lbl, not_found_lbl, done_lbl, false_label, negate)

    def _emit_collection_truthiness_check(self, condition: Condition, left_type: str, false_label: str):
        if left_type == 'range':
            if isinstance(condition.left, FunctionCall) and condition.left.module is None and condition.left.function == 'range':
                rng_tmp = f"__truth_rng_{self.parent.get_new_label_id()}"
                r_info = self.parent.collection_gen.generate_range_creation(rng_tmp, condition.left.args, target_reg='none')
            else:
                r_info = self.parent.data_gen.get_variable(condition.left.name)
            self.parent.collection_gen._emit_range_len(r_info, 'ax')
            self.parent.asm_code.append("    cmp ax, 0")
        else:
            c_info = self._resolve_collection_info(condition.left)
            self.parent.asm_code.append(f"    cmp word [{c_info['label']}], 0")
        jmp_ins = 'je' if condition.operator == '!=' else 'jne'
        self.parent.asm_code.append(f"    {jmp_ins} {false_label}")

    def _emit_string_comparison(
        self,
        condition: Condition,
        left_is_string: bool,
        right_is_string: bool,
        false_label: str,
    ):
        if (
            left_is_string
            and not right_is_string
            and isinstance(condition.right, int)
            and condition.right == 0
            and not isinstance(condition.right, bool)
            and condition.operator in ('!=', '==')
        ):
            if isinstance(condition.left, FunctionCall):
                self.parent.expr_gen.generate_function_call(condition.left, 'si')
            else:
                self.parent.expr_gen._load_string_arg(condition.left, 'si')
            self.parent.asm_code.append("    cmp byte [si], 0")
            jmp_ins = 'je' if condition.operator == '!=' else 'jne'
            self.parent.asm_code.append(f"    {jmp_ins} {false_label}")
            return

        if isinstance(condition.left, FunctionCall) and self.parent.expr_gen._get_expr_type(condition.left) in ('string', 'str_ptr'):
            self.parent.expr_gen.generate_function_call(condition.left, 'si')
        else:
            self.parent.expr_gen._load_string_arg(condition.left, 'si')
        self.parent.asm_code.append("    push si")

        if isinstance(condition.right, FunctionCall) and self.parent.expr_gen._get_expr_type(condition.right) in ('string', 'str_ptr'):
            self.parent.expr_gen.generate_function_call(condition.right, 'si')
            self.parent.asm_code.append("    mov di, si")
        else:
            self.parent.expr_gen._load_string_arg(condition.right, 'di')
        self.parent.asm_code.append("    pop si")

        if condition.operator in ('==', '!='):
            self.parent.asm_code.append("    call strcmp")
            self.parent.used_functions.add('strcmp')
            jmp_ins = 'jnz' if condition.operator == '==' else 'jz'
            self.parent.asm_code.extend(["    or ax, ax", f"    {jmp_ins} {false_label}"])
        elif condition.operator in _LEX_FALSE_JUMP_TABLE:
            self.parent.asm_code.append("    call strcmp_lex")
            self.parent.used_functions.add('strcmp_lex')
            self.parent.asm_code.extend([
                "    cmp ax, 0",
                f"    {_LEX_FALSE_JUMP_TABLE[condition.operator]} {false_label}",
            ])
        else:
            self.parent.asm_code.append(f"    jmp {false_label}")

    def _emit_float_comparison(self, condition: Condition, false_label: str):
        if isinstance(condition.right, (int, FloatLiteral, Variable)):
            self.parent.expr_gen._load_float_operand(condition.left, 'dx:ax')
            self.parent.expr_gen._load_float_operand(condition.right, 'cx:bx')
        else:
            self.parent.expr_gen._load_float_operand(condition.left, 'dx:ax')
            self.parent.asm_code.extend(["    push dx", "    push ax"])
            self.parent.expr_gen._load_float_operand(condition.right, 'cx:bx')
            self.parent.asm_code.extend(["    pop ax", "    pop dx"])

        lbl_true = f"cond_true_{self.parent.get_new_label_id()}"
        lbl_neq = f"cond_neq_{self.parent.get_new_label_id()}"
        op = condition.operator
        if op == '==':
            self.parent.asm_code.extend([
                "    cmp dx, cx", f"    jne {false_label}",
                "    cmp ax, bx", f"    jne {false_label}",
            ])
        elif op == '!=':
            self.parent.asm_code.extend([
                "    cmp dx, cx", f"    jne {lbl_neq}",
                "    cmp ax, bx", f"    je {false_label}",
                f"{lbl_neq}:",
            ])
        elif op in _FLOAT_REL_JUMP_TABLE:
            hi_true, hi_false, lo_false = _FLOAT_REL_JUMP_TABLE[op]
            self.parent.asm_code.extend([
                "    cmp dx, cx",
                f"    {hi_true} {lbl_true}",
                f"    {hi_false} {false_label}",
                "    cmp ax, bx",
                f"    {lo_false} {false_label}",
                f"{lbl_true}:",
            ])

    def _is_unsigned_operand(self, node) -> bool:
        if node is None:
            return False
        eval_type = getattr(node, 'eval_type', None)
        if eval_type is not None:
            if getattr(eval_type, 'is_unsigned', False):
                return True
            if str(getattr(eval_type, 'name', eval_type)).strip().lower() in _UNSIGNED_TYPES:
                return True

        sem = getattr(self.parent, 'semantic_analyzer', None)
        unsigned_vars = set(getattr(self.parent, 'unsigned_vars', set()))
        if sem is not None:
            unsigned_vars.update(getattr(sem, 'unsigned_vars', set()))

        if isinstance(node, Variable):
            if node.name == 'None':
                return False
            curr_func = getattr(self.parent, 'current_function', None)
            if curr_func:
                local_name = f"{curr_func}_{node.name}"
                if local_name in unsigned_vars:
                    return True
                v_local = self.parent.variables.get(local_name)
                if v_local is not None:
                    return bool(v_local.get('unsigned')) or str(v_local.get('type', '')).lower() in _UNSIGNED_TYPES
            if node.name in unsigned_vars:
                return True
            if str(self.parent.current_var_types.get(node.name, '')).lower() in _UNSIGNED_TYPES:
                return True
            v_glob = self.parent.variables.get(node.name)
            if v_glob is not None:
                return bool(v_glob.get('unsigned')) or str(v_glob.get('type', '')).lower() in _UNSIGNED_TYPES
            return False

        if isinstance(node, Expression):
            return self._is_unsigned_operand(node.left) or self._is_unsigned_operand(node.right)

        if isinstance(node, FunctionCall):
            if node.module is None:
                if node.function in getattr(self.parent, 'unsigned_funcs', set()):
                    return True
                if sem is not None and node.function in getattr(sem, 'unsigned_funcs', set()):
                    return True
                ret_t = str(getattr(self.parent, 'user_function_types', {}).get(node.function, '')).lower()
                if ret_t in _UNSIGNED_TYPES:
                    return True
            return False

        if isinstance(node, TernaryExpr):
            return self._is_unsigned_operand(node.true_expr) and self._is_unsigned_operand(node.false_expr)

        return False

    def _emit_int_comparison(self, condition: Condition, false_label: str):
        self.parent.expr_gen._generate_value_to_reg(condition.left, 'ax')
        right = condition.right
        if isinstance(right, BooleanLiteral) or (isinstance(right, bool) and not isinstance(right, int)):
            b_val = 1 if (right.value if isinstance(right, BooleanLiteral) else right) else 0
            self.parent.asm_code.append(f"    cmp ax, {b_val}")
        elif isinstance(right, int):
            self.parent.asm_code.append(f"    cmp ax, {right}")
        elif isinstance(right, Variable) and right.name == 'None':
            self.parent.asm_code.append("    cmp ax, 0")
        elif isinstance(right, Variable) and self.parent.data_gen.get_variable(right.name).get('size', 1) <= 2:
            var_info = self.parent.data_gen.get_variable(right.name)
            self.parent.asm_code.append(f"    cmp ax, [var_{var_info['id']}]")
        else:
            self.parent.asm_code.append("    push ax")
            self.parent.expr_gen._generate_value_to_reg(right, 'bx')
            self.parent.asm_code.extend(["    pop ax", "    cmp ax, bx"])

        is_unsigned = self._is_unsigned_operand(condition.left) or self._is_unsigned_operand(condition.right)
        warn_if_16bit_cmp_overflow(self.parent, condition.operator, right, is_unsigned)
        jmp_table = _UINT_FALSE_JUMP_TABLE if is_unsigned else _INT_FALSE_JUMP_TABLE
        jmp_ins = jmp_table.get(condition.operator)
        if jmp_ins is not None:
            self.parent.asm_code.append(f"    {jmp_ins} {false_label}")

    def _generate_simple_condition_check(self, condition: Condition, false_label: str):
        if condition.operator in ('in', 'not in'):
            self._emit_membership_check(condition, false_label)
            return

        left_type = self.parent.expr_gen._get_expr_type(condition.left)
        right_type = self.parent.expr_gen._get_expr_type(condition.right)

        if (
            left_type in _COLLECTION_TYPES
            and isinstance(condition.right, int)
            and condition.right == 0
            and not isinstance(condition.right, bool)
            and condition.operator in ('!=', '==')
        ):
            self._emit_collection_truthiness_check(condition, left_type, false_label)
            return

        if (left_type == 'range' or right_type == 'range') and condition.operator in ('==', '!='):
            if left_type != right_type:
                if condition.operator == '==':
                    self.parent.asm_code.append(f"    jmp {false_label}")
                return
            r1_info = self._resolve_collection_info(condition.left)
            r2_info = self._resolve_collection_info(condition.right)
            self.parent.collection_gen.generate_range_equality(
                r1_info, r2_info, target_reg='ax', negate=(condition.operator == '!=')
            )
            self.parent.asm_code.extend(["    cmp ax, 0", f"    je {false_label}"])
            return

        if left_type in ('set', 'frozenset') or right_type in ('set', 'frozenset'):
            if left_type not in ('set', 'frozenset') or right_type not in ('set', 'frozenset'):
                if condition.operator == '==':
                    self.parent.asm_code.append(f"    jmp {false_label}")
                return
            self.parent.collection_gen.generate_set_relation(condition.left, condition.operator, condition.right, target_reg='ax')
            self.parent.asm_code.extend(["    cmp ax, 0", f"    je {false_label}"])
            return

        if (left_type == 'dict' or right_type == 'dict') and condition.operator in ('==', '!='):
            if left_type != right_type:
                if condition.operator == '==':
                    self.parent.asm_code.append(f"    jmp {false_label}")
                return
            d1_info = self._resolve_collection_info(condition.left)
            d2_info = self._resolve_collection_info(condition.right)
            self._emit_dict_equality(condition.operator, d1_info, d2_info, false_label)
            return

        if left_type in ('array', 'tuple') or right_type in ('array', 'tuple'):
            if left_type != right_type:
                if condition.operator == '==':
                    self.parent.asm_code.append(f"    jmp {false_label}")
                return
            l_info = self._resolve_collection_info(condition.left)
            r_info = self._resolve_collection_info(condition.right)
            self._emit_sequence_comparison(condition.operator, l_info, r_info, false_label)
            return

        left_is_string = self._is_string_operand(condition.left)
        right_is_string = self._is_string_operand(condition.right)
        if left_is_string or right_is_string:
            self._emit_string_comparison(condition, left_is_string, right_is_string, false_label)
            return

        if self._is_32bit(condition.left) or self._is_32bit(condition.right):
            self._emit_float_comparison(condition, false_label)
            return

        self._emit_int_comparison(condition, false_label)

    def analyze_condition(self, condition: Union[Condition, LogicalCondition, BooleanLiteral, int], line_num: int):
        if condition is None or isinstance(condition, (BooleanLiteral, int)):
            return
        if isinstance(condition, LogicalCondition):
            self.analyze_condition(condition.left, line_num)
            self.analyze_condition(condition.right, line_num)
        else:
            self.parent.debug.stats['conditions'] += 1
            self.parent.debug.add_ast_node('condition', self.condition_to_dict(condition), line_num)

    def condition_to_dict(self, condition: Union[Condition, LogicalCondition, BooleanLiteral, int]) -> Dict:
        if condition is None or isinstance(condition, (BooleanLiteral, int)):
            return {'type': 'literal', 'value': condition}
        if isinstance(condition, LogicalCondition):
            return {
                'left': self.condition_to_dict(condition.left),
                'operator': condition.operator,
                'right': self.condition_to_dict(condition.right),
            }

        def _serialize_operand(op):
            if isinstance(op, Variable):
                return {'type': 'variable', 'name': op.name}
            if isinstance(op, Expression):
                return {'type': 'expression'}
            if isinstance(op, FunctionCall):
                return {'type': 'function_call', 'name': op.function}
            return op

        return {
            'left': _serialize_operand(condition.left),
            'operator': condition.operator,
            'right': _serialize_operand(condition.right),
        }


ConditionGenerator = ConditionEmitter
