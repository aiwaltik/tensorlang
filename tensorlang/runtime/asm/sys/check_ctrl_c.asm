check_ctrl_c:
    pushf
    push ax
    push bx
    push es
    mov ax, cs
    cmp ax, 0x3000
    jb .ok
    xor ax, ax
    mov es, ax
    cmp byte [es:0x04E4], 1
    jne .ok
    cmp byte [es:0x04E5], 1
    je .abort
    mov bx, [es:0x041A]
    cmp bx, [es:0x041C]
    je .ok
.scan_buf:
    mov ax, [es:bx + 0x0400]
    cmp al, 0x03
    je .abort
    cmp ah, 0x2E
    jne .next_key
    test byte [es:0x0417], 0x04
    jnz .abort
.next_key:
    add bx, 2
    cmp bx, 0x003E
    jb .no_wrap
    mov bx, 0x001E
.no_wrap:
    cmp bx, [es:0x041C]
    jne .scan_buf
.ok:
    pop es
    pop bx
    pop ax
    popf
    ret
.abort:
    cli
    mov byte [es:0x04E5], 0
    mov byte [es:0x04E4], 0
    and byte [es:0x0417], 0xFB
    mov ax, [es:0x041C]
    mov [es:0x041A], ax
    mov al, [es:0x0449]
    mov bx, [cs:ctrlc_saved_color]
    or bl, bl
    jnz .color_ok
    mov bx, 0x010F
.color_ok:
    mov [es:0x04F0], bx
    cmp al, 0x03
    je .video_ok
    mov ax, 0x0003
    int 0x10
.video_ok:
    push cs
    pop ds
    push cs
    pop es
    mov sp, [cs:ctrlc_initial_sp]
    call print_newline
    mov al, '^'
    call print_char
    mov al, 'C'
    call print_char
    call print_newline
    retf
ctrlc_initial_sp: dw 0
ctrlc_saved_color: dw 0x010F
