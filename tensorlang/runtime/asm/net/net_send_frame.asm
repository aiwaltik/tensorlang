net_send_frame:
    ; Вход: si = указатель на буфер, cx = длина
    pusha
    cmp cx, 60
    jae .len_ok
    mov di, si
    add di, cx
    mov ax, 60
    sub ax, cx
    push cx
    mov cx, ax
    xor al, al
    rep stosb
    pop cx
    mov cx, 60
.len_ok:
    test cx, 1
    jz .even_len
    inc cx
.even_len:
    ; RSAR0=0, RSAR1=0x40
    mov dx, 0x308
    xor al, al
    out dx, al
    inc dx
    mov al, 0x40
    out dx, al
    ; RBCR0, RBCR1
    mov dx, 0x30A
    mov al, cl
    out dx, al
    inc dx
    mov al, ch
    out dx, al
    ; CR = 0x12 (Remote Write)
    mov dx, 0x300
    mov al, 0x12
    out dx, al
    ; Запись слов в порт 0x310
    mov dx, 0x310
    push cx
    shr cx, 1
.write_loop:
    lodsw
    out dx, ax
    loop .write_loop
    pop cx
    mov bx, 2000
.wait_rdc:
    mov dx, 0x307
    in al, dx
    test al, 0x40
    jnz .rdc_done
    dec bx
    jnz .wait_rdc
.rdc_done:
    mov al, 0x40
    out dx, al
    ; Transmit: TPSR=0x40
    mov dx, 0x304
    mov al, 0x40
    out dx, al
    mov dx, 0x305
    mov al, cl
    out dx, al
    inc dx
    mov al, ch
    out dx, al
    ; CR = 0x26 (Transmit, Start)
    mov dx, 0x300
    mov al, 0x26
    out dx, al
    mov bx, 5000
.wait_tx:
    mov dx, 0x307
    in al, dx
    test al, 0x0A
    jnz .tx_done
    dec bx
    jnz .wait_tx
.tx_done:
    mov al, 0x0A
    out dx, al
    popa
    ret
