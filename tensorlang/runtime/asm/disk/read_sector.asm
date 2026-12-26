read_sector:
    pusha
    push ax
    ; Преобразуем LBA в CHS
    xor dx, dx
    div word [bpb_sectors_per_track]
    inc dx
    mov cl, dl
    xor dx, dx
    div word [bpb_num_heads]
    mov ch, al
    shl ah, 6
    or cl, ah
    mov dh, dl
    pop ax
    mov bx, os_temp_buffer
    mov ax, 0x0201
    mov dl, [bpb_drive_number]
    int 0x13
    popa
    ret
