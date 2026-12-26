float_to_string:
    push ax
    push bx
    push cx
    push dx
    push si
    push bp
    pushf

    mov [float_to_string_buf_start], di   ; сохраняем начало буфера

    ; проверка знака
    test dh, 80h
    jz .positive
    mov byte [di], '-'
    inc di
    not ax
    not dx
    add ax, 1
    adc dx, 0
    mov word [float_to_string_buf_start], di
.positive:
    push ax              ; сохраняем дробную часть
    mov ax, dx           ; целая часть в ax
    call int_to_string   ; di указывает за последней цифрой целой части
    mov bp, di           ; bp = адрес точки
    mov al, '.'
    stosb
    pop ax               ; восстанавливаем дробную часть

    ; генерируем 5 дробных цифр
    mov cx, 5
.digit_loop:
    xor dx, dx
    mov bx, 10
    mul bx               ; dx:ax = ax * 10
    push ax
    mov al, dl           ; dl = цифра 0-9
    add al, '0'
    stosb
    pop ax
    loop .digit_loop

    ; округление: проверяем 5-ю цифру
    dec di
    cmp byte [di], '5'
    jb .no_round

    mov si, di           ; si = &5-я цифра
    mov cx, 4
.round_loop:
    dec si
    cmp si, bp           ; дошли до точки?
    je .integer_carry
    cmp byte [si], '9'
    jne .inc_digit
    mov byte [si], '0'
    loop .round_loop
    ; все 4 цифры были '9' → перенос в целую часть
.integer_carry:
    mov si, bp           ; точка
    dec si               ; последняя цифра целой части
.carry_loop:
    inc byte [si]
    cmp byte [si], '9'+1
    jbe .round_done      ; если не больше '9', всё готово
    mov byte [si], '0'
    dec si
    cmp si, [float_to_string_buf_start]
    jb .insert_one
    jmp .carry_loop
.insert_one:
    ; сдвигаем строку на 1 вправо и вставляем '1'
    mov si, di           ; di пока ещё указывает на 5-ю цифру (до сдвига)
    mov cx, si
    sub cx, [float_to_string_buf_start]
    inc cx
    std
    mov di, si
    inc di
    rep movsb
    cld
    mov di, [float_to_string_buf_start]
    mov byte [di], '1'
    jmp .round_done
.inc_digit:
    inc byte [si]
    jmp .round_done
.no_round:
.round_done:
    ; устанавливаем di за 4-й дробной цифрой
    mov di, bp
    add di, 5
    mov byte [di], 0
    dec di              ; di = &5-я цифра

    ; удаление незначащих нулей
.remove_zeros:
    cmp di, bp
    jbe .check_dot
    cmp byte [di], '0'
    jne .check_dot
    mov byte [di], 0
    dec di
    jmp .remove_zeros
.check_dot:
    cmp byte [di], '.'
    jne .terminate
    inc di
    mov byte [di], '0'
.terminate:
    inc di
    mov byte [di], 0

    popf
    pop bp
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret
