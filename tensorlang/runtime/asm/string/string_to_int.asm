string_to_int:
    push bx
    push cx
    push dx
    push si
    push di

    xor dx, dx          ; результат будем хранить в dx
    xor di, di          ; бит 0 = знак минус, бит 1 = встречена хотя бы одна цифра
    mov bx, 10          ; основание

.skip_ws:
    lodsb
    cmp al, ' '
    je .skip_ws
    cmp al, 9
    je .skip_ws
    cmp al, 13
    je .skip_ws
    cmp al, 10
    je .skip_ws

    cmp al, '-'
    jne .check_plus
    or di, 1
    lodsb
    jmp .digit_loop
.check_plus:
    cmp al, '+'
    jne .digit_loop
    lodsb

.digit_loop:
    cmp al, 0
    je .check_done
    cmp al, ' '
    je .skip_trail_ws
    cmp al, 9
    je .skip_trail_ws
    cmp al, 13
    je .skip_trail_ws
    cmp al, 10
    je .skip_trail_ws

    cmp al, '0'
    jb .error
    cmp al, '9'
    ja .error

    or di, 2
    sub al, '0'
    mov cl, al
    xor ch, ch

    mov ax, dx
    mul bx
    add ax, cx
    mov dx, ax

    lodsb
    jmp .digit_loop

.skip_trail_ws:
    lodsb
    cmp al, 0
    je .check_done
    cmp al, ' '
    je .skip_trail_ws
    cmp al, 9
    je .skip_trail_ws
    cmp al, 13
    je .skip_trail_ws
    cmp al, 10
    je .skip_trail_ws
    jmp .error

.check_done:
    test di, 2
    jz .error
    test di, 1
    jz .positive
    neg dx
.positive:
    mov ax, dx
    clc
    jmp .done

.error:
    xor ax, ax
    stc

.done:
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret
