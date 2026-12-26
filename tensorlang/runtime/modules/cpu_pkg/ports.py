# tensorlang/runtime/modules/cpu_pkg/ports.py
from tensorlang.core.compiler_warnings import warn_if_byte_truncation, warn_if_port_range


def _imm8_port(ctx, port_arg):
    """Return 8-bit port immediate when opt_level >= 1 and port is a constant in 0..255."""
    if (
        getattr(ctx.parent, 'opt_level', 0) >= 1
        and isinstance(port_arg, int)
        and not isinstance(port_arg, bool)
        and 0 <= port_arg <= 255
    ):
        return port_arg
    return None


def _emit_port_in(ctx, args, reg_out: str, clear_ah: bool, fn_name: str) -> str:
    warn_if_port_range(ctx.parent, fn_name, args[0])
    imm8 = _imm8_port(ctx, args[0])
    if imm8 is not None:
        if clear_ah:
            ctx.parent.asm_code.append("    xor ax, ax")
        ctx.parent.asm_code.append(f"    in {reg_out}, {hex(imm8)}")
        return 'ax'
    ctx._generate_value_to_reg(args[0], 'dx')
    if clear_ah:
        ctx.parent.asm_code.append("    xor ax, ax")
    ctx.parent.asm_code.append(f"    in {reg_out}, dx")
    return 'ax'


def _emit_port_out(ctx, args, reg_in: str, fn_name: str, is_byte: bool) -> str:
    warn_if_port_range(ctx.parent, fn_name, args[0])
    if is_byte:
        warn_if_byte_truncation(ctx.parent, fn_name, args[1])
    imm8 = _imm8_port(ctx, args[0])
    if imm8 is not None:
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append(f"    out {hex(imm8)}, {reg_in}")
        return 'none'
    ctx._generate_value_to_reg(args[0], 'dx')
    ctx.parent.asm_code.append("    push dx")
    ctx._generate_value_to_reg(args[1], 'ax')
    ctx.parent.asm_code.append("    pop dx")
    ctx.parent.asm_code.append(f"    out dx, {reg_in}")
    return 'none'


