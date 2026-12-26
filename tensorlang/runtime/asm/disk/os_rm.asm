; Удаление файла
; Вход: si = указатель на имя файла (ASCIIZ)
; Выход: ax = 0 если успешно, 1 если файл не найден
os_rm:
    pusha

    ; ---- преобразуем имя в формат 8.3 ----
    mov di, touch_name_buffer
    mov cx, 11
    mov al, ' '
    rep stosb                   ; заполняем пробелами
    mov di, touch_name_buffer
    mov cx, 8                    ; максимум 8 символов имени
.copy_name:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    je .found_dot
    stosb
    loop .copy_name
.skip_to_dot_or_end:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    jne .skip_to_dot_or_end
.found_dot:
    mov di, touch_name_buffer + 8
    mov cx, 3
.copy_ext:
    lodsb
    cmp al, 0
    je .name_done
    stosb
    loop .copy_ext
.name_done:

    ; ---- ищем файл в корневом каталоге ----
    mov ax, [root_start]
    mov [.current_sector], ax
    mov dx, [root_size]
    mov [.sectors_left], dx

.next_sector:
    cmp word [.sectors_left], 0
    je .not_found
    mov ax, [.current_sector]
    call read_sector
    mov bx, 0
    mov cx, 16
.scan_entry:
    push cx
    mov si, touch_name_buffer
    mov di, os_temp_buffer
    add di, bx
    mov cx, 11
    repe cmpsb
    pop cx
    je .found_file
    add bx, 32
    loop .scan_entry
    inc word [.current_sector]
    dec word [.sectors_left]
    jmp .next_sector

.found_file:
    ; bx = смещение записи в os_temp_buffer
    ; Помечаем первый байт имени как 0xE5 (удалённый файл)
    mov byte [os_temp_buffer + bx], 0xE5

    ; Записываем сектор обратно
    mov ax, [.current_sector]
    call write_sector
    jc .write_error               ; если ошибка записи

    ; Успех
    xor ax, ax
    jmp .done

.not_found:
    mov ax, 1                      ; файл не найден
    jmp .done

.write_error:
    mov ax, 2                      ; ошибка записи сектора

.done:
    mov [.result], ax              ; Сохраняем результат ДО popa
    popa
    mov ax, [.result]              ; Восстанавливаем результат ПОСЛЕ popa
    ret

.current_sector: dw 0
.sectors_left:   dw 0
.result:         dw 0
