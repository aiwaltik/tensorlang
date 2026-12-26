; =============================================================================
; string_lstrip - Strip leading characters from SI into DI
; Input:
;   SI = source string pointer
;   DI = destination buffer pointer
;   BX = 0 for default whitespace (' ', \t, \r, \n), or pointer to strip chars
; =============================================================================
string_lstrip:
    pusha
.skip_leading:
    mov al, [si]
    cmp al, 0
    je .copy_loop
    call _lstrip_match_char
    cmp ah, 1
    jne .copy_loop
    inc si
    jmp .skip_leading

.copy_loop:
    mov al, [si]
    mov [di], al
    cmp al, 0
    je .done
    inc si
    inc di
    jmp .copy_loop

.done:
    popa
    ret

_lstrip_match_char:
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
