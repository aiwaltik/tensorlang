# tensorlang/runtime/modules/builtin_specs.py
"""Declarative table-driven specification and codegen handlers for TensorLang builtins."""

from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple
from tensorlang.ast import (
    ArrayAccess, ArrayLiteral, BooleanLiteral, ComplexLiteral, DictComp, DictLiteral,
    DoubleStarredArg, Expression, FloatLiteral, FString, FunctionCall, KeywordArgument,
    ListComp, MethodCallExpr, PrintStatement, SetLiteral, SliceExpr, StarredArg,
    StringConcat, TupleLiteral, Variable,
)
from tensorlang.runtime.registry import FunctionSignature, LibraryRegistry

_COLLECTION_TYPES = ('array', 'tuple', 'dict', 'set', 'frozenset')
_COLLECTION_WITH_RANGE = (*_COLLECTION_TYPES, 'range')
_COLLECTION_PREFIXES = ('array', 'tuple', 'dict', 'set', 'frozenset', 'list')
_ITERABLE_AST_NODES = (
    ArrayLiteral, TupleLiteral, SetLiteral, DictLiteral, ListComp,
    DictComp, SliceExpr, MethodCallExpr, Expression, FunctionCall,
)


@dataclass(frozen=True)
class BuiltinSpec:
    """Declarative specification for a built-in runtime function and its aliases."""
    module: Optional[str]
    name: str
    return_type: str = 'none'
    dependencies: Sequence[str] = field(default_factory=tuple)
    handler: Optional[Callable] = None
    aliases: Sequence[Tuple[Optional[str], str]] = field(default_factory=tuple)
    category: str = 'general'
    description: str = ''

    def to_signatures(self) -> List[FunctionSignature]:
        deps = list(self.dependencies)
        return [
            FunctionSignature(mod, fn_name, self.return_type, list(deps), self.handler, description=self.description)
            for mod, fn_name in ((self.module, self.name), *self.aliases)
        ]


# --- Reusable Codegen Handler Factories & Shared Helpers ---

def make_inline_asm_handler(instructions: Sequence[str], return_reg: str = 'none') -> Callable:
    """Creates a handler that emits fixed inline assembly instructions."""
    ins_list = list(instructions)
    def _handler(ctx, args, is_stmt):
        ctx.parent.asm_code.extend(ins_list)
        return return_reg
    return _handler

def make_asm_call_handler(
    proc_name: str, return_reg: str = 'ax',
    load_str_reg: Optional[str] = None, load_val_reg: Optional[str] = None,
) -> Callable:
    """Creates a handler that optionally loads the first argument and calls a runtime proc."""
    def _handler(ctx, args, is_stmt):
        if load_str_reg is not None:
            ctx._load_string_arg(args[0], load_str_reg)
        elif load_val_reg is not None:
            ctx._generate_value_to_reg(args[0], load_val_reg)
        ctx.parent.asm_code.append(f"    call {proc_name}")
        return return_reg
    return _handler

def make_collection_builtin_handler(func_name: str) -> Callable:
    """Creates a handler for collection/iterator constructors and transformers."""
    def _handler(ctx, args, is_stmt):
        info = ctx._materialize_temp_collection(FunctionCall(None, func_name, args))
        ctx.parent.asm_code.append(f"    mov ax, {info['label']}")
        return "ax"
    return _handler

def _is_bool_literal(arg) -> bool:
    return isinstance(arg, BooleanLiteral) or (isinstance(arg, bool) and not isinstance(arg, int))

def _bool_val(arg) -> bool:
    return bool(arg.value if isinstance(arg, BooleanLiteral) else arg)

def _emit_const_str(ctx, text: str) -> str:
    lbl = ctx.parent.data_gen.add_string(text)
    ctx.parent.asm_code.extend([f"    mov si, {lbl}", "    mov ax, si"])
    return "si"

def _emit_float_const(ctx, fl: FloatLiteral) -> str:
    ctx.parent.asm_code.extend([f"    mov ax, {fl.value & 0xFFFF}", f"    mov dx, {(fl.value >> 16) & 0xFFFF}"])
    return "dx:ax"

def _emit_buf_to_string_call(ctx, proc_name: str, extra_deps: Sequence[str] = ()) -> str:
    ctx.emit_alloc_str_buffer()
    ctx.parent.asm_code.extend(["    pop di", "    push di", f"    call {proc_name}", "    pop si", "    mov ax, si"])
    if extra_deps:
        ctx.parent.used_functions.update(extra_deps)
    return "si"

def _handle_compile_time_value_error(ctx, msg: str, zero_regs: Sequence[str], ret_reg: str) -> str:
    if getattr(ctx.parent, 'has_exceptions', False):
        msg_lbl = ctx.parent.data_gen.add_string(msg)
        ctx.parent.asm_code.extend([
            f"    mov word [exc_msg], {msg_lbl}", "    mov word [exc_obj], 0",
            "    mov word [exc_type], 10", "    call raise_dispatch",
            *(f"    xor {reg}, {reg}" for reg in zero_regs),
        ])
        ctx.parent.used_functions.add('raise_dispatch')
        return ret_reg
    raise ValueError(msg)

def _emit_checked_str_to_int(ctx, arg, label_prefix: str, err_msg: str, post_ops: Sequence[str] = ()) -> None:
    ctx._load_string_arg(arg, 'si')
    ctx.parent.asm_code.append("    call string_to_int")
    ctx.parent.used_functions.add('string_to_int')
    ok_lbl = f".{label_prefix}_ok_{ctx.parent.get_new_label_id()}"
    msg_lbl = ctx.parent.data_gen.add_string(err_msg)
    ctx.parent.asm_code.extend([
        f"    jnc {ok_lbl}", f"    mov word [exc_msg], {msg_lbl}", "    mov [exc_bad_str], si",
        "    mov word [exc_obj], 0", "    mov word [exc_type], 10", "    call raise_dispatch",
        f"{ok_lbl}:", *post_ops,
    ])
    ctx.parent.used_functions.add('raise_dispatch')

def _emit_prompt_if_present(ctx, args) -> None:
    if len(args) > 0:
        ctx._load_string_arg(args[0], 'si')
        if ctx.parent.color_mode_active:
            ctx.parent.asm_code.append("    call print_colored")
            ctx.parent.used_functions.add('print_colored')
        else:
            ctx.parent.asm_code.append("    call print_string_no_newline")

def _resolve_iterable_seq_info(ctx, it_arg):
    if isinstance(it_arg, Variable):
        v_info = ctx.parent.data_gen.get_variable(it_arg.name)
        if v_info.get('type') in ('array', 'tuple', 'set', 'frozenset'):
            return v_info
    return ctx.parent.collection_gen.materialize_iterable_to_sequence(it_arg, target_type='array')


# --- I/O, System & String Builtin Handlers ---

def gen_print(ctx, args, is_stmt):
    pos_args, sep, end = [], ' ', '\n'
    for arg in args:
        if isinstance(arg, KeywordArgument):
            if arg.name == 'sep':
                sep = arg.value
            elif arg.name == 'end':
                end = arg.value
        else:
            pos_args.append(arg)
    stmt = PrintStatement(value=pos_args[0] if len(pos_args) == 1 else "", values=pos_args, sep=sep, end=end)
    ctx.parent.print_gen.generate_print(stmt)
    return "none"

def gen_input(ctx, args, is_stmt):
    ctx.parent.data_gen.require_str_buffer()
    _emit_prompt_if_present(ctx, args)
    ctx.parent.asm_code.extend([
        "    mov si, str_buffer", "    add si, [str_buf_offset]", "    add word [str_buf_offset], 256",
        "    and word [str_buf_offset], 0x0FFF", "    push si", "    call read_string", "    pop si", "    mov ax, si",
    ])
    return "si"

def gen_input_num(ctx, args, is_stmt):
    _emit_prompt_if_present(ctx, args)
    ctx.parent.asm_code.append("    call read_number")
    return "ax"

def gen_len(ctx, args, is_stmt):
    arg = args[0]
    if isinstance(arg, (ArrayLiteral, TupleLiteral)) and not any(isinstance(e, StarredArg) for e in arg.elements):
        ctx.parent.asm_code.append(f"    mov ax, {len(arg.elements)}")
        return "ax"
    if isinstance(arg, DictLiteral) and not any(
        k is None or isinstance(k, DoubleStarredArg) or isinstance(v, DoubleStarredArg) for k, v in zip(arg.keys, arg.values)
    ):
        const_keys = [k for k in arg.keys if isinstance(k, (str, int))]
        if len(const_keys) == len(set((type(k), k) for k in const_keys)):
            ctx.parent.asm_code.append(f"    mov ax, {len(arg.keys)}")
            return "ax"
    if isinstance(arg, FunctionCall) and arg.module is None and arg.function == 'range':
        r_info = ctx.parent.collection_gen.generate_range_creation(f"__len_rng_{ctx.parent.get_new_label_id()}", arg.args, target_reg='none')
        ctx.parent.collection_gen._emit_range_len(r_info, 'ax')
        return "ax"
    if isinstance(arg, Variable):
        var_info = ctx.parent.data_gen.get_variable(arg.name)
        if var_info['type'] in _COLLECTION_TYPES:
            ctx.parent.asm_code.append(f"    mov ax, [{var_info['label']}]")
            return "ax"
        if var_info['type'] == 'range':
            ctx.parent.collection_gen._emit_range_len(var_info, 'ax')
            return "ax"
    if isinstance(arg, ArrayAccess):
        elem_t = ctx._get_expr_type(arg)
        if elem_t in _COLLECTION_TYPES or str(elem_t).startswith(_COLLECTION_PREFIXES):
            ctx.generate_array_access(arg, 'si')
            ctx.parent.asm_code.append("    mov ax, [si]")
            return "ax"
    if isinstance(arg, _ITERABLE_AST_NODES):
        arg_t = ctx._get_expr_type(arg)
        if arg_t in _COLLECTION_WITH_RANGE or str(arg_t).startswith(_COLLECTION_PREFIXES):
            t_info = ctx._materialize_temp_collection(arg)
            if t_info:
                if t_info.get('type') == 'range':
                    ctx.parent.collection_gen._emit_range_len(t_info, 'ax')
                else:
                    ctx.parent.asm_code.append(f"    mov ax, [{t_info['label']}]")
                return "ax"
    ctx._load_string_arg(arg, 'si')
    ctx.parent.asm_code.append("    call len_string")
    return "ax"

def gen_format_spec(ctx, args, is_stmt):
    ctx.parent.string_gen.generate_format_spec(args[0] if len(args) > 0 else "", args[1] if len(args) > 1 else "", target_reg='si')
    return "si"


# --- Type-Conversion & Reflection Builtin Handlers ---

def gen_int(ctx, args, is_stmt):
    arg = args[0] if args else 0
    if _is_bool_literal(arg) or isinstance(arg, (FloatLiteral, int)):
        val = (1 if _bool_val(arg) else 0) if _is_bool_literal(arg) else (int(arg.to_float()) if isinstance(arg, FloatLiteral) else arg)
        ctx.parent.asm_code.append(f"    mov ax, {val}")
        return "ax"
    if isinstance(arg, str):
        try:
            val = int(arg.strip())
        except ValueError:
            return _handle_compile_time_value_error(ctx, f"invalid literal for int() with base 10: '{arg}'", ('ax',), "ax")
        ctx.parent.asm_code.append(f"    mov ax, {val}")
        return "ax"
    arg_type = ctx._get_expr_type(arg)
    if arg_type in ('number', 'int', 'bool'):
        ctx._generate_value_to_reg(arg, 'ax')
        return "ax"
    if arg_type == 'float':
        ctx._load_float_operand(arg, 'dx:ax')
        lbl = ctx.parent.get_new_label_id()
        ctx.parent.asm_code.extend([
            "    cmp dx, 0", f"    jge .int_pos_{lbl}", "    cmp ax, 0",
            f"    je .int_pos_{lbl}", "    inc dx", f".int_pos_{lbl}:", "    mov ax, dx",
        ])
        return "ax"
    _emit_checked_str_to_int(ctx, arg, 'int', "invalid literal for int() with base 10")
    return "ax"

