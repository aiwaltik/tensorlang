[BITS 16]
[ORG 0x0000]

kernel_start:
    cli
    mov ax, cs
    mov ds, ax
    mov es, ax
    xor ax, ax
    mov ss, ax
    mov sp, 0x7C00
    sti
    cld
    mov di, _bss_start
    mov cx, _bss_end
    sub cx, di
    jz .bss_zero_done
    xor al, al
    rep stosb
.bss_zero_done:

    ; Инициализация системных настроек видео и клавиатуры в области данных BIOS
    push es
    xor ax, ax
    mov es, ax
    mov byte [es:0x04F0], 0x0F ; Цвет по умолчанию (ярко-белый)
    mov byte [es:0x04F1], 1    ; Цветной режим ВКЛ по умолчанию для всей системы
    mov byte [es:0x04F4], 0    ; Раскладка клавиатуры: 0 = EN, 1 = RU
    mov byte [es:0x04F5], 0    ; Флаг переключателя раскладки
    mov byte [es:0x04F6], 0    ; Выбор шрифта терминала: 0 = Обычный, 1 = Плотный
    mov ax, [es:0x046C]
    mov [es:0x04E8], ax        ; Базовый тик BIOS в момент старта ОС
    push dx
    xor al, al
    out 0x43, al
    in al, 0x40
    mov dl, al
    in al, 0x40
    mov dh, al
    mov [es:0x04EA], dx        ; Базовое значение PIT в момент старта ОС
    pop dx
    mov byte [es:0x04E6], 0x5A ; Флаг инициализации аптайма ОС
    mov byte [es:0x04E7], 0
    mov word [es:0x04EC], 0
    mov word [es:0x04EE], 0
    pop es

    mov ax, 0x0003
    int 0x10

    call load_cp866_font
