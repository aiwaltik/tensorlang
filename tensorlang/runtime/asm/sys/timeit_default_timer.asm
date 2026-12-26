timeit_default_timer:
    push bx
    push cx
    push si
    push di
    push es

    sti
    nop
    cli
    xor ax, ax
    mov es, ax
    mov bx, [es:0x046C]
    out 0x43, al
    in al, 0x40
    mov cl, al
    in al, 0x40
    mov ch, al
    sti

    cmp byte [es:0x04E6], 0x5A
    je .calc_delta

    mov byte [es:0x04E6], 0x5A
    mov byte [es:0x04E7], 0
    mov [es:0x04E8], bx
    mov [es:0x04EA], cx

    ; Initial timer reading in seconds (16.16 fixed-point)
    mov ax, cx
    not ax
    mov dx, 3600
    mul dx
    mov ax, dx
    mov dx, 1

    mov [es:0x04EC], ax
    mov [es:0x04EE], dx
    jmp .done

.calc_delta:
    mov di, bx
    sub di, [es:0x04E8]
    cmp di, 32000
    jbe .bios_ok
    xor di, di
.bios_ok:
    cmp byte [es:0x04E7], 1
    jne .check_wrap
    mov byte [es:0x04E7], 0
    test di, di
    jz .check_wrap
    dec di

.check_wrap:
    mov ax, [es:0x04EA]
    cmp cx, ax
    jbe .no_pit_wrap
    test di, di
    jz .mark_early_wrap
    dec di
    jmp .no_pit_wrap
.mark_early_wrap:
    mov byte [es:0x04E7], 1

.no_pit_wrap:
    sub ax, cx

    mov [es:0x04E8], bx
    mov [es:0x04EA], cx

    ; si = (delta_pit * 3600) >> 16
    mov dx, 3600
    mul dx
    mov si, dx

    ; dx:ax = delta_bios * 3600 + si
    mov ax, di
    mov dx, 3600
    mul dx
    add ax, si
    adc dx, 0

    ; Minimum measurable step: 7 / 65536 ~= 0.0001s
    test dx, dx
    jnz .add_acc
    cmp ax, 7
    jae .add_acc
    mov ax, 7

.add_acc:
    add [es:0x04EC], ax
    adc [es:0x04EE], dx
    mov ax, [es:0x04EC]
    mov dx, [es:0x04EE]

.done:
    pop es
    pop di
    pop si
    pop cx
    pop bx
    ret
