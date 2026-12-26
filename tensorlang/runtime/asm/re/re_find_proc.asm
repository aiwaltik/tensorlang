re_find_proc:
    ; Вход: si = строка, di = паттерн; Выход: ax = указатель на str_buffer
    push bx
    push si
    push di
.find_loop:
    call re_match_proc
    cmp ax, 1
    je .copy_res
    cmp byte [si], 0
    je .empty_res
    inc si
    jmp .find_loop
.copy_res:
    mov bx, 0
.copy_char:
    mov al, [bx+si]
    cmp al, 0
    je .end_copy
    cmp al, 32
    jbe .end_copy
    mov [str_buffer + bx], al
    inc bx
    jmp .copy_char
.end_copy:
    mov byte [str_buffer + bx], 0
    mov ax, str_buffer
    jmp .done
.empty_res:
    mov byte [str_buffer], 0
    mov ax, str_buffer
.done:
    pop di
    pop si
    pop bx
    ret
