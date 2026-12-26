cos:
    push bx
    push cx
    push dx
    ; Приведение угла к 0-359
    mov bx, 360
    xor dx, dx
    div bx
    mov ax, dx
    ; cos(x) = sin(90 - x)
    mov bx, 90
    sub bx, ax
    ; Приводим результат к 0-359
    cmp bx, 0
    jge .positive
    add bx, 360
.positive:
    mov ax, bx
    call sin
    pop dx
    pop cx
    pop bx
    ret
