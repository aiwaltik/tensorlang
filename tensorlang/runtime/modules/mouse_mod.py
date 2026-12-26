# tensorlang/runtime/modules/mouse_mod.py
from tensorlang.ast import Variable

def register_module(registry):
    # =====================================================================
    # MOUSE (Драйвер аппаратной мыши PS/2)
    # =====================================================================

    # mouse.init() -> None
    # Описание: Инициализирует аппаратный контроллер мыши PS/2 (порты 0x60/0x64 и прерывание INT 15h/IRQ12) и устанавливает начальные координаты курсора.
    # Возвращает: None
    # Пример:
    #   mouse.init()
    @registry.register('mouse', 'init', 'none', [])
    def gen_mouse_init(ctx, args, is_stmt):
        """
        mouse.init() -> None
        Описание: Инициализирует аппаратный контроллер мыши PS/2 (порты 0x60/0x64 и прерывание INT 15h/IRQ12) и устанавливает начальные координаты курсора.
        Возвращает: None
        Пример:
        mouse.init()
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.append("    call mouse_init_proc")
        return "none"

    # mouse.scroll() -> int
    # Описание: Возвращает накопленное смещение колеса прокрутки мыши (ось Z) с момента последнего чтения и обнуляет дельту.
    # Возвращает: int — дельта прокрутки колеса (положительная или отрицательная, 0 если прокрутки не было).
    # Пример:
    #   dz = mouse.scroll()
    @registry.register('mouse', 'scroll', 'number', [])
    @registry.register('mouse', 'z', 'number', [])
    def gen_mouse_scroll(ctx, args, is_stmt):
        """
        mouse.scroll() -> int
        Описание: Возвращает накопленное смещение колеса прокрутки мыши (ось Z) с момента последнего чтения и обнуляет дельту.
        Возвращает: int — дельта прокрутки колеса (положительная или отрицательная, 0 если прокрутки не было).
        Пример:
        dz = mouse.scroll()
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.extend([
            "    call mouse_sync_kcb_proc",
            "    mov ax, [mouse_scroll_delta]",
            "    mov word [mouse_scroll_delta], 0"
        ])
        return "ax"

    # mouse.update() -> None
    # Описание: Опрашивает контроллер PS/2, считывает пакеты перемещения и обновляет экранные координаты (mouse.x, mouse.y) и состояние кнопок.
    # Возвращает: None
    # Пример:
    #   mouse.update()
    @registry.register('mouse', 'update', 'none', ['vga_flip'])
    def gen_mouse_update(ctx, args, is_stmt):
        """
        mouse.update() -> None
        Описание: Опрашивает контроллер PS/2, считывает пакеты перемещения и обновляет экранные координаты (mouse.x, mouse.y) и состояние кнопок.
        Возвращает: None
        Пример:
        mouse.update()
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.used_functions.add('vga_flip')
        ctx.parent.asm_code.append("    call mouse_update_proc")
        return "none"

    # mouse.x() -> int
    # Описание: Возвращает текущую горизонтальную координату X курсора мыши на экране (0..319).
    # Возвращает: int — координата X.
    # Пример:
    #   mx = mouse.x()
    @registry.register('mouse', 'x', 'number', [])
    def gen_mouse_x(ctx, args, is_stmt):
        """
        mouse.x() -> int
        Описание: Возвращает текущую горизонтальную координату X курсора мыши на экране (0..319).
        Возвращает: int — координата X.
        Пример:
        mx = mouse.x()
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.extend([
            "    call mouse_sync_kcb_proc",
            "    mov ax, [mouse_x]"
        ])
        return "ax"

    # mouse.y() -> int
    # Описание: Возвращает текущую вертикальную координату Y курсора мыши на экране (0..199).
    # Возвращает: int — координата Y.
    # Пример:
    #   my = mouse.y()
    @registry.register('mouse', 'y', 'number', [])
    def gen_mouse_y(ctx, args, is_stmt):
        """
        mouse.y() -> int
        Описание: Возвращает текущую вертикальную координату Y курсора мыши на экране (0..199).
        Возвращает: int — координата Y.
        Пример:
        my = mouse.y()
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.extend([
            "    call mouse_sync_kcb_proc",
            "    mov ax, [mouse_y]"
        ])
        return "ax"

    # mouse.click() -> int
    # Описание: Проверяет нажатие левой кнопки мыши (ЛКМ).
    # Возвращает: int — 1 если левая кнопка мыши нажата, 0 если отпущена.
    # Пример:
    #   if mouse.click():
    #       print("Клик!")
    @registry.register('mouse', 'click', 'number', [])
    def gen_mouse_click(ctx, args, is_stmt):
        """
        mouse.click() -> int
        Описание: Проверяет нажатие левой кнопки мыши (ЛКМ).
        Возвращает: int — 1 если левая кнопка мыши нажата, 0 если отпущена.
        Пример:
        if mouse.click():
            print("Клик!")
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.extend([
            "    call mouse_sync_kcb_proc",
            "    xor ax, ax",
            "    mov al, [mouse_buttons]",
            "    and ax, 1"
        ])
        return "ax"

    @registry.register('mouse', 'rclick', 'number', [])
    @registry.register('mouse', 'right_click', 'number', [])
    def gen_mouse_rclick(ctx, args, is_stmt):
        """
        mouse.rclick() -> int
        Описание: Проверяет нажатие правой кнопки мыши (ПКМ).
        Возвращает: int — 1 если правая кнопка мыши нажата, 0 если отпущена.
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.extend([
            "    call mouse_sync_kcb_proc",
            "    xor ax, ax",
            "    mov al, [mouse_buttons]",
            "    shr al, 1",
            "    and ax, 1"
        ])
        return "ax"

    # mouse.set_sens(sens: int) -> None
    # Описание: Устанавливает коэффициент чувствительности (делитель скорости) мыши в системной области памяти (0x04F2).
    # Параметры:
    #   - sens: Значение чувствительности (минимум 4).
    # Возвращает: None
    # Пример:
    #   mouse.set_sens(8)
    @registry.register('mouse', 'set_sens', 'none', [])
    @registry.register('mouse', 'sens', 'none', [])
    def gen_mouse_set_sens(ctx, args, is_stmt):
        """
        mouse.set_sens(sens: int) -> None
        Описание: Устанавливает коэффициент чувствительности (делитель скорости) мыши в системной области памяти (0x04F2).
        Параметры:
        - sens: Значение чувствительности (минимум 4).
        Возвращает: None
        Пример:
        mouse.set_sens(8)
        """
        ctx.parent.used_functions.add('mouse')
        ctx._generate_value_to_reg(args[0], 'ax')
        lbl = ctx.parent.get_new_label_id()
        ctx.parent.asm_code.extend([
            "    cmp ax, 4",
            f"    jge .m_sens_valid_{lbl}",
            "    mov ax, 4",
            f".m_sens_valid_{lbl}:",
            "    push es",
            "    push bx",
            "    xor bx, bx",
            "    mov es, bx",
            "    mov [es:0x04F2], ax",
            "    pop bx",
            "    pop es"
        ])
        return "none"

    # mouse.get_sens() -> int
    # Описание: Считывает текущее значение чувствительности мыши из системной области памяти (0x04F2).
    # Возвращает: int — текущая чувствительность мыши.
    # Пример:
    #   s = mouse.get_sens()
    @registry.register('mouse', 'get_sens', 'number', [])
    def gen_mouse_get_sens(ctx, args, is_stmt):
        """
        mouse.get_sens() -> int
        Описание: Считывает текущее значение чувствительности мыши из системной области памяти (0x04F2).
        Возвращает: int — текущая чувствительность мыши.
        Пример:
        s = mouse.get_sens()
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.extend([
            "    push es",
            "    push bx",
            "    xor bx, bx",
            "    mov es, bx",
            "    mov ax, [es:0x04F2]",
            "    pop bx",
            "    pop es"
        ])
        return "ax"

    # mouse.draw(x: int, y: int) -> None
    # Описание: Сохраняет фон под курсором и отрисовывает графический спрайт стрелки мыши по координатам (x, y).
    # Параметры:
    #   - x: Координата X курсора (0..319).
    #   - y: Координата Y курсора (0..199).
    # Возвращает: None
    # Пример:
    #   mouse.draw(mouse.x(), mouse.y())
    @registry.register('mouse', 'draw', 'none', ['vga_flip'])
    def gen_mouse_draw(ctx, args, is_stmt):
        """
        mouse.draw(x: int, y: int) -> None
        Описание: Сохраняет фон под курсором и отрисовывает графический спрайт стрелки мыши по координатам (x, y).
        Параметры:
        - x: Координата X курсора (0..319).
        - y: Координата Y курсора (0..199).
        Возвращает: None
        Пример:
        mouse.draw(mouse.x(), mouse.y())
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.used_functions.add('vga_flip')
        ctx._generate_value_to_reg(args[0], 'cx')
        ctx.parent.asm_code.append("    push cx")
        ctx._generate_value_to_reg(args[1], 'dx')
        ctx.parent.asm_code.extend([
            "    pop cx",
            "    call mouse_draw_proc"
        ])
        return "none"

    # mouse.erase() -> None
    # Описание: Стирает нарисованный курсор мыши, восстанавливая сохранённый участок фона.
    # Возвращает: None
    # Пример:
    #   mouse.erase()
    @registry.register('mouse', 'erase', 'none', [])
    def gen_mouse_erase(ctx, args, is_stmt):
        """
        mouse.erase() -> None
        Описание: Стирает нарисованный курсор мыши, восстанавливая сохранённый участок фона.
        Возвращает: None
        Пример:
        mouse.erase()
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.append("    call mouse_erase_proc")
        return "none"

    # mouse.shutdown() / mouse.hide() -> None
    # Описание: Стирает курсор мыши, отключает потоковую передачу PS/2 в автономном режиме и восстанавливает вектор INT 0x74 (IRQ12).
    # Возвращает: None
    @registry.register('mouse', 'shutdown', 'none', [])
    @registry.register('mouse', 'hide', 'none', [])
    def gen_mouse_shutdown(ctx, args, is_stmt):
        """
        mouse.shutdown() -> None
        Описание: Безопасно завершает работу драйвера мыши, отключает PS/2 отчёты в автономном режиме и восстанавливает исходный вектор прерывания INT 0x74 (IRQ12).
        Возвращает: None
        Пример:
        mouse.shutdown()
        """
        ctx.parent.used_functions.add('mouse')
        ctx.parent.asm_code.append("    call mouse_shutdown_proc")
        return "none"