def gen_float(ctx, args, is_stmt):
    arg = args[0] if args else 0
    fl = None
    if isinstance(arg, FloatLiteral):
        fl = arg
    elif _is_bool_literal(arg):
        fl = FloatLiteral.from_float(1.0 if _bool_val(arg) else 0.0)
    elif isinstance(arg, int):
        fl = FloatLiteral.from_float(float(arg))
    elif isinstance(arg, str):
        try:
            fl = FloatLiteral.from_float(float(arg.strip()))
        except ValueError:
            return _handle_compile_time_value_error(ctx, f"could not convert string to float: '{arg}'", ('ax', 'dx'), "dx:ax")
    if fl is not None:
        return _emit_float_const(ctx, fl)
    arg_type = ctx._get_expr_type(arg)
    if arg_type == 'float':
        ctx._load_float_operand(arg, 'dx:ax')
        return "dx:ax"
    if arg_type in ('number', 'int', 'bool'):
        ctx._generate_value_to_reg(arg, 'dx')
        ctx.parent.asm_code.append("    xor ax, ax")
        return "dx:ax"
    _emit_checked_str_to_int(ctx, arg, 'flt', "could not convert string to float", ("    mov dx, ax", "    xor ax, ax"))
    return "dx:ax"

def gen_complex(ctx, args, is_stmt):
    if not args:
        ctx.parent.asm_code.extend(["    xor ax, ax", "    xor dx, dx", "    xor bx, bx", "    xor cx, cx"])
        return "dx:ax:cx:bx"
    if len(args) == 1:
        arg = args[0]
        if isinstance(arg, str):
            try:
                c = complex(arg.strip())
            except ValueError:
                return _handle_compile_time_value_error(ctx, "complex() arg is a malformed string", ('ax', 'dx', 'bx', 'cx'), "dx:ax:cx:bx")
            re_val, im_val = FloatLiteral.from_float(c.real).value, FloatLiteral.from_float(c.imag).value
            ctx.parent.asm_code.extend([
                f"    mov ax, {re_val & 0xFFFF}", f"    mov dx, {(re_val >> 16) & 0xFFFF}",
                f"    mov bx, {im_val & 0xFFFF}", f"    mov cx, {(im_val >> 16) & 0xFFFF}",
            ])
            return "dx:ax:cx:bx"
        if ctx._get_expr_type(arg) in ('string', 'str', 'str_ptr'):
            _emit_checked_str_to_int(ctx, arg, 'cplx', "complex() arg is a malformed string", ("    mov dx, ax", "    xor ax, ax", "    xor bx, bx", "    xor cx, cx"))
            return "dx:ax:cx:bx"
        ctx._load_complex_operand(arg)
        return "dx:ax:cx:bx"
    arg0, arg1 = args[0], args[1]
    if isinstance(arg0, str) or ctx._get_expr_type(arg0) in ('string', 'str', 'str_ptr'):
        raise TypeError("complex() can't take second arg if first is a string")
    if isinstance(arg1, str) or ctx._get_expr_type(arg1) in ('string', 'str', 'str_ptr'):
        raise TypeError("complex() second arg can't be a string")
    if ctx._get_expr_type(arg0) != 'complex' and ctx._get_expr_type(arg1) != 'complex':
        ctx._load_float_operand(arg0, 'dx:ax')
        ctx.parent.asm_code.extend(["    push dx", "    push ax"])
        ctx._load_float_operand(arg1, 'cx:bx')
        ctx.parent.asm_code.extend(["    pop ax", "    pop dx"])
        return "dx:ax:cx:bx"
    lbl = ctx.parent.get_new_label_id()
    re0_v = ctx.parent.data_gen.get_variable(f"__cplx_fn_re0_{lbl}", 'float', 4)
    im0_v = ctx.parent.data_gen.get_variable(f"__cplx_fn_im0_{lbl}", 'float', 4)
    ctx._load_complex_operand(arg0)
    ctx.parent.asm_code.extend([
        f"    mov [var_{re0_v['id']}], ax", f"    mov [var_{re0_v['id']}+2], dx",
        f"    mov [var_{im0_v['id']}], bx", f"    mov [var_{im0_v['id']}+2], cx",
    ])
    ctx._load_complex_operand(arg1)
    ctx.parent.asm_code.extend([
        f"    add ax, [var_{im0_v['id']}]", f"    adc dx, [var_{im0_v['id']}+2]", "    push dx", "    push ax",
        f"    mov ax, [var_{re0_v['id']}]", f"    mov dx, [var_{re0_v['id']}+2]",
        "    sub ax, bx", "    sbb dx, cx", "    pop bx", "    pop cx",
    ])
    return "dx:ax:cx:bx"

def gen_str(ctx, args, is_stmt):
    if not args:
        return _emit_const_str(ctx, "")
    arg = args[0]
    if isinstance(arg, str):
        return _emit_const_str(ctx, arg)
    if _is_bool_literal(arg):
        return _emit_const_str(ctx, "True" if _bool_val(arg) else "False")
    if isinstance(arg, FloatLiteral):
        return _emit_const_str(ctx, str(arg.to_float()))
    if isinstance(arg, ComplexLiteral):
        return _emit_const_str(ctx, str(arg))
    arg_type = ctx._get_expr_type(arg)
    if arg_type == 'complex':
        ctx._load_complex_operand(arg)
        return _emit_buf_to_string_call(ctx, 'complex_to_string', ('complex_to_string', 'float_to_string', 'int_to_string'))
    if arg_type == 'bool':
        lbl_id = ctx.parent.get_new_label_id()
        t_lbl, f_lbl = ctx.parent.data_gen.add_string("True"), ctx.parent.data_gen.add_string("False")
        ctx._generate_value_to_reg(arg, 'ax')
        ctx.parent.asm_code.extend([
            "    cmp ax, 0", f"    jne .str_bool_true_{lbl_id}", f"    mov si, {f_lbl}", f"    jmp .str_bool_done_{lbl_id}",
            f".str_bool_true_{lbl_id}:", f"    mov si, {t_lbl}", f".str_bool_done_{lbl_id}:", "    mov ax, si",
        ])
        return "si"
    if arg_type == 'float':
        ctx._load_float_operand(arg, 'dx:ax')
        return _emit_buf_to_string_call(ctx, 'float_to_string', ('float_to_string', 'int_to_string'))
    if arg_type in (*_COLLECTION_WITH_RANGE, 'string', 'str', 'str_ptr', 'char') or str(arg_type).startswith(_COLLECTION_PREFIXES):
        ctx._load_string_arg(arg, 'si')
        ctx.parent.asm_code.append("    mov ax, si")
        return "si"
    ctx._generate_value_to_reg(arg, 'ax')
    return _emit_buf_to_string_call(ctx, 'int_to_string')

_RT_TYPE_MAP = {
    'number': "<class 'int'>", 'int': "<class 'int'>", 'string': "<class 'str'>", 'str': "<class 'str'>",
    'str_ptr': "<class 'str'>", 'bool': "<class 'bool'>", 'float': "<class 'float'>", 'complex': "<class 'complex'>",
    'array': "<class 'list'>", 'list': "<class 'list'>", 'tuple': "<class 'tuple'>", 'frozenset': "<class 'frozenset'>",
    'set': "<class 'set'>", 'range': "<class 'range'>", 'dict': "<class 'dict'>",
}
_RT_PREFIX_MAP = (('array', "<class 'list'>"), ('tuple', "<class 'tuple'>"), ('frozenset', "<class 'frozenset'>"), ('set', "<class 'set'>"), ('dict', "<class 'dict'>"))
_AST_TYPE_MAP = ((int, "<class 'int'>"), ((FloatLiteral, float), "<class 'float'>"), (ComplexLiteral, "<class 'complex'>"), ((str, FString, StringConcat), "<class 'str'>"), (ArrayLiteral, "<class 'list'>"), (TupleLiteral, "<class 'tuple'>"), ((DictLiteral, DictComp), "<class 'dict'>"))

def gen_type(ctx, args, is_stmt):
    if not args:
        return _emit_const_str(ctx, "<class 'NoneType'>")
    arg = args[0]
    if _is_bool_literal(arg):
        return _emit_const_str(ctx, "<class 'bool'>")
    for cls_types, label in _AST_TYPE_MAP:
        if isinstance(arg, cls_types):
            return _emit_const_str(ctx, label)
    if isinstance(arg, SetLiteral):
        return _emit_const_str(ctx, "<class 'frozenset'>" if getattr(arg, 'is_frozen', False) else "<class 'set'>")
    if isinstance(arg, ListComp):
        ct = getattr(arg, 'comp_type', 'list')
        if ct == 'set' or getattr(arg, 'is_set', False):
            return _emit_const_str(ctx, "<class 'set'>")
        return _emit_const_str(ctx, f"<class '{ct}'>" if ct in ('tuple', 'frozenset') else "<class 'list'>")
    if isinstance(arg, FunctionCall) and arg.module is None and arg.function in ('input', 'input_num'):
        ctx.generate_function_call(arg, 'ax')
    rt = ctx._get_expr_type(arg)
    if isinstance(arg, Variable):
        rt = ctx.parent.current_var_types.get(arg.name) or ctx.parent.data_gen.get_variable(arg.name).get('type', 'number')
    rt_str = str(rt)
    if rt in _RT_TYPE_MAP:
        type_str = _RT_TYPE_MAP[rt]
    elif rt_str.startswith('object:'):
        type_str = f"<class '{rt_str.split(':', 1)[1]}'>"
    else:
        type_str = next((lbl for pfx, lbl in _RT_PREFIX_MAP if rt_str.startswith(pfx)), "<class 'int'>")
    return _emit_const_str(ctx, type_str)

def gen_chr(ctx, args, is_stmt):
    if len(args) != 1:
        raise TypeError(f"chr() takes exactly one argument ({len(args)} given)")
    arg0 = args[0]
    v_type = ctx.parent.variables.get(arg0.name, {}).get('type') if isinstance(arg0, Variable) else None
    if isinstance(arg0, (str, FString, StringConcat)) or v_type == 'string':
        raise TypeError("'str' object cannot be interpreted as an integer")
    if isinstance(arg0, FloatLiteral) or v_type == 'float':
        raise TypeError("'float' object cannot be interpreted as an integer")
    ctx._generate_value_to_reg(arg0, 'ax')
    ctx.emit_alloc_str_buffer()
    ctx.parent.asm_code.extend(["    pop di", "    mov [di], al", "    mov byte [di+1], 0", "    mov si, di", "    mov ax, si"])
    return "si"

def gen_ord(ctx, args, is_stmt):
    if len(args) != 1:
        raise TypeError(f"ord() takes exactly one argument ({len(args)} given)")
    arg0 = args[0]
    v_type = ctx.parent.variables.get(arg0.name, {}).get('type') if isinstance(arg0, Variable) else None
    if (isinstance(arg0, int) and not isinstance(arg0, bool)) or v_type in ('number', 'int'):
        raise TypeError("ord() expected string of length 1, but int found")
    if isinstance(arg0, FloatLiteral) or v_type == 'float':
        raise TypeError("ord() expected string of length 1, but float found")
    if isinstance(arg0, str) and len(arg0) == 1:
        ctx.parent.asm_code.append(f"    mov ax, {arg0.encode('cp866')[0]}")
    elif isinstance(arg0, ArrayAccess) and ctx._get_expr_type(arg0) in ('string', 'str_ptr', 'char'):
        ctx.generate_array_access(arg0, 'ax')
    else:
        ctx._load_string_arg(arg0, 'si')
        ctx.parent.asm_code.extend(["    lodsb", "    xor ah, ah"])
    return "ax"

# --- Base-Conversion, Address & Numeric Builtin Handlers ---

def gen_format_bin(ctx, args, is_stmt):
    arg = args[0]
    if isinstance(arg, int) and not isinstance(arg, bool):
        return _emit_const_str(ctx, format(arg, 'b'))
    ctx.parent.data_gen.require_str_buffer()
    ctx._generate_value_to_reg(arg, 'ax')
    lbl_id = ctx.parent.get_new_label_id()
    ctx.parent.asm_code.extend([
        "    mov di, str_buffer_temp", "    cmp ax, 0", f"    jne .bin_not_zero_{lbl_id}", "    mov byte [di], '0'",
        "    mov byte [di+1], 0", f"    jmp .bin_done_{lbl_id}", f".bin_not_zero_{lbl_id}:", "    xor cx, cx",
        f".bin_push_{lbl_id}:", "    test ax, ax", f"    jz .bin_pop_{lbl_id}", "    mov dx, ax", "    and dx, 1",
        "    add dl, '0'", "    push dx", "    inc cx", "    shr ax, 1", f"    jmp .bin_push_{lbl_id}",
        f".bin_pop_{lbl_id}:", "    pop dx", "    mov [di], dl", "    inc di", f"    loop .bin_pop_{lbl_id}",
        "    mov byte [di], 0", f".bin_done_{lbl_id}:", "    mov si, str_buffer_temp", "    mov ax, si",
    ])
    return "si"

