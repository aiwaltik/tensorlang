; =============================================================================
; string_pad - String padding and alignment routines
; Entry points:
;   string_ljust, string_rjust, string_center, string_zfill
; Input:
;   SI = source string pointer
;   DI = destination buffer pointer in str_buffer
;   CX = target width (signed 16-bit)
;   DL = fill byte (' ' default, '0' for zfill)
; Output:
;   DI preserved (and SI = AX = DI)
; =============================================================================
string_pad:
string_ljust:
    push bx
    push cx
    push dx
    push di

    mov bx, cx          ; bx = target width
    call len_string     ; cx = len(si)
    xchg bx, cx         ; cx = width, bx = len
    sub cx, bx          ; cx = pad = width - len

.lj_copy:
    mov al, [si]
    cmp al, 0
    je .lj_pad
    mov [di], al
    inc si
    inc di
    jmp .lj_copy

.lj_pad:
    cmp cx, 0
    jle .lj_done
.lj_pad_loop:
    mov [di], dl
    inc di
    dec cx
    jnz .lj_pad_loop

.lj_done:
    mov byte [di], 0
    pop di
    mov ax, di
    mov si, di
    pop dx
    pop cx
    pop bx
    ret

string_rjust:
    push bx
    push cx
    push dx
    push di

    mov bx, cx          ; bx = target width
    call len_string     ; cx = len(si)
    xchg bx, cx         ; cx = width, bx = len
    sub cx, bx          ; cx = pad = width - len

    cmp cx, 0
    jle .rj_copy
.rj_pad_loop:
    mov [di], dl
    inc di
    dec cx
    jnz .rj_pad_loop

.rj_copy:
    mov al, [si]
    cmp al, 0
    je .rj_done
    mov [di], al
    inc si
    inc di
    jmp .rj_copy

.rj_done:
    mov byte [di], 0
    pop di
    mov ax, di
    mov si, di
    pop dx
    pop cx
    pop bx
    ret

string_center:
    push bx
    push cx
    push dx
    push bp
    push di

    mov bp, cx          ; bp = target width
    mov bx, cx
    call len_string     ; cx = len(si)
    xchg bx, cx         ; cx = width, bx = len
    sub cx, bx          ; cx = pad = width - len
    cmp cx, 0
    jle .ct_just_copy

    ; Python odd padding rule: left_pad = pad // 2 + (pad & width & 1)
    mov ax, cx
    shr ax, 1           ; ax = pad // 2
    and bp, cx
    and bp, 1
    add ax, bp          ; ax = left_pad
    sub cx, ax          ; cx = right_pad

    cmp ax, 0
    jle .ct_copy_mid
.ct_left_loop:
    mov [di], dl
    inc di
    dec ax
    jnz .ct_left_loop

.ct_copy_mid:
    mov al, [si]
    cmp al, 0
    je .ct_right_pad
    mov [di], al
    inc si
    inc di
    jmp .ct_copy_mid

.ct_right_pad:
    cmp cx, 0
    jle .ct_done
.ct_right_loop:
    mov [di], dl
    inc di
    dec cx
    jnz .ct_right_loop
    jmp .ct_done

.ct_just_copy:
    mov al, [si]
    cmp al, 0
    je .ct_done
    mov [di], al
    inc si
    inc di
    jmp .ct_just_copy

.ct_done:
    mov byte [di], 0
    pop di
    mov ax, di
    mov si, di
    pop bp
    pop dx
    pop cx
    pop bx
    ret

string_zfill:
    push bx
    push cx
    push dx
    push di

    mov dl, '0'
    mov bx, cx          ; bx = target width
    call len_string     ; cx = len(si)
    xchg bx, cx         ; cx = width, bx = len
    sub cx, bx          ; cx = pad = width - len
    cmp cx, 0
    jle .zf_copy

    mov al, [si]
    cmp al, '+'
    je .zf_sign
    cmp al, '-'
    je .zf_sign
    jmp .zf_pad_loop

.zf_sign:
    mov [di], al
    inc di
    inc si

.zf_pad_loop:
    mov [di], dl
    inc di
    dec cx
    jnz .zf_pad_loop

.zf_copy:
    mov al, [si]
    cmp al, 0
    je .zf_done
    mov [di], al
    inc si
    inc di
    jmp .zf_copy

.zf_done:
    mov byte [di], 0
    pop di
    mov ax, di
    mov si, di
    pop dx
    pop cx
    pop bx
    ret
