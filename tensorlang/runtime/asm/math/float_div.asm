float_div:
    push ebx
    push dx
    push ax
    pop eax             ; EAX = числитель (16.16 signed)
    push cx
    push bx
    pop ebx             ; EBX = знаменатель (16.16 signed)
    test ebx, ebx
    jz .div_zero

    mov edx, eax
    sar edx, 16
    shl eax, 16
    idiv ebx            ; EAX = (числитель << 16) / знаменатель
    mov edx, eax
    shr edx, 16         ; DX:AX = результат в формате 16.16
    pop ebx
    ret

.div_zero:
    xor ax, ax
    xor dx, dx
    pop ebx
    ret
