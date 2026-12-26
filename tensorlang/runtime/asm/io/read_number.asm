read_number:
    push bx
    push cx
    push dx
    xor bx, bx
    xor cx, cx
read_number_digit:
    call read_char
    cmp al, 0x03
    je read_number_ctrl_c
    cmp al, 0x0D
    je read_number_done
    cmp al, '0'
    jb read_number_digit
    cmp al, '9'
    ja read_number_digit
    call print_char
    sub al, '0'
    mov cl, al
    mov ax, bx
    mov bx, 10
    mul bx
    add ax, cx
    mov bx, ax
    jmp read_number_digit
read_number_ctrl_c:
    mov al, '^'
    call print_char
    mov al, 'C'
    call print_char
    xor bx, bx
read_number_done:
    call print_newline
    mov ax, bx
    pop dx
    pop cx
    pop bx
    ret
