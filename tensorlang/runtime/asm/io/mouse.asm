; tensorlang/runtime/asm/io/mouse.asm
mouse_x dw 160
mouse_y dw 100
old_mouse_x dw 0xFFFF
old_mouse_y dw 0xFFFF
mouse_buttons db 0
mouse_z dw 0
mouse_scroll_delta dw 0
mouse_dev_id db 0
mouse_ivt_hooked db 0
mouse_kcb_mode db 0
mouse_bg_in_fb db 0
mouse_saved_ivt_off dw 0
mouse_saved_ivt_seg dw 0
packet_idx db 0
packet_buf times 4 db 0
mouse_bg times 64 db 0
mouse_sprite:
    db 2, 0, 0, 0, 0, 0, 0, 0
    db 2, 1, 2, 0, 0, 0, 0, 0
    db 2, 1, 1, 2, 0, 0, 0, 0
    db 2, 1, 1, 1, 2, 0, 0, 0
    db 2, 1, 1, 1, 1, 2, 0, 0
    db 2, 1, 2, 2, 2, 0, 0, 0
    db 2, 2, 0, 0, 0, 0, 0, 0
    db 0, 0, 0, 0, 0, 0, 0, 0

mouse_sync_kcb_proc:
    push es
    push ax
    mov ax, 0x0800
    mov es, ax
    cmp word [es:0x0000], 0x4B4C
    jne .not_kcb
    cmp word [es:0x0002], 0x3035
    jne .not_kcb
    cmp byte [es:0x002E], 1
    jne .not_kcb
    mov byte [mouse_kcb_mode], 1
    mov ax, [es:0x0020]
    mov [mouse_x], ax
    mov ax, [es:0x0022]
    mov [mouse_y], ax
    mov al, [es:0x0024]
    mov [mouse_buttons], al
    mov ax, [es:0x0026]
    or ax, ax
    jz .kcb_ok
    add [mouse_scroll_delta], ax
    mov word [es:0x0026], 0
.kcb_ok:
    pop ax
    pop es
    stc
    ret
.not_kcb:
    mov byte [mouse_kcb_mode], 0
    pop ax
    pop es
    clc
    ret

mouse_init_proc:
    push es
    push bx
    push ax
    push cx
    call mouse_sync_kcb_proc
    jc .m_kcb_init_done
    xor ax, ax
    mov es, ax
    cmp word [es:0x04F2], 0
    jne .m_sens_init
    mov word [es:0x04F2], 32
.m_sens_init:
    cli
    cmp byte [mouse_ivt_hooked], 1
    je .m_already_hooked
    mov ax, [es:0x01D0]
    mov [mouse_saved_ivt_off], ax
    mov ax, [es:0x01D2]
    mov [mouse_saved_ivt_seg], ax
    mov byte [mouse_ivt_hooked], 1
.m_already_hooked:
    mov word [es:0x74*4], mouse_irq12_handler
    mov [es:0x74*4 + 2], cs
    call ps2_wait_write
    mov al, 0xA8
    out 0x64, al
    call ps2_wait_write
    mov al, 0x20
    out 0x64, al
    call ps2_wait_read
    in al, 0x60
    or al, 0x02
    and al, 0xDF
    mov bl, al
    call ps2_wait_write
    mov al, 0x60
    out 0x64, al
    call ps2_wait_write
    mov al, bl
    out 0x60, al
    mov al, 0xF3
    call ps2_mouse_write
    mov al, 200
    call ps2_mouse_write
    mov al, 0xF3
    call ps2_mouse_write
    mov al, 100
    call ps2_mouse_write
    mov al, 0xF3
    call ps2_mouse_write
    mov al, 80
    call ps2_mouse_write
    mov al, 0xF2
    call ps2_mouse_write
    call ps2_wait_read
    in al, 0x60
    mov [mouse_dev_id], al
    mov al, 0xF4
    call ps2_mouse_write
    in al, 0xA1
    and al, 0xEF
    out 0xA1, al
    in al, 0x21
    and al, 0xFB
    out 0x21, al
    sti
.m_kcb_init_done:
    mov word [old_mouse_x], 0xFFFF
    mov word [old_mouse_y], 0xFFFF
    mov byte [mouse_bg_in_fb], 0
    mov word [mouse_scroll_delta], 0
    mov byte [packet_idx], 0
    pop cx
    pop ax
    pop bx
    pop es
    ret

mouse_shutdown_proc:
    call mouse_erase_proc
    cmp byte [mouse_kcb_mode], 1
    je .ms_done
    cmp byte [mouse_ivt_hooked], 1
    jne .ms_done
    push es
    push ax
    cli
    mov al, 0xF5
    call ps2_mouse_write
    call ps2_wait_write
    mov al, 0xA7
    out 0x64, al
    xor ax, ax
    mov es, ax
    mov ax, [mouse_saved_ivt_off]
    mov [es:0x01D0], ax
    mov ax, [mouse_saved_ivt_seg]
    mov [es:0x01D2], ax
    mov byte [mouse_ivt_hooked], 0
    sti
    pop ax
    pop es
.ms_done:
    ret

ps2_wait_write:
    push cx
    mov cx, 0x8000
.pww_loop:
    in al, 0x64
    test al, 0x02
    jz .pww_done
    loop .pww_loop
.pww_done:
    pop cx
    ret

ps2_wait_read:
    push cx
    mov cx, 0x8000
.pwr_loop:
    in al, 0x64
    test al, 0x01
    jnz .pwr_done
    loop .pwr_loop
.pwr_done:
    pop cx
    ret

ps2_mouse_write:
    push ax
    call ps2_wait_write
    mov al, 0xD4
    out 0x64, al
    call ps2_wait_write
    pop ax
    out 0x60, al
    call ps2_wait_read
    in al, 0x60
    ret

mouse_irq12_handler:
    pusha
    push ds
    push es
    push cs
    pop ds
    xor ax, ax
    mov es, ax
    in al, 0x64
    test al, 0x01
    jz .m_eoi
    test al, 0x20
    jz .m_eoi
    in al, 0x60
    mov bl, [packet_idx]
    xor bh, bh
    cmp bx, 4
    jae .m_drop_reset
    mov [packet_buf + bx], al
    inc byte [packet_idx]
    cmp byte [mouse_dev_id], 3
    je .m_check_4
    cmp byte [packet_idx], 3
    jae .m_process
    jmp .m_eoi
.m_check_4:
    cmp byte [packet_idx], 4
    jb .m_eoi
.m_process:
    mov byte [packet_idx], 0
    mov al, [packet_buf]
    and al, 7
    mov byte [mouse_buttons], al
    mov al, [packet_buf]
    xor bx, bx
    mov bl, [packet_buf + 1]
    test al, 0x10
    jz .m_x_pos
    mov bh, 0xFF
.m_x_pos:
    mov ax, bx
    imul word [es:0x04F2]
    cmp ax, 0
    jge .m_x_shift
    add ax, 31
.m_x_shift:
    sar ax, 5
    add word [mouse_x], ax
    mov al, [packet_buf]
    xor bx, bx
    mov bl, [packet_buf + 2]
    test al, 0x20
    jz .m_y_pos
    mov bh, 0xFF
.m_y_pos:
    mov ax, bx
    imul word [es:0x04F2]
    cmp ax, 0
    jge .m_y_shift
    add ax, 31
.m_y_shift:
    sar ax, 5
    sub word [mouse_y], ax
    cmp word [mouse_x], 0
    jge .m_cx_max
    mov word [mouse_x], 0
.m_cx_max:
    cmp word [mouse_x], 312
    jle .m_cy
    mov word [mouse_x], 312
.m_cy:
    cmp word [mouse_y], 0
    jge .m_cy_max
    mov word [mouse_y], 0
.m_cy_max:
    cmp word [mouse_y], 192
    jle .m_chk_z
    mov word [mouse_y], 192
.m_chk_z:
    cmp byte [mouse_dev_id], 3
    jne .m_eoi
    mov al, [packet_buf + 3]
    and al, 0x0F
    test al, 0x08
    jz .m_z_p
    or al, 0xF0
.m_z_p:
    cbw
    add word [mouse_z], ax
    add word [mouse_scroll_delta], ax
    jmp .m_eoi
.m_drop_reset:
    mov byte [packet_idx], 0
.m_eoi:
    mov al, 0x20
    out 0xA0, al
    out 0x20, al
    pop es
    pop ds
    popa
    iret

mouse_draw_proc:
    pusha
    push ds
    push es
    cmp cx, 0
    jge .m_d_cx_hi
    xor cx, cx
.m_d_cx_hi:
    cmp cx, 312
    jle .m_d_cy_lo
    mov cx, 312
.m_d_cy_lo:
    cmp dx, 0
    jge .m_d_cy_hi
    xor dx, dx
.m_d_cy_hi:
    cmp dx, 192
    jle .m_d_clamped
    mov dx, 192
.m_d_clamped:
    cmp word [vga_framebuffer], 0xA000
    je .m_d_direct_vram

    ; Double-buffered mode (e.g. 0x8000): backbuffer stays free of cursor pixels.
    ; Always sample fresh 8x8 from backbuffer, blit cursor, flip to 0xA000,
    ; then immediately restore backbuffer so stationary redraws never freeze.
    cmp byte [mouse_bg_in_fb], 1
    jne .m_d_bb_sample
    call mouse_erase_proc
.m_d_bb_sample:
    mov [old_mouse_x], cx
    mov [old_mouse_y], dx
    mov ax, [vga_framebuffer]
    mov es, ax
    xor bx, bx
    mov si, 8
.m_d_bb_row:
    push cx
    push dx
    imul di, dx, 320
    add di, cx
    mov dl, 8
.m_d_bb_col:
    mov al, es:[di]
    mov [mouse_bg + bx], al
    mov al, [mouse_sprite + bx]
    cmp al, 0
    je .m_d_bb_skip
    cmp al, 1
    jne .m_d_bb_blk
    mov byte es:[di], 15
    jmp .m_d_bb_skip
