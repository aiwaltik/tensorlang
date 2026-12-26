net_arp_gateway:
    pusha
    mov di, net_packet_buf
    ; Dst MAC = FF:FF:FF:FF:FF:FF
    mov al, 0xFF
    mov cx, 6
    rep stosb
    ; Src MAC = net_mac
    mov si, net_mac
    mov cx, 6
    rep movsb
    ; EtherType = 0x0806
    mov al, 0x08
    stosb
    mov al, 0x06
    stosb
    ; HW Type = 0x0001
    mov al, 0x00
    stosb
    mov al, 0x01
    stosb
    ; Protocol = 0x0800
    mov al, 0x08
    stosb
    mov al, 0x00
    stosb
    ; HLEN=6, PLEN=4
    mov al, 6
    stosb
    mov al, 4
    stosb
    ; Opcode = 0x0001 (Request)
    mov al, 0x00
    stosb
    mov al, 0x01
    stosb
    ; Sender MAC
    mov si, net_mac
    mov cx, 6
    rep movsb
    ; Sender IP
    mov si, net_ip
    mov cx, 4
    rep movsb
    ; Target MAC (0)
    xor al, al
    mov cx, 6
    rep stosb
    ; Target IP (10.0.2.2)
    mov si, net_gateway_ip
    mov cx, 4
    rep movsb
    mov si, net_packet_buf
    mov cx, 42
    call net_send_frame
    mov bx, 60
.wait_arp:
    mov di, net_recv_buf
    call net_recv_frame
    or ax, ax
    jz .arp_delay
    cmp word [net_recv_buf + 12], 0x0608
    jne .arp_delay
    cmp word [net_recv_buf + 20], 0x0200
    jne .arp_delay
    mov si, net_recv_buf + 22
    mov di, net_gateway_mac
    mov cx, 6
    rep movsb
    jmp .arp_done
.arp_delay:
    push cx
    mov cx, 0x2000
.d_loop:
    loop .d_loop
    pop cx
    dec bx
    jnz .wait_arp
.arp_done:
    popa
    ret
