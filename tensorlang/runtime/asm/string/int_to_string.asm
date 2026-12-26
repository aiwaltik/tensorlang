int_to_string:
    push ax
    push bx
    push cx
    push dx
    push si
    mov si, di
    cmp ax, 0
    jne itos_not_zero
    mov byte [di], '0'
    inc di
    mov byte [di], 0
    jmp itos_done
itos_not_zero:
    mov bx, 10
    mov cx, 0
    cmp ax, 0
    jge itos_positive
    neg ax
    mov byte [si], '-'
    inc si
    inc di
itos_positive:
itos_divide:
    xor dx, dx
    div bx
    push dx
    inc cx
    or ax, ax
    jnz itos_divide
itos_write:
    pop ax
    add al, '0'
    mov [di], al
    inc di
    loop itos_write
    mov byte [di], 0
itos_done:
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret
