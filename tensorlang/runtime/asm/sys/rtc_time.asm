; =====================================================================
; rtc_time.asm — Real-Time Clock (BIOS INT 1Ah AH=02h/04h) & struct_time
; =====================================================================

rtc_bcd_to_bin:
    push bx
    mov bl, al
    shr al, 4
    mov bh, 10
    mul bh
    and bl, 0x0F
    add al, bl
    xor ah, ah
    pop bx
    ret

rtc_read_fields:
    push ax
    push bx
    push cx
    push dx
    push si

    ; 1. Read RTC Date via BIOS INT 1Ah, AH=04h (CH=century, CL=year, DH=month, DL=day)
    xor cx, cx
    xor dx, dx
    mov ah, 0x04
    int 0x1A
    cmp ch, 0
    jne .has_cent
    mov ch, 0x20
.has_cent:
    mov al, ch
    call rtc_bcd_to_bin
    mov bl, 100
    mul bl
    mov bx, ax
    mov al, cl
    call rtc_bcd_to_bin
    add bx, ax
    cmp bx, 1970
    jge .yr_ok
    mov bx, 2026
.yr_ok:
    mov [rtc_struct_fields], bx

    cmp dh, 0
    jne .has_mon
    mov dh, 0x11
.has_mon:
    mov al, dh
    call rtc_bcd_to_bin
    mov [rtc_struct_fields + 2], ax

    cmp dl, 0
    jne .has_day
    mov dl, 0x04
.has_day:
    mov al, dl
    call rtc_bcd_to_bin
    mov [rtc_struct_fields + 4], ax

    ; 2. Read RTC Time via BIOS INT 1Ah, AH=02h (CH=hour, CL=min, DH=sec)
    xor cx, cx
    xor dx, dx
    mov ah, 0x02
    int 0x1A
    mov al, ch
    call rtc_bcd_to_bin
    mov [rtc_struct_fields + 6], ax
    mov al, cl
    call rtc_bcd_to_bin
    mov [rtc_struct_fields + 8], ax
    mov al, dh
    call rtc_bcd_to_bin
    mov [rtc_struct_fields + 10], ax
    mov word [rtc_struct_fields + 16], 0

    ; 3. Compute tm_yday (1..366)
    mov bx, [rtc_struct_fields + 2]
    dec bx
    shl bx, 1
    mov ax, [rtc_cum_days + bx]
    add ax, [rtc_struct_fields + 4]
    cmp word [rtc_struct_fields + 2], 2
    jle .yday_done
    mov cx, [rtc_struct_fields]
    and cx, 3
    jnz .yday_done
    inc ax
.yday_done:
    mov [rtc_struct_fields + 14], ax

    ; 4. Compute tm_wday (0=Monday .. 6=Sunday) using Sakamoto's formula
    mov ax, [rtc_struct_fields]
    cmp word [rtc_struct_fields + 2], 3
    jge .wday_y_ok
    dec ax
.wday_y_ok:
    mov bx, ax
    mov cx, ax
    shr cx, 2
    add bx, cx
    xor dx, dx
    mov cx, 100
    div cx
    sub bx, ax
    shr ax, 2
    add bx, ax
    mov si, [rtc_struct_fields + 2]
    dec si
    shl si, 1
    add bx, [rtc_sakamoto + si]
    add bx, [rtc_struct_fields + 4]
    mov ax, bx
    xor dx, dx
    mov cx, 7
    div cx
    mov [rtc_struct_fields + 12], dx
    mov word [rtc_fields_valid], 1

    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret

rtc_append_str:
.lp:
    lodsb
    test al, al
    jz .done
    stosb
    jmp .lp
.done:
    ret

rtc_append_uint:
    push bx
    push cx
    push dx
    xor cx, cx
    mov bx, 10
.div_lp:
    xor dx, dx
    div bx
    add dl, '0'
    push dx
    inc cx
    test ax, ax
    jnz .div_lp
