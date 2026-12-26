; Функция получения списка файлов в корневом каталоге
; Результат помещается в os_files_result (слово длина + до 16 строк по 64 байта)
; Возвращает si = os_files_result
os_files:
    pusha
    mov bx, os_files_result      ; bx = начало структуры
    xor cx, cx                    ; счётчик файлов

    ; Получаем начало и размер корневого каталога
    mov ax, [root_start]
    mov dx, [root_size]
    mov si, ax                     ; текущий сектор
    mov di, dx                     ; осталось секторов

    ; Очищаем поле длины и переходим к области данных
    mov word [bx], 0
    add bx, 2

.read_sector_loop:
    cmp di, 0
    je .done
    ; Читаем сектор si в os_temp_buffer
    push bx
    push cx
    push di
    push si
    mov ax, si
    call read_sector
    pop si
    pop di
    pop cx
    pop bx

    mov bp, os_temp_buffer
    xor dx, dx                     ; счётчик записей в секторе (0..15)
.process_entry:
    cmp dx, 16
    jge .next_sector
    mov al, [ds:bp]                 ; читаем из DS
    cmp al, 0x00
    je .done                        ; конец каталога
    cmp al, 0xE5
    je .skip_entry                   ; удалённый файл
    ; Проверяем атрибуты: метка тома (0x08) или директория (0x10)
    test byte [ds:bp+11], 0x18      
    jnz .skip_entry

    ; Это обычный файл – формируем имя
    push bx
    push bp
    call format_filename            ; заполняет 64 байта по адресу bx
    pop bp
    pop bx
    add bx, 64                       ; следующая строка
    inc cx
    cmp cx, 64                        ; максимум 64 файла
    jge .done

.skip_entry:
    add bp, 32
    inc dx
    jmp .process_entry

.next_sector:
    inc si
    dec di
    jmp .read_sector_loop

.done:
    mov [os_files_result], cx        ; сохраняем длину
    popa                             ; восстанавливаем регистры
    mov si, os_files_result          ; ТОЛЬКО ТЕПЕРЬ безопасно задаем возврат SI
    ret

; Формирование имени файла из 11-байтовой записи каталога
; Вход: bp -> запись каталога (32 байта), bx -> буфер назначения (64 байта)
format_filename:
    pusha
    mov si, bp
    mov di, bx
    ; Копируем имя (8 байт), пропуская завершающие пробелы
    mov cx, 8
.copy_name:
    lodsb
    cmp al, ' '
    je .name_done
    stosb
    loop .copy_name
.name_done:
    ; Если расширение не пустое, добавляем точку
    push si
    mov si, bp
    add si, 8
    mov cx, 3
    ; Проверяем, есть ли не-пробелы в расширении
    mov dx, 0
.check_ext:
    lodsb
    cmp al, ' '
    je .check_next
    inc dx
.check_next:
    loop .check_ext
    pop si
    or dx, dx
    jz .no_dot
    mov al, '.'
    stosb
.no_dot:
    ; Копируем расширение (3 байта), убирая пробелы
    mov si, bp
    add si, 8
    mov cx, 3
.copy_ext:
    lodsb
    cmp al, ' '
    je .ext_done
    stosb
    loop .copy_ext
.ext_done:
    ; Завершаем строку нулём
    xor al, al
    stosb
    popa
    ret
