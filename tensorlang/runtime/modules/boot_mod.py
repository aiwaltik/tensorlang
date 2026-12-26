# tensorlang/runtime/modules/boot_mod.py
# Bootloader helper intrinsics for bare-metal 512-byte x86 real-mode boot sectors.

BOOT_DRIVE_ADDR = 0x0500  # First byte of free conventional RAM above BDA (0x0400..0x04FF)


def _is_const_int(val):
    return isinstance(val, int) and not isinstance(val, bool)


def register_module(registry):

    @registry.register('boot', 'begin', 'none', [])
    def gen_boot_begin(ctx, args, is_stmt):
        """
        boot.begin(org: int = 0x7C00) -> None
        Initializes a 512-byte Stage-1 bootloader entry:
        sets ORG, initializes DS/ES/SS=0 and SP=org with interrupts disabled,
        and saves BIOS boot drive (DL) at 0x0000:0x0500.
        """
        org_val = args[0] if (args and _is_const_int(args[0])) else 0x7C00
        ctx.parent.custom_org = org_val
        asm = ctx.parent.asm_code
        asm.append(f"    ; --- boot.begin({hex(org_val)}) ---")
        asm.append("    cli")
        asm.append("    xor ax, ax")
        asm.append("    mov ds, ax")
        asm.append("    mov es, ax")
        asm.append("    mov ss, ax")
        asm.append(f"    mov sp, {hex(org_val & 0xFFFF)}")
        asm.append("    sti")
        asm.append(f"    mov [{hex(BOOT_DRIVE_ADDR)}], dl")
        return 'none'

    @registry.register('boot', 'drive', 'number', [])
    def gen_boot_drive(ctx, args, is_stmt):
        """
        boot.drive() -> int
        Returns the BIOS boot drive number saved by boot.begin() (0x00=floppy A:, 0x80=HDD0).
        """
        asm = ctx.parent.asm_code
        asm.append("    push ds")
        asm.append("    xor ax, ax")
        asm.append("    mov ds, ax")
        asm.append(f"    mov al, [{hex(BOOT_DRIVE_ADDR)}]")
        asm.append("    pop ds")
        asm.append("    xor ah, ah")
        return 'ax'

    @registry.register('boot', 'load', 'number', [])
    def gen_boot_load(ctx, args, is_stmt):
        """
        boot.load(count=16, lba=1, seg=0x2000, off=0x0000, drive=None) -> int
        Resets disk controller and reads sectors via BIOS INT 13h (1.44 MB CHS geometry).
        Computes CHS at compile time when lba is a constant integer.
        Returns 0 on success, or BIOS error code (AH) on failure.
        """
        count_val = args[0] if len(args) >= 1 else 16
        lba_val = args[1] if len(args) >= 2 else 1
        seg_val = args[2] if len(args) >= 3 else 0x2000
        off_val = args[3] if len(args) >= 4 else 0x0000
        drive_arg = args[4] if len(args) >= 5 else None

        asm = ctx.parent.asm_code
        lbl = ctx.parent.get_new_label_id()
        asm.append("    ; --- boot.load ---")

        # Resolve drive into DL
        if drive_arg is None:
            asm.append("    push ds")
            asm.append("    xor ax, ax")
            asm.append("    mov ds, ax")
            asm.append(f"    mov dl, [{hex(BOOT_DRIVE_ADDR)}]")
            asm.append("    pop ds")
        elif _is_const_int(drive_arg):
            asm.append(f"    mov dl, {hex(drive_arg & 0xFF)}")
        else:
            ctx._generate_value_to_reg(drive_arg, 'ax')
            asm.append("    mov dl, al")

        # Save drive in DH? No, INT 13h AH=00h preserves DL on standard BIOSes, save safely on stack
        asm.append("    push dx")
        asm.append("    xor ah, ah")
        asm.append("    int 0x13")
        asm.append("    pop dx")

        # Prepare ES:BX target buffer
        asm.append("    push es")
        if _is_const_int(seg_val):
            asm.append(f"    mov ax, {hex(seg_val & 0xFFFF)}")
        else:
            asm.append("    push dx")
            ctx._generate_value_to_reg(seg_val, 'ax')
            asm.append("    pop dx")
        asm.append("    mov es, ax")

        if _is_const_int(off_val):
            if (off_val & 0xFFFF) == 0:
                asm.append("    xor bx, bx")
            else:
                asm.append(f"    mov bx, {hex(off_val & 0xFFFF)}")
        else:
            asm.append("    push dx")
            ctx._generate_value_to_reg(off_val, 'bx')
            asm.append("    pop dx")

        # Compute CHS (18 sectors/track, 2 heads for 1.44 MB floppy)
        if _is_const_int(lba_val):
            sector = (lba_val % 18) + 1
            tmp = lba_val // 18
            head = tmp % 2
            cyl = tmp // 2
            cx_val = ((cyl & 0xFF) << 8) | (((cyl >> 8) & 0x03) << 6) | (sector & 0x3F)
            asm.append(f"    mov cx, {hex(cx_val)}")
            asm.append(f"    mov dh, {hex(head & 0xFF)}")
        else:
            # Runtime LBA -> CHS (preserves DL and ES:BX)
            asm.append("    push dx")
            asm.append("    push bx")
            ctx._generate_value_to_reg(lba_val, 'ax')
            asm.append("    xor dx, dx")
            asm.append("    mov bx, 18")
            asm.append("    div bx")
            asm.append("    inc dl")
            asm.append("    mov cl, dl")
            asm.append("    xor dx, dx")
            asm.append("    mov bx, 2")
            asm.append("    div bx")
            asm.append("    mov ch, al")
            asm.append("    mov al, ah")
            asm.append("    pop bx")
            asm.append("    pop dx")
            asm.append("    mov dh, al")

        # Set AH=02h, AL=count
        if _is_const_int(count_val):
            asm.append(f"    mov ax, {hex(0x0200 | (count_val & 0xFF))}")
        else:
            asm.append("    push dx")
            asm.append("    push cx")
            ctx._generate_value_to_reg(count_val, 'ax')
            asm.append("    mov ah, 0x02")
            asm.append("    pop cx")
            asm.append("    pop dx")

        asm.append("    int 0x13")
        asm.append("    pop es")
        asm.append(f"    jc boot_load_err_{lbl}")
        asm.append("    xor ax, ax")
        asm.append(f"    jmp boot_load_ok_{lbl}")
        asm.append(f"boot_load_err_{lbl}:")
        asm.append("    mov al, ah")
        asm.append("    xor ah, ah")
        asm.append(f"boot_load_ok_{lbl}:")
        return 'ax'

    @registry.register('boot', 'exec', 'none', [])
    def gen_boot_exec(ctx, args, is_stmt):
        """
        boot.exec(seg: int = 0x2000, off: int = 0x0000) -> None
        Reloads boot drive into DL, sets DS=ES=seg, and far-jumps to seg:off.
        """
        seg_val = args[0] if len(args) >= 1 else 0x2000
        off_val = args[1] if len(args) >= 2 else 0x0000
        asm = ctx.parent.asm_code
        ctx.parent._manual_ds_changed = False
        asm.append("    ; --- boot.exec ---")
        # Pass BIOS boot drive in DL to the loaded kernel
        asm.append("    xor ax, ax")
        asm.append("    mov ds, ax")
        asm.append(f"    mov dl, [{hex(BOOT_DRIVE_ADDR)}]")

        if _is_const_int(seg_val) and _is_const_int(off_val):
            s = seg_val & 0xFFFF
            o = off_val & 0xFFFF
            asm.append(f"    mov ax, {hex(s)}")
            asm.append("    mov ds, ax")
            asm.append("    mov es, ax")
            asm.append(f"    jmp {hex(s)}:{hex(o)}")
        else:
            ctx._generate_value_to_reg(seg_val, 'ax')
            asm.append("    mov ds, ax")
            asm.append("    mov es, ax")
            asm.append("    push ax")
            ctx._generate_value_to_reg(off_val, 'ax')
            asm.append("    push ax")
            asm.append("    retf")
        return 'none'

    @registry.register('boot', 'end', 'none', [])
    def gen_boot_end(ctx, args, is_stmt):
        """
        boot.end() -> None
        Pads the boot sector to 510 bytes and emits the BIOS boot signature 0xAA55.
        """
        if not hasattr(ctx.parent, 'tail_asm_lines') or ctx.parent.tail_asm_lines is None:
            ctx.parent.tail_asm_lines = []
        ctx.parent.tail_asm_lines.append("times 510 - ($ - $$) db 0")
        ctx.parent.tail_asm_lines.append("dw 0xaa55")
        return 'none'
