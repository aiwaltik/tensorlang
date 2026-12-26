# tensorlang/runtime/modules/irq_pkg/vectors_context.py
from tensorlang.ast import Variable


def register_vectors_context(registry):
    """Registers IVT vector management, caller context, and scheduler hooks on 'irq'."""

    @registry.register('irq', 'get_vector_off', 'number', [])
    def gen_get_vector_off(ctx, args, is_stmt):
        """
        irq.get_vector_off(vec: int) -> int
        Описание: Считывает 16-битное смещение (offset) обработчика прерывания для вектора vec из таблицы векторов прерываний IVT (физический адрес 0000:(vec * 4)).
        Параметры:
          - vec: int: Номер вектора прерывания (0..255).
        Возвращает: int — 16-битное смещение обработчика (IP).
        Пример:
          old_off = irq.get_vector_off(0x08)
        """
        ctx._generate_value_to_reg(args[0], 'bx')
        ctx.parent.asm_code.extend([
            "    shl bx, 2", "    push es", "    xor ax, ax",
            "    mov es, ax", "    mov ax, [es:bx]", "    pop es",
        ])
        return "ax"

    @registry.register('irq', 'get_vector_seg', 'number', [])
    def gen_get_vector_seg(ctx, args, is_stmt):
        """
        irq.get_vector_seg(vec: int) -> int
        Описание: Считывает 16-битный сегмент (segment) обработчика прерывания для вектора vec из таблицы векторов прерываний IVT (физический адрес 0000:(vec * 4 + 2)).
        Параметры:
          - vec: int: Номер вектора прерывания (0..255).
        Возвращает: int — 16-битный сегмент обработчика (CS).
        Пример:
          old_seg = irq.get_vector_seg(0x08)
        """
        ctx._generate_value_to_reg(args[0], 'bx')
        ctx.parent.asm_code.extend([
            "    shl bx, 2", "    push es", "    xor ax, ax",
            "    mov es, ax", "    mov ax, [es:bx + 2]", "    pop es",
        ])
        return "ax"

    @registry.register('irq', 'set_vector', 'none', [])
    def gen_set_vector(ctx, args, is_stmt):
        """
        irq.set_vector(vec: int, seg: int, off: int) -> None
        Описание: Атомарно (с временным запретом прерываний CLI/POPF) записывает пару сегмент:смещение (seg:off) в таблицу векторов прерываний IVT по адресу 0000:(vec * 4).
        Параметры:
          - vec: int: Номер вектора прерывания (0..255).
          - seg: int: 16-битный сегмент кода обработчика (CS).
          - off: int: 16-битное смещение обработчика (IP).
        Возвращает: None.
        Пример:
          irq.set_vector(0x08, old_seg, old_off)
        """
        for arg in (args[0], args[1], args[2]):
            ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop cx", "    pop dx", "    pop bx", "    shl bx, 2",
            "    push es", "    pushf", "    cli",
            "    xor ax, ax", "    mov es, ax",
            "    mov [es:bx], cx", "    mov [es:bx + 2], dx",
            "    popf", "    pop es",
        ])
        return "none"

    @registry.register('irq', 'install', 'none', ['irq_sys_globals'])
    def gen_install(ctx, args, is_stmt):
        """
        irq.install(vec: int, handler_fn) -> None
        Описание: Устанавливает функцию с декоратором @irq.handler (её сгенерированный ISR-трамплин с сохранением регистров и IRET) в таблицу векторов прерываний IVT по номеру вектора vec.
        Параметры:
          - vec: int: Номер вектора прерывания (например, 0x20 для таймера IRQ0 после ремаппинга PIC, 0x21 для клавиатуры IRQ1, 0x80 для системных вызовов).
          - handler_fn: Имя функции-обработчика с декоратором @irq.handler.
        Возвращает: None.
        Пример:
          irq.install(0x20, on_timer_irq)
        """
        if len(args) >= 2 and isinstance(args[1], Variable) and args[1].name in getattr(ctx.parent, 'user_functions', {}):
            fn_name = args[1].name
            ctx.parent.address_taken_funcs.add(fn_name)
            if hasattr(ctx.parent, 'isr_installed_funcs'):
                ctx.parent.isr_installed_funcs.add(fn_name)
            ctx._generate_value_to_reg(args[0], 'bx')
            ctx.parent.asm_code.extend([
                "    shl bx, 2", "    push es", "    pushf", "    cli",
                "    xor ax, ax", "    mov es, ax",
                f"    mov word [es:bx], isr_stub_{fn_name}", "    mov [es:bx + 2], cs",
                "    popf", "    pop es",
            ])
        else:
            ctx._generate_value_to_reg(args[0], 'ax')
            ctx.parent.asm_code.append("    push ax")
            ctx._generate_value_to_reg(args[1], 'cx')
            ctx.parent.asm_code.extend([
                "    pop bx", "    shl bx, 2", "    push es", "    pushf", "    cli",
                "    xor ax, ax", "    mov es, ax",
                "    mov [es:bx], cx", "    mov [es:bx + 2], cs",
                "    popf", "    pop es",
            ])
        return "none"

    for reg in ('cs', 'ds', 'es', 'ss', 'sp'):
        @registry.register('irq', f'caller_{reg}', 'number', ['irq_sys_globals'])
        def _gen_caller_reg(ctx, args, is_stmt, _r=reg):
            ctx.parent.asm_code.append(f"    mov ax, [cs:irq_caller_{_r}]")
            return "ax"
        _gen_caller_reg.__doc__ = f"irq.caller_{reg}() -> int\nОписание: Возвращает сохранённое значение регистра {reg.upper()} прерванной задачи внутри обработчика @irq.handler.\nВозвращает: int — 16-битное значение регистра {reg.upper()} прерванного потока.\nПример:\n  val = irq.caller_{reg}()"

    @registry.register('irq', 'set_return_regs', 'none', ['irq_sys_globals'])
    def gen_set_return_regs(ctx, args, is_stmt):
        """
        irq.set_return_regs(ax: int, bx: int = 0, cx: int = 0, dx: int = 0) -> None
        Описание: Изменяет сохранённые на стеке в IRET-кадре регистры AX, BX, CX, DX прерванной задачи. Используется внутри обработчика системных вызовов (@irq.handler) для возврата результатов вызывающей программе.
        Параметры:
          - ax: int: Возвращаемое значение регистра AX.
          - bx: int = 0: Возвращаемое значение регистра BX.
          - cx: int = 0: Возвращаемое значение регистра CX.
          - dx: int = 0: Возвращаемое значение регистра DX.
        Возвращает: None.
        Пример:
          irq.set_return_regs(result_code, 0, 0, 0)
        """
        vals = [args[0], args[1] if len(args) >= 2 else 0, args[2] if len(args) >= 3 else 0, args[3] if len(args) >= 4 else 0]
        for val in vals:
            ctx._generate_value_to_reg(val, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop word [cs:irq_out_dx]", "    pop word [cs:irq_out_cx]",
            "    pop word [cs:irq_out_bx]", "    pop word [cs:irq_out_ax]",
            "    push es",
            "    mov es, [cs:irq_caller_ss]", "    mov bx, [cs:irq_caller_sp]",
            "    mov ax, [cs:irq_out_ax]", "    mov [es:bx + 16], ax",
            "    mov ax, [cs:irq_out_bx]", "    mov [es:bx + 10], ax",
            "    mov ax, [cs:irq_out_cx]", "    mov [es:bx + 14], ax",
            "    mov ax, [cs:irq_out_dx]", "    mov [es:bx + 12], ax",
            "    pop es",
        ])
        return "none"

    @registry.register('irq', 'set_return_stack', 'none', ['irq_sys_globals'])
    def gen_set_return_stack(ctx, args, is_stmt):
        """
        irq.set_return_stack(ss: int, sp: int) -> None
        Описание: Подменяет стек возврата (SS:SP) перед выходом из обработчика прерывания (@irq.handler) по инструкции IRET. Основа вытесняющей многозадачности (планировщик сохраняет irq.caller_ss()/caller_sp() текущей задачи и передаёт стек следующей задачи).
        Параметры:
          - ss: int: Сегмент стека следующей выполняемой задачи.
          - sp: int: Указатель вершины стека (IRET-кадра) следующей задачи.
        Возвращает: None.
        Пример:
          irq.set_return_stack(next_task_ss, next_task_sp)
        """
        for arg in (args[0], args[1]):
            ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop word [cs:irq_override_sp]",
            "    pop word [cs:irq_override_ss]",
            "    mov byte [cs:irq_has_override], 1",
        ])
        return "none"

    @registry.register('irq', 'eoi', 'none', [])
    def gen_eoi(ctx, args, is_stmt):
        """
        irq.eoi(irq_line: int = 0) -> None
        Описание: Отправляет команду завершения аппаратного прерывания End-Of-Interrupt (0x20) контроллеру прерываний 8259A PIC (в порт 0x20 для Master PIC, а при irq_line >= 8 — также в порт 0xA0 для Slave PIC).
        Параметры:
          - irq_line: int = 0: Номер аппаратной линии IRQ (0..15, по умолчанию 0 — таймер).
        Возвращает: None.
        Пример:
          irq.eoi(0)
        """
        if not args or isinstance(args[0], int):
            if args and isinstance(args[0], int) and args[0] >= 8:
                ctx.parent.asm_code.extend(["    mov al, 0x20", "    out 0xA0, al"])
            ctx.parent.asm_code.extend(["    mov al, 0x20", "    out 0x20, al"])
        else:
            ctx._generate_value_to_reg(args[0], 'ax')
            lbl = ctx.parent.get_new_label_id()
            ctx.parent.asm_code.extend([
                "    cmp ax, 8", f"    jb .eoi_master_{lbl}",
                "    mov al, 0x20", "    out 0xA0, al",
                f".eoi_master_{lbl}:", "    mov al, 0x20", "    out 0x20, al",
            ])
        return "none"
