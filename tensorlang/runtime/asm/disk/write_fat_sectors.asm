write_fat_sectors:
    pusha
    mov ax, [bpb_reserved_sectors]
    mov cx, [bpb_sectors_per_fat]
    mov si, fat_buffer
.loop:
    push ax
    push cx
    push si
    ; копируем сектор FAT во временный буфер
    mov di, os_temp_buffer
    mov cx, 512
    rep movsb
    pop si
    call write_sector
    pop cx
    pop ax
    add si, 512
    inc ax
    loop .loop
    popa
    ret
