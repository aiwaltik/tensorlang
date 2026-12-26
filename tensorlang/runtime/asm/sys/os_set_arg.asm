os_set_arg:
    ; Вход: si = строка аргумента (в DS)
    push ax
    push si
    push di
    push cx
    push es
    xor ax, ax
    mov es, ax
    mov di, 0x0500
    mov cx, 240
.loop_bda:
    lodsb
    stosb
    cmp al, 0
    je .bda_done
    loop .loop_bda
    mov byte [es:di], 0
.bda_done:
    mov ax, 0x0800
    mov es, ax
    cmp word [es:0x0000], 0x4C4B
    jne .done
    pop es
    pop cx
    pop di
    pop si
    push si
    push di
    push cx
    push es
    mov ax, 0x0800
    mov es, ax
    mov di, 0x0100
    mov cx, 240
.loop_kcb:
    lodsb
    stosb
    cmp al, 0
    je .done
    loop .loop_kcb
    mov byte [es:di], 0
.done:
    pop es
    pop cx
    pop di
    pop si
    pop ax
    ret
