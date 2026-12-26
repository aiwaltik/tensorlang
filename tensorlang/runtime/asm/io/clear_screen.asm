clear_screen:
    push ax
    push bx
    push cx
    push dx
    push es

    ; Получаем глобальный цвет
    xor bx, bx
    mov es, bx
    mov bh, [es:0x04F0]
    test bh, bh
    jnz .have_color
    mov bh, 0x0F
.have_color:

    ; Очистка всего экрана через скролл (не сбрасывает режим видео и шрифт VGA)
    mov ah, 0x06
    mov al, 0
    xor cx, cx
    mov dx, 0x184F
    int 0x10

    ; Установка курсора в (0, 0)
    mov ah, 0x02
    mov bh, 0
    xor dx, dx
    int 0x10

    pop es
    pop dx
    pop cx
    pop bx
    pop ax
    ret
