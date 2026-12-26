format_time:
    push ax
    push bx
    push cx
    push dx
    push di
    mov ah, 0x02
    int 0x1A
    mov di, time_str
    mov al, ch
    call bcd_to_ascii_store
    mov al, ':'
    stosb
    mov al, cl
    call bcd_to_ascii_store
    mov al, ':'
    stosb
    mov al, dh
    call bcd_to_ascii_store
    xor al, al
    stosb
    mov si, time_str
    pop di
    pop dx
    pop cx
    pop bx
    pop ax
    ret
