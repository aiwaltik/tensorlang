net_parse_ip_str:
    ; Проверяет, является ли строка в SI форматом x.x.x.x
    ; Если да, записывает 4 байта в DI и возвращает ax=1, иначе ax=0
    push bx
    push cx
    push dx
    push si
    push di
    mov bx, 0           ; Индекс октета (0..3)
.next_octet:
    xor dx, dx          ; Значение числа
    xor cx, cx          ; Количество цифр
.digit_loop:
    lodsb
    cmp al, '0'
    jb .check_sep
    cmp al, '9'
    ja .check_sep
    sub al, '0'
    xor ah, ah
    push ax
    mov ax, dx
    mov dl, 10
    mul dl
    mov dx, ax
    pop ax
    add dx, ax
    cmp dx, 255
    ja .ip_fail
    inc cx
    jmp .digit_loop
.check_sep:
    jcxz .ip_fail       ; Если не было цифр
    mov [di + bx], dl   ; Сохраняем октет
    inc bx
    cmp bx, 4
    je .check_end
    cmp al, '.'
    jne .ip_fail
    jmp .next_octet
.check_end:
    cmp al, 0
    je .ip_ok
    cmp al, ' '
    je .ip_ok
    cmp al, 13
    je .ip_ok
    cmp al, 10
    je .ip_ok
.ip_fail:
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    xor ax, ax
    ret
.ip_ok:
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    mov ax, 1
    ret
