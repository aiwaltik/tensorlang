# tensorlang/runtime/modules/cpu_pkg/regs_ctrl.py

def register_regs_ctrl(registry):
    """Registers CPU power/interrupt control, segment/pointer registers, reboot, and TSC functions."""
    @registry.register('cpu', 'cli', 'none', [])
    def gen_cpu_cli(ctx, args, is_stmt):
        """
        cpu.cli() -> None
        Описание: Запрещает маскируемые аппаратные прерывания процессора (сбрасывает флаг IF инструкцией CLI).
        Возвращает: None.
        Пример:
          cpu.cli()
        """
        ctx.parent.asm_code.append("    cli")
        return 'none'

    @registry.register('cpu', 'sti', 'none', [])
    def gen_cpu_sti(ctx, args, is_stmt):
        """
        cpu.sti() -> None
        Описание: Разрешает маскируемые аппаратные прерывания процессора (устанавливает флаг IF инструкцией STI).
        Возвращает: None.
        Пример:
          cpu.sti()
        """
        ctx.parent.asm_code.append("    sti")
        return 'none'

    @registry.register('cpu', 'hlt', 'none', [])
    def gen_cpu_hlt(ctx, args, is_stmt):
        """
        cpu.hlt() -> None
        Описание: Останавливает выполнение инструкций процессора и переводит его в энергосберегающий режим до прихода следующего аппаратного прерывания (инструкция HLT).
        Возвращает: None.
        Пример:
          cpu.hlt()
        """
        ctx.parent.asm_code.append("    hlt")
        return 'none'

    @registry.register('cpu', 'nop', 'none', [])
    def gen_cpu_nop(ctx, args, is_stmt):
        """
        cpu.nop() -> None
        Описание: Выполняет пустую однобайтовую инструкцию процессора (NOP, 0x90) без изменения регистров и флагов.
        Возвращает: None.
        Пример:
          cpu.nop()
        """
        ctx.parent.asm_code.append("    nop")
        return 'none'

    @registry.register('cpu', 'pause', 'none', [])
    def gen_cpu_pause(ctx, args, is_stmt):
        """
        cpu.pause() -> None
        Описание: Подсказка процессору для циклов активного ожидания и спин-блокировок (инструкция PAUSE / F3 90). Снижает энергопотребление и предотвращает сброс конвейера.
        Возвращает: None.
        Пример:
          cpu.pause()
        """
        ctx.parent.asm_code.append("    pause")
        return 'none'

    @registry.register('cpu', 'irq_save', 'number', [])
    def gen_cpu_irq_save(ctx, args, is_stmt):
        """
        cpu.irq_save() -> int
        Описание: Сохраняет текущее значение регистра флагов FLAGS и атомарно запрещает прерывания (PUSHF + POP AX + CLI). Используется при входе в критическую секцию.
        Возвращает: int — сохранённое 16-битное значение регистра FLAGS.
        Пример:
          saved = cpu.irq_save()
          cpu.irq_restore(saved)
        """
        ctx.parent.asm_code.extend(["    pushf", "    pop ax", "    cli"])
        return 'ax'

    @registry.register('cpu', 'irq_restore', 'none', [])
    def gen_cpu_irq_restore(ctx, args, is_stmt):
        """
        cpu.irq_restore(flags: int) -> None
        Описание: Восстанавливает ранее сохранённое значение регистра флагов FLAGS (PUSH AX + POPF), возвращая прежнее состояние флага разрешения прерываний IF.
        Параметры:
          - flags: int: Значение регистра FLAGS, полученное из cpu.irq_save().
        Возвращает: None.
        Пример:
          cpu.irq_restore(saved_flags)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.extend(["    push ax", "    popf"])
        return 'none'

    @registry.register('cpu', 'cs', 'number', [])
    @registry.register('cpu', 'get_cs', 'number', [])
    def gen_cpu_cs(ctx, args, is_stmt):
        """
        cpu.cs() -> int
        Описание: Возвращает текущее 16-битное значение сегментного регистра кода CS.
        Возвращает: int — сегмент кода CS.
        Пример:
          code_seg = cpu.cs()
        """
        ctx.parent.asm_code.append("    mov ax, cs")
        return 'ax'

    @registry.register('cpu', 'ds', 'number', [])
    @registry.register('cpu', 'get_ds', 'number', [])
    def gen_cpu_ds(ctx, args, is_stmt):
        """
        cpu.ds() -> int
        Описание: Возвращает текущее 16-битное значение сегментного регистра данных DS.
        Возвращает: int — сегмент данных DS.
        Пример:
          data_seg = cpu.ds()
        """
        ctx.parent.asm_code.append("    mov ax, ds")
        return 'ax'

    @registry.register('cpu', 'es', 'number', [])
    @registry.register('cpu', 'get_es', 'number', [])
    def gen_cpu_es(ctx, args, is_stmt):
        """
        cpu.es() -> int
        Описание: Возвращает текущее 16-битное значение дополнительного сегментного регистра ES.
        Возвращает: int — сегмент ES.
        Пример:
          extra_seg = cpu.es()
        """
        ctx.parent.asm_code.append("    mov ax, es")
        return 'ax'

    @registry.register('cpu', 'ss', 'number', [])
    @registry.register('cpu', 'get_ss', 'number', [])
    def gen_cpu_ss(ctx, args, is_stmt):
        """
        cpu.ss() -> int
        Описание: Возвращает текущее 16-битное значение сегментного регистра стека SS.
        Возвращает: int — сегмент стека SS.
        Пример:
          stack_seg = cpu.ss()
        """
        ctx.parent.asm_code.append("    mov ax, ss")
        return 'ax'

    @registry.register('cpu', 'sp', 'number', [])
    @registry.register('cpu', 'get_sp', 'number', [])
    def gen_cpu_sp(ctx, args, is_stmt):
        """
        cpu.sp() -> int
        Описание: Возвращает текущее 16-битное значение указателя вершины стека SP.
        Возвращает: int — смещение вершины стека SP.
        Пример:
          stack_ptr = cpu.sp()
        """
        ctx.parent.asm_code.append("    mov ax, sp")
        return 'ax'

    @registry.register('cpu', 'bp', 'number', [])
    @registry.register('cpu', 'get_bp', 'number', [])
    def gen_cpu_bp(ctx, args, is_stmt):
        """
        cpu.bp() -> int
        Описание: Возвращает текущее 16-битное значение базового указателя кадра стека BP.
        Возвращает: int — значение регистра BP.
        Пример:
          frame_ptr = cpu.bp()
        """
        ctx.parent.asm_code.append("    mov ax, bp")
        return 'ax'

    @registry.register('cpu', 'flags', 'number', [])
    @registry.register('cpu', 'get_flags', 'number', [])
    def gen_cpu_flags(ctx, args, is_stmt):
        """
        cpu.flags() -> int
        Описание: Возвращает текущее 16-битное значение регистра флагов процессора FLAGS (без изменения флагов).
        Возвращает: int — 16-битное слово регистра FLAGS.
        Пример:
          fl = cpu.flags()
        """
        ctx.parent.asm_code.extend(["    pushf", "    pop ax"])
        return 'ax'

    @registry.register('cpu', 'fs', 'number', [])
    @registry.register('cpu', 'get_fs', 'number', [])
    def gen_cpu_fs(ctx, args, is_stmt):
        """
        cpu.fs() -> int
        Описание: Возвращает текущее 16-битное значение дополнительного сегментного регистра FS (i386+).
        Возвращает: int — сегмент FS.
        """
        ctx.parent.asm_code.append("    mov ax, fs")
        return 'ax'

    @registry.register('cpu', 'gs', 'number', [])
    @registry.register('cpu', 'get_gs', 'number', [])
    def gen_cpu_gs(ctx, args, is_stmt):
        """
        cpu.gs() -> int
        Описание: Возвращает текущее 16-битное значение дополнительного сегментного регистра GS (i386+).
        Возвращает: int — сегмент GS.
        """
        ctx.parent.asm_code.append("    mov ax, gs")
        return 'ax'

    @registry.register('cpu', 'set_ds', 'none', [])
    def gen_cpu_set_ds(ctx, args, is_stmt):
        """
        cpu.set_ds(seg: int) -> None
        Описание: Загружает новое 16-битное значение в сегментный регистр данных DS (MOV AX, seg; MOV DS, AX).
        Параметры:
          - seg: int: 16-битный адрес сегмента данных (например, 0x0000 в загрузчике или 0x1000 в ядре).
        Возвращает: None.
        Пример:
          cpu.set_ds(0)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    mov ds, ax")
        if isinstance(args[0], int) and not isinstance(args[0], bool):
            ctx.parent._manual_ds_changed = (args[0] & 0xFFFF) != 0
        else:
            ctx.parent._manual_ds_changed = False
        return 'none'

    @registry.register('cpu', 'set_es', 'none', [])
    def gen_cpu_set_es(ctx, args, is_stmt):
        """
        cpu.set_es(seg: int) -> None
        Описание: Загружает новое 16-битное значение в дополнительный сегментный регистр ES (MOV AX, seg; MOV ES, AX).
        Параметры:
          - seg: int: 16-битный адрес сегмента (например, 0xB800 для текстовой видеопамяти).
        Возвращает: None.
        Пример:
          cpu.set_es(0)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    mov es, ax")
        return 'none'

    @registry.register('cpu', 'set_fs', 'none', [])
    def gen_cpu_set_fs(ctx, args, is_stmt):
        """
        cpu.set_fs(seg: int) -> None
        Описание: Загружает 16-битный адрес сегмента в дополнительный сегментный регистр FS (i386+).
        Параметры:
          - seg: int: 16-битный адрес сегмента (например, 0x2000).
        Возвращает: None.
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    mov fs, ax")
        return 'none'

    @registry.register('cpu', 'set_gs', 'none', [])
    def gen_cpu_set_gs(ctx, args, is_stmt):
        """
        cpu.set_gs(seg: int) -> None
        Описание: Загружает 16-битный адрес сегмента в дополнительный сегментный регистр GS (i386+).
        Параметры:
          - seg: int: 16-битный адрес сегмента (например, 0x1000).
        Возвращает: None.
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    mov gs, ax")
        return 'none'

    @registry.register('cpu', 'set_ss', 'none', [])
    def gen_cpu_set_ss(ctx, args, is_stmt):
        """
        cpu.set_ss(seg: int, sp: int = ...) -> None
        Описание: Устанавливает сегмент стека SS (и при передаче второго аргумента — указатель вершины стека SP).
        Параметры:
          - seg: int: 16-битный сегмент стека (например, 0x0000).
          - sp: int (необязательный): Начальное смещение вершины стека (например, 0x7C00 для загрузчика).
        Возвращает: None.
        Пример:
          cpu.set_ss(0)
          cpu.set_sp(0x7C00)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    mov ss, ax")
        if len(args) >= 2:
            if (
                getattr(ctx.parent, 'opt_level', 0) >= 1
                and isinstance(args[1], int)
                and not isinstance(args[1], bool)
            ):
                ctx.parent.asm_code.append(f"    mov sp, {hex(args[1] & 0xFFFF)}")
            else:
                ctx._generate_value_to_reg(args[1], 'ax')
                ctx.parent.asm_code.append("    mov sp, ax")
        return 'none'

    @registry.register('cpu', 'set_sp', 'none', [])
    def gen_cpu_set_sp(ctx, args, is_stmt):
        """
        cpu.set_sp(sp: int) -> None
        Описание: Устанавливает 16-битный указатель вершины стека SP (MOV SP, sp).
        Параметры:
          - sp: int: Смещение вершины стека (например, 0x7C00 в загрузчике или 0xFFFE в ядре).
        Возвращает: None.
        Пример:
          cpu.set_sp(0x7C00)
        """
        if isinstance(args[0], int):
            ctx.parent.asm_code.append(f"    mov sp, {hex(args[0] & 0xFFFF)}")
        else:
            ctx._generate_value_to_reg(args[0], 'ax')
            ctx.parent.asm_code.append("    mov sp, ax")
        return 'none'

    @registry.register('cpu', 'org', 'none', [])
    def gen_cpu_org(ctx, args, is_stmt):
        """
        cpu.org(addr: int) -> None
        Описание: Задаёт базовое смещение бинарного образа ([ORG addr]) и переводит генератор кода в режим чистого образа (без стандартного заголовка ядра и неиспользуемых таблиц). Используется для создания MBR-загрузчиков (0x7C00).
        Параметры:
          - addr: int: Базовый адрес размещения кода в памяти (например, 0x7C00 для загрузчика BIOS).
        Возвращает: None.
        Пример:
          cpu.org(0x7C00)
        """
        org_val = args[0] if isinstance(args[0], int) else 0x7C00
        ctx.parent.custom_org = org_val
        return 'none'

    @registry.register('cpu', 'kernel_entry', 'none', [])
    def gen_cpu_kernel_entry(ctx, args, is_stmt):
        """
        cpu.kernel_entry() -> None
        Описание: Декларативная директива точки входа ядра ОС. Переводит генератор кода в режим ядра.
        Возвращает: None.
        Пример:
          cpu.kernel_entry()
        """
        ctx.parent.is_kernel = True
        ctx.parent.explicit_kernel_entry = True
        return 'none'

    @registry.register('cpu', 'ram_vars', 'none', [])
    def gen_cpu_ram_vars(ctx, args, is_stmt):
        """
        cpu.ram_vars(base_addr: int) -> None
        Описание: Размещает скалярные переменные (var_N) в свободной ОЗУ через директивы EQU начиная с base_addr (в режиме cpu.org), не занимая байты бинарного сектора.
        Параметры:
          - base_addr: int: Базовый адрес в сегменте DS для переменных (например, 0x6800).
        Возвращает: None.
        Пример:
          cpu.ram_vars(0x6800)
        """
        if args and isinstance(args[0], int) and not isinstance(args[0], bool):
            ctx.parent.ram_vars_base = args[0] & 0xFFFF
        return 'none'

    @registry.register('cpu', 'far_jmp', 'none', [])
    def gen_cpu_far_jmp(ctx, args, is_stmt):
        """
        cpu.far_jmp(seg: int, off: int) -> None
        Описание: Выполняет прямой межсегментный переход (JMP seg:off) с одновременной перезагрузкой регистров CS и IP. Используется в загрузчике для передачи управления загруженному ядру ОС.
        Параметры:
          - seg: int: Целевой сегмент кода CS (например, 0x1000).
          - off: int: Целевое смещение точки входа IP (например, 0x0000).
        Возвращает: None.
        Пример:
          cpu.far_jmp(0x1000, 0x0000)
        """
        ctx.parent._manual_ds_changed = False
        if isinstance(args[0], int) and isinstance(args[1], int):
            ctx.parent.asm_code.append(f"    jmp {hex(args[0])}:{hex(args[1])}")
        else:
            ctx._generate_value_to_reg(args[0], 'ax')
            ctx.parent.asm_code.append("    push ax")
            ctx._generate_value_to_reg(args[1], 'ax')
            ctx.parent.asm_code.extend(["    push ax", "    retf"])
        return 'none'

    @registry.register('cpu', 'pad_to', 'none', [])
    def gen_cpu_pad_to(ctx, args, is_stmt):
        """
        cpu.pad_to(offset: int, fill: int = 0) -> None
        Описание: Дополняет конец бинарного образа (после всех процедур и строковых констант) байтом fill до точного размера offset байт (генерирует директиву NASM times offset - ($ - $$) db fill).
        Параметры:
          - offset: int: Целевое смещение в байтах от начала образа (например, 510 для сектора MBR перед сигнатурой 0xAA55).
          - fill: int = 0: Байт заполнения пустого пространства (по умолчанию 0).
        Возвращает: None.
        Пример:
          cpu.pad_to(510, 0)
          cpu.db16(0xAA55)
        """
        offset_val = args[0] if isinstance(args[0], int) else 510
        fill_val = args[1] if (len(args) >= 2 and isinstance(args[1], int)) else 0
        if not hasattr(ctx.parent, 'tail_asm_lines') or ctx.parent.tail_asm_lines is None:
            ctx.parent.tail_asm_lines = []
        ctx.parent.tail_asm_lines.append(f"times {offset_val} - ($ - $$) db {fill_val}")
        return 'none'

    @registry.register('cpu', 'db8', 'none', [])
    def gen_cpu_db8(ctx, args, is_stmt):
        """
        cpu.db8(val: int) -> None
        Описание: Записывает сырой 8-битный байт (директива NASM db val) непосредственно в бинарный образ.
        Параметры:
          - val: int: Значение байта (0..255).
        Возвращает: None.
        Пример:
          cpu.db8(0x55)
          cpu.db8(0xAA)
        """
        val = args[0] if isinstance(args[0], int) else 0
        tail = getattr(ctx.parent, 'tail_asm_lines', None)
        if tail is not None and len(tail) > 0:
            tail.append(f"db {hex(val & 0xFF)}")
        else:
            ctx.parent.asm_code.append(f"    db {hex(val & 0xFF)}")
        return 'none'

    @registry.register('cpu', 'db16', 'none', [])
    def gen_cpu_db16(ctx, args, is_stmt):
        """
        cpu.db16(val: int) -> None
        Описание: Записывает сырое 16-битное слово в формате Little-Endian (директива NASM dw val) в бинарный образ. После cpu.pad_to(510, 0) используется для записи загрузочной сигнатуры MBR 0xAA55.
        Параметры:
          - val: int: 16-битное слово (например, 0xAA55).
        Возвращает: None.
        Пример:
          cpu.pad_to(510, 0)
          cpu.db16(0xAA55)
        """
        val = args[0] if isinstance(args[0], int) else 0
        tail = getattr(ctx.parent, 'tail_asm_lines', None)
        if tail is not None and len(tail) > 0:
            tail.append(f"dw {hex(val & 0xFFFF)}")
        else:
            ctx.parent.asm_code.append(f"    dw {hex(val & 0xFFFF)}")
        return 'none'

    @registry.register('cpu', 'reboot', 'none', [])
    def gen_cpu_reboot(ctx, args, is_stmt):
        """
        cpu.reboot() -> None
        Описание: Выполняет аппаратную перезагрузку компьютера импульсом сброса процессора через контроллер клавиатуры 8042 (запись 0xFE в порт 0x64).
        Возвращает: None.
        Пример:
          cpu.reboot()
        """
        ctx.parent.asm_code.extend(["    mov al, 0xFE", "    out 0x64, al", "    jmp $"])
        return 'none'

    @registry.register('cpu', 'rdtsc_lo', 'number', [])
    def gen_cpu_rdtsc_lo(ctx, args, is_stmt):
        """
        cpu.rdtsc_lo() -> int
        Описание: Считывает аппаратный счётчик тактов процессора (инструкция RDTSC) и возвращает младшие 16 бит (биты 0..15).
        Возвращает: int — младшие 16 бит счётчика тактов TSC.
        Пример:
          t0 = cpu.rdtsc_lo()
        """
        ctx.parent.asm_code.extend(["    push edx", "    rdtsc", "    pop edx"])
        return 'ax'

    @registry.register('cpu', 'rdtsc_hi', 'number', [])
    def gen_cpu_rdtsc_hi(ctx, args, is_stmt):
        """
        cpu.rdtsc_hi() -> int
        Описание: Считывает аппаратный счётчик тактов процессора (инструкция RDTSC) и возвращает биты 16..31 (EAX >> 16).
        Возвращает: int — старшие 16 бит 32-битной части счётчика тактов TSC.
        Пример:
          hi = cpu.rdtsc_hi()
        """
        ctx.parent.asm_code.extend(["    push edx", "    rdtsc", "    shr eax, 16", "    pop edx"])
        return 'ax'
