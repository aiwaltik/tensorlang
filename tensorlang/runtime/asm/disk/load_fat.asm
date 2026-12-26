load_fat:
    ; Загружает всю FAT в fat_buffer
    pusha
    mov ax, [bpb_reserved_sectors]       ; первый сектор FAT
    mov cx, [bpb_sectors_per_fat]        ; количество секторов FAT
    mov di, fat_buffer                    ; буфер назначения
.load_fat_loop:
    push cx
    push ax
    push di
    call read_sector                       ; читаем сектор в os_temp_buffer
    pop di
    pop ax
    pop cx
    ; копируем из os_temp_buffer в fat_buffer
    push si
    push cx
    mov si, os_temp_buffer
    mov cx, 512
    rep movsb
    pop cx
    pop si
    inc ax                                 ; следующий сектор
    loop .load_fat_loop
    popa
    ret
