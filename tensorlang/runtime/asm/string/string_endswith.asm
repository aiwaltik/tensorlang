; =============================================================================
; string_endswith - Check if string ends with a given suffix
; Input:
;   SI = pointer to main null-terminated string
;   DI = pointer to suffix null-terminated string
; Output:
;   AX = 1 if string ends with suffix, 0 otherwise
; =============================================================================
string_endswith:
    push bx
    push cx
    push dx
    push si
    push di

    call len_string
    mov dx, cx          ; dx = len(main)

    push si
    mov si, di
    call len_string     ; cx = len(suffix)
    pop si

    cmp cx, 0
    je .found

    cmp dx, cx
    jb .not_found

    sub dx, cx
    add si, dx

.loop:
    mov al, [di]
    cmp al, 0
    je .found
    mov bl, [si]
    cmp al, bl
    jne .not_found
    inc si
    inc di
    jmp .loop

.found:
    mov ax, 1
    jmp .done

.not_found:
    xor ax, ax

.done:
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret
