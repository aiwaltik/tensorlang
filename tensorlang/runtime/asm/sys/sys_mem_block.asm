; =============================================================================
; sys_mem_block.asm — Flat 16-bit Real Mode Memory Block Operations
; TensorLang OS Runtime Library (sys_mem_block)
; =============================================================================

; -----------------------------------------------------------------------------
; sys_mem_copy_proc — Копирование блока памяти / Copy memory block
; Inputs: BX:DI = dst (seg:off), DX:SI = src (seg:off), CX = count
; -----------------------------------------------------------------------------
sys_mem_copy_proc:
    push ds
    push es
    test cx, cx
    jz .copy_done
    mov es, bx
    mov ds, dx
    cld
    rep movsb
.copy_done:
    pop es
    pop ds
    ret

; -----------------------------------------------------------------------------
; sys_mem_fill_proc — Заполнение блока памяти байтом / Fill memory block
; Inputs: BX:DI = dst (seg:off), AL = val, CX = count
; -----------------------------------------------------------------------------
sys_mem_fill_proc:
    push es
    test cx, cx
    jz .fill_done
    mov es, bx
    cld
    rep stosb
.fill_done:
    pop es
    ret

; -----------------------------------------------------------------------------
; sys_mem_compare_proc — Сравнение двух блоков памяти / Compare memory blocks
; Inputs: DX:SI = block 1 (seg:off), BX:DI = block 2 (seg:off), CX = count
; Output: AX = 1 if equal, 0 if not equal
; -----------------------------------------------------------------------------
sys_mem_compare_proc:
    push ds
    push es
    mov ax, 1
    test cx, cx
    jz .cmp_done
    mov ds, dx
    mov es, bx
    cld
    repe cmpsb
    je .cmp_done
    xor ax, ax
.cmp_done:
    pop es
    pop ds
    ret

; -----------------------------------------------------------------------------
; sys_mem_find8_proc — Поиск байта в блоке памяти / Find byte in memory block
; Inputs: BX:DI = buf (seg:off), AL = val, CX = count
; Output: AX = 0-based index (0..count-1) if found, or -1 (0xFFFF) if not found
; -----------------------------------------------------------------------------
sys_mem_find8_proc:
    push es
    test cx, cx
    jz .find_not_found
    mov es, bx
    mov dx, di
    cld
    repne scasb
    jne .find_not_found
    mov ax, di
    sub ax, dx
    dec ax
    jmp .find_done
.find_not_found:
    mov ax, 0xFFFF
.find_done:
    pop es
    ret
