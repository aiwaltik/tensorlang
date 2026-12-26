str_pop_proc:
    ; Вход: si = указатель на строку
    ; Удаляет последний символ строки (заменяет на 0)
    push si
    push ax
.find_end:
    cmp byte [si], 0
    je .done
    cmp byte [si+1], 0
    je .found_last
    inc si
    jmp .find_end
.found_last:
    mov byte [si], 0
.done:
    pop ax
    pop si
    ret