.pop_lp:
    pop ax
    stosb
    loop .pop_lp
    pop dx
    pop cx
    pop bx
    ret

rtc_append_2d:
    push bx
    push dx
    xor dx, dx
    mov bx, 10
    div bx
    add al, '0'
    stosb
    mov al, dl
    add al, '0'
    stosb
    pop dx
    pop bx
    ret

rtc_append_3d:
    push bx
    push dx
    xor dx, dx
    mov bx, 100
    div bx
    add al, '0'
    stosb
    mov ax, dx
    call rtc_append_2d
    pop dx
    pop bx
    ret

rtc_div32_by_16:
    mov [rtc_div_lo], ax
    mov ax, dx
    xor dx, dx
    div cx
    mov [rtc_div_hi], ax
    mov ax, [rtc_div_lo]
    div cx
    mov bx, dx
    mov dx, [rtc_div_hi]
    ret

rtc_ensure_boot_epoch:
    cmp word [rtc_boot_epoch_valid], 0
    jne .boot_ok
    push ax
    push bx
    push cx
    push dx
    push si
    push di
    call rtc_read_fields
    mov ax, [rtc_struct_fields]
    sub ax, 1970
    mov bx, 365
    mul bx
    mov bx, ax
    mov ax, [rtc_struct_fields]
    sub ax, 1969
    shr ax, 2
    add bx, ax
    mov ax, [rtc_struct_fields + 14]
    dec ax
    add bx, ax
    mov ax, 20864
    mul bx
    add dx, bx
    mov si, ax
    mov di, dx
    mov ax, [rtc_struct_fields + 6]
    mov bx, 3600
    mul bx
    add si, ax
    adc di, dx
    mov ax, [rtc_struct_fields + 8]
    mov bx, 60
    mul bx
    add si, ax
    adc di, 0
    mov ax, [rtc_struct_fields + 10]
    add si, ax
    adc di, 0
    sub si, 10800
    sbb di, 0
    call timeit_default_timer
    sub si, dx
    sbb di, 0
    mov [rtc_boot_epoch_lo], si
    mov [rtc_boot_epoch_hi], di
    mov word [rtc_boot_epoch_valid], 1
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
.boot_ok:
    ret

rtc_localtime_secs:
    push bx
    push cx
    push dx
    push di
    xor dx, dx
    add ax, 10800
    adc dx, 0
    jmp rtc_epoch_to_fields

rtc_gmtime_secs:
    push bx
    push cx
    push dx
    push di
    xor dx, dx
    jmp rtc_epoch_to_fields

rtc_localtime_ts:
    push bx
    push cx
    push dx
    push di
    call rtc_ensure_boot_epoch
    xor dx, dx
    add ax, [rtc_boot_epoch_lo]
    adc dx, [rtc_boot_epoch_hi]
    add ax, bx
    adc dx, cx
    add ax, 10800
    adc dx, 0
    jmp rtc_epoch_to_fields

rtc_gmtime_ts:
    push bx
    push cx
    push dx
    push di
    call rtc_ensure_boot_epoch
    xor dx, dx
    add ax, [rtc_boot_epoch_lo]
    adc dx, [rtc_boot_epoch_hi]
    add ax, bx
    adc dx, cx
    jmp rtc_epoch_to_fields

rtc_gmtime_str:
    push bx
    push cx
    push dx
    push di
    call rtc_ensure_boot_epoch
    call timeit_default_timer
    mov ax, dx
    xor dx, dx
    add ax, [rtc_boot_epoch_lo]
    adc dx, [rtc_boot_epoch_hi]

rtc_epoch_to_fields:
    mov cx, 60
    call rtc_div32_by_16
    mov [rtc_struct_fields + 10], bx
    mov cx, 60
    call rtc_div32_by_16
    mov [rtc_struct_fields + 8], bx
    mov cx, 24
    call rtc_div32_by_16
    mov [rtc_struct_fields + 6], bx
    push ax
    add ax, 3
    xor dx, dx
    mov cx, 7
    div cx
    mov [rtc_struct_fields + 12], dx
    pop ax
    mov cx, 1970
