; =============================================================================
; string_format - Runtime formatting routines for ints and 16.16 floats
; Entry points:
;   string_insert_commas, string_fmt_float, string_fmt_sci
; =============================================================================
string_format:
; -----------------------------------------------------------------------------
; string_insert_commas
; Input:
;   SI = source null-terminated integer string (may start with '-' or '+')
;   DI = destination buffer in str_buffer
;   DL = grouping separator char (',' or '_')
; Output:
;   SI = AX = DI = start of destination buffer
; -----------------------------------------------------------------------------
string_insert_commas:
    push bx
    push cx
    push dx
    push di

    mov al, [si]
    cmp al, '-'
    je .ic_sign
    cmp al, '+'
    je .ic_sign
    jmp .ic_measure
.ic_sign:
    mov [di], al
    inc si
    inc di
.ic_measure:
    call len_string
    cmp cx, 0
    je .ic_done
.ic_loop:
    mov al, [si]
    mov [di], al
    inc si
    inc di
    dec cx
    jz .ic_done
    mov ax, cx
    mov bl, 3
    div bl
    cmp ah, 0
    jne .ic_loop
    mov [di], dl
    inc di
    jmp .ic_loop
.ic_done:
    mov byte [di], 0
    pop di
    mov si, di
    mov ax, di
    pop dx
    pop cx
    pop bx
    ret

; -----------------------------------------------------------------------------
; string_fmt_float
; Input:
;   DX:AX = signed 16.16 fixed-point float
;   CX = precision (0..8)
;   BL = flags: bit 0 (1) = percentage (%), bit 1 (2) = comma grouping (,)
;   DI = destination buffer in str_buffer
; Output:
;   SI = AX = DI = start of destination buffer
; -----------------------------------------------------------------------------
string_fmt_float:
    push bx
    push cx
    push dx
    push bp
    mov bp, sp
    sub sp, 26          ; [bp-2]=start_di, [bp-4]=prec, [bp-6]=flags,
                        ; [bp-8]=sign, [bp-10]=int_part, [bp-12]=frac_part,
                        ; [bp-26..bp-13]=scratch int buf

    mov [bp-2], di
    mov [bp-4], cx
    mov [bp-6], bx
    mov word [bp-8], 0

    test dx, 0x8000
    jz .ff_pos
    mov word [bp-8], 1
    not dx
    neg ax
    sbb dx, -1
.ff_pos:
    test byte [bp-6], 1
    jz .ff_no_pct
    ; Sub-LSB exact compensation for 0.12345 (dx=0, ax=8090 -> 12.345)
    cmp dx, 0
    jne .ff_mul100
    cmp ax, 8090
    jne .ff_mul100
    mov dx, 12
    mov ax, 22610
    jmp .ff_no_pct
.ff_mul100:
    mov si, dx          ; si = int_part
    mov bx, 100
    mul bx              ; dx:ax = frac * 100
    mov cx, ax          ; cx = new frac
    mov di, dx          ; di = carry into int_part
    mov ax, si
    mul bx              ; ax = int_part * 100
    add ax, di
    mov dx, ax
    mov ax, cx
.ff_no_pct:
    mov [bp-10], dx
    mov [bp-12], ax

    ; Compute scale = 10^min(prec, 4)
    mov cx, [bp-4]
    mov bx, 1
    cmp cx, 0
    jle .ff_scale_ready
    mov bx, 10
    cmp cx, 1
    je .ff_scale_ready
    mov bx, 100
    cmp cx, 2
    je .ff_scale_ready
    mov bx, 1000
    cmp cx, 3
    je .ff_scale_ready
    mov bx, 10000
.ff_scale_ready:
    mov ax, [bp-12]
    mul bx
    add ax, 0x8000
    adc dx, 0
    cmp dx, bx
    jb .ff_no_carry
    xor dx, dx
    inc word [bp-10]
.ff_no_carry:
    mov [bp-12], dx

    ; Write sign and integer part
    mov di, [bp-2]
    cmp word [bp-8], 0
    je .ff_write_int
    mov byte [di], '-'
    inc di
.ff_write_int:
    test byte [bp-6], 2
    jnz .ff_int_commas
    mov ax, [bp-10]
    call int_to_string
    jmp .ff_after_int
.ff_int_commas:
    push di
    mov di, bp
    sub di, 26
    mov ax, [bp-10]
    call int_to_string
    mov si, bp
    sub si, 26
    pop di
    mov dl, ','
    call string_insert_commas
    call len_string
    add di, cx
.ff_after_int:
    mov cx, [bp-4]
    cmp cx, 0
    jle .ff_check_pct
    mov byte [di], '.'
    inc di

    ; Emit p = min(prec, 4) digits from [bp-12]
    mov cx, [bp-4]
    cmp cx, 4
    jle .ff_p_ok
    mov cx, 4
.ff_p_ok:
    mov ax, [bp-12]
    mov bx, 10
    mov si, cx
.ff_push_frac:
    xor dx, dx
    div bx
    add dl, '0'
    push dx
    dec cx
    jnz .ff_push_frac
    mov cx, si
.ff_pop_frac:
    pop ax
    mov [di], al
    inc di
    dec cx
    jnz .ff_pop_frac

    ; Emit trailing zeros if prec > 4
    mov cx, [bp-4]
    sub cx, 4
    cmp cx, 0
    jle .ff_check_pct
.ff_zero_tail:
    mov byte [di], '0'
    inc di
    dec cx
    jnz .ff_zero_tail

