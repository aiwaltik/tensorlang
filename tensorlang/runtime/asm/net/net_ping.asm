net_ping_proc:
    ; Вход: si = строка хоста (домен или IP)
    pusha
    ; Сохраняем имя хоста в net_domain_buf
    push si
    mov di, net_domain_buf
.copy_host:
    lodsb
    stosb
    or al, al
    jnz .copy_host
    pop si
    ; 1. Инициализация сети
    call net_init
    ; 2. DNS-резолв / парсинг IP
    mov si, net_domain_buf
    mov di, net_target_ip
    call net_dns_resolve
    or ax, ax
    jnz .dns_ok
    ; Ошибка резолва
    mov si, .msg_resolve_err
    call print_string_no_newline
    mov si, net_domain_buf
    call print_string_no_newline
    mov si, .msg_unknown_host
    call print_string
    popa
    ret
.msg_resolve_err: db 'ping: cannot resolve ', 0
.msg_unknown_host: db ': Unknown host', 0
.dns_ok:
    ; Форматируем IP адрес
    mov si, net_target_ip
    mov di, net_ip_str_buf
    call net_format_ip
    ; Выводим баннер PING ...
    mov si, .msg_ping_start
    call print_string_no_newline
    mov si, net_domain_buf
    call print_string_no_newline
    mov si, .msg_ping_paren
    call print_string_no_newline
    mov si, net_ip_str_buf
    call print_string_no_newline
    mov si, .msg_ping_bytes
    call print_string
    call print_newline
    ; Цикл из 4 пингов
    mov bp, 0           ; bp = число полученных ответов (received)
    mov cx, 1           ; cx = sequence number (1..4)
.ping_loop:
    mov [net_seq_num], cx
    ; Формируем ICMP Echo Request пакет
    mov di, net_packet_buf
    ; Eth Header (14 bytes)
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
    ; IPv4 Header (20 bytes at offset 14)
    mov byte [di], 0x45
    mov byte [di+1], 0x00
    mov byte [di+2], 0x00       ; Total Len: 60 (0x003C)
    mov byte [di+3], 0x3C
    mov word [di+4], 0x3713     ; ID
    mov word [di+6], 0x0040     ; Flags: DF
    mov byte [di+8], 64         ; TTL
    mov byte [di+9], 1          ; ICMP
    mov word [di+10], 0         ; Checksum
    ; Src IP
    mov al, [net_ip]
    mov [di+12], al
    mov al, [net_ip+1]
    mov [di+13], al
    mov al, [net_ip+2]
    mov [di+14], al
    mov al, [net_ip+3]
    mov [di+15], al
    ; Dst IP
    mov al, [net_target_ip]
    mov [di+16], al
    mov al, [net_target_ip+1]
    mov [di+17], al
    mov al, [net_target_ip+2]
    mov [di+18], al
    mov al, [net_target_ip+3]
    mov [di+19], al
    add di, 20
    ; ICMP Header (8 bytes at offset 34)
    mov byte [di], 8            ; Type = 8 (Echo Request)
    mov byte [di+1], 0          ; Code = 0
    mov word [di+2], 0          ; Checksum
    mov word [di+4], 0x3713     ; Identifier
    mov ax, [net_seq_num]
    mov [di+6], ah              ; Sequence (Big Endian)
    mov [di+7], al
    add di, 8
    ; ICMP Payload (32 bytes data)
    mov si, .ping_payload
    mov cx, 32
    rep movsb
    ; Подсчет IP чексуммы (20 bytes)
    mov si, net_packet_buf + 14
    mov cx, 20
    call net_calc_checksum
    mov [net_packet_buf + 24], ax
    ; Подсчет ICMP чексуммы (40 bytes)
    mov si, net_packet_buf + 34
    mov cx, 40
    call net_calc_checksum
    mov [net_packet_buf + 36], ax
    ; Запоминаем начальное время (BIOS timer ticks at 0040:006C)
    push es
    xor ax, ax
    mov es, ax
    mov ax, [es:0x046C]
    mov [net_time_start], ax
    pop es
    ; Отправка пакета (74 bytes)
    mov si, net_packet_buf
    mov cx, 74
    call net_send_frame
