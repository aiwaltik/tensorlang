; Sample 16-bit x86 assembly for LamaOS LASM v5.0
[BITS 16]
[ORG 0x0000]
start:
    mov ah, 0x0E
    mov al, 'O'
    int 0x10
    mov al, 'K'
    int 0x10
    mov al, 0x0D
    int 0x10
    mov al, 0x0A
    int 0x10
    xor ax, ax
    retf
