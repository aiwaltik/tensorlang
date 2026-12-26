bcd_to_ascii_store:
    push ax
    push bx
    mov bl, al
    shr al, 4
    add al, '0'
    stosb
    mov al, bl
    and al, 0x0F
    add al, '0'
    stosb
    pop bx
    pop ax
    ret
