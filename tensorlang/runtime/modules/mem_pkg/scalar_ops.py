# tensorlang/runtime/modules/mem_pkg/scalar_ops.py
from typing import Optional
from tensorlang.ast import Variable, FunctionCall, Expression
from tensorlang.core.compiler_warnings import warn_if_byte_truncation


def _eval_const_int32(node) -> Optional[int]:
    """Evaluates compile-time integer literals and constant integer expressions."""
    if isinstance(node, int) and not isinstance(node, bool):
        return int(node)
    if isinstance(node, Expression):
        lv = _eval_const_int32(node.left)
        rv = _eval_const_int32(node.right)
        if lv is not None and rv is not None:
            op = node.operator
            if op == '+':
                return lv + rv
            if op == '-':
                return lv - rv
            if op == '*':
                return lv * rv
            if op in ('//', '/') and rv != 0:
                return lv // rv
            if op == '%' and rv != 0:
                return lv % rv
            if op == '<<' and rv >= 0:
                return lv << rv
            if op == '>>' and rv >= 0:
                return lv >> rv
            if op == '|':
                return lv | rv
            if op == '&':
                return lv & rv
            if op == '^':
                return lv ^ rv
    return None


def _is_cpu_ds(node) -> bool:
    """True when node is cpu.ds() or cpu.get_ds()."""
    return (
        isinstance(node, FunctionCall)
        and node.module == 'cpu'
        and node.function in ('ds', 'get_ds')
        and not node.args
    )


def _is_simple_atom(ctx, node) -> bool:
    """True when loading node via _generate_value_to_reg(node, reg) emits a single MOV to reg without touching AX or flags."""
    if isinstance(node, int) and not isinstance(node, bool):
        return True
    if isinstance(node, Variable) and node.name != 'None' and node.name not in getattr(ctx.parent, 'deleted_vars', set()):
        if (
            node.name in getattr(ctx.parent, 'user_functions', {})
            and node.name not in ctx.parent.variables
            and not (ctx.parent.current_function and f"{ctx.parent.current_function}_{node.name}" in ctx.parent.variables)
        ):
            return True
        var_info = ctx.parent.data_gen.get_variable(node.name)
        rt = ctx.parent.current_var_types.get(node.name, var_info.get('type', 'number'))
        if var_info.get('type') in ('string', 'float') or rt in ('string', 'float'):
            return True
        if var_info.get('size', 1) >= 2:
            return True
    return False


def _is_simple_offset(ctx, node) -> bool:
    """True when node can be loaded into BX without touching AX or DX."""
    if _is_simple_atom(ctx, node):
        return True
    if (
        isinstance(node, Expression)
        and node.operator in ('+', '-')
        and _is_simple_atom(ctx, node.left)
        and isinstance(node.right, int)
        and not isinstance(node.right, bool)
    ):
        return True
    return False


def _emit_offset_to_bx(ctx, node) -> None:
    """Emits BX = node without touching AX or DX (assumes _is_simple_offset(ctx, node) is True)."""
    if (
        isinstance(node, Expression)
        and node.operator in ('+', '-')
        and _is_simple_atom(ctx, node.left)
        and isinstance(node.right, int)
        and not isinstance(node.right, bool)
    ):
        ctx._generate_value_to_reg(node.left, 'bx')
        imm = node.right & 0xFFFF
        if imm == 0:
            return
        if node.operator == '+':
            ctx.parent.asm_code.append("    inc bx" if imm == 1 else f"    add bx, {imm}")
        else:
            ctx.parent.asm_code.append("    dec bx" if imm == 1 else f"    sub bx, {imm}")
        return
    ctx._generate_value_to_reg(node, 'bx')


