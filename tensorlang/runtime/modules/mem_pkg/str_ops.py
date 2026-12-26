# tensorlang/runtime/modules/mem_pkg/str_ops.py


def register_str_ops(registry):
    """Регистрирует строковые операции работы с физической памятью (mem)."""

    @registry.register('mem', 'read_str', 'str_ptr', ['sys_mem_str'])
    def gen_mem_read_str(ctx, args, is_stmt):
        """
        mem.read_str(seg: int, off: int, max_len: int = 64) -> str
        Описание: Считывает ASCIIZ-строку из физической памяти seg:off до нулевого байта или max_len символов.
        Параметры:
          - seg: Сегментный адрес источника.
          - off: Смещение в сегменте источника.
          - max_len: Максимальная длина чтения (по умолчанию 64 байта).
        Возвращает: str — указатель на прочитанную строку в строковом буфере.
        """
        ctx.parent.used_functions.add('sys_mem_str')
        ctx.parent.data_gen.require_str_buffer()
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        if len(args) >= 3:
            ctx._generate_value_to_reg(args[2], 'cx')
        else:
            ctx.parent.asm_code.append("    mov cx, 64")
        ctx.parent.asm_code.extend([
            "    pop si",
            "    pop bx",
            "    call sys_mem_read_str_proc"
        ])
        return "si"

    @registry.register('mem', 'write_str', 'number', ['sys_mem_str'])
    def gen_mem_write_str(ctx, args, is_stmt):
        """
        mem.write_str(seg: int, off: int, s: str) -> int
        Описание: Записывает ASCIIZ-строку s (включая завершающий нулевой байт) по адресу seg:off.
        Параметры:
          - seg: Сегментный адрес назначения.
          - off: Смещение в сегменте назначения.
          - s: Записываемая строка.
        Возвращает: int — количество записанных символов (без учёта нулевого терминатора).
        """
        ctx.parent.used_functions.add('sys_mem_str')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._load_string_arg(args[2], 'si')
        ctx.parent.asm_code.extend([
            "    pop di",
            "    pop bx",
            "    call sys_mem_write_str_proc"
        ])
        return "ax"

    @registry.register('mem', 'copy_str', 'number', ['sys_mem_str'])
    def gen_mem_copy_str(ctx, args, is_stmt):
        """
        mem.copy_str(dst_seg: int, dst_off: int, src_seg: int, src_off: int, max_len: int = 64) -> int
        Описание: Копирует null-terminated ASCIIZ-строку из src_seg:src_off в dst_seg:dst_off (до max_len символов), гарантированно записывает завершающий 0-байт и возвращает количество скопированных символов.
        Параметры:
          - dst_seg: int: Сегмент назначения.
          - dst_off: int: Смещение назначения.
          - src_seg: int: Сегмент источника.
          - src_off: int: Смещение источника.
          - max_len: int: Максимальное количество символов для копирования (по умолчанию 64).
        Возвращает: int — количество скопированных символов (без учёта завершающего нуля).
        """
        ctx.parent.used_functions.add('sys_mem_str')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.append("    push ax")
        if len(args) >= 5:
            ctx._generate_value_to_reg(args[4], 'cx')
        else:
            ctx.parent.asm_code.append("    mov cx, 64")
        ctx.parent.asm_code.extend([
            "    pop si",
            "    pop dx",
            "    pop di",
            "    pop bx",
            "    call sys_mem_copy_str_proc"
        ])
        return "ax"

    @registry.register('mem', 'str_len', 'number', ['sys_mem_str'])
    def gen_mem_str_len(ctx, args, is_stmt):
        """
        mem.str_len(seg: int, off: int, max_len: int = 255) -> int
        Описание: Вычисляет длину null-terminated ASCIIZ-строки по адресу seg:off (до первого нулевого байта или предела max_len).
        Параметры:
          - seg: int: Сегментный адрес строки.
          - off: int: Смещение строки в сегменте.
          - max_len: int: Максимальная проверяемая длина (по умолчанию 255).
        Возвращает: int — длина строки в байтах.
        """
        ctx.parent.used_functions.add('sys_mem_str')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        if len(args) >= 3:
            ctx._generate_value_to_reg(args[2], 'cx')
        else:
            ctx.parent.asm_code.append("    mov cx, 255")
        ctx.parent.asm_code.extend([
            "    pop si",
            "    pop bx",
            "    call sys_mem_str_len_proc"
        ])
        return "ax"

    @registry.register('mem', 'format_83', 'number', ['sys_mem_str'])
    def gen_mem_format_83(ctx, args, is_stmt):
        """
        mem.format_83(dst_seg: int, dst_off: int, src_seg: int, src_off: int) -> int
        Описание: Преобразует null-terminated имя файла по адресу src_seg:src_off в 11-байтовый формат FAT12 8.3 (верхний регистр, дополнение пробелами) по адресу dst_seg:dst_off.
        Параметры:
          - dst_seg: int: Сегмент 11-байтового буфера назначения.
          - dst_off: int: Смещение 11-байтового буфера назначения.
          - src_seg: int: Сегмент исходной строки имени файла.
          - src_off: int: Смещение исходной строки имени файла.
        Возвращает: int — 1, если имя файла корректно (не пустое), или 0, если строка пустая.
        """
        ctx.parent.used_functions.add('sys_mem_str')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.extend([
            "    mov si, ax",
            "    pop dx",
            "    pop di",
            "    pop bx",
            "    call sys_mem_format_83_proc"
        ])
        return "ax"

    @registry.register('mem', 'unformat_83', 'number', ['sys_mem_str'])
    def gen_mem_unformat_83(ctx, args, is_stmt):
        """
        mem.unformat_83(dst_seg: int, dst_off: int, src_seg: int, src_off: int) -> int
        Описание: Преобразует 11-байтовое имя FAT12 8.3 (например, "SHELL   BIN") по адресу src_seg:src_off в null-terminated строку "SHELL.BIN" по адресу dst_seg:dst_off.
        Параметры:
          - dst_seg: int: Сегмент буфера назначения.
          - dst_off: int: Смещение буфера назначения.
          - src_seg: int: Сегмент 11-байтовой записи FAT12 8.3.
          - src_off: int: Смещение 11-байтовой записи FAT12 8.3.
        Возвращает: int — количество записанных символов (без учёта завершающего нуля).
        """
        ctx.parent.used_functions.add('sys_mem_str')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.extend([
            "    mov si, ax",
            "    pop dx",
            "    pop di",
            "    pop bx",
            "    call sys_mem_unformat_83_proc"
        ])
        return "ax"
