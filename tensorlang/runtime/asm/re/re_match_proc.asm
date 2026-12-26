re_match_proc:
    ; Вход: si = строка, di = паттерн; Выход: ax = 1 (совпадение в начале) или 0 (нет)
    push bx
    push cx
    push dx
    push si
    push di
    cmp byte [di], '^'
    jne .loop
    inc di
.loop:
    mov bl, [di]
    cmp bl, 0
    je .success        ; конец паттерна -> успех
    cmp bl, '$'
    jne .check_token
    cmp byte [di+1], 0
    jne .check_token
    cmp byte [si], 0
    je .success
    jmp .fail
.check_token:
    mov bh, 0          ; флаг экранирования
    cmp bl, '\\'
    jne .check_quant
    mov bh, 1
    inc di
    mov bl, [di]
.check_quant:
    mov cl, [di+1]
    cmp cl, '*'
    je .star
    cmp cl, '+'
    je .plus
    ; Обычный символ
    mov al, [si]
    cmp al, 0
    je .fail
    call .match_char
    jne .fail
    inc si
    inc di
    jmp .loop
.plus:
    mov al, [si]
    cmp al, 0
    je .fail
    call .match_char
    jne .fail
    inc si
    ; переходим в логику '*'
.star:
    inc di
    inc di             ; пропускаем символ и '*' / '+'
    mov dx, si         ; запоминаем начало совпадений со звездочкой
.star_consume:
    mov al, [si]
    cmp al, 0
    je .star_backtrack
    call .match_char
    jne .star_backtrack
    inc si
    jmp .star_consume
.star_backtrack:
    ; Проверяем оставшийся паттерн от si вниз до dx
.try_tail:
    push si
    push di
    call re_match_proc
    pop di
    pop si
    cmp ax, 1
    je .done
    cmp si, dx
    je .fail
    dec si
    jmp .try_tail
.match_char:
    cmp bh, 1
    je .escaped
    cmp bl, '.'
    je .any
    cmp al, bl
    ret
.any:
    cmp al, 0
    ret
.escaped:
    cmp bl, 'd'
    je .is_digit
    cmp bl, 'w'
    je .is_word
    cmp bl, 's'
    je .is_space
    cmp bl, 'x'
    je .is_hex
    cmp al, bl
    ret
.is_digit:
    cmp al, '0'
    jb .not_eq
    cmp al, '9'
    ja .not_eq
    cmp al, al         ; ZF=1
    ret
.is_word:
    cmp al, '0'
    jb .not_eq
    cmp al, '9'
    jbe .eq
    cmp al, 'A'
    jb .not_eq
    cmp al, 'Z'
    jbe .eq
    cmp al, '_'
    je .eq
    cmp al, 'a'
    jb .not_eq
    cmp al, 'z'
    jbe .eq
    jmp .not_eq
.is_space:
    cmp al, 32
    jbe .eq
    jmp .not_eq
.is_hex:
    cmp al, '0'
    jb .not_eq
    cmp al, '9'
    jbe .eq
    cmp al, 'A'
    jb .not_eq
    cmp al, 'F'
    jbe .eq
    cmp al, 'a'
    jb .not_eq
    cmp al, 'f'
    jbe .eq
    jmp .not_eq
.eq:
    cmp al, al
    ret
.not_eq:
    push ax
    xor ax, ax
    inc ax
    cmp ax, 0          ; ZF=0
    pop ax
    ret
.success:
    mov ax, 1
    jmp .done
.fail:
    mov ax, 0
.done:
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret
