; =============================================================================
; string_trim - Strip leading and trailing characters from SI into DI
; Input:
;   SI = source string pointer
;   DI = destination buffer pointer
;   BX = 0 for default whitespace (' ', \t, \r, \n), or pointer to strip chars
; =============================================================================
string_trim:
    pusha
.skip_leading:
    mov al, [si]
    cmp al, 0
    je .copy_init
    call _trim_match_char
    cmp ah, 1
    jne .copy_init
    inc si
    jmp .skip_leading

.copy_init:
    mov dx, di          ; save start of destination buffer

.copy_loop:
    mov al, [si]
    mov [di], al
    cmp al, 0
    je .strip_back
    inc si
    inc di
    jmp .copy_loop

.strip_back:
    cmp di, dx
    jbe .done
    mov al, [di - 1]
    call _trim_match_char
    cmp ah, 1
    jne .done
    dec di
    jmp .strip_back

.done:
    mov byte [di], 0
    popa
    ret

_trim_match_char:
    xor ah, ah
    cmp bx, 0
    jne .custom_chars
    cmp al, ' '
    je .matched
    cmp al, 9
    jb .not_matched
    cmp al, 13
    jbe .matched
    ret
.custom_chars:
    push bp
    mov bp, bx
.custom_loop:
    mov cl, [bp]
    cmp cl, 0
    je .custom_done
    cmp al, cl
    je .custom_matched
    inc bp
    jmp .custom_loop
.custom_matched:
    mov ah, 1
.custom_done:
    pop bp
    ret
.matched:
    mov ah, 1
.not_matched:
    ret
