os_exec:
    ; Вход: si = указатель на имя файла (в DS)
    ; Выход: ax = 0 (успех), 1 (не найден / ошибка)
    pusha
    push ds
    push es
    push ds
    pop es

    push si
    ; --- Подготовка имени 8.3 (для фильтрации SHELL/GUI в Ctrl+C) ---
    mov di, cat_filename_buffer
    mov cx, 11
    mov al, ' '
    rep stosb
    mov di, cat_filename_buffer
    mov cx, 8
.copy_name:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    je .found_dot
    cmp al, '\'
    je .reset_basename
    cmp al, '/'
    je .reset_basename
    cmp al, ':'
    je .reset_basename
    cmp al, 'a'
    jb .store_ch
    cmp al, 'z'
    ja .store_ch
    sub al, 32
.store_ch:
    stosb
    loop .copy_name
    jmp .skip_to_dot
.reset_basename:
    mov di, cat_filename_buffer
    mov cx, 11
    mov al, ' '
    rep stosb
    mov di, cat_filename_buffer
    mov cx, 8
    jmp .copy_name
.skip_to_dot:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    jne .skip_to_dot
.found_dot:
    mov di, cat_filename_buffer + 8
    mov cx, 3
.copy_ext:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, 'a'
    jb .store_ext
    cmp al, 'z'
    ja .store_ext
    sub al, 32
.store_ext:
    stosb
    loop .copy_ext
.name_done:
    pop bx               ; bx = исходный si (указатель на имя файла в DS)
    mov [cs:.exec_name_ptr], bx

    ; --- Проверяем активность ядра LamaOS v5 (0x0800:0x0000 == 0x4C4B, ver >= 0x0500) ---
    push es
    mov ax, 0x0800
    mov es, ax
    cmp word [es:0x0000], 0x4C4B
    jne .legacy_exec
    cmp word [es:0x0002], 0x0500
    jb .legacy_exec
    mov ax, [es:0x001A]
    mov [cs:.saved_parent_pid], ax
    pop es
    mov byte [cs:.use_v5_exec], 1
    jmp .run

.legacy_exec:
    pop es
    mov byte [cs:.use_v5_exec], 0
    ; --- ДИНАМИЧЕСКОЕ ВЫДЕЛЕНИЕ СЕГМЕНТОВ (Standalone / TigerOS) ---
    mov ax, cs
    add ax, 0x1000
    mov [.target_seg], ax
    mov word [cs:.f_ptr+2], ax

    mov cx, ax
    mov ax, 20           ; SYS_FS_LOAD_SEG
    xor dx, dx
    int 0x80
    cmp ax, 0
    je .err_exit
    cmp ax, 0xFFFF
    je .err_exit

.run:
    mov byte [cs:.is_child_prog], 0
    mov ax, cs
    cmp ax, 0x2000
    jb .do_call

    ; Не перехватываем Ctrl+C для системных оболочек SHELL.BIN и GUI.BIN
    cmp word [cat_filename_buffer], 'SH'
    jne .check_gui_bin
    cmp word [cat_filename_buffer + 2], 'EL'
    jne .check_gui_bin
    cmp byte [cat_filename_buffer + 4], 'L'
    je .disarm_for_shell
.check_gui_bin:
    cmp word [cat_filename_buffer], 'GU'
    jne .arm_ctrlc
    cmp byte [cat_filename_buffer + 2], 'I'
    jne .arm_ctrlc
.disarm_for_shell:
    push es
    xor ax, ax
    mov es, ax
    mov al, [es:0x04E4]
    mov [cs:.prev_child_flag], al
    mov byte [es:0x04E4], 0
    mov byte [es:0x04E5], 0
    pop es
    jmp .do_call

.arm_ctrlc:
    mov byte [cs:.is_child_prog], 1
    mov [cs:.saved_ss], ss
    mov [cs:.saved_sp], sp
    cli
    xor ax, ax
    mov es, ax
    cmp word [es:0x04E2], 0
    jne .have_orig_bios_int09
    mov ax, [es:0x0024]
    mov [es:0x04E0], ax
    mov ax, [es:0x0026]
    mov [es:0x04E2], ax
.have_orig_bios_int09:
    mov ax, [es:0x0024]
    mov [cs:.prev_int09_off], ax
    mov ax, [es:0x0026]
    mov [cs:.prev_int09_seg], ax
    mov al, [es:0x04E4]
    mov [cs:.prev_child_flag], al
    mov ax, [es:0x04F0]
    mov [cs:.saved_color], ax
    mov byte [es:0x04E4], 1
    mov byte [es:0x04E5], 0
    mov word [es:0x0024], .ctrlc_int09
    mov word [es:0x0026], cs
    sti

