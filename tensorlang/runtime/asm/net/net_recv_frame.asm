net_recv_frame:
    ; Вход: di = буфер для приема
    ; Выход: ax = 1 если пакет есть, 0 если нет; cx = длина
    push bx
    push dx
    push si
    push di
    cmp byte [net_initialized], 1
    je .init_ok
    call net_init
.init_ok:
    ; Page 1 to read CURR
    mov dx, 0x300
    mov al, 0x62
    out dx, al
    mov dx, 0x307
    in al, dx
    mov bl, al
    ; Page 0 back
    mov dx, 0x300
    mov al, 0x22
    out dx, al
    cmp bl, [net_next_pkt]
    jne .has_pkt
    xor ax, ax
    xor cx, cx
    pop di
    pop si
    pop dx
    pop bx
    ret
.has_pkt:
    ; Read 4-byte header
    mov dx, 0x308
    xor al, al
    out dx, al
    inc dx
    mov al, [net_next_pkt]
    out dx, al
    mov dx, 0x30A
    mov al, 4
    out dx, al
    inc dx
    xor al, al
    out dx, al
    mov dx, 0x300
    mov al, 0x0A
    out dx, al
    mov dx, 0x310
    in ax, dx
    mov bh, ah          ; next page
    in ax, dx           ; packet len
    mov cx, ax
    push ax
    mov dx, 0x307
    mov al, 0x40
    out dx, al
    pop ax
    cmp cx, 18
    jb .bad_pkt
    cmp cx, 1536
    ja .bad_pkt
    sub cx, 4
    push cx
    ; Read packet data
    mov dx, 0x308
    mov al, 4
    out dx, al
    inc dx
    mov al, [net_next_pkt]
    out dx, al
    mov ax, cx
    test ax, 1
    jz .read_even
    inc ax
.read_even:
    mov dx, 0x30A
    out dx, al
    inc dx
    mov al, ah
    out dx, al
    mov dx, 0x300
    mov al, 0x0A
    out dx, al
    mov dx, 0x310
    mov si, di
    push cx
    add cx, 1
    shr cx, 1
.read_loop:
    in ax, dx
    mov [si], ax
    add si, 2
    loop .read_loop
    pop cx
    mov dx, 0x307
    mov al, 0x40
    out dx, al
    ; Update BNRY
    mov al, [net_next_pkt]
    dec al
    cmp al, 0x46
    jae .bnry_ok
    mov al, 0x5F
.bnry_ok:
    mov dx, 0x303
    out dx, al
    mov [net_next_pkt], bh
    pop cx
    mov ax, 1
    pop di
    pop si
    pop dx
    pop bx
    ret
.bad_pkt:
    mov al, [net_next_pkt]
    dec al
    cmp al, 0x46
    jae .bad_bnry
    mov al, 0x5F
.bad_bnry:
    mov dx, 0x303
    out dx, al
    mov [net_next_pkt], bh
    xor ax, ax
    xor cx, cx
    pop di
    pop si
    pop dx
    pop bx
    ret
