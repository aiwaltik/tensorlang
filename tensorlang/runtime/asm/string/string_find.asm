; =============================================================================
; string_find - Substring search and counting routines
; Entry points:
;   string_find, string_rfind, string_count
; Input:
;   SI = haystack null-terminated string
;   DI = needle null-terminated string
;   BX = start offset (signed 16-bit)
;   CX = end offset (signed 16-bit, e.g. 0x7FFF if omitted)
; Output:
;   AX = index (or -1 if not found) for find/rfind; match count for count
; =============================================================================
string_find:
    push bx
    push cx
    push dx
    push bp
    push si
    push di

    call _find_norm_bounds
    cmp bx, cx
    jg .f_not_found

    mov ax, cx
    sub ax, bx          ; ax = avail = end - start
    cmp bp, ax
    ja .f_not_found

    cmp bp, 0
    je .f_empty

    mov dx, cx
    sub dx, bp          ; dx = max start index (end - len(needle))

.f_outer:
    cmp bx, dx
    jg .f_not_found

    push si
    push di
    push cx
    add si, bx
    mov cx, bp
.f_inner:
    mov al, [si]
    cmp al, [di]
    jne .f_mismatch
    inc si
    inc di
    dec cx
    jnz .f_inner

    pop cx
    pop di
    pop si
    mov ax, bx
    jmp .f_done

.f_mismatch:
    pop cx
    pop di
    pop si
    inc bx
    jmp .f_outer

.f_empty:
    mov ax, bx
    jmp .f_done

.f_not_found:
    mov ax, -1

.f_done:
    pop di
    pop si
    pop bp
    pop dx
    pop cx
    pop bx
    ret

string_rfind:
    push bx
    push cx
    push dx
    push bp
    push si
    push di

    call _find_norm_bounds
    cmp bx, cx
    jg .rf_not_found

    mov ax, cx
    sub ax, bx
    cmp bp, ax
    ja .rf_not_found

    cmp bp, 0
    je .rf_empty

    mov dx, cx
    sub dx, bp          ; start from end - len(needle) downwards to bx

.rf_outer:
    cmp dx, bx
    jl .rf_not_found

    push si
    push di
    push cx
    add si, dx
    mov cx, bp
.rf_inner:
    mov al, [si]
    cmp al, [di]
    jne .rf_mismatch
    inc si
    inc di
    dec cx
    jnz .rf_inner

    pop cx
    pop di
    pop si
    mov ax, dx
    jmp .rf_done

.rf_mismatch:
    pop cx
    pop di
    pop si
    dec dx
    jmp .rf_outer

.rf_empty:
    mov ax, cx
    jmp .rf_done

.rf_not_found:
    mov ax, -1

.rf_done:
    pop di
    pop si
    pop bp
    pop dx
    pop cx
    pop bx
    ret

string_count:
    push bx
    push cx
    push dx
    push bp
    push si
    push di

    call _find_norm_bounds
    xor ax, ax          ; ax = count = 0
    cmp bx, cx
    jg .cnt_done

    mov dx, cx
    sub dx, bx
    cmp bp, dx
    ja .cnt_done

    cmp bp, 0
    je .cnt_empty

    mov dx, cx
    sub dx, bp          ; dx = max start index

.cnt_outer:
    cmp bx, dx
    jg .cnt_done

    push ax
    push si
    push di
    push cx
    add si, bx
    mov cx, bp
.cnt_inner:
    mov al, [si]
    cmp al, [di]
    jne .cnt_mismatch
    inc si
    inc di
    dec cx
    jnz .cnt_inner

    pop cx
    pop di
    pop si
    pop ax
    inc ax
    add bx, bp
    jmp .cnt_outer

.cnt_mismatch:
    pop cx
    pop di
    pop si
    pop ax
    inc bx
    jmp .cnt_outer

.cnt_empty:
    mov ax, cx
    sub ax, bx
    inc ax

.cnt_done:
    pop di
    pop si
    pop bp
    pop dx
    pop cx
    pop bx
    ret

; Internal helper:
;   DX = len(SI), BP = len(DI)
;   Normalizes negative BX/CX relative to DX and clamps CX <= DX
_find_norm_bounds:
    push cx
    call len_string
    mov dx, cx          ; dx = len(haystack)
    pop cx

    cmp bx, 0
    jge .nb_bx_pos
    add bx, dx
    cmp bx, 0
    jge .nb_bx_pos
    xor bx, bx
.nb_bx_pos:

    cmp cx, 0
    jge .nb_cx_pos
    add cx, dx
    cmp cx, 0
    jge .nb_cx_pos
    xor cx, cx
.nb_cx_pos:
    cmp cx, dx
    jle .nb_cx_ok
    mov cx, dx
.nb_cx_ok:

    push si
    push cx
    mov si, di
    call len_string
    mov bp, cx          ; bp = len(needle)
    pop cx
    pop si
    ret
