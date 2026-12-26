os_get_arg:
    ; Выход: ax, si = указатель на str_buffer с аргументом
    push ds
    push es
    push cx
    push di
    push cs
    pop es
    mov ax, 0x0800
    mov ds, ax
    cmp word [0x0000], 0x4C4B
    jne .from_bda
    cmp byte [0x0100], 0
    je .from_bda
    mov si, 0x0100
    jmp .copy_arg
.from_bda:
    xor ax, ax
    mov ds, ax
    mov si, 0x0500
.copy_arg:
    mov di, str_buffer
    mov cx, 240
.loop:
    lodsb
    stosb
    cmp al, 0
    je .done
    loop .loop
    mov byte [es:di], 0
.done:
    pop di
    pop cx
    pop es
    pop ds
    mov si, str_buffer
    mov ax, str_buffer
    ret
