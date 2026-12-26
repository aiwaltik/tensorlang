; Вывод комплексного числа на экран
; Вход: dx:ax = действительная часть (16.16), cx:bx = мнимая часть (16.16)
complex_print:
    pusha
    mov di, str_buffer
    call complex_to_string
    mov si, str_buffer
    call print_string
    popa
    ret
