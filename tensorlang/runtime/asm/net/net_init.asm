net_init:
    push bx
    push cx
    push dx
    push si
    push di
    cmp byte [net_initialized], 1
    je .already_done
    ; Читаем порт сброса (0x31F) и пишем обратно
    mov dx, 0x31F
    in al, dx
    out dx, al
    mov cx, 1000
.reset_wait:
    mov dx, 0x307
    in al, dx
    test al, 0x80
    jnz .reset_ok
    loop .reset_wait
.reset_ok:
    mov dx, 0x307
    mov al, 0xFF
    out dx, al
    ; Page 0, Stop
    mov dx, 0x300
    mov al, 0x21
    out dx, al
    ; DCR (0x30E) = 0x49 (Word transfer mode)
    mov dx, 0x30E
    mov al, 0x49
    out dx, al
    ; RBCR0, RBCR1 = 0
    mov dx, 0x30A
    xor al, al
    out dx, al
    inc dx
    out dx, al
    ; RCR (0x30C) = 0x20 (Monitor mode)
    mov dx, 0x30C
    mov al, 0x20
    out dx, al
    ; TCR (0x30D) = 0x02 (Loopback)
    mov dx, 0x30D
    mov al, 0x02
    out dx, al
    ; Границы страниц кольцевого буфера
    mov dx, 0x301
    mov al, 0x46
    out dx, al
    mov dx, 0x302
    mov al, 0x60
    out dx, al
    mov dx, 0x303
    mov al, 0x5F
    out dx, al
    mov dx, 0x304
    mov al, 0x40
    out dx, al
    ; Switch to Page 1
    mov dx, 0x300
    mov al, 0x61
    out dx, al
    ; Set MAC address (PAR0-PAR5)
    mov si, net_mac
    mov dx, 0x301
    mov cx, 6
.set_mac:
    lodsb
    out dx, al
    inc dx
    loop .set_mac
    ; CURR = 0x46
    mov dx, 0x307
    mov al, 0x46
    out dx, al
    ; Switch to Page 0
    mov dx, 0x300
    mov al, 0x21
    out dx, al
    ; Clear ISR
    mov dx, 0x307
    mov al, 0xFF
    out dx, al
    ; IMR = 0
    mov dx, 0x30F
    xor al, al
    out dx, al
    ; RCR = 0x04 (Broadcast + Unicast)
    mov dx, 0x30C
    mov al, 0x04
    out dx, al
    ; TCR = 0x00 (Normal)
    mov dx, 0x30D
    xor al, al
    out dx, al
    ; Start NIC: Page 0, Start
    mov dx, 0x300
    mov al, 0x22
    out dx, al
    mov byte [net_next_pkt], 0x46
    mov byte [net_initialized], 1
    call net_arp_gateway
.already_done:
    xor ax, ax
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret
