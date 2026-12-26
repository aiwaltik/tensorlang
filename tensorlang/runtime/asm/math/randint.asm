randint:
    ; bx = low, cx = high
    push dx
    push cx
    push bx
    call random          ; ax = random()
    pop bx
    pop cx
    sub cx, bx
    jl .empty_range
    inc cx               ; range = high - low + 1
    jz .full_range
    xor dx, dx
    div cx               ; dx = ax % range
    mov ax, dx
    add ax, bx           ; result = low + (ax % range)
    pop dx
    ret
.empty_range:
    mov ax, bx
    pop dx
    ret
.full_range:
    add ax, bx
    pop dx
    ret
