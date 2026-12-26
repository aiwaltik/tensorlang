import re
from typing import List, Optional, Tuple
from tensorlang.ast import FunctionDefStatement


def parse_irq_handler_decorator(decorators: Optional[List[str]]) -> Optional[int]:
    """Parse @irq.handler or @irq.handler(vec) decorator on a function.

    Returns:
        int (0..255): Auto-installed interrupt vector number if @irq.handler(vec) is present.
        -1: If @irq.handler (without vector argument) is present.
        None: If no irq.handler decorator is present.
    """
    if not decorators:
        return None
    for dec in decorators:
        m = re.match(
            r'^@?(?:[a-zA-Z0-9_]+_)?irq\.handler(?:\s*\(\s*(0x[0-9a-fA-F]+|\d+)\s*\))?$',
            dec.strip(),
        )
        if m:
            arg_str = m.group(1)
            if arg_str is not None:
                return int(arg_str, 0) & 0xFF
            return -1
    return None


def emit_isr_stub_for_function(
    stmt_gen,
    stmt: FunctionDefStatement,
    param_infos: List[dict],
    vec_num: Optional[int],
) -> None:
    """Emit the 16-bit x86 Unified 12-Word Interrupt/Context Stack Frame ISR stub."""
    stmt_gen.parent.used_functions.add('irq_sys_globals')
    if vec_num is not None and vec_num >= 0:
        entry = (vec_num, stmt.name)
        if entry not in stmt_gen.parent.auto_irq_vectors:
            stmt_gen.parent.auto_irq_vectors.append(entry)

    lines = [
        "",
        f"isr_stub_{stmt.name}:",
        "    push ax",
        "    push cx",
        "    push dx",
        "    push bx",
        "    push bp",
        "    push si",
        "    push di",
        "    push ds",
        "    push es",
        "    mov bp, sp",
        "    push word [cs:irq_caller_es]",
        "    push word [cs:irq_caller_ds]",
        "    push word [cs:irq_caller_ss]",
        "    push word [cs:irq_caller_sp]",
        "    push word [cs:irq_out_ax]",
        "    push word [cs:irq_out_bx]",
        "    push word [cs:irq_out_cx]",
        "    push word [cs:irq_out_dx]",
        "    mov [cs:irq_caller_es], es",
        "    mov [cs:irq_caller_ds], ds",
        "    mov [cs:irq_caller_ss], ss",
        "    mov [cs:irq_caller_sp], bp",
        "    mov ax, [bp + 20]",
        "    mov [cs:irq_caller_cs], ax",
        "    mov ax, [bp + 16]",
        "    mov [cs:irq_out_ax], ax",
        "    mov ax, [bp + 10]",
        "    mov [cs:irq_out_bx], ax",
        "    mov ax, [bp + 14]",
        "    mov [cs:irq_out_cx], ax",
        "    mov ax, [bp + 12]",
        "    mov [cs:irq_out_dx], ax",
        "    mov ax, cs",
        "    mov ds, ax",
        "    mov es, ax",
        "    mov byte [irq_has_override], 0",
    ]

    reg_sources = ['irq_out_ax', 'irq_out_bx', 'irq_out_cx', 'irq_out_dx']
    for i, p_info in enumerate(param_infos[:4]):
        lines.extend([
            f"    mov ax, [{reg_sources[i]}]",
            f"    mov [var_{p_info['id']}], ax",
        ])

    lines.extend([
        f"    call user_func_{stmt.name}",
        "    pop word [cs:irq_out_dx]",
        "    pop word [cs:irq_out_cx]",
        "    pop word [cs:irq_out_bx]",
        "    pop word [cs:irq_out_ax]",
        "    pop word [cs:irq_caller_sp]",
        "    pop word [cs:irq_caller_ss]",
        "    pop word [cs:irq_caller_ds]",
        "    pop word [cs:irq_caller_es]",
        "    cmp byte [cs:irq_has_override], 0",
        f"    je .no_stack_switch_{stmt.name}",
        "    mov ss, [cs:irq_override_ss]",
        "    mov sp, [cs:irq_override_sp]",
        "    mov byte [cs:irq_has_override], 0",
        f".no_stack_switch_{stmt.name}:",
        "    pop es",
        "    pop ds",
        "    pop di",
        "    pop si",
        "    pop bp",
        "    pop bx",
        "    pop dx",
        "    pop cx",
        "    pop ax",
        "    iret",
    ])
    stmt_gen.emit_lines(lines)


def build_auto_ivt_install_lines(auto_irq_vectors: List[Tuple[int, str]]) -> List[str]:
    """Build main-entry IVT installation lines for all @irq.handler(vec) functions."""
    if not auto_irq_vectors:
        return []
    lines = [
        "    push ax",
        "    push es",
        "    pushf",
        "    cli",
        "    xor ax, ax",
        "    mov es, ax",
    ]
    for vec_num, fn_name in auto_irq_vectors:
        lines.extend([
            f"    mov word [es:{vec_num * 4}], isr_stub_{fn_name}",
            f"    mov [es:{vec_num * 4 + 2}], cs",
        ])
    lines.extend([
        "    popf",
        "    pop es",
        "    pop ax",
    ])
    return lines