.yr_lp:
    mov bx, 365
    mov dx, cx
    and dx, 3
    jnz .yr_chk
    inc bx
.yr_chk:
    cmp ax, bx
    jb .yr_done
    sub ax, bx
    inc cx
    jmp .yr_lp
.yr_done:
    mov [rtc_struct_fields], cx
    mov dx, ax
    inc dx
    mov [rtc_struct_fields + 14], dx
    xor bx, bx
.mn_lp:
    mov dl, [rtc_mon_days + bx]
    xor dh, dh
    cmp bx, 1
    jne .mn_chk
    test cx, 3
    jnz .mn_chk
    inc dx
.mn_chk:
    cmp ax, dx
    jb .mn_done
    sub ax, dx
    inc bx
    cmp bx, 11
    jb .mn_lp
.mn_done:
    inc bx
    mov [rtc_struct_fields + 2], bx
    inc ax
    mov [rtc_struct_fields + 4], ax
    mov word [rtc_struct_fields + 16], 0
    mov word [rtc_fields_valid], 1
    jmp rtc_format_struct_body

rtc_localtime_str:
    push bx
    push cx
    push dx
    push di
    call rtc_read_fields
rtc_format_struct_body:
    mov ax, [rtc_lt_slot_idx]
    inc ax
    and ax, 3
    mov [rtc_lt_slot_idx], ax
    mov bx, 160
    mul bx
    add ax, rtc_localtime_buf
    mov [rtc_cur_lt_ptr], ax
    mov di, ax
    mov si, rtc_st_prefix
    call rtc_append_str
    mov ax, [rtc_struct_fields]
    call rtc_append_uint
    mov si, rtc_st_mon
    call rtc_append_str
    mov ax, [rtc_struct_fields + 2]
    call rtc_append_uint
    mov si, rtc_st_mday
    call rtc_append_str
    mov ax, [rtc_struct_fields + 4]
    call rtc_append_uint
    mov si, rtc_st_hour
    call rtc_append_str
    mov ax, [rtc_struct_fields + 6]
    call rtc_append_uint
    mov si, rtc_st_min
    call rtc_append_str
    mov ax, [rtc_struct_fields + 8]
    call rtc_append_uint
    mov si, rtc_st_sec
    call rtc_append_str
    mov ax, [rtc_struct_fields + 10]
    call rtc_append_uint
    mov si, rtc_st_wday
    call rtc_append_str
    mov ax, [rtc_struct_fields + 12]
    call rtc_append_uint
    mov si, rtc_st_yday
    call rtc_append_str
    mov ax, [rtc_struct_fields + 14]
    call rtc_append_uint
    mov si, rtc_st_isdst
    call rtc_append_str
    mov byte [di], 0
    pop di
    pop dx
    pop cx
    pop bx
    mov si, [rtc_cur_lt_ptr]
    mov ax, si
    ret

rtc_strftime:
    push bx
    push cx
    push dx
    push di
    call rtc_read_fields
    jmp rtc_strftime_body

rtc_strftime_fields:
    push bx
    push cx
    push dx
    push di
    cmp word [rtc_fields_valid], 0
    jne rtc_strftime_body
    call rtc_read_fields
rtc_strftime_body:
    test si, si
    jnz .has_fmt
    mov si, rtc_default_fmt
.has_fmt:
    mov di, rtc_strftime_buf
