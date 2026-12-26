write_sector:
    pusha
    mov [.lba], ax
    ; Преобразование LBA в CHS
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
    mov dl, [bpb_drive_number]
    mov ax, 0x0301          ; запись одного сектора
    mov bx, os_temp_buffer
    int 0x13
    popa
    ret
.lba: dw 0
