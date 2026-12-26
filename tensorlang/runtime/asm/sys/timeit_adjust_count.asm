timeit_adjust_count:
    push bx
    mov bx, cs
    test bx, bx
    jnz .real_hw
    cmp ax, 1
    jle .done
    mov ax, 1
    jmp .done
.real_hw:
    cmp ax, 1
    jge .check_max
    mov ax, 1
.check_max:
    cmp ax, 30000
    jle .done
    mov ax, 30000
.done:
    pop bx
    ret
