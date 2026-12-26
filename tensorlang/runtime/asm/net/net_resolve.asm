net_resolve_proc:
    ; Вход: si = имя домена
    ; Выход: si = указатель на строку IP (net_ip_str_buf)
    push di
    call net_init
    mov di, net_target_ip
    call net_dns_resolve
    mov si, net_target_ip
    mov di, net_ip_str_buf
    call net_format_ip
    mov si, net_ip_str_buf
    mov ax, si
    pop di
    ret
