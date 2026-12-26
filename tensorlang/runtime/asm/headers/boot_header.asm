[BITS 16]
[ORG 0x7C00]

start:
    cli
    xor ax, ax
    mov ds, ax
    mov es, ax
    mov ss, ax
    mov sp, 0x7C00
    sti

    ; Загружаем остальные секторы
    mov ah, 0x02
    mov al, 50         ; увеличено для размещения всего кода
    mov ch, 0
    mov cl, 2
    mov dh, 0
    mov bx, 0x7E00
    int 0x13

    ; Очистка экрана
    mov ax, 0x0003
    int 0x10

    call load_cp866_font

    ; Переходим к основному коду
    jmp 0x7E00

times 510 - ($ - $$) db 0
dw 0xAA55
times 512 * 10 - ($ - $$) db 0
