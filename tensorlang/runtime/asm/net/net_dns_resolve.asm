net_dns_resolve:
    ; Вход: si = имя хоста / строка IP, di = буфер 4 байта для результата IP
    ; Выход: ax = 1 (успех), 0 (ошибка)
    push bx
    push cx
    push dx
    push si
    push di
    ; 1. Проверяем, не является ли строка уже числовым IP (x.x.x.x)
    call net_parse_ip_str
    or ax, ax
    jz .try_dns
    mov ax, 1
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret
.try_dns:
    ; 2. DNS запрос через UDP к 10.0.2.3:53
    push di
    mov di, net_packet_buf
    ; Eth Header (14 bytes)
    push si
    mov si, net_gateway_mac
    mov cx, 6
    rep movsb
    mov si, net_mac
    mov cx, 6
    rep movsb
    mov al, 0x08
    stosb
    xor al, al
    stosb
    pop si
    ; IPv4 Header (20 bytes at offset 14)
    mov byte [di], 0x45
    mov byte [di+1], 0x00
    mov word [di+4], 0x3412     ; ID
    mov word [di+6], 0x0000     ; Flags
    mov byte [di+8], 64         ; TTL
    mov byte [di+9], 17         ; UDP
    mov word [di+10], 0         ; Checksum init
    ; Src IP (10.0.2.15)
    mov al, [net_ip]
    mov [di+12], al
    mov al, [net_ip+1]
    mov [di+13], al
    mov al, [net_ip+2]
    mov [di+14], al
    mov al, [net_ip+3]
    mov [di+15], al
    ; Dst IP (10.0.2.3)
    mov al, [net_dns_ip]
    mov [di+16], al
    mov al, [net_dns_ip+1]
    mov [di+17], al
    mov al, [net_dns_ip+2]
    mov [di+18], al
    mov al, [net_dns_ip+3]
    mov [di+19], al
    add di, 20
    ; UDP Header (8 bytes at offset 34)
    mov word [di], 0x23C1       ; Src Port: 0xC123 (Big Endian)
    mov word [di+2], 0x3500     ; Dst Port: 53 (0x0035 Big Endian)
    mov word [di+6], 0x0000     ; UDP Checksum
    add di, 8
    ; DNS Query Header (12 bytes at offset 42)
    mov ax, [net_dns_tx_id]
    inc word [net_dns_tx_id]
    mov [di], ah
    mov [di+1], al
    mov word [di+2], 0x0001     ; Flags: 0x0100 RD=1
    mov word [di+4], 0x0100     ; Questions: 1
    mov word [di+6], 0x0000     ; Answer RRs
    mov word [di+8], 0x0000     ; Auth RRs
    mov word [di+10], 0x0000    ; Add RRs
    add di, 12
    ; Encode Domain Labels: e.g. google.com -> 6google3com0
    mov bx, di
    inc di
    xor cl, cl
.enc_loop:
    lodsb
    cmp al, 0
    je .enc_end
    cmp al, ' '
    je .enc_end
    cmp al, 13
    je .enc_end
    cmp al, 10
    je .enc_end
    cmp al, '.'
    je .enc_dot
    stosb
    inc cl
    jmp .enc_loop
.enc_dot:
    mov [bx], cl
    mov bx, di
    inc di
    xor cl, cl
    jmp .enc_loop
.enc_end:
    mov [bx], cl
    mov byte [di], 0
    inc di
    ; QTYPE = 0x0001 (Type A)
    mov byte [di], 0x00
    mov byte [di+1], 0x01
    ; QCLASS = 0x0001 (Class IN)
    mov byte [di+2], 0x00
    mov byte [di+3], 0x01
    add di, 4
    ; Calculate lengths
    mov ax, di
    sub ax, net_packet_buf
    mov cx, ax          ; Total Ethernet frame length
    ; IP Total Length = cx - 14
    mov bx, cx
    sub bx, 14
    mov [net_packet_buf + 16], bh
    mov [net_packet_buf + 17], bl
    ; UDP Length = cx - 34
    mov bx, cx
    sub bx, 34
    mov [net_packet_buf + 38], bh
    mov [net_packet_buf + 39], bl
    ; Calculate IP Checksum
    push cx
    mov si, net_packet_buf + 14
    mov cx, 20
    call net_calc_checksum
    mov [net_packet_buf + 24], al
    mov [net_packet_buf + 25], ah
    pop cx
    ; Send DNS Query
    mov si, net_packet_buf
    call net_send_frame
    ; Get start time from BIOS timer (0040:006C)
    push es
    xor ax, ax
    mov es, ax
    mov ax, [es:0x046C]
    pop es
    mov dx, ax          ; dx = start ticks
.wait_dns_rep:
    mov di, net_recv_buf
    call net_recv_frame
    or ax, ax
    jz .dns_delay
    ; Проверяем IPv4 + UDP
    cmp word [net_recv_buf + 12], 0x0008
    jne .dns_delay
    cmp byte [net_recv_buf + 23], 17
    jne .dns_delay
    ; Проверяем порт назначения 0xC123
    cmp word [net_recv_buf + 36], 0x23C1
    jne .dns_delay
    ; Проверяем Answer count > 0 (offset 42 + 6)
    cmp byte [net_recv_buf + 48], 0
    jne .parse_answer
    cmp byte [net_recv_buf + 49], 0
    jne .parse_answer
    jmp .dns_delay
.dns_delay:
    push es
    xor ax, ax
    mov es, ax
    mov ax, [es:0x046C]
    pop es
    sub ax, dx
    cmp ax, 72          ; ~4 seconds timeout
    jb .wait_dns_rep
    ; Timeout/Failure
    pop di
    xor ax, ax
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret
.parse_answer:
    ; Ищем ответ Type A в Answers
    mov si, net_recv_buf + 42 + 12   ; Пропускаем DNS header
    ; Пропускаем QNAME
.skip_qname:
    lodsb
    or al, al
    jz .qname_done
    cmp al, 0xC0
    jae .qname_ptr
    xor ah, ah
    add si, ax
    jmp .skip_qname
.qname_ptr:
    inc si
.qname_done:
    add si, 4           ; Пропускаем QTYPE + QCLASS
    ; Теперь мы в Answer секции
    ; Пропускаем имя (может быть указателем 0xC0..)
    cmp byte [si], 0xC0
    jae .ans_ptr
.skip_aname:
    lodsb
    or al, al
    jz .aname_done
    cmp al, 0xC0
    jae .ans_ptr
    xor ah, ah
    add si, ax
    jmp .skip_aname
.ans_ptr:
    add si, 2
.aname_done:
    ; TYPE (2 bytes) at [si] -> 0x00, 0x01
    cmp byte [si], 0
    jne .next_rr
    cmp byte [si + 1], 1
    jne .next_rr
    ; RDLENGTH at [si + 8] -> 0x00, 0x04
    cmp byte [si + 8], 0
    jne .next_rr
    cmp byte [si + 9], 4
    jne .next_rr
    ; Извлекаем 4 байта IP (offset si + 10)
    pop di
    mov al, [si + 10]
    mov [di], al
    mov al, [si + 11]
    mov [di + 1], al
    mov al, [si + 12]
    mov [di + 2], al
    mov al, [si + 13]
    mov [di + 3], al
    mov ax, 1
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret
.next_rr:
    pop di
    xor ax, ax
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret
