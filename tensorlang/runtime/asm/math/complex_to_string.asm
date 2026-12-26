; Преобразование комплексного числа в строку
; Вход: dx:ax = действительная часть (16.16), cx:bx = мнимая часть (16.16), di = буфер
; Выход: di указывает на завершающий 0
complex_to_string:
    push ax
    push bx
    push cx
    push dx
    push si
    push bp

    ; Проверяем, равна ли действительная часть (dx:ax) нулю
    mov si, dx
    or si, ax
    jz .pure_imag

    mov byte [di], '('
    inc di

    ; Форматируем действительную часть (dx:ax)
    or ax, ax
    jnz .real_float
    mov ax, dx
    call int_to_string
    jmp .after_real
.real_float:
    call float_to_string
.after_real:
    ; Проверяем знак мнимой части (cx:bx)
    test ch, 80h
    jnz .imag_has_sign
    mov byte [di], '+'
    inc di
.imag_has_sign:
    or bx, bx
    jnz .imag_float
    mov ax, cx
    call int_to_string
    jmp .after_imag
.imag_float:
    mov dx, cx
    mov ax, bx
    call float_to_string
.after_imag:
    mov byte [di], 'j'
    inc di
    mov byte [di], ')'
    inc di
    mov byte [di], 0
    jmp .done

.pure_imag:
    or bx, bx
    jnz .pure_imag_float
    mov ax, cx
    call int_to_string
    jmp .pure_imag_done
.pure_imag_float:
    mov dx, cx
    mov ax, bx
    call float_to_string
.pure_imag_done:
    mov byte [di], 'j'
    inc di
    mov byte [di], 0

.done:
    pop bp
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret
