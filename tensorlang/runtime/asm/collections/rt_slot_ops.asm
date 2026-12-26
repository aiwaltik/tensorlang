; =============================================================================
; tensorlang/runtime/asm/collections/rt_slot_ops.asm
; 16-bit x86 Real Mode runtime subroutines for 64-byte tagged collection slots.
;
; Slot layout (64 bytes at [di]):
;   [di + 0 .. 57] : Null-terminated ASCII string representation (up to 58 bytes)
;   [di + 58]      : Type tag byte (0 = str, 1 = int, 2 = bool, 3 = float)
;   [di + 60]      : Raw value payload (16-bit word for int/bool, 32-bit for float)
; =============================================================================

rt_slot_ops:

; -----------------------------------------------------------------------------
; rt_strcpy_di_si
; Copies a null-terminated string from [ds:si] to [es:di].
; Preserves: ax, si, di (and all other general-purpose registers).
; -----------------------------------------------------------------------------
rt_strcpy_di_si:
    push ax
    push si
    push di
.copy_loop:
    lodsb
    stosb
    or al, al
    jnz .copy_loop
    pop di
    pop si
    pop ax
    ret

; -----------------------------------------------------------------------------
; rt_slot_write_int64
; Writes a signed 16-bit integer in AX into a 64-byte tagged slot at [di].
; Sets tag [di+58] = 1, raw value [di+60] = ax, and formats AX as decimal ASCII
; into [di].
; Preserves: ax, bx, cx, dx, si, di.
; -----------------------------------------------------------------------------
rt_slot_write_int64:
    push ax
    push bx
    push cx
    push dx
    push di
    mov byte [di+58], 1
    mov [di+60], ax
    mov bx, 10
    xor cx, cx
    test ax, ax
    jns .pos
    neg ax
    mov byte [di], '-'
    inc di
.pos:
.div_loop:
    xor dx, dx
    div bx
    push dx
    inc cx
    test ax, ax
    jnz .div_loop
.write_loop:
    pop ax
    add al, '0'
    stosb
    loop .write_loop
    mov byte [di], 0
    pop di
    pop dx
    pop cx
    pop bx
    pop ax
    ret

; -----------------------------------------------------------------------------
; rt_slot_write_bool64
; Writes a boolean in AX (0 = False, non-zero/1 = True) into a 64-byte tagged
; slot at [di]. Sets tag [di+58] = 2, raw value [di+60] = ax, and copies
; "True" or "False" into [di].
; Preserves: ax, si, di.
; -----------------------------------------------------------------------------
rt_slot_write_bool64:
    push si
    mov byte [di+58], 2
    mov [di+60], ax
    mov si, rt_slot_bool_false_str
    test ax, ax
    jz .do_copy
    mov si, rt_slot_bool_true_str
.do_copy:
    call rt_strcpy_di_si
    pop si
    ret

; -----------------------------------------------------------------------------
; rt_slot_write_str64
; Writes a null-terminated string at [si] into a 64-byte tagged slot at [di].
; Sets tag [di+58] = 0 and copies string from [si] to [di].
; Preserves: ax, si, di.
; -----------------------------------------------------------------------------
rt_slot_write_str64:
    mov byte [di+58], 0
    call rt_strcpy_di_si
    ret

rt_slot_bool_true_str:
    db "True", 0
rt_slot_bool_false_str:
    db "False", 0
