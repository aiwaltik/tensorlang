# tensorlang/runtime/modules/time_mod.py


def _emit_rtc_bcd_field(ctx, bcd_reg: str) -> str:
    ctx.parent.used_functions.add('time')
    ctx.parent.asm_code.extend([
        "    push bx",
        "    push cx",
        "    push dx",
        "    mov ah, 0x02",
        "    int 0x1A",
        f"    mov al, {bcd_reg}",
        "    mov bl, al",
        "    shr al, 4",
        "    mov bh, 10",
        "    mul bh",
        "    and bl, 0x0F",
        "    add al, bl",
        "    xor ah, ah",
        "    pop dx",
        "    pop cx",
        "    pop bx"
    ])
    return "ax"


def register_module(registry):
    # =====================================================================
    # TIME (RTC CMOS / BIOS INT 1Ah / PIT 8253)
    # =====================================================================

    @registry.register('time', 'time', 'float', ['timeit_default_timer'])
    @registry.register('time', 'default_timer', 'float', ['timeit_default_timer'])
    @registry.register('time', 'monotonic', 'float', ['timeit_default_timer'])
    @registry.register('time', 'perf_counter', 'float', ['timeit_default_timer'])
    @registry.register('time', 'process_time', 'float', ['timeit_default_timer'])
    def gen_time_default_timer(ctx, args, is_stmt):
        """
        time.time() -> float
        Описание: Возвращает высокоточное время в секундах (формат с фиксированной точкой 16.16 в DX:AX), объединяя счётчик тиков BIOS [0x046C] и аппаратный счётчик PIT канала 0 (порт 0x40).
        Возвращает: float — время в секундах (DX:AX).
        Пример:
        t = time.time()
        """
        ctx.parent.asm_code.append("    call timeit_default_timer")
        return "dx:ax"

    @registry.register('time', 'ticks', 'number', ['read_timer_ticks'])
    def gen_time_ticks(ctx, args, is_stmt):
        """
        time.ticks() -> int
        Описание: Возвращает количество тиков системного таймера BIOS (PIT ~18.2 Гц) с полуночи через прерывание INT 1Ah (AH=00h).
        Возвращает: int — 32-битный счётчик тиков таймера (DX:AX).
        Пример:
        t = time.ticks()
        """
        ctx.parent.asm_code.append("    call read_timer_ticks")
        return "dx:ax"

    @registry.register('time', 'hour', 'number', [])
    def gen_time_hour(ctx, args, is_stmt):
        """
        time.hour() -> int
        Описание: Считывает текущий час (0..23) из часов реального времени RTC CMOS через BIOS INT 1Ah (AH=02h) с декодированием из BCD.
        Возвращает: int — текущий час (0..23).
        Пример:
        h = time.hour()
        """
        return _emit_rtc_bcd_field(ctx, 'ch')

    @registry.register('time', 'minute', 'number', [])
    def gen_time_minute(ctx, args, is_stmt):
        """
        time.minute() -> int
        Описание: Считывает текущую минуту (0..59) из часов реального времени RTC CMOS через BIOS INT 1Ah (AH=02h) с декодированием из BCD.
        Возвращает: int — текущая минута (0..59).
        Пример:
        m = time.minute()
        """
        return _emit_rtc_bcd_field(ctx, 'cl')

    @registry.register('time', 'second', 'number', [])
    def gen_time_second(ctx, args, is_stmt):
        """
        time.second() -> int
        Описание: Считывает текущую секунду (0..59) из часов реального времени RTC CMOS через BIOS INT 1Ah (AH=02h) с декодированием из BCD.
        Возвращает: int — текущая секунда (0..59).
        Пример:
        s = time.second()
        """
        return _emit_rtc_bcd_field(ctx, 'dh')

    @registry.register('time', 'now', 'string', [])
    @registry.register('time', 'str', 'string', [])
    def gen_time_str(ctx, args, is_stmt):
        """
        time.now() -> str
        Описание: Возвращает текущее системное время часов реального времени RTC CMOS в виде отформатированной строки "HH:MM:SS".
        Возвращает: str — строка текущего времени в формате "ЧЧ:ММ:СС".
        Пример:
        print(time.now())
        """
        ctx.parent.used_functions.add('time')
        ctx.parent.asm_code.extend([
            "    push ax",
            "    push bx",
            "    push cx",
            "    push dx",
            "    push di",
            "    mov ah, 0x02",
            "    int 0x1A",
            "    mov di, time_buffer",
            "    mov al, ch",
            "    shr al, 4",
            "    add al, '0'",
            "    mov [di], al",
            "    mov al, ch",
            "    and al, 0x0F",
            "    add al, '0'",
            "    mov [di + 1], al",
            "    mov al, cl",
            "    shr al, 4",
            "    add al, '0'",
            "    mov [di + 3], al",
            "    mov al, cl",
            "    and al, 0x0F",
            "    add al, '0'",
            "    mov [di + 4], al",
            "    mov al, dh",
            "    shr al, 4",
            "    add al, '0'",
            "    mov [di + 6], al",
            "    mov al, dh",
            "    and al, 0x0F",
            "    add al, '0'",
            "    mov [di + 7], al",
            "    pop di",
            "    pop dx",
            "    pop cx",
            "    pop bx",
            "    pop ax",
            "    mov si, time_buffer"
        ])
        return "si"

    def _emit_struct_time_call(ctx, args, is_gmt: bool):
        ctx.parent.used_functions.add('rtc_time')
        ctx.parent.used_functions.add('timeit_default_timer')
        if len(args) == 10 and isinstance(args[0], str):
            for i in range(9):
                val = int(args[i + 1]) & 0xFFFF
                ctx.parent.asm_code.append(f"    mov word [rtc_struct_fields + {i * 2}], {val}")
            ctx.parent.asm_code.append("    mov word [rtc_fields_valid], 1")
            str_lbl = ctx.data_gen.add_string(args[0])
            ctx.parent.asm_code.append(f"    mov si, {str_lbl}")
            return "si"
        if len(args) == 3:
            ctx._load_float_operand(args[0], 'dx:ax')
            ctx.parent.asm_code.append("    mov ax, dx")
            off_lo = int(args[1]) & 0xFFFF
            off_hi = int(args[2]) & 0xFFFF
            ctx.parent.asm_code.append(f"    mov bx, {off_lo}")
            ctx.parent.asm_code.append(f"    mov cx, {off_hi}")
            ctx.parent.asm_code.append("    call rtc_gmtime_ts" if is_gmt else "    call rtc_localtime_ts")
            return "si"
        if len(args) >= 1:
            arg0 = args[0]
            if ctx._get_expr_type(arg0) == 'float':
                ctx._load_float_operand(arg0, 'dx:ax')
                ctx.parent.asm_code.append("    mov ax, dx")
                ctx.parent.asm_code.append("    xor bx, bx")
                ctx.parent.asm_code.append("    xor cx, cx")
                ctx.parent.asm_code.append("    call rtc_gmtime_ts" if is_gmt else "    call rtc_localtime_ts")
            else:
                ctx._generate_value_to_reg(arg0, 'ax')
                ctx.parent.asm_code.append("    call rtc_gmtime_secs" if is_gmt else "    call rtc_localtime_secs")
            return "si"
        ctx.parent.asm_code.append("    call rtc_gmtime_str" if is_gmt else "    call rtc_localtime_str")
        return "si"

    @registry.register('time', 'localtime', 'str_ptr', ['rtc_time', 'timeit_default_timer'])
    @registry.register('time', 'struct_time', 'str_ptr', ['rtc_time', 'timeit_default_timer'])
    @registry.register('time', 'strptime', 'str_ptr', ['rtc_time', 'timeit_default_timer'])
    def gen_time_localtime(ctx, args, is_stmt):
        """
        time.localtime(secs: float = None) -> struct_time
        Описание: Преобразует секунды с начала эпохи (или текущие дату и время RTC CMOS при отсутствии аргумента) в структуру локального времени time.struct_time(tm_year=..., tm_mon=..., tm_mday=..., tm_hour=..., tm_min=..., tm_sec=..., tm_wday=..., tm_yday=..., tm_isdst=0).
        Параметры:
        - secs: float | int = None — количество секунд с начала эпохи (необязательно; по умолчанию текущее время).
        Возвращает: struct_time — структура локального времени.
        Пример:
        print(time.localtime())
        """
        return _emit_struct_time_call(ctx, args, is_gmt=False)

    @registry.register('time', 'gmtime', 'str_ptr', ['rtc_time', 'timeit_default_timer'])
    def gen_time_gmtime(ctx, args, is_stmt):
        """
        time.gmtime(secs: float = None) -> struct_time
        Описание: Преобразует секунды с начала эпохи (или текущее время при отсутствии аргумента) в структуру времени UTC time.struct_time(...).
        Параметры:
        - secs: float | int = None — количество секунд с начала эпохи (необязательно).
        Возвращает: struct_time — структура времени UTC.
        Пример:
        print(time.gmtime(0))
        """
        return _emit_struct_time_call(ctx, args, is_gmt=True)

    @registry.register('time', 'strftime', 'str_ptr', ['rtc_time', 'timeit_default_timer'])
    def gen_time_strftime(ctx, args, is_stmt):
        """
        time.strftime(format: str, t: struct_time = None) -> str
        Описание: Форматирует дату и время по строке формата (%Y, %y, %m, %d, %H, %I, %M, %S, %j, %w, %u, %a, %b, %p, %F, %T, %X, %x, %c, %%).
        Параметры:
        - format: str — шаблон формата с директивами (%H, %M, %S, %d, %m, %Y и др.).
        - t: struct_time = None — структура времени (по умолчанию time.localtime()).
        Возвращает: str — отформатированная строка даты/времени.
        Пример:
        print(time.strftime("%H:%M:%S", time.localtime()))
        """
        ctx.parent.used_functions.add('rtc_time')
        ctx.parent.used_functions.add('timeit_default_timer')
        if len(args) == 2 and args[1] == '__const__' and isinstance(args[0], str):
            str_lbl = ctx.data_gen.add_string(args[0])
            ctx.parent.asm_code.append(f"    mov si, {str_lbl}")
            return "si"
        if len(args) == 10:
            for i in range(9):
                val = int(args[i + 1]) & 0xFFFF
                ctx.parent.asm_code.append(f"    mov word [rtc_struct_fields + {i * 2}], {val}")
            ctx.parent.asm_code.append("    mov word [rtc_fields_valid], 1")
            ctx._load_string_arg(args[0], 'si')
            ctx.parent.asm_code.append("    call rtc_strftime_fields")
            return "si"
        if len(args) == 2 and isinstance(args[1], int) and args[1] == 1:
            ctx._load_string_arg(args[0], 'si')
            ctx.parent.asm_code.append("    call rtc_strftime_fields")
            return "si"
        if args:
            ctx._load_string_arg(args[0], 'si')
        else:
            ctx.parent.asm_code.append("    xor si, si")
        ctx.parent.asm_code.append("    call rtc_strftime")
        return "si"

    @registry.register('time', 'asctime', 'str_ptr', ['rtc_time', 'timeit_default_timer'])
    @registry.register('time', 'ctime', 'str_ptr', ['rtc_time', 'timeit_default_timer'])
    def gen_time_asctime(ctx, args, is_stmt):
        """
        time.asctime(t: struct_time = None) -> str
        Описание: Возвращает дату и время в стандартном 24-символьном формате 'Thu Jan  1 03:00:00 1970'.
        Возвращает: str — строка даты и времени.
        Пример:
        print(time.asctime())
        """
        ctx.parent.used_functions.add('rtc_time')
        ctx.parent.used_functions.add('timeit_default_timer')
        if len(args) == 1 and isinstance(args[0], str):
            str_lbl = ctx.data_gen.add_string(args[0])
            ctx.parent.asm_code.append(f"    mov si, {str_lbl}")
            return "si"
        if len(args) == 1 and isinstance(args[0], int) and args[0] == 1:
            ctx.parent.asm_code.append("    call rtc_asctime_fields")
            return "si"
        ctx.parent.asm_code.append("    call rtc_asctime_str")
        return "si"

    @registry.register('time', 'mktime', 'float', ['timeit_default_timer'])
    def gen_time_mktime(ctx, args, is_stmt):
        """
        time.mktime(t: struct_time) -> float
        Описание: Преобразует структуру локального времени struct_time обратно в секунды с начала эпохи.
        Возвращает: float — секунды с начала эпохи.
        Пример:
        s = time.mktime(time.localtime())
        """
        ctx.parent.asm_code.append("    call timeit_default_timer")
        return "dx:ax"

    @registry.register('time', 'format_timestamp', 'str_ptr', ['rtc_time', 'timeit_default_timer'])
    def gen_time_format_timestamp(ctx, args, is_stmt):
        """
        time.format_timestamp(t: float) -> str
        Описание: Форматирует 32-битный Unix timestamp (секунды с 1970-01-01 00:00:00 UTC из RTC CMOS + дробная часть таймера PIT) в строку.
        Возвращает: str — строковое представление Unix timestamp.
        """
        ctx.parent.used_functions.add('rtc_time')
        ctx.parent.used_functions.add('timeit_default_timer')
        if args:
            ctx._load_float_operand(args[0], 'dx:ax')
        else:
            ctx.parent.asm_code.append("    call timeit_default_timer")
        off_lo = (int(args[1]) & 0xFFFF) if len(args) >= 2 and isinstance(args[1], int) else 0
        off_hi = (int(args[2]) & 0xFFFF) if len(args) >= 3 and isinstance(args[2], int) else 0
        is_int = bool(len(args) >= 4 and isinstance(args[3], int) and args[3] != 0)
        ctx.parent.asm_code.append(f"    mov bx, {off_lo}")
        ctx.parent.asm_code.append(f"    mov cx, {off_hi}")
        ctx.parent.asm_code.append("    call rtc_format_timestamp_int" if is_int else "    call rtc_format_timestamp")
        return "si"

    @registry.register('time', 'struct_field', 'number', ['rtc_time', 'timeit_default_timer'])
    def gen_time_struct_field(ctx, args, is_stmt):
        """
        time.struct_field(index: int, fresh: int = 0) -> int
        Описание: Возвращает целочисленное поле struct_time по индексу 0..8 (tm_year..tm_isdst).
        Возвращает: int — значение поля.
        """
        ctx.parent.used_functions.add('rtc_time')
        ctx.parent.used_functions.add('timeit_default_timer')
        if args:
            ctx._generate_value_to_reg(args[0], 'ax')
        else:
            ctx.parent.asm_code.append("    xor ax, ax")
        if len(args) >= 2 and isinstance(args[1], int) and args[1] != 0:
            ctx.parent.asm_code.append("    mov bx, 1")
        else:
            ctx.parent.asm_code.append("    xor bx, bx")
        ctx.parent.asm_code.append("    call rtc_get_field")
        return "ax"

    @registry.register('time', 'sleep', 'none', ['time_sleep', 'check_ctrl_c'])
    def gen_time_sleep(ctx, args, is_stmt):
        """
        time.sleep(secs: float | int) -> None
        Описание: Приостанавливает выполнение программы на заданное количество секунд secs через системный таймер BIOS PIT (~18.2 Гц).
        Параметры:
        - secs: float | int — длительность паузы в секундах.
        Возвращает: None.
        Пример:
        time.sleep(3)
        """
        if args:
            arg0 = args[0]
            if ctx._get_expr_type(arg0) == 'float':
                ctx._load_float_operand(arg0, 'dx:ax')
                ctx.parent.asm_code.append("    mov ax, dx")
            else:
                ctx._generate_value_to_reg(arg0, 'ax')
        else:
            ctx.parent.asm_code.append("    xor ax, ax")
        ctx.parent.asm_code.append("    call time_sleep")
        return "ax"

    @registry.register('time', 'adjust_count', 'number', ['timeit_adjust_count'])
    def gen_time_adjust_count(ctx, args, is_stmt):
        """
        time.adjust_count(n: int) -> int
        Описание: Нормализует число итераций цикла timeit.timeit для 16-битного счётчика x86.
        Возвращает: int — количество итераций (AX).
        """
        if args:
            ctx._generate_value_to_reg(args[0], 'ax')
        else:
            ctx.parent.asm_code.append("    mov ax, 1000")
        ctx.parent.asm_code.append("    call timeit_adjust_count")
        return "ax"