.m_d_bb_blk:
    mov byte es:[di], 0
.m_d_bb_skip:
    inc di
    inc bx
    dec dl
    jnz .m_d_bb_col
    pop dx
    pop cx
    inc dx
    dec si
    jnz .m_d_bb_row

    call vga_flip_proc

    mov cx, [old_mouse_x]
    mov dx, [old_mouse_y]
    mov ax, [vga_framebuffer]
    mov es, ax
    xor bx, bx
    mov si, 8
.m_d_bbr_row:
    push cx
    push dx
    imul di, dx, 320
    add di, cx
    mov dl, 8
.m_d_bbr_col:
    mov al, [mouse_bg + bx]
    mov es:[di], al
    inc di
    inc bx
    dec dl
    jnz .m_d_bbr_col
    pop dx
    pop cx
    inc dx
    dec si
    jnz .m_d_bbr_row
    mov byte [mouse_bg_in_fb], 0
    jmp .m_d_exit

.m_d_direct_vram:
    cmp byte [mouse_bg_in_fb], 1
    jne .m_d_vram_fresh
    cmp cx, [old_mouse_x]
    jne .m_d_vram_moved
    cmp dx, [old_mouse_y]
    je .m_d_vram_stationary
.m_d_vram_moved:
    call mouse_erase_proc
    jmp .m_d_vram_fresh

.m_d_vram_stationary:
    mov ax, 0xA000
    mov es, ax
    xor bx, bx
    mov si, 8
.m_d_vs_row:
    push cx
    push dx
    imul di, dx, 320
    add di, cx
    mov dl, 8
.m_d_vs_col:
    mov al, es:[di]
    mov ah, [mouse_sprite + bx]
    cmp ah, 0
    jne .m_d_vs_opaque
    mov [mouse_bg + bx], al
    jmp .m_d_vs_next
.m_d_vs_opaque:
    cmp ah, 1
    jne .m_d_vs_chk_blk
    cmp al, 15
    je .m_d_vs_set_wht
    mov [mouse_bg + bx], al
.m_d_vs_set_wht:
    mov byte es:[di], 15
    jmp .m_d_vs_next
.m_d_vs_chk_blk:
    cmp al, 0
    je .m_d_vs_set_blk
    mov [mouse_bg + bx], al
.m_d_vs_set_blk:
    mov byte es:[di], 0
.m_d_vs_next:
    inc di
    inc bx
    dec dl
    jnz .m_d_vs_col
    pop dx
    pop cx
    inc dx
    dec si
    jnz .m_d_vs_row
    mov byte [mouse_bg_in_fb], 1
    jmp .m_d_exit

.m_d_vram_fresh:
    mov [old_mouse_x], cx
    mov [old_mouse_y], dx
    mov ax, [vga_framebuffer]
    mov es, ax
    xor bx, bx
    mov si, 8
.m_d_row:
    push cx
    push dx
    imul di, dx, 320
    add di, cx
    mov dl, 8
.m_d_col:
    mov al, es:[di]
    mov [mouse_bg + bx], al
    mov al, [mouse_sprite + bx]
    cmp al, 0
    je .m_d_skip
    cmp al, 1
    jne .m_d_blk
    mov byte es:[di], 15
    jmp .m_d_skip
.m_d_blk:
    mov byte es:[di], 0
.m_d_skip:
    inc di
    inc bx
    dec dl
    jnz .m_d_col
    pop dx
    pop cx
    inc dx
    dec si
    jnz .m_d_row
    mov byte [mouse_bg_in_fb], 1

.m_d_exit:
    pop es
    pop ds
    popa
    ret

mouse_erase_proc:
    pusha
    push ds
    push es
    mov cx, [old_mouse_x]
    cmp cx, 0xFFFF
    je .m_e_end
    mov dx, [old_mouse_y]
    mov word [old_mouse_x], 0xFFFF
    cmp byte [mouse_bg_in_fb], 1
    jne .m_e_end
    mov byte [mouse_bg_in_fb], 0
    mov ax, [vga_framebuffer]
    mov es, ax
    xor bx, bx
    mov si, 8
.m_e_row:
    push cx
    push dx
    imul di, dx, 320
    add di, cx
    mov dl, 8
.m_e_col:
    mov al, [mouse_bg + bx]
    mov es:[di], al
    inc di
    inc bx
    dec dl
    jnz .m_e_col
    pop dx
    pop cx
    inc dx
    dec si
    jnz .m_e_row
.m_e_end:
    pop es
    pop ds
    popa
    ret

mouse_update_proc:
    pusha
    call mouse_sync_kcb_proc
    mov ax, [mouse_x]
    mov bx, [mouse_y]
    cmp ax, [old_mouse_x]
    jne .do_update
    cmp bx, [old_mouse_y]
    je .done_update
.do_update:
    call mouse_erase_proc
    mov cx, [mouse_x]
    mov dx, [mouse_y]
    call mouse_draw_proc
.done_update:
    popa
    ret