def _load_var_addr_or_val(ctx, arg, materialize_literals: bool = False) -> None:
    if isinstance(arg, Variable) and arg.name in ctx.parent.variables:
        var_info = ctx.parent.variables[arg.name]
        if var_info.get('type') in _COLLECTION_WITH_RANGE:
            ctx.parent.asm_code.append(f"    mov ax, {var_info.get('label', 'var_' + str(var_info['id']))}")
            return
    elif materialize_literals and isinstance(arg, (ArrayLiteral, TupleLiteral, SetLiteral, DictLiteral)):
        t_info = ctx._materialize_temp_collection(arg)
        if t_info:
            ctx.parent.asm_code.append(f"    mov ax, {t_info.get('label', 'var_' + str(t_info['id']))}")
            return
    ctx._generate_value_to_reg(arg, 'ax')

def gen_format_hex_addr(ctx, args, is_stmt):
    arg = args[0] if args else 0
    if isinstance(arg, int) and not isinstance(arg, bool):
        return _emit_const_str(ctx, f"0x{arg & 0xFFFF:04x}")
    ctx.parent.data_gen.require_str_buffer()
    _load_var_addr_or_val(ctx, arg, materialize_literals=True)
    lbl_id = ctx.parent.get_new_label_id()
    ctx.parent.asm_code.extend([
        "    push cx", "    push dx", "    push di", "    mov di, str_buffer_temp", "    mov byte [di], '0'",
        "    mov byte [di+1], 'x'", "    add di, 2", "    mov cx, 4", f".hex_addr_loop_{lbl_id}:", "    rol ax, 4",
        "    mov dl, al", "    and dl, 0x0F", "    cmp dl, 10", f"    jb .hex_addr_digit_{lbl_id}", "    add dl, 87",
        f"    jmp .hex_addr_store_{lbl_id}", f".hex_addr_digit_{lbl_id}:", "    add dl, '0'",
        f".hex_addr_store_{lbl_id}:", "    mov [di], dl", "    inc di", f"    loop .hex_addr_loop_{lbl_id}",
        "    mov byte [di], 0", "    pop di", "    pop dx", "    pop cx", "    mov si, str_buffer_temp", "    mov ax, si",
    ])
    return "si"

def gen_id(ctx, args, is_stmt):
    _load_var_addr_or_val(ctx, args[0] if args else 0, materialize_literals=False)
    return "ax"

def gen_round(ctx, args, is_stmt):
    arg = args[0]
    if len(args) >= 2:
        ndigits = args[1]
        if isinstance(arg, FloatLiteral) and isinstance(ndigits, int):
            return _emit_float_const(ctx, FloatLiteral.from_float(round(arg.to_float(), ndigits)))
        ctx._load_float_operand(arg, 'dx:ax')
        scale = 10 ** max(0, min(int(ndigits), 4)) if isinstance(ndigits, int) else 100
        lbl = ctx.parent.get_new_label_id()
        if scale <= 1:
            ctx.parent.asm_code.extend(["    cmp ax, 0x8000", f"    jb .round_nd_done_{lbl}", "    inc dx", f".round_nd_done_{lbl}:", "    xor ax, ax"])
        else:
            ctx.parent.asm_code.extend([
                "    push bx", "    push cx", "    mov cx, dx", f"    mov bx, {scale}", "    mul bx", "    cmp ax, 0x8000",
                f"    jb .round_nd_no_inc_{lbl}", "    inc dx", f".round_nd_no_inc_{lbl}:", f"    cmp dx, {scale}",
                f"    jb .round_nd_no_carry_{lbl}", "    xor dx, dx", "    inc cx", f".round_nd_no_carry_{lbl}:",
                f"    mov ax, {scale // 2}", "    div bx", "    mov dx, cx", "    pop cx", "    pop bx",
            ])
        return "dx:ax"
    if isinstance(arg, FloatLiteral):
        ctx.parent.asm_code.append(f"    mov ax, {int(round(arg.to_float()))}")
        return "ax"
    if isinstance(arg, int):
        ctx.parent.asm_code.append(f"    mov ax, {arg}")
        return "ax"
    if ctx._get_expr_type(arg) == 'float':
        ctx._load_float_operand(arg, 'dx:ax')
        lbl = ctx.parent.get_new_label_id()
        ctx.parent.asm_code.extend([
            "    cmp dx, 0", f"    jl .round_neg_{lbl}", "    cmp ax, 0x8000", f"    jb .round_done_{lbl}", "    inc dx",
            f"    jmp .round_done_{lbl}", f".round_neg_{lbl}:", "    cmp ax, 0x8000", f"    ja .round_done_{lbl}",
            "    test ax, ax", f"    jz .round_done_{lbl}", "    inc dx", f".round_done_{lbl}:", "    mov ax, dx",
        ])
        return "ax"
    ctx._generate_value_to_reg(arg, 'ax')
    return "ax"

def gen_abs(ctx, args, is_stmt):
    arg = args[0] if args else 0
    lbl = ctx.parent.get_new_label_id()
    arg_type = ctx._get_expr_type(arg)
    if arg_type == 'complex':
        ctx._load_complex_operand(arg)
        s_var = ctx.parent.data_gen.get_variable(f"__abs_s_{lbl}", 'float', 4)
        g_var = ctx.parent.data_gen.get_variable(f"__abs_g_{lbl}", 'float', 4)
        ctx.parent.asm_code.extend([
            "    push cx", "    push bx", "    mov cx, dx", "    mov bx, ax", "    call float_mul", "    pop bx", "    pop cx",
            "    push dx", "    push ax", "    mov dx, cx", "    mov ax, bx", "    call float_mul", "    pop bx", "    pop cx",
            "    add ax, bx", "    adc dx, cx", "    mov bx, dx", "    or bx, ax", f"    jz .abs_cplx_done_{lbl}",
            f"    mov [var_{s_var['id']}], ax", f"    mov [var_{s_var['id']}+2], dx", "    mov cx, 0", "    mov bx, 32768",
            "    call float_mul", "    add ax, 32768", "    adc dx, 0", f"    mov [var_{g_var['id']}], ax", f"    mov [var_{g_var['id']}+2], dx",
            "    push si", "    mov si, 10", f".abs_sqrt_lp_{lbl}:", f"    mov ax, [var_{s_var['id']}]", f"    mov dx, [var_{s_var['id']}+2]",
            f"    mov bx, [var_{g_var['id']}]", f"    mov cx, [var_{g_var['id']}+2]", "    call float_div",
            f"    add ax, [var_{g_var['id']}]", f"    adc dx, [var_{g_var['id']}+2]", "    mov cx, 0", "    mov bx, 32768",
            "    call float_mul", f"    mov [var_{g_var['id']}], ax", f"    mov [var_{g_var['id']}+2], dx",
            "    dec si", f"    jnz .abs_sqrt_lp_{lbl}", "    pop si", f".abs_cplx_done_{lbl}:",
        ])
        ctx.parent.used_functions.update(['float_mul', 'float_div'])
        return "dx:ax"
    if arg_type == 'float':
        ctx._load_float_operand(arg, 'dx:ax')
        ctx.parent.asm_code.extend(["    cmp dx, 0", f"    jge .abs_fl_done_{lbl}", "    not dx", "    neg ax", "    sbb dx, -1", f".abs_fl_done_{lbl}:"])
        return "dx:ax"
    ctx._generate_value_to_reg(arg, 'ax')
    ctx.parent.asm_code.extend(["    cmp ax, 0", f"    jge .abs_done_{lbl}", "    neg ax", f".abs_done_{lbl}:"])
    return "ax"


