# tensorlang/runtime/modules/vga_mod.py


def _emit_vga_scroll(ctx, args, bios_func: str) -> str:
    ctx._generate_value_to_reg(args[0], 'ax')
    ctx.parent.asm_code.append("    mov ch, al")
    ctx._generate_value_to_reg(args[1], 'ax')
    ctx.parent.asm_code.append("    mov dh, al")
    ctx._generate_color_or_value_to_reg(args[2], 'ax')
    ctx.parent.asm_code.extend([
        "    mov bh, al",
        "    shl bh, 4",
        "    or bh, 0x0F",
        "    mov al, 1",
        "    mov cl, 0",
        "    mov dl, 79",
        f"    mov ah, {bios_func}",
        "    int 0x10"
    ])
    return "none"


def register_module(registry):
    # =====================================================================
    # VGA (Графический и текстовый видеодрайвер BIOS / 0xA000)
    # =====================================================================

    # vga.init(mode: int) -> None
    # Описание: Инициализирует видеорежим VGA через BIOS INT 10h (0x03 — текстовый 80x25 с CP866, 0x13 — графический 320x200x256).
    # Параметры:
    #   - mode: Код видеорежима (0x03 для текста, 0x13 для графики 320x200).
    # Возвращает: None
    # Пример:
    #   vga.init(0x13)
    @registry.register('vga', 'init', 'none', ['load_cp866_font'])
    def gen_vga_init(ctx, args, is_stmt):
        """
        vga.init(mode: int) -> None
        Описание: Инициализирует видеорежим VGA через BIOS INT 10h (0x03 — текстовый 80x25 с CP866, 0x13 — графический 320x200x256).
        Параметры:
        - mode: Код видеорежима (0x03 для текста, 0x13 для графики 320x200).
        Возвращает: None
        Пример:
        vga.init(0x13)
        """
        ctx.parent.used_functions.add('load_cp866_font')
        ctx._generate_value_to_reg(args[0], 'ax')
        lbl = ctx.parent.get_new_label_id()
        ctx.parent.asm_code.extend([
            "    mov [current_vga_mode], al",
            "    mov ah, 0x00",
            "    int 0x10",
            "    cmp byte [current_vga_mode], 0x03",
            f"    jne .not_mode3_{lbl}",
            "    call load_cp866_font",
            f".not_mode3_{lbl}:"
        ])
        return "none"

    # vga.set_font(font_id: int) -> None
    # Описание: Устанавливает активный системный шрифт CP866 и перезагружает таблицу глифов в текстовом режиме 0x03.
    # Параметры:
    #   - font_id: Индекс шрифта (0 — стандартный, 1 — альтернативный).
    # Возвращает: None
    # Пример:
    #   vga.set_font(1)
    @registry.register('vga', 'set_font', 'none', ['load_cp866_font'])
    @registry.register(None, 'set_font', 'none', ['load_cp866_font'])
    def gen_vga_set_font(ctx, args, is_stmt):
        """
        vga.set_font(font_id: int) -> None
        Описание: Устанавливает активный системный шрифт CP866 и перезагружает таблицу глифов в текстовом режиме 0x03.
        Параметры:
        - font_id: Индекс шрифта (0 — стандартный, 1 — альтернативный).
        Возвращает: None
        Пример:
        vga.set_font(1)
        """
        ctx.parent.used_functions.add('load_cp866_font')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.extend([
            "    push es",
            "    push bx",
            "    xor bx, bx",
            "    mov es, bx",
            "    mov [es:0x04F6], al",
            "    pop bx",
            "    pop es",
            "    call load_cp866_font"
        ])
        return "none"

    # vga.get_font() -> int
    # Описание: Возвращает индекс текущего выбранного системного шрифта из области данных BIOS (0x04F6).
    # Возвращает: int — индекс активного шрифта.
    # Пример:
    #   f = vga.get_font()
    @registry.register('vga', 'get_font', 'number', [])
    @registry.register(None, 'get_font', 'number', [])
    def gen_vga_get_font(ctx, args, is_stmt):
        """
        vga.get_font() -> int
        Описание: Возвращает индекс текущего выбранного системного шрифта из области данных BIOS (0x04F6).
        Возвращает: int — индекс активного шрифта.
        Пример:
        f = vga.get_font()
        """
        ctx.parent.asm_code.extend([
            "    push es",
            "    xor ax, ax",
            "    mov es, ax",
            "    mov al, [es:0x04F6]",
            "    xor ah, ah",
            "    pop es"
        ])
        return "ax"

    # vga.use_buffer() -> None
    # Описание: Включает режим двойной буферизации (Double Buffering) с теневым видеобуфером по сегменту 0x8000 и очищает его.
    # Возвращает: None
    # Пример:
    #   vga.init(0x13)
    #   vga.use_buffer()
    @registry.register('vga', 'use_buffer', 'none', [])
    @registry.register('vga', 'buffer', 'none', [])
    @registry.register('vga', 'double_buffer', 'none', [])
    def gen_vga_use_buffer(ctx, args, is_stmt):
        """
        vga.use_buffer() -> None
        Описание: Включает режим двойной буферизации (Double Buffering) с теневым видеобуфером по сегменту 0x8000 и очищает его.
        Возвращает: None
        Пример:
        vga.init(0x13)
        vga.use_buffer()
        """
        ctx.parent.asm_code.extend([
            "    mov word [vga_framebuffer], 0x8000",
            "    push ax",
            "    push cx",
            "    push di",
            "    push es",
            "    mov ax, 0x8000",
            "    mov es, ax",
            "    xor di, di",
            "    xor ax, ax",
            "    mov cx, 32000",
            "    cld",
            "    rep stosw",
            "    pop es",
            "    pop di",
            "    pop cx",
            "    pop ax"
        ])
        return "none"

    # vga.flip() -> None
    # Описание: Копирует содержимое теневого буфера (0x8000) в реальную видеопамять VGA (0xA000) для плавной отрисовки кадра без мерцания.
    # Возвращает: None
    # Пример:
    #   vga.flip()
    @registry.register('vga', 'flip', 'none', ['vga_flip'])
    def gen_vga_flip(ctx, args, is_stmt):
        """
        vga.flip() -> None
        Описание: Копирует содержимое теневого буфера (0x8000) в реальную видеопамять VGA (0xA000) для плавной отрисовки кадра без мерцания.
        Возвращает: None
        Пример:
        vga.flip()
        """
        ctx.parent.asm_code.append("    call vga_flip_proc")
        return "none"

    # vga.reset() -> None
    # Описание: Сбрасывает графический видеорежим обратно в стандартный текстовый режим 0x03 (80x25), восстанавливает курсор и очищает экран.
    # Возвращает: None
    # Пример:
    #   vga.reset()
    @registry.register('vga', 'reset', 'none', ['load_cp866_font', 'clear_screen', 'color_reset'])
    def gen_vga_reset(ctx, args, is_stmt):
        """
        vga.reset() -> None
        Описание: Сбрасывает графический видеорежим обратно в стандартный текстовый режим 0x03 (80x25), восстанавливает курсор и очищает экран.
        Возвращает: None
        Пример:
        vga.reset()
        """
        ctx.parent.used_functions.update(['load_cp866_font', 'clear_screen', 'color_reset'])
        ctx.parent.asm_code.extend([
            "    mov word [vga_framebuffer], 0xA000",
            "    mov ax, 0x0003",
            "    int 0x10",
            "    call load_cp866_font",
            "    mov ah, 0x01",
            "    mov cx, 0x0607",
            "    int 0x10",
            "    call clear_screen",
            "    mov byte [current_vga_mode], 0x03",
            "    call color_reset"
        ])
        ctx.parent.color_mode_active = False
        return "none"

    # vga.pixel(x: int, y: int, color: int) -> None
    # Описание: Устанавливает цвет одного пикселя по координатам (x, y) в активном видеобуфере VGA 320x200.
    # Параметры:
    #   - x: Координата по горизонтали (0..319).
    #   - y: Координата по вертикали (0..199).
    #   - color: Индекс цвета палитры VGA (0..255 или константа WHITE, RED и др.).
    # Возвращает: None
    # Пример:
    #   vga.pixel(160, 100, WHITE)
    @registry.register('vga', 'pixel', 'none', ['vga_prim'])
    def gen_vga_pixel(ctx, args, is_stmt):
        """
        vga.pixel(x: int, y: int, color: int) -> None
        Описание: Устанавливает цвет одного пикселя по координатам (x, y) в активном видеобуфере VGA 320x200.
        Параметры:
        - x: Координата по горизонтали (0..319).
        - y: Координата по вертикали (0..199).
        - color: Индекс цвета палитры VGA (0..255 или константа WHITE, RED и др.).
        Возвращает: None
        Пример:
        vga.pixel(160, 100, WHITE)
        """
        ctx.parent.used_functions.add('vga_prim')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_color_or_value_to_reg(args[2], 'bx')
        ctx.parent.asm_code.extend([
            "    pop ax",
            "    pop cx",
            "    call vga_pixel_proc"
        ])
        return "none"

    # vga.fill_rect(x: int, y: int, w: int, h: int, color: int) -> None
    # Описание: Быстро заливает прямоугольную область сплошным цветом в графическом режиме 0x13 с использованием строковых инструкций процессора (REP STOSB).
    # Параметры:
    #   - x: Левая координата X (0..319).
    #   - y: Верхняя координата Y (0..199).
    #   - w: Ширина прямоугольника в пикселях.
    #   - h: Высота прямоугольника в пикселях.
    #   - color: Цвет заливки (0..255).
    # Возвращает: None
    # Пример:
    #   vga.fill_rect(20, 20, 100, 60, BLUE)
    @registry.register('vga', 'fill_rect', 'none', ['vga_prim'])
    def gen_vga_fill_rect(ctx, args, is_stmt):
        """
        vga.fill_rect(x: int, y: int, w: int, h: int, color: int) -> None
        Описание: Быстро заливает прямоугольную область сплошным цветом в графическом режиме 0x13 с использованием строковых инструкций процессора (REP STOSB).
        Параметры:
        - x: Левая координата X (0..319).
        - y: Верхняя координата Y (0..199).
        - w: Ширина прямоугольника в пикселях.
        - h: Высота прямоугольника в пикселях.
        - color: Цвет заливки (0..255).
        Возвращает: None
        Пример:
        vga.fill_rect(20, 20, 100, 60, BLUE)
        """
        ctx.parent.used_functions.add('vga_prim')
        for i, arg in enumerate(args):
            if i == 4:
                ctx._generate_color_or_value_to_reg(arg, 'ax')
            else:
                ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")

        ctx.parent.asm_code.extend([
            "    pop ax",
            "    pop bx",
            "    pop cx",
            "    pop dx",
            "    pop si",
            "    call vga_fill_rect_proc"
        ])
        return "none"

    @registry.register('vga', 'rect', 'none', ['vga_prim'])
    def gen_vga_rect(ctx, args, is_stmt):
        """
        vga.rect(x: int, y: int, w: int, h: int, color: int) -> None
        Описание: Рисует контур прямоугольника (x, y, w, h) толщиной 1 пиксель в режиме 0x13 с полным 2D-отсечением к границам 320x200.
        """
        ctx.parent.used_functions.add('vga_prim')
        for i, arg in enumerate(args):
            if i == 4:
                ctx._generate_color_or_value_to_reg(arg, 'ax')
            else:
                ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")

        ctx.parent.asm_code.extend([
            "    pop ax",
            "    pop bx",
            "    pop cx",
            "    pop dx",
            "    pop si",
            "    call vga_rect_proc"
        ])
        return "none"

    @registry.register('vga', 'line', 'none', ['vga_prim'])
    def gen_vga_line(ctx, args, is_stmt):
        """
        vga.line(x0: int, y0: int, x1: int, y1: int, color: int) -> None
        Описание: Рисует отрезок от (x0, y0) до (x1, y1) алгоритмом Брезенхэма в режиме 0x13 с безопасным отсечением к 320x200.
        """
        ctx.parent.used_functions.add('vga_prim')
        for i, arg in enumerate(args):
            if i == 4:
                ctx._generate_color_or_value_to_reg(arg, 'ax')
            else:
                ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")

        ctx.parent.asm_code.extend([
            "    pop ax",
            "    pop bx",
            "    pop cx",
            "    pop dx",
            "    pop si",
            "    call vga_line_proc"
        ])
        return "none"

    # vga.draw(x: int, y: int, w: int, h: int, color: int) -> None
    # Описание: Универсальная отрисовка залитого блока: в текстовом режиме 0x03 рисует псевдографическими символами 0xDB, а в графическом 0x13 — пикселями.
    # Параметры:
    #   - x: Начальная координата X (колонка или пиксель).
    #   - y: Начальная координата Y (строка или пиксель).
    #   - w: Ширина области.
    #   - h: Высота области.
    #   - color: Цвет отрисовки.
    # Возвращает: None
    # Пример:
    #   vga.draw(10, 5, 20, 10, CYAN)
    @registry.register('vga', 'draw', 'none', ['vga_prim'])
    def gen_vga_draw(ctx, args, is_stmt):
        """
        vga.draw(x: int, y: int, w: int, h: int, color: int) -> None
        Описание: Универсальная отрисовка залитого блока: в текстовом режиме 0x03 рисует псевдографическими символами 0xDB, а в графическом 0x13 — пикселями.
        Параметры:
        - x: Начальная координата X (колонка или пиксель).
        - y: Начальная координата Y (строка или пиксель).
        - w: Ширина области.
        - h: Высота области.
        - color: Цвет отрисовки.
        Возвращает: None
        Пример:
        vga.draw(10, 5, 20, 10, CYAN)
        """
        ctx.parent.used_functions.add('vga_prim')
        for i, arg in enumerate(args):
            if i == 4:
                ctx._generate_color_or_value_to_reg(arg, 'ax')
            else:
                ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop bx", "    pop di", "    pop si", "    pop dx", "    pop cx",
            "    call vga_draw_proc"
        ])
        return "none"

    # vga.text(col: int, row: int, text: str, fg: int, bg: int) -> None
    # Описание: Выводит строку в текстовом видеорежиме по координатам знакоместа (col, row) с заданным цветом текста и фона через BIOS INT 10h.
    # Параметры:
    #   - col: Колонка текста (0..79).
    #   - row: Строка текста (0..24).
    #   - text: Выводимая текстовая строка.
    #   - fg: Цвет символов (0..15).
    #   - bg: Цвет фона (0..15).
    # Возвращает: None
    # Пример:
    #   vga.text(10, 5, "LamaOS", WHITE, BLUE)
    @registry.register('vga', 'text', 'none', ['vga_prim'])
    def gen_vga_text(ctx, args, is_stmt):
        """
        vga.text(col: int, row: int, text: str, fg: int, bg: int) -> None
        Описание: Выводит строку в текстовом видеорежиме по координатам знакоместа (col, row) с заданным цветом текста и фона через BIOS INT 10h.
        Параметры:
        - col: Колонка текста (0..79).
        - row: Строка текста (0..24).
        - text: Выводимая текстовая строка.
        - fg: Цвет символов (0..15).
        - bg: Цвет фона (0..15).
        Возвращает: None
        Пример:
        vga.text(10, 5, "LamaOS", WHITE, BLUE)
        """
        ctx.parent.used_functions.add('vga_prim')
        ctx._generate_value_to_reg(args[0], 'cx')
        ctx.parent.asm_code.append("    push cx")
        ctx._generate_value_to_reg(args[1], 'dx')
        ctx.parent.asm_code.append("    push dx")
        ctx._generate_color_or_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_color_or_value_to_reg(args[4], 'ax')
        ctx.parent.asm_code.extend(["    pop bx", "    shl al, 4", "    or bl, al", "    push bx"])
        ctx._load_string_arg(args[2], 'si')
        ctx.parent.asm_code.extend([
            "    pop bx",
            "    pop dx",
            "    pop cx",
            "    call vga_text_proc"
        ])
        return "none"

    # vga.draw_text(x: int, y: int, text: str, color: int) -> None
    # Описание: Попиксельно отрисовывает текстовую строку шрифтом 8x8 в графическом режиме 0x13 (с прозрачным фоном) в текущий видеобуфер.
    # Параметры:
    #   - x: Координата X в пикселях (0..319).
    #   - y: Координата Y в пикселях (0..199).
    #   - text: Строка для отрисовки.
    #   - color: Индекс цвета символов (0..255).
    # Возвращает: None
    # Пример:
    #   vga.draw_text(16, 16, "Score: 100", YELLOW)
    @registry.register('vga', 'draw_text', 'none', ['vga_prim'])
    def gen_vga_draw_text(ctx, args, is_stmt):
        """
        vga.draw_text(x: int, y: int, text: str, color: int) -> None
        Описание: Попиксельно отрисовывает текстовую строку шрифтом 8x8 в графическом режиме 0x13 (с прозрачным фоном) в текущий видеобуфер.
        Параметры:
        - x: Координата X в пикселях (0..319).
        - y: Координата Y в пикселях (0..199).
        - text: Строка для отрисовки.
        - color: Индекс цвета символов (0..255).
        Возвращает: None
        Пример:
        vga.draw_text(16, 16, "Score: 100", YELLOW)
        """
        ctx.parent.used_functions.add('vga_prim')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_color_or_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._load_string_arg(args[2], 'si')
        ctx.parent.asm_code.extend([
            "    pop bx",
            "    pop dx",
            "    pop cx",
            "    call vga_draw_text_proc"
        ])
        return "none"

    # vga.scroll_up(top_row: int, bottom_row: int, bg_color: int) -> None
    # Описание: Прокручивает текстовое окно вверх на 1 строку в диапазоне строк [top_row..bottom_row] через BIOS INT 10h (AH=06h).
    # Параметры:
    #   - top_row: Верхняя строка области прокрутки (0..24).
    #   - bottom_row: Нижняя строка области прокрутки (0..24).
    #   - bg_color: Цвет фона освобождающейся строки.
    # Возвращает: None
    # Пример:
    #   vga.scroll_up(1, 23, BLACK)
    @registry.register('vga', 'scroll_up', 'none', [])
    def gen_vga_scroll_up(ctx, args, is_stmt):
        """
        vga.scroll_up(top_row: int, bottom_row: int, bg_color: int) -> None
        Описание: Прокручивает текстовое окно вверх на 1 строку в диапазоне строк [top_row..bottom_row] через BIOS INT 10h (AH=06h).
        Параметры:
        - top_row: Верхняя строка области прокрутки (0..24).
        - bottom_row: Нижняя строка области прокрутки (0..24).
        - bg_color: Цвет фона освобождающейся строки.
        Возвращает: None
        Пример:
        vga.scroll_up(1, 23, BLACK)
        """
        return _emit_vga_scroll(ctx, args, '0x06')

    # vga.scroll_down(top_row: int, bottom_row: int, bg_color: int) -> None
    # Описание: Прокручивает текстовое окно вниз на 1 строку в диапазоне строк [top_row..bottom_row] через BIOS INT 10h (AH=07h).
    # Параметры:
    #   - top_row: Верхняя строка области прокрутки (0..24).
    #   - bottom_row: Нижняя строка области прокрутки (0..24).
    #   - bg_color: Цвет фона освобождающейся строки.
    # Возвращает: None
    # Пример:
    #   vga.scroll_down(1, 23, BLACK)
    @registry.register('vga', 'scroll_down', 'none', [])
    def gen_vga_scroll_down(ctx, args, is_stmt):
        """
        vga.scroll_down(top_row: int, bottom_row: int, bg_color: int) -> None
        Описание: Прокручивает текстовое окно вниз на 1 строку в диапазоне строк [top_row..bottom_row] через BIOS INT 10h (AH=07h).
        Параметры:
        - top_row: Верхняя строка области прокрутки (0..24).
        - bottom_row: Нижняя строка области прокрутки (0..24).
        - bg_color: Цвет фона освобождающейся строки.
        Возвращает: None
        Пример:
        vga.scroll_down(1, 23, BLACK)
        """
        return _emit_vga_scroll(ctx, args, '0x07')

    @registry.register('vga', 'hline', 'none', ['vga_prim'])
    def gen_vga_hline(ctx, args, is_stmt):
        """
        vga.hline(x: int, y: int, w: int, color: int) -> None
        Описание: Быстро рисует горизонтальную линию длиной w пикселей от (x, y) в режиме 0x13 через REP STOSB.
        """
        ctx.parent.used_functions.add('vga_prim')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_color_or_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.extend([
            "    pop cx",
            "    pop dx",
            "    pop bx",
            "    call vga_hline_proc"
        ])
        return "none"

    @registry.register('vga', 'vline', 'none', ['vga_prim'])
    def gen_vga_vline(ctx, args, is_stmt):
        """
        vga.vline(x: int, y: int, h: int, color: int) -> None
        Описание: Быстро рисует вертикальную линию высотой h пикселей от (x, y) в режиме 0x13 с шагом +320 байт.
        """
        ctx.parent.used_functions.add('vga_prim')
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[2], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_color_or_value_to_reg(args[3], 'ax')
        ctx.parent.asm_code.extend([
            "    pop cx",
            "    pop dx",
            "    pop bx",
            "    call vga_vline_proc"
        ])
        return "none"

    @registry.register('vga', 'get_pixel', 'number', [])
    def gen_vga_get_pixel(ctx, args, is_stmt):
        """
        vga.get_pixel(x: int, y: int) -> int
        Описание: Считывает индекс цвета пикселя (0..255) по координатам (x, y) из текущего видеобуфера VGA.
        """
        lbl = ctx.parent.get_new_label_id()
        ctx._generate_value_to_reg(args[0], 'cx')
        ctx.parent.asm_code.append("    push cx")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.extend([
            "    pop cx",
            "    cmp cx, 320",
            f"    jae .gpix_oob_{lbl}",
            "    cmp ax, 200",
            f"    jae .gpix_oob_{lbl}",
            "    push es",
            "    push di",
            "    mov di, [vga_framebuffer]",
            "    mov es, di",
            "    imul di, ax, 320",
            "    add di, cx",
            "    mov al, [es:di]",
            "    xor ah, ah",
            "    pop di",
            "    pop es",
            f"    jmp .gpix_done_{lbl}",
            f".gpix_oob_{lbl}:",
            "    xor ax, ax",
            f".gpix_done_{lbl}:"
        ])
        return "ax"

    @registry.register('vga', 'vsync', 'none', [])
    def gen_vga_vsync(ctx, args, is_stmt):
        """
        vga.vsync() -> None
        Описание: Ожидает начала обратного хода луча по вертикали (Vertical Retrace) через порт VGA 0x03DA.
        """
        lbl = ctx.parent.get_new_label_id()
        ctx.parent.asm_code.extend([
            "    push ax",
            "    push dx",
            "    mov dx, 0x03DA",
            f".vsync_end_{lbl}:",
            "    in al, dx",
            "    test al, 0x08",
            f"    jnz .vsync_end_{lbl}",
            f".vsync_start_{lbl}:",
            "    in al, dx",
            "    test al, 0x08",
            f"    jz .vsync_start_{lbl}",
            "    pop dx",
            "    pop ax"
        ])
        return "none"

    @registry.register('vga', 'set_palette', 'none', [])
    def gen_vga_set_palette(ctx, args, is_stmt):
        """
        vga.set_palette(idx: int, r: int, g: int, b: int) -> None
        Описание: Программирует регистры DAC VGA (0x03C8/0x03C9) для индекса палитры idx (6-битные компоненты R, G, B 0..63).
        """
        for arg in args:
            ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop cx",
            "    pop bx",
            "    pop si",
            "    pop ax",
            "    push dx",
            "    mov dx, 0x03C8",
            "    out dx, al",
            "    mov dx, 0x03C9",
            "    mov ax, si",
            "    and al, 0x3F",
            "    out dx, al",
            "    mov al, bl",
            "    and al, 0x3F",
            "    out dx, al",
            "    mov al, cl",
            "    and al, 0x3F",
            "    out dx, al",
            "    pop dx"
        ])
        return "none"

    # ustr(num: int) -> str
    # Описание: Преобразует беззнаковое 16-битное целое число (uint16, 0..65535) в строковое десятичное представление.
    # Параметры:
    #   - num: Беззнаковое целое число для преобразования.
    # Возвращает: str — строка с десятичным представлением числа.
    # Пример:
    #   s = ustr(65535)
    @registry.register(None, 'ustr', 'string', ['uint_to_string'])
    def gen_ustr(ctx, args, is_stmt):
        """
        ustr(num: int) -> str
        Описание: Преобразует беззнаковое 16-битное целое число (uint16, 0..65535) в строковое десятичное представление.
        Параметры:
        - num: Беззнаковое целое число для преобразования.
        Возвращает: str — строка с десятичным представлением числа.
        Пример:
        s = ustr(65535)
        """
        ctx.parent.data_gen.require_str_buffer()
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.extend(["    mov di, str_buffer_temp", "    call uint_to_string", "    mov si, str_buffer_temp"])
        return "si"

    # vga.fill_seg(dst_seg: int, color: int) -> None
    @registry.register('vga', 'fill_seg', 'none', [])
    def gen_vga_fill_seg(ctx, args, is_stmt):
        """
        vga.fill_seg(dst_seg: int, color: int) -> None
        Описание: Быстро заливает полный буфер VGA Mode 13h (64000 байт = 32000 слов) в сегменте dst_seg цветом color через REP STOSW.
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.extend([
            "    pop bx",
            "    mov ah, al",
            "    push es",
            "    push di",
            "    mov es, bx",
            "    xor di, di",
            "    mov cx, 32000",
            "    cld",
            "    rep stosw",
            "    pop di",
            "    pop es",
        ])
        return "none"

    # vga.copy_seg(dst_seg: int, src_seg: int) -> None
    @registry.register('vga', 'copy_seg', 'none', [])
    def gen_vga_copy_seg(ctx, args, is_stmt):
        """
        vga.copy_seg(dst_seg: int, src_seg: int) -> None
        Описание: Быстро копирует полный кадр VGA Mode 13h (64000 байт = 32000 слов) из src_seg в dst_seg через REP MOVSW.
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    push ax")
        ctx._generate_value_to_reg(args[1], 'ax')
        ctx.parent.asm_code.extend([
            "    pop bx",
            "    push ds",
            "    push es",
            "    push si",
            "    push di",
            "    mov ds, ax",
            "    mov es, bx",
            "    xor si, si",
            "    xor di, di",
            "    mov cx, 32000",
            "    cld",
            "    rep movsw",
            "    pop di",
            "    pop si",
            "    pop es",
            "    pop ds",
        ])
        return "none"

    # vga.draw_span(seg: int, y: int, x0: int, x1: int, color: int) -> None
    @registry.register('vga', 'draw_span', 'none', [])
    def gen_vga_draw_span(ctx, args, is_stmt):
        """
        vga.draw_span(seg: int, y: int, x0: int, x1: int, color: int) -> None
        Описание: Отрисовывает горизонтальный отрезок (span) в сегменте seg (320x200) с отсечением по экрану через REP STOSB.
        """
        lbl = ctx.parent.get_new_label_id()
        for arg in args:
            ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop ax",         # color
            "    pop cx",         # x1
            "    pop bx",         # x0
            "    pop dx",         # y
            "    pop si",         # seg
            "    push es",
            "    push di",
            "    cmp dx, 0",
            f"    jl .span_done_{lbl}",
            "    cmp dx, 200",
            f"    jge .span_done_{lbl}",
            "    cmp bx, cx",
            f"    jle .span_ord_{lbl}",
            "    xchg bx, cx",
            f".span_ord_{lbl}:",
            "    cmp cx, 0",
            f"    jl .span_done_{lbl}",
            "    cmp bx, 320",
            f"    jge .span_done_{lbl}",
            "    cmp bx, 0",
            f"    jge .span_l_ok_{lbl}",
            "    xor bx, bx",
            f".span_l_ok_{lbl}:",
            "    cmp cx, 319",
            f"    jle .span_r_ok_{lbl}",
            "    mov cx, 319",
            f".span_r_ok_{lbl}:",
            "    sub cx, bx",
            "    inc cx",
            "    mov di, dx",
            "    shl di, 6",
            "    shl dx, 8",
            "    add di, dx",
            "    add di, bx",
            "    mov es, si",
            "    cld",
            "    rep stosb",
            f".span_done_{lbl}:",
            "    pop di",
            "    pop es",
        ])
        return "none"

    # vga.draw_column(seg: int, x: int, y0: int, y1: int, color: int) -> None
    @registry.register('vga', 'draw_column', 'none', [])
    def gen_vga_draw_column(ctx, args, is_stmt):
        """
        vga.draw_column(seg: int, x: int, y0: int, y1: int, color: int) -> None
        Описание: Отрисовывает вертикальный отрезок (column) в сегменте seg (320x200) с отсечением по экрану — базовый примитив для raycaster.
        """
        lbl = ctx.parent.get_new_label_id()
        for arg in args:
            ctx._generate_value_to_reg(arg, 'ax')
            ctx.parent.asm_code.append("    push ax")
        ctx.parent.asm_code.extend([
            "    pop ax",         # color
            "    pop cx",         # y1
            "    pop dx",         # y0
            "    pop bx",         # x
            "    pop si",         # seg
            "    push es",
            "    push di",
            "    cmp bx, 0",
            f"    jl .col_done_{lbl}",
            "    cmp bx, 320",
            f"    jge .col_done_{lbl}",
            "    cmp dx, cx",
            f"    jle .col_ord_{lbl}",
            "    xchg dx, cx",
            f".col_ord_{lbl}:",
            "    cmp cx, 0",
            f"    jl .col_done_{lbl}",
            "    cmp dx, 200",
            f"    jge .col_done_{lbl}",
            "    cmp dx, 0",
            f"    jge .col_t_ok_{lbl}",
            "    xor dx, dx",
            f".col_t_ok_{lbl}:",
            "    cmp cx, 199",
            f"    jle .col_b_ok_{lbl}",
            "    mov cx, 199",
            f".col_b_ok_{lbl}:",
            "    sub cx, dx",
            "    inc cx",
            "    mov di, dx",
            "    shl di, 6",
            "    shl dx, 8",
            "    add di, dx",
            "    add di, bx",
            "    mov es, si",
            f".col_loop_{lbl}:",
            "    mov [es:di], al",
            "    add di, 320",
            f"    loop .col_loop_{lbl}",
            f".col_done_{lbl}:",
            "    pop di",
            "    pop es",
        ])
        return "none"
