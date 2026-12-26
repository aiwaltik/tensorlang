from tensorlang.ast import Variable

try:
    from tensorlang.runtime import registry
except Exception:
    registry = None


def _pmode_enable_a20(expr_gen, args, is_stmt=False):
    asm = expr_gen.parent.asm_code
    asm.append("    ; --- pmode.enable_a20 ---")
    asm.append("    in al, 0x92")
    asm.append("    or al, 2")
    asm.append("    out 0x92, al")
    asm.append("    xor ah, ah")
    return 'ax'


def _pmode_cli_hlt(expr_gen, args, is_stmt=False):
    asm = expr_gen.parent.asm_code
    asm.append("    ; --- pmode.cli_hlt ---")
    asm.append("    cli")
    asm.append("    hlt")
    return 'ax'


def _pmode_cr0_read(expr_gen, args, is_stmt=False):
    asm = expr_gen.parent.asm_code
    asm.append("    ; --- pmode.cr0_read ---")
    asm.append("    mov eax, cr0")
    return 'ax'


def _pmode_cr0_write(expr_gen, args, is_stmt=False):
    if not args:
        raise ValueError("pmode.cr0_write requires 1 argument (val)")
    asm = expr_gen.parent.asm_code
    asm.append("    ; --- pmode.cr0_write ---")
    expr_gen._generate_value_to_reg(args[0], 'ax')
    asm.append("    movzx eax, ax")
    asm.append("    mov cr0, eax")
    return 'ax'


def _pmode_vram32_banner(expr_gen, args, is_stmt=False):
    if not args:
        raise ValueError("pmode.vram32_Banner requires at least 1 argument (text[, attr])")
    asm = expr_gen.parent.asm_code
    lbl = expr_gen.parent.get_new_label_id()
    banner_comment = f" {args[0]}" if isinstance(args[0], str) else ""
    asm.append(f"    ; --- pmode.vram32_Banner (VRAM 0xB8000 + Serial 0x3F8){banner_comment} ---")
    expr_gen._load_string_arg(args[0], 'si')
    asm.append("    push si")
    attr_arg = args[1] if len(args) > 1 else 0x1F
    expr_gen._generate_value_to_reg(attr_arg, 'bx')
    asm.append("    pop si")
    asm.append("    push es")
    asm.append("    push di")
    asm.append("    mov ax, 0xB800          ; VRAM 0xB8000")
    asm.append("    mov es, ax")
    asm.append("    xor di, di")
    asm.append("    mov ah, bl")
    asm.append(f"vram32_loop_{lbl}:")
    asm.append("    lodsb")
    asm.append("    test al, al")
    asm.append(f"    jz vram32_done_{lbl}")
    asm.append("    mov [es:di], ax         ; write to VRAM 0xB8000")
    asm.append("    add di, 2")
    asm.append("    mov dx, 0x3F8")
    asm.append("    out dx, al")
    asm.append(f"    jmp vram32_loop_{lbl}")
    asm.append(f"vram32_done_{lbl}:")
    asm.append("    mov dx, 0x3F8")
    asm.append("    mov al, 0x0D")
    asm.append("    out dx, al")
    asm.append("    mov al, 0x0A")
    asm.append("    out dx, al")
    asm.append("    pop di")
    asm.append("    pop es")
    asm.append("    xor ax, ax")
    return 'ax'


def _cpu_call_ptr(expr_gen, args, is_stmt=False):
    if not args:
        raise ValueError("cpu.call_ptr requires at least 1 argument (fn_addr)")
    asm = expr_gen.parent.asm_code
    asm.append("    ; --- cpu.call_ptr ---")
    saved_vars = expr_gen._push_current_function_locals()
    fptr_arg_infos = []
    for i, arg in enumerate(args[1:]):
        arg_info = expr_gen.parent.data_gen.get_variable(f"__fptr_arg_{i}", 'number', 2)
        fptr_arg_infos.append(arg_info)
        expr_gen._generate_value_to_reg(arg, 'bx')
        asm.append("    push bx")
    for arg_info in reversed(fptr_arg_infos):
        asm.append(f"    pop word [var_{arg_info['id']}]")
    fn_target = args[0]
    if isinstance(fn_target, Variable):
        if hasattr(expr_gen.parent, 'address_taken_funcs'):
            expr_gen.parent.address_taken_funcs.add(fn_target.name)
        if (
            fn_target.name in getattr(expr_gen.parent, 'user_functions', {})
            and fn_target.name not in getattr(expr_gen.parent, 'variables', {})
        ):
            asm.append(f"    mov bx, user_func_{fn_target.name}_fptr")
        else:
            expr_gen._generate_value_to_reg(fn_target, 'bx')
    else:
        expr_gen._generate_value_to_reg(fn_target, 'bx')
    asm.append("    call bx")
    expr_gen._pop_current_function_locals(saved_vars)
    return 'ax'


