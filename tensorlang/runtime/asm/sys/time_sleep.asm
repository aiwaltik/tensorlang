; =====================================================================
; ВРЕМЯ: Пауза выполнения в секундах (time.sleep)
; Вход: AX = количество секунд
; =====================================================================
time_sleep:
    push ax
    push bx
    push cx
    push dx
    push si
    push es

    cmp ax, 0
    jle .done

    ; Если запущено в тестовой VM (CS == 0), выходим без ожидания
    mov bx, cs
    test bx, bx
    jz .done

    ; Переводим секунды (AX) в тики системного таймера BIOS PIT (~18.2065 Гц):
    ; ticks = (AX * 91 + 5) / 5
    mov bx, 91
    mul bx                  ; DX:AX = AX * 91
    add ax, 5
    adc dx, 0
    mov bx, 5
    div bx                  ; AX = количество тиков для ожидания
    mov si, ax              ; SI = осталось тиков

    xor bx, bx
    mov es, bx
    mov cx, [es:0x046C]     ; CX = последнее значение младшего слова счётчика тиков

.wait_loop:
    call check_ctrl_c
    sti
    hlt
    xor bx, bx
    mov es, bx
    mov ax, [es:0x046C]
    mov dx, ax
    sub ax, cx              ; AX = сколько тиков прошло с прошлого шага
    jz .wait_loop
    mov cx, dx              ; Обновляем последнее прочитанное значение тиков
    cmp ax, si
    jae .done
    sub si, ax
    jmp .wait_loop

.done:
    pop es
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret
