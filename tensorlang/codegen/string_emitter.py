import re
from typing import Iterable, Optional
from tensorlang.ast import (
    Expression, Variable, MethodCallExpr, FunctionCall, FString,
    TupleLiteral, ArrayLiteral, SliceExpr, KeywordArgument
)
from .base_generator import BaseGenerator


class StringEmitter(BaseGenerator):
    """Modular code generator for runtime x86 string operations, methods, and formatting."""

    STRING_BOOL_METHODS = {
        'startswith', 'endswith',
        'isalpha', 'islower', 'isupper', 'isdigit', 'isnumeric', 'isalnum', 'isspace',
    }
    STRING_STR_METHODS = {
        'lower', 'upper', 'title', 'capitalize', 'swapcase',
        'strip', 'trim', 'lstrip', 'rstrip',
        'ljust', 'rjust', 'center', 'zfill',
        'replace', 'join', 'format',
    }
    STRING_INT_METHODS = {
        'find', 'rfind', 'index', 'rindex', 'count',
    }
    STRING_ARRAY_METHODS = {
        'split', 'rsplit', 'splitlines',
    }
    STRING_TUPLE_METHODS = {
        'partition', 'rpartition',
    }
    ALL_STRING_METHODS = (
        STRING_BOOL_METHODS
        | STRING_STR_METHODS
        | STRING_INT_METHODS
        | STRING_ARRAY_METHODS
        | STRING_TUPLE_METHODS
    )

    _CTYPE_METHODS = {'isalpha', 'isdigit', 'isnumeric', 'isalnum', 'islower', 'isupper', 'isspace'}
    _CASE_METHODS = {'upper', 'lower', 'capitalize', 'title', 'swapcase'}
    _STRIP_ASM_MAP = {
        'strip': 'string_trim',
        'trim': 'string_trim',
        'lstrip': 'string_lstrip',
        'rstrip': 'string_rstrip',
    }
    _PAD_METHODS = {'ljust', 'rjust', 'center', 'zfill'}
    _SEARCH_ASM_MAP = {
        'find': 'string_find',
        'index': 'string_find',
        'rfind': 'string_rfind',
        'rindex': 'string_rfind',
        'count': 'string_count',
    }
    _ALIGN_PAD_FN = {'<': 'string_ljust', '^': 'string_center', '>': 'string_rjust'}

    # ------------------------------------------------------------------
    # Type & dispatch queries
    # ------------------------------------------------------------------

    def get_method_return_type(self, call: MethodCallExpr) -> Optional[str]:
        m = call.method_name
        if m in self.STRING_BOOL_METHODS:
            return 'bool'
        if m in self.STRING_STR_METHODS:
            return 'string'
        if m in self.STRING_INT_METHODS:
            return 'int'
        if m in self.STRING_ARRAY_METHODS:
            return 'array'
        if m in self.STRING_TUPLE_METHODS:
            return 'tuple'
        return None

    def is_string_method_call(self, call: MethodCallExpr) -> bool:
        if call.method_name not in self.ALL_STRING_METHODS:
            return False
        if call.method_name in ('index', 'count') and self.collection_gen.is_collection_method_call(call):
            return False
        return True

    # ------------------------------------------------------------------
    # Low-level register, buffer, and copy helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_none_arg(arg) -> bool:
        return arg is None or (isinstance(arg, Variable) and arg.name == 'None')

    def _resolve_static_str(self, expr) -> Optional[str]:
        if isinstance(expr, str):
            return expr
        if isinstance(expr, Variable):
            return self.data_gen.get_variable(expr.name).get('const_str_val')
        return None

    def _finish_ax_result(self, target_reg: str) -> None:
        if target_reg != 'ax':
            self.emit(f"    mov {target_reg}, ax")

    def _finish_si_result(self, target_reg: str) -> None:
        if target_reg not in ('si', 'ax'):
            self.emit(f"    mov {target_reg}, si")

    def _emit_di_to_si_result(self, target_reg: str = 'si') -> None:
        self.emit_lines(["    mov si, di", "    mov ax, si"])
        self._finish_si_result(target_reg)

    def _emit_buffered_call(
        self,
        asm_fn: str,
        pop_regs: Iterable[str] = (),
        target_reg: str = 'si',
        set_si_from_di: bool = True,
    ) -> None:
        """Allocates a 256-byte str_buffer slot into DI, pops saved registers, and calls `asm_fn`."""
        self.expr_gen.emit_alloc_str_buffer()
        self.emit_lines([
            "    pop di",
            *(f"    pop {reg}" for reg in pop_regs),
            f"    call {asm_fn}",
        ])
        if set_si_from_di:
            self._emit_di_to_si_result(target_reg)
        else:
            self._finish_si_result(target_reg)

    def _emit_inline_append_loop(self, loop_lbl: str, done_lbl: str) -> None:
        """Copies null-terminated string from [SI] to [DI] without writing trailing NUL."""
        self.emit_lines([
            f"{loop_lbl}:",
            "    mov al, [si]",
            "    cmp al, 0",
            f"    je {done_lbl}",
            "    mov [di], al",
            "    inc si",
            "    inc di",
            f"    jmp {loop_lbl}",
            f"{done_lbl}:",
        ])

    def _emit_bounded_copy_loop(self, loop_lbl: str, done_lbl: str, stop_on_nul: bool = False) -> None:
        """Copies at most CX bytes from [SI] to [DI] and NUL-terminates [DI]."""
        nul_check = ["    cmp al, 0", f"    je {done_lbl}"] if stop_on_nul else []
        self.emit_lines([
            "    cmp cx, 0",
            f"    jle {done_lbl}",
            f"{loop_lbl}:",
            "    mov al, [si]",
            *nul_check,
            "    mov [di], al",
            "    inc si",
            "    inc di",
            "    dec cx",
            f"    jnz {loop_lbl}",
            f"{done_lbl}:",
            "    mov byte [di], 0",
        ])

    def _emit_join_sep_append(self, sep_var_id: int, cur_var_id: int, lp_lbl: str, dn_lbl: str) -> None:
        self.emit_lines([f"    mov si, [var_{sep_var_id}]", f"    mov di, [var_{cur_var_id}]"])
        self._emit_inline_append_loop(lp_lbl, dn_lbl)
        self.emit(f"    mov [var_{cur_var_id}], di")

    # ------------------------------------------------------------------
    # String repeat & method categories
    # ------------------------------------------------------------------

    def generate_string_repeat(self, expr: Expression, target_reg: str = 'si'):
        """Generates runtime x86 assembly for `s * n` and `n * s`."""
        left_t = self.expr_gen._get_expr_type(expr.left)
        str_op, cnt_op = (
            (expr.left, expr.right)
            if left_t in ('string', 'str_ptr', 'char')
            else (expr.right, expr.left)
        )
        self.expr_gen._load_string_arg(str_op, 'si')
        self.emit("    push si")
        self.expr_gen._generate_value_to_reg(cnt_op, 'cx')
        self.emit_lines(["    pop si", "    push cx"])
        self.used_functions.add('string_repeat')
        self._emit_buffered_call('string_repeat', pop_regs=('cx',), target_reg=target_reg, set_si_from_di=False)

    def _emit_ctype_method(self, call: MethodCallExpr, target_reg: str) -> None:
        asm_fn = 'string_isdigit' if call.method_name == 'isnumeric' else f'string_{call.method_name}'
        self.expr_gen._load_string_arg(call.object, 'si')
        self.emit(f"    call {asm_fn}")
        self.used_functions.add('string_ctype')
        self._finish_ax_result(target_reg)

    def _emit_affix_method(self, call: MethodCallExpr, uid: int, target_reg: str) -> None:
        m = call.method_name
        asm_fn = f'string_{m}'
        self.used_functions.add(asm_fn)
        if m == 'endswith':
            self.used_functions.add('len_string')

        obj_expr = call.object
        if len(call.args) >= 2:
            obj_expr = SliceExpr(
                object=call.object,
                start=call.args[1],
                stop=call.args[2] if len(call.args) >= 3 else None,
                step=None,
            )

        sub_arg = call.args[0] if call.args else ""
        if isinstance(sub_arg, (TupleLiteral, ArrayLiteral)):
            self.expr_gen._load_string_arg(obj_expr, 'si')
            v_obj = self.data_gen.get_variable(f"__sw_obj_{uid}", 'str_ptr', 2)
            self.emit(f"    mov [var_{v_obj['id']}], si")
            for elem in sub_arg.elements:
                self.expr_gen._load_string_arg(elem, 'di')
                self.emit_lines([
                    f"    mov si, [var_{v_obj['id']}]",
                    f"    call {asm_fn}",
                    "    cmp ax, 1",
                    f"    je .sw_done_{uid}",
                ])
            self.emit_lines(["    xor ax, ax", f".sw_done_{uid}:"])
        else:
            self.expr_gen._load_string_arg(obj_expr, 'si')
            self.emit("    push si")
            self.expr_gen._load_string_arg(sub_arg, 'di')
            self.emit_lines(["    pop si", f"    call {asm_fn}"])
        self._finish_ax_result(target_reg)

    def _emit_case_method(self, call: MethodCallExpr, uid: int, target_reg: str) -> None:
        m = call.method_name
        self.expr_gen._load_string_arg(call.object, 'si')
        self.expr_gen.emit_alloc_str_buffer()
        if m in ('upper', 'lower'):
            self.emit("    pop di")
            self.used_functions.add(f'string_{m}')
            self.emit(f"    call string_{m}")
        else:
            self.collection_gen.emit_strcpy(prefix=f"copy_{m}_{uid}")
            self.emit("    pop di")
            self.used_functions.add('string_case')
            self.emit(f"    call string_{m}")
        self._emit_di_to_si_result(target_reg)

    def _emit_strip_method(self, call: MethodCallExpr, target_reg: str) -> None:
        asm_fn = self._STRIP_ASM_MAP[call.method_name]
        self.used_functions.add(asm_fn)
        self.expr_gen._load_string_arg(call.object, 'si')
        if call.args and not self._is_none_arg(call.args[0]):
            self.emit("    push si")
            self.expr_gen._load_string_arg(call.args[0], 'bx')
            self.emit("    pop si")
        else:
            self.emit("    xor bx, bx")
        self.emit("    push bx")
        self._emit_buffered_call(asm_fn, pop_regs=('bx',), target_reg=target_reg)

    def _emit_pad_method(self, call: MethodCallExpr, uid: int, target_reg: str) -> None:
        m = call.method_name
        self.used_functions.update(['string_pad', 'len_string'])
        self.expr_gen._load_string_arg(call.object, 'si')
        self.emit("    push si")
        width_arg = call.args[0] if call.args else 0
        self.expr_gen._generate_value_to_reg(width_arg, 'cx')
        if m != 'zfill' and len(call.args) >= 2:
            self.emit("    push cx")
            self.expr_gen._load_string_arg(call.args[1], 'bx')
            self.emit_lines([
                "    mov dl, [bx]",
                "    cmp dl, 0",
                f"    jne .pad_fill_ok_{uid}",
                "    mov dl, ' '",
                f".pad_fill_ok_{uid}:",
                "    pop cx",
            ])
        else:
            fill_ch = '0' if m == 'zfill' else ' '
            self.emit(f"    mov dl, '{fill_ch}'")
        self.emit_lines(["    pop si", "    push cx", "    push dx"])
        self._emit_buffered_call(f"string_{m}", pop_regs=('dx', 'cx'), target_reg=target_reg)

    def _emit_search_method(self, call: MethodCallExpr, uid: int, target_reg: str) -> None:
        m = call.method_name
        self.used_functions.update(['string_find', 'len_string'])
        asm_fn = self._SEARCH_ASM_MAP[m]
        self.expr_gen._load_string_arg(call.object, 'si')
        self.emit("    push si")
        sub_arg = call.args[0] if call.args else ""
        self.expr_gen._load_string_arg(sub_arg, 'di')
        self.emit("    push di")

        if len(call.args) >= 2 and not self._is_none_arg(call.args[1]):
            self.expr_gen._generate_value_to_reg(call.args[1], 'bx')
        else:
            self.emit("    xor bx, bx")

        if len(call.args) >= 3 and not self._is_none_arg(call.args[2]):
            self.emit("    push bx")
            self.expr_gen._generate_value_to_reg(call.args[2], 'cx')
            self.emit("    pop bx")
        else:
            self.emit("    mov cx, 32767")

        self.emit_lines(["    pop di", "    pop si", f"    call {asm_fn}"])
        if m in ('index', 'rindex'):
            self.emit_lines(["    cmp ax, -1", f"    jne .str_idx_ok_{uid}"])
            self.parent._emit_runtime_raise(10, "substring not found")
            self.emit(f".str_idx_ok_{uid}:")
        self._finish_ax_result(target_reg)

    def _emit_replace_method(self, call: MethodCallExpr, target_reg: str) -> None:
        self.used_functions.update(['string_replace', 'len_string'])
        self.expr_gen._load_string_arg(call.object, 'si')
        self.emit("    push si")
        self.expr_gen._load_string_arg(call.args[0], 'bx')
        self.emit("    push bx")
        self.expr_gen._load_string_arg(call.args[1], 'dx')
        self.emit("    push dx")
        if len(call.args) >= 3 and call.args[2] is not None:
            self.expr_gen._generate_value_to_reg(call.args[2], 'cx')
        else:
            self.emit("    mov cx, -1")
        self.emit("    push cx")
        self._emit_buffered_call('string_replace', pop_regs=('cx', 'dx', 'bx', 'si'), target_reg=target_reg)

    def generate_string_method_call(self, call: MethodCallExpr, target_reg: str = 'ax'):
        """Generates runtime x86 assembly for all string methods."""
        m = call.method_name
        uid = self.parent.get_new_label_id()

        if m in self._CTYPE_METHODS:
            return self._emit_ctype_method(call, target_reg)
        if m in ('startswith', 'endswith'):
            return self._emit_affix_method(call, uid, target_reg)
        if m in self._CASE_METHODS:
            return self._emit_case_method(call, uid, target_reg)
        if m in self._STRIP_ASM_MAP:
            return self._emit_strip_method(call, target_reg)
        if m in self._PAD_METHODS:
            return self._emit_pad_method(call, uid, target_reg)
        if m in self._SEARCH_ASM_MAP:
            return self._emit_search_method(call, uid, target_reg)
        if m == 'replace':
            return self._emit_replace_method(call, target_reg)
        if m in ('split', 'rsplit', 'splitlines'):
            self.emit_split_call(call)
            self._finish_si_result(target_reg)
            return
        if m in ('partition', 'rpartition'):
            return self.generate_partition_to_var(f"_tmp_part_{uid}", call, target_reg=target_reg)
        if m == 'join':
            return self.generate_join(call, target_reg=target_reg)
        if m == 'format':
            return self.generate_format_method(call, target_reg=target_reg)

    # ------------------------------------------------------------------
    # Split, partition, and join
    # ------------------------------------------------------------------

    def emit_split_call(self, call: MethodCallExpr, dest_label: str = 'split_result'):
        """Emits call to split_string_ex filling dest_label (default split_result)."""
        self.used_functions.update(['split_string', 'len_string'])
        self.expr_gen._load_string_arg(call.object, 'si')
        self.emit("    push si")

        if call.method_name == 'splitlines':
            sep_lbl = self.data_gen.add_string("\n")
            self.emit_lines([f"    mov bx, {sep_lbl}", "    mov cx, -1"])
        else:
            if not call.args or self._is_none_arg(call.args[0]):
                self.emit("    xor bx, bx")
            else:
                self.expr_gen._load_string_arg(call.args[0], 'bx')
            self.emit("    push bx")
            if len(call.args) >= 2 and not self._is_none_arg(call.args[1]):
                self.expr_gen._generate_value_to_reg(call.args[1], 'cx')
            else:
                self.emit("    mov cx, -1")
            self.emit("    pop bx")

        self.emit_lines([
            "    pop si",
            f"    mov di, {dest_label}",
            "    call split_string_ex",
        ])

    def generate_split_to_var(self, var_name: str, call: MethodCallExpr) -> dict:
        """Splits a string directly into array variable `var_name`."""
        self.parent.current_var_types[var_name] = 'array'
        var_info = self.data_gen.add_array(var_name, self.collection_gen.MAX_SPLIT_ITEMS, 'string', 64)
        self.emit_split_call(call, dest_label=var_info['label'])
        return var_info

    def generate_partition_to_var(self, var_name: str, call: MethodCallExpr, target_reg: str = 'ax') -> dict:
        """Generates runtime partition/rpartition into a 3-element string tuple."""
        uid = self.parent.get_new_label_id()
        self.used_functions.update(['string_find', 'len_string'])
        self.parent.current_var_types[var_name] = 'tuple'
        tup_info = self.data_gen.add_tuple(var_name, 3, 'string', 128)
        tup_lbl = tup_info['label']

        v_src = self.data_gen.get_variable(f"__part_src_{uid}", 'str_ptr', 2)
        v_sep = self.data_gen.get_variable(f"__part_sep_{uid}", 'str_ptr', 2)

        self.expr_gen._load_string_arg(call.object, 'si')
        self.emit(f"    mov [var_{v_src['id']}], si")
        sep_arg = call.args[0] if call.args else ""
        self.expr_gen._load_string_arg(sep_arg, 'di')
        self.emit_lines([
            f"    mov [var_{v_sep['id']}], di",
            f"    mov word [{tup_lbl}], 3",
            f"    mov byte [{tup_lbl}+2+122], 0",
            f"    mov byte [{tup_lbl}+130+122], 0",
            f"    mov byte [{tup_lbl}+258+122], 0",
            f"    mov si, [var_{v_src['id']}]",
            f"    mov di, [var_{v_sep['id']}]",
            "    xor bx, bx",
            "    mov cx, 32767",
            f"    call {'string_rfind' if call.method_name == 'rpartition' else 'string_find'}",
            "    cmp ax, 0",
            f"    jl .part_not_found_{uid}",
            "    mov dx, ax",
            # Slot 0: [0 .. DX)
            f"    mov si, [var_{v_src['id']}]",
            f"    mov di, {tup_lbl}+2",
            "    mov cx, dx",
        ])
        self._emit_bounded_copy_loop(f".part_s0_lp_{uid}", f".part_s0_done_{uid}", stop_on_nul=False)
        self.emit_lines([
            # Slot 1: sep
            f"    mov si, [var_{v_sep['id']}]",
            f"    mov di, {tup_lbl}+130",
            "    push dx",
        ])
        self.collection_gen.emit_strcpy(prefix=f"part_s1_{uid}")
        # Slot 2: src + DX + len(sep)
        self.emit_lines([
            f"    mov si, [var_{v_sep['id']}]",
            "    call len_string",
            "    pop dx",
            f"    mov si, [var_{v_src['id']}]",
            "    add si, dx",
            "    add si, cx",
            f"    mov di, {tup_lbl}+258",
        ])
        self.collection_gen.emit_strcpy(prefix=f"part_s2_{uid}")
        self.emit_lines([f"    jmp .part_done_{uid}", f".part_not_found_{uid}:"])

        if call.method_name == 'rpartition':
            self.emit_lines([
                f"    mov byte [{tup_lbl}+2], 0",
                f"    mov byte [{tup_lbl}+130], 0",
                f"    mov si, [var_{v_src['id']}]",
                f"    mov di, {tup_lbl}+258",
            ])
            self.collection_gen.emit_strcpy(prefix=f"part_nf_{uid}")
        else:
            self.emit_lines([
                f"    mov si, [var_{v_src['id']}]",
                f"    mov di, {tup_lbl}+2",
            ])
            self.collection_gen.emit_strcpy(prefix=f"part_nf_{uid}")
            self.emit_lines([
                f"    mov byte [{tup_lbl}+130], 0",
                f"    mov byte [{tup_lbl}+258], 0",
            ])

        self.emit(f".part_done_{uid}:")
        if target_reg not in ('none', None):
            self.emit(f"    mov {target_reg}, {tup_lbl}")
        return tup_info

    def generate_join(self, call: MethodCallExpr, target_reg: str = 'si'):
        """Generates runtime `sep.join(iterable)` supporting arrays/tuples/sets and strings."""
        uid = self.parent.get_new_label_id()
        v_sep = self.data_gen.get_variable(f"__join_sep_{uid}", 'str_ptr', 2)
        v_out = self.data_gen.get_variable(f"__join_out_{uid}", 'str_ptr', 2)
        v_cur = self.data_gen.get_variable(f"__join_cur_{uid}", 'str_ptr', 2)

        self.expr_gen._load_string_arg(call.object, 'si')
        self.emit(f"    mov [var_{v_sep['id']}], si")
        self.expr_gen.emit_alloc_str_buffer()
        self.emit_lines([
            "    pop di",
            f"    mov [var_{v_out['id']}], di",
            f"    mov [var_{v_cur['id']}], di",
            "    mov byte [di], 0",
        ])

        arg = call.args[0] if call.args else ""
        arg_type = self.expr_gen._get_expr_type(arg)

        if arg_type in ('string', 'str_ptr', 'char'):
            v_str = self.data_gen.get_variable(f"__join_str_{uid}", 'str_ptr', 2)
            v_first = self.data_gen.get_variable(f"__join_fst_{uid}", 'number', 2)
            self.expr_gen._load_string_arg(arg, 'si')
            self.emit_lines([
                f"    mov [var_{v_str['id']}], si",
                f"    mov word [var_{v_first['id']}], 1",
                f".join_s_lp_{uid}:",
                f"    mov si, [var_{v_str['id']}]",
                "    mov al, [si]",
                "    cmp al, 0",
                f"    je .join_done_{uid}",
                f"    cmp word [var_{v_first['id']}], 1",
                f"    je .join_s_no_sep_{uid}",
            ])
            self._emit_join_sep_append(v_sep['id'], v_cur['id'], f".join_s_sep_lp_{uid}", f".join_s_sep_dn_{uid}")
            self.emit_lines([
                f".join_s_no_sep_{uid}:",
                f"    mov word [var_{v_first['id']}], 0",
                f"    mov si, [var_{v_str['id']}]",
                "    mov al, [si]",
                f"    mov di, [var_{v_cur['id']}]",
                "    mov [di], al",
                "    inc di",
                "    mov byte [di], 0",
                f"    mov [var_{v_cur['id']}], di",
                f"    inc word [var_{v_str['id']}]",
                f"    jmp .join_s_lp_{uid}",
            ])
        else:
            seq_info = self.expr_gen._materialize_temp_collection(arg)
            seq_lbl = seq_info['label']
            elem_size = seq_info.get('element_size', 64)
            v_idx = self.data_gen.get_variable(f"__join_idx_{uid}", 'number', 2)
            self.emit_lines([
                f"    mov word [var_{v_idx['id']}], 0",
                f".join_c_lp_{uid}:",
                f"    mov bx, [var_{v_idx['id']}]",
                f"    cmp bx, [{seq_lbl}]",
                f"    jge .join_done_{uid}",
                "    cmp bx, 0",
                f"    je .join_c_no_sep_{uid}",
            ])
            self._emit_join_sep_append(v_sep['id'], v_cur['id'], f".join_c_sep_lp_{uid}", f".join_c_sep_dn_{uid}")
            self.emit_lines([
                f".join_c_no_sep_{uid}:",
                f"    mov ax, [var_{v_idx['id']}]",
                f"    mov cx, {elem_size}",
                "    mul cx",
                f"    mov si, {seq_lbl}+2",
                "    add si, ax",
                f"    mov di, [var_{v_cur['id']}]",
            ])
            self._emit_inline_append_loop(f".join_c_el_lp_{uid}", f".join_c_el_dn_{uid}")
            self.emit_lines([
                "    mov byte [di], 0",
                f"    mov [var_{v_cur['id']}], di",
                f"    inc word [var_{v_idx['id']}]",
                f"    jmp .join_c_lp_{uid}",
            ])

        self.emit_lines([
            f".join_done_{uid}:",
            f"    mov si, [var_{v_out['id']}]",
            "    mov ax, si",
        ])
        self._finish_si_result(target_reg)

    # ------------------------------------------------------------------
    # Format specifications, .format(), and %-formatting
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_format_spec(spec: str) -> dict:
        if spec.startswith(':'):
            spec = spec[1:]
        m = re.match(
            r'^(?:(.)?([<>^=]))?([+\- ])?(#)?(0)?(\d+)?([_,])?(?:\.(\d+))?([bcdeEfFgGnosxX%])?$',
            spec,
        )
        if not m:
            return {
                'fill': ' ', 'align': None, 'sign': None, 'zero_pad': False,
                'width': 0, 'grouping': None, 'precision': None, 'type': '',
            }
        zero_pad = bool(m.group(5))
        align = m.group(2)
        fill = m.group(1) if m.group(1) is not None else ('0' if (zero_pad and not align) else ' ')
        return {
            'fill': fill,
            'align': align,
            'sign': m.group(3),
            'zero_pad': zero_pad,
            'width': int(m.group(6)) if m.group(6) else 0,
            'grouping': m.group(7),
            'precision': int(m.group(8)) if m.group(8) is not None else None,
            'type': m.group(9) or '',
        }

    def _emit_pad_width(
        self,
        width: int,
        align: Optional[str],
        fill: str,
        default_align: str,
        zero_pad: bool = False,
    ) -> None:
        if width <= 0:
            return
        self.used_functions.update(['string_pad', 'len_string'])
        if zero_pad and align is None and default_align == '>':
            pad_fn = 'string_zfill'
        else:
            pad_fn = self._ALIGN_PAD_FN.get(align or default_align, 'string_rjust')
        fill_ord = ord(fill[0]) if fill else 32
        self.emit("    push si")
        self.expr_gen.emit_alloc_str_buffer()
        self.emit_lines([
            "    pop di",
            "    pop si",
            f"    mov cx, {width}",
            f"    mov dl, {fill_ord}",
            f"    call {pad_fn}",
            "    mov si, di",
            "    mov ax, si",
        ])

    def generate_format_spec(self, val_expr, spec_expr, target_reg: str = 'si'):
        """Generates runtime x86 assembly for `__format_spec__(val_expr, spec_str)`."""
        uid = self.parent.get_new_label_id()
        spec = self._parse_format_spec(spec_expr if isinstance(spec_expr, str) else "")
        fmt_type = spec['type']
        val_type = self.expr_gen._get_expr_type(val_expr)

        # 1. String formatting
        if fmt_type == 's' or (fmt_type == '' and val_type in ('string', 'str_ptr', 'char')):
            self.expr_gen._load_string_arg(val_expr, 'si')
            if spec['precision'] is not None:
                prec = spec['precision']
                self.emit("    push si")
                self.expr_gen.emit_alloc_str_buffer()
                self.emit_lines(["    pop di", "    pop si", "    push di", f"    mov cx, {prec}"])
                self._emit_bounded_copy_loop(f".fstr_tr_lp_{uid}", f".fstr_tr_dn_{uid}", stop_on_nul=True)
                self.emit_lines(["    pop si", "    mov ax, si"])
            self._emit_pad_width(spec['width'], spec['align'], spec['fill'], default_align='<')
            self._finish_si_result(target_reg)
            return

        # 2. Float / Scientific / Percentage formatting
        if fmt_type in ('f', 'F', '%', 'e', 'E') or (fmt_type == '' and val_type == 'float'):
            self.used_functions.update(['string_format', 'int_to_string', 'len_string'])
            self.expr_gen._load_float_operand(val_expr, 'dx:ax')
            prec = spec['precision'] if spec['precision'] is not None else 6

            self.emit_lines(["    push dx", "    push ax"])
            self.expr_gen.emit_alloc_str_buffer()
            self.emit_lines(["    pop di", "    pop ax", "    pop dx"])

            if fmt_type in ('e', 'E'):
                self.emit_lines([
                    f"    mov cx, {prec}",
                    f"    mov bl, '{fmt_type}'",
                    "    call string_fmt_sci",
                ])
            else:
                flags = (1 if fmt_type == '%' else 0) | (2 if spec['grouping'] in (',', '_') else 0)
                self.emit_lines([
                    f"    mov cx, {prec}",
                    f"    mov bl, {flags}",
                    "    call string_fmt_float",
                ])

            self._emit_pad_width(
                spec['width'], spec['align'], spec['fill'],
                default_align='>', zero_pad=spec['zero_pad'],
            )
            self._finish_si_result(target_reg)
            return

        # 3. Integer formatting ('d' or default int)
        self.used_functions.add('int_to_string')
        self.expr_gen._generate_value_to_reg(val_expr, 'ax')
        self.emit("    push ax")
        self.expr_gen.emit_alloc_str_buffer()
        self.emit_lines([
            "    pop di",
            "    pop ax",
            "    push di",
            "    call int_to_string",
            "    pop si",
            "    mov ax, si",
        ])
        if spec['grouping'] in (',', '_'):
            self.used_functions.update(['string_format', 'len_string'])
            sep_ch = spec['grouping']
            self.emit("    push si")
            self.expr_gen.emit_alloc_str_buffer()
            self.emit_lines([
                "    pop di",
                "    pop si",
                f"    mov dl, '{sep_ch}'",
                "    call string_insert_commas",
            ])
        self._emit_pad_width(
            spec['width'], spec['align'], spec['fill'],
            default_align='>', zero_pad=spec['zero_pad'],
        )
        self._finish_si_result(target_reg)

    def generate_format_method(self, call: MethodCallExpr, target_reg: str = 'si'):
        """Generates code for `template.format(*args, **kwargs)`."""
        tmpl_str = self._resolve_static_str(call.object)
        pos_args = [a for a in call.args if not isinstance(a, KeywordArgument)]
        kwargs = {a.name: a.value for a in call.args if isinstance(a, KeywordArgument)}

        if tmpl_str is not None:
            parts = self._build_fstring_parts_from_format(tmpl_str, pos_args, kwargs)
            self.expr_gen.generate_fstring(FString(parts=parts))
            self._finish_si_result(target_reg)
            return

        self.expr_gen._load_string_arg(call.object, 'si')
        for arg in pos_args:
            arg_str_node = FunctionCall(module=None, function='str', args=[arg])
            rep_call = MethodCallExpr(
                object=Variable('__fmt_tmp__'),
                method_name='replace',
                args=["{}", arg_str_node, 1],
            )
            v_tmp = self.data_gen.get_variable("__fmt_tmp__", 'str_ptr', 2)
            self.emit(f"    mov [var_{v_tmp['id']}], si")
            self.generate_string_method_call(rep_call, 'si')
        self._finish_si_result(target_reg)

    def _build_fstring_parts_from_format(self, tmpl: str, args: list, kwargs: dict) -> list:
        parts = []
        i, n, auto_idx = 0, len(tmpl), 0
        cur_lit = []
        while i < n:
            if tmpl[i] == '{':
                if i + 1 < n and tmpl[i + 1] == '{':
                    cur_lit.append('{')
                    i += 2
                    continue
                if cur_lit:
                    parts.append("".join(cur_lit))
                    cur_lit = []
                end = tmpl.find('}', i + 1)
                if end == -1:
                    cur_lit.append(tmpl[i:])
                    break
                field = tmpl[i + 1:end]
                i = end + 1
                key_part, spec_part = field.split(':', 1) if ':' in field else (field, "")
                key_part = key_part.strip()
                if key_part == "":
                    val_expr = args[auto_idx] if auto_idx < len(args) else ""
                    auto_idx += 1
                elif key_part.isdigit():
                    idx = int(key_part)
                    val_expr = args[idx] if idx < len(args) else ""
                else:
                    val_expr = kwargs.get(key_part, Variable(key_part))
                if spec_part:
                    parts.append(FunctionCall(module=None, function='__format_spec__', args=[val_expr, spec_part]))
                else:
                    parts.append(val_expr)
            elif tmpl[i] == '}' and i + 1 < n and tmpl[i + 1] == '}':
                cur_lit.append('}')
                i += 2
            else:
                cur_lit.append(tmpl[i])
                i += 1
        if cur_lit:
            parts.append("".join(cur_lit))
        return parts

    def generate_percent_format(self, expr: Expression, target_reg: str = 'si'):
        """Generates runtime code for `fmt % values` string interpolation."""
        tmpl_str = self._resolve_static_str(expr.left)
        args = (
            list(expr.right.elements)
            if isinstance(expr.right, (TupleLiteral, ArrayLiteral))
            else [expr.right]
        )

        if tmpl_str is not None:
            parts = []
            pos = 0
            arg_idx = 0
            for m in re.finditer(r'%(%|([+\-0 ]*)(\d+)?(?:\.(\d+))?([sdifFeEgGxXo%]))', tmpl_str):
                if m.start() > pos:
                    parts.append(tmpl_str[pos:m.start()])
                pos = m.end()
                if m.group(1) == '%':
                    parts.append('%')
                    continue
                val_expr = args[arg_idx] if arg_idx < len(args) else ""
                arg_idx += 1
                flags = m.group(2) or ''
                width = m.group(3) or ''
                prec = f".{m.group(4)}" if m.group(4) is not None else ''
                conv = 'd' if m.group(5) == 'i' else m.group(5)
                align = '<' if '-' in flags else ''
                zero = '0' if ('0' in flags and not align) else ''
                spec = f"{align}{zero}{width}{prec}{conv}"
                if spec and spec != 's':
                    parts.append(FunctionCall(module=None, function='__format_spec__', args=[val_expr, spec]))
                else:
                    parts.append(val_expr)
            if pos < len(tmpl_str):
                parts.append(tmpl_str[pos:])
            self.expr_gen.generate_fstring(FString(parts=parts))
            self._finish_si_result(target_reg)
            return

        self.expr_gen._load_string_arg(expr.left, 'si')
        self._finish_si_result(target_reg)


StringGenerator = StringEmitter