.do_call:
    cmp byte [cs:.use_v5_exec], 1
    jne .do_legacy_far_call
    mov ax, 33                     ; SYS_PROC_EXEC (MCB + PATH + TLX1 + isolated SS:SP)
    mov bx, [cs:.exec_name_ptr]
    xor cx, cx
    xor dx, dx
    int 0x80
    mov [cs:.v5_rc], ax
    jmp .post_call_cleanup

.do_legacy_far_call:
    mov ax, [.target_seg]
    mov ds, ax
    mov es, ax
    call far [cs:.f_ptr]
    mov word [cs:.v5_rc], 0

.post_call_cleanup:
    mov ax, cs
    cmp ax, 0x2000
    jb .check_v5_rc
    cli
    xor ax, ax
    mov es, ax
    cmp byte [cs:.is_child_prog], 1
    jne .restore_shell_flag
    mov ax, [cs:.prev_int09_off]
    mov [es:0x0024], ax
    mov ax, [cs:.prev_int09_seg]
    mov [es:0x0026], ax
.restore_shell_flag:
    mov al, [cs:.prev_child_flag]
    mov [es:0x04E4], al
    mov byte [es:0x04E5], 0
    sti

.check_v5_rc:
    cmp byte [cs:.use_v5_exec], 1
    jne .after_run
    mov ax, [cs:.v5_rc]
    cmp ax, 0xFFFD
    jae .err_exit
    jmp .after_run

.ctrlc_int09:
    push ax
    push bx
    push es
    xor ax, ax
    mov es, ax
    pushf
    call far [es:0x04E0]
    cli
    cmp byte [es:0x04E4], 1
    jne .int09_pass
    cmp byte [es:0x04E5], 1
    je .int09_abort
    mov bx, [es:0x041A]
    cmp bx, [es:0x041C]
    je .int09_pass
.int09_scan:
    mov ax, [es:bx + 0x0400]
    cmp al, 0x03
    je .int09_abort
    cmp ah, 0x2E
    jne .int09_next
    test byte [es:0x0417], 0x04
    jnz .int09_abort
.int09_next:
    add bx, 2
    cmp bx, 0x003E
    jb .int09_nowrap
    mov bx, 0x001E
.int09_nowrap:
    cmp bx, [es:0x041C]
    jne .int09_scan
.int09_pass:
    pop es
    pop bx
    pop ax
    iret

.int09_abort:
    mov byte [es:0x04E5], 0
    and byte [es:0x0417], 0xFB
    mov ax, [es:0x041C]
    mov [es:0x041A], ax
    mov ax, [cs:.prev_int09_off]
    mov [es:0x0024], ax
    mov ax, [cs:.prev_int09_seg]
    mov [es:0x0026], ax
    mov al, [cs:.prev_child_flag]
    mov [es:0x04E4], al
    mov ss, [cs:.saved_ss]
    mov sp, [cs:.saved_sp]
    sti
    push cs
    pop ds
    push cs
    pop es
    cmp byte [cs:.use_v5_exec], 1
    jne .after_v5_abort_reclaim
    mov ax, 48                     ; SYS_PROC_ABORT_CLEANUP
    mov bx, [cs:.saved_parent_pid]
    xor cx, cx
    xor dx, dx
    int 0x80
.after_v5_abort_reclaim:
    push es
    xor ax, ax
    mov es, ax
    mov al, [es:0x0449]
    mov bx, [cs:.saved_color]
    or bl, bl
    jnz .color_ok
    mov bx, 0x010F
.color_ok:
    mov [es:0x04F0], bx
    pop es
    cmp al, 0x03
    je .skip_video_reset
    mov ax, 0x0003
    int 0x10
    call load_cp866_font
.skip_video_reset:
    call print_newline
    mov al, '^'
    call print_char
    mov al, 'C'
    call print_char
    call print_newline

.after_run:
    pop es
    pop ds
    push cs
    pop ds
    push cs
    pop es
    popa
    xor ax, ax
    ret
.err_exit:
    pop es
    pop ds
    push cs
    pop ds
    push cs
    pop es
    popa
    mov ax, 1
    ret

.target_seg: dw 0
.f_ptr:   dw 0x0000, 0x0000
.exec_name_ptr: dw 0
.saved_parent_pid: dw 0
.v5_rc: dw 0
.use_v5_exec: db 0
.saved_ss: dw 0
.saved_sp: dw 0
.prev_int09_off: dw 0
.prev_int09_seg: dw 0
.prev_child_flag: db 0
.is_child_prog: db 0
.saved_color: dw 0x010F
