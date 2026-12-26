; =========================================================================
; read_char.asm — Чтение и опрос клавиатуры с поддержкой раскладки EN/RU (CP866)
; Переключение: Alt+Shift, Ctrl+Shift или клавиша F12 (Enhanced INT 16h AH=10h/11h)
; Состояние раскладки хранится в BDA [0x04F4] (0 = EN, 1 = RU)
; read_char:      блокирующее чтение -> AL = ASCII/CP866, AH = скан-код
; check_key_proc: неблокирующий опрос -> AX = 0 (пусто / F12) или (AH=скан, AL=CP866)
; =========================================================================

check_key_proc:
    push bx
    push cx
    push dx
    push si
    push di
    push es
    push ds

    xor ax, ax
    mov ds, ax          ; DS = 0 (доступ к BDA 0x0000..0x04FF)
    call _rc_poll_modifiers

    mov ah, 0x11        ; Enhanced AT check-key (не отбрасывает F11/F12 в SeaBIOS)
    int 0x16
    jz _rc_empty_ret

    call _rc_fetch_translate
    jmp _rc_done_exit

_rc_empty_ret:
    xor ax, ax
    jmp _rc_done_exit

read_char:
    push bx
    push cx
    push dx
    push si
    push di
    push es
    push ds

    xor ax, ax
    mov ds, ax          ; DS = 0 (доступ к BDA 0x0000..0x04FF)

_rc_poll_loop:
    call _rc_poll_modifiers

    ; Проверяем наличие символа в буфере клавиатуры BIOS (Enhanced INT 16h, AH=11h)
    mov ah, 0x11
    int 0x16
    jnz _rc_blocking_fetch

    ; Буфер пуст — отдаем квант процессора и продолжаем опрос
    sti
    hlt
    jmp _rc_poll_loop

_rc_blocking_fetch:
    call _rc_fetch_translate
    jc _rc_poll_loop    ; CF=1: нажата F12 (раскладка переключена), ждём следующий символ
    jmp _rc_done_exit

; --- Опрос модификаторов Alt+Shift / Ctrl+Shift в BDA [0x0417]/[0x04F5] ---
_rc_poll_modifiers:
    mov al, [0x0417]    ; Бит 3: Alt, Бит 2: Ctrl, Биты 1..0: Shift
    test al, 0x08
    jz .chk_ctrl_sh
    test al, 0x03
    jnz .combo_alt_sh

.chk_ctrl_sh:
    test al, 0x04
    jz .no_combo
    test al, 0x03
    jnz .combo_ctrl_sh

.no_combo:
    and byte [0x04F5], 0xFC
    ret

.combo_alt_sh:
    test byte [0x04F5], 0x01
    jnz .mod_done
    xor byte [0x04F4], 1
    or byte [0x04F5], 0x01
    ret

.combo_ctrl_sh:
    test byte [0x04F5], 0x02
    jnz .mod_done
    xor byte [0x04F4], 1
    or byte [0x04F5], 0x02
.mod_done:
    ret

; --- Извлечение клавиши (INT 16h AH=10h) + F12 + трансляция CP866 ---
; Выход: CF=1 и AX=0 если нажата F12; иначе CF=0 и AX=(AH=скан-код, AL=ASCII/CP866)
_rc_fetch_translate:
    mov ah, 0x10
    int 0x16

    ; Нормализуем расширенный префикс AL=0xE0 у навигационных клавиш (стрелки, Home/End/Del)
    ; чтобы коды клавиш (UP=0x4800 и т.д.) совпадали с AH=00h
    cmp al, 0xE0
    jne .no_e0
    test ah, ah
    jz .no_e0
    xor al, al
.no_e0:
    ; Проверка клавиши F12 (скан-код 0x58 или расширенный 0x86)
    cmp ah, 0x58
    je .toggle_f12
    cmp ah, 0x86
    je .toggle_f12

    ; Проверяем текущую раскладку: [0x04F4] (0 = EN, 1 = RU)
    cmp byte [0x04F4], 1
    jne .ok_ret

    ; Не транслируем при зажатых Ctrl или Alt (Ctrl+C, Ctrl+S, Alt+1..4 и т.д.)
    mov dl, [0x0417]
    test dl, 0x0C
    jnz .ok_ret

    cmp ah, 0x3F
    ja .ok_ret

    call _rc_is_letter_scancode
    xor ch, ch
    test dl, 0x03
    jz .no_shift
    inc ch
.no_shift:
    jnc .apply_table

    test dl, 0x40       ; Бит 6 = CapsLock инвертирует Shift для букв
    jz .apply_table
    xor ch, 1

.apply_table:
    mov bl, ah
    xor bh, bh
    test ch, ch
    jnz .use_shift_table
    mov cl, [cs:ru_keymap_normal + bx]
    jmp .check_translated

.use_shift_table:
    mov cl, [cs:ru_keymap_shift + bx]

.check_translated:
    test cl, cl
    jz .ok_ret
    mov al, cl

.ok_ret:
    clc
    ret

.toggle_f12:
    xor byte [0x04F4], 1
    xor ax, ax
    stc
    ret

_rc_is_letter_scancode:
    cmp ah, 0x29
    je .yes
    cmp ah, 0x10
    jb .no
    cmp ah, 0x1B
    jbe .yes
    cmp ah, 0x1E
    jb .no
    cmp ah, 0x28
    jbe .yes
    cmp ah, 0x2C
    jb .no
    cmp ah, 0x34
    jbe .yes
.no:
    clc
    ret
.yes:
    stc
    ret

_rc_done_exit:
    pop ds
    pop es
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret

ru_keymap_normal:
    db 0x00, 0x00, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36 ; 0x00..0x07
    db 0x37, 0x38, 0x39, 0x30, 0x2D, 0x3D, 0x00, 0x00 ; 0x08..0x0F
    db 0xA9, 0xE6, 0xE3, 0xAA, 0xA5, 0xAD, 0xA3, 0xE8 ; 0x10..0x17
    db 0xE9, 0xA7, 0xE5, 0xEA, 0x00, 0x00, 0xE4, 0xEB ; 0x18..0x1F
    db 0xA2, 0xA0, 0xAF, 0xE0, 0xAE, 0xAB, 0xA4, 0xA6 ; 0x20..0x27
    db 0xED, 0xF1, 0x00, 0x5C, 0xEF, 0xE7, 0xE1, 0xAC ; 0x28..0x2F
    db 0xA8, 0xE2, 0xEC, 0xA1, 0xEE, 0x2E, 0x00, 0x00 ; 0x30..0x37
    db 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 ; 0x38..0x3F

ru_keymap_shift:
    db 0x00, 0x00, 0x21, 0x22, 0xFC, 0x3B, 0x25, 0x3A ; 0x00..0x07
    db 0x3F, 0x2A, 0x28, 0x29, 0x5F, 0x2B, 0x00, 0x00 ; 0x08..0x0F
    db 0x89, 0x96, 0x93, 0x8A, 0x85, 0x8D, 0x83, 0x98 ; 0x10..0x17
    db 0x99, 0x87, 0x95, 0x9A, 0x00, 0x00, 0x94, 0x9B ; 0x18..0x1F
    db 0x82, 0x80, 0x8F, 0x90, 0x8E, 0x8B, 0x84, 0x86 ; 0x20..0x27
    db 0x9D, 0xF0, 0x00, 0x2F, 0x9F, 0x97, 0x91, 0x8C ; 0x28..0x2F
    db 0x88, 0x92, 0x9C, 0x81, 0x9E, 0x2C, 0x00, 0x00 ; 0x30..0x37
    db 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 ; 0x38..0x3F
