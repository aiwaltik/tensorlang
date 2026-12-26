print_number32:
    push ax
    push bx
    push cx
    push dx
    mov cx, 8
    mov bx, dx
    xchg bx, ax
    mov dx, bx
print_number32_loop:
    rol dx, 4
    mov ax, dx
    and al, 0x0F
    cmp al, 10
    jl .digit
    add al, 'A' - 10
    jmp .out
.digit:
    add al, '0'
.out:
    call print_char
    loop print_number32_loop
    pop dx
    pop cx
    pop bx
    pop ax
    ret
