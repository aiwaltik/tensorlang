from typing import Optional
from tensorlang.ast import (
    ArrayAssignment, ArrayAccess, ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral,
    Variable, Expression, FunctionCall, StringConcat, MethodCallExpr, FString, ModuleAttribute,
    AttributeAccess, StarredArg, DoubleStarredArg, SliceExpr, CompClause, ListComp, DictComp,
    TernaryExpr, KeywordArgument, BooleanLiteral, FloatLiteral, IfStatement, ForStatement,
    AssignmentStatement, UnpackAssignment, Condition
)
from .base_generator import BaseGenerator

_REGISTERS = {'ax', 'bx', 'cx', 'dx', 'si', 'di', 'bp', 'sp'}
_SHIFT_FOR_SIZE = {2: 1, 4: 2, 64: 6, 128: 7}


class CollectionEmitter(BaseGenerator):
    """Refactored x86 real-mode assembly emitter for lists, tuples, sets, ranges, and dicts.

    Factors repetitive inline ASM blocks (index normalization, bounds checking,
    64/128-byte slot offset calculation, tagged slot copying/writing, linear scan
    loops, and slot shifting/swapping) into parameterized helper methods.
    """

    MAX_SPLIT_ITEMS = 64

    COLLECTION_METHODS = {
        'append', 'insert', 'extend', 'remove', 'clear', 'index', 'pop', 'count', 'reverse', 'sort', 'copy',
        'get', 'update', 'keys', 'values', 'items',
        'add', 'discard', 'union', 'intersection', 'intersection_update',
        'difference', 'difference_update', 'symmetric_difference', 'symmetric_difference_update',
        'issubset', 'issuperset', 'isdisjoint'
    }

    def __init__(self, parent):
        super().__init__(parent)
        if not hasattr(parent, 'user_functions'):
            parent.user_functions = {}
        if not hasattr(parent, 'user_function_types'):
            parent.user_function_types = {}
        if not hasattr(parent, 'current_function'):
            parent.current_function = None

    # ------------------------------------------------------------------
    # Core Reusable ASM Emission Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _format_len_operand(len_src: str) -> str:
        s = str(len_src)
        if s.startswith('[') or s in _REGISTERS or s.lstrip('-').isdigit():
            return s
        return f"[{s}]"

    def _emit_normalize_and_check_index(
        self,
        len_src: str,
        idx_reg: str = 'bx',
        raise_oob: bool = True,
        err_msg: str = "IndexError: list index out of range",
        clamp: bool = False,
        clamp_upper: bool = True,
    ) -> None:
        """Normalizes a potentially negative index in `idx_reg` against `len_src` (`if idx < 0: idx += len`)
        and optionally emits an out-of-bounds `IndexError` check or clamps to `[0, len]`.
        """
        len_op = self._format_len_operand(len_src)
        uid = self.parent.get_new_label_id()
        self.emit_lines([
            f"    cmp {idx_reg}, 0",
            f"    jge .idx_pos_{uid}",
            f"    add {idx_reg}, {len_op}",
            f".idx_pos_{uid}:"
        ])
        if clamp:
            self.emit_lines([
                f"    cmp {idx_reg}, 0",
                f"    jge .idx_cl0_{uid}",
                f"    xor {idx_reg}, {idx_reg}",
                f".idx_cl0_{uid}:"
            ])
            if clamp_upper:
                self.emit_lines([
                    f"    cmp {idx_reg}, {len_op}",
                    f"    jle .idx_clu_{uid}",
                    f"    mov {idx_reg}, {len_op}",
                    f".idx_clu_{uid}:"
                ])
            return
        if raise_oob:
            ok_lbl = f".idx_ok_{uid}"
            err_lbl = f".idx_err_{uid}"
            self.emit_lines([
                f"    cmp {idx_reg}, 0",
                f"    jl {err_lbl}",
                f"    cmp {idx_reg}, {len_op}",
                f"    jl {ok_lbl}",
                f"{err_lbl}:"
            ])
            self.parent._emit_runtime_raise(8, err_msg)
            self.emit(f"{ok_lbl}:")

    def _emit_bounds_check(self, base_label: str, msg: str = "list index out of range") -> None:
        if getattr(self.parent, 'has_exceptions', False):
            uid = self.parent.get_new_label_id()
            ok_lbl = f".arr_bnds_ok_{uid}"
            err_lbl = f".arr_bnds_err_{uid}"
            len_op = self._format_len_operand(base_label)
            self.emit_lines([
                "    cmp bx, 0",
                f"    jl {err_lbl}",
                f"    cmp bx, {len_op}",
                f"    jl {ok_lbl}",
                f"{err_lbl}:"
            ])
            self.parent._emit_runtime_raise(8, msg)
            self.emit(f"{ok_lbl}:")

    def _emit_slot_offset(
        self,
        base_label: str,
        idx_reg: str = 'bx',
        elem_size: int = 64,
        target_reg: str = 'di',
        header_offset: Optional[int] = None,
        split_header: bool = False,
    ) -> None:
        """Emits address calculation `target_reg = base_label (+ header_offset) + idx_reg * elem_size`.
        Handles both `elem_size == 64` (`shl ax, 6`) and `elem_size == 128` (`shl ax, 7`) directly
        at emission time without post-hoc text patching.
        """
        if idx_reg != 'ax':
            self.emit(f"    mov ax, {idx_reg}")
        if elem_size in _SHIFT_FOR_SIZE:
            self.emit(f"    shl ax, {_SHIFT_FOR_SIZE[elem_size]}")
        elif elem_size > 1:
            self.emit_lines([f"    mov cx, {elem_size}", "    mul cx"])

        if base_label in _REGISTERS or base_label.startswith('['):
            eff_hdr = 2 if header_offset is None else header_offset
            if target_reg != base_label:
                self.emit(f"    mov {target_reg}, {base_label}")
            if eff_hdr:
                self.emit(f"    add {target_reg}, {eff_hdr}")
            self.emit(f"    add {target_reg}, ax")
        elif split_header:
            eff_hdr = 2 if header_offset is None else header_offset
            if idx_reg != 'ax':
                self.emit(f"    mov {idx_reg}, ax")
            self.emit(f"    mov {target_reg}, {base_label}")
            if eff_hdr:
                self.emit(f"    add {target_reg}, {eff_hdr}")
            self.emit(f"    add {target_reg}, {idx_reg}")
        else:
            if header_offset is None:
                base_expr = base_label if '+' in base_label else f"{base_label}+2"
            elif header_offset == 0:
                base_expr = base_label
            else:
                base_expr = f"{base_label}+{header_offset}"
            if target_reg == 'ax':
                self.emit(f"    add ax, {base_expr}")
            else:
                self.emit_lines([
                    f"    mov {target_reg}, {base_expr}",
                    f"    add {target_reg}, ax"
                ])

    def _emit_tagged_slot_copy(
        self,
        src_reg: str = 'si',
        dst_reg: str = 'di',
        elem_size: int = 64,
        preserve_cx: bool = False,
    ) -> None:
        """Copies a tagged slot of `elem_size` bytes (64 or 128) from `src_reg` to `dst_reg`."""
        if src_reg == 'di' and dst_reg == 'si':
            self.emit("    xchg si, di")
        else:
            if src_reg != 'si':
                self.emit(f"    mov si, {src_reg}")
            if dst_reg != 'di':
                self.emit(f"    mov di, {dst_reg}")
        if preserve_cx:
            self.emit("    push cx")
        self.emit_lines([
            f"    mov cx, {elem_size}",
            "    push es",
            "    push ds",
            "    pop es",
            "    rep movsb",
            "    pop es"
        ])
        if preserve_cx:
            self.emit("    pop cx")

    def _emit_tagged_slot_write(
        self,
        slot_addr_lines,
        value,
        copy_prefix: str = "copy_slot",
        elem_size: int = 64,
    ) -> None:
        """Writes `value` into a tagged slot at `di` (set by `slot_addr_lines`), storing the type tag
        at `[di + elem_size - 6]` and raw value at `[di + elem_size - 4]`. Supports 64 and 128 byte slots.
        """
        tag_off = elem_size - 6
        val_off = elem_size - 4
        self.emit_lines(slot_addr_lines)
        v_type = self.expr_gen._get_expr_type(value)
        if isinstance(value, (bool, BooleanLiteral)) or v_type == 'bool':
            if isinstance(value, (bool, BooleanLiteral)):
                b_val = value.value if isinstance(value, BooleanLiteral) else bool(value)
                s_lbl = self.data_gen.add_string("True" if b_val else "False")
                self.emit_lines([
                    f"    mov byte [di+{tag_off}], 2",
                    f"    mov word [di+{val_off}], {1 if b_val else 0}",
                    f"    mov si, {s_lbl}"
                ])
                self.emit_strcpy(prefix=copy_prefix)
            else:
                lbl_id = self.parent.get_new_label_id()
                t_lbl = self.data_gen.add_string("True")
                f_lbl = self.data_gen.add_string("False")
                self.emit("    push di")
                self.expr_gen._generate_value_to_reg(value, 'ax')
                self.emit_lines([
                    "    pop di",
                    f"    mov byte [di+{tag_off}], 2",
                    f"    mov [di+{val_off}], ax",
                    "    cmp ax, 0",
                    f"    je .bool_slot_f_{lbl_id}",
                    f"    mov si, {t_lbl}",
                    f"    jmp .bool_slot_cp_{lbl_id}",
                    f".bool_slot_f_{lbl_id}:",
                    f"    mov si, {f_lbl}",
                    f".bool_slot_cp_{lbl_id}:"
                ])
                self.emit_strcpy(prefix=copy_prefix)
        elif isinstance(value, FloatLiteral) or v_type == 'float':
            if isinstance(value, FloatLiteral):
                s_lbl = self.data_gen.add_string(str(value.to_float()))
                low_w = value.value & 0xFFFF
                high_w = (value.value >> 16) & 0xFFFF
                self.emit_lines([
                    f"    mov byte [di+{tag_off}], 3",
                    f"    mov word [di+{val_off}], {low_w}",
                    f"    mov word [di+{val_off+2}], {high_w}",
                    f"    mov si, {s_lbl}"
                ])
                self.emit_strcpy(prefix=copy_prefix)
            else:
                self.emit("    push di")
                self.expr_gen._load_float_operand(value, 'dx:ax')
                self.emit_lines(["    push dx", "    push ax"])
                self.used_functions.add('float_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines([
                    "    call float_to_string",
                    "    pop ax",
                    "    pop dx",
                    "    pop di",
                    f"    mov byte [di+{tag_off}], 3",
                    f"    mov [di+{val_off}], ax",
                    f"    mov [di+{val_off+2}], dx"
                ])
                self.emit_strcpy(prefix=copy_prefix)
        elif (isinstance(value, int) and not isinstance(value, bool)) or v_type in ('number', 'int'):
            if isinstance(value, int) and not isinstance(value, bool):
                s_lbl = self.data_gen.add_string(str(value))
                self.emit_lines([
                    f"    mov byte [di+{tag_off}], 1",
                    f"    mov word [di+{val_off}], {value & 0xFFFF}",
                    f"    mov si, {s_lbl}"
                ])
                self.emit_strcpy(prefix=copy_prefix)
            else:
                self.emit("    push di")
                self.expr_gen._generate_value_to_reg(value, 'ax')
                self.emit("    push ax")
                self.used_functions.add('int_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines([
                    "    mov di, str_buffer_temp",
                    "    call int_to_string",
                    "    pop ax",
                    "    pop di",
                    f"    mov byte [di+{tag_off}], 1",
                    f"    mov [di+{val_off}], ax",
                    "    mov si, str_buffer_temp"
                ])
                self.emit_strcpy(prefix=copy_prefix)
        else:
            self.emit("    push di")
            self.expr_gen._load_string_arg(value, 'si')
            self.emit_lines([
                "    pop di",
                f"    mov byte [di+{tag_off}], 0"
            ])
            self.emit_strcpy(prefix=copy_prefix)

    def _emit_slot_swap(self, elem_size: int, uid: int) -> None:
        """Swaps two elements pointed to by `si` and `di` of size `elem_size`."""
        if elem_size in (64, 128):
            swp_b = self.data_gen.get_variable(f"__slot_swp_{uid}", 'string', elem_size)
            swp_lbl = f"var_{swp_b['id']}"
            self.emit_lines(["    push si", "    push di"])
            self._emit_tagged_slot_copy('si', swp_lbl, elem_size=elem_size)
            self.emit_lines(["    pop si", "    pop di", "    push si"])
            self._emit_tagged_slot_copy('si', 'di', elem_size=elem_size)
            self.emit("    pop di")
            self._emit_tagged_slot_copy(swp_lbl, 'di', elem_size=elem_size)
        elif elem_size == 4:
            self.emit_lines([
                "    mov ax, [si]",
                "    mov cx, [di]",
                "    mov [si], cx",
                "    mov [di], ax",
                "    mov ax, [si+2]",
                "    mov cx, [di+2]",
                "    mov [si+2], cx",
                "    mov [di+2], ax"
            ])
        else:
            self.emit_lines([
                "    mov ax, [si]",
                "    mov cx, [di]",
                "    mov [si], cx",
                "    mov [di], ax"
            ])

    def _emit_shift_slot_left_at_bx(self, base_expr: str, elem_size: int) -> None:
        """Copies slot `bx + 1` into slot `bx` within `base_expr`."""
        self._emit_slot_offset(base_expr, 'bx', elem_size, 'di', header_offset=0)
        if elem_size in (64, 128):
            self.emit_lines(["    mov si, di", f"    add si, {elem_size}"])
            self._emit_tagged_slot_copy('si', 'di', elem_size=elem_size, preserve_cx=True)
        elif elem_size == 4:
            self.emit_lines([
                "    mov ax, [di+4]",
                "    mov dx, [di+6]",
                "    mov [di], ax",
                "    mov [di+2], dx"
            ])
        else:
            self.emit_lines([
                "    mov ax, [di+2]",
                "    mov [di], ax"
            ])

    def _emit_copy_slot_to_temp_var(self, base_expr: str, idx_reg: str, elem_type: str, elem_size: int, var_name: str) -> dict:
        """Loads element at `base_expr + idx_reg * elem_size` into a temporary variable and returns its info."""
        if elem_size in (64, 128):
            v_info = self.data_gen.get_variable(var_name, 'string', elem_size)
            self.emit(f"    push {idx_reg}")
            self._emit_slot_offset(base_expr, idx_reg, elem_size, 'si', header_offset=0)
            self._emit_tagged_slot_copy('si', f"var_{v_info['id']}", elem_size=elem_size)
            self.emit(f"    pop {idx_reg}")
        elif elem_size == 4:
            v_info = self.data_gen.get_variable(var_name, 'float', 4)
            self._emit_slot_offset(base_expr, idx_reg, 4, 'si', header_offset=0)
            self.emit_lines([
                "    mov ax, [si]",
                "    mov dx, [si+2]",
                f"    mov [var_{v_info['id']}], ax",
                f"    mov [var_{v_info['id']}+2], dx"
            ])
        else:
            v_info = self.data_gen.get_variable(var_name, elem_type if elem_type in ('number', 'bool') else 'number', 2)
            self._emit_slot_offset(base_expr, idx_reg, 2, 'si', header_offset=0)
            self.emit_lines([
                "    mov ax, [si]",
                f"    mov [var_{v_info['id']}], ax"
            ])
        return v_info

    def _emit_prepare_str_search_key(self, item_node, uid: int, handle_bool: bool = True) -> None:
        """Loads a string pointer into `dx` for comparing against 64/128-byte slots."""
        item_t = self.expr_gen._get_expr_type(item_node)
        if item_t in ('int', 'number') or (isinstance(item_node, int) and not isinstance(item_node, bool)):
            self.expr_gen._generate_value_to_reg(item_node, 'ax')
            self.used_functions.add('int_to_string')
            self.data_gen.require_str_buffer()
            self.emit_lines([
                "    mov di, str_buffer_temp",
                "    call int_to_string",
                "    mov dx, str_buffer_temp"
            ])
        elif handle_bool and (item_t == 'bool' or isinstance(item_node, (bool, BooleanLiteral))):
            b_lbl_t = self.data_gen.add_string("True")
            b_lbl_f = self.data_gen.add_string("False")
            self.expr_gen._generate_value_to_reg(item_node, 'ax')
            self.emit_lines([
                "    cmp ax, 0",
                f"    je .fnd_bf_{uid}",
                f"    mov dx, {b_lbl_t}",
                f"    jmp .fnd_bd_{uid}",
                f".fnd_bf_{uid}:",
                f"    mov dx, {b_lbl_f}",
                f".fnd_bd_{uid}:"
            ])
        else:
            self.expr_gen._load_string_arg(item_node, 'dx')
        self.used_functions.add('strcmp_lex')

    # ------------------------------------------------------------------
    # Indexed Access & Assignment
    # ------------------------------------------------------------------

    def generate_array_access(self, access: ArrayAccess, target_reg: str = 'ax'):
        """Generates indexed element lookup for arrays, tuples, dicts, ranges, and strings."""
        arr_target = access.array.name if isinstance(access.array, Variable) else access.array
        if isinstance(arr_target, str) and arr_target in self.parent.variables:
            arr_info = self.data_gen.get_variable(arr_target)
            if arr_info.get('type') == 'range':
                return self.generate_range_access(arr_info, access.index, target_reg)
            if arr_info.get('type') == 'dict':
                return self._generate_dict_access(arr_info, access.index, target_reg, resolved_val_type=self.expr_gen._get_expr_type(access))
            if arr_info.get('type') in ('array', 'tuple'):
                elem_size = arr_info.get('element_size', 64)
                elem_type = self.expr_gen._get_expr_type(access)
                base_label = arr_info['label']
                self.expr_gen._generate_value_to_reg(access.index, 'bx')
                self._emit_normalize_and_check_index(
                    base_label,
                    idx_reg='bx',
                    raise_oob=bool(getattr(self.parent, 'has_exceptions', False)),
                    err_msg="list index out of range",
                )
                self._emit_slot_offset(base_label, idx_reg='bx', elem_size=elem_size, target_reg='si')
                val_off = elem_size - 4
                if elem_type in ('number', 'int', 'bool'):
                    if elem_size == 1:
                        self.emit_lines(["    mov al, [si]", "    xor ah, ah"])
                    elif elem_size in (64, 128):
                        self.emit(f"    mov ax, [si+{val_off}]")
                    else:
                        self.emit("    mov ax, [si]")
                elif elem_type in ('array', 'tuple') and elem_size == 2:
                    self.emit("    mov ax, [si]")
                    if target_reg == 'si':
                        self.emit("    mov si, ax")
                elif elem_type == 'float':
                    off = val_off if elem_size in (64, 128) else 0
                    if target_reg == 'dx:ax':
                        self.emit_lines([f"    mov ax, [si+{off}]", f"    mov dx, [si+{off+2}]"])
                    else:
                        self.emit(f"    mov ax, [si+{off+2}]")
                else:
                    self.emit("    mov ax, si")
                if target_reg not in ('ax', 'si', 'dx:ax', 'none'):
                    self.emit(f"    mov {target_reg}, ax")
                return
        return self.expr_gen.generate_array_access(access, target_reg)

    def _generate_dict_access(self, dict_info: dict, index_val, target_reg: str = 'ax', base_ptr_reg: str = None, resolved_val_type: str = None):
        if base_ptr_reg is not None:
            return self.expr_gen._generate_dict_access(dict_info, index_val, target_reg, base_ptr_reg=base_ptr_reg, resolved_val_type=resolved_val_type)
        uid = self.parent.get_new_label_id()
        label = dict_info['label']
        value_type = resolved_val_type or dict_info.get('value_type', 'number')
        value_size = dict_info.get('value_size', 2)
        val_offset = dict_info.get('val_offset', 4 + dict_info.get('capacity', 16) * dict_info.get('key_size', 64))

        self._emit_dict_find_key(dict_info, index_val, uid)
        self.emit_lines([
            "    cmp bx, 0",
            f"    jl .dacc_nf_{uid}"
        ])
        self._emit_slot_offset(f"{label}+{val_offset}", idx_reg='bx', elem_size=value_size, target_reg='si', header_offset=0)
        val_off = value_size - 4
        if value_type == 'float' and value_size == 4:
            if target_reg == 'dx:ax':
                self.emit_lines(["    mov ax, [si]", "    mov dx, [si+2]"])
            else:
                self.emit("    mov ax, [si+2]")
        elif value_size in (64, 128):
            if value_type in ('number', 'int', 'bool'):
                self.emit(f"    mov ax, [si+{val_off}]")
            elif value_type == 'float':
                if target_reg == 'dx:ax':
                    self.emit_lines([f"    mov ax, [si+{val_off}]", f"    mov dx, [si+{val_off+2}]"])
                else:
                    self.emit(f"    mov ax, [si+{val_off+2}]")
            else:
                self.emit("    mov ax, si")
        elif value_size == 1:
            self.emit_lines(["    mov al, [si]", "    xor ah, ah"])
        else:
            self.emit("    mov ax, [si]")
        self.emit(f"    jmp .dacc_end_{uid}")
        self.emit(f".dacc_nf_{uid}:")
        if getattr(self.parent, 'has_exceptions', False):
            self.parent._emit_runtime_raise(9, "KeyError")
        else:
            self.emit_lines(["    xor ax, ax", "    xor dx, dx"])
        self.emit(f".dacc_end_{uid}:")
        if target_reg not in ('ax', 'dx:ax', 'none'):
            self.emit(f"    mov {target_reg}, ax")

    def generate_array_assignment(self, stmt: ArrayAssignment):
        if isinstance(stmt.target, SliceExpr):
            self._generate_slice_assignment(stmt.target, stmt.value)
            return

        if isinstance(stmt.target.array, ArrayAccess) or (isinstance(stmt.target.array, str) and '[' in stmt.target.array):
            self._generate_nested_item_assignment(stmt.target, stmt.value)
            return

        arr_name = stmt.target.array.name if isinstance(stmt.target.array, Variable) else stmt.target.array
        arr_info = self.data_gen.get_variable(arr_name)

        if arr_info.get('type') == 'tuple' or arr_name in self.parent.tuples:
            self.parent._emit_runtime_raise(11, "TypeError: 'tuple' object does not support item assignment")
            return
        if arr_info.get('type') in ('set', 'frozenset', 'range'):
            t_name = arr_info.get('type')
            self.parent._emit_runtime_raise(11, f"TypeError: '{t_name}' object does not support item assignment")
            return
        if arr_info.get('type') in ('string', 'str_ptr'):
            self.parent._emit_runtime_raise(11, "TypeError: 'str' object does not support item assignment")
            return
        if arr_info.get('type') == 'dict':
            self._generate_dict_assignment(arr_info, stmt.target.index, stmt.value, dict_var_name=arr_name)
            return
        if arr_info.get('type') not in ('array', 'string'):
            raw_t = arr_info.get('type', 'object')
            py_t = {'number': 'int', 'int': 'int', 'float': 'float', 'bool': 'bool'}.get(raw_t, raw_t)
            raise TypeError(f"'{py_t}' object does not support item assignment")

        elem_size = arr_info.get('element_size', 64)
        elem_type = arr_info.get('element_type', 'string')
        value = stmt.value
        base_label = arr_info['label']
        check_oob = bool(getattr(self.parent, 'has_exceptions', False))

        elem_types_list = arr_info.get('element_types')
        if isinstance(stmt.target.index, int) and not isinstance(stmt.target.index, bool) and elem_types_list is not None:
            idx = stmt.target.index if stmt.target.index >= 0 else len(elem_types_list) + stmt.target.index
            if 0 <= idx < len(elem_types_list):
                elem_types_list[idx] = self.expr_gen._get_expr_type(value)

        if elem_type == 'array' and isinstance(value, (ArrayLiteral, TupleLiteral)):
            uid = self.parent.get_new_label_id()
            inner_name = f"_inner_asgn_{uid}"
            if isinstance(value, TupleLiteral):
                self.generate_tuple_literal_assignment(inner_name, value)
            else:
                self.generate_array_literal_assignment(inner_name, value)
            inner_info = self.data_gen.get_variable(inner_name)
            self.expr_gen._generate_value_to_reg(stmt.target.index, 'bx')
            self._emit_normalize_and_check_index(base_label, 'bx', raise_oob=False)
            self._emit_slot_offset(base_label, 'bx', 2, 'si')
            self.emit(f"    mov word [si], {inner_info['label']}")
            return

        if elem_type == 'float':
            self.expr_gen._load_float_operand(value, 'dx:ax')
            self.emit_lines(["    push dx", "    push ax"])
            self.expr_gen._generate_value_to_reg(stmt.target.index, 'bx')
            if arr_info.get('type') == 'array':
                self._emit_normalize_and_check_index(base_label, 'bx', raise_oob=check_oob, err_msg="list assignment index out of range")
            self._emit_slot_offset(base_label, 'bx', 4, 'si')
            self.emit_lines([
                "    pop ax",
                "    pop dx",
                "    mov [si], ax",
                "    mov [si+2], dx"
            ])
        elif elem_type in ('number', 'int', 'bool', 'array', 'tuple', 'dict'):
            self.expr_gen._generate_value_to_reg(value, 'ax')
            self.emit("    push ax")
            self.expr_gen._generate_value_to_reg(stmt.target.index, 'bx')
            if arr_info.get('type') == 'array':
                self._emit_normalize_and_check_index(base_label, 'bx', raise_oob=check_oob, err_msg="list assignment index out of range")
            self._emit_slot_offset(base_label, 'bx', elem_size, 'si')
            self.emit("    pop ax")
            self.emit("    mov [si], al" if elem_size == 1 else "    mov [si], ax")
        else:
            self.expr_gen._generate_value_to_reg(stmt.target.index, 'bx')
            if arr_info.get('type') == 'array':
                self._emit_normalize_and_check_index(base_label, 'bx', raise_oob=check_oob, err_msg="list assignment index out of range")
            self._emit_slot_offset(base_label, 'bx', elem_size, 'di', split_header=True)
            self._emit_tagged_slot_write([], value, copy_prefix="copy_to_array", elem_size=elem_size)
            self.emit("")

    def _generate_dynamic_2d_array_assignment(self, outer_access: ArrayAccess, inner_idx, value, inner_template: dict):
        outer_info = self._resolve_collection_var_info(outer_access.array)
        if not outer_info:
            return
        uid = self.parent.get_new_label_id()
        self.expr_gen._generate_value_to_reg(outer_access.index, 'bx')
        self._emit_normalize_and_check_index(outer_info['label'], 'bx', raise_oob=False)
        self._emit_slot_offset(outer_info['label'], 'bx', 2, 'si')
        self.emit_lines(["    mov si, [si]", "    push si"])
        self.expr_gen._generate_value_to_reg(inner_idx, 'bx')
        self.emit("    pop si")
        self._emit_normalize_and_check_index("[si]", 'bx', raise_oob=False)
        in_size = inner_template.get('element_size', 2)
        in_type = inner_template.get('element_type', 'number')
        self._emit_slot_offset('si', 'bx', in_size, 'si')
        self.emit("    push si")
        if in_type == 'string' or in_size in (64, 128):
            self._emit_tagged_slot_write(["    pop di"], value, copy_prefix=f"dyn2d_str_{uid}", elem_size=in_size if in_size in (64, 128) else 64)
        elif in_type == 'float':
            self.expr_gen._load_float_operand(value, 'dx:ax')
            self.emit_lines(["    pop si", "    mov [si], ax", "    mov [si+2], dx"])
        else:
            self.expr_gen._generate_value_to_reg(value, 'ax')
            self.emit_lines(["    pop si", "    mov [si], ax"])

    # ------------------------------------------------------------------
    # Dictionary Assignment & Lookup
    # ------------------------------------------------------------------

    def _generate_dict_assignment(self, dict_info, key_val, value, dict_var_name: str = None):
        dict_id = getattr(self.parent, 'dict_counter', 0)
        self.parent.dict_counter = dict_id + 1

        if dict_info.get('is_empty_init'):
            k_t = self.expr_gen._get_expr_type(key_val)
            v_t = self.expr_gen._get_expr_type(value)
            dict_info['key_type'] = 'number' if (k_t in ('int', 'number') and not isinstance(key_val, (bool, BooleanLiteral))) else 'string'
            dict_info['key_size'] = 2 if dict_info['key_type'] == 'number' else 64
            if isinstance(value, DictLiteral) or v_t == 'dict':
                dict_info['value_type'], dict_info['value_size'] = 'dict', 2
            elif v_t in ('string', 'str_ptr', 'char'):
                dict_info['value_type'], dict_info['value_size'] = 'string', (128 if isinstance(value, str) and len(value) >= 58 else 64)
            elif v_t == 'float':
                dict_info['value_type'], dict_info['value_size'] = 'float', 4
            elif v_t == 'bool':
                dict_info['value_type'], dict_info['value_size'] = 'bool', 2
            else:
                dict_info['value_type'], dict_info['value_size'] = 'number', 2
            dict_info['val_offset'] = 4 + dict_info.get('capacity', 16) * dict_info['key_size']
            dict_info['is_empty_init'] = False
            if dict_var_name:
                self.parent.current_var_types[dict_var_name] = f"dict:{dict_info['value_type']}"

        label = dict_info['label']
        key_type = dict_info.get('key_type', 'string')
        key_size = dict_info.get('key_size', 64)
        value_type = dict_info.get('value_type', 'number')
        value_size = dict_info.get('value_size', 2)
        capacity = dict_info.get('capacity', 16)
        val_offset = dict_info.get('val_offset', 4 + capacity * key_size)

        if isinstance(key_val, (str, int)):
            v_t = self.expr_gen._get_expr_type(value)
            dict_info.setdefault('val_types_map', {})[key_val] = v_t
            if dict_var_name:
                self.parent.dict_key_types.setdefault(dict_var_name, {})[key_val] = v_t

        if value_type == 'dict' and isinstance(value, DictLiteral):
            uid = self.parent.get_new_label_id()
            inner_name = f"_inner_dict_{uid}"
            self.generate_dict_literal_assignment(inner_name, value)
            inner_info = self.data_gen.get_variable(inner_name)
            if isinstance(key_val, (str, int)):
                dict_info.setdefault('nested_dicts', {})[key_val] = inner_name
                if dict_var_name:
                    self.parent.nested_dicts.setdefault(dict_var_name, {})[key_val] = inner_name
            value = inner_info

        self._emit_dict_find_key(dict_info, key_val, self.parent.get_new_label_id())
        self.emit_lines([
            "    cmp bx, 0",
            f"    jge .dict_write_val_{dict_id}",
            f"    mov bx, [{label}]",
            f"    cmp bx, {capacity}",
            f"    jge .dict_assign_end_{dict_id}",
            f"    inc word [{label}]"
        ])

        if key_type == 'number':
            self._emit_slot_offset(f"{label}+4", 'bx', 2, 'di', header_offset=0)
            self.emit("    mov [di], dx")
        else:
            k_tag = self._get_dict_key_tag(key_val)
            tag_off = key_size - 6
            self.emit("    push dx")
            self._emit_slot_offset(f"{label}+4", 'bx', key_size, 'di', header_offset=0)
            self.emit_lines([
                f"    mov byte [di+{tag_off}], {k_tag}",
                "    pop si"
            ])
            self.emit_strcpy(prefix=".copy_key")

        self.emit_lines([
            f".dict_write_val_{dict_id}:",
            "    push bx"
        ])

        val_base = f"{label}+{val_offset}"
        if value_type == 'dict' and isinstance(value, dict) and 'label' in value:
            self.emit("    pop bx")
            self._emit_slot_offset(val_base, 'bx', 2, 'si', header_offset=0)
            self.emit(f"    mov word [si], {value['label']}")
        elif value_type == 'float':
            self.expr_gen._load_float_operand(value, 'dx:ax')
            self.emit_lines(["    pop bx", "    push dx", "    push ax"])
            self._emit_slot_offset(val_base, 'bx', 4, 'si', header_offset=0)
            self.emit_lines(["    pop ax", "    pop dx", "    mov [si], ax", "    mov [si+2], dx"])
        elif value_type in ('number', 'int', 'bool', 'dict', 'array', 'tuple'):
            if isinstance(value, int) and not isinstance(value, bool):
                self.emit(f"    mov ax, {value}")
            else:
                self.expr_gen._generate_value_to_reg(value, 'ax')
            self.emit_lines(["    pop bx", "    push ax"])
            self._emit_slot_offset(val_base, 'bx', 2, 'si', header_offset=0)
            self.emit_lines(["    pop ax", "    mov [si], ax"])
        else:
            self.emit("    pop bx")
            self._emit_slot_offset(val_base, 'bx', value_size, 'di', header_offset=0)
            self._emit_tagged_slot_write([], value, copy_prefix=".copy_val", elem_size=value_size)

        self.emit_lines([f".dict_assign_end_{dict_id}:", ""])

    # ------------------------------------------------------------------
    # Sequence & Dict Copy / Concat / Repeat / Slice
    # ------------------------------------------------------------------

    def _emit_bulk_copy_to_new_array(
        self,
        res_name: str,
        src_label: str,
        src_offset: int,
        elem_type: str,
        elem_size: int,
        cap: int,
    ) -> dict:
        uid = self.parent.get_new_label_id()
        self.parent.current_var_types[res_name] = 'array'
        dst_info = self.data_gen.add_array(res_name, cap, elem_type, elem_size)
        r_lbl = dst_info['label']
        self.emit_lines([
            f"    mov cx, [{src_label}]",
            f"    mov [{r_lbl}], cx",
            "    or cx, cx",
            f"    jz .bcp_dn_{uid}",
            "    mov ax, cx",
            f"    mov bx, {elem_size}",
            "    mul bx",
            "    mov cx, ax",
            f"    mov si, {src_label}+{src_offset}",
            f"    mov di, {r_lbl}+2",
            "    push es",
            "    push ds",
            "    pop es",
            "    rep movsb",
            "    pop es",
            f".bcp_dn_{uid}:"
        ])
        return dst_info

    def _emit_append_raw_element_from_si(self, dst_info: dict, src_elem_type: str, src_elem_size: int):
        """Appends an element pointed to by `si` (of `src_elem_type`/`src_elem_size`) to `dst_info`."""
        uid = self.parent.get_new_label_id()
        dst_lbl = dst_info['label']
        dst_size = dst_info.get('element_size', 2)

        if dst_size in (64, 128):
            tag_off = dst_size - 6
            val_off = dst_size - 4
            self.emit_lines([
                "    push cx",
                "    push si",
                f"    mov bx, [{dst_lbl}]",
                f"    inc word [{dst_lbl}]"
            ])
            self._emit_slot_offset(dst_lbl, 'bx', dst_size, 'di')
            if src_elem_size in (64, 128):
                self._emit_tagged_slot_copy('si', 'di', elem_size=min(src_elem_size, dst_size))
            elif src_elem_type == 'float':
                self.used_functions.add('float_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines([
                    "    mov ax, [si]",
                    "    mov dx, [si+2]",
                    f"    mov byte [di+{tag_off}], 3",
                    f"    mov [di+{val_off}], ax",
                    f"    mov [di+{val_off+2}], dx",
                    "    push di",
                    "    call float_to_string",
                    "    pop di"
                ])
                self.emit_strcpy(prefix=f"app_flt_{uid}")
            elif src_elem_type == 'bool':
                t_lbl = self.data_gen.add_string("True")
                f_lbl = self.data_gen.add_string("False")
                self.emit_lines([
                    "    mov ax, [si]",
                    f"    mov byte [di+{tag_off}], 2",
                    f"    mov [di+{val_off}], ax",
                    "    cmp ax, 0",
                    f"    je .app_b_f_{uid}",
                    f"    mov si, {t_lbl}",
                    f"    jmp .app_b_cp_{uid}",
                    f".app_b_f_{uid}:",
                    f"    mov si, {f_lbl}",
                    f".app_b_cp_{uid}:"
                ])
                self.emit_strcpy(prefix=f"app_bl_{uid}")
            else:
                self.used_functions.add('int_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines([
                    "    mov ax, [si]",
                    f"    mov byte [di+{tag_off}], 1",
                    f"    mov [di+{val_off}], ax",
                    "    push di",
                    "    mov di, str_buffer_temp",
                    "    call int_to_string",
                    "    pop di",
                    "    mov si, str_buffer_temp"
                ])
                self.emit_strcpy(prefix=f"app_int_{uid}")
            self.emit_lines(["    pop si", "    pop cx"])
        elif dst_size == 4:
            self.emit_lines([f"    mov bx, [{dst_lbl}]", f"    inc word [{dst_lbl}]"])
            self._emit_slot_offset(dst_lbl, 'bx', 4, 'di')
            self.emit_lines([
                "    mov ax, [si]",
                "    mov dx, [si+2]",
                "    mov [di], ax",
                "    mov [di+2], dx"
            ])
        else:
            self.emit_lines([f"    mov bx, [{dst_lbl}]", f"    inc word [{dst_lbl}]"])
            self._emit_slot_offset(dst_lbl, 'bx', 2, 'di')
            self.emit_lines(["    mov ax, [si]", "    mov [di], ax"])

    def _emit_clamp_slice_bound(self, bound_node, is_start: bool, v_len: dict, v_stp: dict, v_out: dict, uid: int):
        tag = 'st' if is_start else 'ed'
        if bound_node is None:
            if is_start:
                self.emit_lines([
                    f"    cmp word [var_{v_stp['id']}], 0",
                    f"    jl .sl_def_st_neg_{uid}",
                    f"    mov word [var_{v_out['id']}], 0",
                    f"    jmp .sl_st_done_{uid}",
                    f".sl_def_st_neg_{uid}:",
                    f"    mov ax, [var_{v_len['id']}]",
                    "    dec ax",
                    f"    mov [var_{v_out['id']}], ax",
                    f".sl_st_done_{uid}:"
                ])
            else:
                self.emit_lines([
                    f"    cmp word [var_{v_stp['id']}], 0",
                    f"    jl .sl_def_ed_neg_{uid}",
                    f"    mov ax, [var_{v_len['id']}]",
                    f"    mov [var_{v_out['id']}], ax",
                    f"    jmp .sl_ed_done_{uid}",
                    f".sl_def_ed_neg_{uid}:",
                    f"    mov word [var_{v_out['id']}], -1",
                    f".sl_ed_done_{uid}:"
                ])
            return

        self.expr_gen._generate_value_to_reg(bound_node, 'ax')
        self.emit_lines([
            "    cmp ax, 0",
            f"    jge .sl_{tag}_pos_{uid}",
            f"    add ax, [var_{v_len['id']}]",
            f".sl_{tag}_pos_{uid}:",
            f"    cmp word [var_{v_stp['id']}], 0",
            f"    jl .sl_{tag}_clamp_neg_{uid}",
            "    cmp ax, 0",
            f"    jge .sl_{tag}_c1_{uid}",
            "    xor ax, ax",
            f".sl_{tag}_c1_{uid}:",
            f"    cmp ax, [var_{v_len['id']}]",
            f"    jle .sl_{tag}_save_{uid}",
            f"    mov ax, [var_{v_len['id']}]",
            f"    jmp .sl_{tag}_save_{uid}",
            f".sl_{tag}_clamp_neg_{uid}:",
            "    cmp ax, -1",
            f"    jge .sl_{tag}_c2_{uid}",
            "    mov ax, -1",
            f".sl_{tag}_c2_{uid}:",
            f"    cmp ax, [var_{v_len['id']}]",
            f"    jl .sl_{tag}_save_{uid}",
            f"    mov ax, [var_{v_len['id']}]",
            "    dec ax",
            f".sl_{tag}_save_{uid}:",
            f"    mov [var_{v_out['id']}], ax"
        ])

    def _emit_slice_bounds_calc(self, slice_expr: SliceExpr, v_len: dict, v_cur: dict, v_end: dict, v_stp: dict, uid: int):
        if slice_expr.step is None:
            self.emit(f"    mov word [var_{v_stp['id']}], 1")
        else:
            self.expr_gen._generate_value_to_reg(slice_expr.step, 'ax')
            self.emit_lines([
                f"    mov [var_{v_stp['id']}], ax",
                "    cmp ax, 0",
                f"    jne .sl_stp_nz_{uid}"
            ])
            self.parent._emit_runtime_raise(10, "ValueError: slice step cannot be zero")
            self.emit(f".sl_stp_nz_{uid}:")
        self._emit_clamp_slice_bound(slice_expr.start, True, v_len, v_stp, v_cur, uid)
        self._emit_clamp_slice_bound(slice_expr.stop, False, v_len, v_stp, v_end, uid)

    def generate_slice(self, slice_expr: SliceExpr, dest_var_name: str = None, target_reg: str = 'ax'):
        obj = slice_expr.object
        src_info = self._resolve_collection_var_info(obj)
        if src_info is None:
            obj_type = self.expr_gen._get_expr_type(obj)
            if obj_type in ('string', 'str_ptr', 'char') or isinstance(obj, str):
                return self._generate_string_slice(slice_expr, dest_var_name=dest_var_name, target_reg=target_reg)
            src_info = self.expr_gen._materialize_temp_collection(obj)
        elif src_info.get('type') == 'range':
            src_info = self.materialize_iterable_to_sequence(obj, target_type='array')

        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_slice_res_{uid}"
        seq_t = src_info.get('type', 'array')
        if seq_t not in ('array', 'tuple'):
            seq_t = 'array'
        elem_type = src_info.get('element_type', 'number')
        elem_size = src_info.get('element_size', 2)
        cap = max(16, src_info.get('capacity', 16))

        self.parent.current_var_types[res_name] = seq_t
        dst_info = (
            self.data_gen.add_tuple(res_name, cap, elem_type, elem_size)
            if seq_t == 'tuple'
            else self.data_gen.add_array(res_name, cap, elem_type, elem_size)
        )

        s_ok = slice_expr.start is None or (isinstance(slice_expr.start, int) and not isinstance(slice_expr.start, bool))
        e_ok = slice_expr.stop is None or (isinstance(slice_expr.stop, int) and not isinstance(slice_expr.stop, bool))
        st_ok = slice_expr.step is None or (isinstance(slice_expr.step, int) and not isinstance(slice_expr.step, bool) and slice_expr.step != 0)
        if s_ok and e_ok and st_ok:
            sl_obj = slice(slice_expr.start, slice_expr.stop, slice_expr.step)
            if src_info.get('element_types') is not None:
                sl_types = src_info['element_types'][sl_obj]
                dst_info['element_types'] = sl_types
                self.parent.mixed_element_types[res_name] = sl_types
            if src_info.get('inner_var_names'):
                dst_info['inner_var_names'] = src_info['inner_var_names'][sl_obj]
                self.parent.nested_arrays[res_name] = dst_info['inner_var_names']
        if src_info.get('inner_template'):
            dst_info['inner_template'] = src_info['inner_template']

        work_info = dst_info
        if dst_info['label'] == src_info['label']:
            work_info = self.data_gen.add_array(f"_slice_tmp_{uid}", cap, elem_type, elem_size)

        v_len = self.data_gen.get_variable(f"__sl_len_{uid}", 'number', 2)
        v_cur = self.data_gen.get_variable(f"__sl_cur_{uid}", 'number', 2)
        v_end = self.data_gen.get_variable(f"__sl_end_{uid}", 'number', 2)
        v_stp = self.data_gen.get_variable(f"__sl_stp_{uid}", 'number', 2)

        self.emit_lines([
            f"    mov ax, [{src_info['label']}]",
            f"    mov [var_{v_len['id']}], ax",
            f"    mov word [{work_info['label']}], 0"
        ])
        self._emit_slice_bounds_calc(slice_expr, v_len, v_cur, v_end, v_stp, uid)

        self.emit_lines([
            f".sl_loop_{uid}:",
            f"    mov ax, [var_{v_stp['id']}]",
            "    cmp ax, 0",
            f"    jl .sl_chk_neg_{uid}",
            f"    mov bx, [var_{v_cur['id']}]",
            f"    cmp bx, [var_{v_end['id']}]",
            f"    jge .sl_done_{uid}",
            f"    jmp .sl_body_{uid}",
            f".sl_chk_neg_{uid}:",
            f"    mov bx, [var_{v_cur['id']}]",
            f"    cmp bx, [var_{v_end['id']}]",
            f"    jle .sl_done_{uid}",
            f".sl_body_{uid}:"
        ])
        self._emit_slot_offset(src_info['label'], 'bx', elem_size, 'si')
        self._emit_append_raw_element_from_si(work_info, elem_type, elem_size)
        self.emit_lines([
            f"    mov ax, [var_{v_stp['id']}]",
            f"    add [var_{v_cur['id']}], ax",
            f"    jmp .sl_loop_{uid}",
            f".sl_done_{uid}:"
        ])

        if work_info is not dst_info:
            self.emit_copy_sequence_var(res_name, work_info, target_type=seq_t)

        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {dst_info['label']}")
        return dst_info

    def generate_range_access(self, r_info: dict, index_node, target_reg: str = 'ax'):
        lbl = r_info['label']
        self._emit_range_len(r_info, 'cx')
        self.emit("    push cx")
        self.expr_gen._generate_value_to_reg(index_node, 'bx')
        self.emit("    pop cx")
        self._emit_normalize_and_check_index('cx', 'bx', raise_oob=True, err_msg="IndexError: range object index out of range")
        self.emit_lines([
            f"    mov ax, [{lbl}+4]",
            "    imul bx",
            f"    add ax, [{lbl}]"
        ])
        if target_reg != 'ax':
            self.emit(f"    mov {target_reg}, ax")

    # ------------------------------------------------------------------
    # List / Sequence Methods (append, insert, find, count, pop, reverse)
    # ------------------------------------------------------------------

    def _upgrade_empty_seq_info(self, seq_info: dict, item_node):
        if not seq_info.get('is_empty_init'):
            return
        item_t = self.expr_gen._get_expr_type(item_node)
        if isinstance(item_node, ArrayLiteral) or item_t == 'array':
            seq_info['element_type'], seq_info['element_size'] = 'array', 2
        elif isinstance(item_node, TupleLiteral) or item_t == 'tuple':
            seq_info['element_type'], seq_info['element_size'] = 'tuple', 2
        elif isinstance(item_node, DictLiteral) or item_t == 'dict':
            seq_info['element_type'], seq_info['element_size'] = 'dict', 2
        elif item_t in ('string', 'str_ptr', 'char'):
            w = 128 if isinstance(item_node, str) and len(item_node) >= 58 else 64
            seq_info['element_type'], seq_info['element_size'] = 'string', w
        elif item_t == 'float':
            seq_info['element_type'], seq_info['element_size'] = 'float', 4
        elif item_t == 'bool':
            seq_info['element_type'], seq_info['element_size'] = 'bool', 2
        else:
            seq_info['element_type'], seq_info['element_size'] = 'number', 2
        seq_info['is_empty_init'] = False

    def _emit_list_append(self, arr_info: dict, item_node):
        self._upgrade_empty_seq_info(arr_info, item_node)
        uid = self.parent.get_new_label_id()
        lbl = arr_info['label']
        elem_type = arr_info.get('element_type', 'number')
        elem_size = arr_info.get('element_size', 2)
        cap = arr_info.get('capacity', 64)

        item_t = self.expr_gen._get_expr_type(item_node)
        if arr_info.get('element_types') is not None:
            arr_info['element_types'].append(item_t)

        if elem_type in ('array', 'tuple', 'dict') and isinstance(item_node, (ArrayLiteral, TupleLiteral, DictLiteral)):
            in_name = f"_inner_app_{uid}"
            if isinstance(item_node, TupleLiteral):
                self.generate_tuple_literal_assignment(in_name, item_node)
            elif isinstance(item_node, DictLiteral):
                self.generate_dict_literal_assignment(in_name, item_node)
            else:
                self.generate_array_literal_assignment(in_name, item_node)
            in_info = self.data_gen.get_variable(in_name)
            arr_info.setdefault('inner_var_names', []).append(in_name)
            if 'inner_template' not in arr_info:
                arr_info['inner_template'] = in_info
            self.emit_lines([f"    mov bx, [{lbl}]", f"    inc word [{lbl}]"])
            self._emit_slot_offset(lbl, 'bx', 2, 'di')
            self.emit(f"    mov word [di], {in_info['label']}")
            return

        if elem_type in ('array', 'tuple', 'dict') and isinstance(item_node, Variable):
            in_info = self._resolve_collection_var_info(item_node)
            if in_info and in_info.get('type') in ('array', 'tuple', 'dict'):
                in_name = self.data_gen._resolve_collection_var_name(item_node.name)
                arr_info.setdefault('inner_var_names', []).append(in_name)
                if 'inner_template' not in arr_info:
                    arr_info['inner_template'] = in_info
                self.emit_lines([f"    mov bx, [{lbl}]", f"    inc word [{lbl}]"])
                self._emit_slot_offset(lbl, 'bx', 2, 'di')
                self.emit(f"    mov word [di], {in_info['label']}")
                return

        if elem_size in (64, 128):
            self.emit_lines([
                f"    mov bx, [{lbl}]",
                f"    cmp bx, {cap}",
                f"    jge .app_skip_{uid}",
                f"    inc word [{lbl}]"
            ])
            self._emit_slot_offset(lbl, 'bx', elem_size, 'di')
            self._emit_tagged_slot_write([], item_node, copy_prefix=f"app_str_{uid}", elem_size=elem_size)
            self.emit(f".app_skip_{uid}:")
        elif elem_type == 'float' or elem_size == 4:
            self.expr_gen._load_float_operand(item_node, 'dx:ax')
            self.emit_lines([
                f"    mov bx, [{lbl}]",
                f"    cmp bx, {cap}",
                f"    jge .app_skip_{uid}",
                f"    inc word [{lbl}]",
                "    push dx",
                "    push ax"
            ])
            self._emit_slot_offset(lbl, 'bx', 4, 'di')
            self.emit_lines([
                "    pop ax",
                "    pop dx",
                "    mov [di], ax",
                "    mov [di+2], dx",
                f".app_skip_{uid}:"
            ])
        else:
            self.expr_gen._generate_value_to_reg(item_node, 'ax')
            self.emit_lines([
                f"    mov bx, [{lbl}]",
                f"    cmp bx, {cap}",
                f"    jge .app_skip_{uid}",
                f"    inc word [{lbl}]",
                "    push ax"
            ])
            self._emit_slot_offset(lbl, 'bx', 2, 'di')
            self.emit_lines([
                "    pop ax",
                "    mov [di], ax",
                f".app_skip_{uid}:"
            ])

    def _emit_list_insert(self, arr_info: dict, index_node, item_node):
        uid = self.parent.get_new_label_id()
        lbl = arr_info['label']
        elem_type = arr_info.get('element_type', 'number')
        elem_size = arr_info.get('element_size', 2)
        arr_info['element_types'] = None

        v_idx = self.data_gen.get_variable(f"__ins_idx_{uid}", 'number', 2)
        self.expr_gen._generate_value_to_reg(index_node, 'bx')
        self._emit_normalize_and_check_index(lbl, 'bx', raise_oob=False, clamp=True, clamp_upper=True)
        self.emit_lines([
            f"    mov [var_{v_idx['id']}], bx",
            f"    mov cx, [{lbl}]",
            f".ins_shift_lp_{uid}:",
            f"    cmp cx, [var_{v_idx['id']}]",
            f"    jle .ins_shift_done_{uid}",
            "    mov ax, cx",
            "    dec ax"
        ])
        self._emit_slot_offset(lbl, 'ax', elem_size, 'si')
        if elem_size in (64, 128):
            self.emit_lines(["    mov di, si", f"    add di, {elem_size}"])
            self._emit_tagged_slot_copy('si', 'di', elem_size=elem_size, preserve_cx=True)
        elif elem_size == 4:
            self.emit_lines([
                "    mov ax, [si]",
                "    mov dx, [si+2]",
                "    mov [si+4], ax",
                "    mov [si+6], dx"
            ])
        else:
            self.emit_lines(["    mov ax, [si]", "    mov [si+2], ax"])
        self.emit_lines([
            "    dec cx",
            f"    jmp .ins_shift_lp_{uid}",
            f".ins_shift_done_{uid}:",
            f"    inc word [{lbl}]"
        ])

        if elem_size in (64, 128):
            self.emit(f"    mov bx, [var_{v_idx['id']}]")
            self._emit_slot_offset(lbl, 'bx', elem_size, 'di')
            self._emit_tagged_slot_write([], item_node, copy_prefix=f"ins_str_{uid}", elem_size=elem_size)
        elif elem_type == 'float' or elem_size == 4:
            self.expr_gen._load_float_operand(item_node, 'dx:ax')
            self.emit_lines(["    push dx", "    push ax", f"    mov bx, [var_{v_idx['id']}]"])
            self._emit_slot_offset(lbl, 'bx', 4, 'di')
            self.emit_lines(["    pop ax", "    pop dx", "    mov [di], ax", "    mov [di+2], dx"])
        else:
            self.expr_gen._generate_value_to_reg(item_node, 'ax')
            self.emit_lines(["    push ax", f"    mov bx, [var_{v_idx['id']}]"])
            self._emit_slot_offset(lbl, 'bx', 2, 'di')
            self.emit_lines(["    pop ax", "    mov [di], ax"])

    def _emit_find_element_in_seq(self, seq_info: dict, item_node, start_node=None, end_node=None):
        """Searches `seq_info` for `item_node` in `[start, end)`. Sets `bx = found index` or `-1`."""
        uid = self.parent.get_new_label_id()
        lbl = seq_info['label']
        elem_size = seq_info.get('element_size', 2)
        v_end = self.data_gen.get_variable(f"__fnd_end_{uid}", 'number', 2)

        if end_node is None:
            self.emit_lines([f"    mov ax, [{lbl}]", f"    mov [var_{v_end['id']}], ax"])
        else:
            self.expr_gen._generate_value_to_reg(end_node, 'ax')
            self._emit_normalize_and_check_index(lbl, 'ax', raise_oob=False, clamp=True, clamp_upper=True)
            self.emit(f"    mov [var_{v_end['id']}], ax")

        if start_node is None:
            self.emit("    xor bx, bx")
        else:
            self.expr_gen._generate_value_to_reg(start_node, 'bx')
            self._emit_normalize_and_check_index(lbl, 'bx', raise_oob=False, clamp=True, clamp_upper=False)

        self.emit("    push bx")
        if elem_size in (64, 128):
            self._emit_prepare_str_search_key(item_node, uid, handle_bool=True)
            self.emit_lines([
                "    pop bx",
                f".fnd_lp_{uid}:",
                f"    cmp bx, [var_{v_end['id']}]",
                f"    jge .fnd_nf_{uid}"
            ])
            self._emit_slot_offset(lbl, 'bx', elem_size, 'si')
            self.emit_lines([
                "    mov di, dx",
                "    call strcmp_lex",
                f"    je .fnd_ok_{uid}",
                "    inc bx",
                f"    jmp .fnd_lp_{uid}"
            ])
        elif elem_size == 4:
            self.expr_gen._load_float_operand(item_node, 'dx:ax')
            v_fl = self.data_gen.get_variable(f"__fnd_fl_{uid}", 'float', 4)
            self.emit_lines([
                f"    mov [var_{v_fl['id']}], ax",
                f"    mov [var_{v_fl['id']}+2], dx",
                "    pop bx",
                f".fnd_lp_{uid}:",
                f"    cmp bx, [var_{v_end['id']}]",
                f"    jge .fnd_nf_{uid}"
            ])
            self._emit_slot_offset(lbl, 'bx', 4, 'di')
            self.emit_lines([
                "    mov ax, [di]",
                f"    cmp ax, [var_{v_fl['id']}]",
                f"    jne .fnd_nx_{uid}",
                "    mov dx, [di+2]",
                f"    cmp dx, [var_{v_fl['id']}+2]",
                f"    je .fnd_ok_{uid}",
                f".fnd_nx_{uid}:",
                "    inc bx",
                f"    jmp .fnd_lp_{uid}"
            ])
        else:
            self.expr_gen._generate_value_to_reg(item_node, 'dx')
            self.emit_lines([
                "    pop bx",
                f".fnd_lp_{uid}:",
                f"    cmp bx, [var_{v_end['id']}]",
                f"    jge .fnd_nf_{uid}"
            ])
            self._emit_slot_offset(lbl, 'bx', 2, 'di')
            self.emit_lines([
                "    cmp [di], dx",
                f"    je .fnd_ok_{uid}",
                "    inc bx",
                f"    jmp .fnd_lp_{uid}"
            ])

        self.emit_lines([
            f".fnd_nf_{uid}:",
            "    mov bx, -1",
            f".fnd_ok_{uid}:"
        ])

    def _emit_remove_at_bx(self, seq_info: dict):
        """Removes the element at index `bx` from `seq_info` and decrements `[label]`."""
        uid = self.parent.get_new_label_id()
        lbl = seq_info['label']
        elem_size = seq_info.get('element_size', 2)
        seq_info['element_types'] = None
        self.emit_lines([
            f"    dec word [{lbl}]",
            f".rem_sh_lp_{uid}:",
            f"    cmp bx, [{lbl}]",
            f"    jge .rem_sh_done_{uid}"
        ])
        self._emit_shift_slot_left_at_bx(f"{lbl}+2", elem_size)
        self.emit_lines([
            "    inc bx",
            f"    jmp .rem_sh_lp_{uid}",
            f".rem_sh_done_{uid}:"
        ])

    def _emit_list_count(self, seq_info: dict, item_node, target_reg: str = 'ax'):
        uid = self.parent.get_new_label_id()
        lbl = seq_info['label']
        elem_size = seq_info.get('element_size', 2)
        v_cnt = self.data_gen.get_variable(f"__lcnt_{uid}", 'number', 2)
        self.emit(f"    mov word [var_{v_cnt['id']}], 0")

        if elem_size in (64, 128):
            self._emit_prepare_str_search_key(item_node, uid, handle_bool=False)
            self.emit_lines([
                "    xor bx, bx",
                f".lcnt_lp_{uid}:",
                f"    cmp bx, [{lbl}]",
                f"    jge .lcnt_done_{uid}"
            ])
            self._emit_slot_offset(lbl, 'bx', elem_size, 'si')
            self.emit_lines([
                "    mov di, dx",
                "    call strcmp_lex",
                f"    jne .lcnt_nx_{uid}",
                f"    inc word [var_{v_cnt['id']}]",
                f".lcnt_nx_{uid}:",
                "    inc bx",
                f"    jmp .lcnt_lp_{uid}",
                f".lcnt_done_{uid}:"
            ])
        elif elem_size == 4:
            self.expr_gen._load_float_operand(item_node, 'dx:ax')
            v_fl = self.data_gen.get_variable(f"__lcnt_fl_{uid}", 'float', 4)
            self.emit_lines([
                f"    mov [var_{v_fl['id']}], ax",
                f"    mov [var_{v_fl['id']}+2], dx",
                "    xor bx, bx",
                f".lcnt_lp_{uid}:",
                f"    cmp bx, [{lbl}]",
                f"    jge .lcnt_done_{uid}"
            ])
            self._emit_slot_offset(lbl, 'bx', 4, 'di')
            self.emit_lines([
                "    mov ax, [di]",
                f"    cmp ax, [var_{v_fl['id']}]",
                f"    jne .lcnt_nx_{uid}",
                "    mov dx, [di+2]",
                f"    cmp dx, [var_{v_fl['id']}+2]",
                f"    jne .lcnt_nx_{uid}",
                f"    inc word [var_{v_cnt['id']}]",
                f".lcnt_nx_{uid}:",
                "    inc bx",
                f"    jmp .lcnt_lp_{uid}",
                f".lcnt_done_{uid}:"
            ])
        else:
            self.expr_gen._generate_value_to_reg(item_node, 'dx')
            self.emit_lines([
                "    xor bx, bx",
                f".lcnt_lp_{uid}:",
                f"    cmp bx, [{lbl}]",
                f"    jge .lcnt_done_{uid}"
            ])
            self._emit_slot_offset(lbl, 'bx', 2, 'di')
            self.emit_lines([
                "    cmp [di], dx",
                f"    jne .lcnt_nx_{uid}",
                f"    inc word [var_{v_cnt['id']}]",
                f".lcnt_nx_{uid}:",
                "    inc bx",
                f"    jmp .lcnt_lp_{uid}",
                f".lcnt_done_{uid}:"
            ])

        self.emit(f"    mov {target_reg}, [var_{v_cnt['id']}]")

    def _emit_list_pop(self, arr_info: dict, args: list, target_reg: str = 'ax'):
        uid = self.parent.get_new_label_id()
        lbl = arr_info['label']
        elem_size = arr_info.get('element_size', 2)
        elem_type = arr_info.get('element_type', 'number')

        if not args:
            if arr_info.get('inner_var_names'):
                arr_info['inner_var_names'].pop()
            if arr_info.get('element_types'):
                arr_info['element_types'].pop()
        elif len(args) == 1 and isinstance(args[0], int) and not isinstance(args[0], bool):
            for meta_key in ('inner_var_names', 'element_types'):
                meta_list = arr_info.get(meta_key)
                if meta_list:
                    idx_m = args[0] if args[0] >= 0 else len(meta_list) + args[0]
                    if 0 <= idx_m < len(meta_list):
                        meta_list.pop(idx_m)

        self.emit_lines([
            f"    cmp word [{lbl}], 0",
            f"    jg .lpop_nonempty_{uid}"
        ])
        self.parent._emit_runtime_raise(8, "IndexError: pop from empty list")
        self.emit(f".lpop_nonempty_{uid}:")

        if not args:
            self.emit_lines([f"    mov bx, [{lbl}]", "    dec bx"])
        else:
            self.expr_gen._generate_value_to_reg(args[0], 'bx')
            self._emit_normalize_and_check_index(lbl, 'bx', raise_oob=True, err_msg="IndexError: pop index out of range")

        v_ret = self._emit_copy_slot_to_temp_var(f"{lbl}+2", 'bx', elem_type, elem_size, f"__lpop_ret_{uid}")
        self._emit_remove_at_bx(arr_info)
        if elem_size in (64, 128):
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, var_{v_ret['id']}")
        elif elem_size == 4:
            if target_reg == 'dx:ax':
                self.emit_lines([f"    mov ax, [var_{v_ret['id']}]", f"    mov dx, [var_{v_ret['id']}+2]"])
            elif target_reg != 'none':
                self.emit(f"    mov {target_reg}, [var_{v_ret['id']}+2]")
        else:
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, [var_{v_ret['id']}]")

    def _emit_list_reverse(self, arr_info: dict):
        uid = self.parent.get_new_label_id()
        lbl = arr_info['label']
        elem_size = arr_info.get('element_size', 2)
        if arr_info.get('element_types') is not None:
            arr_info['element_types'] = list(reversed(arr_info['element_types']))
        if arr_info.get('inner_var_names') is not None:
            arr_info['inner_var_names'] = list(reversed(arr_info['inner_var_names']))

        self.emit_lines([
            "    xor bx, bx",
            f"    mov dx, [{lbl}]",
            "    dec dx",
            f".lrev_lp_{uid}:",
            "    cmp bx, dx",
            f"    jge .lrev_done_{uid}",
            "    push bx",
            "    push dx"
        ])
        self._emit_slot_offset(lbl, 'bx', elem_size, 'si')
        self._emit_slot_offset(lbl, 'dx', elem_size, 'di')
        self._emit_slot_swap(elem_size, uid)
        self.emit_lines([
            "    pop dx",
            "    pop bx",
            "    inc bx",
            "    dec dx",
            f"    jmp .lrev_lp_{uid}",
            f".lrev_done_{uid}:"
        ])

    def _emit_list_sort(self, arr_info: dict, args: list):
        uid = self.parent.get_new_label_id()
        lbl = arr_info['label']
        elem_size = arr_info.get('element_size', 2)
        elem_type = arr_info.get('element_type', 'number')
        arr_info['element_types'] = None

        key_arg = None
        rev_arg = None
        for a in args:
            if isinstance(a, KeywordArgument):
                if a.name == 'key':
                    key_arg = a.value
                elif a.name == 'reverse':
                    rev_arg = a.value

        key_mode = 'none'
        key_func_name = None
        if key_arg is not None:
            if isinstance(key_arg, (AttributeAccess, ModuleAttribute)) and getattr(key_arg, 'attribute', '') == 'lower':
                key_mode = 'str_lower'
            elif isinstance(key_arg, Variable):
                if key_arg.name in ('str.lower', 'lower'):
                    key_mode = 'str_lower'
                elif key_arg.name in ('len', 'abs', 'int'):
                    key_mode = key_arg.name
                elif key_arg.name in self.parent.user_functions:
                    key_mode, key_func_name = 'user_func', key_arg.name
            elif isinstance(key_arg, str):
                if key_arg in ('str.lower', 'lower'):
                    key_mode = 'str_lower'
                elif key_arg in ('len', 'abs'):
                    key_mode = key_arg

        v_i = self.data_gen.get_variable(f"__srt_i_{uid}", 'number', 2)
        v_j = self.data_gen.get_variable(f"__srt_j_{uid}", 'number', 2)
        v_lim = self.data_gen.get_variable(f"__srt_lim_{uid}", 'number', 2)

        self.emit_lines([
            f"    cmp word [{lbl}], 1",
            f"    jle .srt_end_{uid}",
            f"    mov word [var_{v_i['id']}], 0",
            f".srt_outer_{uid}:",
            f"    mov ax, [{lbl}]",
            "    dec ax",
            f"    sub ax, [var_{v_i['id']}]",
            "    cmp ax, 0",
            f"    jle .srt_done_sort_{uid}",
            f"    mov [var_{v_lim['id']}], ax",
            f"    mov word [var_{v_j['id']}], 0",
            f".srt_inner_{uid}:",
            f"    mov bx, [var_{v_j['id']}]",
            f"    cmp bx, [var_{v_lim['id']}]",
            f"    jge .srt_next_i_{uid}"
        ])

        self._emit_slot_offset(lbl, 'bx', elem_size, 'si')
        self.emit_lines(["    mov di, si", f"    add di, {elem_size}"])

        if elem_size in (64, 128):
            if key_mode == 'str_lower':
                self.used_functions.add('strcmp_ci_lex')
                self.emit_lines(["    call strcmp_ci_lex", f"    jle .srt_no_swap_{uid}"])
            elif key_mode in ('len', 'int'):
                fn = 'len_string' if key_mode == 'len' else 'string_to_int'
                self.used_functions.add(fn)
                self.emit_lines([
                    "    push si", "    push di",
                    f"    call {fn}",
                    "    mov cx, ax",
                    "    mov si, di",
                    f"    call {fn}",
                    "    pop di", "    pop si",
                    "    cmp cx, ax",
                    f"    jle .srt_no_swap_{uid}"
                ])
            elif key_mode == 'user_func' and key_func_name:
                self._emit_sort_user_key_cmp(key_func_name, elem_type, elem_size, f".srt_no_swap_{uid}", uid)
            else:
                self.used_functions.add('strcmp_lex')
                self.emit_lines(["    call strcmp_lex", f"    jle .srt_no_swap_{uid}"])
        elif elem_size == 4:
            self.emit_lines([
                "    mov ax, [si+2]",
                "    cmp ax, [di+2]",
                f"    jl .srt_no_swap_{uid}",
                f"    jg .srt_do_swap_{uid}",
                "    mov ax, [si]",
                "    cmp ax, [di]",
                f"    jbe .srt_no_swap_{uid}",
                f".srt_do_swap_{uid}:"
            ])
        else:
            if key_mode == 'abs':
                self.emit_lines([
                    "    mov ax, [si]", "    cmp ax, 0", f"    jge .srt_abs1_{uid}", "    neg ax", f".srt_abs1_{uid}:",
                    "    mov cx, [di]", "    cmp cx, 0", f"    jge .srt_abs2_{uid}", "    neg cx", f".srt_abs2_{uid}:",
                    "    cmp ax, cx", f"    jle .srt_no_swap_{uid}"
                ])
            elif key_mode == 'len' and elem_type in ('array', 'tuple'):
                self.emit_lines([
                    "    mov bx, [si]", "    mov ax, [bx]", "    mov bx, [di]",
                    "    cmp ax, [bx]", f"    jle .srt_no_swap_{uid}"
                ])
            elif key_mode == 'user_func' and key_func_name:
                self._emit_sort_user_key_cmp(key_func_name, elem_type, elem_size, f".srt_no_swap_{uid}", uid)
            else:
                self.emit_lines(["    mov ax, [si]", "    cmp ax, [di]", f"    jle .srt_no_swap_{uid}"])

        self._emit_slot_swap(elem_size, uid)
        self.emit_lines([
            f".srt_no_swap_{uid}:",
            f"    inc word [var_{v_j['id']}]",
            f"    jmp .srt_inner_{uid}",
            f".srt_next_i_{uid}:",
            f"    inc word [var_{v_i['id']}]",
            f"    jmp .srt_outer_{uid}",
            f".srt_done_sort_{uid}:"
        ])

        if rev_arg is not None:
            if isinstance(rev_arg, (bool, BooleanLiteral)):
                if (rev_arg.value if isinstance(rev_arg, BooleanLiteral) else bool(rev_arg)):
                    self._emit_list_reverse(arr_info)
            else:
                self.expr_gen._generate_value_to_reg(rev_arg, 'ax')
                self.emit_lines(["    cmp ax, 0", f"    je .srt_no_rev_{uid}"])
                self._emit_list_reverse(arr_info)
                self.emit(f".srt_no_rev_{uid}:")

        self.emit(f".srt_end_{uid}:")

    # ------------------------------------------------------------------
    # Set Operations
    # ------------------------------------------------------------------

    def _emit_set_update_from_seq_info(self, set_info: dict, src_info: dict):
        if set_info.get('is_empty_init'):
            set_info['element_type'] = src_info.get('element_type', 'number')
            set_info['element_size'] = src_info.get('element_size', 2)
            set_info['is_empty_init'] = False
        uid = self.parent.get_new_label_id()
        src_lbl = src_info['label']
        src_size = src_info.get('element_size', 2)
        src_type = src_info.get('element_type', 'number')
        v_idx = self.data_gen.get_variable(f"__sup_idx_{uid}", 'number', 2)
        tmp_name = f"__sup_v_{uid}"
        self.emit_lines([
            f"    mov word [var_{v_idx['id']}], 0",
            f".sup_lp_{uid}:",
            f"    mov bx, [var_{v_idx['id']}]",
            f"    cmp bx, [{src_lbl}]",
            f"    jge .sup_done_{uid}"
        ])
        self._emit_copy_slot_to_temp_var(f"{src_lbl}+2", 'bx', src_type, src_size, tmp_name)
        self._emit_set_add_item(set_info, Variable(tmp_name))
        self.emit_lines([
            f"    inc word [var_{v_idx['id']}]",
            f"    jmp .sup_lp_{uid}",
            f".sup_done_{uid}:"
        ])

    def _emit_check_raw_si_in_seq(self, seq_info: dict, elem_size: int, uid: int):
        """Checks if element at `si` (size `elem_size`) exists in `seq_info`. Sets `ax = 1` or `0`."""
        lbl = seq_info['label']
        self.emit("    push si")
        if elem_size in (64, 128):
            self.used_functions.add('strcmp_lex')
            self.emit_lines([
                f"    mov cx, [{lbl}]",
                "    or cx, cx",
                f"    jz .chksi_no_{uid}",
                f"    mov di, {lbl}+2",
                f".chksi_lp_{uid}:",
                "    call strcmp_lex",
                f"    je .chksi_yes_{uid}",
                f"    add di, {elem_size}",
                "    dec cx",
                f"    jnz .chksi_lp_{uid}",
                f"    jmp .chksi_no_{uid}"
            ])
        elif elem_size == 4:
            self.emit_lines([
                "    mov ax, [si]",
                "    mov dx, [si+2]",
                f"    mov cx, [{lbl}]",
                "    or cx, cx",
                f"    jz .chksi_no_{uid}",
                f"    mov di, {lbl}+2",
                f".chksi_lp_{uid}:",
                "    cmp [di], ax",
                f"    jne .chksi_nx_{uid}",
                "    cmp [di+2], dx",
                f"    je .chksi_yes_{uid}",
                f".chksi_nx_{uid}:",
                "    add di, 4",
                "    dec cx",
                f"    jnz .chksi_lp_{uid}",
                f"    jmp .chksi_no_{uid}"
            ])
        else:
            self.emit_lines([
                "    mov ax, [si]",
                f"    mov cx, [{lbl}]",
                "    or cx, cx",
                f"    jz .chksi_no_{uid}",
                f"    mov di, {lbl}+2",
                f".chksi_lp_{uid}:",
                "    cmp [di], ax",
                f"    je .chksi_yes_{uid}",
                "    add di, 2",
                "    dec cx",
                f"    jnz .chksi_lp_{uid}",
                f"    jmp .chksi_no_{uid}"
            ])
        self.emit_lines([
            f".chksi_yes_{uid}:",
            "    mov ax, 1",
            f"    jmp .chksi_dn_{uid}",
            f".chksi_no_{uid}:",
            "    xor ax, ax",
            f".chksi_dn_{uid}:",
            "    pop si"
        ])

    def _emit_filter_seq_by_membership(self, src_info: dict, filter_info: dict, dst_info: dict, keep_if_in: bool):
        uid = self.parent.get_new_label_id()
        elem_type = src_info.get('element_type', 'number')
        elem_size = src_info.get('element_size', 2)
        v_i = self.data_gen.get_variable(f"__set_flt_{uid}", 'number', 2)
        self.emit_lines([
            f"    mov word [var_{v_i['id']}], 0",
            f".sflt_lp_{uid}:",
            f"    mov bx, [var_{v_i['id']}]",
            f"    cmp bx, [{src_info['label']}]",
            f"    jge .sflt_dn_{uid}"
        ])
        self._emit_slot_offset(src_info['label'], 'bx', elem_size, 'si')
        self._emit_check_raw_si_in_seq(filter_info, elem_size, self.parent.get_new_label_id())
        jmp_ins = "je" if keep_if_in else "jne"
        self.emit_lines([
            "    cmp ax, 0",
            f"    {jmp_ins} .sflt_nx_{uid}"
        ])
        self._emit_append_raw_element_from_si(dst_info, elem_type, elem_size)
        self.emit_lines([
            f".sflt_nx_{uid}:",
            f"    inc word [var_{v_i['id']}]",
            f"    jmp .sflt_lp_{uid}",
            f".sflt_dn_{uid}:"
        ])

    def generate_set_binary_op(self, left_node, op: str, right_node, dest_var_name: str = None, target_reg: str = 'ax', in_place: bool = False) -> dict:
        s1_info = self._resolve_collection_var_info(left_node) or self.materialize_iterable_to_sequence(left_node, target_type='set')
        s2_info = self._resolve_collection_var_info(right_node)
        if s2_info is None or s2_info.get('type') not in ('set', 'frozenset', 'array', 'tuple'):
            s2_info = self.materialize_iterable_to_sequence(right_node, target_type='set')

        uid = self.parent.get_new_label_id()
        seq_t = 'frozenset' if s1_info.get('type') == 'frozenset' and not in_place else 'set'
        elem_type = s1_info.get('element_type', 'number')
        elem_size = s1_info.get('element_size', 2)
        cap = max(24, s1_info.get('capacity', 16) + s2_info.get('capacity', 16))

        if in_place and op in ('|', 'union', 'update'):
            self._emit_set_update_from_seq_info(s1_info, s2_info)
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, {s1_info['label']}")
            return s1_info

        res_name = dest_var_name if (dest_var_name and not in_place) else f"_set_op_{uid}"
        self.parent.current_var_types[res_name] = seq_t
        res_info = (
            self.data_gen.add_frozenset(res_name, cap, elem_type, elem_size)
            if seq_t == 'frozenset'
            else self.data_gen.add_set(res_name, cap, elem_type, elem_size)
        )

        work_info = res_info
        if res_info['label'] in (s1_info['label'], s2_info['label']):
            work_info = self.data_gen.add_set(f"_set_op_tmp_{uid}", cap, elem_type, elem_size)

        self.emit(f"    mov word [{work_info['label']}], 0")

        if op in ('|', 'union', 'update'):
            self._emit_append_all_from_seq(work_info, s1_info)
            self._emit_set_update_from_seq_info(work_info, s2_info)
        elif op in ('&', 'intersection', 'intersection_update'):
            self._emit_filter_seq_by_membership(s1_info, s2_info, work_info, keep_if_in=True)
        elif op in ('-', 'difference', 'difference_update'):
            self._emit_filter_seq_by_membership(s1_info, s2_info, work_info, keep_if_in=False)
        elif op in ('^', 'symmetric_difference', 'symmetric_difference_update'):
            self._emit_filter_seq_by_membership(s1_info, s2_info, work_info, keep_if_in=False)
            self._emit_filter_seq_by_membership(s2_info, s1_info, work_info, keep_if_in=False)

        if in_place:
            s1_name = next((k for k, v in self.parent.variables.items() if v is s1_info), f"_s1_{uid}")
            self.emit_copy_sequence_var(s1_name, work_info, target_type=s1_info.get('type', 'set'))
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, {s1_info['label']}")
            return s1_info

        if work_info is not res_info:
            self.emit_copy_sequence_var(res_name, work_info, target_type=seq_t)

        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {res_info['label']}")
        return res_info

    def generate_set_relation(self, left_node, op: str, right_node, target_reg: str = 'ax'):
        s1_info = self._resolve_collection_var_info(left_node) or self.materialize_iterable_to_sequence(left_node, target_type='set')
        s2_info = self._resolve_collection_var_info(right_node) or self.materialize_iterable_to_sequence(right_node, target_type='set')
        if op in ('>', 'issuperset', '>='):
            sub_op = '<' if op == '>' else '<='
            return self.generate_set_relation(s2_info, sub_op, s1_info, target_reg=target_reg)

        uid = self.parent.get_new_label_id()
        elem_size = s1_info.get('element_size', 2)
        v_i = self.data_gen.get_variable(f"__srel_i_{uid}", 'number', 2)
        l1, l2 = s1_info['label'], s2_info['label']

        if op in ('==', '!=', '<'):
            jmp_op = 'jne' if op in ('==', '!=') else 'jge'
            self.emit_lines([f"    mov ax, [{l1}]", f"    cmp ax, [{l2}]", f"    {jmp_op} .srel_false_{uid}"])

        self.emit_lines([
            f"    mov word [var_{v_i['id']}], 0",
            f".srel_lp_{uid}:",
            f"    mov bx, [var_{v_i['id']}]",
            f"    cmp bx, [{l1}]",
            f"    jge .srel_true_{uid}"
        ])
        self._emit_slot_offset(l1, 'bx', elem_size, 'si')
        self._emit_check_raw_si_in_seq(s2_info, elem_size, self.parent.get_new_label_id())
        self.emit_lines([
            "    cmp ax, 0",
            f"    {'jne' if op == 'isdisjoint' else 'je'} .srel_false_{uid}",
            f"    inc word [var_{v_i['id']}]",
            f"    jmp .srel_lp_{uid}",
            f".srel_true_{uid}:",
            f"    mov ax, {0 if op == '!=' else 1}",
            f"    jmp .srel_done_{uid}",
            f".srel_false_{uid}:",
            f"    mov ax, {1 if op == '!=' else 0}",
            f".srel_done_{uid}:"
        ])
        if target_reg not in ('ax', 'none'):
            self.emit(f"    mov {target_reg}, ax")

    # ------------------------------------------------------------------
    # Dictionary Methods (get, remove, pop, update, keys, values)
    # ------------------------------------------------------------------

    def _emit_dict_get(self, dict_info: dict, args: list, target_reg: str = 'ax'):
        uid = self.parent.get_new_label_id()
        key_node = args[0]
        def_node = args[1] if len(args) >= 2 else None
        label = dict_info['label']
        value_type = dict_info.get('value_type', 'number')
        value_size = dict_info.get('value_size', 2)
        val_offset = dict_info['val_offset']
        def_is_str = (def_node is None) or (isinstance(def_node, Variable) and def_node.name == 'None') or (self.expr_gen._get_expr_type(def_node) in ('string', 'str_ptr'))

        self._emit_dict_find_key(dict_info, key_node, uid)
        self.emit_lines(["    cmp bx, 0", f"    jl .dget_nf_{uid}"])
        if value_size in (64, 128):
            self._emit_slot_offset(f"{label}+{val_offset}", 'bx', value_size, 'ax', header_offset=0)
            self.emit(f"    jmp .dget_dn_{uid}")
        elif value_size == 4:
            self._emit_slot_offset(f"{label}+{val_offset}", 'bx', 4, 'si', header_offset=0)
            self.emit_lines(["    mov ax, [si]", "    mov dx, [si+2]"])
            if def_is_str:
                self.used_functions.add('float_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines(["    call float_to_string", "    mov ax, si"])
            self.emit(f"    jmp .dget_dn_{uid}")
        else:
            self._emit_slot_offset(f"{label}+{val_offset}", 'bx', 2, 'si', header_offset=0)
            self.emit("    mov ax, [si]")
            if def_is_str and value_type in ('number', 'int'):
                self.used_functions.add('int_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines(["    mov di, str_buffer_temp", "    call int_to_string", "    mov ax, str_buffer_temp"])
            self.emit(f"    jmp .dget_dn_{uid}")

        self.emit(f".dget_nf_{uid}:")
        if def_node is None or (isinstance(def_node, Variable) and def_node.name == 'None'):
            self.emit(f"    mov ax, {self.data_gen.add_string('None')}")
        elif def_is_str or value_size in (64, 128):
            dt = self.expr_gen._get_expr_type(def_node)
            if dt in ('int', 'number') and value_size in (64, 128):
                self.expr_gen._generate_value_to_reg(def_node, 'ax')
                self.used_functions.add('int_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines(["    mov di, str_buffer_temp", "    call int_to_string", "    mov ax, str_buffer_temp"])
            else:
                self.expr_gen._load_string_arg(def_node, 'ax')
        elif value_size == 4:
            self.expr_gen._load_float_operand(def_node, 'dx:ax')
        else:
            self.expr_gen._generate_value_to_reg(def_node, 'ax')

        self.emit(f".dget_dn_{uid}:")
        if target_reg not in ('ax', 'dx:ax', 'none'):
            self.emit(f"    mov {target_reg}, ax")

    def _emit_dict_remove_at_bx(self, dict_info: dict):
        uid = self.parent.get_new_label_id()
        label = dict_info['label']
        key_size = dict_info.get('key_size', 64)
        value_size = dict_info.get('value_size', 2)
        val_offset = dict_info['val_offset']

        self.emit_lines([
            f"    dec word [{label}]",
            f".drem_lp_{uid}:",
            f"    cmp bx, [{label}]",
            f"    jge .drem_dn_{uid}",
            "    push bx"
        ])
        self._emit_shift_slot_left_at_bx(f"{label}+4", key_size)
        self.emit_lines(["    pop bx", "    push bx"])
        self._emit_shift_slot_left_at_bx(f"{label}+{val_offset}", value_size)
        self.emit_lines([
            "    pop bx",
            "    inc bx",
            f"    jmp .drem_lp_{uid}",
            f".drem_dn_{uid}:"
        ])

    def _emit_dict_pop(self, dict_info: dict, args: list, target_reg: str = 'ax'):
        uid = self.parent.get_new_label_id()
        key_node = args[0]
        def_node = args[1] if len(args) >= 2 else None
        label = dict_info['label']
        value_type = dict_info.get('value_type', 'number')
        value_size = dict_info.get('value_size', 2)
        val_offset = dict_info['val_offset']
        def_is_str = def_node is not None and self.expr_gen._get_expr_type(def_node) in ('string', 'str_ptr')

        self._emit_dict_find_key(dict_info, key_node, uid)
        self.emit_lines([
            "    cmp bx, 0",
            f"    jge .dpop_found_{uid}"
        ])
        if def_node is None:
            self.parent._emit_runtime_raise(9, "KeyError: key not found")
        else:
            if def_is_str or value_size in (64, 128):
                self.expr_gen._load_string_arg(def_node, 'ax')
            elif value_size == 4:
                self.expr_gen._load_float_operand(def_node, 'dx:ax')
            else:
                self.expr_gen._generate_value_to_reg(def_node, 'ax')
            self.emit(f"    jmp .dpop_end_{uid}")

        self.emit(f".dpop_found_{uid}:")
        v_ret = self._emit_copy_slot_to_temp_var(f"{label}+{val_offset}", 'bx', value_type, value_size, f"__dpop_ret_{uid}")
        self._emit_dict_remove_at_bx(dict_info)
        if value_size in (64, 128):
            self.emit(f"    mov ax, var_{v_ret['id']}")
        elif value_size == 4:
            self.emit_lines([f"    mov ax, [var_{v_ret['id']}]", f"    mov dx, [var_{v_ret['id']}+2]"])
        else:
            self.emit(f"    mov ax, [var_{v_ret['id']}]")
            if def_is_str and value_type in ('number', 'int'):
                self.used_functions.add('int_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines([
                    "    mov di, str_buffer_temp",
                    "    call int_to_string",
                    "    mov ax, str_buffer_temp"
                ])

        self.emit(f".dpop_end_{uid}:")
        if target_reg not in ('ax', 'dx:ax', 'none'):
            self.emit(f"    mov {target_reg}, ax")

    def _emit_dict_update(self, dict_info: dict, other_node, dict_var_name: str = None):
        if isinstance(other_node, DictLiteral):
            for k, v in zip(other_node.keys, other_node.values):
                self._generate_dict_assignment(dict_info, k, v, dict_var_name=dict_var_name)
            return

        other_info = self._resolve_collection_var_info(other_node)
        if other_info and other_info.get('type') == 'dict':
            if dict_info.get('is_empty_init'):
                dict_info['key_type'] = other_info.get('key_type', 'string')
                dict_info['key_size'] = other_info.get('key_size', 64)
                dict_info['value_type'] = other_info.get('value_type', 'number')
                dict_info['value_size'] = other_info.get('value_size', 2)
                dict_info['val_offset'] = 4 + dict_info.get('capacity', 16) * dict_info['key_size']
                dict_info['is_empty_init'] = False
                if dict_var_name:
                    self.parent.current_var_types[dict_var_name] = f"dict:{dict_info['value_type']}"
            if other_info.get('val_types_map'):
                dict_info.setdefault('val_types_map', {}).update(other_info['val_types_map'])
                if dict_var_name:
                    self.parent.dict_key_types.setdefault(dict_var_name, {}).update(other_info['val_types_map'])
            if other_info.get('nested_dicts'):
                dict_info.setdefault('nested_dicts', {}).update(other_info['nested_dicts'])
                if dict_var_name:
                    self.parent.nested_dicts.setdefault(dict_var_name, {}).update(other_info['nested_dicts'])

            uid = self.parent.get_new_label_id()
            o_lbl = other_info['label']
            o_ktype = other_info.get('key_type', 'string')
            o_ksize = other_info.get('key_size', 64)
            o_vtype = other_info.get('value_type', 'number')
            o_vsize = other_info.get('value_size', 2)
            o_voff = other_info['val_offset']

            v_i = self.data_gen.get_variable(f"__dupd_i_{uid}", 'number', 2)
            k_name = f"__dupd_k_{uid}"
            v_name = f"__dupd_v_{uid}"

            self.emit_lines([
                f"    mov word [var_{v_i['id']}], 0",
                f".dupd_lp_{uid}:",
                f"    mov bx, [var_{v_i['id']}]",
                f"    cmp bx, [{o_lbl}]",
                f"    jge .dupd_dn_{uid}"
            ])
            self._emit_copy_slot_to_temp_var(f"{o_lbl}+4", 'bx', o_ktype, o_ksize, k_name)
            self.emit(f"    mov bx, [var_{v_i['id']}]")
            self._emit_copy_slot_to_temp_var(f"{o_lbl}+{o_voff}", 'bx', o_vtype, o_vsize, v_name)
            self._generate_dict_assignment(dict_info, Variable(k_name), Variable(v_name), dict_var_name=dict_var_name)
            self.emit_lines([
                f"    inc word [var_{v_i['id']}]",
                f"    jmp .dupd_lp_{uid}",
                f".dupd_dn_{uid}:"
            ])

    def _emit_dict_keys_to_seq(self, dict_info: dict, dest_var_name: str = None) -> dict:
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_dict_keys_{uid}"
        return self._emit_bulk_copy_to_new_array(
            res_name,
            dict_info['label'],
            4,
            dict_info.get('key_type', 'string'),
            dict_info.get('key_size', 64),
            dict_info.get('capacity', 16),
        )

    def _emit_dict_values_to_seq(self, dict_info: dict, dest_var_name: str = None) -> dict:
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_dict_vals_{uid}"
        return self._emit_bulk_copy_to_new_array(
            res_name,
            dict_info['label'],
            dict_info['val_offset'],
            dict_info.get('value_type', 'number'),
            dict_info.get('value_size', 2),
            dict_info.get('capacity', 16),
        )

    def _resolve_collection_var_info(self, obj):
        if isinstance(obj, dict) and 'label' in obj:
            return obj
        if isinstance(obj, str):
            if '[' in obj and obj.endswith(']'):
                base_name, idx_str = obj.split('[', 1)
                idx_str = idx_str[:-1].strip()
                if (idx_str.startswith('"') and idx_str.endswith('"')) or (idx_str.startswith("'") and idx_str.endswith("'")):
                    key = idx_str[1:-1]
                else:
                    try:
                        key = int(idx_str)
                    except ValueError:
                        key = idx_str
                return self._resolve_collection_var_info(ArrayAccess(array=base_name, index=key))
            resolved = self.data_gen._resolve_collection_var_name(obj)
            if resolved in self.parent.variables or obj in self.parent.variables:
                info = self.data_gen.get_variable(obj)
                return info if isinstance(info, dict) and 'label' in info and info.get('type') not in ('string', 'str_ptr') else None
            return None
        if isinstance(obj, Variable):
            resolved = self.data_gen._resolve_collection_var_name(obj.name)
            if resolved in self.parent.variables or obj.name in self.parent.variables:
                info = self.data_gen.get_variable(obj.name)
                return info if isinstance(info, dict) and 'label' in info and info.get('type') not in ('string', 'str_ptr') else None
            return None
        if isinstance(obj, ArrayAccess):
            outer_info = self._resolve_collection_var_info(obj.array)
            if outer_info:
                if outer_info.get('type') == 'dict':
                    nested_map = outer_info.get('nested_dicts', {})
                    if isinstance(obj.index, (str, int)) and obj.index in nested_map:
                        return self.data_gen.get_variable(nested_map[obj.index])
                    if outer_info.get('inner_dict_template'):
                        return outer_info['inner_dict_template']
                elif outer_info.get('type') in ('array', 'tuple'):
                    inner_names = outer_info.get('inner_var_names', [])
                    if isinstance(obj.index, int) and not isinstance(obj.index, bool):
                        idx = obj.index if obj.index >= 0 else len(inner_names) + obj.index
                        if 0 <= idx < len(inner_names):
                            return self.data_gen.get_variable(inner_names[idx])
                    if outer_info.get('inner_template'):
                        return outer_info['inner_template']
        return None

    def _generate_nested_item_assignment(self, target: ArrayAccess, value):
        inner_info = self._resolve_collection_var_info(target.array)
        if inner_info is not None and 'label' in inner_info:
            if inner_info.get('type') == 'dict':
                self._generate_dict_assignment(inner_info, target.index, value)
                return
            elif inner_info.get('type') == 'tuple':
                self.parent._emit_runtime_raise(11, "TypeError: 'tuple' object does not support item assignment")
                return
            elif inner_info.get('type') == 'array':
                outer_access = target.array
                if isinstance(outer_access, ArrayAccess) and not isinstance(outer_access.index, (int, str)):
                    self._generate_dynamic_2d_array_assignment(outer_access, target.index, value, inner_info)
                    return
                for k, v in self.parent.variables.items():
                    if v is inner_info:
                        self.generate_array_assignment(ArrayAssignment(target=ArrayAccess(array=k, index=target.index), value=value))
                        return
        if isinstance(target.array, ArrayAccess):
            outer_info = self._resolve_collection_var_info(target.array.array)
            if outer_info and outer_info.get('inner_template'):
                self._generate_dynamic_2d_array_assignment(target.array, target.index, value, outer_info['inner_template'])

    def _get_dict_key_tag(self, key_val) -> int:
        if isinstance(key_val, (bool, BooleanLiteral)):
            return 2
        if isinstance(key_val, int):
            return 1
        if isinstance(key_val, TupleLiteral):
            return 5
        if isinstance(key_val, Variable):
            v_info = self.data_gen.get_variable(key_val.name)
            if v_info.get('type') == 'tuple':
                return 5
            if v_info.get('type') in ('number', 'int'):
                return 1
        return 0

    def _load_dict_key_str(self, key_val, reg: str = 'dx'):
        if isinstance(key_val, TupleLiteral):
            parts = []
            for e in key_val.elements:
                if isinstance(e, str):
                    parts.append(f"'{e}'")
                else:
                    parts.append(str(e))
            t_str = f"({parts[0]},)" if len(parts) == 1 else f"({', '.join(parts)})"
            lbl = self.data_gen.add_string(t_str)
            self.emit(f"    mov {reg}, {lbl}")
        elif isinstance(key_val, (bool, BooleanLiteral)):
            b = key_val.value if isinstance(key_val, BooleanLiteral) else bool(key_val)
            lbl = self.data_gen.add_string("True" if b else "False")
            self.emit(f"    mov {reg}, {lbl}")
        elif isinstance(key_val, int):
            lbl = self.data_gen.add_string(str(key_val))
            self.emit(f"    mov {reg}, {lbl}")
        elif isinstance(key_val, str):
            lbl = self.data_gen.add_string(key_val)
            self.emit(f"    mov {reg}, {lbl}")
        else:
            k_t = self.expr_gen._get_expr_type(key_val)
            if k_t in ('int', 'number'):
                self.expr_gen._generate_value_to_reg(key_val, 'ax')
                self.used_functions.add('int_to_string')
                self.data_gen.require_str_buffer()
                self.emit_lines([
                    "    mov di, str_buffer_temp",
                    "    call int_to_string",
                    f"    mov {reg}, str_buffer_temp"
                ])
            else:
                self.expr_gen._load_string_arg(key_val, reg)

    def _expand_compile_time_starred(self, elements):
        flat = []
        has_runtime_star = False
        for e in elements:
            if isinstance(e, StarredArg):
                inner = e.value
                if isinstance(inner, (ArrayLiteral, TupleLiteral, SetLiteral)):
                    flat.extend(inner.elements)
                elif isinstance(inner, str):
                    flat.extend(list(inner))
                else:
                    has_runtime_star = True
                    flat.append(e)
            else:
                flat.append(e)
        return flat, has_runtime_star

    def _infer_sequence_element_info(self, elements):
        elem_type, elem_size = 'number', 2
        flat_elems, _ = self._expand_compile_time_starred(elements)
        if len(flat_elems) > 0:
            elem_types = []
            for e in flat_elems:
                if isinstance(e, StarredArg):
                    st_info = self._resolve_collection_var_info(e.value)
                    if st_info:
                        elem_types.append(st_info.get('element_type', 'number'))
                    else:
                        elem_types.append(self.expr_gen._get_expr_type(e.value))
                elif isinstance(e, ArrayLiteral):
                    elem_types.append('array')
                elif isinstance(e, TupleLiteral):
                    elem_types.append('tuple')
                elif isinstance(e, DictLiteral):
                    elem_types.append('dict')
                else:
                    elem_types.append(self.expr_gen._get_expr_type(e))

            if any(t == 'array' for t in elem_types):
                return 'array', 2
            if any(t == 'tuple' for t in elem_types):
                return 'tuple', 2
            if any(t == 'dict' for t in elem_types):
                return 'dict', 2
            if any(t in ('string', 'str_ptr', 'char') for t in elem_types):
                if any(isinstance(e, str) and len(e) >= 58 for e in flat_elems):
                    return 'string', 128
                return 'string', 64
            norm_types = set('int' if t == 'number' else t for t in elem_types)
            if len(norm_types) > 1 and 'bool' in norm_types:
                return 'string', 64
            if any(t == 'float' for t in elem_types):
                return 'float', 4
            if all(t == 'bool' for t in elem_types):
                return 'bool', 2
        return elem_type, elem_size

    def _emit_sequence_elements(self, var_info, elements, elem_type: str, elem_size: int, copy_prefix: str, var_name: str = None):
        flat_elems, has_runtime_star = self._expand_compile_time_starred(elements)
        if has_runtime_star:
            self.emit(f"    mov word [{var_info['label']}], 0")
            for elem in flat_elems:
                if isinstance(elem, StarredArg):
                    self._emit_list_extend(var_info, elem.value)
                else:
                    self._emit_list_append(var_info, elem)
            return

        if elem_type in ('array', 'tuple', 'dict'):
            inner_names = []
            inner_template = None
            for i, elem in enumerate(flat_elems):
                uid = self.parent.get_new_label_id()
                inner_name = f"_inner_{var_name or 'seq'}_{i}_{uid}"
                if isinstance(elem, ArrayLiteral):
                    self.generate_array_literal_assignment(inner_name, elem)
                    in_info = self.data_gen.get_variable(inner_name)
                elif isinstance(elem, TupleLiteral):
                    self.generate_tuple_literal_assignment(inner_name, elem)
                    in_info = self.data_gen.get_variable(inner_name)
                elif isinstance(elem, DictLiteral):
                    self.generate_dict_literal_assignment(inner_name, elem)
                    in_info = self.data_gen.get_variable(inner_name)
                elif isinstance(elem, Variable):
                    in_info = self.data_gen.get_variable(elem.name)
                    inner_name = elem.name
                else:
                    in_info = self.expr_gen._materialize_temp_collection(elem)
                    inner_name = next((k for k, v in self.parent.variables.items() if v is in_info), inner_name)
                inner_names.append(inner_name)
                if inner_template is None and in_info:
                    inner_template = in_info
                if in_info and 'label' in in_info:
                    self.emit_lines([
                        f"    mov bx, {var_info['label']}",
                        f"    add bx, {2 + i * 2}",
                        f"    mov word [bx], {in_info['label']}"
                    ])
            var_info['inner_var_names'] = inner_names
            if inner_template:
                var_info['inner_template'] = inner_template
            if var_name:
                self.parent.nested_arrays[var_name] = inner_names
            return

        for i, elem in enumerate(flat_elems):
            if elem_type == 'string':
                slot_lines = [f"    mov di, {var_info['label']}", f"    add di, {2 + i * elem_size}"]
                self._emit_tagged_slot_write(slot_lines, elem, copy_prefix=copy_prefix, elem_size=elem_size)
            elif elem_type == 'float':
                self.expr_gen._load_float_operand(elem, 'dx:ax')
                self.emit_lines([
                    f"    mov bx, {var_info['label']}",
                    f"    add bx, {2 + i * elem_size}",
                    "    mov [bx], ax",
                    "    mov [bx+2], dx"
                ])
            else:
                self.expr_gen._generate_value_to_reg(elem, 'ax')
                self.emit_lines([f"    mov bx, {var_info['label']}", f"    add bx, {2 + i * elem_size}"])
                if elem_size == 1:
                    self.emit("    mov [bx], al")
                else:
                    self.emit("    mov [bx], ax")

    def generate_array_literal_assignment(self, var_name: str, value: ArrayLiteral):
        self.parent.current_var_types[var_name] = 'array'
        flat_elems, has_runtime_star = self._expand_compile_time_starred(value.elements)
        length = len(flat_elems)
        elem_type, elem_size = self._infer_sequence_element_info(value.elements)
        float_arrays = getattr(getattr(self.parent, 'semantic_analyzer', None), 'float_arrays', set())
        if var_name in float_arrays and elem_type == 'number':
            elem_type, elem_size = 'float', 4
        var_info = self.data_gen.add_array(var_name, length, elem_type, elem_size)
        if length == 0 and not has_runtime_star:
            var_info['is_empty_init'] = True
        if not has_runtime_star:
            e_types = [self.expr_gen._get_expr_type(e) for e in flat_elems]
            var_info['element_types'] = e_types
            self.parent.mixed_element_types[var_name] = e_types
        if not has_runtime_star:
            self.emit(f"    mov word [{var_info['label']}], {length}")

        is_all_same_int = (
            not has_runtime_star
            and elem_type == 'number'
            and len(flat_elems) > 8
            and isinstance(flat_elems[0], int)
            and not isinstance(flat_elems[0], bool)
            and all(isinstance(e, int) and not isinstance(e, bool) and e == flat_elems[0] for e in flat_elems)
        )

        if is_all_same_int:
            first_val = flat_elems[0]
            self.emit_lines([
                "    push es",
                "    push di",
                "    push cx",
                "    push ax",
                "    push ds",
                "    pop es",
                f"    mov di, {var_info['label']}",
                "    add di, 2",
                f"    mov cx, {length}",
                f"    mov ax, {first_val & 0xFFFF}",
                "    rep stosb" if elem_size == 1 else "    rep stosw",
                "    pop ax",
                "    pop cx",
                "    pop di",
                "    pop es"
            ])
        else:
            self._emit_sequence_elements(var_info, value.elements, elem_type, elem_size, "copy_arr_lit", var_name=var_name)

    def generate_tuple_literal_assignment(self, var_name: str, value: TupleLiteral):
        self.parent.current_var_types[var_name] = 'tuple'
        flat_elems, has_runtime_star = self._expand_compile_time_starred(value.elements)
        length = len(flat_elems)
        elem_type, elem_size = self._infer_sequence_element_info(value.elements)
        var_info = self.data_gen.add_tuple(var_name, length, elem_type, elem_size)
        if length == 0 and not has_runtime_star:
            var_info['is_empty_init'] = True
        if not has_runtime_star:
            e_types = [self.expr_gen._get_expr_type(e) for e in flat_elems]
            var_info['element_types'] = e_types
            self.parent.mixed_element_types[var_name] = e_types
        if not has_runtime_star:
            self.emit(f"    mov word [{var_info['label']}], {length}")
        self._emit_sequence_elements(var_info, value.elements, elem_type, elem_size, "copy_tup_lit", var_name=var_name)

    def generate_set_literal_assignment(self, var_name: str, value: SetLiteral):
        is_frozen = getattr(value, 'is_frozen', False)
        seq_type = 'frozenset' if is_frozen else 'set'
        self.parent.current_var_types[var_name] = seq_type
        flat_elems, has_runtime_star = self._expand_compile_time_starred(value.elements)
        elem_type, elem_size = self._infer_sequence_element_info(value.elements)

        all_const = not has_runtime_star and all(isinstance(e, (int, str, float, bool, BooleanLiteral, FloatLiteral)) for e in flat_elems)
        if all_const:
            deduped = []
            seen = set()
            for e in flat_elems:
                if isinstance(e, BooleanLiteral):
                    k = ('bool', e.value)
                elif isinstance(e, bool):
                    k = ('bool', e)
                elif isinstance(e, FloatLiteral):
                    k = ('float', e.value)
                elif isinstance(e, int):
                    k = ('int', e)
                else:
                    k = ('str', str(e))
                if k not in seen:
                    seen.add(k)
                    deduped.append(e)
            length = len(deduped)
            if is_frozen:
                var_info = self.data_gen.add_frozenset(var_name, length, elem_type, elem_size)
            else:
                var_info = self.data_gen.add_set(var_name, length, elem_type, elem_size)
            if length == 0:
                var_info['is_empty_init'] = True
            self.emit(f"    mov word [{var_info['label']}], {length}")
            self._emit_sequence_elements(var_info, deduped, elem_type, elem_size, "copy_set_lit", var_name=var_name)
        else:
            if is_frozen:
                var_info = self.data_gen.add_frozenset(var_name, max(16, len(flat_elems)), elem_type, elem_size)
            else:
                var_info = self.data_gen.add_set(var_name, max(16, len(flat_elems)), elem_type, elem_size)
            if len(flat_elems) == 0:
                var_info['is_empty_init'] = True
            self.emit(f"    mov word [{var_info['label']}], 0")
            for elem in flat_elems:
                if isinstance(elem, StarredArg):
                    self._emit_set_update_iterable(var_info, elem.value)
                else:
                    self._emit_set_add_item(var_info, elem)

    def generate_dict_literal_assignment(self, var_name: str, value: DictLiteral):
        raw_count = len(value.keys)
        has_dstar = any(k is None or isinstance(k, DoubleStarredArg) or isinstance(v, DoubleStarredArg) for k, v in zip(value.keys, value.values))

        norm_keys = []
        norm_vals = []
        for k, v in zip(value.keys, value.values):
            if k is None and not isinstance(v, DoubleStarredArg):
                d_info = self._resolve_collection_var_info(v)
                if d_info:
                    norm_keys.append(0 if d_info.get('key_type') == 'number' else "k")
                    vt = d_info.get('value_type', 'number')
                    norm_vals.append("s" if vt == 'string' else (FloatLiteral.from_float(1.0) if vt == 'float' else 1))
            elif isinstance(k, DoubleStarredArg):
                d_info = self._resolve_collection_var_info(k.value)
                if d_info:
                    norm_keys.append(0 if d_info.get('key_type') == 'number' else "k")
                    vt = d_info.get('value_type', 'number')
                    norm_vals.append("s" if vt == 'string' else (FloatLiteral.from_float(1.0) if vt == 'float' else 1))
            elif isinstance(v, DoubleStarredArg):
                d_info = self._resolve_collection_var_info(v.value)
                if d_info:
                    norm_keys.append(0 if d_info.get('key_type') == 'number' else "k")
                    vt = d_info.get('value_type', 'number')
                    norm_vals.append("s" if vt == 'string' else (FloatLiteral.from_float(1.0) if vt == 'float' else 1))
            else:
                norm_keys.append(k)
                norm_vals.append(v)

        capacity = max(16, raw_count + 12)
        all_int_keys = (len(norm_keys) > 0 and all(isinstance(k, int) and not isinstance(k, bool) for k in norm_keys))
        key_type, key_size = ('number', 2) if all_int_keys else ('string', 64)

        val_types = [self.expr_gen._get_expr_type(v) for v in norm_vals]
        float_arrays = getattr(getattr(self.parent, 'semantic_analyzer', None), 'float_arrays', set())
        if any(isinstance(v, DictLiteral) or t == 'dict' for v, t in zip(norm_vals, val_types)):
            value_type, value_size = 'dict', 2
        elif any(t in ('string', 'str_ptr') for t in val_types) or len(set('int' if t == 'number' else t for t in val_types)) > 1:
            if any(isinstance(v, str) and len(v) >= 58 for v in norm_vals):
                value_type, value_size = 'string', 128
            else:
                value_type, value_size = 'string', 64
        elif any(t == 'float' for t in val_types) or var_name in float_arrays:
            value_type, value_size = 'float', 4
        elif len(val_types) > 0 and all(t == 'bool' for t in val_types):
            value_type, value_size = 'bool', 2
        else:
            value_type, value_size = 'number', 2

        self.parent.current_var_types[var_name] = f'dict:{value_type}'
        var_info = self.data_gen.add_dict(var_name, 0 if has_dstar else raw_count, capacity, key_type, key_size, value_type, value_size)
        if raw_count == 0 and not has_dstar:
            var_info['is_empty_init'] = True
        val_offset = var_info['val_offset']

        const_keys = [k for k in norm_keys if isinstance(k, (str, int))]
        has_dup_keys = len(const_keys) != len(set((type(k), k) for k in const_keys))

        if has_dstar or has_dup_keys:
            self.emit(f"    mov word [{var_info['label']}], 0")
            for k, v in zip(value.keys, value.values):
                if k is None and not isinstance(v, DoubleStarredArg):
                    self._emit_dict_update(var_info, v, dict_var_name=var_name)
                elif isinstance(k, DoubleStarredArg):
                    self._emit_dict_update(var_info, k.value, dict_var_name=var_name)
                elif isinstance(v, DoubleStarredArg):
                    self._emit_dict_update(var_info, v.value, dict_var_name=var_name)
                else:
                    self._generate_dict_assignment(var_info, k, v, dict_var_name=var_name)
            return

        self.emit(f"    mov word [{var_info['label']}], {raw_count}")
        for i in range(raw_count):
            k, v = value.keys[i], value.values[i]
            v_t = self.expr_gen._get_expr_type(v)
            if isinstance(k, (str, int)):
                var_info.setdefault('val_types_map', {})[k] = v_t
                self.parent.dict_key_types.setdefault(var_name, {})[k] = v_t

            if key_type == 'string':
                k_tag = self._get_dict_key_tag(k)
                self._load_dict_key_str(k, 'si')
                self.emit_lines([
                    f"    mov di, {var_info['label']}",
                    f"    add di, {4 + i * key_size}",
                    f"    mov byte [di+58], {k_tag}"
                ])
                self.emit_strcpy(prefix="copy_dict_k")
            else:
                self.expr_gen._generate_value_to_reg(k, 'ax')
                self.emit_lines([f"    mov bx, {var_info['label']}", f"    add bx, {4 + i * key_size}", "    mov [bx], ax"])

            if value_type == 'dict':
                uid = self.parent.get_new_label_id()
                inner_name = f"_inner_dict_{var_name}_{i}_{uid}"
                if isinstance(v, DictLiteral):
                    self.generate_dict_literal_assignment(inner_name, v)
                    in_info = self.data_gen.get_variable(inner_name)
                elif isinstance(v, Variable):
                    in_info = self.data_gen.get_variable(v.name)
                    inner_name = v.name
                else:
                    in_info = None
                if in_info:
                    if isinstance(k, (str, int)):
                        var_info.setdefault('nested_dicts', {})[k] = inner_name
                        self.parent.nested_dicts.setdefault(var_name, {})[k] = inner_name
                    if 'inner_dict_template' not in var_info:
                        var_info['inner_dict_template'] = in_info
                        var_info['inner_template'] = in_info
                    self.emit_lines([
                        f"    mov bx, {var_info['label']}",
                        f"    add bx, {val_offset + i * 2}",
                        f"    mov word [bx], {in_info['label']}"
                    ])
            elif value_type == 'string':
                slot_lines = [f"    mov di, {var_info['label']}", f"    add di, {val_offset + i * value_size}"]
                self._emit_tagged_slot_write(slot_lines, v, copy_prefix="copy_dict_v", elem_size=value_size)
            elif value_type == 'float':
                self.expr_gen._load_float_operand(v, 'dx:ax')
                self.emit_lines([
                    f"    mov bx, {var_info['label']}",
                    f"    add bx, {val_offset + i * value_size}",
                    "    mov [bx], ax",
                    "    mov [bx+2], dx"
                ])
            else:
                self.expr_gen._generate_value_to_reg(v, 'ax')
                self.emit_lines([f"    mov bx, {var_info['label']}", f"    add bx, {val_offset + i * value_size}", "    mov [bx], ax"])

    def emit_copy_string_array_result(self, var_name: str, src_ptr_expr: str = 'si'):
        """Copies a runtime string array (2-byte count + N*64-byte strings) into a newly allocated array variable."""
        self.parent.current_var_types[var_name] = 'array'
        var_info = self.data_gen.add_array(var_name, self.MAX_SPLIT_ITEMS, 'string', 64)
        copy_id = self.parent.copy_loop_counter
        self.parent.copy_loop_counter += 1

        if src_ptr_expr == 'si':
            self.emit_lines([
                "    mov cx, [si]",
                f"    mov [{var_info['label']}], cx",
                f"    mov byte [{var_info['label']}+2], 0",
                "    cmp cx, 0",
                f"    je skip_arr_copy_{copy_id}",
                "    add si, 2",
                f"    mov di, {var_info['label']}+2"
            ])
        else:
            self.emit_lines([
                f"    mov cx, [{src_ptr_expr}]",
                f"    mov [{var_info['label']}], cx",
                f"    mov byte [{var_info['label']}+2], 0",
                "    cmp cx, 0",
                f"    je skip_arr_copy_{copy_id}",
                f"    mov si, {src_ptr_expr}+2",
                f"    mov di, {var_info['label']}+2"
            ])

        self.emit_lines([
            f"copy_arr_loop_{copy_id}:",
            "    push cx\n    push si\n    push di\n    mov cx, 64\n    rep movsb",
            "    pop di\n    add di, 64\n    pop si\n    add si, 64\n    pop cx",
            f"    loop copy_arr_loop_{copy_id}",
            f"skip_arr_copy_{copy_id}:"
        ])

    def emit_copy_sequence_var(self, dest_var_name: str, src_info: dict, target_type: str = None) -> dict:
        seq_t = target_type or src_info.get('type', 'array')
        elem_type = src_info.get('element_type', 'number')
        elem_size = src_info.get('element_size', 2)
        cap = max(16, src_info.get('capacity', 16))
        self.parent.current_var_types[dest_var_name] = seq_t
        if seq_t == 'tuple':
            dst_info = self.data_gen.add_tuple(dest_var_name, src_info.get('length', 0), elem_type, elem_size)
        elif seq_t == 'set':
            dst_info = self.data_gen.add_set(dest_var_name, src_info.get('length', 0), elem_type, elem_size)
        elif seq_t == 'frozenset':
            dst_info = self.data_gen.add_frozenset(dest_var_name, src_info.get('length', 0), elem_type, elem_size)
        else:
            dst_info = self.data_gen.add_array(dest_var_name, src_info.get('length', 0), elem_type, elem_size)
        dst_info['capacity'] = max(dst_info.get('capacity', 16), cap)
        if src_info.get('element_types'):
            dst_info['element_types'] = list(src_info['element_types'])
            self.parent.mixed_element_types[dest_var_name] = list(src_info['element_types'])
        if src_info.get('inner_var_names'):
            dst_info['inner_var_names'] = list(src_info['inner_var_names'])
            self.parent.nested_arrays[dest_var_name] = list(src_info['inner_var_names'])
        if src_info.get('inner_template'):
            dst_info['inner_template'] = src_info['inner_template']

        if seq_t in ('set', 'frozenset') and src_info.get('type') not in ('set', 'frozenset'):
            self.emit(f"    mov word [{dst_info['label']}], 0")
            self._emit_set_update_from_seq_info(dst_info, src_info)
            return dst_info

        uid = self.parent.get_new_label_id()
        src_lbl = src_info['label']
        dst_lbl = dst_info['label']
        self.emit_lines([
            f"    mov cx, [{src_lbl}]",
            f"    mov [{dst_lbl}], cx",
            "    or cx, cx",
            f"    jz .cp_seq_done_{uid}",
            "    mov ax, cx",
            f"    mov bx, {elem_size}",
            "    mul bx",
            "    mov cx, ax",
            f"    mov si, {src_lbl}+2",
            f"    mov di, {dst_lbl}+2",
            "    push es",
            "    push ds",
            "    pop es",
            "    rep movsb",
            "    pop es",
            f".cp_seq_done_{uid}:"
        ])
        return dst_info

    def emit_copy_dict_var(self, dest_var_name: str, src_info: dict) -> dict:
        cnt = src_info.get('count', 0)
        cap = src_info.get('capacity', 16)
        k_type = src_info.get('key_type', 'string')
        k_size = src_info.get('key_size', 64)
        v_type = src_info.get('value_type', 'number')
        v_size = src_info.get('value_size', 2)
        self.parent.current_var_types[dest_var_name] = f'dict:{v_type}'
        dst_info = self.data_gen.add_dict(dest_var_name, cnt, cap, k_type, k_size, v_type, v_size)
        if src_info.get('val_types_map'):
            dst_info['val_types_map'] = dict(src_info['val_types_map'])
            self.parent.dict_key_types[dest_var_name] = dict(src_info['val_types_map'])
        if src_info.get('nested_dicts'):
            dst_info['nested_dicts'] = dict(src_info['nested_dicts'])
            self.parent.nested_dicts[dest_var_name] = dict(src_info['nested_dicts'])
        if src_info.get('inner_dict_template'):
            dst_info['inner_dict_template'] = src_info['inner_dict_template']

        total_bytes = 4 + cap * k_size + cap * v_size
        src_lbl = src_info['label']
        dst_lbl = dst_info['label']
        self.emit_lines([
            f"    mov cx, {total_bytes}",
            f"    mov si, {src_lbl}",
            f"    mov di, {dst_lbl}",
            "    push es",
            "    push ds",
            "    pop es",
            "    rep movsb",
            "    pop es"
        ])
        return dst_info

    def generate_sequence_concat(self, left, right, dest_var_name: str = None, target_reg: str = 'ax') -> dict:
        left_info = self.expr_gen._materialize_temp_collection(left)
        right_info = self.expr_gen._materialize_temp_collection(right)
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_seq_concat_{uid}"

        seq_t = 'tuple' if (left_info.get('type') == 'tuple' and right_info.get('type') == 'tuple') else 'array'
        lt, ls = left_info.get('element_type', 'number'), left_info.get('element_size', 2)
        rt, rs = right_info.get('element_type', 'number'), right_info.get('element_size', 2)
        if lt != rt or ls != rs:
            if {lt, rt} <= {'number', 'int'}:
                elem_type, elem_size = 'number', 2
            elif 128 in (ls, rs):
                elem_type, elem_size = 'string', 128
            else:
                elem_type, elem_size = 'string', 64
        else:
            elem_type, elem_size = lt, ls

        est_len = left_info.get('length', 8) + right_info.get('length', 8)
        self.parent.current_var_types[res_name] = seq_t
        if seq_t == 'tuple':
            dst_info = self.data_gen.add_tuple(res_name, est_len, elem_type, elem_size)
        else:
            dst_info = self.data_gen.add_array(res_name, est_len, elem_type, elem_size)

        if left_info.get('element_types') is not None and right_info.get('element_types') is not None:
            combined_types = list(left_info['element_types']) + list(right_info['element_types'])
            dst_info['element_types'] = combined_types
            self.parent.mixed_element_types[res_name] = combined_types

        if dst_info['label'] in (left_info['label'], right_info['label']):
            tmp_name = f"_seq_concat_tmp_{uid}"
            tmp_info = self.data_gen.add_array(tmp_name, est_len, elem_type, elem_size)
            self.emit(f"    mov word [{tmp_info['label']}], 0")
            self._emit_append_all_from_seq(tmp_info, left_info)
            self._emit_append_all_from_seq(tmp_info, right_info)
            self.emit_copy_sequence_var(res_name, tmp_info, target_type=seq_t)
        else:
            self.emit(f"    mov word [{dst_info['label']}], 0")
            self._emit_append_all_from_seq(dst_info, left_info)
            self._emit_append_all_from_seq(dst_info, right_info)

        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {dst_info['label']}")
        return dst_info

    def _emit_append_all_from_seq(self, dst_info: dict, src_info: dict):
        uid = self.parent.get_new_label_id()
        src_lbl = src_info['label']
        src_type = src_info.get('element_type', 'number')
        src_size = src_info.get('element_size', 2)
        self.emit_lines([
            f"    mov cx, [{src_lbl}]",
            "    or cx, cx",
            f"    jz .app_all_done_{uid}",
            f"    mov si, {src_lbl}+2",
            f".app_all_lp_{uid}:"
        ])
        self._emit_append_raw_element_from_si(dst_info, src_type, src_size)
        self.emit_lines([
            f"    add si, {src_size}",
            "    dec cx",
            f"    jnz .app_all_lp_{uid}",
            f".app_all_done_{uid}:"
        ])

    def generate_sequence_repeat(self, seq_node, count_node, dest_var_name: str = None, target_reg: str = 'ax') -> dict:
        src_info = self.expr_gen._materialize_temp_collection(seq_node)
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_seq_rep_{uid}"
        seq_t = src_info.get('type', 'array')
        elem_type = src_info.get('element_type', 'number')
        elem_size = src_info.get('element_size', 2)
        est_mult = count_node if (isinstance(count_node, int) and not isinstance(count_node, bool) and count_node > 0) else 8
        est_len = max(16, src_info.get('length', 4) * est_mult)

        self.parent.current_var_types[res_name] = seq_t
        if seq_t == 'tuple':
            dst_info = self.data_gen.add_tuple(res_name, est_len, elem_type, elem_size)
        else:
            dst_info = self.data_gen.add_array(res_name, est_len, elem_type, elem_size)

        if isinstance(count_node, int) and not isinstance(count_node, bool) and src_info.get('element_types'):
            rep_types = list(src_info['element_types']) * max(0, count_node)
            dst_info['element_types'] = rep_types
            self.parent.mixed_element_types[res_name] = rep_types

        work_info = dst_info
        if dst_info['label'] == src_info['label']:
            work_info = self.data_gen.add_array(f"_seq_rep_tmp_{uid}", est_len, elem_type, elem_size)

        self.emit(f"    mov word [{work_info['label']}], 0")
        self.expr_gen._generate_value_to_reg(count_node, 'dx')
        self.emit_lines([
            "    cmp dx, 0",
            f"    jle .seq_rep_done_{uid}",
            f".seq_rep_outer_{uid}:",
            "    push dx"
        ])
        self._emit_append_all_from_seq(work_info, src_info)
        self.emit_lines([
            "    pop dx",
            "    dec dx",
            f"    jnz .seq_rep_outer_{uid}",
            f".seq_rep_done_{uid}:"
        ])
        if work_info is not dst_info:
            self.emit_copy_sequence_var(res_name, work_info, target_type=seq_t)

        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {dst_info['label']}")
        return dst_info

    def _generate_string_slice(self, slice_expr: SliceExpr, dest_var_name: str = None, target_reg: str = 'ax'):
        uid = self.parent.get_new_label_id()
        self.used_functions.add('len_string')
        src_ptr_v = self.data_gen.get_variable(f"__str_sl_src_{uid}", 'str_ptr', 2)
        v_len = self.data_gen.get_variable(f"__str_sl_len_{uid}", 'number', 2)
        v_cur = self.data_gen.get_variable(f"__str_sl_cur_{uid}", 'number', 2)
        v_end = self.data_gen.get_variable(f"__str_sl_end_{uid}", 'number', 2)
        v_stp = self.data_gen.get_variable(f"__str_sl_stp_{uid}", 'number', 2)

        res_name = dest_var_name or f"_str_slice_buf_{uid}"
        self.parent.current_var_types[res_name] = 'string'
        dst_info = self.data_gen.get_variable(res_name, var_type='string')
        dst_lbl = f"var_{dst_info['id']}"
        dst_info['label'] = dst_lbl

        obj_arg = slice_expr.object
        if isinstance(obj_arg, str) and (
            obj_arg in self.parent.variables
            or obj_arg in self.parent.current_var_types
            or (self.parent.current_function and f"{self.parent.current_function}_{obj_arg}" in self.parent.variables)
        ):
            obj_arg = Variable(obj_arg)

        self.expr_gen._load_string_arg(obj_arg, 'si')
        self.emit_lines([
            f"    mov [var_{src_ptr_v['id']}], si",
            "    call len_string",
            f"    mov [var_{v_len['id']}], cx"
        ])
        self._emit_slice_bounds_calc(slice_expr, v_len, v_cur, v_end, v_stp, uid)

        self.emit_lines([
            f"    mov di, {dst_lbl}",
            f".ssl_loop_{uid}:",
            f"    mov ax, [var_{v_stp['id']}]",
            "    cmp ax, 0",
            f"    jl .ssl_chk_neg_{uid}",
            f"    mov bx, [var_{v_cur['id']}]",
            f"    cmp bx, [var_{v_end['id']}]",
            f"    jge .ssl_done_{uid}",
            f"    jmp .ssl_body_{uid}",
            f".ssl_chk_neg_{uid}:",
            f"    mov bx, [var_{v_cur['id']}]",
            f"    cmp bx, [var_{v_end['id']}]",
            f"    jle .ssl_done_{uid}",
            f".ssl_body_{uid}:",
            f"    mov si, [var_{src_ptr_v['id']}]",
            "    add si, bx",
            "    mov al, [si]",
            "    mov [di], al",
            "    inc di",
            f"    mov ax, [var_{v_stp['id']}]",
            f"    add [var_{v_cur['id']}], ax",
            f"    jmp .ssl_loop_{uid}",
            f".ssl_done_{uid}:",
            "    mov byte [di], 0"
        ])
        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {dst_lbl}")
        return dst_info

    def _generate_slice_assignment(self, slice_expr: SliceExpr, value):
        arr_name = slice_expr.object.name if isinstance(slice_expr.object, Variable) else slice_expr.object
        arr_info = self.data_gen.get_variable(arr_name)
        if arr_info.get('type') == 'tuple' or arr_name in self.parent.tuples:
            self.parent._emit_runtime_raise(11, "TypeError: 'tuple' object does not support item assignment")
            return
        uid = self.parent.get_new_label_id()
        if slice_expr.start is not None:
            pre_sl = SliceExpr(object=slice_expr.object, start=0, stop=slice_expr.start, step=1)
            pre_info = self.generate_slice(pre_sl, dest_var_name=f"_sl_asgn_pre_{uid}", target_reg='none')
        else:
            pre_info = None

        if isinstance(value, ArrayLiteral) and len(value.elements) == 0:
            mid_info = None
        else:
            mid_info = self.materialize_iterable_to_sequence(value, target_type='array')

        if slice_expr.stop is not None:
            suf_sl = SliceExpr(object=slice_expr.object, start=slice_expr.stop, stop=None, step=1)
            suf_info = self.generate_slice(suf_sl, dest_var_name=f"_sl_asgn_suf_{uid}", target_reg='none')
        else:
            suf_info = None

        self.emit(f"    mov word [{arr_info['label']}], 0")
        if pre_info is not None:
            self._emit_append_all_from_seq(arr_info, pre_info)
        if mid_info is not None:
            self._emit_append_all_from_seq(arr_info, mid_info)
        if suf_info is not None:
            self._emit_append_all_from_seq(arr_info, suf_info)

    def generate_range_creation(self, var_name: str, args: list, target_reg: str = 'ax') -> dict:
        if len(args) == 1:
            start_arg, stop_arg, step_arg = 0, args[0], 1
        elif len(args) == 2:
            start_arg, stop_arg, step_arg = args[0], args[1], 1
        else:
            start_arg, stop_arg, step_arg = args[0], args[1], args[2]

        is_dyn = not all(isinstance(x, int) and not isinstance(x, bool) for x in (start_arg, stop_arg, step_arg))
        s_const = start_arg if (isinstance(start_arg, int) and not isinstance(start_arg, bool)) else 0
        e_const = stop_arg if (isinstance(stop_arg, int) and not isinstance(stop_arg, bool)) else 0
        st_const = step_arg if (isinstance(step_arg, int) and not isinstance(step_arg, bool)) else 1

        self.parent.current_var_types[var_name] = 'range'
        r_info = self.data_gen.add_range(var_name, s_const, e_const, st_const, is_dynamic=is_dyn)
        lbl = r_info['label']

        self.expr_gen._generate_value_to_reg(start_arg, 'ax')
        self.emit(f"    mov [{lbl}], ax")
        self.expr_gen._generate_value_to_reg(stop_arg, 'ax')
        self.emit(f"    mov [{lbl}+2], ax")
        self.expr_gen._generate_value_to_reg(step_arg, 'ax')
        uid = self.parent.get_new_label_id()
        self.emit_lines([
            f"    mov [{lbl}+4], ax",
            "    cmp ax, 0",
            f"    jne .rng_stp_ok_{uid}"
        ])
        self.parent._emit_runtime_raise(10, "ValueError: range() arg 3 must not be zero")
        self.emit(f".rng_stp_ok_{uid}:")
        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {lbl}")
        return r_info

    def _emit_range_len(self, r_info: dict, target_reg: str = 'ax'):
        lbl = r_info['label']
        uid = self.parent.get_new_label_id()
        self.emit_lines([
            f"    mov ax, [{lbl}]",
            f"    mov bx, [{lbl}+2]",
            f"    mov cx, [{lbl}+4]",
            "    cmp cx, 0",
            f"    jl .rng_len_neg_{uid}",
            "    cmp ax, bx",
            f"    jge .rng_len_zero_{uid}",
            "    sub bx, ax",
            "    mov ax, bx",
            "    add ax, cx",
            "    dec ax",
            "    cwd",
            "    idiv cx",
            f"    jmp .rng_len_done_{uid}",
            f".rng_len_neg_{uid}:",
            "    cmp ax, bx",
            f"    jle .rng_len_zero_{uid}",
            "    sub ax, bx",
            "    neg cx",
            "    add ax, cx",
            "    dec ax",
            "    cwd",
            "    idiv cx",
            f"    jmp .rng_len_done_{uid}",
            f".rng_len_zero_{uid}:",
            "    xor ax, ax",
            f".rng_len_done_{uid}:"
        ])
        if target_reg != 'ax':
            self.emit(f"    mov {target_reg}, ax")

    def generate_range_in_check(self, item_node, r_info: dict, target_reg: str = 'ax', negate: bool = False):
        uid = self.parent.get_new_label_id()
        lbl = r_info['label']
        self.expr_gen._generate_value_to_reg(item_node, 'bx')
        self.emit_lines([
            f"    mov ax, [{lbl}]",
            f"    mov dx, [{lbl}+2]",
            f"    mov cx, [{lbl}+4]",
            "    cmp cx, 0",
            f"    jl .rng_in_neg_{uid}",
            "    cmp bx, ax",
            f"    jl .rng_in_no_{uid}",
            "    cmp bx, dx",
            f"    jge .rng_in_no_{uid}",
            "    sub bx, ax",
            "    mov ax, bx",
            "    cwd",
            "    idiv cx",
            "    or dx, dx",
            f"    jnz .rng_in_no_{uid}",
            f"    jmp .rng_in_yes_{uid}",
            f".rng_in_neg_{uid}:",
            "    cmp bx, ax",
            f"    jg .rng_in_no_{uid}",
            "    cmp bx, dx",
            f"    jle .rng_in_no_{uid}",
            "    sub ax, bx",
            "    neg cx",
            "    cwd",
            "    idiv cx",
            "    or dx, dx",
            f"    jnz .rng_in_no_{uid}",
            f".rng_in_yes_{uid}:",
            f"    mov ax, {0 if negate else 1}",
            f"    jmp .rng_in_done_{uid}",
            f".rng_in_no_{uid}:",
            f"    mov ax, {1 if negate else 0}",
            f".rng_in_done_{uid}:"
        ])
        if target_reg != 'ax':
            self.emit(f"    mov {target_reg}, ax")

    def generate_range_equality(self, r1_info: dict, r2_info: dict, target_reg: str = 'ax', negate: bool = False):
        uid = self.parent.get_new_label_id()
        self._emit_range_len(r1_info, 'ax')
        self.emit("    push ax")
        self._emit_range_len(r2_info, 'bx')
        self.emit_lines([
            "    pop ax",
            "    cmp ax, bx",
            f"    jne .rng_eq_no_{uid}",
            "    or ax, ax",
            f"    jz .rng_eq_yes_{uid}",
            f"    mov cx, [{r1_info['label']}]",
            f"    cmp cx, [{r2_info['label']}]",
            f"    jne .rng_eq_no_{uid}",
            "    cmp ax, 1",
            f"    je .rng_eq_yes_{uid}",
            f"    mov cx, [{r1_info['label']}+4]",
            f"    cmp cx, [{r2_info['label']}+4]",
            f"    jne .rng_eq_no_{uid}",
            f".rng_eq_yes_{uid}:",
            f"    mov ax, {0 if negate else 1}",
            f"    jmp .rng_eq_done_{uid}",
            f".rng_eq_no_{uid}:",
            f"    mov ax, {1 if negate else 0}",
            f".rng_eq_done_{uid}:"
        ])
        if target_reg != 'ax':
            self.emit(f"    mov {target_reg}, ax")

    def materialize_iterable_to_sequence(self, iterable_node, dest_var_name: str = None, target_type: str = 'array') -> dict:
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_mat_seq_{uid}"

        if iterable_node is None:
            self.parent.current_var_types[res_name] = target_type
            if target_type == 'tuple':
                info = self.data_gen.add_tuple(res_name, 0, 'number', 2)
            elif target_type == 'set':
                info = self.data_gen.add_set(res_name, 0, 'number', 2)
                info['is_empty_init'] = True
            elif target_type == 'frozenset':
                info = self.data_gen.add_frozenset(res_name, 0, 'number', 2)
            else:
                info = self.data_gen.add_array(res_name, 0, 'number', 2)
                info['is_empty_init'] = True
                info['element_types'] = []
            self.emit(f"    mov word [{info['label']}], 0")
            return info

        if isinstance(iterable_node, (ArrayLiteral, TupleLiteral, SetLiteral)):
            if target_type == 'tuple':
                self.generate_tuple_literal_assignment(res_name, TupleLiteral(iterable_node.elements))
            elif target_type in ('set', 'frozenset'):
                self.generate_set_literal_assignment(res_name, SetLiteral(iterable_node.elements, is_frozen=(target_type == 'frozenset')))
            else:
                self.generate_array_literal_assignment(res_name, ArrayLiteral(iterable_node.elements))
            return self.data_gen.get_variable(res_name)

        if isinstance(iterable_node, FunctionCall) and iterable_node.module is None and iterable_node.function == 'range':
            r_tmp = self.generate_range_creation(f"_tmp_rng_{uid}", iterable_node.args, target_reg='none')
            return self._materialize_range_info_to_seq(r_tmp, res_name, target_type)

        src_info = self._resolve_collection_var_info(iterable_node)
        if src_info is not None:
            st = src_info.get('type')
            if st == 'range':
                return self._materialize_range_info_to_seq(src_info, res_name, target_type)
            if st in ('array', 'tuple', 'set', 'frozenset'):
                return self.emit_copy_sequence_var(res_name, src_info, target_type=target_type)
            if st == 'dict':
                keys_info = self._emit_dict_keys_to_seq(src_info, f"_dict_k_tmp_{uid}")
                return self.emit_copy_sequence_var(res_name, keys_info, target_type=target_type)

        if isinstance(iterable_node, ListComp):
            comp_copy = ListComp(element=iterable_node.element, clauses=iterable_node.clauses, comp_type=('list' if target_type == 'array' else target_type))
            return self.generate_list_comp(comp_copy, dest_var_name=res_name, target_reg='none')
        if isinstance(iterable_node, SliceExpr) and self.expr_gen._get_expr_type(iterable_node) not in ('string', 'str_ptr'):
            sl_info = self.generate_slice(iterable_node, dest_var_name=f"_sl_mat_{uid}", target_reg='none')
            return self.emit_copy_sequence_var(res_name, sl_info, target_type=target_type)
        if isinstance(iterable_node, MethodCallExpr):
            if self.parent.string_gen.is_string_method_call(iterable_node):
                if iterable_node.method_name in ('split', 'rsplit', 'splitlines'):
                    mc_info = self.parent.string_gen.generate_split_to_var(f"_mc_mat_{uid}", iterable_node)
                    return self.emit_copy_sequence_var(res_name, mc_info, target_type=target_type)
                elif iterable_node.method_name in ('partition', 'rpartition'):
                    mc_info = self.parent.string_gen.generate_partition_to_var(f"_mc_mat_{uid}", iterable_node, target_reg='none')
                    return self.emit_copy_sequence_var(res_name, mc_info, target_type=target_type)
            else:
                mc_info = self.generate_collection_method_call(iterable_node, target_reg='ax', dest_var_name=f"_mc_mat_{uid}")
                if isinstance(mc_info, dict) and 'label' in mc_info:
                    return self.emit_copy_sequence_var(res_name, mc_info, target_type=target_type)
        if isinstance(iterable_node, FunctionCall):
            fc_info = self.expr_gen._materialize_temp_collection(iterable_node)
            if isinstance(fc_info, dict) and 'label' in fc_info:
                return self.emit_copy_sequence_var(res_name, fc_info, target_type=target_type)

        it_type = self.expr_gen._get_expr_type(iterable_node)
        if it_type in ('string', 'str_ptr', 'char') or isinstance(iterable_node, str):
            self.parent.current_var_types[res_name] = target_type
            if target_type == 'tuple':
                dst_info = self.data_gen.add_tuple(res_name, 32, 'string', 64)
            elif target_type == 'set':
                dst_info = self.data_gen.add_set(res_name, 32, 'string', 64)
            elif target_type == 'frozenset':
                dst_info = self.data_gen.add_frozenset(res_name, 32, 'string', 64)
            else:
                dst_info = self.data_gen.add_array(res_name, 32, 'string', 64)
            self.emit(f"    mov word [{dst_info['label']}], 0")
            self.expr_gen._load_string_arg(iterable_node, 'si')
            ch_buf = self.data_gen.get_variable(f"__ch_str_{uid}", 'string')
            self.emit_lines([
                f".str_mat_lp_{uid}:",
                "    mov al, [si]",
                "    or al, al",
                f"    jz .str_mat_done_{uid}",
                "    push si"
            ])
            if target_type in ('set', 'frozenset'):
                self.emit_lines([
                    f"    mov [var_{ch_buf['id']}], al",
                    f"    mov byte [var_{ch_buf['id']}+1], 0"
                ])
                self._emit_set_add_item(dst_info, Variable(f"__ch_str_{uid}"))
            else:
                self.emit_lines([
                    f"    mov bx, [{dst_info['label']}]",
                    f"    inc word [{dst_info['label']}]",
                    "    shl bx, 6",
                    f"    mov di, {dst_info['label']}+2",
                    "    add di, bx",
                    "    mov [di], al",
                    "    mov byte [di+1], 0",
                    "    mov byte [di+58], 0"
                ])
            self.emit_lines([
                "    pop si",
                "    inc si",
                f"    jmp .str_mat_lp_{uid}",
                f".str_mat_done_{uid}:"
            ])
            return dst_info

        fb_info = self.expr_gen._materialize_temp_collection(iterable_node)
        return self.emit_copy_sequence_var(res_name, fb_info, target_type=target_type)

    def _materialize_range_info_to_seq(self, r_info: dict, res_name: str, target_type: str = 'array') -> dict:
        uid = self.parent.get_new_label_id()
        self.parent.current_var_types[res_name] = target_type
        if target_type == 'tuple':
            dst_info = self.data_gen.add_tuple(res_name, 64, 'number', 2)
        elif target_type == 'set':
            dst_info = self.data_gen.add_set(res_name, 64, 'number', 2)
        elif target_type == 'frozenset':
            dst_info = self.data_gen.add_frozenset(res_name, 64, 'number', 2)
        else:
            dst_info = self.data_gen.add_array(res_name, 64, 'number', 2)

        r_lbl = r_info['label']
        d_lbl = dst_info['label']
        self.emit_lines([
            f"    mov word [{d_lbl}], 0",
            f"    mov ax, [{r_lbl}]",
            f"    mov dx, [{r_lbl}+2]",
            f"    mov cx, [{r_lbl}+4]",
            f"    mov di, {d_lbl}+2",
            f".rng_mat_lp_{uid}:",
            "    cmp cx, 0",
            f"    jl .rng_mat_neg_{uid}",
            "    cmp ax, dx",
            f"    jge .rng_mat_done_{uid}",
            f"    jmp .rng_mat_put_{uid}",
            f".rng_mat_neg_{uid}:",
            "    cmp ax, dx",
            f"    jle .rng_mat_done_{uid}",
            f".rng_mat_put_{uid}:",
            "    mov [di], ax",
            "    add di, 2",
            f"    inc word [{d_lbl}]",
            "    add ax, cx",
            f"    jmp .rng_mat_lp_{uid}",
            f".rng_mat_done_{uid}:"
        ])
        return dst_info

    def _emit_list_extend(self, arr_info: dict, iterable_node):
        src_info = self.materialize_iterable_to_sequence(iterable_node, target_type='array')
        if arr_info.get('is_empty_init'):
            arr_info['element_type'] = src_info.get('element_type', 'number')
            arr_info['element_size'] = src_info.get('element_size', 2)
            if src_info.get('inner_template'):
                arr_info['inner_template'] = src_info['inner_template']
            arr_info['is_empty_init'] = False
        if arr_info.get('element_types') is not None and src_info.get('element_types') is not None:
            arr_info['element_types'].extend(src_info['element_types'])
        self._emit_append_all_from_seq(arr_info, src_info)

    def _emit_list_remove(self, arr_info: dict, item_node):
        uid = self.parent.get_new_label_id()
        self._emit_find_element_in_seq(arr_info, item_node)
        self.emit_lines([
            "    cmp bx, 0",
            f"    jge .lrem_found_{uid}"
        ])
        self.parent._emit_runtime_raise(10, "ValueError: list.remove(x): x not in list")
        self.emit(f".lrem_found_{uid}:")
        self._emit_remove_at_bx(arr_info)

    def _emit_list_index(self, seq_info: dict, args: list, target_reg: str = 'ax'):
        uid = self.parent.get_new_label_id()
        item_node = args[0]
        start_node = args[1] if len(args) >= 2 else None
        end_node = args[2] if len(args) >= 3 else None
        self._emit_find_element_in_seq(seq_info, item_node, start_node, end_node)
        self.emit_lines([
            "    cmp bx, 0",
            f"    jge .lidx_found_{uid}"
        ])
        is_tup = seq_info.get('type') == 'tuple'
        msg = "ValueError: tuple.index(x): x not in tuple" if is_tup else "ValueError: list.index(x): x is not in list"
        self.parent._emit_runtime_raise(10, msg)
        self.emit(f".lidx_found_{uid}:")
        if target_reg != 'bx':
            self.emit(f"    mov {target_reg}, bx")

    def _emit_sort_user_key_cmp(self, func_name: str, elem_type: str, elem_size: int, no_swap_lbl: str, uid: int):
        params = self.parent.user_functions.get(func_name, [])
        if not params:
            return
        old_fn = self.parent.current_function
        self.parent.current_function = func_name
        sem = getattr(self.parent, 'semantic_analyzer', None)
        p_type = sem.get_param_type(func_name, params[0]) if sem else ('str_ptr' if elem_size in (64, 128) else 'number')
        p_info = self.data_gen.get_variable(params[0], p_type, 2)
        self.parent.current_function = old_fn
        ret_t = self.parent.user_function_types.get(func_name, 'int')

        self.emit_lines(["    push si", "    push di"])
        if elem_size in (64, 128):
            self.emit(f"    mov [var_{p_info['id']}], si")
        else:
            self.emit_lines(["    mov ax, [si]", f"    mov [var_{p_info['id']}], ax"])
        self.emit(f"    call user_func_{func_name}")
        if ret_t in ('string', 'str_ptr'):
            k1_buf = self.data_gen.get_variable(f"__srt_k1_{uid}", 'string')
            self.emit_lines(["    mov si, ax"])
            self.emit_strcpy(dst_di=f"var_{k1_buf['id']}", prefix=f"srt_k1_{uid}")
            self.emit_lines(["    pop di", "    pop si", "    push si", "    push di"])
            if elem_size in (64, 128):
                self.emit(f"    mov [var_{p_info['id']}], di")
            else:
                self.emit_lines(["    mov ax, [di]", f"    mov [var_{p_info['id']}], ax"])
            self.emit(f"    call user_func_{func_name}")
            self.used_functions.add('strcmp_lex')
            self.emit_lines([
                "    mov di, ax",
                f"    mov si, var_{k1_buf['id']}",
                "    call strcmp_lex",
                "    pop di",
                "    pop si",
                "    cmp ax, 0",
                f"    jle {no_swap_lbl}"
            ])
        else:
            v_k1 = self.data_gen.get_variable(f"__srt_k1w_{uid}", 'number', 2)
            self.emit_lines([
                f"    mov [var_{v_k1['id']}], ax",
                "    pop di",
                "    pop si",
                "    push si",
                "    push di"
            ])
            if elem_size in (64, 128):
                self.emit(f"    mov [var_{p_info['id']}], di")
            else:
                self.emit_lines(["    mov ax, [di]", f"    mov [var_{p_info['id']}], ax"])
            self.emit_lines([
                f"    call user_func_{func_name}",
                "    pop di",
                "    pop si",
                f"    cmp [var_{v_k1['id']}], ax",
                f"    jle {no_swap_lbl}"
            ])

    def _emit_set_add_item(self, set_info: dict, item_node):
        self._upgrade_empty_seq_info(set_info, item_node)
        uid = self.parent.get_new_label_id()
        self._emit_find_element_in_seq(set_info, item_node)
        self.emit_lines([
            "    cmp bx, 0",
            f"    jge .sadd_exists_{uid}"
        ])
        self._emit_list_append(set_info, item_node)
        self.emit(f".sadd_exists_{uid}:")

    def _emit_set_update_iterable(self, set_info: dict, iterable_node):
        src_info = self.materialize_iterable_to_sequence(iterable_node, target_type='array')
        self._emit_set_update_from_seq_info(set_info, src_info)

    def _emit_set_remove(self, set_info: dict, item_node, raise_on_missing: bool = True):
        uid = self.parent.get_new_label_id()
        self._emit_find_element_in_seq(set_info, item_node)
        self.emit_lines([
            "    cmp bx, 0",
            f"    jge .srem_found_{uid}"
        ])
        if raise_on_missing:
            self.parent._emit_runtime_raise(9, "KeyError: item not in set")
        else:
            self.emit(f"    jmp .srem_done_{uid}")
        self.emit(f".srem_found_{uid}:")
        self._emit_remove_at_bx(set_info)
        self.emit(f".srem_done_{uid}:")

    def _emit_set_pop(self, set_info: dict, target_reg: str = 'ax'):
        uid = self.parent.get_new_label_id()
        lbl = set_info['label']
        self.emit_lines([
            f"    cmp word [{lbl}], 0",
            f"    jg .spop_ok_{uid}"
        ])
        self.parent._emit_runtime_raise(9, "KeyError: 'pop from an empty set'")
        self.emit(f".spop_ok_{uid}:")
        self._emit_list_pop(set_info, [0], target_reg=target_reg)

    def _emit_dict_find_key(self, dict_info: dict, key_node, uid: int):
        """Searches dict_info for key_node. Sets bx = index (0..count-1) if found, or bx = -1 if not found."""
        label = dict_info['label']
        key_type = dict_info.get('key_type', 'string')
        key_size = dict_info.get('key_size', 64)

        if key_type == 'number':
            self.expr_gen._generate_value_to_reg(key_node, 'dx')
            self.emit_lines([
                f"    mov cx, [{label}]",
                "    or cx, cx",
                f"    jz .dfk_nf_{uid}",
                f"    mov di, {label}+4",
                "    xor bx, bx",
                f".dfk_lp_{uid}:",
                "    cmp [di], dx",
                f"    je .dfk_ok_{uid}",
                f"    add di, {key_size}",
                "    inc bx",
                "    dec cx",
                f"    jnz .dfk_lp_{uid}",
                f"    jmp .dfk_nf_{uid}"
            ])
        else:
            self._load_dict_key_str(key_node, 'dx')
            self.used_functions.add('strcmp_lex')
            self.emit_lines([
                f"    mov cx, [{label}]",
                "    or cx, cx",
                f"    jz .dfk_nf_{uid}",
                f"    mov di, {label}+4",
                "    xor bx, bx",
                f".dfk_lp_{uid}:",
                "    mov si, dx",
                "    call strcmp_lex",
                f"    je .dfk_ok_{uid}",
                f"    add di, {key_size}",
                "    inc bx",
                "    dec cx",
                f"    jnz .dfk_lp_{uid}",
                f"    jmp .dfk_nf_{uid}"
            ])
        self.emit_lines([
            f".dfk_nf_{uid}:",
            "    mov bx, -1",
            f".dfk_ok_{uid}:"
        ])

    def _emit_dict_del_key(self, dict_info: dict, key_node):
        uid = self.parent.get_new_label_id()
        self._emit_dict_find_key(dict_info, key_node, uid)
        self.emit_lines([
            "    cmp bx, 0",
            f"    jge .ddel_ok_{uid}"
        ])
        self.parent._emit_runtime_raise(9, "KeyError: key not found")
        self.emit(f".ddel_ok_{uid}:")
        self._emit_dict_remove_at_bx(dict_info)

    def _emit_dict_items_to_seq(self, dict_info: dict, dest_var_name: str = None) -> dict:
        """Creates an array of 2-element tuples (key, value) from dict_info."""
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_dict_items_{uid}"
        cap = min(16, dict_info.get('capacity', 16))
        self.parent.current_var_types[res_name] = 'array'
        dst_info = self.data_gen.add_array(res_name, cap, 'tuple', 2)
        dst_info['source_dict_info'] = dict_info

        k_type = dict_info.get('key_type', 'string')
        k_size = dict_info.get('key_size', 64)
        v_type = dict_info.get('value_type', 'number')
        v_size = dict_info.get('value_size', 2)
        v_off = dict_info['val_offset']
        d_lbl = dict_info['label']
        r_lbl = dst_info['label']

        inner_names = []
        inner_template = None
        for idx in range(cap):
            t_name = f"_ditem_tup_{uid}_{idx}"
            t_info = self.data_gen.add_tuple(t_name, 2, 'string', 64)
            t_info['element_types'] = [k_type, v_type]
            if inner_template is None:
                inner_template = t_info
            inner_names.append(t_name)
            self.emit_lines([
                f"    mov word [{t_info['label']}], 2",
                f"    mov word [{r_lbl}+{2 + idx * 2}], {t_info['label']}"
            ])
        dst_info['inner_var_names'] = inner_names
        dst_info['inner_template'] = inner_template
        self.parent.nested_arrays[res_name] = inner_names

        v_i = self.data_gen.get_variable(f"__ditm_i_{uid}", 'number', 2)
        self.emit_lines([
            f"    mov ax, [{d_lbl}]",
            f"    mov [{r_lbl}], ax",
            f"    mov word [var_{v_i['id']}], 0",
            f".ditm_lp_{uid}:",
            f"    mov bx, [var_{v_i['id']}]",
            f"    cmp bx, [{d_lbl}]",
            f"    jge .ditm_dn_{uid}",
            "    shl bx, 1",
            f"    mov si, {r_lbl}+2",
            "    add si, bx",
            "    mov di, [si]",
            "    mov word [di], 2",
            "    add di, 2",
            "    push di"
        ])
        if k_size in (64, 128):
            k_shift = 7 if k_size == 128 else 6
            self.emit_lines([
                f"    mov ax, [var_{v_i['id']}]",
                f"    shl ax, {k_shift}",
                f"    mov si, {d_lbl}+4",
                "    add si, ax",
                "    pop di",
                "    push di",
                "    mov cx, 64",
                "    push es",
                "    push ds",
                "    pop es",
                "    rep movsb",
                "    pop es"
            ])
        else:
            self.used_functions.add('int_to_string')
            self.data_gen.require_str_buffer()
            self.emit_lines([
                f"    mov bx, [var_{v_i['id']}]",
                "    shl bx, 1",
                f"    mov si, {d_lbl}+4",
                "    add si, bx",
                "    mov ax, [si]",
                "    mov di, str_buffer_temp",
                "    push ax",
                "    call int_to_string",
                "    pop ax",
                "    pop di",
                "    push di",
                "    mov byte [di+58], 1",
                "    mov [di+60], ax",
                "    mov si, str_buffer_temp"
            ])
            self.emit_strcpy(prefix=f"ditm_k_{uid}")

        self.emit_lines([
            "    pop di",
            "    add di, 64"
        ])
        if v_size in (64, 128):
            v_shift = 7 if v_size == 128 else 6
            self.emit_lines([
                f"    mov ax, [var_{v_i['id']}]",
                f"    shl ax, {v_shift}",
                f"    mov si, {d_lbl}+{v_off}",
                "    add si, ax",
                "    mov cx, 64",
                "    push es",
                "    push ds",
                "    pop es",
                "    rep movsb",
                "    pop es"
            ])
        elif v_size == 4:
            self.used_functions.add('float_to_string')
            self.data_gen.require_str_buffer()
            self.emit_lines([
                f"    mov bx, [var_{v_i['id']}]",
                "    shl bx, 2",
                f"    mov si, {d_lbl}+{v_off}",
                "    add si, bx",
                "    mov ax, [si]",
                "    mov dx, [si+2]",
                "    mov byte [di+58], 3",
                "    mov [di+60], ax",
                "    mov [di+62], dx",
                "    push di",
                "    call float_to_string",
                "    pop di"
            ])
            self.emit_strcpy(prefix=f"ditm_vf_{uid}")
        else:
            self.used_functions.add('int_to_string')
            self.data_gen.require_str_buffer()
            self.emit_lines([
                f"    mov bx, [var_{v_i['id']}]",
                "    shl bx, 1",
                f"    mov si, {d_lbl}+{v_off}",
                "    add si, bx",
                "    mov ax, [si]",
                "    mov byte [di+58], 1",
                "    mov [di+60], ax",
                "    push di",
                "    mov di, str_buffer_temp",
                "    call int_to_string",
                "    pop di",
                "    mov si, str_buffer_temp"
            ])
            self.emit_strcpy(prefix=f"ditm_vw_{uid}")

        self.emit_lines([
            f"    inc word [var_{v_i['id']}]",
            f"    jmp .ditm_lp_{uid}",
            f".ditm_dn_{uid}:"
        ])
        return dst_info

    def generate_dict_from_call(self, args: list, dest_var_name: str = None, target_reg: str = 'ax') -> dict:
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_dict_call_{uid}"

        if not args:
            self.generate_dict_literal_assignment(res_name, DictLiteral(keys=[], values=[]))
            info = self.data_gen.get_variable(res_name)
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, {info['label']}")
            return info

        if all(isinstance(a, KeywordArgument) for a in args):
            keys = [a.name for a in args]
            vals = [a.value for a in args]
            self.generate_dict_literal_assignment(res_name, DictLiteral(keys=keys, values=vals))
            info = self.data_gen.get_variable(res_name)
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, {info['label']}")
            return info

        arg0 = args[0]
        if isinstance(arg0, DictLiteral):
            self.generate_dict_literal_assignment(res_name, arg0)
            info = self.data_gen.get_variable(res_name)
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, {info['label']}")
            return info

        if isinstance(arg0, (ArrayLiteral, TupleLiteral)) and all(isinstance(el, (ArrayLiteral, TupleLiteral)) and len(el.elements) == 2 for el in arg0.elements):
            keys = [el.elements[0] for el in arg0.elements]
            vals = [el.elements[1] for el in arg0.elements]
            self.generate_dict_literal_assignment(res_name, DictLiteral(keys=keys, values=vals))
            info = self.data_gen.get_variable(res_name)
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, {info['label']}")
            return info

        src_info = self._resolve_collection_var_info(arg0)
        if src_info:
            if src_info.get('type') == 'dict':
                info = self.emit_copy_dict_var(res_name, src_info)
                if target_reg != 'none':
                    self.emit(f"    mov {target_reg}, {info['label']}")
                return info
            if src_info.get('type') in ('array', 'tuple') and src_info.get('inner_var_names'):
                keys = []
                vals = []
                for in_name in src_info['inner_var_names']:
                    keys.append(ArrayAccess(array=in_name, index=0))
                    vals.append(ArrayAccess(array=in_name, index=1))
                self.generate_dict_literal_assignment(res_name, DictLiteral(keys=keys, values=vals))
                info = self.data_gen.get_variable(res_name)
                if target_reg != 'none':
                    self.emit(f"    mov {target_reg}, {info['label']}")
                return info

        self.generate_dict_literal_assignment(res_name, DictLiteral(keys=[], values=[]))
        info = self.data_gen.get_variable(res_name)
        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {info['label']}")
        return info

    def is_collection_method_call(self, call: MethodCallExpr) -> bool:
        if call.method_name not in self.COLLECTION_METHODS:
            return False
        if isinstance(call.object, (ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral, ListComp, DictComp)):
            return True
        info = self._resolve_collection_var_info(call.object)
        if info and info.get('type') in ('array', 'tuple', 'dict', 'set', 'frozenset', 'range'):
            return True
        return False

    def generate_collection_method_call(self, call: MethodCallExpr, target_reg: str = 'ax', dest_var_name: str = None, is_statement: bool = False):
        m_name = call.method_name
        obj_info = self._resolve_collection_var_info(call.object)
        if obj_info is None:
            obj_info = self.expr_gen._materialize_temp_collection(call.object)
        if obj_info is None:
            return None

        c_type = obj_info.get('type')
        obj_var_name = call.object.name if isinstance(call.object, Variable) else (call.object if isinstance(call.object, str) else None)

        if (c_type == 'frozenset' or (obj_var_name and obj_var_name in self.parent.frozensets)) and m_name in (
            'add', 'remove', 'discard', 'pop', 'clear', 'update',
            'intersection_update', 'difference_update', 'symmetric_difference_update'
        ):
            self.parent._emit_runtime_raise(13, f"AttributeError: 'frozenset' object has no attribute '{m_name}'")
            return None

        if (c_type == 'tuple' or (obj_var_name and obj_var_name in self.parent.tuples)) and m_name in (
            'append', 'insert', 'extend', 'remove', 'pop', 'clear', 'reverse', 'sort'
        ):
            self.parent._emit_runtime_raise(13, f"AttributeError: 'tuple' object has no attribute '{m_name}'")
            return None

        if c_type == 'dict':
            if m_name == 'clear':
                self.emit(f"    mov word [{obj_info['label']}], 0")
                return None
            if m_name == 'copy':
                uid = self.parent.get_new_label_id()
                d_name = dest_var_name or f"_dict_cp_{uid}"
                cp_info = self.emit_copy_dict_var(d_name, obj_info)
                if target_reg != 'none':
                    self.emit(f"    mov {target_reg}, {cp_info['label']}")
                return cp_info
            if m_name == 'get':
                self._emit_dict_get(obj_info, call.args, target_reg=target_reg)
                return None
            if m_name == 'pop':
                self._emit_dict_pop(obj_info, call.args, target_reg=target_reg)
                return None
            if m_name == 'update':
                if call.args:
                    if all(isinstance(a, KeywordArgument) for a in call.args):
                        for kw in call.args:
                            self._generate_dict_assignment(obj_info, kw.name, kw.value, dict_var_name=obj_var_name)
                    else:
                        self._emit_dict_update(obj_info, call.args[0], dict_var_name=obj_var_name)
                return None
            if m_name == 'keys':
                k_info = self._emit_dict_keys_to_seq(obj_info, dest_var_name=dest_var_name)
                if target_reg != 'none':
                    self.emit(f"    mov {target_reg}, {k_info['label']}")
                return k_info
            if m_name == 'values':
                v_info = self._emit_dict_values_to_seq(obj_info, dest_var_name=dest_var_name)
                if target_reg != 'none':
                    self.emit(f"    mov {target_reg}, {v_info['label']}")
                return v_info
            if m_name == 'items':
                it_info = self._emit_dict_items_to_seq(obj_info, dest_var_name=dest_var_name)
                if target_reg != 'none':
                    self.emit(f"    mov {target_reg}, {it_info['label']}")
                return it_info

        if c_type in ('set', 'frozenset'):
            if m_name == 'add':
                self._emit_set_add_item(obj_info, call.args[0])
                return None
            if m_name == 'remove':
                self._emit_set_remove(obj_info, call.args[0], raise_on_missing=True)
                return None
            if m_name == 'discard':
                self._emit_set_remove(obj_info, call.args[0], raise_on_missing=False)
                return None
            if m_name == 'pop':
                self._emit_set_pop(obj_info, target_reg=target_reg)
                return None
            if m_name == 'clear':
                self.emit(f"    mov word [{obj_info['label']}], 0")
                return None
            if m_name == 'copy':
                uid = self.parent.get_new_label_id()
                d_name = dest_var_name or f"_set_cp_{uid}"
                cp_info = self.emit_copy_sequence_var(d_name, obj_info, target_type=c_type)
                if target_reg != 'none':
                    self.emit(f"    mov {target_reg}, {cp_info['label']}")
                return cp_info
            if m_name in ('union', 'intersection', 'difference', 'symmetric_difference'):
                cur_info = obj_info
                for idx, arg in enumerate(call.args):
                    is_last = (idx == len(call.args) - 1)
                    cur_info = self.generate_set_binary_op(
                        cur_info, m_name, arg,
                        dest_var_name=(dest_var_name if is_last else None),
                        target_reg=(target_reg if is_last else 'none'),
                        in_place=False
                    )
                return cur_info
            if m_name in ('update', 'intersection_update', 'difference_update', 'symmetric_difference_update'):
                for arg in call.args:
                    self.generate_set_binary_op(obj_info, m_name, arg, target_reg='none', in_place=True)
                return obj_info
            if m_name in ('issubset', 'issuperset', 'isdisjoint'):
                self.generate_set_relation(obj_info, m_name, call.args[0], target_reg=target_reg)
                return None

        if c_type == 'range':
            if m_name in ('index', 'count'):
                seq_tmp = self.materialize_iterable_to_sequence(call.object, target_type='tuple')
                if m_name == 'index':
                    self._emit_list_index(seq_tmp, call.args, target_reg=target_reg)
                else:
                    self._emit_list_count(seq_tmp, call.args[0], target_reg=target_reg)
                return None

        if m_name == 'append':
            self._emit_list_append(obj_info, call.args[0])
            return None
        if m_name == 'insert':
            self._emit_list_insert(obj_info, call.args[0], call.args[1])
            return None
        if m_name == 'extend':
            self._emit_list_extend(obj_info, call.args[0])
            return None
        if m_name == 'remove':
            self._emit_list_remove(obj_info, call.args[0])
            return None
        if m_name == 'clear':
            obj_info['element_types'] = []
            self.emit(f"    mov word [{obj_info['label']}], 0")
            return None
        if m_name == 'index':
            self._emit_list_index(obj_info, call.args, target_reg=target_reg)
            return None
        if m_name == 'count':
            self._emit_list_count(obj_info, call.args[0], target_reg=target_reg)
            return None
        if m_name == 'pop':
            self._emit_list_pop(obj_info, call.args, target_reg=target_reg)
            return None
        if m_name == 'reverse':
            self._emit_list_reverse(obj_info)
            return None
        if m_name == 'sort':
            self._emit_list_sort(obj_info, call.args)
            return None
        if m_name == 'copy':
            uid = self.parent.get_new_label_id()
            d_name = dest_var_name or f"_list_cp_{uid}"
            cp_info = self.emit_copy_sequence_var(d_name, obj_info, target_type='array')
            if target_reg != 'none':
                self.emit(f"    mov {target_reg}, {cp_info['label']}")
            return cp_info

        return None

    def _prebind_comp_targets(self, clauses: list):
        """Registers loop target variable types prior to inferring comprehension element/value types."""
        for clause in clauses:
            it_node = clause.iterable
            it_elem_t = 'int'
            if isinstance(it_node, FunctionCall) and it_node.module is None and it_node.function == 'range':
                it_elem_t = 'number'
            elif isinstance(it_node, (ArrayLiteral, TupleLiteral, SetLiteral)):
                et, _ = self._infer_sequence_element_info(it_node.elements)
                it_elem_t = et
            else:
                it_info = self._resolve_collection_var_info(it_node)
                if it_info:
                    if it_info.get('type') == 'dict':
                        it_elem_t = it_info.get('key_type', 'string')
                    elif it_info.get('type') == 'range':
                        it_elem_t = 'number'
                    else:
                        it_elem_t = it_info.get('element_type', 'number')
                elif isinstance(it_node, MethodCallExpr) and it_node.method_name in ('keys', 'values', 'items'):
                    d_info = self._resolve_collection_var_info(it_node.object)
                    if d_info and d_info.get('type') == 'dict':
                        if it_node.method_name == 'keys':
                            it_elem_t = d_info.get('key_type', 'string')
                        elif it_node.method_name == 'values':
                            it_elem_t = d_info.get('value_type', 'number')
                        elif it_node.method_name == 'items':
                            if isinstance(clause.target, (list, tuple, TupleLiteral, ArrayLiteral)):
                                t_list = clause.target.elements if hasattr(clause.target, 'elements') else clause.target
                                if len(t_list) >= 2:
                                    k_n = t_list[0].name if isinstance(t_list[0], Variable) else str(t_list[0])
                                    v_n = t_list[1].name if isinstance(t_list[1], Variable) else str(t_list[1])
                                    kt = d_info.get('key_type', 'string')
                                    vt = d_info.get('value_type', 'number')
                                    self.parent.current_var_types[k_n] = kt
                                    self.data_gen.get_variable(k_n, var_type=kt, size=(64 if kt == 'string' else 2))
                                    self.parent.current_var_types[v_n] = vt
                                    self.data_gen.get_variable(v_n, var_type=vt, size=(64 if vt == 'string' else (4 if vt == 'float' else 2)))
                                    continue
            if isinstance(clause.target, Variable):
                self.parent.current_var_types[clause.target.name] = it_elem_t
                self.data_gen.get_variable(clause.target.name, var_type=it_elem_t, size=(64 if it_elem_t == 'string' else (4 if it_elem_t == 'float' else 2)))
            elif isinstance(clause.target, str):
                self.parent.current_var_types[clause.target] = it_elem_t
                self.data_gen.get_variable(clause.target, var_type=it_elem_t, size=(64 if it_elem_t == 'string' else (4 if it_elem_t == 'float' else 2)))

    def generate_list_comp(self, comp: ListComp, dest_var_name: str = None, target_reg: str = 'ax') -> dict:
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_list_comp_{uid}"
        c_type = getattr(comp, 'comp_type', 'list')
        seq_t = {'list': 'array', 'tuple': 'tuple', 'set': 'set', 'frozenset': 'frozenset'}.get(c_type, 'array')

        self._prebind_comp_targets(comp.clauses)
        elem_type, elem_size = self._infer_sequence_element_info([comp.element])

        self.parent.current_var_types[res_name] = seq_t
        if seq_t == 'tuple':
            dst_info = self.data_gen.add_tuple(res_name, 32, elem_type, elem_size)
        elif seq_t == 'set':
            dst_info = self.data_gen.add_set(res_name, 32, elem_type, elem_size)
        elif seq_t == 'frozenset':
            dst_info = self.data_gen.add_frozenset(res_name, 32, elem_type, elem_size)
        else:
            dst_info = self.data_gen.add_array(res_name, 32, elem_type, elem_size)

        work_info = dst_info
        for cl in comp.clauses:
            if isinstance(cl.iterable, Variable) and cl.iterable.name == res_name:
                work_info = self.data_gen.add_array(f"_comp_work_{uid}", 32, elem_type, elem_size)
                break

        self.emit(f"    mov word [{work_info['label']}], 0")

        def emit_inner():
            if seq_t in ('set', 'frozenset'):
                self._emit_set_add_item(work_info, comp.element)
            else:
                self._emit_list_append(work_info, comp.element)

        self._emit_comp_clause_chain(comp.clauses, 0, emit_inner)

        if work_info is not dst_info:
            self.emit_copy_sequence_var(res_name, work_info, target_type=seq_t)

        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {dst_info['label']}")
        return dst_info

    def generate_dict_comp(self, comp: DictComp, dest_var_name: str = None, target_reg: str = 'ax') -> dict:
        uid = self.parent.get_new_label_id()
        res_name = dest_var_name or f"_dict_comp_{uid}"

        self._prebind_comp_targets(comp.clauses)
        k_t = self.expr_gen._get_expr_type(comp.key)
        v_t = self.expr_gen._get_expr_type(comp.value)
        key_type, key_size = ('number', 2) if k_t in ('int', 'number') else ('string', 64)
        if v_t in ('string', 'str_ptr'):
            val_type, val_size = 'string', 64
        elif v_t == 'float':
            val_type, val_size = 'float', 4
        elif v_t == 'bool':
            val_type, val_size = 'bool', 2
        else:
            val_type, val_size = 'number', 2

        self.parent.current_var_types[res_name] = f'dict:{val_type}'
        dst_info = self.data_gen.add_dict(res_name, 0, 32, key_type, key_size, val_type, val_size)

        work_info = dst_info
        for cl in comp.clauses:
            it_v = cl.iterable.object if isinstance(cl.iterable, MethodCallExpr) else cl.iterable
            if isinstance(it_v, Variable) and it_v.name == res_name:
                work_info = self.data_gen.add_dict(f"_dcomp_work_{uid}", 0, 32, key_type, key_size, val_type, val_size)
                break

        self.emit(f"    mov word [{work_info['label']}], 0")

        def emit_inner():
            self._generate_dict_assignment(work_info, comp.key, comp.value, dict_var_name=res_name)

        self._emit_comp_clause_chain(comp.clauses, 0, emit_inner)

        if work_info is not dst_info:
            self.emit_copy_dict_var(res_name, work_info)

        if target_reg != 'none':
            self.emit(f"    mov {target_reg}, {dst_info['label']}")
        return dst_info

    def _emit_comp_clause_chain(self, clauses: list, idx: int, inner_callback):
        if idx >= len(clauses):
            inner_callback()
            return
        clause = clauses[idx]
        uid = self.parent.get_new_label_id()
        skip_lbl = f".comp_skip_{uid}"

        def run_clause_body():
            for cond in (clause.conditions or []):
                self.cond_gen.generate_condition_check(cond, skip_lbl)
            self._emit_comp_clause_chain(clauses, idx + 1, inner_callback)
            if clause.conditions:
                self.emit(f"{skip_lbl}:")

        self.stmt_gen._emit_for_loop_with_callback(clause.target, clause.iterable, run_clause_body)

    def generate_del_item(self, target_node):
        if isinstance(target_node, SliceExpr):
            arr_name = target_node.object.name if isinstance(target_node.object, Variable) else target_node.object
            arr_info = self.data_gen.get_variable(arr_name)
            if arr_info.get('type') == 'tuple' or arr_name in self.parent.tuples:
                self.parent._emit_runtime_raise(11, "TypeError: 'tuple' object doesn't support item deletion")
                return
            if target_node.step is None or (isinstance(target_node.step, int) and target_node.step == 1):
                self._generate_slice_assignment(target_node, ArrayLiteral(elements=[]))
                return
            uid = self.parent.get_new_label_id()
            v_len = self.data_gen.get_variable(f"__dsl_len_{uid}", 'number', 2)
            v_cur = self.data_gen.get_variable(f"__dsl_cur_{uid}", 'number', 2)
            v_end = self.data_gen.get_variable(f"__dsl_end_{uid}", 'number', 2)
            v_stp = self.data_gen.get_variable(f"__dsl_stp_{uid}", 'number', 2)
            del_set = self.data_gen.add_set(f"_dsl_idx_set_{uid}", 32, 'number', 2)
            self.emit_lines([
                f"    mov ax, [{arr_info['label']}]",
                f"    mov [var_{v_len['id']}], ax",
                f"    mov word [{del_set['label']}], 0"
            ])
            self._emit_slice_bounds_calc(target_node, v_len, v_cur, v_end, v_stp, uid)
            self.emit_lines([
                f".dsl_mk_lp_{uid}:",
                f"    mov ax, [var_{v_stp['id']}]",
                "    cmp ax, 0",
                f"    jl .dsl_mk_neg_{uid}",
                f"    mov bx, [var_{v_cur['id']}]",
                f"    cmp bx, [var_{v_end['id']}]",
                f"    jge .dsl_mk_dn_{uid}",
                f"    jmp .dsl_mk_add_{uid}",
                f".dsl_mk_neg_{uid}:",
                f"    mov bx, [var_{v_cur['id']}]",
                f"    cmp bx, [var_{v_end['id']}]",
                f"    jle .dsl_mk_dn_{uid}",
                f".dsl_mk_add_{uid}:"
            ])
            self._emit_list_append(del_set, Variable(f"__dsl_cur_{uid}"))
            self.emit_lines([
                f"    mov ax, [var_{v_stp['id']}]",
                f"    add [var_{v_cur['id']}], ax",
                f"    jmp .dsl_mk_lp_{uid}",
                f".dsl_mk_dn_{uid}:"
            ])
            elem_type = arr_info.get('element_type', 'number')
            elem_size = arr_info.get('element_size', 2)
            tmp_arr = self.data_gen.add_array(f"_dsl_keep_{uid}", 32, elem_type, elem_size)
            v_i = self.data_gen.get_variable(f"__dsl_i_{uid}", 'number', 2)
            self.emit_lines([
                f"    mov word [{tmp_arr['label']}], 0",
                f"    mov word [var_{v_i['id']}], 0",
                f".dsl_kp_lp_{uid}:",
                f"    mov bx, [var_{v_i['id']}]",
                f"    cmp bx, [{arr_info['label']}]",
                f"    jge .dsl_kp_dn_{uid}"
            ])
            self._emit_find_element_in_seq(del_set, Variable(f"__dsl_i_{uid}"))
            self.emit_lines([
                "    cmp bx, 0",
                f"    jge .dsl_kp_nx_{uid}",
                f"    mov bx, [var_{v_i['id']}]",
                "    mov ax, bx",
                f"    mov cx, {elem_size}",
                "    mul cx",
                f"    mov si, {arr_info['label']}+2",
                "    add si, ax"
            ])
            self._emit_append_raw_element_from_si(tmp_arr, elem_type, elem_size)
            self.emit_lines([
                f".dsl_kp_nx_{uid}:",
                f"    inc word [var_{v_i['id']}]",
                f"    jmp .dsl_kp_lp_{uid}",
                f".dsl_kp_dn_{uid}:"
            ])
            self.emit_copy_sequence_var(arr_name, tmp_arr, target_type='array')
            return

        if isinstance(target_node, ArrayAccess):
            if isinstance(target_node.array, ArrayAccess) or (isinstance(target_node.array, str) and '[' in target_node.array):
                in_info = self._resolve_collection_var_info(target_node.array)
                if in_info:
                    if in_info.get('type') == 'dict':
                        self._emit_dict_del_key(in_info, target_node.index)
                        return
                    if in_info.get('type') == 'tuple':
                        self.parent._emit_runtime_raise(11, "TypeError: 'tuple' object doesn't support item deletion")
                        return
                    if in_info.get('type') == 'array':
                        self._emit_list_pop(in_info, [target_node.index], target_reg='none')
                        return
            c_name = target_node.array.name if isinstance(target_node.array, Variable) else target_node.array
            c_info = self.data_gen.get_variable(c_name)
            if c_info.get('type') == 'tuple' or c_name in self.parent.tuples:
                self.parent._emit_runtime_raise(11, "TypeError: 'tuple' object doesn't support item deletion")
                return
            if c_info.get('type') == 'dict':
                self._emit_dict_del_key(c_info, target_node.index)
                return
            if c_info.get('type') == 'array':
                self._emit_list_pop(c_info, [target_node.index], target_reg='none')
                return

        if isinstance(target_node, Variable):
            self.parent.deleted_vars.add(target_node.name)
        elif isinstance(target_node, str):
            self.parent.deleted_vars.add(target_node)


CollectionGenerator = CollectionEmitter
