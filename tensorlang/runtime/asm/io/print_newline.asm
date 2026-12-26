print_newline:
    push ax
    push bx
    push es
    xor bx, bx
    mov es, bx
    ; Сохраняем текущее состояние флага, чтобы не сломать логику
    mov al, [es:0x04F1]
    push ax
    
    mov byte [es:0x04F1], 0 ; Выключаем цвет для печати управляющих символов
    mov al, 0x0D
    call print_char
    mov al, 0x0A
    call print_char
    
    pop ax
    mov [es:0x04F1], al    ; Восстанавливаем состояние флага
    pop es
    pop bx
    pop ax
    ret