.wait_reply:
    mov di, net_recv_buf
    call net_recv_frame
    or ax, ax
    jz .reply_tick
    ; Проверяем IPv4 + ICMP Echo Reply (Type 0, Code 0)
    cmp word [net_recv_buf + 12], 0x0008
    jne .reply_tick
    cmp byte [net_recv_buf + 23], 1          ; ICMP
    jne .reply_tick
    cmp byte [net_recv_buf + 34], 0          ; Type 0 (Echo Reply)
    jne .reply_tick
    cmp word [net_recv_buf + 38], 0x3713     ; ID match
    jne .reply_tick
    ; Проверяем sequence number
    mov al, [net_recv_buf + 40]
    mov ah, [net_recv_buf + 41]
    xchg al, ah
    cmp ax, [net_seq_num]
    jne .reply_tick
    ; Ответ успешно получен!
    inc bp              ; received++
    ; Вычисляем RTT
    push es
    xor ax, ax
    mov es, ax
    mov ax, [es:0x046C]
    pop es
    sub ax, [net_time_start]
    mov bx, 55
    mul bx
    or ax, ax
    jnz .has_rtt
    mov ax, 1           ; <1 ms
.has_rtt:
    push ax             ; save time_ms
    ; Выводим: 32 bytes from <ip>: icmp_seq=X ttl=Y time=Zms
    mov si, .msg_bytes_from
    call print_string_no_newline
    mov si, net_ip_str_buf
    call print_string_no_newline
    mov si, .msg_seq
    call print_string_no_newline
    mov ax, [net_seq_num]
    call print_number
    mov si, .msg_ttl
    call print_string_no_newline
    xor ax, ax
    mov al, [net_recv_buf + 22] ; TTL from IP header
    call print_number
    mov si, .msg_time
    call print_string_no_newline
    pop ax              ; restore time_ms
    call print_number
    mov si, .msg_ms
    call print_string
    call print_newline
    jmp .ping_next
.reply_tick:
    mov ah, 0x01
    int 0x16
    jz .no_ctrlc_reply
    cmp al, 0x03
    je .ping_ctrlc
.no_ctrlc_reply:
    push es
    xor ax, ax
    mov es, ax
    mov ax, [es:0x046C]
    pop es
    sub ax, [net_time_start]
    cmp ax, 36          ; ~2 seconds timeout
    jb .wait_reply
    ; Таймаут пакета
    mov si, .msg_timeout
    call print_string_no_newline
    mov ax, [net_seq_num]
    call print_number
    call print_newline
.ping_next:
    mov cx, [net_seq_num]
    inc cx
    cmp cx, 5
    je .ping_summary
    ; Задержка между пингами (~400мс = ~7 ticks)
    push es
    xor ax, ax
    mov es, ax
    mov ax, [es:0x046C]
    pop es
    mov bx, ax
.delay_between:
    mov ah, 0x01
    int 0x16
    jz .no_ctrlc_delay
    cmp al, 0x03
    je .ping_ctrlc
.no_ctrlc_delay:
    push es
    xor ax, ax
    mov es, ax
    mov ax, [es:0x046C]
    pop es
    sub ax, bx
    cmp ax, 7
    jb .delay_between
    jmp .ping_loop
.ping_ctrlc:
    mov ah, 0x00
    int 0x16
    mov al, '^'
    call print_char
    mov al, 'C'
    call print_char
    call print_newline
.ping_summary:
    ; Вывод статистики
    call print_newline
    mov si, .msg_stat_head
    call print_string_no_newline
    mov si, net_domain_buf
    call print_string_no_newline
    mov si, .msg_stat_tail
    call print_string
    call print_newline
    mov ax, 4
    call print_number
    mov si, .msg_tx
    call print_string_no_newline
    mov ax, bp
    call print_number
    mov si, .msg_rx
    call print_string_no_newline
    ; Вычисляем % потерь: (4 - bp) * 25
    mov ax, 4
    sub ax, bp
    mov bx, 25
    mul bx
    call print_number
    mov si, .msg_loss
    call print_string
    call print_newline
    popa
    ret
.msg_ping_start: db 'PING ', 0
.msg_ping_paren: db ' (', 0
.msg_ping_bytes: db '): 32 data bytes', 0
.msg_bytes_from: db '32 bytes from ', 0
.msg_seq:        db ': icmp_seq=', 0
.msg_ttl:        db ' ttl=', 0
.msg_time:       db ' time=', 0
.msg_ms:         db 'ms', 0
.msg_timeout:    db 'Request timeout for icmp_seq ', 0
.msg_stat_head:  db '--- ', 0
.msg_stat_tail:  db ' ping statistics ---', 0
.msg_tx:         db ' packets transmitted, ', 0
.msg_rx:         db ' received, ', 0
.msg_loss:       db '% packet loss', 0
.ping_payload:   db 'TensorLang OS 0.0.3 Network Ping', 0