# --- Aggregation Builtin Handlers (min, max, sum, any, all) ---

def _emit_minmax(ctx, args, is_max: bool):
    func_name = 'max' if is_max else 'min'
    pos_args = [a for a in args if not isinstance(a, KeywordArgument)]
    default_arg = next((a.value for a in args if isinstance(a, KeywordArgument) and a.name == 'default'), None)
    key_arg = next((a.value for a in args if isinstance(a, KeywordArgument) and a.name == 'key'), None)
    uid = ctx.parent.get_new_label_id()
    if len(pos_args) == 1:
        seq_info = _resolve_iterable_seq_info(ctx, pos_args[0])
        lbl, elem_size = seq_info['label'], seq_info.get('element_size', 2)
        nonempty_lbl, done_lbl = f".mm_nonempty_{uid}", f".mm_done_{uid}"
        ctx.parent.asm_code.extend([f"    cmp word [{lbl}], 0", f"    jg {nonempty_lbl}"])
        if default_arg is not None:
            if elem_size == 64:
                ctx._load_string_arg(default_arg, 'si')
                ctx.parent.asm_code.extend(["    mov ax, si", f"    jmp {done_lbl}"])
            elif elem_size == 4:
                ctx._load_float_operand(default_arg, 'dx:ax')
                ctx.parent.asm_code.append(f"    jmp {done_lbl}")
            else:
                ctx._generate_value_to_reg(default_arg, 'ax')
                ctx.parent.asm_code.append(f"    jmp {done_lbl}")
        else:
            ctx.parent._emit_runtime_raise(10, f"ValueError: {func_name}() arg is an empty sequence")
            empty_ops = [f"    mov si, {lbl}+2", "    mov ax, si"] if elem_size == 64 else (["    xor ax, ax", "    xor dx, dx"] if elem_size == 4 else ["    xor ax, ax"])
            ctx.parent.asm_code.extend([*empty_ops, f"    jmp {done_lbl}"])
        ctx.parent.asm_code.append(f"{nonempty_lbl}:")
        if elem_size == 64:
            use_len_key = (isinstance(key_arg, Variable) and key_arg.name == 'len') or key_arg == 'len'
            use_lower_key = (isinstance(key_arg, Variable) and key_arg.name in ('str.lower', 'lower')) or getattr(key_arg, 'attribute', '') == 'lower'
            ctx.parent.used_functions.add('len_string' if use_len_key else ('strcmp_ci_lex' if use_lower_key else 'strcmp_lex'))
            cmp_ops = ["    call len_string", "    mov bx, ax", "    mov si, di", "    call len_string", "    sub bx, ax", "    mov ax, bx"] if use_len_key else ["    call strcmp_ci_lex" if use_lower_key else "    call strcmp_lex"]
            ctx.parent.asm_code.extend([
                f"    mov cx, [{lbl}]", f"    mov si, {lbl}+2", "    dec cx", f"    jz {done_lbl}", f"    mov di, {lbl}+66",
                f".mm_str_lp_{uid}:", "    push cx", "    push si", "    push di", *cmp_ops, "    pop di", "    pop si", "    pop cx",
                "    cmp ax, 0", f"    {'jge' if is_max else 'jle'} .mm_str_keep_{uid}", "    mov si, di", f".mm_str_keep_{uid}:",
                "    add di, 64", "    dec cx", f"    jnz .mm_str_lp_{uid}", f"{done_lbl}:", "    mov ax, si",
            ])
            return "si"
        if elem_size == 4:
            ctx.parent.asm_code.extend([
                f"    mov cx, [{lbl}]", f"    mov si, {lbl}+2", "    mov ax, [si]", "    mov dx, [si+2]", "    dec cx", f"    jz {done_lbl}",
                "    add si, 4", f".mm_fl_lp_{uid}:", "    cmp [si+2], dx", f"    {'jg' if is_max else 'jl'} .mm_fl_take_{uid}",
                f"    {'jl' if is_max else 'jg'} .mm_fl_keep_{uid}", "    cmp [si], ax", f"    {'jbe' if is_max else 'jae'} .mm_fl_keep_{uid}",
                f".mm_fl_take_{uid}:", "    mov ax, [si]", "    mov dx, [si+2]", f".mm_fl_keep_{uid}:",
                "    add si, 4", "    dec cx", f"    jnz .mm_fl_lp_{uid}", f"{done_lbl}:",
            ])
            return "dx:ax"
        ctx.parent.asm_code.extend([
            f"    mov cx, [{lbl}]", f"    mov si, {lbl}+2", "    mov ax, [si]", "    dec cx", f"    jz {done_lbl}",
            "    add si, 2", f".mm_int_lp_{uid}:", "    cmp [si], ax", f"    {'jle' if is_max else 'jge'} .mm_int_keep_{uid}",
            "    mov ax, [si]", f".mm_int_keep_{uid}:", "    add si, 2", "    dec cx", f"    jnz .mm_int_lp_{uid}", f"{done_lbl}:",
        ])
        return "ax"
    arg_types = [ctx._get_expr_type(a) for a in pos_args]
    if any(t in ('string', 'str_ptr') for t in arg_types):
        ctx.parent.used_functions.add('strcmp_lex')
        v_best = ctx.parent.data_gen.get_variable(f"__mm_sbest_{uid}", 'str_ptr', 2)
        ctx._load_string_arg(pos_args[0], 'si')
        ctx.parent.asm_code.append(f"    mov [var_{v_best['id']}], si")
        for idx, arg in enumerate(pos_args[1:]):
            ctx._load_string_arg(arg, 'di')
            ctx.parent.asm_code.extend([
                f"    mov si, [var_{v_best['id']}]", "    push di", "    call strcmp_lex", "    pop di", "    cmp ax, 0",
                f"    {'jge' if is_max else 'jle'} .mm_sarg_keep_{uid}_{idx}", f"    mov [var_{v_best['id']}], di", f".mm_sarg_keep_{uid}_{idx}:",
            ])
        ctx.parent.asm_code.extend([f"    mov si, [var_{v_best['id']}]", "    mov ax, si"])
        return "si"
    if any(t == 'float' for t in arg_types):
        v_best = ctx.parent.data_gen.get_variable(f"__mm_fbest_{uid}", 'float', 4)
        ctx._load_float_operand(pos_args[0], 'dx:ax')
        ctx.parent.asm_code.extend([f"    mov [var_{v_best['id']}], ax", f"    mov [var_{v_best['id']}+2], dx"])
        for idx, arg in enumerate(pos_args[1:]):
            ctx._load_float_operand(arg, 'dx:ax')
            ctx.parent.asm_code.extend([
                f"    cmp dx, [var_{v_best['id']}+2]", f"    {'jg' if is_max else 'jl'} .mm_farg_take_{uid}_{idx}",
                f"    {'jl' if is_max else 'jg'} .mm_farg_keep_{uid}_{idx}", f"    cmp ax, [var_{v_best['id']}]",
                f"    {'jbe' if is_max else 'jae'} .mm_farg_keep_{uid}_{idx}", f".mm_farg_take_{uid}_{idx}:",
                f"    mov [var_{v_best['id']}], ax", f"    mov [var_{v_best['id']}+2], dx", f".mm_farg_keep_{uid}_{idx}:",
            ])
        ctx.parent.asm_code.extend([f"    mov ax, [var_{v_best['id']}]", f"    mov dx, [var_{v_best['id']}+2]"])
        return "dx:ax"
    v_best = ctx.parent.data_gen.get_variable(f"__mm_ibest_{uid}", 'number', 2)
    ctx._generate_value_to_reg(pos_args[0], 'ax')
    ctx.parent.asm_code.append(f"    mov [var_{v_best['id']}], ax")
    for idx, arg in enumerate(pos_args[1:]):
        ctx._generate_value_to_reg(arg, 'ax')
        ctx.parent.asm_code.extend([
            f"    cmp ax, [var_{v_best['id']}]", f"    {'jle' if is_max else 'jge'} .mm_iarg_keep_{uid}_{idx}",
            f"    mov [var_{v_best['id']}], ax", f".mm_iarg_keep_{uid}_{idx}:",
        ])
    ctx.parent.asm_code.append(f"    mov ax, [var_{v_best['id']}]")
    return "ax"

def make_minmax_handler(is_max: bool) -> Callable:
    """Creates a min or max builtin handler."""
    return lambda ctx, args, is_stmt: _emit_minmax(ctx, args, is_max=is_max)

def gen_sum(ctx, args, is_stmt):
    uid = ctx.parent.get_new_label_id()
    start_arg = args[1] if len(args) >= 2 else 0
    seq_info = _resolve_iterable_seq_info(ctx, args[0])
    lbl, elem_type, elem_size = seq_info['label'], seq_info.get('element_type', 'number'), seq_info.get('element_size', 2)
    if elem_type == 'float' or elem_size == 4 or ctx._get_expr_type(start_arg) == 'float':
        ctx._load_float_operand(start_arg, 'dx:ax')
        step_ins = ("    add ax, [si]", "    adc dx, [si+2]", "    add si, 4") if elem_size == 4 else ("    add dx, [si]", "    add si, 2")
        ctx.parent.asm_code.extend([
            f"    mov cx, [{lbl}]", "    or cx, cx", f"    jz .sum_fl_done_{uid}",
            f"    mov si, {lbl}+2", f".sum_fl_lp_{uid}:", *step_ins,
            "    dec cx", f"    jnz .sum_fl_lp_{uid}", f".sum_fl_done_{uid}:",
        ])
        return "dx:ax"
    if start_arg == 0:
        ctx.parent.asm_code.append("    xor ax, ax")
    else:
        ctx._generate_value_to_reg(start_arg, 'ax')
    step_ins = ("    add ax, [si+60]", "    add si, 64") if elem_size == 64 else ("    add ax, [si]", "    add si, 2")
    ctx.parent.asm_code.extend([
        f"    mov cx, [{lbl}]", "    or cx, cx", f"    jz .sum_int_done_{uid}",
        f"    mov si, {lbl}+2", f".sum_int_lp_{uid}:", *step_ins,
        "    dec cx", f"    jnz .sum_int_lp_{uid}", f".sum_int_done_{uid}:",
    ])
    return "ax"

def _emit_any_all(ctx, args, is_all: bool):
    uid = ctx.parent.get_new_label_id()
    seq_info = _resolve_iterable_seq_info(ctx, args[0])
    lbl, elem_type, elem_size = seq_info['label'], seq_info.get('element_type', 'number'), seq_info.get('element_size', 2)
    short_lbl, done_lbl = f".aa_short_{uid}", f".aa_done_{uid}"
    j_byte, j_word = ('je', 'jz') if is_all else ('jne', 'jnz')
    if elem_size == 64:
        body_ins = [
            "    cmp byte [si+58], 0", f"    jne .aa_numslot_{uid}", "    cmp byte [si], 0", f"    {j_byte} {short_lbl}",
            f"    jmp .aa_next_{uid}", f".aa_numslot_{uid}:", "    mov bx, [si+60]", "    or bx, [si+62]",
            f"    {j_word} {short_lbl}", f".aa_next_{uid}:", "    add si, 64",
        ]
    elif elem_size == 4:
        body_ins = ["    mov bx, [si]", "    or bx, [si+2]", f"    {j_word} {short_lbl}", "    add si, 4"]
    elif elem_type in _COLLECTION_TYPES:
        body_ins = ["    mov bx, [si]", "    cmp word [bx], 0", f"    {j_byte} {short_lbl}", "    add si, 2"]
    else:
        body_ins = ["    cmp word [si], 0", f"    {j_byte} {short_lbl}", "    add si, 2"]
    ctx.parent.asm_code.extend([
        f"    mov ax, {1 if is_all else 0}", f"    mov cx, [{lbl}]", "    or cx, cx", f"    jz {done_lbl}",
        f"    mov si, {lbl}+2", f".aa_lp_{uid}:", *body_ins, "    dec cx", f"    jnz .aa_lp_{uid}",
        f"    jmp {done_lbl}", f"{short_lbl}:", f"    mov ax, {0 if is_all else 1}", f"{done_lbl}:",
    ])
    return "ax"

