; =============================================================================
; TensorLang System Module: Task Switching, IRET Frames & Far Calls (sys_tasks)
; Unified 12-word (24-byte) Interrupt/Task Stack Frame at SS:SP:
;   [SP+0]:ES  [SP+2]:DS  [SP+4]:DI  [SP+6]:SI  [SP+8]:BP  [SP+10]:BX
;   [SP+12]:DX [SP+14]:CX [SP+16]:AX [SP+18]:IP [SP+20]:CS [SP+22]:FLAGS
; =============================================================================

; -----------------------------------------------------------------------------
; sys_far_call_proc
; Вызов дальней процедуры (call far) в целевом сегменте с установкой DS/ES.
; Вход:  BX = целевой сегмент (CS/DS/ES), AX = смещение (IP),
;        CX = начальный AX для вызываемой функции, DX = начальный BX.
; Выход: AX = код возврата вызываемой дальней процедуры.
; -----------------------------------------------------------------------------
sys_far_call_proc:
    push ds
    push es
    push bp
    push si
    push di
    mov [cs:sys_far_off], ax
    mov [cs:sys_far_seg], bx
    mov ds, bx
    mov es, bx
    mov ax, cx
    mov bx, dx
    call far [cs:sys_far_off]
    pop di
    pop si
    pop bp
    pop es
    pop ds
    ret

; -----------------------------------------------------------------------------
; sys_exec_process_proc
; Реентерабельный запуск дочернего процесса в изолированном сегменте и стеке.
; Вход:  BX = сегмент процесса (CS/DS/ES/SS), AX = смещение входа (IP),
;        CX = начальная вершина стека SP дочернего процесса.
; Выход: AX = код возврата дочернего процесса (после RETF).
; -----------------------------------------------------------------------------
sys_exec_process_proc:
    push ds
    push es
    push bp
    push si
    push di
    mov dx, ss
    mov si, sp
    cli
    mov ss, bx
    mov sp, cx
    push dx                 ; сохраняем родительский SS на стеке потомка
    push si                 ; сохраняем родительский SP на стеке потомка
    mov ds, bx
    mov es, bx
    sti
    push cs
    push word .child_ret
    push bx
    push ax
    xor ax, ax
    xor bx, bx
    retf
.child_ret:
    pop si
    pop dx
    cli
    mov ss, dx
    mov sp, si
    sti
    pop di
    pop si
    pop bp
    pop es
    pop ds
    ret

; -----------------------------------------------------------------------------
; sys_init_iret_frame_proc
; Инициализация 24-байтного (12 слов) стекового кадра задачи для запуска/iret.
; Вход:  BX = сегмент задачи (CS/DS/ES/SS), DI = вершина стека (SP),
;        AX = точка входа (IP), DX = начальные FLAGS (если 0 -> 0x0202).
; Выход: AX = новый указатель стека задачи (DI - 24).
; -----------------------------------------------------------------------------
sys_init_iret_frame_proc:
    push es
    test dx, dx
    jnz .flags_ready
    mov dx, 0x0202
.flags_ready:
    mov es, bx
    sub di, 24
    mov [es:di + 0], bx         ; ES
    mov [es:di + 2], bx         ; DS
    mov word [es:di + 4], 0     ; DI
    mov word [es:di + 6], 0     ; SI
    mov word [es:di + 8], 0     ; BP
    mov word [es:di + 10], 0    ; BX
    mov word [es:di + 12], 0    ; DX
    mov word [es:di + 14], 0    ; CX
    mov word [es:di + 16], 0    ; AX
    mov [es:di + 18], ax        ; IP
    mov [es:di + 20], bx        ; CS
    mov [es:di + 22], dx        ; FLAGS
    pop es
    mov ax, di
    ret

; -----------------------------------------------------------------------------
; sys_switch_task_proc
; Кооперативное/вытесняющее переключение контекста задач через IRET-кадр.
; Вход:  SI = адрес переменной в текущем DS для сохранения SP (0 = не сохранять),
;        DX = новый сегмент стека (new_ss), AX = новый указатель стека (new_sp).
; -----------------------------------------------------------------------------
sys_switch_task_proc:
    pop word [cs:sys_sw_ret_ip]
    pushf
    push cs
    push word [cs:sys_sw_ret_ip]
    push ax
    push cx
    push dx
    push bx
    push bp
    push si
    push di
    push ds
    push es
    test si, si
    jz .no_save_sp
    mov [si], sp
.no_save_sp:
    cli
    mov ss, dx
    mov sp, ax
    pop es
    pop ds
    pop di
    pop si
    pop bp
    pop bx
    pop dx
    pop cx
    pop ax
    iret

sys_far_off   dw 0
sys_far_seg   dw 0
sys_sw_ret_ip dw 0
