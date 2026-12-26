random:
    push bx
    push cx
    push dx
    mov bx, [random_seed]
    test bx, bx
    jnz .have_seed
    xor ax, ax
    int 0x1A                ; cx:dx = BIOS timer ticks since midnight
    mov bx, dx
    xor bx, cx
    rdtsc                   ; edx:eax = CPU timestamp counter
    xor bx, ax
    in al, 0x40             ; PIT channel 0 counter low byte
    mov ah, al
    in al, 0x40             ; PIT channel 0 counter high byte
    xor bx, ax
    mov al, 0x00            ; CMOS RTC seconds
    out 0x70, al
    in al, 0x71
    xor bl, al
    test bx, bx
    jnz .have_seed
    mov bx, 0xACE1
.have_seed:
    mov ax, 25173
    mul bx
    add ax, 13849
    test ax, ax
    jnz .store_seed
    mov ax, 1
.store_seed:
    mov [random_seed], ax
    xor ax, dx              ; mix upper 16 bits of product into output
    pop dx
    pop cx
    pop bx
    ret
