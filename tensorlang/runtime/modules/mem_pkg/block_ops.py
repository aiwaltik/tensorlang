# tensorlang/runtime/modules/mem_pkg/block_ops.py


def register_block_ops(registry):
    """Регистрирует блочные операции работы с физической памятью (mem)."""

    @registry.register('mem', 'copy', 'none', ['sys_mem_block'])
    @registry.register('mem', 'copy_far', 'none', ['sys_mem_block'])
    def gen_mem_copy(ctx, args, is_stmt):
        """
        mem.copy(dst_seg: int, dst_off: int, src_seg: int, src_off: int, count: int) -> None
        Описание: Побайтово копирует блок памяти длиной count байт из источника src_seg:src_off в приёмник dst_seg:dst_off (инструкция REP MOVSB).
        Параметры:
          - dst_seg: int: Сегмент назначения.
          - dst_off: int: Смещение назначения.
          - src_seg: int: Сегмент источника.
          - src_off: int: Смещение источника.
          - count: int: Количество копируемых байт.
        Возвращает: None.
        Пример:
          mem.copy(0xA000, 0, backbuf_seg, 0, 64000)
        """
        ctx.parent.used_functions.add('sys_mem_block')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[4], 'cx')
        ctx.parent.asm_code.extend([
            "    pop si",
            "    pop dx",
            "    pop di",
            "    pop bx",
            "    call sys_mem_copy_proc"
        ])
        return "none"

    @registry.register('mem', 'fill', 'none', ['sys_mem_block'])
    def gen_mem_fill(ctx, args, is_stmt):
        """
        mem.fill(seg: int, off: int, val: int, count: int) -> None
        Описание: Заполняет непрерывный блок физической памяти seg:off длиной count байт значением байта val (инструкция REP STOSB).
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти.
          - off: int: Начальное смещение в сегменте.
          - val: int: Байт заполнения (0..255).
          - count: int: Количество заполняемых байт.
        Возвращает: None.
        Пример:
          mem.fill(0xA000, 0, 0, 64000)  # Очистка экрана VGA 320x200
        """
        ctx.parent.used_functions.add('sys_mem_block')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'cx')
        ctx.parent.asm_code.extend([
            "    pop ax",
            "    pop di",
            "    pop bx",
            "    call sys_mem_fill_proc"
        ])
        return "none"

    @registry.register('mem', 'fill16', 'none', [])
    def gen_mem_fill16(ctx, args, is_stmt):
        """
        mem.fill16(seg: int, off: int, word_val: int, word_count: int) -> None
        Описание: Быстро заполняет блок памяти seg:off 16-битными словами word_val в количестве word_count штук (2 * word_count байт, инструкция REP STOSW). Идеально подходит для заливки текстовой видеопамяти 0xB800.
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти (например, 0xB800).
          - off: int: Начальное смещение в байтах.
          - word_val: int: 16-битное слово заполнения (например, (attr << 8) | char).
          - word_count: int: Количество записываемых 16-битных слов (например, 2000 для экрана 80x25).
        Возвращает: None.
        Пример:
          mem.fill16(0xB800, 0, cpu.hl(0x1F, 32), 2000)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'cx')
        ctx.parent.asm_code.extend([
            "    pop ax",
            "    pop dx",
            "    pop bx",
            "    push es",
            "    push di",
            "    mov es, bx",
            "    mov di, dx",
            "    cld",
            "    rep stosw",
            "    pop di",
            "    pop es"
        ])
        return "none"

    @registry.register('mem', 'copy16', 'none', [])
    def gen_mem_copy16(ctx, args, is_stmt):
        """
        mem.copy16(dst_seg: int, dst_off: int, src_seg: int, src_off: int, word_count: int) -> None
        Описание: Быстро копирует word_count 16-битных слов (2 * word_count байт) из src_seg:src_off в dst_seg:dst_off инлайновой инструкцией REP MOVSW (без внешней подпрограммы).
        Параметры:
          - dst_seg: int: Сегмент назначения (ES).
          - dst_off: int: Смещение назначения (DI).
          - src_seg: int: Сегмент источника (DS).
          - src_off: int: Смещение источника (SI).
          - word_count: int: Количество копируемых 16-битных слов (например, 32000 для 320x200).
        Возвращает: None.
        Пример:
          mem.copy16(0xA000, 0, 0x1000, 0, 32000)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[4], 'cx')
        ctx.parent.asm_code.extend([
            "    pop ax",
            "    pop dx",
            "    pop bx",
            "    pop si",
            "    push ds",
            "    push es",
            "    push di",
            "    mov es, si",
            "    mov di, bx",
            "    mov ds, dx",
            "    mov si, ax",
            "    cld",
            "    rep movsw",
            "    pop di",
            "    pop es",
            "    pop ds",
        ])
        return "none"

    @registry.register('mem', 'compare', 'number', ['sys_mem_block'])
    def gen_mem_compare(ctx, args, is_stmt):
        """
        mem.compare(seg1: int, off1: int, seg2: int, off2: int, count: int) -> int
        Описание: Побайтово сравнивает два участка физической памяти seg1:off1 и seg2:off2 длиной count байт (инструкция REPE CMPSB).
        Параметры:
          - seg1: int: Сегмент первого блока памяти.
          - off1: int: Смещение первого блока памяти.
          - seg2: int: Сегмент второго блока памяти.
          - off2: int: Смещение второго блока памяти.
          - count: int: Количество сравниваемых байт.
        Возвращает: int — 1, если блоки полностью идентичны, или 0 при первом расхождении.
        Пример:
          if mem.compare(cpu.ds(), buf1, cpu.ds(), buf2, 16) == 1:
        """
        ctx.parent.used_functions.add('sys_mem_block')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[4], 'cx')
        ctx.parent.asm_code.extend([
            "    pop di",
            "    pop bx",
            "    pop si",
            "    pop dx",
            "    call sys_mem_compare_proc"
        ])
        return "ax"

    @registry.register('mem', 'find8', 'number', ['sys_mem_block'])
    def gen_mem_find8(ctx, args, is_stmt):
        """
        mem.find8(seg: int, off: int, val: int, count: int) -> int
        Описание: Ищет первое вхождение байта val в блоке памяти seg:off длиной count байт (инструкция REPNE SCASB).
        Параметры:
          - seg: int: Сегмент памяти для поиска.
          - off: int: Начальное смещение поиска.
          - val: int: Искомый байт (0..255).
          - count: int: Максимальное количество проверяемых байт.
        Возвращает: int — смещение найденного байта в сегменте seg или 0xFFFF, если байт не найден.
        Пример:
          zero_off = mem.find8(cpu.ds(), str_ptr, 0, 256)
        """
        ctx.parent.used_functions.add('sys_mem_block')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'cx')
        ctx.parent.asm_code.extend([
            "    pop ax",
            "    pop di",
            "    pop bx",
            "    call sys_mem_find8_proc"
        ])
        return "ax"

    @registry.register('mem', 'buffer', 'number', [])
    def gen_mem_buffer(ctx, args, is_stmt):
        """
        mem.buffer(size: int) -> int
        Описание: Выделяет статический байтовый буфер заданного размера size в секции данных (.data) и возвращает его 16-битное смещение в сегменте DS.
        Параметры:
          - size: int: Размер буфера в байтах (по умолчанию 64).
        Возвращает: int — 16-битный адрес (смещение) выделенного буфера в сегменте DS.
        Пример:
          sector_buf = mem.buffer(512)
        """
        if args and isinstance(args[0], int):
            size = max(1, int(args[0]))
        elif args and hasattr(args[0], 'value') and isinstance(args[0].value, int):
            size = max(1, int(args[0].value))
        else:
            size = 64
        buf_lbl = f"raw_buf_{ctx.parent.get_new_label_id()}"
        ctx.parent.add_extra_data(f"{buf_lbl} times {size} db 0")
        ctx.parent.asm_code.append(f"    mov ax, {buf_lbl}")
        return "ax"

    @registry.register('mem', 'far_u8_get', 'u8', [])
    def gen_mem_far_u8_get(ctx, args, is_stmt):
        """
        mem.far_u8_get(seg: int, idx: int) -> u8
        Описание: Инлайновое чтение беззнакового байта из дальнего сегмента seg по индексу idx.
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend([
            "    pop ax",
            "    push es",
            "    mov es, ax",
            "    mov al, [es:bx]",
            "    xor ah, ah",
            "    pop es",
        ])
        return "ax"

    @registry.register('mem', 'far_u8_set', 'none', [])
    def gen_mem_far_u8_set(ctx, args, is_stmt):
        """
        mem.far_u8_set(seg: int, idx: int, val: int) -> None
        Описание: Инлайновая запись байта val в дальний сегмент seg по индексу idx.
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.extend([
            "    pop bx",
            "    pop dx",
            "    push es",
            "    mov es, dx",
            "    mov [es:bx], al",
            "    pop es",
        ])
        return "none"

    @registry.register('mem', 'far_u16_get', 'u16', [])
    def gen_mem_far_u16_get(ctx, args, is_stmt):
        """
        mem.far_u16_get(seg: int, idx: int) -> u16
        Описание: Инлайновое чтение 16-битного слова из дальнего сегмента seg по индексу элемента idx (автоматически idx * 2).
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend([
            "    pop ax",
            "    shl bx, 1",
            "    push es",
            "    mov es, ax",
            "    mov ax, [es:bx]",
            "    pop es",
        ])
        return "ax"

    @registry.register('mem', 'far_u16_set', 'none', [])
    def gen_mem_far_u16_set(ctx, args, is_stmt):
        """
        mem.far_u16_set(seg: int, idx: int, val: int) -> None
        Описание: Инлайновая запись 16-битного слова val в дальний сегмент seg по индексу элемента idx (автоматически idx * 2).
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.extend([
            "    pop bx",
            "    pop dx",
            "    shl bx, 1",
            "    push es",
            "    mov es, dx",
            "    mov [es:bx], ax",
            "    pop es",
        ])
        return "none"

    @registry.register('mem', 'rodata_i16', 'number', [])
    def gen_mem_rodata_i16(ctx, args, is_stmt):
        """
        mem.rodata_i16(*values: int) -> int
        Описание: Размещает статическую таблицу 16-битных констант (dw) прямо в секции данных (.rodata) и возвращает её 16-битное смещение в DS.
        """
        words = []
        for a in args:
            if isinstance(a, int) and not isinstance(a, bool):
                words.append(str(a & 0xFFFF))
            elif hasattr(a, 'value') and isinstance(a.value, int) and not isinstance(a.value, bool):
                words.append(str(a.value & 0xFFFF))
            else:
                words.append("0")
        if not words:
            words = ["0"]
        tbl_lbl = f"rodata_i16_{ctx.parent.get_new_label_id()}"
        ctx.parent.add_extra_data(f"{tbl_lbl} dw " + ", ".join(words))
        ctx.parent.asm_code.append(f"    mov ax, {tbl_lbl}")
        return "ax"

    @registry.register('mem', 'rodata_u8', 'number', [])
    def gen_mem_rodata_u8(ctx, args, is_stmt):
        """
        mem.rodata_u8(*values: int) -> int
        Описание: Размещает статическую таблицу 8-битных беззнаковых констант (db) прямо в секции данных (.rodata) и возвращает её 16-битное смещение в DS.
        """
        bvals = []
        for a in args:
            if isinstance(a, int) and not isinstance(a, bool):
                bvals.append(str(a & 0xFF))
            elif hasattr(a, 'value') and isinstance(a.value, int) and not isinstance(a.value, bool):
                bvals.append(str(a.value & 0xFF))
            else:
                bvals.append("0")
        if not bvals:
            bvals = ["0"]
        tbl_lbl = f"rodata_u8_{ctx.parent.get_new_label_id()}"
        ctx.parent.add_extra_data(f"{tbl_lbl} db " + ", ".join(bvals))
        ctx.parent.asm_code.append(f"    mov ax, {tbl_lbl}")
        return "ax"
