string_startswith:
    ; Вход: si = строка, di = префикс; Выход: ax = 1 или 0
    push si
    push di
.loop:
    mov al, [di]
    cmp al, 0
    je .match
    cmp al, [si]
    jne .no_match
    inc si
    inc di
    jmp .loop
.match:
    mov ax, 1
    jmp .done
.no_match:
    mov ax, 0
.done:
    pop di
    pop si
    ret
