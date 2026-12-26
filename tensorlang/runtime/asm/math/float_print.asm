; Вывод числа с плавающей точкой на экран
; Вход: dx:ax = число в формате 16.16
float_print:
    pusha
    mov di, str_buffer      ; временный буфер (нужно объявить str_buffer в данных)
    call float_to_string
    mov si, str_buffer
    call print_string
    popa
    ret
