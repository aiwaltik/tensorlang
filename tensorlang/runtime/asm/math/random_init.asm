random_init:
    push ax
    push dx
    call read_timer_ticks   ; dx:ax = тики
    add ax, dx              ; перемешаем
    mov [random_seed], ax
    pop dx
    pop ax
    ret
