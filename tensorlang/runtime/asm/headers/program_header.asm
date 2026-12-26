[BITS 16]
[ORG 0x0000]

    jmp short program_start
    db 'TLX1'
    dw _bss_start
    dw _bss_end
    dw 0x1000
    dw 0x0000
    dw 0x0500
program_start:
    ; Настраиваем регистры данных на сегмент программы (куда нас загрузило ядро)
    push cs
    pop ds
    push cs
    pop es
    ; Стек (SS:SP) оставляем тот, который предоставило ядро
    cld
    mov di, _bss_start
    mov cx, _bss_end
    sub cx, di
    jz .bss_zero_done
    xor al, al
    rep stosb
.bss_zero_done:
    xor ax, ax
    mov es, ax
    cmp byte [es:0x04F0], 0
    jne .color_init_done
    mov byte [es:0x04F0], 0x0F
    mov byte [es:0x04F1], 1
.color_init_done:
    push cs
    pop es
