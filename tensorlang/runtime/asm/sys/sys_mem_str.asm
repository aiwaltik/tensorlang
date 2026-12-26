; =============================================================================
; MODULE: sys_mem_str (Cross-Segment String Memory Operations)
; =============================================================================
; Модуль чтения и записи строк между сегментами памяти (Real Mode 16-bit).
; Позволяет ядру ОС читать и записывать null-terminated строки в буферы
; пользовательских программ и драйверов по дальним адресам (seg:off).
; =============================================================================

; -----------------------------------------------------------------------------
; sys_mem_read_str_proc
; Читает строку из внешней памяти (BX:SI) в строковый пул ядра (DS:str_buffer).
; Вход:
;   BX = сегмент источника (source segment)
;   SI = смещение источника (source offset)
;   CX = максимальная длина чтения (max_len)
; Выход:
;   AX = указатель на прочитанную null-terminated строку в DS
;   SI = указатель на прочитанную null-terminated строку в DS
; -----------------------------------------------------------------------------
sys_mem_read_str_proc:
    push es

    ; Проверка доступного места в кольцевом пуле str_buffer (STR_BUF_SIZE байт)
    mov ax, [str_buf_offset]
    cmp ax, STR_BUF_WRAP
    jae .reset_buf
    add ax, cx
    jc .reset_buf
    add ax, 2
    jc .reset_buf
    cmp ax, STR_BUF_SIZE
    jb .buf_ok

.reset_buf:
    mov word [str_buf_offset], 0

.buf_ok:
    mov di, str_buffer
    add di, [str_buf_offset]
    mov dx, di                  ; Сохраняем начало строки в DX

    mov es, bx                  ; ES = сегмент источника

.read_loop:
    test cx, cx
    jz .read_done
    mov al, [es:si]
    test al, al
    jz .read_done
    mov [di], al
    inc si
    inc di
    dec cx
    jmp .read_loop

.read_done:
    mov byte [di], 0            ; Завершающий нулевой байт (null-terminator)
    inc di

    ; Обновляем смещение в буфере для следующих вызовов в том же выражении
    mov ax, di
    sub ax, str_buffer
    mov [str_buf_offset], ax

    pop es
    mov ax, dx
    mov si, dx
    ret

; -----------------------------------------------------------------------------
; sys_mem_write_str_proc
; Записывает null-terminated строку из DS:SI во внешнюю память (BX:DI).
; Вход:
;   BX = сегмент назначения (destination segment)
;   DI = смещение назначения (destination offset)
;   SI = указатель на исходную строку в DS
; Выход:
;   AX = количество записанных символов (без учета завершающего нуля)
; -----------------------------------------------------------------------------
sys_mem_write_str_proc:
    push es
    mov es, bx                  ; ES = сегмент назначения
    xor cx, cx                  ; Счетчик длины строки = 0

.write_loop:
    mov al, [si]
    mov [es:di], al
    test al, al
    jz .write_done
    inc si
    inc di
    inc cx
    jmp .write_loop

.write_done:
    pop es
    mov ax, cx                  ; Возвращаем длину записанной строки в AX
    ret

; -----------------------------------------------------------------------------
; sys_mem_copy_str_proc
; Копирует null-terminated ASCIIZ-строку из DX:SI в BX:DI (до CX символов)
; и всегда записывает завершающий 0-байт в BX:(DI + copied).
; Вход:
;   BX = сегмент назначения (dst_seg)
;   DI = смещение назначения (dst_off)
;   DX = сегмент источника (src_seg)
;   SI = смещение источника (src_off)
;   CX = максимальная длина копирования (max_len)
; Выход:
;   AX = количество скопированных символов (без учета завершающего нуля)
; -----------------------------------------------------------------------------
sys_mem_copy_str_proc:
    push ds
    push es
    push si
    push di
    mov es, bx                  ; ES:DI = dst_seg:dst_off
    mov ds, dx                  ; DS:SI = src_seg:src_off
    xor bx, bx                  ; BX = счетчик скопированных символов
.copy_str_loop:
    test cx, cx
    jz .copy_str_done
    mov al, [si]
    test al, al
    jz .copy_str_done
    mov [es:di], al
    inc si
    inc di
    inc bx
    dec cx
    jmp .copy_str_loop
.copy_str_done:
    mov byte [es:di], 0         ; Завершающий нулевой байт
    mov ax, bx
    pop di
    pop si
    pop es
    pop ds
    ret

; -----------------------------------------------------------------------------
; sys_mem_str_len_proc
; Считает длину null-terminated строки по адресу BX:SI до 0-байта или CX.
; Вход:
;   BX = сегмент строки (seg)
;   SI = смещение строки (off)
;   CX = максимальная длина (max_len)
; Выход:
;   AX = длина строки в байтах
; -----------------------------------------------------------------------------
sys_mem_str_len_proc:
    push ds
    push es
    push si
    push di
    mov es, bx                  ; ES:SI = seg:off
    xor dx, dx                  ; DX = счетчик длины
