read_string:
    push ax
    push bx
    push di
    mov di, si
read_string_loop:
    call read_char
    cmp al, 0x03
    je read_string_ctrl_c
    cmp al, 0x0D
    je read_string_done
    cmp al, 0x08
    je read_string_backspace
    mov [di], al
    inc di
    call print_char
    jmp read_string_loop
read_string_ctrl_c:
    mov al, '^'
    call print_char
    mov al, 'C'
    call print_char
    mov byte [si], 0
    call print_newline
    pop di
    pop bx
    pop ax
    ret
read_string_backspace:
    cmp di, si
    je read_string_loop
    dec di
    mov al, 0x08
    call print_char
    mov al, ' '
    call print_char
    mov al, 0x08
    call print_char
    jmp read_string_loop
read_string_done:
    mov byte [di], 0
    call print_newline
    pop di
    pop bx
    pop ax
    ret