.fmt_lp:
    lodsb
    test al, al
    jz .fmt_done
    cmp al, '%'
    jne .lit_ch
    lodsb
    test al, al
    jz .fmt_done
    cmp al, 'Y'
    je .sp_Y
    cmp al, 'y'
    je .sp_y
    cmp al, 'm'
    je .sp_m
    cmp al, 'd'
    je .sp_d
    cmp al, 'e'
    je .sp_e
    cmp al, 'H'
    je .sp_H
    cmp al, 'I'
    je .sp_I
    cmp al, 'M'
    je .sp_M
    cmp al, 'S'
    je .sp_S
    cmp al, 'j'
    je .sp_j
    cmp al, 'w'
    je .sp_w
    cmp al, 'u'
    je .sp_u
    cmp al, 'a'
    je .sp_a
    cmp al, 'b'
    je .sp_b
    cmp al, 'h'
    je .sp_b
    cmp al, 'p'
    je .sp_p
    cmp al, 'F'
    je .sp_F
    cmp al, 'T'
    je .sp_T
    cmp al, 'X'
    je .sp_T
    cmp al, 'D'
    je .sp_D
    cmp al, 'x'
    je .sp_D
    cmp al, 'c'
    je .sp_c
    cmp al, '%'
    je .lit_ch
    mov byte [di], '%'
    inc di
.lit_ch:
    stosb
    jmp .fmt_lp

.sp_Y:
    mov ax, [rtc_struct_fields]
    call rtc_append_uint
    jmp .fmt_lp
.sp_y:
    mov ax, [rtc_struct_fields]
    xor dx, dx
    mov bx, 100
    div bx
    mov ax, dx
    call rtc_append_2d
    jmp .fmt_lp
.sp_m:
    mov ax, [rtc_struct_fields + 2]
    call rtc_append_2d
    jmp .fmt_lp
.sp_d:
    mov ax, [rtc_struct_fields + 4]
    call rtc_append_2d
    jmp .fmt_lp
.sp_e:
    mov ax, [rtc_struct_fields + 4]
    cmp ax, 10
    jge .sp_d
    mov byte [di], ' '
    inc di
    add al, '0'
    stosb
    jmp .fmt_lp
.sp_H:
    mov ax, [rtc_struct_fields + 6]
    call rtc_append_2d
    jmp .fmt_lp
.sp_I:
    mov ax, [rtc_struct_fields + 6]
    xor dx, dx
    mov bx, 12
    div bx
    mov ax, dx
    test ax, ax
    jnz .sp_I_ok
    mov ax, 12
.sp_I_ok:
    call rtc_append_2d
    jmp .fmt_lp
.sp_M:
    mov ax, [rtc_struct_fields + 8]
    call rtc_append_2d
    jmp .fmt_lp
.sp_S:
    mov ax, [rtc_struct_fields + 10]
    call rtc_append_2d
    jmp .fmt_lp
.sp_j:
    mov ax, [rtc_struct_fields + 14]
    call rtc_append_3d
    jmp .fmt_lp
.sp_w:
    mov ax, [rtc_struct_fields + 12]
    inc ax
    cmp ax, 7
    jl .sp_w_ok
    xor ax, ax
.sp_w_ok:
    add al, '0'
    stosb
    jmp .fmt_lp
.sp_u:
    mov ax, [rtc_struct_fields + 12]
    inc ax
    add al, '0'
    stosb
    jmp .fmt_lp
.sp_a:
    push si
    mov bx, [rtc_struct_fields + 12]
    shl bx, 2
    mov si, rtc_wday_abbr
    add si, bx
    call rtc_append_str
    pop si
    jmp .fmt_lp
.sp_b:
    push si
    mov bx, [rtc_struct_fields + 2]
    dec bx
    shl bx, 2
    mov si, rtc_mon_abbr
    add si, bx
    call rtc_append_str
    pop si
    jmp .fmt_lp
.sp_p:
    mov ax, [rtc_struct_fields + 6]
    cmp ax, 12
    jge .sp_pm
    mov byte [di], 'A'
    jmp .sp_p_m
.sp_pm:
    mov byte [di], 'P'
.sp_p_m:
    inc di
    mov byte [di], 'M'
    inc di
    jmp .fmt_lp
