string_upper:
    ; Вход: si = исходная строка, di = буфер назначения
    pusha
.loop:
    lodsb
    cmp al, 0
    je .done

    ; Латиница 'a'..'z'
    cmp al, 'a'
    jb .check_ru
    cmp al, 'z'
    ja .check_ru
    sub al, 32
    jmp .next

.check_ru:
    ; Кириллица 'а'..'п' (0xA0..0xAF) -> 'А'..'П' (0x80..0x8F)
    cmp al, 0xA0
    jb .check_ru2
    cmp al, 0xAF
    ja .check_ru2
    sub al, 32
    jmp .next

.check_ru2:
    ; Кириллица 'р'..'я' (0xE0..0xEF) -> 'Р'..'Я' (0x90..0x9F)
    cmp al, 0xE0
    jb .check_yo
    cmp al, 0xEF
    ja .check_yo
    sub al, 80
    jmp .next

.check_yo:
    ; Кириллица 'ё' (0xF1) -> 'Ё' (0xF0)
    cmp al, 0xF1
    jne .next
    sub al, 1

.next:
    stosb
    jmp .loop
.done:
    stosb
    popa
    ret
