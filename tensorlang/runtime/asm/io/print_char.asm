print_char:
    push ax
    push bx
    push cx
    push dx
    push es
    ; Читаем глобальный флаг включения цвета
    xor bx, bx
    mov es, bx
    cmp byte [es:0x04F1], 1
    jne .normal
    cmp al, 0x20
    jb  .normal
.colored:
    mov ah, 0x03
    mov bh, 0
    int 0x10                ; Получаем текущую позицию курсора (dh=строка, dl=колонка)
    mov bl, [es:0x04F0]     ; Читаем глобальный цвет
    or bl, bl
    jnz .char_color_ok
    mov bl, 0x0F
.char_color_ok:
    mov cx, 1
    mov ah, 0x09
    int 0x10                ; Печатаем символ с цветом

    ; --- Логика переноса строки ---
    inc dl                  ; Сдвигаем курсор вправо
    cmp dl, 80              ; Дошли до края (80 символов)?
    jb .set_cursor
    mov dl, 0               ; Возврат каретки (колонка 0)
    inc dh                  ; Переход на новую строку
    cmp dh, 25              ; Дошли до конца экрана (25 строк)?
    jb .set_cursor

    ; --- Логика прокрутки экрана вверх ---
    push ax
    push bx
    push cx
    push dx                 ; Обязательно сохраняем dx, чтобы не потерять dl=0
    mov ah, 0x06            ; Функция прокрутки вверх
    mov al, 1               ; На 1 строку
    mov bh, [es:0x04F0]     ; Заполняем цветом фона
    or bh, bh
    jnz .scroll_color_ok
    mov bh, 0x0F
.scroll_color_ok:
    xor cx, cx              ; Верхний левый угол (0,0)
    mov dx, 0x184F          ; Нижний правый угол (24,79)
    int 0x10
    pop dx
    pop cx
    pop bx
    pop ax
    mov dh, 24              ; Ставим курсор на последнюю строку

.set_cursor:
    mov ah, 0x02
    mov bh, 0
    int 0x10                ; Устанавливаем новую позицию курсора
    jmp .done
.normal:
    mov ah, 0x0E
    mov bh, 0
    int 0x10
.done:
    pop es
    pop dx
    pop cx
    pop bx
    pop ax
    ret