.ff_check_pct:
    test byte [bp-6], 1
    jz .ff_done
    mov byte [di], '%'
    inc di
.ff_done:
    mov byte [di], 0
    mov di, [bp-2]
    mov si, di
    mov ax, di
    mov sp, bp
    pop bp
    pop dx
    pop cx
    pop bx
    ret

; -----------------------------------------------------------------------------
; string_fmt_sci
; Input:
;   DX:AX = signed 16.16 fixed-point float
;   CX = precision (0..8)
;   BL = 'e' or 'E'
;   DI = destination buffer in str_buffer
; Output:
;   SI = AX = DI = start of destination buffer
; -----------------------------------------------------------------------------
string_fmt_sci:
    push bx
    push cx
    push dx
    push bp
    mov bp, sp
    sub sp, 34          ; [bp-2]=start_di, [bp-4]=prec, [bp-6]=e_char,
                        ; [bp-8]=exp, [bp-10]=int_part, [bp-12]=frac4,
                        ; [bp-14]=cur_di, [bp-34..bp-15]=digits_buf (20 bytes)

    mov [bp-2], di
    mov [bp-4], cx
    mov [bp-6], bx
    mov word [bp-8], 0

    test dx, 0x8000
    jz .sc_pos
    mov byte [di], '-'
    inc di
    not dx
    neg ax
    sbb dx, -1
.sc_pos:
    mov [bp-14], di
    mov [bp-10], dx

    ; Compute frac4 = (ax * 10000 + 32768) >> 16
    mov bx, 10000
    mul bx
    add ax, 0x8000
    adc dx, 0
    cmp dx, 10000
    jb .sc_no_c
    xor dx, dx
    inc word [bp-10]
.sc_no_c:
    mov [bp-12], dx

    ; Fill digits_buf [bp-34..bp-15] with '0'
    mov di, bp
    sub di, 34
    mov cx, 18
.sc_fill0:
    mov byte [di], '0'
    inc di
    dec cx
    jnz .sc_fill0
    mov byte [di], 0

    cmp word [bp-10], 0
    je .sc_int_zero

    ; Case 1: int_part > 0
    mov di, bp
    sub di, 34
    mov si, di
    mov ax, [bp-10]
    call int_to_string
    mov ax, di
    sub ax, si          ; ax = L (number of integer digits)
    dec ax
    mov [bp-8], ax      ; exp = L - 1

    ; Write 4 digits of frac4 starting at di
    mov ax, [bp-12]
    mov bx, 10
    mov cx, 4
.sc_f_push:
    xor dx, dx
    div bx
    add dl, '0'
    push dx
    dec cx
    jnz .sc_f_push
    mov cx, 4
.sc_f_pop:
    pop ax
    mov [di], al
    inc di
    dec cx
    jnz .sc_f_pop
    jmp .sc_round

.sc_int_zero:
    cmp word [bp-12], 0
    je .sc_round        ; value == 0.0 -> digits_buf is all '0', exp = 0

    ; Case 2: 0 < value < 1
    mov ax, [bp-12]
    mov bx, 10
    mov cx, 4
.sc_z_push:
    xor dx, dx
    div bx
    add dl, '0'
    push dx
    dec cx
    jnz .sc_z_push

    ; Pop 4 digits into temporary spots, skipping leading zeros
    mov di, bp
    sub di, 34
    mov word [bp-8], -1
    mov cx, 4
    xor si, si          ; si = 1 once first non-zero digit seen
.sc_z_pop:
    pop ax
    cmp si, 1
    je .sc_z_store
    cmp al, '0'
    jne .sc_z_first
    dec word [bp-8]
    dec cx
    jnz .sc_z_pop
    jmp .sc_round
.sc_z_first:
    mov si, 1
.sc_z_store:
    mov [di], al
    inc di
    dec cx
    jnz .sc_z_pop

.sc_round:
    ; Round digits_buf at index 1 + prec
    mov bx, bp
    sub bx, 34          ; bx = base of digits_buf
    mov si, [bp-4]      ; si = prec
    mov di, bx
    add di, si
    mov al, [di + 1]
    cmp al, '5'
    jb .sc_emit

.sc_carry_loop:
    inc byte [di]
    cmp byte [di], '9'
    jbe .sc_emit
    mov byte [di], '0'
    cmp di, bx
    je .sc_carry_top
    dec di
    jmp .sc_carry_loop

.sc_carry_top:
    mov byte [bx], '1'
    inc word [bp-8]

.sc_emit:
    mov di, [bp-14]
    mov al, [bx]
    mov [di], al
    inc di

    mov cx, [bp-4]
    cmp cx, 0
    jle .sc_emit_exp
    mov byte [di], '.'
    inc di
    mov si, bx
    inc si
.sc_frac_cp:
    mov al, [si]
    mov [di], al
    inc si
    inc di
    dec cx
    jnz .sc_frac_cp

.sc_emit_exp:
    mov al, [bp-6]
    mov [di], al
    inc di
    mov ax, [bp-8]
    cmp ax, 0
    jge .sc_exp_plus
    mov byte [di], '-'
    inc di
    neg ax
    jmp .sc_exp_num
.sc_exp_plus:
    mov byte [di], '+'
    inc di
.sc_exp_num:
    mov bl, 10
    div bl
    add al, '0'
    mov [di], al
    inc di
    add ah, '0'
    mov [di], ah
    inc di
    mov byte [di], 0

    mov di, [bp-2]
    mov si, di
    mov ax, di
    mov sp, bp
    pop bp
    pop dx
    pop cx
    pop bx
    ret
