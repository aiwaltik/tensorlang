net_get_mac_proc:
    ; Выход: si = указатель на строку MAC-адреса
    push ax
    push bx
    push cx
    push di
    mov si, net_mac
    mov di, net_mac_str_buf
    mov cx, 6
.mac_loop:
    lodsb
    mov bl, al
    shr al, 4
    cmp al, 10
    jb .m1
    add al, 'A' - 10
    jmp .m2
.m1:
    add al, '0'
.m2:
    stosb
    mov al, bl
    and al, 0x0F
    cmp al, 10
    jb .m3
    add al, 'A' - 10
    jmp .m4
.m3:
    add al, '0'
.m4:
    stosb
    cmp cx, 1
    je .mac_done
    mov al, ':'
    stosb
    loop .mac_loop
.mac_done:
    mov byte [di], 0
    mov si, net_mac_str_buf
    mov ax, si
    pop di
    pop cx
    pop bx
    pop ax
    ret
