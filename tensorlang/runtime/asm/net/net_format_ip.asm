net_format_ip:
    ; Вход: si = 4-байтный IP, di = буфер для строки
    pusha
    mov cx, 4
.oct_loop:
    lodsb
    xor ah, ah
    push cx
    push si
    ; Преобразуем число в AL в строку
    mov bl, 100
    div bl
    mov dl, ah          ; остаток
    or al, al
    jz .try_ten
    add al, '0'
    stosb
    mov al, dl
    xor ah, ah
    mov bl, 10
    div bl
    mov dl, ah
    add al, '0'
    stosb
    mov al, dl
    add al, '0'
    stosb
    jmp .oct_done
.try_ten:
    mov al, dl
    xor ah, ah
    mov bl, 10
    div bl
    mov dl, ah
    or al, al
    jz .try_one
    add al, '0'
    stosb
    mov al, dl
    add al, '0'
    stosb
    jmp .oct_done
.try_one:
    mov al, dl
    add al, '0'
    stosb
.oct_done:
    pop si
    pop cx
    cmp cx, 1
    je .all_done
    mov al, '.'
    stosb
    loop .oct_loop
.all_done:
    mov byte [di], 0
    popa
    ret
