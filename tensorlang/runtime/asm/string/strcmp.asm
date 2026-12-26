strcmp:
    push si
    push di
    push ax
strcmp_loop:
    mov al, [si]
    mov bl, [di]
    cmp al, bl
    jne strcmp_not_equal
    or al, al
    jz strcmp_equal
    inc si
    inc di
    jmp strcmp_loop
strcmp_not_equal:
    pop ax
    pop di
    pop si
    mov ax, 1
    ret
strcmp_equal:
    pop ax
    pop di
    pop si
    xor ax, ax
    ret
