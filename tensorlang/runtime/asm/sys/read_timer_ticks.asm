read_timer_ticks:
    push ds
    xor ax, ax
    mov ds, ax
    mov ax, [0x046C]
    mov dx, [0x046E]
    pop ds
    ret
