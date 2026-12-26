# tensorlang/runtime/modules/color_mod.py


def register_module(registry):
    # =====================================================================
    # COLOR (Управление цветом консольного вывода VGA)
    # =====================================================================

    # color.set(c: int) -> None
    # Описание: Устанавливает активный цвет текста для последующих вызовов print() и input() в консольном режиме.
    # Параметры:
    #   - c: Константа или индекс цвета VGA (0..15, например GREEN, LIGHT_CYAN, YELLOW, WHITE).
    # Возвращает: None
    # Пример:
    #   color.set(LIGHT_GREEN)
    #   print("Успешно!")
    @registry.register('color', 'set', 'none', ['color_set'])
    def gen_color_set(ctx, args, is_stmt):
        """
        color.set(c: int) -> None
        Описание: Устанавливает активный цвет текста для последующих вызовов print() и input() в консольном режиме.
        Параметры:
        - c: Константа или индекс цвета VGA (0..15, например GREEN, LIGHT_CYAN, YELLOW, WHITE).
        Возвращает: None
        Пример:
        color.set(LIGHT_GREEN)
        print("Успешно!")
        """
        ctx._generate_color_or_value_to_reg(args[0], 'al')
        ctx.parent.asm_code.append("    call color_set")
        ctx.parent.color_mode_active = True
        return "none"

    # color.reset() -> None
    # Описание: Сбрасывает цвет консольного вывода обратно на стандартный ярко-белый (WHITE, 0x0F).
    # Возвращает: None
    # Пример:
    #   color.reset()
    @registry.register('color', 'reset', 'none', ['color_reset'])
    def gen_color_reset(ctx, args, is_stmt):
        """
        color.reset() -> None
        Описание: Сбрасывает цвет консольного вывода обратно на стандартный ярко-белый (WHITE, 0x0F).
        Возвращает: None
        Пример:
        color.reset()
        """
        ctx.parent.asm_code.extend(["    call color_reset"])
        ctx.parent.color_mode_active = False
        return "none"