.str_len_loop:
    test cx, cx
    jz .str_len_done
    mov al, [es:si]
    test al, al
    jz .str_len_done
    inc si
    inc dx
    dec cx
    jmp .str_len_loop
.str_len_done:
    mov ax, dx
    pop di
    pop si
    pop es
    pop ds
    ret

; -----------------------------------------------------------------------------
; sys_mem_format_83_proc
; Преобразует null-terminated имя файла из DX:SI в 11-байтовый FAT12 8.3
; формат (верхний регистр, дополненный пробелами) по адресу BX:DI.
; Вход:
;   BX = сегмент назначения (dst_seg)
;   DI = смещение назначения (dst_off)
;   DX = сегмент источника (src_seg)
;   SI = смещение источника (src_off)
; Выход:
;   AX = 1 если имя валидно (хотя бы 1 символ), 0 если пустое
; -----------------------------------------------------------------------------
sys_mem_format_83_proc:
    push ds
    push es
    push si
    push di
    push bp
    mov es, bx                  ; ES:DI = dst_seg:dst_off
    mov ds, dx                  ; DS:SI = src_seg:src_off
    mov bp, di                  ; Сохраняем базу 11-байтового буфера в BP

    ; Заполняем 11 байт пробелами (0x20)
    mov cx, 11
    mov al, ' '
    cld
    rep stosb
    mov di, bp

.skip_spaces:
    mov al, [si]
    cmp al, ' '
    jne .check_empty
    inc si
    jmp .skip_spaces

.check_empty:
    test al, al
    jz .invalid_empty
    cmp al, '.'
    je .invalid_empty

    xor cx, cx                  ; CX = счетчик символов имени (макс. 8)
.stem_loop:
    mov al, [si]
    test al, al
    jz .valid_done
    cmp al, ' '
    je .valid_done
    cmp al, '.'
    je .found_dot
    inc si
    cmp cx, 8
    jae .stem_loop
    cmp al, 'a'
    jb .store_stem
    cmp al, 'z'
    ja .store_stem
    sub al, 32                  ; 'a'..'z' -> 'A'..'Z'
.store_stem:
    mov [es:di], al
    inc di
    inc cx
    jmp .stem_loop

.found_dot:
    inc si                      ; Пропускаем '.'
    mov di, bp
    add di, 8                   ; Переходим к полю расширения (смещение +8)
    xor cx, cx                  ; CX = счетчик символов расширения (макс. 3)
.ext_loop:
    mov al, [si]
    test al, al
    jz .valid_done
    cmp al, ' '
    je .valid_done
    inc si
    cmp cx, 3
    jae .ext_loop
    cmp al, 'a'
    jb .store_ext
    cmp al, 'z'
    ja .store_ext
    sub al, 32                  ; 'a'..'z' -> 'A'..'Z'
.store_ext:
    mov [es:di], al
    inc di
    inc cx
    jmp .ext_loop

.valid_done:
    mov ax, 1
    jmp .exit

.invalid_empty:
    xor ax, ax

.exit:
    pop bp
    pop di
    pop si
    pop es
    pop ds
    ret

; -----------------------------------------------------------------------------
; sys_mem_unformat_83_proc
; Преобразует 11-байтовую запись каталога FAT12 8.3 (например, "SHELL   BIN")
; из DX:SI в null-terminated строку "SHELL.BIN\0" по адресу BX:DI.
; Вход:
;   BX = сегмент назначения (dst_seg)
;   DI = смещение назначения (dst_off)
;   DX = сегмент источника (src_seg)
;   SI = смещение источника (src_off)
; Выход:
;   AX = количество записанных символов (без учета завершающего нуля)
; -----------------------------------------------------------------------------
sys_mem_unformat_83_proc:
    push ds
    push es
    push si
    push di
    push bp
    mov es, bx                  ; ES:DI = dst_seg:dst_off
    mov ds, dx                  ; DS:SI = src_seg:src_off
    mov bp, si                  ; Сохраняем базу 11-байтовой записи в BP
    xor dx, dx                  ; DX = счетчик записанных символов

    mov cx, 8
.unfmt_stem_loop:
    mov al, [si]
    inc si
    test al, al
    jz .unfmt_stem_next
    cmp al, ' '
    je .unfmt_stem_next
    mov [es:di], al
    inc di
    inc dx
.unfmt_stem_next:
    loop .unfmt_stem_loop

    mov si, bp
    add si, 8                   ; SI указывает на расширение (байт 8)
    mov al, [si]
    test al, al
    jz .unfmt_done
    cmp al, ' '
    je .unfmt_done

    mov byte [es:di], '.'
    inc di
    inc dx

    mov cx, 3
.unfmt_ext_loop:
    mov al, [si]
    inc si
    test al, al
    jz .unfmt_ext_next
    cmp al, ' '
    je .unfmt_ext_next
    mov [es:di], al
    inc di
    inc dx
.unfmt_ext_next:
    loop .unfmt_ext_loop

.unfmt_done:
    mov byte [es:di], 0         ; Завершающий нулевой байт
    mov ax, dx                  ; AX = длина строки
    pop bp
    pop di
    pop si
    pop es
    pop ds
    ret


