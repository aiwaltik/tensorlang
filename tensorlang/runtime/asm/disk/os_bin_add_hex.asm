os_bin_add_hex:
    pusha
    mov di, os_bin_buffer
    add di, [os_bin_count]
    mov cx, [os_bin_count]
.loop:
    lodsb
    cmp al, 0
    je .done
    cmp al, ' '
    je .loop
    cmp al, 13
    je .loop
    cmp al, 10
    je .loop
    cmp al, 9
    je .loop
    call .char_to_val
    shl al, 4
    mov bl, al
    lodsb
    cmp al, 0
    je .done_half
    call .char_to_val
    add al, bl
    stosb
    inc cx
    jmp .loop
.done_half:
    mov al, bl
    stosb
    inc cx
.done:
    mov [os_bin_count], cx
    popa
    ret

.char_to_val:
    cmp al, '9'
    jbe .num
    cmp al, 'F'
    jbe .upper
    sub al, 'a' - 10
    ret
.upper:
    sub al, 'A' - 10
    ret
.num:
    sub al, '0'
    ret
