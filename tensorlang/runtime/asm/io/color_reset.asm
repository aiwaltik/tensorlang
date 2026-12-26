color_reset:
    push es
    xor ax, ax
    mov es, ax
    mov byte [es:0x04F0], 0x0F
    mov byte [es:0x04F1], 1
    pop es
    ret
