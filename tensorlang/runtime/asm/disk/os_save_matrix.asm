os_save_matrix:
    ; Вход: si = filename, di = text_buf, bx = line_len, cx = num_lines, dx = stride
    pusha
    mov [.sm_fname], si
    mov [.sm_text_buf], di
    mov [.sm_line_len], bx
    mov [.sm_num_lines], cx
    mov [.sm_stride], dx
    mov di, os_temp_save_matrix_buf
    xor bp, bp
.sm_line_loop:
    cmp bp, [.sm_num_lines]
    jae .sm_done
    ; длина строки bp
    mov bx, [.sm_line_len]
    mov si, bp
    shl si, 1
    add si, bx
    mov cx, [si]
    jcxz .sm_newline
    ; адрес начала строки bp
    mov ax, bp
    mul word [.sm_stride]
    shl ax, 1
    add ax, [.sm_text_buf]
    mov si, ax
.sm_char_loop:
    lodsw
    stosb
    loop .sm_char_loop
.sm_newline:
    inc bp
    cmp bp, [.sm_num_lines]
    jae .sm_done
    mov al, 13
    stosb
    mov al, 10
    stosb
    jmp .sm_line_loop
.sm_done:
    mov al, 13
    stosb
    mov al, 10
    stosb
    mov al, 0
    stosb
    mov si, [.sm_fname]
    mov di, os_temp_save_matrix_buf
    call os_write
    popa
    ret
.sm_fname dw 0
.sm_text_buf dw 0
.sm_line_len dw 0
.sm_num_lines dw 0
.sm_stride dw 0
os_temp_save_matrix_buf times 2048 db 0
