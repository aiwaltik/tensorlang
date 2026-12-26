from tensorlang.ast import (
    PrintStatement, BooleanLiteral, FloatLiteral, ComplexLiteral,
    Variable, Expression, StringConcat, FString, FunctionCall, ArrayAccess,
    ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral, StarredArg,
    SliceExpr, ListComp, DictComp, TernaryExpr, MethodCallExpr,
    Condition, LogicalCondition, AttributeAccess
)
from .base_generator import BaseGenerator


class PrintEmitter(BaseGenerator):
    """Generates x86 real-mode assembly for print statements and formatted values."""

    _FLOAT_FUNCS = ('float_print', 'float_to_string', 'int_to_string', 'print_string')
    _FLOAT_COLOR_FUNCS = ('float_to_string', 'int_to_string', 'print_colored')
    _COMPLEX_FUNCS = ('complex_print', 'complex_to_string', 'float_to_string', 'int_to_string', 'print_string')
    _COMPLEX_COLOR_FUNCS = ('complex_to_string', 'float_to_string', 'int_to_string', 'print_colored')

    # ------------------------------------------------------------------
    # Low-level primitive emission helpers
    # ------------------------------------------------------------------

    def _str_func(self, use_color: bool) -> str:
        return "print_colored" if use_color else "print_string"

    def _emit_char(self, ch_literal: str) -> None:
        self.emit_lines([f"    mov al, {ch_literal}", "    call print_char"])
        self.used_functions.add('print_char')

    def _emit_static_str(self, text: str, str_func: str) -> None:
        lbl = self.data_gen.add_string(text)
        self.emit_lines([f"    mov si, {lbl}", f"    call {str_func}"])
        self.used_functions.add(str_func)

    def _emit_bool_branch(
        self,
        str_func: str,
        true_lbl: str,
        done_lbl: str,
        cmp_reg: str = "ax",
    ) -> None:
        t_lbl = self.data_gen.add_string("True")
        f_lbl = self.data_gen.add_string("False")
        self.emit_lines([
            f"    cmp {cmp_reg}, 0",
            f"    jne {true_lbl}",
            f"    mov si, {f_lbl}",
            f"    jmp {done_lbl}",
            f"{true_lbl}:",
            f"    mov si, {t_lbl}",
            f"{done_lbl}:",
            f"    call {str_func}",
        ])
        self.used_functions.add(str_func)

    def _emit_float_from_dx_ax(self, use_color: bool = False) -> None:
        self.data_gen.require_str_buffer()
        if use_color:
            self.emit_lines([
                "    mov di, str_buffer_temp",
                "    call float_to_string",
                "    mov si, str_buffer_temp",
                "    call print_colored",
            ])
            self.used_functions.update(self._FLOAT_COLOR_FUNCS)
        else:
            self.emit("    call float_print")
            self.used_functions.update(self._FLOAT_FUNCS)

    def _emit_int_from_ax(self, use_color: bool = False) -> None:
        if use_color:
            self.data_gen.require_str_buffer()
            self.emit_lines([
                "    mov di, str_buffer_temp",
                "    call int_to_string",
                "    mov si, str_buffer_temp",
                "    call print_colored",
            ])
            self.used_functions.update(['int_to_string', 'print_colored'])
        else:
            self.emit("    call print_number")
            self.used_functions.add('print_number')

    def _emit_complex_from_regs(self, use_color: bool = False) -> None:
        self.data_gen.require_str_buffer()
        if use_color:
            self.emit_lines([
                "    mov di, str_buffer_temp",
                "    call complex_to_string",
                "    mov si, str_buffer_temp",
                "    call print_colored",
            ])
            self.used_functions.update(self._COMPLEX_COLOR_FUNCS)
        else:
            self.emit("    call complex_print")
            self.used_functions.update(self._COMPLEX_FUNCS)

    def _emit_indexed_si(self, load_base_si: str, offset: int, shift: int) -> None:
        self.emit_lines([
            load_base_si,
            f"    add si, {offset}",
            "    mov ax, bx",
            f"    shl ax, {shift}",
            "    add si, ax",
        ])

    def _emit_quoted_slot_string(
        self, str_func: str, noq_lbl: str, done_lbl: str, elem_size: int = 64
    ) -> None:
        tag_off = 122 if elem_size == 128 else 58
        self.emit_lines([
            f"    cmp byte [si+{tag_off}], 0",
            f"    jne {noq_lbl}",
            "    mov al, 0x27",
            "    call print_char",
            f"    call {str_func}",
            "    mov al, 0x27",
            "    call print_char",
            f"    jmp {done_lbl}",
            f"{noq_lbl}:",
            f"    call {str_func}",
            f"{done_lbl}:",
        ])
        self.used_functions.update([str_func, 'print_char'])

    def _emit_comma_loop_step(self, loop_lbl: str, no_comma_lbl: str) -> None:
        self.emit_lines([
            "    pop bx",
            "    pop cx",
            "    inc bx",
            "    cmp bx, cx",
            f"    jge {no_comma_lbl}",
            "    mov al, ','",
            "    call print_char",
            "    mov al, ' '",
            "    call print_char",
            f"    jmp {loop_lbl}",
            f"{no_comma_lbl}:",
        ])

    # ------------------------------------------------------------------
    # Collection printing (sequence, array, tuple, set, range, dict)
    # ------------------------------------------------------------------

    def _generate_print_sequence(
        self,
        var_info,
        open_ch: str,
        close_ch: str,
        prefix: str,
        use_color: bool = False,
        base_ptr_reg: str = None,
    ):
        elem_type = var_info.get('element_type', 'string')
        elem_size = var_info.get('element_size', 64)
        elem_types_list = var_info.get('element_types')

        print_loop_id = self.parent.array_print_counter
        self.parent.array_print_counter += 1
        str_print_func = self._str_func(use_color)

        if base_ptr_reg:
            base_tmp = self.data_gen.get_variable(f"__pseq_base_{print_loop_id}", 'number', 2)
            self.emit(f"    mov [var_{base_tmp['id']}], {base_ptr_reg}")
            len_expr = "[di]"
            load_base_si = f"    mov si, [var_{base_tmp['id']}]"
        else:
            len_expr = f"[{var_info['label']}]"
            load_base_si = f"    mov si, {var_info['label']}"

        self.emit_lines([
            f"    mov al, '{open_ch}'",
            "    call print_char",
            *([f"    mov di, [var_{base_tmp['id']}]"] if base_ptr_reg else []),
            f"    mov cx, {len_expr}",
            "    cmp cx, 0",
            f"    je empty_{prefix}_{print_loop_id}",
            "    mov bx, 0",
            f"print_{prefix}_loop_{print_loop_id}:",
            "    push cx",
            "    push bx",
        ])

        if elem_type in ('array', 'tuple') and var_info.get('inner_template'):
            tmpl = var_info['inner_template']
            in_open, in_close = ('[', ']') if elem_type == 'array' else ('(', ')')
            self._emit_indexed_si(load_base_si, 2, 1)
            self.emit("    mov si, [si]")
            self._generate_print_sequence(
                tmpl, in_open, in_close, f"{prefix}_in_{print_loop_id}",
                use_color=use_color, base_ptr_reg='si'
            )
        elif elem_type == 'string' or elem_size in (64, 128):
            lbl = self.parent.get_new_label_id()
            shift = 7 if elem_size == 128 else 6
            self._emit_indexed_si(load_base_si, 2, shift)
            self._emit_quoted_slot_string(
                str_print_func, f".{prefix}_str_noq_{lbl}", f".{prefix}_str_done_{lbl}", elem_size=elem_size
            )
        elif elem_type == 'bool':
            lbl = self.parent.get_new_label_id()
            self._emit_indexed_si(load_base_si, 2, 1)
            self.emit("    mov ax, [si]")
            self._emit_bool_branch(
                str_print_func, f".{prefix}_bool_true_{lbl}", f".{prefix}_bool_done_{lbl}"
            )
        elif elem_type == 'float':
            self._emit_seq_float_element(load_base_si, prefix, elem_types_list, use_color, str_print_func)
        else:
            self._emit_seq_int_element(load_base_si, prefix, elem_types_list, str_print_func)

        self._emit_comma_loop_step(
            f"print_{prefix}_loop_{print_loop_id}",
            f".no_comma_{prefix}_{print_loop_id}",
        )
        if open_ch == '(':
            self.emit_lines([
                "    cmp cx, 1",
                f"    jne empty_{prefix}_{print_loop_id}",
                "    mov al, ','",
                "    call print_char",
            ])
        self.emit_lines([
            f"empty_{prefix}_{print_loop_id}:",
            f"    mov al, '{close_ch}'",
            "    call print_char",
        ])
        self.used_functions.add('print_char')

    def _emit_seq_float_element(
        self,
        load_base_si: str,
        prefix: str,
        elem_types_list,
        use_color: bool,
        str_print_func: str,
    ) -> None:
        self.data_gen.require_str_buffer()
        has_int = bool(elem_types_list and any(t in ('number', 'int') for t in elem_types_list))
        has_bool = bool(elem_types_list and any(t == 'bool' for t in elem_types_list))
        self._emit_indexed_si(load_base_si, 2, 2)
        if not (has_int or has_bool):
            self.emit_lines(["    mov ax, [si]", "    mov dx, [si+2]"])
            self._emit_float_from_dx_ax(use_color)
            return

        lbl = self.parent.get_new_label_id()
        for idx, et in enumerate(elem_types_list):
            if et in ('number', 'int'):
                self.emit_lines([f"    cmp bx, {idx}", f"    je .{prefix}_print_int_{lbl}"])
            elif et == 'bool':
                self.emit_lines([f"    cmp bx, {idx}", f"    je .{prefix}_print_bool_{lbl}"])

        self.emit_lines(["    mov ax, [si]", "    mov dx, [si+2]"])
        self._emit_float_from_dx_ax(use_color)
        self.emit(f"    jmp .{prefix}_print_done_{lbl}")

        if has_int:
            self.emit_lines([f".{prefix}_print_int_{lbl}:", "    mov ax, [si+2]"])
            self._emit_int_from_ax(use_color)
            self.emit(f"    jmp .{prefix}_print_done_{lbl}")

        if has_bool:
            self.emit_lines([f".{prefix}_print_bool_{lbl}:", "    mov ax, [si+2]"])
            self._emit_bool_branch(
                str_print_func, f".{prefix}_fbool_t_{lbl}", f".{prefix}_fbool_d_{lbl}"
            )

        self.emit(f".{prefix}_print_done_{lbl}:")

    def _emit_seq_int_element(
        self,
        load_base_si: str,
        prefix: str,
        elem_types_list,
        str_print_func: str,
    ) -> None:
        has_bool = bool(elem_types_list and any(t == 'bool' for t in elem_types_list))
        self._emit_indexed_si(load_base_si, 2, 1)
        self.emit("    mov ax, [si]")
        if not has_bool:
            self._emit_int_from_ax(use_color=False)
            return

        lbl = self.parent.get_new_label_id()
        for idx, et in enumerate(elem_types_list):
            if et == 'bool':
                self.emit_lines([f"    cmp bx, {idx}", f"    je .{prefix}_nb_bool_{lbl}"])
        self._emit_int_from_ax(use_color=False)
        self.emit_lines([f"    jmp .{prefix}_nb_done_{lbl}", f".{prefix}_nb_bool_{lbl}:"])
        self._emit_bool_branch(str_print_func, f".{prefix}_nb_t_{lbl}", f".{prefix}_nb_p_{lbl}")
        self.emit(f".{prefix}_nb_done_{lbl}:")

    def _generate_print_array(self, var_info, use_color: bool = False):
        self._generate_print_sequence(var_info, '[', ']', 'arr', use_color)

    def _generate_print_tuple(self, var_info, use_color: bool = False):
        self._generate_print_sequence(var_info, '(', ')', 'tup', use_color)

    def _generate_print_set(self, var_info, use_color: bool = False, is_frozenset: bool = False):
        lbl = self.parent.get_new_label_id()
        str_func = self._str_func(use_color)
        self.used_functions.update([str_func, 'print_char'])
        tag = 'fset' if is_frozenset else 'set'
        empty_lbl = self.data_gen.add_string("frozenset()" if is_frozenset else "set()")
        self.emit_lines([
            f"    cmp word [{var_info['label']}], 0",
            f"    jne .{tag}_nonempty_{lbl}",
            f"    mov si, {empty_lbl}",
            f"    call {str_func}",
            f"    jmp .{tag}_done_{lbl}",
            f".{tag}_nonempty_{lbl}:",
        ])
        if is_frozenset:
            self._emit_static_str("frozenset(", str_func)
        self._generate_print_sequence(var_info, '{', '}', f'{tag}_{lbl}', use_color)
        if is_frozenset:
            self._emit_char("')'")
        self.emit(f".{tag}_done_{lbl}:")

    def _generate_print_range(self, var_info, use_color: bool = False):
        lbl = self.parent.get_new_label_id()
        r_lbl = var_info['label']
        str_func = self._str_func(use_color)
        hdr_lbl = self.data_gen.add_string("range(")
        sep_lbl = self.data_gen.add_string(", ")
        self.used_functions.update([str_func, 'print_number', 'print_char'])
        self.emit_lines([
            f"    mov si, {hdr_lbl}",
            f"    call {str_func}",
            f"    mov ax, [{r_lbl}]",
            "    call print_number",
            f"    mov si, {sep_lbl}",
            f"    call {str_func}",
            f"    mov ax, [{r_lbl}+2]",
            "    call print_number",
            f"    cmp word [{r_lbl}+4], 1",
            f"    je .prng_no_step_{lbl}",
            f"    mov si, {sep_lbl}",
            f"    call {str_func}",
            f"    mov ax, [{r_lbl}+4]",
            "    call print_number",
            f".prng_no_step_{lbl}:",
            "    mov al, ')'",
            "    call print_char",
        ])

    def _generate_print_dict(self, var_info, use_color: bool = False, base_ptr_reg: str = None):
        key_type = var_info.get('key_type', 'string')
        key_size = var_info.get('key_size', 64)
        value_type = var_info.get('value_type', 'number')
        value_size = var_info.get('value_size', 2)
        val_offset = var_info.get('val_offset', 4 + var_info.get('capacity', 16) * key_size)

        print_loop_id = getattr(self.parent, 'array_print_counter', 0)
        self.parent.array_print_counter = print_loop_id + 1
        str_print_func = self._str_func(use_color)

        if base_ptr_reg:
            base_tmp = self.data_gen.get_variable(f"__pdict_base_{print_loop_id}", 'number', 2)
            self.emit(f"    mov [var_{base_tmp['id']}], {base_ptr_reg}")
            load_base_si = f"    mov si, [var_{base_tmp['id']}]"
            load_cx = [load_base_si, "    mov cx, [si]"]
        else:
            load_base_si = f"    mov si, {var_info['label']}"
            load_cx = [f"    mov cx, [{var_info['label']}]"]

        self.emit_lines([
            "    mov al, '{'",
            "    call print_char",
            *load_cx,
            "    cmp cx, 0",
            f"    je empty_dict_{print_loop_id}",
            "    mov bx, 0",
            f"print_dict_loop_{print_loop_id}:",
            "    push cx",
            "    push bx",
        ])

        if key_type == 'string' or key_size in (64, 128):
            k_shift = 7 if key_size == 128 else 6
            self._emit_indexed_si(load_base_si, 4, k_shift)
            self.emit_lines([
                "    mov al, 0x27",
                "    call print_char",
                f"    call {str_print_func}",
                "    mov al, 0x27",
                "    call print_char",
            ])
            self.used_functions.update([str_print_func, 'print_char'])
        else:
            self._emit_indexed_si(load_base_si, 4, 1)
            self.emit("    mov ax, [si]")
            self._emit_int_from_ax(use_color=False)

        self.emit_lines([
            "    mov al, ':'",
            "    call print_char",
            "    mov al, ' '",
            "    call print_char",
        ])

        if value_type == 'dict' and var_info.get('inner_template'):
            self._emit_indexed_si(load_base_si, val_offset, 1)
            self.emit("    mov si, [si]")
            self._generate_print_dict(var_info['inner_template'], use_color=use_color, base_ptr_reg='si')
        elif value_type == 'string' or value_size in (64, 128):
            lbl = self.parent.get_new_label_id()
            v_shift = 7 if value_size == 128 else 6
            self._emit_indexed_si(load_base_si, val_offset, v_shift)
            self._emit_quoted_slot_string(
                str_print_func, f".dict_val_noq_{lbl}", f".dict_val_done_{lbl}", elem_size=value_size
            )
        elif value_type == 'float':
            self._emit_indexed_si(load_base_si, val_offset, 2)
            self.emit_lines(["    mov ax, [si]", "    mov dx, [si+2]"])
            self._emit_float_from_dx_ax(use_color=False)
        elif value_type == 'bool':
            lbl = self.parent.get_new_label_id()
            self._emit_indexed_si(load_base_si, val_offset, 1)
            self.emit("    mov ax, [si]")
            self._emit_bool_branch(
                str_print_func, f".dict_bool_true_{lbl}", f".dict_bool_done_{lbl}"
            )
        else:
            self._emit_indexed_si(load_base_si, val_offset, 1)
            self.emit("    mov ax, [si]")
            self._emit_int_from_ax(use_color=False)

        self._emit_comma_loop_step(
            f"print_dict_loop_{print_loop_id}",
            f".no_comma_d_{print_loop_id}",
        )
        self.emit_lines([
            f"empty_dict_{print_loop_id}:",
            "    mov al, '}'",
            "    call print_char",
        ])
        self.used_functions.add('print_char')

    def _dispatch_collection_print(self, var_info, col_type: str = None, use_color: bool = False) -> None:
        ct = col_type or var_info.get('type', 'array')
        if ct == 'tuple':
            self._generate_print_tuple(var_info, use_color=use_color)
        elif ct == 'set':
            self._generate_print_set(var_info, use_color=use_color, is_frozenset=False)
        elif ct == 'frozenset':
            self._generate_print_set(var_info, use_color=use_color, is_frozenset=True)
        elif ct == 'range':
            self._generate_print_range(var_info, use_color=use_color)
        elif str(ct).startswith('dict') or ct == 'dict':
            self._generate_print_dict(var_info, use_color=use_color)
        else:
            self._generate_print_array(var_info, use_color=use_color)

    # ------------------------------------------------------------------
    # Scalar, variable, and expression dispatch
    # ------------------------------------------------------------------

    def _emit_bool_var_print(self, var_info, str_func: str):
        lbl = self.parent.get_new_label_id()
        reg = 'al' if var_info.get('size', 2) == 1 else 'ax'
        self.emit(f"    mov {reg}, [var_{var_info['id']}]")
        self._emit_bool_branch(str_func, f".bool_true_{lbl}", f".bool_print_{lbl}", cmp_reg=reg)

    def _emit_typed_call_result(
        self,
        ret_type: str,
        loader_fn,
        str_func: str,
        bool_prefix: str,
    ) -> None:
        target_reg = (
            'si' if ret_type in ('string', 'str_ptr')
            else ('dx:ax:cx:bx' if ret_type == 'complex' else ('dx:ax' if ret_type == 'float' else 'ax'))
        )
        res_reg = loader_fn(target_reg)
        if ret_type in ('string', 'str_ptr'):
            self.emit(f"    call {str_func}")
            self.used_functions.add(str_func)
        elif ret_type == 'complex':
            self._emit_complex_from_regs(use_color=False)
        elif ret_type == 'float':
            self._emit_float_from_dx_ax(use_color=False)
        elif ret_type == 'bool':
            lbl = self.parent.get_new_label_id()
            self._emit_bool_branch(str_func, f".{bool_prefix}_true_{lbl}", f".{bool_prefix}_done_{lbl}")
        elif res_reg == 'dx:ax':
            self.emit("    call print_number32")
            self.used_functions.add('print_number32')
        else:
            self._emit_int_from_ax(use_color=False)

    def _emit_variable_print(self, value: Variable, use_color: bool, str_func: str) -> None:
        if value.name in getattr(self.parent, 'deleted_vars', set()):
            self.parent._emit_runtime_raise(12, f"NameError: name '{value.name}' is not defined")
            return
        if value.name == 'None':
            self._emit_static_str('None', str_func)
            return

        var_info = self.data_gen.get_variable(value.name)
        rt = self.parent.current_var_types.get(value.name)
        if rt in ('unknown', None):
            rt = var_info.get('type', 'number')
        vid = var_info['id']

        if rt == 'bool':
            self._emit_bool_var_print(var_info, str_func)
        elif rt == 'float':
            self.emit_lines([f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]"])
            self._emit_float_from_dx_ax(use_color)
        elif rt == 'complex':
            self.emit_lines([
                f"    mov ax, [var_{vid}]",
                f"    mov dx, [var_{vid}+2]",
                f"    mov bx, [var_{vid}+4]",
                f"    mov cx, [var_{vid}+6]",
            ])
            self._emit_complex_from_regs(use_color)
        elif rt in ('number', 'int') or (rt == 'unknown' and var_info.get('type') == 'number'):
            if var_info.get('size', 1) == 1 and not var_info.get('ever_string'):
                self.emit_lines([f"    mov al, [var_{vid}]", "    xor ah, ah", "    call print_number"])
                self.used_functions.add('print_number')
            elif var_info.get('size', 1) == 4 and var_info.get('is_int32'):
                self.emit_lines([f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]", "    call print_number32"])
                self.used_functions.update(['print_number', 'print_number32'])
            else:
                self.emit_lines([f"    mov ax, [var_{vid}]", "    call print_number"])
                self.used_functions.add('print_number')
            if not use_color:
                self.used_functions.update(['print_number', 'print_number32'])
        elif rt in ('string', 'str') or (rt == 'unknown' and var_info.get('type') == 'string'):
            self.emit_lines([f"    mov si, var_{vid}", "    call print_string"])
            self.used_functions.add('print_string')
        elif rt == 'str_ptr' or (rt == 'unknown' and var_info.get('type') == 'str_ptr'):
            self.emit_lines([f"    mov si, [var_{vid}]", "    call print_string"])
            self.used_functions.add('print_string')
        elif (
            rt in ('array', 'tuple', 'set', 'frozenset', 'range')
            or str(rt).startswith('dict')
            or var_info.get('type') in ('array', 'tuple', 'set', 'frozenset', 'range', 'dict')
        ):
            col_t = rt if rt not in ('unknown', None) else var_info.get('type')
            self._dispatch_collection_print(var_info, col_type=col_t, use_color=use_color)
        elif str(rt).startswith('object:'):
            cls_name = str(rt).split(':', 1)[1]
            str_fn = f"{cls_name}___str__"
            if str_fn in self.parent.user_functions:
                self._generate_single_print_value(
                    FunctionCall(module=None, function=str_fn, args=[value]),
                    use_color=use_color,
                )
            else:
                self._generate_single_print_value(
                    FString(parts=[
                        f"<__main__.{cls_name} object at ",
                        FunctionCall(module=None, function='__format_hex_addr__', args=[value]),
                        ">",
                    ]),
                    use_color=use_color,
                )
        elif var_info.get('type') == 'unknown':
            self.emit_lines([f"    mov si, var_{vid}", "    call print_string"])
            self.used_functions.add('print_string')

    def _emit_array_access_print(self, value: ArrayAccess, use_color: bool, str_func: str) -> None:
        arr_info = self.data_gen.get_variable(value.array) if isinstance(value.array, str) else {}
        if arr_info.get('type') in ('string', 'str_ptr'):
            self.expr_gen.generate_array_access(value, 'ax')
            if use_color:
                self.emit_lines([
                    "    mov di, str_buffer_temp",
                    "    mov [di], al",
                    "    mov byte [di+1], 0",
                    "    mov si, str_buffer_temp",
                    "    call print_colored",
                ])
                self.used_functions.add('print_colored')
            else:
                self.emit("    call print_char")
                self.used_functions.add('print_char')
            return

        elem_type = self.expr_gen._get_expr_type(value)
        if elem_type in ('array', 'tuple') and arr_info.get('inner_template'):
            self.expr_gen.generate_array_access(value, 'si')
            in_open, in_close = ('[', ']') if elem_type == 'array' else ('(', ')')
            self._generate_print_sequence(
                arr_info['inner_template'], in_open, in_close, 'arr_in',
                use_color=use_color, base_ptr_reg='si'
            )
        elif elem_type == 'dict' and (arr_info.get('inner_template') or arr_info.get('inner_dict_template')):
            tmpl = arr_info.get('inner_template') or arr_info.get('inner_dict_template')
            if isinstance(value.index, (str, int)) and arr_info.get('nested_dicts') and value.index in arr_info['nested_dicts']:
                tmpl = self.data_gen.get_variable(arr_info['nested_dicts'][value.index]) or tmpl
            self.expr_gen.generate_array_access(value, 'si')
            self._generate_print_dict(tmpl, use_color=use_color, base_ptr_reg='si')
        elif elem_type == 'float':
            self.data_gen.require_str_buffer()
            self.expr_gen.generate_array_access(value, 'dx:ax')
            elem_types_list = arr_info.get('element_types')
            has_dyn_int = (
                not isinstance(value.index, int)
                and arr_info.get('type') in ('array', 'tuple')
                and elem_types_list
                and any(t in ('number', 'int') for t in elem_types_list)
            )
            if has_dyn_int:
                lbl = self.parent.get_new_label_id()
                for idx, et in enumerate(elem_types_list):
                    if et in ('number', 'int'):
                        self.emit_lines([f"    cmp bx, {idx * 4}", f"    je .arr_acc_pint_{lbl}"])
                self._emit_float_from_dx_ax(use_color)
                self.emit_lines([
                    f"    jmp .arr_acc_pdone_{lbl}",
                    f".arr_acc_pint_{lbl}:",
                    "    mov ax, dx",
                ])
                self._emit_int_from_ax(use_color)
                self.emit(f".arr_acc_pdone_{lbl}:")
            else:
                self._emit_float_from_dx_ax(use_color)
        elif elem_type == 'bool':
            lbl = self.parent.get_new_label_id()
            self.expr_gen.generate_array_access(value, 'ax')
            self._emit_bool_branch(str_func, f".arr_bool_true_{lbl}", f".arr_bool_done_{lbl}")
        elif elem_type in ('number', 'int'):
            if use_color:
                self.data_gen.require_str_buffer()
            self.expr_gen.generate_array_access(value, 'ax')
            self._emit_int_from_ax(use_color)
        else:
            self.expr_gen.generate_array_access(value, 'si')
            self.emit(f"    call {str_func}")
            self.used_functions.add(str_func)

    def _generate_single_print_value(self, value, use_color: bool = None):
        if use_color is None:
            use_color = self.parent.color_mode_active and not isinstance(value, FString)
        str_func = self._str_func(use_color)

        if isinstance(value, TernaryExpr):
            lbl = self.parent.get_new_label_id()
            false_lbl, end_lbl = f".p_tern_f_{lbl}", f".p_tern_e_{lbl}"
            self.parent.cond_gen.generate_condition_check(value.condition, false_lbl)
            self._generate_single_print_value(value.true_expr, use_color=use_color)
            self.emit_lines([f"    jmp {end_lbl}", f"{false_lbl}:"])
            self._generate_single_print_value(value.false_expr, use_color=use_color)
            self.emit(f"{end_lbl}:")
            return

        if isinstance(value, BooleanLiteral) or (isinstance(value, bool) and not isinstance(value, int)):
            b_val = value.value if isinstance(value, BooleanLiteral) else value
            self._emit_static_str('True' if b_val else 'False', str_func)
            return

        if isinstance(value, str):
            self._emit_static_str(value, str_func)
            return

        if isinstance(value, int):
            self.emit(f"    mov ax, {value}")
            self._emit_int_from_ax(use_color)
            return

        if isinstance(value, FloatLiteral):
            self.emit_lines([
                f"    mov ax, {value.value & 0xFFFF} ; float: {value}",
                f"    mov dx, {(value.value >> 16) & 0xFFFF}",
            ])
            self._emit_float_from_dx_ax(use_color)
            return

        if isinstance(value, ComplexLiteral):
            self._emit_static_str(str(value), str_func)
            return

        if isinstance(value, Variable):
            self._emit_variable_print(value, use_color, str_func)
            return

        if isinstance(value, (Condition, LogicalCondition)):
            lbl = self.parent.get_new_label_id()
            self.parent.cond_gen.generate_condition_value(value, 'ax')
            self._emit_bool_branch(str_func, f".cond_print_true_{lbl}", f".cond_print_done_{lbl}")
            return

        if isinstance(value, Expression):
            expr_type = self.expr_gen._get_expr_type(value)
            if expr_type in ('array', 'tuple', 'set', 'frozenset'):
                var_info = self.expr_gen._materialize_temp_collection(value)
                self._dispatch_collection_print(var_info, col_type=expr_type, use_color=use_color)
            elif expr_type == 'string':
                self.expr_gen.generate_string_concat(value)
                self.emit(f"    call {str_func}")
                self.used_functions.add(str_func)
            elif expr_type == 'complex':
                self.data_gen.require_str_buffer()
                self.expr_gen.generate_complex_expression(value)
                self._emit_complex_from_regs(use_color=False)
            elif expr_type == 'float':
                self.data_gen.require_str_buffer()
                self.expr_gen.generate_expression(value)
                self._emit_float_from_dx_ax(use_color=False)
            else:
                self.expr_gen.generate_expression(value, 'ax')
                self._emit_int_from_ax(use_color=False)
            return

        if isinstance(value, StringConcat):
            self.expr_gen.generate_string_concat(value)
            self.emit(f"    call {str_func}")
            self.used_functions.add(str_func)
            return

        if isinstance(value, FString):
            self.expr_gen.generate_fstring(value)
            self.emit("    call print_colored")
            self.used_functions.add('print_colored')
            return

        if isinstance(value, MethodCallExpr):
            ret_type = self.expr_gen._get_expr_type(value)
            if ret_type in ('array', 'tuple', 'set', 'frozenset', 'dict'):
                var_info = self.expr_gen._materialize_temp_collection(value)
                self._dispatch_collection_print(var_info, col_type=ret_type, use_color=use_color)
            else:
                self._emit_typed_call_result(
                    ret_type,
                    lambda reg: self.expr_gen.generate_method_call(value, reg),
                    str_func,
                    'mc_bool',
                )
            return

        if isinstance(value, FunctionCall):
            if value.module is None and value.function == 'range':
                rng_tmp = f"__pr_rng_{self.parent.get_new_label_id()}"
                r_info = self.parent.collection_gen.generate_range_creation(rng_tmp, value.args, target_reg='none')
                self._generate_print_range(r_info, use_color=use_color)
                return
            if value.module is None and value.function in ('list', 'tuple', 'set', 'frozenset', 'dict', 'sorted', 'reversed'):
                var_info = self.expr_gen._materialize_temp_collection(value)
                self._dispatch_collection_print(var_info, use_color=use_color)
                return
            ret_type = self.expr_gen._get_expr_type(value)
            self._emit_typed_call_result(
                ret_type,
                lambda reg: self.expr_gen.generate_function_call(value, reg),
                str_func,
                'fc_bool',
            )
            return

        if isinstance(value, SliceExpr):
            if self.expr_gen._get_expr_type(value) == 'string':
                self.expr_gen._load_string_arg(value, 'si')
                self.emit(f"    call {str_func}")
                self.used_functions.add(str_func)
            else:
                var_info = self.expr_gen._materialize_temp_collection(value)
                self._dispatch_collection_print(var_info, use_color=use_color)
            return

        if isinstance(value, (ArrayLiteral, ListComp, TupleLiteral, SetLiteral, DictLiteral, DictComp)):
            var_info = self.expr_gen._materialize_temp_collection(value)
            col_override = (
                'tuple' if isinstance(value, TupleLiteral)
                else ('set' if isinstance(value, SetLiteral) else ('dict' if isinstance(value, (DictLiteral, DictComp)) else None))
            )
            self._dispatch_collection_print(var_info, col_type=col_override, use_color=use_color)
            return

        if isinstance(value, ArrayAccess):
            self._emit_array_access_print(value, use_color, str_func)
            return

        if isinstance(value, AttributeAccess):
            attr_t = self.expr_gen._get_expr_type(value)
            self._emit_typed_call_result(
                attr_t,
                lambda reg: self.expr_gen.generate_attribute_access(value, reg),
                str_func,
                'attr_bool',
            )
            return

    def _emit_print_sep(self, sep, str_func: str):
        if sep is not None and sep != "":
            if isinstance(sep, str):
                if sep in ('\n', '\\n'):
                    self.emit("    call print_newline")
                    self.used_functions.add('print_newline')
                else:
                    self._emit_static_str(sep, str_func)
            else:
                self._generate_single_print_value(sep)

    def _emit_starred_print(self, star_node: StarredArg, sep, str_func: str):
        inner = star_node.value
        if isinstance(inner, Variable) and inner.name in self.parent.variables:
            seq_name = inner.name
            seq_info = self.data_gen.get_variable(seq_name)
        else:
            seq_info = self.expr_gen._materialize_temp_collection(inner)
            seq_name = f"__pstar_{self.parent.get_new_label_id()}"
            self.parent.variables[seq_name] = seq_info

        lbl = self.parent.get_new_label_id()
        idx_info = self.data_gen.get_variable(f"__pstar_i_{lbl}", 'number', 2)
        seq_lbl = seq_info['label']
        self.emit_lines([
            f"    mov word [var_{idx_info['id']}], 0",
            f".pstar_loop_{lbl}:",
            f"    mov bx, [var_{idx_info['id']}]",
            f"    cmp bx, [{seq_lbl}]",
            f"    jge .pstar_done_{lbl}",
            "    cmp bx, 0",
            f"    je .pstar_nosep_{lbl}",
        ])
        self._emit_print_sep(sep, str_func)
        self.emit(f".pstar_nosep_{lbl}:")
        self._generate_single_print_value(ArrayAccess(seq_name, Variable(f"__pstar_i_{lbl}")))
        self.emit_lines([
            f"    inc word [var_{idx_info['id']}]",
            f"    jmp .pstar_loop_{lbl}",
            f".pstar_done_{lbl}:",
        ])

    def generate_print(self, stmt: PrintStatement):
        values = (
            stmt.values
            if (getattr(stmt, 'values', None) is not None and len(stmt.values) > 0)
            else ([stmt.value] if stmt.value is not None and stmt.value != "" else [])
        )
        str_func = self._str_func(self.parent.color_mode_active)

        for i, val in enumerate(values):
            if i > 0:
                self._emit_print_sep(stmt.sep, str_func)
            if isinstance(val, StarredArg):
                self._emit_starred_print(val, stmt.sep, str_func)
            else:
                self._generate_single_print_value(val)

        self._emit_print_sep(stmt.end, str_func)


PrintGenerator = PrintEmitter
