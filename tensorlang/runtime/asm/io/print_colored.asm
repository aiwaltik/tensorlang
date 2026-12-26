print_colored:
    push ax
    push bx
    push cx
    push dx
    push si
    push di
    push es
    xor bx, bx
    mov es, bx
    ; Сохраняем текущий глобальный цвет и флаг в стек
    mov ah, [es:0x04F0]
    mov ch, [es:0x04F1]
    push ax
    push cx

    mov bl, [es:0x04F0]     ; Читаем глобальный атрибут
    or bl, bl
    jnz .color_init_ok
    mov bl, 0x0F            ; Ярко-белый на чёрном по умолчанию, если цвет не задан
.color_init_ok:
    mov bh, 0
    mov ah, 0x03
    int 0x10
.loop:
    lodsb
    or al, al
    jz .done
    cmp al, 0x1B            ; Проверка на ESC-последовательность
    je .set_inline_color
    cmp al, 0x20
    jb .control
    mov cx, 1               ; <--- ВОТ ОНО! Восстанавливаем CX=1 перед каждой буквой
    mov ah, 0x09
    int 0x10
    inc dl
    cmp dl, 80
    jb .set_cursor
    mov dl, 0
    inc dh
    cmp dh, 25
    jb .set_cursor
    push ax
    push bx
    push cx
    push dx
    mov ah, 0x06
    mov al, 1
    xor bx, bx
    mov es, bx
    mov bh, [es:0x04F0]
    or bh, bh
    jnz .scroll_color_ok
    mov bh, 0x0F
.scroll_color_ok:
    xor cx, cx
    mov dx, 0x184F
    int 0x10
    pop dx
    pop cx
    pop bx
    pop ax
    mov dh, 24
    jmp .set_cursor
.control:
    mov ah, 0x0E
    mov bh, 0
    int 0x10
    mov ah, 0x03
    mov bh, 0
    int 0x10
    jmp .loop
.set_inline_color:
    lodsb                   ; Читаем цвет
    or al, al
    jnz .inline_color_ok
    mov al, 0x0F
.inline_color_ok:
    mov [es:0x04F0], al     ; Временно сохраняем в глобальную память
    mov byte [es:0x04F1], 1
    mov bl, al              ; Применяем прямо сейчас для int 0x10
    jmp .loop
.set_cursor:
    mov ah, 0x02
    int 0x10
    jmp .loop
.done:
    pop cx
    pop ax
    mov [es:0x04F1], ch     ; Восстанавливаем исходный флаг
    mov [es:0x04F0], ah     ; Восстанавливаем исходный цвет
    pop es
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret
