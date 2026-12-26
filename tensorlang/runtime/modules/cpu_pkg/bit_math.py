# tensorlang/runtime/modules/cpu_pkg/bit_math.py
"""Модуль побитовых операций, упаковки байтов и беззнаковой/8-битной 16-битной арифметики."""

from tensorlang.ast import Variable


def _emit_shift(ctx, args, shift_op: str) -> str:
    """Emit a 16-bit shift instruction (shr, shl, or sar) with immediate optimization."""
    bits_arg = args[1]
    if isinstance(bits_arg, int) and not isinstance(bits_arg, bool):
        ctx._generate_value_to_reg(args[0], 'ax')
        if bits_arg <= 0:
            return 'ax'
        if bits_arg >= 16:
            if shift_op == 'sar':
                ctx.parent.asm_code.append("    sar ax, 15")
            else:
                ctx.parent.asm_code.append("    xor ax, ax")
            return 'ax'
        if getattr(ctx.parent, 'opt_level', 0) >= 1 or shift_op == 'sar':
            ctx.parent.asm_code.append(f"    {shift_op} ax, {bits_arg}")
        else:
            ctx.parent.asm_code.extend([f"    mov cx, {bits_arg}", f"    {shift_op} ax, cl"])
        return 'ax'

    ctx._generate_value_to_reg(args[0], 'ax')
    ctx.parent.asm_code.append("    push ax")
    ctx._generate_value_to_reg(bits_arg, 'cx')
    ctx.parent.asm_code.extend(["    pop ax", f"    {shift_op} ax, cl"])
    return 'ax'


def _is_simple_reg_atom(arg) -> bool:
    return (isinstance(arg, int) and not isinstance(arg, bool)) or isinstance(arg, Variable)


