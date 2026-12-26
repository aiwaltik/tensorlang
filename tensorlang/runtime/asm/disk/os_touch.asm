os_touch:
    pusha
    ; Заполняем буфер имени пробелами (11 байт)
    mov di, touch_name_buffer
    mov cx, 11
    mov al, ' '
    rep stosb

    ; Разбор входной строки (si указывает на неё)
    mov di, touch_name_buffer      ; указатель на поле имени (8 байт)
    mov cx, 8                      ; максимум 8 символов имени

.copy_name:
    lodsb
    cmp al, 0                      ; конец строки?
    je .no_ext
    cmp al, '.'                    ; нашли точку?
    je .found_dot
    stosb                          ; сохраняем символ имени
    loop .copy_name

    ; Скопировано 8 символов без точки – теперь ищем точку в оставшейся части строки
.scan_for_dot:
    lodsb
    cmp al, 0
    je .done_name_part
    cmp al, '.'
    jne .scan_for_dot
    ; Точка найдена, переходим к обработке расширения
.found_dot:
    ; si указывает на символ после точки
    mov di, touch_name_buffer + 8   ; поле расширения (3 байта)
    mov cx, 3
.copy_ext:
    lodsb
    cmp al, 0
    je .done_ext
    stosb
    loop .copy_ext
    ; Если расширение длиннее 3, остальное игнорируется
.done_ext:
    jmp .name_done
.no_ext:
    ; Строка закончилась без точки – расширение остаётся пробелами
.done_name_part:
.name_done:

    ; Теперь в touch_name_buffer лежит корректное 8.3 имя
    ; Далее оригинальный код поиска свободной записи и записи

    ; Загружаем параметры корневого каталога
    mov ax, [root_start]
    mov [.current_sector], ax
    mov dx, [root_size]
    mov [.sectors_left], dx

.find_free:
    cmp word [.sectors_left], 0
    je .no_space
    ; Читаем текущий сектор
    mov ax, [.current_sector]
    call read_sector
    ; Ищем свободную запись (0x00 или 0xE5)
    mov bx, 0
    mov cx, 16
.check_entry:
    mov al, [os_temp_buffer + bx]
    cmp al, 0x00
    je .found_free
    cmp al, 0xE5
    je .found_free
    add bx, 32
    loop .check_entry
    ; В текущем секторе нет свободных мест
    inc word [.current_sector]
    dec word [.sectors_left]
    jmp .find_free

.found_free:
    ; Копируем имя из буфера в запись
    mov si, touch_name_buffer
    lea di, [os_temp_buffer + bx]
    mov cx, 11
    rep movsb
    ; Атрибуты (обычный файл)
    mov byte [os_temp_buffer + bx + 11], 0x20
    ; Обнуляем резервные поля
    mov word [os_temp_buffer + bx + 12], 0
    mov word [os_temp_buffer + bx + 14], 0
    mov word [os_temp_buffer + bx + 16], 0
    mov word [os_temp_buffer + bx + 18], 0
    mov word [os_temp_buffer + bx + 20], 0
    ; Время и дата
    mov word [os_temp_buffer + bx + 22], 0
    mov word [os_temp_buffer + bx + 24], 0
    ; Первый кластер (0 – пустой файл)
    mov word [os_temp_buffer + bx + 26], 0
    ; Размер файла (0)
    mov dword [os_temp_buffer + bx + 28], 0

    ; Записываем сектор обратно
    mov ax, [.current_sector]
    call write_sector
    popa
    ret

.no_space:
    ; Здесь можно было бы вывести сообщение об ошибке
    popa
    ret

.current_sector: dw 0
.sectors_left:   dw 0
