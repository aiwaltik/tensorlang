; =============================================================================
; string_case - In-place case transformations on DI buffer (ASCII + CP866)
; Entry points:
;   string_capitalize, string_title, string_swapcase
; Input:
;   DI = pointer to null-terminated string buffer (modified in-place)
; =============================================================================
string_case:
string_capitalize:
    pusha
    mov al, [di]
    cmp al, 0
    je .cap_done
    call _case_to_upper
    mov [di], al
    inc di
.cap_loop:
    mov al, [di]
    cmp al, 0
    je .cap_done
    call _case_to_lower
    mov [di], al
    inc di
    jmp .cap_loop
.cap_done:
    popa
    ret

string_title:
    pusha
    xor bl, bl          ; bl = 0 (prev not cased), 1 (prev cased)
.title_loop:
    mov al, [di]
    cmp al, 0
    je .title_done
    call _case_check_cased
    cmp ah, 0
    je .title_not_cased
    cmp bl, 0
    jne .title_lower
    call _case_to_upper
    mov [di], al
    mov bl, 1
    inc di
    jmp .title_loop
.title_lower:
    call _case_to_lower
    mov [di], al
    mov bl, 1
    inc di
    jmp .title_loop
.title_not_cased:
    xor bl, bl
    inc di
    jmp .title_loop
.title_done:
    popa
    ret

string_swapcase:
    pusha
.swap_loop:
    mov al, [di]
    cmp al, 0
    je .swap_done
    call _case_check_cased
    cmp ah, 1
    je .swap_to_lo
    cmp ah, 2
    je .swap_to_up
    inc di
    jmp .swap_loop
.swap_to_lo:
    call _case_to_lower
    mov [di], al
    inc di
    jmp .swap_loop
.swap_to_up:
    call _case_to_upper
    mov [di], al
    inc di
    jmp .swap_loop
.swap_done:
    popa
    ret

; Internal helper: AH = 1 if AL is upper, 2 if lower, 0 otherwise
_case_check_cased:
    xor ah, ah
    cmp al, 'A'
    jb .cc_done
    cmp al, 'Z'
    jbe .cc_up
    cmp al, 'a'
    jb .cc_done
    cmp al, 'z'
    jbe .cc_lo
    cmp al, 0x80
    jb .cc_done
    cmp al, 0x9F
    jbe .cc_up
    cmp al, 0xA0
    jb .cc_done
    cmp al, 0xAF
    jbe .cc_lo
    cmp al, 0xE0
    jb .cc_done
    cmp al, 0xEF
    jbe .cc_lo
    cmp al, 0xF0
    je .cc_up
    cmp al, 0xF1
    je .cc_lo
.cc_done:
    ret
.cc_up:
    mov ah, 1
    ret
.cc_lo:
    mov ah, 2
    ret

; Internal helper: convert AL to uppercase (ASCII + CP866)
_case_to_upper:
    cmp al, 'a'
    jb .cu_done
    cmp al, 'z'
    jbe .cu_sub20
    cmp al, 0xA0
    jb .cu_done
    cmp al, 0xAF
    jbe .cu_sub20
    cmp al, 0xE0
    jb .cu_done
    cmp al, 0xEF
    jbe .cu_sub50
    cmp al, 0xF1
    je .cu_yo
    ret
.cu_sub20:
    sub al, 0x20
    ret
.cu_sub50:
    sub al, 0x50
    ret
.cu_yo:
    mov al, 0xF0
.cu_done:
    ret

; Internal helper: convert AL to lowercase (ASCII + CP866)
_case_to_lower:
    cmp al, 'A'
    jb .cl_done
    cmp al, 'Z'
    jbe .cl_add20
    cmp al, 0x80
    jb .cl_done
    cmp al, 0x8F
    jbe .cl_add20
    cmp al, 0x9F
    jbe .cl_add50
    cmp al, 0xF0
    je .cl_yo
    ret
.cl_add20:
    add al, 0x20
    ret
.cl_add50:
    add al, 0x50
    ret
.cl_yo:
    mov al, 0xF1
.cl_done:
    ret
