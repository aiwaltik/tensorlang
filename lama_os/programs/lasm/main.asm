; LamaOS x86 Assembler Sample (MAIN.ASM)
mov ah, 0x0E
mov al, 65
int 0x10
mov al, 66
int 0x10
mov al, 67
int 0x10
mov al, 33
int 0x10
mov al, 13
int 0x10
mov al, 10
int 0x10
xor ax, ax
retf
