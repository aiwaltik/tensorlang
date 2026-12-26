; =============================================================================
; sys_int86.asm — Динамический вызов программных прерываний BIOS/DOS (x86 16-bit)
; Dynamic software interrupt invocation for real-mode OS drivers (int86 / int86x)
; =============================================================================

; -----------------------------------------------------------------------------
; sys_int86_proc — Вызов прерывания vector_num с регистрами AX, BX, CX, DX
; Вход (через глобальные переменные в сегменте CS):
;   [irq_vec_num] (byte) — номер вектора прерывания (0x00..0xFF)
;   [irq_in_ax], [irq_in_bx], [irq_in_cx], [irq_in_dx] (word)
; Выход:
;   [irq_out_ax..dx], [irq_out_si], [irq_out_di], [irq_out_es], [irq_out_flags]
;   AX = [irq_out_ax]
; -----------------------------------------------------------------------------
sys_int86_proc:
    push ds
    push es
    push bp
    push si
    push di

    ; Самомодифицирующийся код: запись номера вектора в инструкцию INT imm8
    mov al, [cs:irq_vec_num]
    mov [cs:.int_inst + 1], al
    jmp short $+2               ; Сброс очереди предвыборки (flush 8086 prefetch queue)

    ; Загрузка входных регистров общего назначения
    mov ax, [cs:irq_in_ax]
    mov bx, [cs:irq_in_bx]
    mov cx, [cs:irq_in_cx]
    mov dx, [cs:irq_in_dx]

.int_inst:
    db 0xCD, 0x00               ; INT imm8 (0xCD <vec>)
    jmp short sys_int86_save_out

; -----------------------------------------------------------------------------
; sys_int86x_proc — Расширенный вызов прерывания с сегментным ES и индексными SI/DI
; Дополнительно загружает: ES = [irq_in_es], DI = [irq_in_di], SI = [irq_in_si]
; -----------------------------------------------------------------------------
sys_int86x_proc:
    push ds
    push es
    push bp
    push si
    push di

    ; Патч номера вектора прерывания и сброс конвейера
    mov al, [cs:irq_vec_num]
    mov [cs:.int_inst2 + 1], al
    jmp short $+2

    ; Загрузка сегментного, индексных и основных регистров
    mov es, [cs:irq_in_es]
    mov di, [cs:irq_in_di]
    mov si, [cs:irq_in_si]
    mov ax, [cs:irq_in_ax]
    mov bx, [cs:irq_in_bx]
    mov cx, [cs:irq_in_cx]
    mov dx, [cs:irq_in_dx]

.int_inst2:
    db 0xCD, 0x00               ; INT imm8 (0xCD <vec>)

sys_int86_save_out:
    pushf
    mov [cs:irq_out_ax], ax
    mov [cs:irq_out_bx], bx
    mov [cs:irq_out_cx], cx
    mov [cs:irq_out_dx], dx
    mov [cs:irq_out_si], si
    mov [cs:irq_out_di], di
    mov [cs:irq_out_es], es
    pop ax
    mov [cs:irq_out_flags], ax

    pop di
    pop si
    pop bp
    pop es
    pop ds
    mov ax, [cs:irq_out_ax]
    ret
