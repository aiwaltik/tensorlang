; =============================================================================
; string_replace - Replace occurrences of old_sub with new_sub
; Input:
;   SI = source string pointer
;   BX = old_sub string pointer
;   DX = new_sub string pointer
;   CX = max_count (-1 for all)
;   DI = destination buffer pointer in str_buffer
; Output:
;   SI = AX = DI = start of destination buffer
; =============================================================================
string_replace:
    push bx
    push cx
    push dx
    push bp
    push di             ; save start_di on stack

    ; Compute bp = len(old_sub)
    push si
    push cx
    mov si, bx
    call len_string
    mov bp, cx
    pop cx
    pop si

    cmp bp, 0
    je .empty_old

.main_loop:
    cmp cx, 0
    je .copy_rest

    ; Check if SI starts with BX (length BP)
    push si
    push bx
    push cx
    mov cx, bp
.cmp_loop:
    mov al, [si]
    cmp al, [bx]
    jne .no_match
    inc si
    inc bx
    dec cx
    jnz .cmp_loop

    ; Matched!
    pop cx
    pop bx
    pop si
    add si, bp          ; advance SI past old_sub

    ; Copy new_sub (DX) to DI
    push si
    mov si, dx
.copy_new:
    mov al, [si]
    cmp al, 0
    je .copy_new_done
    mov [di], al
    inc si
    inc di
    jmp .copy_new
.copy_new_done:
    pop si

    cmp cx, 0
    jl .main_loop
    dec cx
    jmp .main_loop

.no_match:
    pop cx
    pop bx
    pop si
    mov al, [si]
    cmp al, 0
    je .finish
    mov [di], al
    inc si
    inc di
    jmp .main_loop

.empty_old:
    ; When old_sub == "", insert new_sub before each character and at the end
.empty_loop:
    cmp cx, 0
    je .copy_rest
    push si
    mov si, dx
.empty_cp_new:
    mov al, [si]
    cmp al, 0
    je .empty_cp_done
    mov [di], al
    inc si
    inc di
    jmp .empty_cp_new
.empty_cp_done:
    pop si
    cmp cx, 0
    jl .empty_check_char
    dec cx
.empty_check_char:
    mov al, [si]
    cmp al, 0
    je .finish
    mov [di], al
    inc si
    inc di
    jmp .empty_loop

.copy_rest:
    mov al, [si]
    cmp al, 0
    je .finish
    mov [di], al
    inc si
    inc di
    jmp .copy_rest

.finish:
    mov byte [di], 0
    pop di
    mov ax, di
    mov si, di
    pop bp
    pop dx
    pop cx
    pop bx
    ret
