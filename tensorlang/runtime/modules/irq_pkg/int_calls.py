# tensorlang/runtime/modules/irq_pkg/int_calls.py


def register_int_calls(registry):
    """Registers software interrupt call handlers and output register/flag getters on 'irq'."""

    @registry.register('irq', 'int86', 'number', [])
    def gen_irq_int86(ctx, args, is_stmt):
        """
        irq.int86(vec: int, ax: int = 0, bx: int = 0, cx: int = 0, dx: int = 0) -> int
        Описание: Вызывает программное прерывание x86 (инструкция INT vec) с передачей входных 16-битных регистров AX, BX, CX, DX. Выходные регистры и флаги сохраняются для чтения через irq.ax(), irq.bx(), irq.cx(), irq.dx(), irq.cf(), irq.zf().
        Параметры:
          - vec: int: Номер вектора прерывания (например, 0x10 — видео BIOS, 0x13 — диск, 0x16 — клавиатура).
          - ax: int = 0: Входное значение регистра AX (AH:AL).
          - bx: int = 0: Входное значение регистра BX (BH:BL).
          - cx: int = 0: Входное значение регистра CX (CH:CL).
          - dx: int = 0: Входное значение регистра DX (DH:DL).
        Возвращает: int — выходное 16-битное значение регистра AX после возврата из прерывания.
        Пример:
          irq.int86(0x10, 0x0003, 0, 0, 0)  # Видеорежим 80x25
        """
        a_ax = args[1] if len(args) >= 2 else 0
        a_bx = args[2] if len(args) >= 3 else 0
        a_cx = args[3] if len(args) >= 4 else 0
        a_dx = args[4] if len(args) >= 5 else 0
        if getattr(ctx.parent, 'custom_org', None) is not None and isinstance(args[0], int):
            reg_pairs = [('ax', a_ax), ('bx', a_bx), ('cx', a_cx), ('dx', a_dx)]
            dyn_regs = []
            for r_name, val in reg_pairs:
                if not isinstance(val, int):
                    ctx._generate_value_to_reg(val, 'ax')
                    ctx.parent.asm_code.append("    push ax")
                    dyn_regs.append(r_name)
            for r_name in reversed(dyn_regs):
                ctx.parent.asm_code.append(f"    pop {r_name}")
            for r_name, val in reg_pairs:
                if isinstance(val, int):
                    v16 = val & 0xFFFF
                    if v16 == 0:
                        ctx.parent.asm_code.append(f"    xor {r_name}, {r_name}")
                    else:
                        ctx.parent.asm_code.append(f"    mov {r_name}, {v16}")
            ctx.parent.asm_code.append(f"    int {hex(args[0] & 0xFF)}")
            return "ax"
        ctx.parent.used_functions.add('sys_int86')
        vals = [args[0], a_ax, a_bx, a_cx, a_dx]
        for val in vals:
            ctx._generate_value_to_reg(val, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop word [irq_in_dx]",
            "    pop word [irq_in_cx]",
            "    pop word [irq_in_bx]",
            "    pop word [irq_in_ax]",
            "    pop ax",
            "    mov [irq_vec_num], al",
            "    call sys_int86_proc",
        ])
        return "ax"

    @registry.register('irq', 'int86x', 'number', [])
    def gen_irq_int86x(ctx, args, is_stmt):
        """
        irq.int86x(vec: int, ax: int, bx: int, cx: int, dx: int, es: int, di: int = 0) -> int
        Описание: Вызывает программное прерывание x86 (INT vec) с дополнительной установкой сегментного регистра ES и индексного регистра DI. Необходима для дисковых сервисов BIOS (INT 13h, буфер ES:BX) и блочных операций.
        Параметры:
          - vec: int: Номер вектора прерывания (например, 0x13).
          - ax: int: Входное значение регистра AX (например, (0x02 << 8) | count).
          - bx: int: Входное значение регистра BX (например, смещение буфера).
          - cx: int: Входное значение регистра CX (дорожка CH и сектор CL).
          - dx: int: Входное значение регистра DX (головка DH и диск DL).
          - es: int: Входное значение сегментного регистра ES (сегмент буфера).
          - di: int = 0: Входное значение регистра DI (по умолчанию 0).
        Возвращает: int — выходное 16-битное значение регистра AX.
        Пример:
          irq.int86x(0x13, 0x0201, 0x0000, 0x0002, 0x0000, 0x1000, 0)
        """
        a_ax = args[1] if len(args) >= 2 else 0
        a_bx = args[2] if len(args) >= 3 else 0
        a_cx = args[3] if len(args) >= 4 else 0
        a_dx = args[4] if len(args) >= 5 else 0
        a_es = args[5] if len(args) >= 6 else 0
        a_di = args[6] if len(args) >= 7 else 0
        if getattr(ctx.parent, 'custom_org', None) is not None and isinstance(args[0], int):
            for val in (a_ax, a_bx, a_cx, a_dx, a_es, a_di):
                ctx._generate_value_to_reg(val, 'ax')
                ctx.parent.asm_code.append("    push ax")
            ctx.parent.asm_code.extend([
                "    push es",
                "    push di",
                "    mov bp, sp",
                "    mov di, [bp + 4]",
                "    mov es, [bp + 6]",
                "    mov dx, [bp + 8]",
                "    mov cx, [bp + 10]",
                "    mov bx, [bp + 12]",
                "    mov ax, [bp + 14]",
                f"    int {hex(args[0] & 0xFF)}",
                "    pop di",
                "    pop es",
                "    add sp, 12",
            ])
            return "ax"
        ctx.parent.used_functions.add('sys_int86')
        vals = [args[0], a_ax, a_bx, a_cx, a_dx, a_es, a_di]
        for val in vals:
            ctx._generate_value_to_reg(val, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop word [irq_in_di]",
            "    pop word [irq_in_es]",
            "    pop word [irq_in_dx]",
            "    pop word [irq_in_cx]",
            "    pop word [irq_in_bx]",
            "    pop word [irq_in_ax]",
            "    pop ax",
            "    mov [irq_vec_num], al",
            "    mov word [irq_in_si], 0",
            "    call sys_int86x_proc",
        ])
        return "ax"

    @registry.register('irq', 'ax', 'number', ['sys_int86'])
    def gen_irq_ax(ctx, args, is_stmt):
        """
        irq.ax() -> int
        Описание: Возвращает выходное значение регистра AX после вызова irq.int86/int86x или входное значение AX задачи внутри обработчика @irq.handler.
        Возвращает: int — 16-битное значение регистра AX.
        Пример:
          val_ax = irq.ax()
        """
        ctx.parent.asm_code.append("    mov ax, [cs:irq_out_ax]")
        return "ax"

    @registry.register('irq', 'bx', 'number', ['sys_int86'])
    def gen_irq_bx(ctx, args, is_stmt):
        """
        irq.bx() -> int
        Описание: Возвращает выходное значение регистра BX после вызова irq.int86/int86x или входное значение BX внутри обработчика @irq.handler.
        Возвращает: int — 16-битное значение регистра BX.
        Пример:
          val_bx = irq.bx()
        """
        ctx.parent.asm_code.append("    mov ax, [cs:irq_out_bx]")
        return "ax"

    @registry.register('irq', 'cx', 'number', ['sys_int86'])
    def gen_irq_cx(ctx, args, is_stmt):
        """
        irq.cx() -> int
        Описание: Возвращает выходное значение регистра CX после вызова irq.int86/int86x или входное значение CX внутри обработчика @irq.handler.
        Возвращает: int — 16-битное значение регистра CX.
        Пример:
          val_cx = irq.cx()
        """
        ctx.parent.asm_code.append("    mov ax, [cs:irq_out_cx]")
        return "ax"

    @registry.register('irq', 'dx', 'number', ['sys_int86'])
    def gen_irq_dx(ctx, args, is_stmt):
        """
        irq.dx() -> int
        Описание: Возвращает выходное значение регистра DX после вызова irq.int86/int86x или входное значение DX внутри обработчика @irq.handler.
        Возвращает: int — 16-битное значение регистра DX.
        Пример:
          val_dx = irq.dx()
        """
        ctx.parent.asm_code.append("    mov ax, [cs:irq_out_dx]")
        return "ax"

    @registry.register('irq', 'si', 'number', ['sys_int86'])
    def gen_irq_si(ctx, args, is_stmt):
        """
        irq.si() -> int
        Описание: Возвращает выходное значение индексного регистра SI после вызова прерывания или входа в ISR.
        Возвращает: int — 16-битное значение регистра SI.
        Пример:
          val_si = irq.si()
        """
        ctx.parent.asm_code.append("    mov ax, [cs:irq_out_si]")
        return "ax"

    @registry.register('irq', 'di', 'number', ['sys_int86'])
    def gen_irq_di(ctx, args, is_stmt):
        """
        irq.di() -> int
        Описание: Возвращает выходное значение индексного регистра DI после вызова прерывания или входа в ISR.
        Возвращает: int — 16-битное значение регистра DI.
        Пример:
          val_di = irq.di()
        """
        ctx.parent.asm_code.append("    mov ax, [cs:irq_out_di]")
        return "ax"

    @registry.register('irq', 'es', 'number', ['sys_int86'])
    def gen_irq_es(ctx, args, is_stmt):
        """
        irq.es() -> int
        Описание: Возвращает выходное значение сегментного регистра ES после вызова прерывания.
        Возвращает: int — 16-битное значение регистра ES.
        Пример:
          val_es = irq.es()
        """
        ctx.parent.asm_code.append("    mov ax, [cs:irq_out_es]")
        return "ax"

    @registry.register('irq', 'flags', 'number', ['sys_int86'])
    def gen_irq_flags(ctx, args, is_stmt):
        """
        irq.flags() -> int
        Описание: Возвращает 16-битное слово регистра флагов процессора FLAGS после вызова прерывания.
        Возвращает: int — 16-битное значение FLAGS.
        Пример:
          fl = irq.flags()
        """
        ctx.parent.asm_code.append("    mov ax, [cs:irq_out_flags]")
        return "ax"

    @registry.register('irq', 'cf', 'bool', ['sys_int86'])
    def gen_irq_cf(ctx, args, is_stmt):
        """
        irq.cf() -> int
        Описание: Возвращает состояние флага переноса Carry Flag (бит 0 FLAGS) после вызова прерывания BIOS. В сервисах BIOS CF=1 означает ошибку выполнения, CF=0 — успех.
        Возвращает: int — 1 (флаг CF установлен) или 0 (флаг CF сброшен).
        Пример:
          if irq.cf() == 0:
        """
        ctx.parent.asm_code.extend([
            "    mov ax, [cs:irq_out_flags]",
            "    and ax, 1",
        ])
        return "ax"

    @registry.register('irq', 'zf', 'bool', ['sys_int86'])
    def gen_irq_zf(ctx, args, is_stmt):
        """
        irq.zf() -> int
        Описание: Возвращает состояние флага нуля Zero Flag (бит 6 FLAGS) после вызова прерывания BIOS (например, при проверке буфера клавиатуры INT 16h, AH=0x01: ZF=1 означает пустой буфер).
        Возвращает: int — 1 (флаг ZF установлен) или 0 (флаг ZF сброшен).
        Пример:
          if irq.zf() == 0:
        """
        ctx.parent.asm_code.extend([
            "    mov ax, [cs:irq_out_flags]",
            "    shr ax, 6",
            "    and ax, 1",
        ])
        return "ax"

    @registry.register('irq', 'syscall', 'number', [])
    def gen_irq_syscall(ctx, args, is_stmt):
        """
        irq.syscall(sys_num: int, bx: int = 0, cx: int = 0, dx: int = 0) -> int
        Описание: Выполняет быстрый системный вызов ядра ОС через вектор INT 0x80 с передачей номера вызова в AX и аргументов в BX, CX, DX.
        Параметры:
          - sys_num: int: Номер системного вызова в регистре AX.
          - bx: int = 0: Первый аргумент в регистре BX.
          - cx: int = 0: Второй аргумент в регистре CX.
          - dx: int = 0: Третий аргумент в регистре DX.
        Возвращает: int — 16-битный результат вызова в регистре AX.
        Пример:
          res = irq.syscall(1, bx, cx, dx)
        """
        sys_num = args[0] if len(args) >= 1 else 0
        a_bx = args[1] if len(args) >= 2 else 0
        a_cx = args[2] if len(args) >= 3 else 0
        a_dx = args[3] if len(args) >= 4 else 0
        reg_pairs = [('ax', sys_num), ('bx', a_bx), ('cx', a_cx), ('dx', a_dx)]
        dyn_regs = []
        for r_name, val in reg_pairs:
            if not isinstance(val, int):
                ctx._generate_value_to_reg(val, 'ax')
                ctx.parent.asm_code.append("    push ax")
                dyn_regs.append(r_name)
        for r_name in reversed(dyn_regs):
            ctx.parent.asm_code.append(f"    pop {r_name}")
        for r_name, val in reg_pairs:
            if isinstance(val, int):
                v16 = val & 0xFFFF
                if v16 == 0:
                    ctx.parent.asm_code.append(f"    xor {r_name}, {r_name}")
                else:
                    ctx.parent.asm_code.append(f"    mov {r_name}, {v16}")
        ctx.parent.asm_code.append("    int 0x80")
        return "ax"

