find_free_cluster:
    push bx
    push cx
    push dx
    push si
    ; максимальное количество кластеров = (размер FAT в байтах * 2) / 3
    mov ax, [bpb_sectors_per_fat]
    mov cx, 512
    mul cx                      ; ax = размер FAT в байтах
    shl ax, 1                   ; умножить на 2
    mov bx, 3
    xor dx, dx
    div bx                      ; ax = максимальное число кластеров
    mov cx, ax                  ; cx = всего кластеров (включая 0,1)
    sub cx, 2                   ; исключаем 0 и 1
    jle .no_free
    mov bx, 2                   ; начинаем с кластера 2
.loop:
    push bx
    ; вычислить смещение для кластера bx
    mov ax, bx
    shl ax, 1                   ; *2
    add ax, bx                  ; *3
    shr ax, 1                   ; /2 = смещение в байтах
    mov si, fat_buffer
    add si, ax
    ; читаем значение
    mov ax, [si]
    pop bx
    test bl, 1
    jz .even
    shr ax, 4
    jmp .check
.even:
    and ax, 0x0FFF
.check:
    cmp ax, 0
    je .found
    inc bx
    loop .loop
.no_free:
    xor ax, ax
    jmp .done
.found:
    mov ax, bx
.done:
    pop si
    pop dx
    pop cx
    pop bx
    ret
