# tensorlang/runtime/modules/cpu_pkg/tasks_pmode.py
from tensorlang.ast import Variable


def register_tasks_pmode(registry):
    """Registers task switching, far calls, and protected-mode descriptor/CR0 intrinsics."""

    @registry.register('cpu', 'far_call', 'number', ['sys_tasks'])
    def gen_cpu_far_call(ctx, args, is_stmt):
        """
        cpu.far_call(seg: int, off: int, arg_ax: int = 0, arg_bx: int = 0) -> int
        Описание: Выполняет межсегментный вызов процедуры по адресу seg:off (CALL FAR) с настройкой DS=ES=SS=seg для дочерней программы и автоматическим восстановлением сегментов ядра при возврате.
        Параметры:
          - seg: int: Сегмент вызываемой программы или процедуры.
          - off: int: Смещение точки входа в сегменте seg.
          - arg_ax: int = 0: Значение, передаваемое в регистре AX (по умолчанию 0).
          - arg_bx: int = 0: Значение, передаваемое в регистре BX (по умолчанию 0).
        Возвращает: int — значение регистра AX после возврата из процедуры (RETF).
        Пример:
          rc = cpu.far_call(0x2000, 0x0000)
        """
        ctx.parent.used_functions.add('sys_tasks')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        if len(args) >= 3:
            ctx._generate_value_to_reg(args[2], 'ax')
            ctx.parent.asm_code.append("    push ax")
        else:
            ctx.parent.asm_code.append("    push 0")
        if len(args) >= 4:
            ctx._generate_value_to_reg(args[3], 'dx')
        else:
            ctx.parent.asm_code.append("    xor dx, dx")
        ctx.parent.asm_code.extend(["    pop cx", "    pop ax", "    pop bx", "    call sys_far_call_proc"])
        return 'ax'

    @registry.register('cpu', 'exec_process', 'number', ['sys_tasks'])
    def gen_cpu_exec_process(ctx, args, is_stmt):
        """
        cpu.exec_process(seg: int, off: int, child_sp: int = 0xFFFE) -> int
        Описание: Запускает дочерний процесс по адресу seg:off с переключением DS=ES=SS=seg и изолированным стеком child_sp, сохраняя родительский SS:SP реентерабельно на вершине стека дочернего процесса.
        """
        ctx.parent.used_functions.add('sys_tasks')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        if len(args) >= 3:
            ctx._generate_value_to_reg(args[2], 'ax')
            ctx.parent.asm_code.append("    push ax")
        else:
            ctx.parent.asm_code.append("    push 0xFFFE")
        ctx.parent.asm_code.extend(["    pop cx", "    pop ax", "    pop bx", "    call sys_exec_process_proc"])
        return 'ax'

    @registry.register('cpu', 'init_iret_frame', 'number', ['sys_tasks'])
    def gen_cpu_init_iret_frame(ctx, args, is_stmt):
        """
        cpu.init_iret_frame(seg: int, sp: int, ip: int, flags: int = 0x0202) -> int
        Описание: Формирует на стеке задачи (в сегменте seg по вершине sp) стартовый 12-словный IRET-кадр (FLAGS, CS, IP, AX..DI, DS, ES) для запуска новой задачи через прерывание таймера.
        Параметры:
          - seg: int: Сегмент кода, данных и стека создаваемой задачи.
          - sp: int: Начальная вершина стека задачи (например, 0xFFFE).
          - ip: int: Адрес функции точки входа задачи (полученный через cpu.func_addr).
          - flags: int = 0x0202: Начальное значение регистра FLAGS (0x0202 включает прерывания IF=1).
        Возвращает: int — новое значение указателя стека SP (sp - 24), готовое для irq.set_return_stack или cpu.switch_task.
        Пример:
          task_sp = cpu.init_iret_frame(cpu.cs(), 0x7000, cpu.func_addr(task_main), 0x0202)
        """
        ctx.parent.used_functions.add('sys_tasks')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        if len(args) >= 4:
            ctx._generate_value_to_reg(args[3], 'dx')
        else:
            ctx.parent.asm_code.append("    mov dx, 0x0202")
        ctx.parent.asm_code.extend(["    pop ax", "    pop di", "    pop bx", "    call sys_init_iret_frame_proc"])
        return 'ax'

    @registry.register('cpu', 'switch_task', 'none', ['sys_tasks'])
    def gen_cpu_switch_task(ctx, args, is_stmt):
        """
        cpu.switch_task(new_ss: int, new_sp: int) -> None
        Описание: Выполняет прямое переключение контекста стека на задачу с сегментом стека new_ss и указателем new_sp, восстанавливает регистры из IRET-кадра и передаёт управление через IRET.
        Параметры:
          - new_ss: int: Сегмент стека целевой задачи.
          - new_sp: int: Указатель стека целевой задачи (адрес сохранённого IRET-кадра).
        Возвращает: None.
        Пример:
          cpu.switch_task(next_ss, next_sp)
        """
        ctx.parent.used_functions.add('sys_tasks')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.extend(["    pop dx", "    xor si, si", "    call sys_switch_task_proc"])
        return 'none'

    @registry.register('cpu', 'func_addr', 'number', [])
    def gen_cpu_func_addr(ctx, args, is_stmt):
        """
        cpu.func_addr(fn) -> int
        Описание: Возвращает 16-битный адрес (смещение в сегменте кода CS) указанной функции TensorLang. Используется при создании потоков/задач и регистрации обработчиков.
        Параметры:
          - fn: Имя функции TensorLang.
        Возвращает: int — 16-битное смещение машинного кода функции.
        Пример:
          entry_ip = cpu.func_addr(worker_task)
        """
        if isinstance(args[0], Variable):
            if hasattr(ctx.parent, 'address_taken_funcs'):
                ctx.parent.address_taken_funcs.add(args[0].name)
            if args[0].name in getattr(ctx.parent, 'user_functions', {}):
                ctx.parent.asm_code.append(f"    mov ax, user_func_{args[0].name}")
                return 'ax'
            try:
                ctx.parent.data_gen.get_variable(args[0].name)
            except Exception:
                ctx.parent.asm_code.append(f"    mov ax, user_func_{args[0].name}")
                return 'ax'
        ctx._generate_value_to_reg(args[0], 'ax')
        return 'ax'

    @registry.register('cpu', 'lgdt', 'none', ['irq_sys_globals'])
    def gen_cpu_lgdt(ctx, args, is_stmt):
        """
        cpu.lgdt(limit: int, base_lo: int, base_hi: int = 0) -> None
        Описание: Загружает 48-битный дескриптор глобальной таблицы дескрипторов (GDTR) инструкцией LGDT (16-битный предел limit и 32-битный физический адрес base_hi:base_lo).
        Параметры:
          - limit: int: Размер таблицы GDT в байтах минус 1 (например, 23 для 3 дескрипторов).
          - base_lo: int: Младшие 16 бит линейного базового адреса таблицы GDT.
          - base_hi: int = 0: Старшие 16 бит линейного базового адреса таблицы GDT.
        Возвращает: None.
        Пример:
          cpu.lgdt(23, mem.addr(gdt_table), 0)
        """
        ctx.parent.used_functions.add('irq_sys_globals')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        if len(args) >= 3:
            ctx._generate_value_to_reg(args[2], 'cx')
        else:
            ctx.parent.asm_code.append("    xor cx, cx")
        ctx.parent.asm_code.extend([
            "    pop bx", "    pop ax", "    mov [cs:sys_gdtr_buf], ax",
            "    mov [cs:sys_gdtr_buf+2], bx", "    mov [cs:sys_gdtr_buf+4], cx", "    lgdt [cs:sys_gdtr_buf]",
        ])
        return 'none'

    @registry.register('cpu', 'lidt', 'none', ['irq_sys_globals'])
    def gen_cpu_lidt(ctx, args, is_stmt):
        """
        cpu.lidt(limit: int, base_lo: int, base_hi: int = 0) -> None
        Описание: Загружает 48-битный регистр таблицы дескрипторов прерываний (IDTR) инструкцией LIDT.
        Параметры:
          - limit: int: Размер таблицы прерываний в байтах минус 1 (для IVT реального режима — 0x03FF).
          - base_lo: int: Младшие 16 бит линейного базового адреса таблицы.
          - base_hi: int = 0: Старшие 16 бит линейного базового адреса таблицы.
        Возвращает: None.
        Пример:
          cpu.lidt(0x03FF, 0x0000, 0x0000)
        """
        ctx.parent.used_functions.add('irq_sys_globals')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        if len(args) >= 3:
            ctx._generate_value_to_reg(args[2], 'cx')
        else:
            ctx.parent.asm_code.append("    xor cx, cx")
        ctx.parent.asm_code.extend([
            "    pop bx", "    pop ax", "    mov [cs:sys_idtr_buf], ax",
            "    mov [cs:sys_idtr_buf+2], bx", "    mov [cs:sys_idtr_buf+4], cx", "    lidt [cs:sys_idtr_buf]",
        ])
        return 'none'

    @registry.register('cpu', 'cr0_read', 'number', [])
    def gen_cpu_cr0_read(ctx, args, is_stmt):
        """
        cpu.cr0_read() -> int
        Описание: Считывает младшие 16 бит системного управляющего регистра CR0 (бит 0 — PE, Protected Mode Enable).
        Возвращает: int — младшие 16 бит регистра CR0.
        Пример:
          cr0 = cpu.cr0_read()
        """
        ctx.parent.asm_code.append("    mov eax, cr0")
        return 'ax'

    @registry.register('cpu', 'cr0_write', 'none', [])
    def gen_cpu_cr0_write(ctx, args, is_stmt):
        """
        cpu.cr0_write(val: int) -> None
        Описание: Записывает младшие 16 бит системного управляющего регистра CR0 (с сохранением старших 16 бит EAX). Используется для включения или выключения защищённого режима (бит PE = 1).
        Параметры:
          - val: int: Новое 16-битное значение младшего слова CR0.
        Возвращает: None.
        Пример:
          cpu.cr0_write(cpu.cr0_read() | 1)
        """
        ctx._generate_value_to_reg(args[0], 'bx')
        ctx.parent.asm_code.extend(["    mov eax, cr0", "    mov ax, bx", "    mov cr0, eax"])
        return 'none'