.sp_F:
    mov ax, [rtc_struct_fields]
    call rtc_append_uint
    mov byte [di], '-'
    inc di
    mov ax, [rtc_struct_fields + 2]
    call rtc_append_2d
    mov byte [di], '-'
    inc di
    mov ax, [rtc_struct_fields + 4]
    call rtc_append_2d
    jmp .fmt_lp
.sp_T:
    mov ax, [rtc_struct_fields + 6]
    call rtc_append_2d
    mov byte [di], ':'
    inc di
    mov ax, [rtc_struct_fields + 8]
    call rtc_append_2d
    mov byte [di], ':'
    inc di
    mov ax, [rtc_struct_fields + 10]
    call rtc_append_2d
    jmp .fmt_lp
.sp_D:
    mov ax, [rtc_struct_fields + 2]
    call rtc_append_2d
    mov byte [di], '/'
    inc di
    mov ax, [rtc_struct_fields + 4]
    call rtc_append_2d
    mov byte [di], '/'
    inc di
    mov ax, [rtc_struct_fields]
    xor dx, dx
    mov bx, 100
    div bx
    mov ax, dx
    call rtc_append_2d
    jmp .fmt_lp
.sp_c:
    push si
    mov bx, [rtc_struct_fields + 12]
    shl bx, 2
    mov si, rtc_wday_abbr
    add si, bx
    call rtc_append_str
    mov byte [di], ' '
    inc di
    mov bx, [rtc_struct_fields + 2]
    dec bx
    shl bx, 2
    mov si, rtc_mon_abbr
    add si, bx
    call rtc_append_str
    mov byte [di], ' '
    inc di
    mov ax, [rtc_struct_fields + 4]
    cmp ax, 10
    jge .sp_c_day2
    mov byte [di], ' '
    inc di
    add al, '0'
    stosb
    jmp .sp_c_time
.sp_c_day2:
    call rtc_append_2d
.sp_c_time:
    mov byte [di], ' '
    inc di
    mov ax, [rtc_struct_fields + 6]
    call rtc_append_2d
    mov byte [di], ':'
    inc di
    mov ax, [rtc_struct_fields + 8]
    call rtc_append_2d
    mov byte [di], ':'
    inc di
    mov ax, [rtc_struct_fields + 10]
    call rtc_append_2d
    mov byte [di], ' '
    inc di
    mov ax, [rtc_struct_fields]
    call rtc_append_uint
    pop si
    jmp .fmt_lp

.fmt_done:
    mov byte [di], 0
    pop di
    pop dx
    pop cx
    pop bx
    mov si, rtc_strftime_buf
    mov ax, si
    ret

rtc_asctime_str:
    mov si, rtc_asctime_fmt
    call rtc_strftime
    ret

rtc_asctime_fields:
    mov si, rtc_asctime_fmt
    call rtc_strftime_fields
    ret

rtc_get_field:
    push bx
    cmp bx, 0
    jne .do_read
    cmp word [rtc_fields_valid], 0
    jne .have_fields
.do_read:
    call rtc_read_fields
.have_fields:
    mov bx, ax
    shl bx, 1
    mov ax, [rtc_struct_fields + bx]
    pop bx
    ret

rtc_format_timestamp_int:
    mov word [rtc_ts_int_only], 1
    jmp rtc_format_timestamp_common

rtc_format_timestamp:
    mov word [rtc_ts_int_only], 0
rtc_format_timestamp_common:
    push bx
    push cx
    push dx
    push di
    push bp
    cld
    mov [rtc_ts_saved_ax], ax
    mov [rtc_ts_saved_dx], dx
    mov [rtc_ts_off_lo], bx
    mov [rtc_ts_off_hi], cx
    call rtc_ensure_boot_epoch
    mov ax, [rtc_ts_slot_idx]
    inc ax
    and ax, 3
    mov [rtc_ts_slot_idx], ax
    mov bx, 32
    mul bx
    add ax, rtc_timestamp_buf
    mov [rtc_cur_ts_ptr], ax
    mov di, ax
    mov ax, [rtc_ts_saved_dx]
    cwd
    add ax, [rtc_boot_epoch_lo]
    adc dx, [rtc_boot_epoch_hi]
    add ax, [rtc_ts_off_lo]
    adc dx, [rtc_ts_off_hi]
    xor si, si
    mov cx, 10