def _emit_imul8(ctx, args, high_byte: bool = False) -> str:
    """Emit 8-bit signed IMUL (AL * BL -> AX) and optionally arithmetic-shift right by 8."""
    a = args[0]
    b = args[1] if len(args) >= 2 else a
    same_var = len(args) == 1 or (isinstance(a, Variable) and isinstance(b, Variable) and a.name == b.name)
    if same_var:
        ctx._generate_value_to_reg(a, 'ax')
        ctx.parent.asm_code.append("    imul al")
    elif _is_simple_reg_atom(b):
        ctx._generate_value_to_reg(a, 'ax')
        ctx._generate_value_to_reg(b, 'bx')
        ctx.parent.asm_code.append("    imul bl")
    else:
        ctx._generate_value_to_reg(a, 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(b, 'bx')
        ctx.parent.asm_code.extend(["    pop ax", "    imul bl"])
    if high_byte:
        ctx.parent.asm_code.append("    sar ax, 8")
    return 'ax'


def register_bit_math(registry):
    @registry.register('cpu', 'hl', 'number', [])
    def gen_cpu_hl(ctx, args, is_stmt):
        """
        cpu.hl(hi: int, lo: int) -> int
        Описание: Упаковывает старший (hi) и младший (lo) байты в одно 16-битное слово ((hi << 8) | lo). Удобно для формирования регистров AX (AH:AL), CX (CH:CL) и DX (DH:DL) перед вызовом прерываний BIOS.
        Параметры:
          - hi: int: Старший байт слова (0..255, например AH).
          - lo: int: Младший байт слова (0..255, например AL).
        Возвращает: int — 16-битное слово ((hi & 0xFF) << 8) | (lo & 0xFF).
        Пример:
          ax = cpu.hl(0x0E, 65)  # AH=0x0E, AL='A'
        """
        if isinstance(args[0], int) and isinstance(args[1], int):
            val16 = ((args[0] & 0xFF) << 8) | (args[1] & 0xFF)
            if val16 == 0:
                ctx.parent.asm_code.append("    xor ax, ax")
            else:
                ctx.parent.asm_code.append(f"    mov ax, {val16}")
            return 'ax'
        if isinstance(args[0], int):
            ctx._generate_value_to_reg(args[1], 'ax')
            ctx.parent.asm_code.append(f"    mov ah, {args[0] & 0xFF}")
            return 'ax'
        if isinstance(args[1], int):
            ctx._generate_value_to_reg(args[0], 'ax')
            ctx.parent.asm_code.append("    mov ah, al")
            if (args[1] & 0xFF) == 0:
                ctx.parent.asm_code.append("    xor al, al")
            else:
                ctx.parent.asm_code.append(f"    mov al, {args[1] & 0xFF}")
            return 'ax'
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.append("    pop ax")
        ctx.parent.asm_code.append("    mov ah, al")
        ctx.parent.asm_code.append("    mov al, bl")
        return 'ax'

    @registry.register('cpu', 'lo', 'number', [])
    def gen_cpu_lo(ctx, args, is_stmt):
        """
        cpu.lo(val: int) -> int
        Описание: Извлекает младший байт (биты 0..7) из 16-битного слова (val & 0xFF).
        Параметры:
          - val: int: 16-битное число.
        Возвращает: int — младший байт (0..255).
        Пример:
          ascii_code = cpu.lo(key)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    and ax, 0x00FF")
        return 'ax'

    @registry.register('cpu', 'hi', 'number', [])
    def gen_cpu_hi(ctx, args, is_stmt):
        """
        cpu.hi(val: int) -> int
        Описание: Извлекает старший байт (биты 8..15) из 16-битного слова ((val >> 8) & 0xFF).
        Параметры:
          - val: int: 16-битное число.
        Возвращает: int — старший байт (0..255).
        Пример:
          scancode = cpu.hi(key)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    shr ax, 8")
        return 'ax'

    @registry.register('cpu', 'bswap16', 'number', [])
    def gen_cpu_bswap16(ctx, args, is_stmt):
        """
        cpu.bswap16(val: int) -> int
        Описание: Меняет местами старший и младший байты 16-битного слова (преобразование между Big-Endian и Little-Endian, инструкция XCHG AL, AH).
        Параметры:
          - val: int: Исходное 16-битное слово.
        Возвращает: int — 16-битное слово с переставленными байтами.
        Пример:
          net_port = cpu.bswap16(80)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    xchg al, ah")
        return 'ax'

    @registry.register('cpu', 'shr', 'number', [])
    def gen_cpu_shr(ctx, args, is_stmt):
        """
        cpu.shr(val: int, bits: int) -> int
        Описание: Выполняет логический (беззнаковый) побитовый сдвиг 16-битного числа вправо на bits бит (инструкция SHR AX, CL/imm).
        Параметры:
          - val: int: Сдвигаемое 16-битное значение.
          - bits: int: Количество бит сдвига вправо (0..15).
        Возвращает: int — результат беззнакового сдвига вправо.
        Пример:
          high_nibble = cpu.shr(byte_val, 4)
        """
        return _emit_shift(ctx, args, 'shr')

    @registry.register('cpu', 'shl', 'number', [])
    def gen_cpu_shl(ctx, args, is_stmt):
        """
        cpu.shl(val: int, bits: int) -> int
        Описание: Выполняет логический побитовый сдвиг 16-битного числа влево на bits бит (инструкция SHL AX, CL/imm).
        Параметры:
          - val: int: Сдвигаемое 16-битное значение.
          - bits: int: Количество бит сдвига влево (0..15).
        Возвращает: int — результат сдвига влево.
        Пример:
          mask = cpu.shl(1, irq_line)
        """
        return _emit_shift(ctx, args, 'shl')

    @registry.register('cpu', 'sar', 'number', [])
    def gen_cpu_sar(ctx, args, is_stmt):
        """
        cpu.sar(val: int, bits: int) -> int
        Описание: Выполняет арифметический (знаковый) сдвиг 16-битного числа вправо с сохранением знакового бита (инструкция SAR AX, CL/imm).
        Параметры:
          - val: int: Сдвигаемое знаковое 16-битное значение.
          - bits: int: Количество бит сдвига вправо (0..15).
        Возвращает: int — результат знакового сдвига вправо.
        Пример:
          step = cpu.sar(dir_x, 4)
        """
        return _emit_shift(ctx, args, 'sar')

    @registry.register('cpu', 'imul8', 'number', [])
    def gen_cpu_imul8(ctx, args, is_stmt):
        """
        cpu.imul8(a: int, b: int = a) -> int
        Описание: Выполняет аппаратное 8-битное знаковое умножение младших байтов (IMUL AL / IMUL BL), возвращая полный 16-битный знаковый результат в AX.
        Параметры:
          - a: int: Первый 8-битный знаковый операнд (-128..127, используется младший байт AL).
          - b: int (необязательный): Второй 8-битный знаковый операнд (по умолчанию равен a — квадрат a*a).
        Возвращает: int — знаковое 16-битное произведение (-16384..16384).
        Пример:
          sq = cpu.imul8(s1)
        """
        return _emit_imul8(ctx, args, high_byte=False)

    @registry.register('cpu', 'imul8_hi', 'number', [])
    def gen_cpu_imul8_hi(ctx, args, is_stmt):
        """
        cpu.imul8_hi(a: int, b: int = a) -> int
        Описание: Выполняет 8-битное знаковое умножение (IMUL AL / IMUL BL) и возвращает старший байт со знаком ((a * b) >> 8).
        Параметры:
          - a: int: Первый 8-битный знаковый операнд.
          - b: int (необязательный): Второй 8-битный знаковый операнд (по умолчанию равен a).
        Возвращает: int — старший знаковый байт произведения ((a * b) >> 8).
        Пример:
          p1 = cpu.imul8_hi(x + y)
        """
        return _emit_imul8(ctx, args, high_byte=True)

    @registry.register('cpu', 'udiv', 'number', [])
    def gen_cpu_udiv(ctx, args, is_stmt):
        """
        cpu.udiv(a: int, b: int) -> int
        Описание: Выполняет беззнаковое 16-битное целочисленное деление a на b (инструкция DIV BX, диапазон 0..65535).
        Параметры:
          - a: int: Делимое (uint16, 0..65535).
          - b: int: Делитель (uint16, 1..65535).
        Возвращает: int — целое частное a // b.
        Пример:
          sectors = cpu.udiv(bytes_total, 512)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend(["    pop ax", "    xor dx, dx", "    div bx"])
        return 'ax'

    @registry.register('cpu', 'umod', 'number', [])
    def gen_cpu_umod(ctx, args, is_stmt):
        """
        cpu.umod(a: int, b: int) -> int
        Описание: Вычисляет остаток от беззнакового 16-битного деления a на b (регистр DX после DIV BX).
        Параметры:
          - a: int: Делимое (uint16, 0..65535).
          - b: int: Делитель (uint16, 1..65535).
        Возвращает: int — беззнаковый остаток a % b.
        Пример:
          rem = cpu.umod(addr, 16)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend(["    pop ax", "    xor dx, dx", "    div bx", "    mov ax, dx"])
        return 'ax'

    @registry.register('cpu', 'ult', 'bool', [])
    def gen_cpu_ult(ctx, args, is_stmt):
        """
        cpu.ult(a: int, b: int) -> int
        Описание: Беззнаковое сравнение «меньше» (unsigned a < b, проверка флага CF после CMP). Корректно сравнивает адреса выше 0x7FFF.
        Параметры:
          - a: int: Первое беззнаковое 16-битное значение (0..65535).
          - b: int: Второе беззнаковое 16-битное значение (0..65535).
        Возвращает: int — 1 (истина), если a < b без знака, иначе 0.
        Пример:
          if cpu.ult(ptr, 0xFFF0):
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend(["    pop ax", "    cmp ax, bx", "    mov ax, 0", "    adc ax, 0"])
        return 'ax'

    @registry.register('cpu', 'ugt', 'bool', [])
    def gen_cpu_ugt(ctx, args, is_stmt):
        """
        cpu.ugt(a: int, b: int) -> int
        Описание: Беззнаковое сравнение «больше» (unsigned a > b). Корректно сравнивает 16-битные адреса и счётчики в диапазоне 0..65535.
        Параметры:
          - a: int: Первое беззнаковое 16-битное значение (0..65535).
          - b: int: Второе беззнаковое 16-битное значение (0..65535).
        Возвращает: int — 1 (истина), если a > b без знака, иначе 0.
        Пример:
          if cpu.ugt(free_mem, 1024):
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend(["    pop ax", "    cmp bx, ax", "    mov ax, 0", "    adc ax, 0"])
        return 'ax'

    @registry.register('cpu', 'ule', 'bool', [])
    def gen_cpu_ule(ctx, args, is_stmt):
        """
        cpu.ule(a: int, b: int) -> int
        Описание: Беззнаковое сравнение «меньше или равно» (unsigned a <= b).
        Параметры:
          - a: int: Первое беззнаковое 16-битное значение (0..65535).
          - b: int: Второе беззнаковое 16-битное значение (0..65535).
        Возвращает: int — 1 (истина), если a <= b без знака, иначе 0.
        Пример:
          if cpu.ule(new_top, heap_end):
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend(["    pop ax", "    cmp bx, ax", "    mov ax, 1", "    sbb ax, 0"])
        return 'ax'

    @registry.register('cpu', 'uge', 'bool', [])
    def gen_cpu_uge(ctx, args, is_stmt):
        """
        cpu.uge(a: int, b: int) -> int
        Описание: Беззнаковое сравнение «больше или равно» (unsigned a >= b).
        Параметры:
          - a: int: Первое беззнаковое 16-битное значение (0..65535).
          - b: int: Второе беззнаковое 16-битное значение (0..65535).
        Возвращает: int — 1 (истина), если a >= b без знака, иначе 0.
        Пример:
          if cpu.uge(offset, 0x8000):
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend(["    pop ax", "    cmp ax, bx", "    mov ax, 1", "    sbb ax, 0"])
        return 'ax'
