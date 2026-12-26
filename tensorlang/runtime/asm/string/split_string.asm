; =============================================================================
; split_string / split_string_ex - Split string into array of 64-byte strings
;
; split_string (legacy entry point):
;   SI = input string, DL = single-char delimiter
;   Output: split_result filled, SI = split_result
;
; split_string_ex (extended entry point):
;   SI = input string
;   BX = separator string pointer (0 for whitespace split)
;   CX = maxsplit (-1 for unlimited)
;   DI = destination array buffer (e.g. split_result; [DI]=count, DI+2=slots)
;   Output: DI buffer filled, SI = AX = DI
; =============================================================================
split_string:
    push bx
    push cx
    push dx
    push di
    xor dh, dh
    push dx             ; 2-byte null-terminated [dl, 0] on stack
    mov bx, sp
    mov cx, -1
    mov di, split_result
    call split_string_ex
    add sp, 2
    pop di
    pop dx
    pop cx
    pop bx
    mov si, split_result
    mov ax, split_result
    ret

split_string_ex:
    push bx
    push cx
    push dx
    push bp
    mov bp, sp
    sub sp, 6           ; [bp-2]=base_di, [bp-4]=slot_base, [bp-6]=sep_len

    mov [bp-2], di
    mov word [di], 0    ; count = 0
    cmp bx, 0
    je .ws_mode

    ; --- Explicit separator mode (BX != 0) ---
    push si
    push cx
    mov si, bx
    call len_string
    mov [bp-6], cx      ; [bp-6] = len(sep)
    pop cx
    pop si
    cmp word [bp-6], 0
    je .done

    ; Start first token slot
    mov di, [bp-2]
    mov word [di], 1
    add di, 2
    mov [bp-4], di

.sep_loop:
    cmp cx, 0
    je .sep_copy_rest

    ; Check if SI starts with BX (length [bp-6])
    push si
    push bx
    push cx
    mov cx, [bp-6]
.sep_cmp:
    mov al, [si]
    cmp al, [bx]
    jne .sep_no_match
    inc si
    inc bx
    dec cx
    jnz .sep_cmp

    ; Matched separator!
    pop cx
    pop bx
    pop si
    mov byte [di], 0    ; terminate current token
    add si, [bp-6]      ; advance SI past separator
    cmp cx, 0
    jl .sep_next_slot
    dec cx
.sep_next_slot:
    mov dx, [bp-2]
    push bx
    mov bx, dx
    cmp word [bx], 16
    pop bx
    jge .done
    push bx
    mov bx, dx
    inc word [bx]
    pop bx
    mov di, [bp-4]
    add di, 64
    mov [bp-4], di
    jmp .sep_loop

.sep_no_match:
    pop cx
    pop bx
    pop si
    mov al, [si]
    cmp al, 0
    je .sep_finish_slot
    mov [di], al
    inc si
    inc di
    jmp .sep_loop

.sep_copy_rest:
    mov al, [si]
    cmp al, 0
    je .sep_finish_slot
    mov [di], al
    inc si
    inc di
    jmp .sep_copy_rest

.sep_finish_slot:
    mov byte [di], 0
    jmp .done

    ; --- Whitespace mode (BX == 0) ---
.ws_mode:
    mov di, [bp-2]
    add di, 2
    mov [bp-4], di

.ws_skip_lead:
    mov al, [si]
    cmp al, 0
    je .done
    call _split_is_ws
    cmp ah, 1
    jne .ws_start_token
    inc si
    jmp .ws_skip_lead

.ws_start_token:
    mov dx, [bp-2]
    push bx
    mov bx, dx
    cmp word [bx], 16
    pop bx
    jge .done
    push bx
    mov bx, dx
    inc word [bx]
    pop bx
    mov di, [bp-4]

    cmp cx, 0
    je .ws_copy_rest

.ws_token_loop:
    mov al, [si]
    cmp al, 0
    je .ws_token_done
    call _split_is_ws
    cmp ah, 1
    je .ws_token_end
    mov [di], al
    inc si
    inc di
    jmp .ws_token_loop

.ws_token_end:
    mov byte [di], 0
.ws_skip_mid:
    mov al, [si]
    cmp al, 0
    je .done
    call _split_is_ws
    cmp ah, 1
    jne .ws_next_tok
    inc si
    jmp .ws_skip_mid

.ws_next_tok:
    cmp cx, 0
    jl .ws_adv_slot
    dec cx
.ws_adv_slot:
    mov di, [bp-4]
    add di, 64
    mov [bp-4], di
    jmp .ws_start_token

.ws_copy_rest:
    mov al, [si]
    cmp al, 0
    je .ws_token_done
    mov [di], al
    inc si
    inc di
    jmp .ws_copy_rest

.ws_token_done:
    mov byte [di], 0

.done:
    mov di, [bp-2]
    mov si, di
    mov ax, di
    mov sp, bp
    pop bp
    pop dx
    pop cx
    pop bx
    ret

_split_is_ws:
    xor ah, ah
    cmp al, ' '
    je .ws_yes
    cmp al, 9
    jb .ws_no
    cmp al, 13
    jbe .ws_yes
    ret
.ws_yes:
    mov ah, 1
.ws_no:
    ret
