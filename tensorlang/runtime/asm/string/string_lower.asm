string_lower:
    ; Вход: si = исходная строка, di = буфер назначения
    pusha
.loop:
    lodsb
    cmp al, 0
    je .done

    ; Латиница 'A'..'Z'
    cmp al, 'A'
    jb .check_ru
    cmp al, 'Z'
    ja .check_ru
    add al, 32
    jmp .next

.check_ru:
    ; Кириллица 'А'..'П' (0x80..0x8F) -> 'а'..'п' (0xA0..0xAF)
    cmp al, 0x80
    jb .check_ru2
    cmp al, 0x8F
    ja .check_ru2
    add al, 32
    jmp .next

.check_ru2:
    ; Кириллица 'Р'..'Я' (0x90..0x9F) -> 'р'..'я' (0xE0..0xEF)
    cmp al, 0x90
    jb .check_yo
    cmp al, 0x9F
    ja .check_yo
    add al, 80
    jmp .next

.check_yo:
    ; Кириллица 'Ё' (0xF0) -> 'ё' (0xF1)
    cmp al, 0xF0
    jne .next
    add al, 1

.next:
    stosb
    jmp .loop
.done:
    stosb
    popa
    ret
