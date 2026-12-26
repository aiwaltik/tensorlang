len_string:
    push bx
    push si
    xor cx, cx
len_loop:
    lodsb
    or al, al
    jz len_done
    inc cx
    jmp len_loop
len_done:
    mov ax, cx
    pop si
    pop bx
    ret
