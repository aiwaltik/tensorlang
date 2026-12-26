# tensorlang/runtime/modules/random_mod.py
from tensorlang.ast import Variable

def register_module(registry):
    # =====================================================================
    # RANDOM (Генератор псевдослучайных чисел)
    # =====================================================================

    # random.random() -> int
    # Описание: Генерирует 16-битное псевдослучайное целое число на основе системного таймера и линейного конгруэнтного генератора (LCG).
    # Возвращает: int — псевдослучайное 16-битное число.
    # Пример:
    #   r = random.random()
    @registry.register('random', 'random', 'number', ['random'])
    def gen_random_random(ctx, args, is_stmt):
        """
        random.random() -> int
        Описание: Генерирует 16-битное псевдослучайное целое число на основе системного таймера и линейного конгруэнтного генератора (LCG).
        Возвращает: int — псевдослучайное 16-битное число.
        Пример:
        r = random.random()
        """
        ctx.parent.asm_code.append("    call random")
        return "ax"

    # random.randint(min: int, max: int) -> int
    # Описание: Возвращает псевдослучайное целое число в заданном диапазоне [min, max] включительно.
    # Параметры:
    #   - min: Нижняя граница диапазона (включительно).
    #   - max: Верхняя граница диапазона (включительно).
    # Возвращает: int — случайное число от min до max.
    # Пример:
    #   dice = random.randint(1, 6)
    @registry.register('random', 'randint', 'number', ['randint', 'random'])
    def gen_random_randint(ctx, args, is_stmt):
        """
        random.randint(min: int, max: int) -> int
        Описание: Возвращает псевдослучайное целое число в заданном диапазоне [min, max] включительно.
        Параметры:
        - min: Нижняя граница диапазона (включительно).
        - max: Верхняя граница диапазона (включительно).
        Возвращает: int — случайное число от min до max.
        Пример:
        dice = random.randint(1, 6)
        """
        ctx._generate_value_to_reg(args[0], 'bx')
        ctx._generate_value_to_reg(args[1], 'cx')
        ctx.parent.asm_code.append("    call randint")
        return "ax"

    @registry.register('random', 'random_float', 'float', ['random'])
    def gen_random_float(ctx, args, is_stmt):
        """
        random.random() -> float
        Описание: Генерирует псевдослучайное число с плавающей точкой в диапазоне [0.0, 1.0) в формате 16.16 fixed-point.
        Возвращает: float — случайное число от 0.0 до 1.0.
        """
        ctx.parent.asm_code.append("    call random")
        ctx.parent.asm_code.append("    xor dx, dx")
        return "dx:ax"

    @registry.register('random', 'seed', 'none', ['random'])
    def gen_random_seed(ctx, args, is_stmt):
        """
        random.seed(val: int = 0) -> None
        Описание: Инициализирует генератор псевдослучайных чисел заданным зерном (seed).
        """
        if args:
            ctx._generate_value_to_reg(args[0], 'ax')
            ctx.parent.asm_code.extend([
                "    test ax, ax",
                "    jnz $+5",
                "    mov ax, 1",
                "    mov [random_seed], ax",
            ])
        else:
            ctx.parent.asm_code.append("    mov word [random_seed], 0")
        return "none"
