; =============================================================================
; string_repeat - Repeat a null-terminated string CX times into DI buffer
; Input:
;   SI = pointer to source null-terminated string
;   CX = repeat count (signed 16-bit)
;   DI = pointer to destination buffer in str_buffer
; Output:
;   SI = AX = DI = start of destination buffer
; =============================================================================
string_repeat:
    push bx
    push cx
    push dx

    mov dx, di          ; save start_di in dx
    cmp cx, 0
    jle .done_loop
    cmp byte [si], 0
    je .done_loop

.outer_loop:
    mov bx, si
.inner_loop:
    mov al, [bx]
    cmp al, 0
    je .next_iter
    mov [di], al
    inc bx
    inc di
    jmp .inner_loop
.next_iter:
    dec cx
    jnz .outer_loop

.done_loop:
    mov byte [di], 0
    mov ax, dx
    mov si, dx
    mov di, dx

    pop dx
    pop cx
    pop bx
    ret