def register_ports(registry):
    @registry.register('cpu', 'inb', 'number', [])
    def gen_cpu_inb(ctx, args, is_stmt):
        """
        cpu.inb(port: int) -> int
        Описание: Читает 8-битный байт из аппаратного порта ввода-вывода x86 (инструкция IN AL, DX).
        Параметры:
          - port: int: 16-битный адрес порта ввода-вывода (например, 0x60 — PS/2 клавиатура, 0x3F8 — COM1).
        Возвращает: int — прочитанный байт (0..255).
        Пример:
          scancode = cpu.inb(0x60)
        """
        return _emit_port_in(ctx, args, 'al', clear_ah=True, fn_name='cpu.inb')

    @registry.register('cpu', 'outb', 'none', [])
    def gen_cpu_outb(ctx, args, is_stmt):
        """
        cpu.outb(port: int, val: int) -> None
        Описание: Записывает 8-битный байт в аппаратный порт ввода-вывода x86 (инструкция OUT DX, AL).
        Параметры:
          - port: int: 16-битный адрес порта ввода-вывода (например, 0x20 — контроллер прерываний PIC1).
          - val: int: Записываемый байт (0..255).
        Возвращает: None.
        Пример:
          cpu.outb(0x20, 0x20)  # Отправка EOI контроллеру PIC
        """
        return _emit_port_out(ctx, args, 'al', fn_name='cpu.outb', is_byte=True)

    @registry.register('cpu', 'inw', 'number', [])
    def gen_cpu_inw(ctx, args, is_stmt):
        """
        cpu.inw(port: int) -> int
        Описание: Читает 16-битное слово из аппаратного порта ввода-вывода x86 (инструкция IN AX, DX).
        Параметры:
          - port: int: 16-битный адрес порта ввода-вывода (например, 0x1F0 — данные диска ATA PIO).
        Возвращает: int — прочитанное 16-битное слово (0..65535).
        Пример:
          word_val = cpu.inw(0x1F0)
        """
        return _emit_port_in(ctx, args, 'ax', clear_ah=False, fn_name='cpu.inw')

    @registry.register('cpu', 'outw', 'none', [])
    def gen_cpu_outw(ctx, args, is_stmt):
        """
        cpu.outw(port: int, val: int) -> None
        Описание: Записывает 16-битное слово в аппаратный порт ввода-вывода x86 (инструкция OUT DX, AX).
        Параметры:
          - port: int: 16-битный адрес порта ввода-вывода (например, 0x604 — порт отключения питания QEMU ACPI).
          - val: int: Записываемое 16-битное слово (0..65535).
        Возвращает: None.
        Пример:
          cpu.outw(0x604, 0x2000)
        """
        return _emit_port_out(ctx, args, 'ax', fn_name='cpu.outw', is_byte=False)

    @registry.register('cpu', 'out32', 'none', ['sys_port32'])
    def gen_cpu_out32(ctx, args, is_stmt):
        """
        cpu.out32(port: int, lo16: int, hi16: int) -> None
        Описание: Записывает 32-битное двойное слово ((hi16 << 16) | lo16) в аппаратный порт x86 (инструкция OUT DX, EAX). Используется для обращения к шине PCI (порт 0xCF8).
        Параметры:
          - port: int: 16-битный адрес порта (например, 0xCF8 — PCI CONFIG_ADDRESS).
          - lo16: int: Младшие 16 бит 32-битного значения.
          - hi16: int: Старшие 16 бит 32-битного значения.
        Возвращает: None.
        Пример:
          cpu.out32(0xCF8, 0x0000, 0x8000)
        """
        ctx.parent.used_functions.add('sys_port32')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'bx')
        ctx.parent.asm_code.append("    pop ax")
        ctx.parent.asm_code.append("    pop dx")
        ctx.parent.asm_code.append("    call sys_out32_proc")
        return 'none'

    @registry.register('cpu', 'in32_lo', 'number', ['sys_port32'])
    def gen_cpu_in32_lo(ctx, args, is_stmt):
        """
        cpu.in32_lo(port: int) -> int
        Описание: Читает 32-битное двойное слово из порта x86 (инструкция IN EAX, DX), возвращает младшие 16 бит (AX) и сохраняет старшие 16 бит для последующего чтения через cpu.in32_hi().
        Параметры:
          - port: int: 16-битный адрес порта (например, 0xCFC — PCI CONFIG_DATA).
        Возвращает: int — младшие 16 бит прочитанного 32-битного слова.
        Пример:
          vendor_id = cpu.in32_lo(0xCFC)
          device_id = cpu.in32_hi()
        """
        ctx.parent.used_functions.add('sys_port32')
        ctx._generate_value_to_reg(args[0], 'dx')
        ctx.parent.asm_code.append("    call sys_in32_proc")
        return 'ax'

    @registry.register('cpu', 'in32_hi', 'number', ['sys_port32'])
    def gen_cpu_in32_hi(ctx, args, is_stmt):
        """
        cpu.in32_hi() -> int
        Описание: Возвращает старшие 16 бит (биты 16..31) последнего 32-битного чтения порта, выполненного через cpu.in32_lo().
        Возвращает: int — старшие 16 бит последнего 32-битного чтения.
        Пример:
          lo = cpu.in32_lo(0xCFC)
          hi = cpu.in32_hi()
        """
        ctx.parent.used_functions.add('sys_port32')
        ctx.parent.asm_code.append("    mov ax, [cs:in32_hi_word]")
        return 'ax'

    @registry.register('cpu', 'io_wait', 'none', [])
    def gen_cpu_io_wait(ctx, args, is_stmt):
        """
        cpu.io_wait() -> None
        Описание: Выполняет короткую аппаратную задержку шины ввода-вывода (~1–4 мкс) холостой записью в диагностический порт POST 0x80. Необходима при инициализации старых контроллеров (8259A PIC, CMOS).
        Возвращает: None.
        Пример:
          cpu.outb(0x20, 0x11)
          cpu.io_wait()
        """
        ctx.parent.asm_code.append("    xor al, al")
        ctx.parent.asm_code.append("    out 0x80, al")
        return 'none'
