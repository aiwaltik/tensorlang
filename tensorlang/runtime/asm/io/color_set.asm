color_set:
    push es
    push bx
    xor bx, bx
    mov es, bx
    mov [es:0x04F0], al    ; Сохраняем цвет
    mov byte [es:0x04F1], 1 ; Принудительно включаем режим цвета
    pop bx
    pop es
    ret
