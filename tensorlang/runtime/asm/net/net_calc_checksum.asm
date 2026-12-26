net_calc_checksum:
    ; Вход: si = данные, cx = длина
    ; Выход: ax = контрольная сумма (1's complement)
    push bx
    push cx
    push dx
    push si
    xor dx, dx
    xor bx, bx
    push cx
    shr cx, 1
    jz .check_odd
.csum_loop:
    lodsw
    add dx, ax
    adc bx, 0
    loop .csum_loop
.check_odd:
    pop cx
    test cx, 1
    jz .csum_fold
    lodsb
    xor ah, ah
    add dx, ax
    adc bx, 0
.csum_fold:
    add dx, bx
    adc dx, 0
    mov ax, dx
    not ax
    pop si
    pop dx
    pop cx
    pop bx
    ret
