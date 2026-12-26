uint_to_string:
    push ax
    push bx
    push cx
    push dx
    push si
    mov si, di
    cmp ax, 0
    jne uitos_not_zero
    mov byte [di], '0'
    inc di
    mov byte [di], 0
    jmp uitos_done
uitos_not_zero:
    mov bx, 10
    mov cx, 0
uitos_divide:
    xor dx, dx
    div bx
    push dx
    inc cx
    or ax, ax
    jnz uitos_divide
uitos_write:
    pop ax
    add al, '0'
    mov [di], al
    inc di
    loop uitos_write
    mov byte [di], 0
uitos_done:
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret
