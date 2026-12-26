net_get_ip_proc:
    ; Выход: si = указатель на строку собственного IP ('10.0.2.15')
    push di
    mov si, net_ip
    mov di, net_ip_str_buf
    call net_format_ip
    mov si, net_ip_str_buf
    mov ax, si
    pop di
    ret
