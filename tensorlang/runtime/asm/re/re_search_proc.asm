re_search_proc:
    ; Вход: si = строка, di = паттерн; Выход: ax = 1 или 0
    push si
.search_loop:
    call re_match_proc
    cmp ax, 1
    je .found
    cmp byte [si], 0
    je .not_found
    inc si
    jmp .search_loop
.found:
    mov ax, 1
    jmp .end
.not_found:
    mov ax, 0
.end:
    pop si
    ret
