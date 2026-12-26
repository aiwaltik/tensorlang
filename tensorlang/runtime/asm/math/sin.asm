sin:
    push bx
    push cx
    push dx
    ; Приведение угла к 0-359
    mov bx, 360
    xor dx, dx
    div bx               ; ax = угол, dx = остаток
    mov ax, dx           ; теперь ax в 0-359
    ; Определяем квадрант
    cmp ax, 90
    jl .quadrant1
    cmp ax, 180
    jl .quadrant2
    cmp ax, 270
    jl .quadrant3
    jmp .quadrant4
.quadrant1:
    ; угол уже в ax
    xor bx, bx           ; знак +
    jmp .get_value
.quadrant2:
    mov bx, 180
    sub bx, ax           ; bx = 180 - ax
    mov ax, bx
    xor bx, bx           ; знак +
    jmp .get_value
.quadrant3:
    sub ax, 180
    mov bx, 1            ; знак -
    jmp .get_value
.quadrant4:
    mov bx, 360
    sub bx, ax           ; bx = 360 - ax
    mov ax, bx
    mov bx, 1            ; знак -
.get_value:
    ; ax = угол 0-90
    shl ax, 1            ; *2 для индексации слов
    mov si, sin_table
    add si, ax
    mov ax, [si]         ; значение sin * 1000
    or bx, bx
    jz .done
    neg ax
.done:
    pop dx
    pop cx
    pop bx
    ret