def register_scalar_ops(registry):
    """Регистрирует скалярные операции чтения, записи и обмена в памяти (8/16/32 бит) и получение адреса."""

    @registry.register('mem', 'read8', 'number', [])
    @registry.register('mem', 'peek8', 'number', [])
    def gen_mem_read8(ctx, args, is_stmt):
        """
        mem.read8(seg: int, off: int) -> int
        Описание: Считывает один беззнаковый байт (uint8, 0..255) из физической памяти по сегменту seg и смещению off (MOV AL, [ES:BX]).
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти (например, 0xB800 для текстовой видеопамяти или 0x0040 для BIOS Data Area).
          - off: int: 16-битное смещение внутри сегмента (0..65535).
        Возвращает: int — прочитанный байт (0..255).
        Пример:
          ch = mem.read8(0xB800, 0)
        """
        if _is_cpu_ds(args[0]):
            if isinstance(args[1], int) and not isinstance(args[1], bool):
                ctx.parent.asm_code.extend(["    xor ax, ax", f"    mov al, [{args[1] & 0xFFFF}]"])
                return 'ax'
            if _is_simple_offset(ctx, args[1]):
                _emit_offset_to_bx(ctx, args[1])
            else:
                ctx._generate_value_to_reg(args[1], 'bx')
            ctx.parent.asm_code.extend(["    xor ax, ax", "    mov al, [bx]"])
            return 'ax'
        if _is_simple_atom(ctx, args[0]) and _is_simple_offset(ctx, args[1]):
            ctx._generate_value_to_reg(args[0], 'dx')
            _emit_offset_to_bx(ctx, args[1])
            ctx.parent.asm_code.extend([
                "    push es", "    mov es, dx",
                "    xor ax, ax", "    mov al, [es:bx]", "    pop es"
            ])
            return 'ax'
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend([
            "    pop dx", "    push es", "    mov es, dx",
            "    xor ax, ax", "    mov al, [es:bx]", "    pop es"
        ])
        return 'ax'

    @registry.register('mem', 'write8', 'none', [])
    @registry.register('mem', 'poke8', 'none', [])
    def gen_mem_write8(ctx, args, is_stmt):
        """
        mem.write8(seg: int, off: int, val: int) -> None
        Описание: Записывает один байт (uint8, 0..255) в физическую память по адресу seg:off (MOV [ES:BX], AL).
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти (например, 0xB800 или 0xA000).
          - off: int: 16-битное смещение внутри сегмента (0..65535).
          - val: int: Записываемый байт (0..255).
        Возвращает: None.
        Пример:
          mem.write8(0xB800, 0, 65)    # Символ 'A'
          mem.write8(0xB800, 1, 0x0A)  # Светло-зелёный цвет
        """
        warn_if_byte_truncation(ctx.parent, 'mem.write8', args[2])
        if _is_cpu_ds(args[0]):
            if isinstance(args[1], int) and not isinstance(args[1], bool):
                off_imm = args[1] & 0xFFFF
                if isinstance(args[2], int) and not isinstance(args[2], bool):
                    ctx.parent.asm_code.append(f"    mov byte [{off_imm}], {args[2] & 0xFF}")
                else:
                    ctx._generate_value_to_reg(args[2], 'ax')
                    ctx.parent.asm_code.append(f"    mov [{off_imm}], al")
                return 'none'
            if _is_simple_offset(ctx, args[1]):
                if isinstance(args[2], int) and not isinstance(args[2], bool):
                    _emit_offset_to_bx(ctx, args[1])
                    ctx.parent.asm_code.append(f"    mov byte [bx], {args[2] & 0xFF}")
                else:
                    ctx._generate_value_to_reg(args[2], 'ax')
                    _emit_offset_to_bx(ctx, args[1])
                    ctx.parent.asm_code.append("    mov [bx], al")
                return 'none'
            ctx._generate_value_to_reg(args[1], 'ax')
            ctx.parent.asm_code.append("    push ax")
            ctx._generate_value_to_reg(args[2], 'ax')
            ctx.parent.asm_code.extend(["    pop bx", "    mov [bx], al"])
            return 'none'
        if _is_simple_atom(ctx, args[0]) and _is_simple_offset(ctx, args[1]):
            ctx._generate_value_to_reg(args[2], 'ax')
            ctx._generate_value_to_reg(args[0], 'dx')
            _emit_offset_to_bx(ctx, args[1])
            ctx.parent.asm_code.extend([
                "    push es", "    mov es, dx",
                "    mov [es:bx], al", "    pop es"
            ])
            return 'none'
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.extend([
            "    pop bx", "    pop dx", "    push es",
            "    mov es, dx", "    mov [es:bx], al", "    pop es"
        ])
        return 'none'

    @registry.register('mem', 'read16', 'number', [])
    @registry.register('mem', 'peek16', 'number', [])
    def gen_mem_read16(ctx, args, is_stmt):
        """
        mem.read16(seg: int, off: int) -> int
        Описание: Считывает 16-битное слово (uint16, Little-Endian) из физической памяти по адресу seg:off (MOV AX, [ES:BX]).
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти.
          - off: int: 16-битное смещение внутри сегмента (0..65534).
        Возвращает: int — прочитанное 16-битное слово (0..65535).
        Пример:
          cell = mem.read16(0xB800, 0)
        """
        if _is_cpu_ds(args[0]):
            if isinstance(args[1], int) and not isinstance(args[1], bool):
                ctx.parent.asm_code.append(f"    mov ax, [{args[1] & 0xFFFF}]")
                return 'ax'
            if _is_simple_offset(ctx, args[1]):
                _emit_offset_to_bx(ctx, args[1])
            else:
                ctx._generate_value_to_reg(args[1], 'bx')
            ctx.parent.asm_code.append("    mov ax, [bx]")
            return 'ax'
        if _is_simple_atom(ctx, args[0]) and _is_simple_offset(ctx, args[1]):
            ctx._generate_value_to_reg(args[0], 'dx')
            _emit_offset_to_bx(ctx, args[1])
            ctx.parent.asm_code.extend([
                "    push es", "    mov es, dx",
                "    mov ax, [es:bx]", "    pop es"
            ])
            return 'ax'
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend([
            "    pop dx", "    push es", "    mov es, dx",
            "    mov ax, [es:bx]", "    pop es"
        ])
        return 'ax'

    @registry.register('mem', 'write16', 'none', [])
    @registry.register('mem', 'poke16', 'none', [])
    def gen_mem_write16(ctx, args, is_stmt):
        """
        mem.write16(seg: int, off: int, val: int) -> None
        Описание: Записывает 16-битное слово (uint16, Little-Endian) в физическую память по адресу seg:off (MOV [ES:BX], AX).
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти.
          - off: int: 16-битное смещение внутри сегмента (0..65534).
          - val: int: Записываемое 16-битное слово (0..65535).
        Возвращает: None.
        Пример:
          mem.write16(0xB800, 0, cpu.hl(0x0E, 65))
        """
        if _is_cpu_ds(args[0]):
            if isinstance(args[1], int) and not isinstance(args[1], bool):
                off_imm = args[1] & 0xFFFF
                if isinstance(args[2], int) and not isinstance(args[2], bool):
                    ctx.parent.asm_code.append(f"    mov word [{off_imm}], {args[2] & 0xFFFF}")
                else:
                    ctx._generate_value_to_reg(args[2], 'ax')
                    ctx.parent.asm_code.append(f"    mov [{off_imm}], ax")
                return 'none'
            if _is_simple_offset(ctx, args[1]):
                if isinstance(args[2], int) and not isinstance(args[2], bool):
                    _emit_offset_to_bx(ctx, args[1])
                    ctx.parent.asm_code.append(f"    mov word [bx], {args[2] & 0xFFFF}")
                else:
                    ctx._generate_value_to_reg(args[2], 'ax')
                    _emit_offset_to_bx(ctx, args[1])
                    ctx.parent.asm_code.append("    mov [bx], ax")
                return 'none'
            ctx._generate_value_to_reg(args[1], 'ax')
            ctx.parent.asm_code.append("    push ax")
            ctx._generate_value_to_reg(args[2], 'ax')
            ctx.parent.asm_code.extend(["    pop bx", "    mov [bx], ax"])
            return 'none'
        if _is_simple_atom(ctx, args[0]) and _is_simple_offset(ctx, args[1]):
            ctx._generate_value_to_reg(args[2], 'ax')
            ctx._generate_value_to_reg(args[0], 'dx')
            _emit_offset_to_bx(ctx, args[1])
            ctx.parent.asm_code.extend([
                "    push es", "    mov es, dx",
                "    mov [es:bx], ax", "    pop es"
            ])
            return 'none'
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.extend([
            "    pop bx", "    pop dx", "    push es",
            "    mov es, dx", "    mov [es:bx], ax", "    pop es"
        ])
        return 'none'

    @registry.register('mem', 'read32', 'number', [])
    @registry.register('mem', 'peek32', 'number', [])
    def gen_mem_read32(ctx, args, is_stmt):
        """
        mem.read32(seg: int, off: int) -> int
        Описание: Считывает 32-битное двойное слово (uint32, Little-Endian) из физической памяти по адресу seg:off: младшие 16 бит возвращаются в AX, а старшие 16 бит загружаются в DX и сохраняются в [cs:in32_hi_word] для чтения через mem.read32_hi().
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти.
          - off: int: 16-битное смещение внутри сегмента (0..65532).
        Возвращает: int — младшее 16-битное слово (AX), при этом DX и [cs:in32_hi_word] содержат старшее 16-битное слово.
        Пример:
          lo = mem.read32(0x0800, 0x0000)
          hi = mem.read32_hi()
        """
        ctx.parent.used_functions.add('irq_sys_globals')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend([
            "    pop cx",
            "    push es",
            "    mov es, cx",
            "    mov ax, [es:bx]",
            "    mov dx, [es:bx + 2]",
            "    mov [cs:in32_hi_word], dx",
            "    pop es"
        ])
        return 'ax'

    @registry.register('mem', 'read32_hi', 'number', [])
    @registry.register('mem', 'peek32_hi', 'number', [])
    def gen_mem_read32_hi(ctx, args, is_stmt):
        """
        mem.read32_hi(seg: int = None, off: int = None) -> int
        Описание: Возвращает старшие 16 бит (биты 16..31) 32-битного двойного слова: без аргументов читает сохранённое слово из [cs:in32_hi_word] после mem.read32(), а с двумя аргументами (seg, off) напрямую читает слово по адресу seg:(off + 2).
        Возвращает: int — старшее 16-битное слово (0..65535).
        """
        ctx.parent.used_functions.add('irq_sys_globals')
        if not args:
            ctx.parent.asm_code.append("    mov ax, [cs:in32_hi_word]")
            return 'ax'
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'bx')
        ctx.parent.asm_code.extend([
            "    pop dx",
            "    push es",
            "    mov es, dx",
            "    mov ax, [es:bx + 2]",
            "    mov [cs:in32_hi_word], ax",
            "    pop es"
        ])
        return 'ax'

    @registry.register('mem', 'write32', 'none', [])
    @registry.register('mem', 'poke32', 'none', [])
    def gen_mem_write32(ctx, args, is_stmt):
        """
        mem.write32(seg: int, off: int, val_lo: int, val_hi: int = 0) -> None
        Описание: Записывает 32-битное двойное слово (uint32, Little-Endian) по адресу seg:off. Поддерживает как 3 аргумента (seg, off, val32_or_expr16), так и 4 аргумента (seg, off, lo16, hi16).
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти.
          - off: int: 16-битное смещение внутри сегмента (0..65532).
          - val_lo: int: 32-битная константа/выражение (при 3 аргументах) или младшее 16-битное слово lo16 (при 4 аргументах).
          - val_hi: int: Старшее 16-битное слово hi16 (при 4 аргументах).
        Возвращает: None.
        """
        if len(args) >= 4:
            ctx._generate_value_to_reg(args[0], 'ax')
            ctx.parent.asm_code.append("    push ax")
            ctx._generate_value_to_reg(args[1], 'ax')
            ctx.parent.asm_code.append("    push ax")
            ctx._generate_value_to_reg(args[2], 'ax')
            ctx.parent.asm_code.append("    push ax")
            ctx._generate_value_to_reg(args[3], 'cx')
            ctx.parent.asm_code.extend([
                "    pop ax",
                "    pop bx",
                "    pop dx",
                "    push es",
                "    mov es, dx",
                "    mov [es:bx], ax",
                "    mov [es:bx + 2], cx",
                "    pop es"
            ])
            return 'none'

        const_val = _eval_const_int32(args[2])
        if const_val is not None:
            u32 = const_val & 0xFFFFFFFF
            lo16 = u32 & 0xFFFF
            hi16 = (u32 >> 16) & 0xFFFF
            ctx._generate_value_to_reg(args[0], 'ax')
            ctx.parent.asm_code.append("    push ax")
            ctx._generate_value_to_reg(args[1], 'bx')
            ctx.parent.asm_code.extend([
                "    pop dx",
                "    push es",
                "    mov es, dx",
                f"    mov word [es:bx], 0x{lo16:04X}",
                f"    mov word [es:bx + 2], 0x{hi16:04X}",
                "    pop es"
            ])
            return 'none'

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
            "    mov [es:bx], ax",
            "    mov word [es:bx + 2], 0",
            "    pop es"
        ])
        return 'none'

    @registry.register('mem', 'xchg8', 'number', [])
    def gen_mem_xchg8(ctx, args, is_stmt):
        """
        mem.xchg8(seg: int, off: int, val: int) -> int
        Описание: Атомарно обменивает 8-битное значение val с ячейкой памяти seg:off (инструкция XCHG AL, [ES:BX], выставляющая аппаратный сигнал LOCK#) и возвращает прежнее значение ячейки. Используется для спин-блокировок (spinlock).
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти.
          - off: int: 16-битное смещение байта блокировки.
          - val: int: Новое 8-битное значение (например, 1 для захвата блокировки).
        Возвращает: int — старое значение байта до обмена (0..255).
        Пример:
          old = mem.xchg8(cpu.ds(), lock_addr, 1)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.extend([
            "    pop bx", "    pop dx", "    push es",
            "    mov es, dx", "    xor ah, ah", "    xchg al, [es:bx]", "    pop es"
        ])
        return 'ax'

    @registry.register('mem', 'xchg16', 'number', [])
    def gen_mem_xchg16(ctx, args, is_stmt):
        """
        mem.xchg16(seg: int, off: int, val: int) -> int
        Описание: Атомарно обменивает 16-битное слово val с ячейкой памяти seg:off (инструкция XCHG AX, [ES:BX]) и возвращает прежнее 16-битное значение ячейки.
        Параметры:
          - seg: int: 16-битный адрес сегмента памяти.
          - off: int: 16-битное смещение слова в памяти.
          - val: int: Новое 16-битное значение.
        Возвращает: int — старое 16-битное значение ячейки (0..65535).
        Пример:
          prev = mem.xchg16(cpu.ds(), flag_addr, 1)
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.extend([
            "    pop bx", "    pop dx", "    push es",
            "    mov es, dx", "    xchg ax, [es:bx]", "    pop es"
        ])
        return 'ax'

    @registry.register('mem', 'addr', 'number', [])
    def gen_mem_addr(ctx, args, is_stmt):
        """
        mem.addr(obj) -> int
        Описание: Возвращает 16-битный адрес (смещение в сегменте данных DS) переменной, массива, объекта или строкового литерала.
        Параметры:
          - obj: Переменная, массив, объект или строковый литерал.
        Возвращает: int — 16-битное смещение объекта в сегменте данных DS.
        Пример:
          buf_ptr = mem.addr(sector_buf)
        """
        if isinstance(args[0], Variable):
            var_info = ctx.parent.data_gen.get_variable(args[0].name)
            rt = ctx.parent.current_var_types.get(args[0].name, var_info.get('type', 'number'))
            vtype = var_info.get('type')
            curr_func = getattr(ctx.parent, 'current_function', None)
            func_params = getattr(ctx.parent, 'user_functions', {}).get(curr_func, ()) if curr_func else ()
            if 'label' in var_info:
                ctx.parent.asm_code.append(f"    mov ax, {var_info['label']}")
            elif (
                vtype == 'str_ptr'
                or rt == 'str_ptr'
                or str(vtype).startswith('object:')
                or str(rt).startswith('object:')
                or args[0].name in func_params
            ):
                ctx.parent.asm_code.append(f"    mov ax, [var_{var_info['id']}]")
            else:
                ctx.parent.asm_code.append(f"    mov ax, var_{var_info['id']}")
        elif isinstance(args[0], str):
            lbl = ctx.parent.data_gen.add_string(args[0])
            ctx.parent.asm_code.append(f"    mov ax, {lbl}")
        else:
            ctx._generate_value_to_reg(args[0], 'ax')
        return 'ax'

    def _emit_seg_reg_read(ctx, off_arg, seg_reg: str, width: int) -> str:
        if isinstance(off_arg, int) and not isinstance(off_arg, bool):
            off_imm = off_arg & 0xFFFF
            if width == 8:
                ctx.parent.asm_code.extend(["    xor ax, ax", f"    mov al, [{seg_reg}:{off_imm}]"])
            else:
                ctx.parent.asm_code.append(f"    mov ax, [{seg_reg}:{off_imm}]")
            return 'ax'
        if _is_simple_offset(ctx, off_arg):
            _emit_offset_to_bx(ctx, off_arg)
        else:
            ctx._generate_value_to_reg(off_arg, 'bx')
        if width == 8:
            ctx.parent.asm_code.extend(["    xor ax, ax", f"    mov al, [{seg_reg}:bx]"])
        else:
            ctx.parent.asm_code.append(f"    mov ax, [{seg_reg}:bx]")
        return 'ax'

    def _emit_seg_reg_write(ctx, off_arg, val_arg, seg_reg: str, width: int) -> str:
        if width == 8:
            warn_if_byte_truncation(ctx.parent, f'mem.{seg_reg}_write8', val_arg)
        size_kw = "byte" if width == 8 else "word"
        val_reg = "al" if width == 8 else "ax"
        val_mask = 0xFF if width == 8 else 0xFFFF
        if isinstance(off_arg, int) and not isinstance(off_arg, bool):
            off_imm = off_arg & 0xFFFF
            if isinstance(val_arg, int) and not isinstance(val_arg, bool):
                ctx.parent.asm_code.append(f"    mov {size_kw} [{seg_reg}:{off_imm}], {val_arg & val_mask}")
            else:
                ctx._generate_value_to_reg(val_arg, 'ax')
                ctx.parent.asm_code.append(f"    mov [{seg_reg}:{off_imm}], {val_reg}")
            return 'none'
        if _is_simple_offset(ctx, off_arg):
            if isinstance(val_arg, int) and not isinstance(val_arg, bool):
                _emit_offset_to_bx(ctx, off_arg)
                ctx.parent.asm_code.append(f"    mov {size_kw} [{seg_reg}:bx], {val_arg & val_mask}")
                return 'none'
            if _is_simple_atom(ctx, val_arg):
                _emit_offset_to_bx(ctx, off_arg)
                ctx._generate_value_to_reg(val_arg, 'ax')
                ctx.parent.asm_code.append(f"    mov [{seg_reg}:bx], {val_reg}")
                return 'none'
            ctx._generate_value_to_reg(val_arg, 'ax')
            ctx.parent.asm_code.append("    push ax")
            _emit_offset_to_bx(ctx, off_arg)
            ctx.parent.asm_code.extend(["    pop ax", f"    mov [{seg_reg}:bx], {val_reg}"])
            return 'none'
        ctx._generate_value_to_reg(val_arg, 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(off_arg, 'bx')
        ctx.parent.asm_code.extend(["    pop ax", f"    mov [{seg_reg}:bx], {val_reg}"])
        return 'none'

    for _seg_reg in ('fs', 'gs'):
        def _make_seg_rw(seg_name: str):
            @registry.register('mem', f'{seg_name}_read8', 'number', [])
            def _read8(ctx, args, is_stmt):
                """Считывает байт по адресу seg_reg:off без переключения ES (i386+)."""
                return _emit_seg_reg_read(ctx, args[0], seg_name, 8)

            @registry.register('mem', f'{seg_name}_write8', 'none', [])
            def _write8(ctx, args, is_stmt):
                """Записывает байт по адресу seg_reg:off без переключения ES (i386+)."""
                return _emit_seg_reg_write(ctx, args[0], args[1], seg_name, 8)

            @registry.register('mem', f'{seg_name}_read16', 'number', [])
            def _read16(ctx, args, is_stmt):
                """Считывает 16-битное слово по адресу seg_reg:off без переключения ES (i386+)."""
                return _emit_seg_reg_read(ctx, args[0], seg_name, 16)

            @registry.register('mem', f'{seg_name}_write16', 'none', [])
            def _write16(ctx, args, is_stmt):
                """Записывает 16-битное слово по адресу seg_reg:off без переключения ES (i386+)."""
                return _emit_seg_reg_write(ctx, args[0], args[1], seg_name, 16)

        _make_seg_rw(_seg_reg)
