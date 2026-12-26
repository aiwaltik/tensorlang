os_write_hex:
    ; Вход: si = имя файла, di = hex-строка
    push si
    mov si, di
    call os_bin_begin
    call os_bin_add_hex
    pop si
    call os_bin_save
    ret
