[BITS 16]
[ORG 0x7c00]

main:
    mov word [var_0], 8192
    ; --- boot.begin(0x7c00) ---
    cli
    xor ax, ax
    mov ds, ax
    mov es, ax
    mov ss, ax
    mov sp, 0x7c00
    sti
    mov [0x500], dl
    mov word [var_1], 3
    call user_func_bios_video_set_mode
    mov word [var_2], str_0
    mov word [var_3], 14
    call user_func_bios_video_println
    ; --- boot.load ---
    push ds
    xor ax, ax
    mov ds, ax
    mov dl, [0x500]
    pop ds
    push dx
    xor ah, ah
    int 0x13
    pop dx
    push es
    mov ax, [var_0]
    mov es, ax
    xor bx, bx
    mov cx, 0x2
    mov dh, 0x0
    mov ax, 0x210
    int 0x13
    pop es
    jc boot_load_err_1
    xor ax, ax
    jmp boot_load_ok_1
boot_load_err_1:
    mov al, ah
    xor ah, ah
boot_load_ok_1:
    mov [var_4], ax
    cmp ax, 0
    je else_1
    mov word [var_2], str_1
    mov word [var_3], 12
    call user_func_bios_video_println
    cli
    hlt
else_1:
endif_1:

    ; --- boot.exec ---
    xor ax, ax
    mov ds, ax
    mov dl, [0x500]
    mov ax, [var_0]
    mov ds, ax
    mov es, ax
    push ax
    xor ax, ax
    push ax
    retf
    jmp $ ; Вечный цикл ядра

; --- ПОЛЬЗОВАТЕЛЬСКИЕ ФУНКЦИИ ---

user_func_bios_video_set_mode_fptr:
user_func_bios_video_set_mode:
    mov ax, [var_1]
    mov ah, 0
    xor bx, bx
    xor cx, cx
    xor dx, dx
    int 0x10
user_func_bios_video_set_mode_exit:
    ret

user_func_bios_video_putc_fptr:
user_func_bios_video_putc:
    mov ax, [var_5]
    cmp ax, 32
    jl else_2
    mov ax, [var_5]
    mov ah, 9
    mov bx, [var_6]
    mov cx, 1
    xor dx, dx
    int 0x10
else_2:
endif_2:

    mov ax, [var_5]
    mov ah, 14
    xor bx, bx
    xor cx, cx
    xor dx, dx
    int 0x10
user_func_bios_video_putc_exit:
    ret

user_func_bios_video_prints_fptr:
user_func_bios_video_prints:
    mov ax, [var_7]
while_start_1:
    mov bx, [var_7]
    xor ax, ax
    mov al, [bx]
    mov [var_9], ax
    cmp ax, 0
    je while_end_1
else_3:
endif_3:

    mov bx, [var_9]
    mov [var_5], bx
    mov bx, [var_8]
    mov [var_6], bx
    call user_func_bios_video_putc
    mov ax, [var_7]
    inc ax
    mov [var_7], ax
    jmp while_start_1
while_end_1:

user_func_bios_video_prints_exit:
    ret

user_func_bios_video_println_fptr:
user_func_bios_video_println:
    mov bx, [var_2]
    mov [var_7], bx
    mov bx, [var_3]
    mov [var_8], bx
    call user_func_bios_video_prints
    mov ax, 3597
    xor bx, bx
    xor cx, cx
    xor dx, dx
    int 0x10
    mov ax, 3594
    xor bx, bx
    xor cx, cx
    xor dx, dx
    int 0x10
user_func_bios_video_println_exit:
    ret

; ========== СТАНДАРТНЫЕ ФУНКЦИИ РАНТАЙМА ==========

str_0:
    db 91, 84, 105, 103, 101, 114, 32, 79, 83, 93, 32, 66, 111, 111, 116, 108, 111, 97, 100, 101, 114, 32, 115, 116, 97, 114, 116, 101, 100, 46, 46, 46, 0
str_1:
    db 68, 105, 115, 107, 32, 114, 101, 97, 100, 32, 101, 114, 114, 111, 114, 33, 0
var_0 dw 0
var_1 dw 0
var_2 dw 0
var_3 dw 0
var_4 dw 0
var_5 dw 0
var_6 dw 0
var_7 dw 0
var_8 dw 0
var_9 dw 0

; --- ВЫРАВНИВАНИЕ И СИГНАТУРА ОБРАЗА ---
times 510 - ($ - $$) db 0
dw 0xaa55