def _cpu_lgdt_default(expr_gen, args, is_stmt=False):
    asm = expr_gen.parent.asm_code
    asm.append("    ; --- cpu.lgdt_default ---")
    asm.append("    nop")
    asm.append("    xor ax, ax")
    return 'ax'


def _vga_clear(expr_gen, args, is_stmt=False):
    asm = expr_gen.parent.asm_code
    lbl = expr_gen.parent.get_new_label_id()
    asm.append("    ; --- vga.Clear ---")
    if args:
        expr_gen._generate_color_or_value_to_reg(args[0], 'ax')
    else:
        asm.append("    xor ax, ax")
    asm.append("    push es")
    asm.append("    push di")
    asm.append("    push cx")
    if getattr(expr_gen.parent, 'custom_org', None) is None:
        asm.extend([
            "    cmp byte [current_vga_mode], 0x13",
            f"    jne .vga_clr_text_{lbl}",
            "    mov ah, al",
            "    mov cx, [vga_framebuffer]",
            "    mov es, cx",
            "    xor di, di",
            "    mov cx, 32000",
            "    cld",
            "    rep stosw",
            f"    jmp .vga_clr_done_{lbl}",
            f".vga_clr_text_{lbl}:",
        ])
    asm.extend([
        "    shl al, 4",
        "    or al, 0x0F",
        "    mov ah, al",
        "    mov al, 0x20",
        "    mov cx, 0xB800",
        "    mov es, cx",
        "    xor di, di",
        "    mov cx, 2000",
        "    cld",
        "    rep stosw",
        "    xor cx, cx",
        "    mov es, cx",
        "    mov word [es:0x0450], 0",
        "    smsw cx",
        "    test cl, 1",
        f"    jnz .vga_clr_done_{lbl}",
        "    push bx",
        "    push dx",
        "    mov ah, 0x02",
        "    xor bh, bh",
        "    xor dx, dx",
        "    int 0x10",
        "    pop dx",
        "    pop bx",
        f".vga_clr_done_{lbl}:",
        "    pop cx",
        "    pop di",
        "    pop es",
        "    xor ax, ax",
    ])
    return 'ax'


def _reg_fn(reg, module, name, fn, return_type='int'):
    if hasattr(reg, 'register'):
        reg.register(module, name, return_type, [])(fn)
    elif hasattr(reg, 'register_function'):
        reg.register_function(module, name, fn, return_type=return_type)


def register_module(reg):
    if reg is None:
        return
    _reg_fn(reg, 'pmode', 'enable_a20', _pmode_enable_a20, return_type='int')
    _reg_fn(reg, 'pmode', 'cli_hlt', _pmode_cli_hlt, return_type='int')
    _reg_fn(reg, 'pmode', 'cr0_read', _pmode_cr0_read, return_type='int')
    _reg_fn(reg, 'pmode', 'cr0_write', _pmode_cr0_write, return_type='int')
    _reg_fn(reg, 'pmode', 'vram32_Banner', _pmode_vram32_banner, return_type='int')
    _reg_fn(reg, 'pmode', 'vram32_banner', _pmode_vram32_banner, return_type='int')
    _reg_fn(reg, 'cpu', 'call_ptr', _cpu_call_ptr, return_type='int')
    _reg_fn(reg, 'cpu', 'lgdt_default', _cpu_lgdt_default, return_type='int')
    _reg_fn(reg, 'vga', 'Clear', _vga_clear, return_type='int')
    _reg_fn(reg, 'vga', 'clear', _vga_clear, return_type='int')


if registry is not None:
    register_module(registry)

