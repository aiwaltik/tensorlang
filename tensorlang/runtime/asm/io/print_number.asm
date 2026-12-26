print_number:
    push ax
    push bx
    push cx
    push dx
    ; Проверяем знак
    test ax, ax
    jns .positive
    push ax
    mov al, '-'
    call print_char
    pop ax
    neg ax           ; делаем положительным
.positive:
    mov cx, 0
    mov bx, 10
    cmp ax, 0
    jne .divide
    mov al, '0'
    call print_char
    jmp .done
.divide:
    xor dx, dx
    div bx
    push dx
    inc cx
    or ax, ax
    jnz .divide
.digits:
    pop ax
    add al, '0'
    call print_char
    loop .digits
.done:
    pop dx
    pop cx
    pop bx
    pop ax
    ret
