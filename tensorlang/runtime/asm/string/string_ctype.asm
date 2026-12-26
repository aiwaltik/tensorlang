; =============================================================================
; string_ctype - Character classification routines (ASCII + CP866 Cyrillic)
; Entry points:
;   string_isalpha, string_isdigit, string_isalnum,
;   string_islower, string_isupper, string_isspace
; Input:
;   SI = pointer to null-terminated string
; Output:
;   AX = 1 if True, 0 if False
; =============================================================================
string_ctype:
string_isalpha:
    push bx
    push si
    cmp byte [si], 0
    je .alpha_false
.alpha_loop:
    mov al, [si]
    cmp al, 0
    je .alpha_true
    call _ctype_classify_al
    test ah, 3          ; upper (1) or lower (2)
    jz .alpha_false
    inc si
    jmp .alpha_loop
.alpha_true:
    mov ax, 1
    pop si
    pop bx
    ret
.alpha_false:
    xor ax, ax
    pop si
    pop bx
    ret

string_isdigit:
    push bx
    push si
    cmp byte [si], 0
    je .digit_false
.digit_loop:
    mov al, [si]
    cmp al, 0
    je .digit_true
    call _ctype_classify_al
    test ah, 4          ; digit (4)
    jz .digit_false
    inc si
    jmp .digit_loop
.digit_true:
    mov ax, 1
    pop si
    pop bx
    ret
.digit_false:
    xor ax, ax
    pop si
    pop bx
    ret

string_isalnum:
    push bx
    push si
    cmp byte [si], 0
    je .alnum_false
.alnum_loop:
    mov al, [si]
    cmp al, 0
    je .alnum_true
    call _ctype_classify_al
    test ah, 7          ; upper (1) | lower (2) | digit (4)
    jz .alnum_false
    inc si
    jmp .alnum_loop
.alnum_true:
    mov ax, 1
    pop si
    pop bx
    ret
.alnum_false:
    xor ax, ax
    pop si
    pop bx
    ret

string_isspace:
    push bx
    push si
    cmp byte [si], 0
    je .space_false
.space_loop:
    mov al, [si]
    cmp al, 0
    je .space_true
    call _ctype_classify_al
    test ah, 8          ; space (8)
    jz .space_false
    inc si
    jmp .space_loop
.space_true:
    mov ax, 1
    pop si
    pop bx
    ret
.space_false:
    xor ax, ax
    pop si
    pop bx
    ret

string_islower:
    push bx
    push si
    xor bl, bl          ; bl = 1 if at least one lowercase seen
.lower_loop:
    mov al, [si]
    cmp al, 0
    je .lower_done
    call _ctype_classify_al
    test ah, 1          ; uppercase forbidden
    jnz .lower_false
    test ah, 2          ; lowercase?
    jz .lower_next
    mov bl, 1
.lower_next:
    inc si
    jmp .lower_loop
.lower_done:
    mov al, bl
    xor ah, ah
    pop si
    pop bx
    ret
.lower_false:
    xor ax, ax
    pop si
    pop bx
    ret

string_isupper:
    push bx
    push si
    xor bl, bl          ; bl = 1 if at least one uppercase seen
.upper_loop:
    mov al, [si]
    cmp al, 0
    je .upper_done
    call _ctype_classify_al
    test ah, 2          ; lowercase forbidden
    jnz .upper_false
    test ah, 1          ; uppercase?
    jz .upper_next
    mov bl, 1
.upper_next:
    inc si
    jmp .upper_loop
.upper_done:
    mov al, bl
    xor ah, ah
    pop si
    pop bx
    ret
.upper_false:
    xor ax, ax
    pop si
    pop bx
    ret

; Internal helper: classify AL into AH bitmask
;   1 = uppercase, 2 = lowercase, 4 = digit, 8 = whitespace, 0 = other
_ctype_classify_al:
    xor ah, ah
    ; Check whitespace: ' ' (32) or 9..13
    cmp al, 32
    je .is_sp
    cmp al, 9
    jb .not_sp
    cmp al, 13
    jbe .is_sp
.not_sp:
    ; Check digit: '0'..'9'
    cmp al, '0'
    jb .not_dg
    cmp al, '9'
    jbe .is_dg
.not_dg:
    ; Check ASCII upper: 'A'..'Z'
    cmp al, 'A'
    jb .not_au
    cmp al, 'Z'
    jbe .is_up
.not_au:
    ; Check ASCII lower: 'a'..'z'
    cmp al, 'a'
    jb .not_al
    cmp al, 'z'
    jbe .is_lo
.not_al:
    ; Check CP866 upper: 0x80..0x9F ('А'..'Я'), 0xF0 ('Ё')
    cmp al, 0x80
    jb .done_cl
    cmp al, 0x9F
    jbe .is_up
    cmp al, 0xF0
    je .is_up
    ; Check CP866 lower: 0xA0..0xAF ('а'..'п'), 0xE0..0xEF ('р'..'я'), 0xF1 ('ё')
    cmp al, 0xA0
    jb .not_cl1
    cmp al, 0xAF
    jbe .is_lo
.not_cl1:
    cmp al, 0xE0
    jb .done_cl
    cmp al, 0xEF
    jbe .is_lo
    cmp al, 0xF1
    je .is_lo
    ret
.is_up:
    mov ah, 1
    ret
.is_lo:
    mov ah, 2
    ret
.is_dg:
    mov ah, 4
    ret
.is_sp:
    mov ah, 8
    ret
.done_cl:
    ret
