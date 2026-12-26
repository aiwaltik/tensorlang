# tensorlang/runtime/modules/math_mod.py
from tensorlang.ast import Variable

def register_module(registry):
    # =====================================================================
    # MATH (Тригонометрия и математика с фиксированной точкой)
    # =====================================================================

    # math.sin(angle: int) -> int
    # Описание: Вычисляет синус угла в градусах с помощью быстрой целочисленной таблицы (результат масштабирован x100 в диапазоне -100..100).
    # Параметры:
    #   - angle: Угол в градусах (0..360).
    # Возвращает: int — значение sin(angle) * 100.
    # Пример:
    #   s = math.sin(90)  # 100
    @registry.register('math', 'sin', 'number', ['sin'])
    def gen_math_sin(ctx, args, is_stmt):
        """
        math.sin(angle: int) -> int
        Описание: Вычисляет синус угла в градусах с помощью быстрой целочисленной таблицы (результат масштабирован x100 в диапазоне -100..100).
        Параметры:
        - angle: Угол в градусах (0..360).
        Возвращает: int — значение sin(angle) * 100.
        Пример:
        s = math.sin(90)  # 100
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    call sin")
        return "ax"

    # math.cos(angle: int) -> int
    # Описание: Вычисляет косинус угла в градусах с помощью целочисленной таблицы (результат масштабирован x100 в диапазоне -100..100).
    # Параметры:
    #   - angle: Угол в градусах (0..360).
    # Возвращает: int — значение cos(angle) * 100.
    # Пример:
    #   c = math.cos(0)  # 100
    @registry.register('math', 'cos', 'number', ['cos', 'sin'])
    def gen_math_cos(ctx, args, is_stmt):
        """
        math.cos(angle: int) -> int
        Описание: Вычисляет косинус угла в градусах с помощью целочисленной таблицы (результат масштабирован x100 в диапазоне -100..100).
        Параметры:
        - angle: Угол в градусах (0..360).
        Возвращает: int — значение cos(angle) * 100.
        Пример:
        c = math.cos(0)  # 100
        """
        ctx._generate_value_to_reg(args[0], 'ax')
        ctx.parent.asm_code.append("    call cos")
        return "ax"

    # math.radians(degrees: float | int) -> float
    # Описание: Переводит угол из градусов в радианы в формате 32-битного числа с фиксированной точкой 16.16 (degrees * pi / 180).
    # Параметры:
    #   - degrees: Значение угла в градусах (int или float).
    # Возвращает: float — угол в радианах (16.16 fixed-point).
    # Пример:
    #   rad = math.radians(180)
    @registry.register('math', 'radians', 'float', ['math_radians', 'float_mul', 'float_div'])
    def gen_math_radians(ctx, args, is_stmt):
        """
        math.radians(degrees: float | int) -> float
        Описание: Переводит угол из градусов в радианы в формате 32-битного числа с фиксированной точкой 16.16 (degrees * pi / 180).
        Параметры:
        - degrees: Значение угла в градусах (int или float).
        Возвращает: float — угол в радианах (16.16 fixed-point).
        Пример:
        rad = math.radians(180)
        """
        # Загружаем аргумент как float в регистры dx:ax
        ctx._load_float_operand(args[0], 'dx:ax')
        ctx.parent.asm_code.append("    call math_radians")
        return "dx:ax"
