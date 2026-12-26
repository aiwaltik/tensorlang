print_string:
    push ax
    push bx
    push es
    xor bx, bx
    mov es, bx
    ; Сохраняем текущий глобальный цвет и флаг в стек
    mov ah, [es:0x04F0]
    mov bh, [es:0x04F1]
    push ax
    push bx
.loop:
    lodsb
    or al, al
    jz .done
    cmp al, 0x1B            ; Проверка на ESC-последовательность
    je .set_inline_color
    call print_char         ; Используем нашу цветную функцию печати
    jmp .loop
.set_inline_color:
    lodsb                   ; Читаем байт цвета
    mov [es:0x04F0], al     ; Временно меняем глобальный цвет
    mov byte [es:0x04F1], 1
    jmp .loop
.done:
    pop bx
    pop ax
    mov [es:0x04F1], bh     ; Восстанавливаем исходный флаг
    mov [es:0x04F0], ah     ; Восстанавливаем исходный цвет
    pop es
    pop bx
    pop ax
    ret
