vga_flip_proc:
    cmp word [vga_framebuffer], 0xA000
    je vga_flip_done
    push ax
    push cx
    push si
    push di
    push ds
    push es
    mov ax, [vga_framebuffer]
    mov ds, ax
    mov ax, 0xA000
    mov es, ax
    xor si, si
    xor di, di
    mov cx, 32000
    cld
    rep movsw
    pop es
    pop ds
    pop di
    pop si
    pop cx
    pop ax
vga_flip_done:
    ret
