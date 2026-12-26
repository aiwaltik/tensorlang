float_mul:
    push ebx
    push dx
    push ax
    pop eax             ; EAX = op1 (16.16 signed)
    push cx
    push bx
    pop ebx             ; EBX = op2 (16.16 signed)
    imul ebx            ; EDX:EAX = 64-bit product
    add eax, 0x8000     ; Округление
    adc edx, 0
    shrd eax, edx, 16   ; Сдвиг вправо на 16 бит
    mov edx, eax
    shr edx, 16         ; DX:AX = результат в формате 16.16
    pop ebx
    ret
