; Получение точного размера файла из FAT12
; Вход: si = имя файла (ASCIIZ)
; Выход: ax = размер файла (младшие 16 бит, до 64 КБ)
os_size:
    pusha
    ; ---- преобразуем имя в формат 8.3 ----
    mov di, cat_filename_buffer
    mov cx, 11
    mov al, ' '
    rep stosb
    mov di, cat_filename_buffer
    mov cx, 8
.copy_name:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    je .found_dot
    stosb
    loop .copy_name
.skip_to_dot:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    jne .skip_to_dot
.found_dot:
    mov di, cat_filename_buffer + 8
    mov cx, 3
.copy_ext:
    lodsb
    cmp al, 0
    je .name_done
    stosb
    loop .copy_ext
.name_done:

    ; ---- ищем файл в каталоге ----
    mov ax, [root_start]
    mov [.cur_sec], ax
    mov dx, [root_size]
    mov [.sec_rem], dx
.find_f:
    cmp word [.sec_rem], 0
    je .not_found
    mov ax, [.cur_sec]
    call read_sector
    mov bx, 0
    mov cx, 16
.scan:
    push cx
    mov si, cat_filename_buffer
    mov di, os_temp_buffer
    add di, bx
    mov cx, 11
    repe cmpsb
    pop cx
    je .found
    add bx, 32
    loop .scan
    inc word [.cur_sec]
    dec word [.sec_rem]
    jmp .find_f

.found:
    ; Файл найден. Смещение 28 (0x1C) содержит размер файла.
    mov ax, [os_temp_buffer + bx + 28]
    mov [.result], ax
    jmp .done

.not_found:
    mov word [.result], 0

.done:
    popa
    mov ax, [.result]  ; Возвращаем размер в ax
    ret

.cur_sec: dw 0
.sec_rem: dw 0
.result:  dw 0