def make_any_all_handler(is_all: bool) -> Callable:
    """Creates an any() or all() boolean aggregation handler."""
    return lambda ctx, args, is_stmt: _emit_any_all(ctx, args, is_all=is_all)


# --- Declarative Builtin Specification Table ---

_COLLECTION_SPECS: Sequence[Tuple[str, str]] = (
    ('range', 'range'), ('list', 'array'), ('tuple', 'tuple'), ('set', 'set'),
    ('frozenset', 'frozenset'), ('dict', 'dict'), ('sorted', 'array'), ('reversed', 'array'),
    ('filter', 'array'), ('map', 'array'), ('zip', 'array'), ('enumerate', 'array'),
)

BUILTIN_SPECS: List[BuiltinSpec] = [
    BuiltinSpec(None, 'print', 'none', ('print_string', 'print_newline'), gen_print, category='io'),
    BuiltinSpec(None, 'len', 'number', ('len_string',), gen_len, category='collection'),
    BuiltinSpec(None, 'pop_char', 'none', ('str_pop',), make_asm_call_handler('str_pop_proc', 'none', load_str_reg='si'), category='string'),
    BuiltinSpec(None, 'input', 'string', ('print_string_no_newline', 'read_string', 'print_colored'), gen_input, category='io'),
    BuiltinSpec(None, 'input_num', 'number', ('print_string_no_newline', 'read_number', 'print_colored'), gen_input_num, category='io'),
    BuiltinSpec(None, 'int', 'number', (), gen_int, category='type_conversion'),
    BuiltinSpec(None, 'float', 'float', (), gen_float, category='type_conversion'),
    BuiltinSpec(None, 'complex', 'complex', (), gen_complex, category='type_conversion'),
    BuiltinSpec(None, 'str', 'string', ('int_to_string',), gen_str, category='type_conversion'),
    BuiltinSpec(None, '__format_spec__', 'string', (), gen_format_spec, category='formatting'),
    BuiltinSpec(None, 'type', 'string', (), gen_type, category='reflection'),
    BuiltinSpec(None, 'chr', 'string', (), gen_chr, category='type_conversion'),
    BuiltinSpec(None, 'ord', 'number', (), gen_ord, category='type_conversion'),
    BuiltinSpec(None, 'round', 'number', (), gen_round, category='numeric'),
    BuiltinSpec(None, '__format_bin__', 'string', (), gen_format_bin, category='base_conversion'),
    BuiltinSpec(None, '__format_hex_addr__', 'string', (), gen_format_hex_addr, aliases=((None, 'hex'),), category='base_conversion'),
    BuiltinSpec(None, 'id', 'number', (), gen_id, category='reflection'),
    BuiltinSpec(None, 'abs', 'number', (), gen_abs, category='numeric'),
    BuiltinSpec(None, 'getch', 'number', ('getch',), make_asm_call_handler('getch', 'ax'), category='hardware'),
    BuiltinSpec(None, 'check_key', 'number', ('read_char',), make_asm_call_handler('check_key_proc', 'ax'), aliases=(('keyb', 'check_key'),), category='hardware'),
    BuiltinSpec('keyb', 'ctrl', 'number', (), make_inline_asm_handler(("    push ds", "    xor ax, ax", "    mov ds, ax", "    mov al, [0x0417]", "    pop ds", "    and ax, 4", "    shr ax, 2"), 'ax'), aliases=((None, 'ctrl_pressed'),), category='hardware'),
    BuiltinSpec(None, 'cpu_idle', 'none', (), make_inline_asm_handler(("    sti", "    hlt"), 'none'), aliases=((None, 'yield'), ('cpu', 'idle'), ('cpu', 'sleep'), ('cpu', 'hlt')), category='hardware'),
    BuiltinSpec(None, 'min', 'number', (), make_minmax_handler(is_max=False), category='aggregation'),
    BuiltinSpec(None, 'max', 'number', (), make_minmax_handler(is_max=True), category='aggregation'),
    BuiltinSpec(None, 'sum', 'number', (), gen_sum, category='aggregation'),
    BuiltinSpec(None, 'any', 'bool', (), make_any_all_handler(is_all=False), category='aggregation'),
    BuiltinSpec(None, 'all', 'bool', (), make_any_all_handler(is_all=True), category='aggregation'),
    *(BuiltinSpec(None, fn, rt, (), make_collection_builtin_handler(fn), category='collection') for fn, rt in _COLLECTION_SPECS),
]

def register_declarative_builtins(registry: LibraryRegistry) -> None:
    """Registers all declarative builtin specifications into the given LibraryRegistry."""
    for spec in BUILTIN_SPECS:
        for sig in spec.to_signatures():
            registry.register_signature(sig)

register_builtins = register_declarative_builtins
register_module = register_declarative_builtins
_SPEC_HANDLERS = {spec.name: spec.handler for spec in BUILTIN_SPECS}
gen_pop_char, gen_getch, gen_check_key, gen_keyb_ctrl, gen_cpu_idle, gen_min, gen_max, gen_any, gen_all, gen_range, gen_list, gen_tuple, gen_set, gen_frozenset, gen_dict, gen_sorted, gen_reversed, gen_filter, gen_map, gen_zip, gen_enumerate = (_SPEC_HANDLERS[k] for k in ('pop_char', 'getch', 'check_key', 'ctrl', 'cpu_idle', 'min', 'max', 'any', 'all', 'range', 'list', 'tuple', 'set', 'frozenset', 'dict', 'sorted', 'reversed', 'filter', 'map', 'zip', 'enumerate'))
