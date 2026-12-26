get_next_cluster:
    ; Вход: ax = текущий кластер
    ; Выход: ax = следующий кластер (0xFF8 если последний)
    push bx
    push cx
    push dx
    push si
    ; смещение = кластер * 3 / 2
    mov bx, ax
    shl ax, 1
    add ax, bx
    shr ax, 1                              ; ax = смещение в байтах
    mov si, fat_buffer
    add si, ax
    mov ax, [si]                            ; читаем слово из FAT
    test bl, 1
    jz .even
.odd:
    shr ax, 4
    jmp .done
.even:
    and ax, 0x0FFF
.done:
    pop si
    pop dx
    pop cx
    pop bx
    ret