.ts_div32_lp:
    mov [rtc_div_lo], ax
    mov ax, dx
    xor dx, dx
    div cx
    mov bx, ax
    mov ax, [rtc_div_lo]
    div cx
    add dl, '0'
    push dx
    inc si
    mov dx, bx
    or bx, ax
    jnz .ts_div32_lp
    mov cx, si
.ts_pop_lp:
    pop ax
    stosb
    loop .ts_pop_lp
    cmp word [rtc_ts_int_only], 0
    jne .ts_int_done
    mov bp, di
    mov byte [di], '.'
    inc di
    mov ax, [rtc_ts_saved_ax]
    mov cx, 4
.ts_frac_lp:
    xor dx, dx
    mov bx, 10
    mul bx
    push ax
    mov al, dl
    add al, '0'
    stosb
    pop ax
    loop .ts_frac_lp
    mov byte [di], 0
    dec di
.ts_strip_z:
    mov ax, bp
    inc ax
    cmp di, ax
    jbe .ts_done
    cmp byte [di], '0'
    jne .ts_done
    mov byte [di], 0
    dec di
    jmp .ts_strip_z
.ts_int_done:
    mov byte [di], 0
.ts_done:
    pop bp
    pop di
    pop dx
    pop cx
    pop bx
    mov si, [rtc_cur_ts_ptr]
    mov ax, si
    ret

rtc_fields_valid dw 0
rtc_boot_epoch_valid dw 0
rtc_boot_epoch_lo dw 0
rtc_boot_epoch_hi dw 0
rtc_ts_saved_ax dw 0
rtc_ts_saved_dx dw 0
rtc_ts_off_lo dw 0
rtc_ts_off_hi dw 0
rtc_ts_int_only dw 0
rtc_div_lo dw 0
rtc_div_hi dw 0
rtc_lt_slot_idx dw 0
rtc_cur_lt_ptr dw 0
rtc_ts_slot_idx dw 0
rtc_cur_ts_ptr dw 0
rtc_timestamp_buf times 128 db 0
rtc_struct_fields times 9 dw 0
rtc_localtime_buf times 640 db 0
rtc_strftime_buf times 160 db 0
rtc_mon_days db 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31
rtc_cum_days dw 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334
rtc_sakamoto dw 6, 2, 1, 4, 6, 2, 4, 0, 3, 5, 1, 3
rtc_wday_abbr db 'Mon', 0, 'Tue', 0, 'Wed', 0, 'Thu', 0, 'Fri', 0, 'Sat', 0, 'Sun', 0
rtc_mon_abbr db 'Jan', 0, 'Feb', 0, 'Mar', 0, 'Apr', 0, 'May', 0, 'Jun', 0, 'Jul', 0, 'Aug', 0, 'Sep', 0, 'Oct', 0, 'Nov', 0, 'Dec', 0
rtc_st_prefix db 'time.struct_time(tm_year=', 0
rtc_st_mon db ', tm_mon=', 0
rtc_st_mday db ', tm_mday=', 0
rtc_st_hour db ', tm_hour=', 0
rtc_st_min db ', tm_min=', 0
rtc_st_sec db ', tm_sec=', 0
rtc_st_wday db ', tm_wday=', 0
rtc_st_yday db ', tm_yday=', 0
rtc_st_isdst db ', tm_isdst=0)', 0
rtc_default_fmt db '%H:%M:%S', 0
rtc_asctime_fmt db '%c', 0
