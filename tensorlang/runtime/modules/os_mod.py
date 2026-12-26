# tensorlang/runtime/modules/os_mod.py
from tensorlang.ast import Variable

def register_module(registry):
    # =====================================================================
    # OS (Файловая система FAT12 и управление процессами LamaOS)
    # =====================================================================

    # os.files() -> list[str]
    # Описание: Считывает корневой каталог файловой системы FAT12 и возвращает список имён всех файлов на диске.
    # Возвращает: list[str] — массив строк с именами файлов.
    # Пример:
    #   items = os.files()
    @registry.register('os', 'files', 'array', ['os_files', 'read_sector', 'init_disk_params'])
    def gen_os_files(ctx, args, is_stmt):
        """
        os.files() -> list[str]
        Описание: Считывает корневой каталог файловой системы FAT12 и возвращает список имён всех файлов на диске.
        Возвращает: list[str] — массив строк с именами файлов.
        Пример:
        items = os.files()
        """
        ctx.parent.asm_code.append("    call os_files")
        return "si"

    # os.cat(filename: str) -> str
    # Описание: Считывает содержимое файла с диска FAT12 по цепочке кластеров и возвращает указатель на буфер со строкой.
    # Параметры:
    #   - filename: Имя файла в формате 8.3 (например, "SETTINGS.CFG" или "TEST.TXT").
    # Возвращает: str — текстовое содержимое файла.
    # Пример:
    #   data = os.cat("SETTINGS.CFG")
    @registry.register('os', 'cat', 'str_ptr', ['os_cat', 'read_sector', 'load_fat', 'get_next_cluster', 'init_disk_params'])
    def gen_os_cat(ctx, args, is_stmt):
        """
        os.cat(filename: str) -> str
        Описание: Считывает содержимое файла с диска FAT12 по цепочке кластеров и возвращает указатель на буфер со строкой.
        Параметры:
        - filename: Имя файла в формате 8.3 (например, "SETTINGS.CFG" или "TEST.TXT").
        Возвращает: str — текстовое содержимое файла.
        Пример:
        data = os.cat("SETTINGS.CFG")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_cat")
        return "si"

    # os.size(filename: str) -> int
    # Описание: Возвращает размер указанного файла в байтах из записи корневого каталога FAT12.
    # Параметры:
    #   - filename: Имя файла в формате 8.3.
    # Возвращает: int — размер файла в байтах (или 0, если файл не найден).
    # Пример:
    #   sz = os.size("SHELL.BIN")
    @registry.register('os', 'size', 'number', ['os_size', 'read_sector', 'init_disk_params'])
    def gen_os_size(ctx, args, is_stmt):
        """
        os.size(filename: str) -> int
        Описание: Возвращает размер указанного файла в байтах из записи корневого каталога FAT12.
        Параметры:
        - filename: Имя файла в формате 8.3.
        Возвращает: int — размер файла в байтах (или 0, если файл не найден).
        Пример:
        sz = os.size("SHELL.BIN")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_size")
        return "ax"

    # os.exists(filename: str) -> bool
    # Описание: Проверяет наличие указанного файла в корневом каталоге FAT12.
    # Параметры:
    #   - filename: Имя файла в формате 8.3.
    # Возвращает: bool — True (1), если файл найден, иначе False (0).
    # Пример:
    #   ok = os.exists("SYS.CFG")
    @registry.register('os', 'exists', 'bool', ['os_exists', 'read_sector', 'init_disk_params'])
    def gen_os_exists(ctx, args, is_stmt):
        """
        os.exists(filename: str) -> bool
        Описание: Проверяет наличие указанного файла в корневом каталоге FAT12.
        Параметры:
        - filename: Имя файла в формате 8.3.
        Возвращает: bool — True (1), если файл найден, иначе False (0).
        Пример:
        ok = os.exists("SYS.CFG")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_exists")
        return "ax"

    # os.rm(filename: str) -> int
    # Описание: Удаляет файл из корневого каталога FAT12 и освобождает занятые им сектора.
    # Параметры:
    #   - filename: Имя удаляемого файла в формате 8.3.
    # Возвращает: int — 0 при успешном удалении, код ошибки при неудаче.
    # Пример:
    #   os.rm("TEMP.TXT")
    @registry.register('os', 'rm', 'number', ['os_rm', 'write_sector', 'read_sector', 'init_disk_params'])
    def gen_os_rm(ctx, args, is_stmt):
        """
        os.rm(filename: str) -> int
        Описание: Удаляет файл из корневого каталога FAT12 и освобождает занятые им сектора.
        Параметры:
        - filename: Имя удаляемого файла в формате 8.3.
        Возвращает: int — 0 при успешном удалении, код ошибки при неудаче.
        Пример:
        os.rm("TEMP.TXT")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_rm")
        return "ax"

    # os.write(filename: str, content: str) -> int
    # Описание: Создаёт или перезаписывает текстовый файл на диске FAT12, выделяя свободные кластеры и обновляя таблицу FAT.
    # Параметры:
    #   - filename: Имя файла для записи в формате 8.3.
    #   - content: Строка с данными для сохранения в файл.
    # Возвращает: int — статус операции (0 или 1 в зависимости от драйвера).
    # Пример:
    #   os.write("NOTES.TXT", "Hello LamaOS!")
    @registry.register('os', 'write', 'number', ['os_write', 'len_string', 'find_free_cluster', 'write_fat_sectors', 'write_sector', 'read_sector', 'init_disk_params', 'load_fat', 'get_next_cluster', 'os_cat'])
    def gen_os_write(ctx, args, is_stmt):
        """
        os.write(filename: str, content: str) -> int
        Описание: Создаёт или перезаписывает текстовый файл на диске FAT12, выделяя свободные кластеры и обновляя таблицу FAT.
        Параметры:
        - filename: Имя файла для записи в формате 8.3.
        - content: Строка с данными для сохранения в файл.
        Возвращает: int — статус операции (0 или 1 в зависимости от драйвера).
        Пример:
        os.write("NOTES.TXT", "Hello LamaOS!")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    push si")
        ctx._load_string_arg(args[1], 'di')
        ctx.parent.asm_code.extend([
            "    pop si",
            "    call os_write"
        ])
        return "ax"

    # os.save_matrix(filename: str, mat_a: list, mat_b: list, rows: int, cols: int) -> int
    # Описание: Форматирует и сохраняет две матрицы размерности rows x cols в текстовый файл на диске FAT12.
    # Параметры:
    #   - filename: Имя выходного файла.
    #   - mat_a: Первая матрица (массив).
    #   - mat_b: Вторая матрица (массив).
    #   - rows: Количество строк матрицы.
    #   - cols: Количество столбцов матрицы.
    # Возвращает: int — результат записи на диск.
    # Пример:
    #   os.save_matrix("MAT.TXT", a, b, 3, 3)
    @registry.register('os', 'save_matrix', 'number', ['os_save_matrix', 'os_write', 'len_string', 'find_free_cluster', 'write_fat_sectors', 'write_sector', 'read_sector', 'init_disk_params', 'load_fat', 'get_next_cluster', 'os_cat'])
    def gen_os_save_matrix(ctx, args, is_stmt):
        """
        os.save_matrix(filename: str, mat_a: list, mat_b: list, rows: int, cols: int) -> int
        Описание: Форматирует и сохраняет две матрицы размерности rows x cols в текстовый файл на диске FAT12.
        Параметры:
        - filename: Имя выходного файла.
        - mat_a: Первая матрица (массив).
        - mat_b: Вторая матрица (массив).
        - rows: Количество строк матрицы.
        - cols: Количество столбцов матрицы.
        Возвращает: int — результат записи на диск.
        Пример:
        os.save_matrix("MAT.TXT", a, b, 3, 3)
        """
        ctx.parent.used_functions.update(['os_save_matrix', 'os_write', 'len_string', 'find_free_cluster', 'write_fat_sectors', 'write_sector', 'read_sector', 'init_disk_params', 'load_fat', 'get_next_cluster', 'os_cat'])
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    push si")

        if isinstance(args[1], Variable):
            var_info = ctx.parent.data_gen.get_variable(args[1].name)
            ctx.parent.asm_code.append(f"    mov di, {var_info['label']} + 2")
        else:
            ctx._generate_value_to_reg(args[1], 'di')
        ctx.parent.asm_code.append("    push di")

        if isinstance(args[2], Variable):
            var_info = ctx.parent.data_gen.get_variable(args[2].name)
            ctx.parent.asm_code.append(f"    mov bx, {var_info['label']} + 2")
        else:
            ctx._generate_value_to_reg(args[2], 'bx')
        ctx.parent.asm_code.append("    push bx")

        ctx._generate_value_to_reg(args[3], 'cx')
        ctx.parent.asm_code.append("    push cx")

        ctx._generate_value_to_reg(args[4], 'dx')

        ctx.parent.asm_code.extend([
            "    pop cx",
            "    pop bx",
            "    pop di",
            "    pop si",
            "    call os_save_matrix"
        ])
        return "ax"

    # os.write_hex(filename: str, hex_str: str) -> int
    # Описание: Декодирует строку шестнадцатеричных байтов (HEX) в бинарный машинный код и записывает в исполняемый файл на диск FAT12.
    # Параметры:
    #   - filename: Имя создаваемого бинарного файла (например, "APP.BIN").
    #   - hex_str: Строка с шестнадцатеричными кодами байтов.
    # Возвращает: int — статус сохранения файла.
    # Пример:
    #   os.write_hex("OUT.BIN", "B80000CD16C3")
    @registry.register('os', 'write_hex', 'number', ['os_write', 'os_write_hex', 'os_bin_begin', 'os_bin_add_hex', 'os_bin_save', 'len_string', 'find_free_cluster', 'write_fat_sectors', 'write_sector', 'read_sector', 'init_disk_params', 'load_fat', 'get_next_cluster', 'os_cat'])
    def gen_os_write_hex(ctx, args, is_stmt):
        """
        os.write_hex(filename: str, hex_str: str) -> int
        Описание: Декодирует строку шестнадцатеричных байтов (HEX) в бинарный машинный код и записывает в исполняемый файл на диск FAT12.
        Параметры:
        - filename: Имя создаваемого бинарного файла (например, "APP.BIN").
        - hex_str: Строка с шестнадцатеричными кодами байтов.
        Возвращает: int — статус сохранения файла.
        Пример:
        os.write_hex("OUT.BIN", "B80000CD16C3")
        """
        ctx.parent.used_functions.update(['os_write', 'os_write_hex', 'os_bin_begin', 'os_bin_add_hex', 'os_bin_save', 'len_string', 'find_free_cluster', 'write_fat_sectors', 'write_sector', 'read_sector', 'init_disk_params', 'load_fat', 'get_next_cluster', 'os_cat'])
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    push si")
        ctx._load_string_arg(args[1], 'di')
        ctx.parent.asm_code.extend([
            "    pop si",
            "    call os_write_hex"
        ])
        return "ax"

    # os.bin_begin() -> None
    # Описание: Инициализирует и очищает внутренний буфер сборки бинарного файла перед пошаговым добавлением HEX-кодов.
    # Возвращает: None
    # Пример:
    #   os.bin_begin()
    @registry.register('os', 'bin_begin', 'none', ['os_bin_begin'])
    def gen_os_bin_begin(ctx, args, is_stmt):
        """
        os.bin_begin() -> None
        Описание: Инициализирует и очищает внутренний буфер сборки бинарного файла перед пошаговым добавлением HEX-кодов.
        Возвращает: None
        Пример:
        os.bin_begin()
        """
        ctx.parent.used_functions.add('os_bin_begin')
        ctx.parent.asm_code.append("    call os_bin_begin")
        return "none"

    # os.bin_add_hex(hex_str: str) -> None
    # Описание: Конвертирует HEX-строку в байты и дописывает их в конец активного бинарного буфера.
    # Параметры:
    #   - hex_str: Строка шестнадцатеричных байтов (например, "90C3").
    # Возвращает: None
    # Пример:
    #   os.bin_add_hex("B40ECD10")
    @registry.register('os', 'bin_add_hex', 'none', ['os_bin_add_hex', 'os_bin_begin'])
    def gen_os_bin_add_hex(ctx, args, is_stmt):
        """
        os.bin_add_hex(hex_str: str) -> None
        Описание: Конвертирует HEX-строку в байты и дописывает их в конец активного бинарного буфера.
        Параметры:
        - hex_str: Строка шестнадцатеричных байтов (например, "90C3").
        Возвращает: None
        Пример:
        os.bin_add_hex("B40ECD10")
        """
        ctx.parent.used_functions.update(['os_bin_add_hex', 'os_bin_begin'])
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_bin_add_hex")
        return "none"

    # os.bin_save(filename: str) -> int
    # Описание: Сохраняет накопленный бинарный буфер в файл на диске FAT12.
    # Параметры:
    #   - filename: Имя сохраняемого бинарного файла в формате 8.3.
    # Возвращает: int — статус записи.
    # Пример:
    #   os.bin_save("PROG.BIN")
    @registry.register('os', 'bin_save', 'number', ['os_bin_save', 'os_write', 'os_bin_begin', 'find_free_cluster', 'write_fat_sectors', 'write_sector', 'read_sector', 'init_disk_params', 'load_fat', 'get_next_cluster', 'os_cat', 'len_string'])
    def gen_os_bin_save(ctx, args, is_stmt):
        """
        os.bin_save(filename: str) -> int
        Описание: Сохраняет накопленный бинарный буфер в файл на диске FAT12.
        Параметры:
        - filename: Имя сохраняемого бинарного файла в формате 8.3.
        Возвращает: int — статус записи.
        Пример:
        os.bin_save("PROG.BIN")
        """
        ctx.parent.used_functions.update(['os_bin_save', 'os_write', 'os_bin_begin', 'find_free_cluster', 'write_fat_sectors', 'write_sector', 'read_sector', 'init_disk_params', 'load_fat', 'get_next_cluster', 'os_cat', 'len_string'])
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_bin_save")
        return "ax"

    # os.set_arg(arg: str) -> None
    # Описание: Записывает строку аргументов командной строки в межпроцессный буфер памяти перед вызовом os.exec().
    # Параметры:
    #   - arg: Строка аргумента для передаваемой программы.
    # Возвращает: None
    # Пример:
    #   os.set_arg("HELLO.TNS")
    @registry.register('os', 'set_arg', 'none', ['os_set_arg'])
    @registry.register('os', 'set_args', 'none', ['os_set_arg'])
    def gen_os_set_arg(ctx, args, is_stmt):
        """
        os.set_arg(arg: str) -> None
        Описание: Записывает строку аргументов командной строки в межпроцессный буфер памяти перед вызовом os.exec().
        Параметры:
        - arg: Строка аргумента для передаваемой программы.
        Возвращает: None
        Пример:
        os.set_arg("HELLO.TNS")
        """
        ctx.parent.used_functions.add('os_set_arg')
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_set_arg")
        return "none"

    # os.arg() -> str
    # Описание: Считывает переданный программе аргумент командной строки из межпроцессного буфера LamaOS.
    # Возвращает: str — строка аргумента (или пустая строка, если аргумент не был передан).
    # Пример:
    #   filename = os.arg()
    @registry.register('os', 'arg', 'string', ['os_get_arg'])
    @registry.register('os', 'args', 'string', ['os_get_arg'])
    def gen_os_arg(ctx, args, is_stmt):
        """
        os.arg() -> str
        Описание: Считывает переданный программе аргумент командной строки из межпроцессного буфера LamaOS.
        Возвращает: str — строка аргумента (или пустая строка, если аргумент не был передан).
        Пример:
        filename = os.arg()
        """
        ctx.parent.used_functions.add('os_get_arg')
        ctx.parent.data_gen.require_str_buffer()
        ctx.parent.asm_code.append("    call os_get_arg")
        return "si"

    # os.exec(filename: str) -> int
    # Описание: Загружает бинарный файл (.BIN) с диска FAT12 в оперативную память и передаёт ему управление.
    # Параметры:
    #   - filename: Имя исполняемого файла (например, "EDITOR.BIN").
    # Возвращает: int — код возврата или статус ошибки, если файл не найден.
    # Пример:
    #   os.exec("CALC.BIN")
    @registry.register('os', 'exec', 'number', ['os_exec', 'load_cp866_font', 'print_char', 'print_newline'])
    def gen_os_exec(ctx, args, is_stmt):
        """
        os.exec(filename: str) -> int
        Описание: Загружает бинарный файл (.BIN) с диска FAT12 в оперативную память и передаёт ему управление.
        Параметры:
        - filename: Имя исполняемого файла (например, "EDITOR.BIN").
        Возвращает: int — код возврата или статус ошибки, если файл не найден.
        Пример:
        os.exec("CALC.BIN")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_exec")
        return "ax"

    # os.clear() -> None
    # Описание: Очищает текстовый экран консоли и перемещает курсор в левый верхний угол (0, 0).
    # Возвращает: None
    # Пример:
    #   os.clear()
    @registry.register('os', 'clear', 'none', ['clear_screen'])
    def gen_os_clear(ctx, args, is_stmt):
        """
        os.clear() -> None
        Описание: Очищает текстовый экран консоли и перемещает курсор в левый верхний угол (0, 0).
        Возвращает: None
        Пример:
        os.clear()
        """
        ctx.parent.asm_code.append("    call clear_screen")
        return "none"

    # os.read_sectors() -> None
    # Описание: Пересчитывает параметры корневого каталога и перечитывает служебные сектора диска FAT12.
    # Возвращает: None
    # Пример:
    #   os.read_sectors()
    @registry.register('os', 'read_sectors', 'none', ['compute_root_params', 'init_disk_params'])
    def gen_os_read_sectors(ctx, args, is_stmt):
        """
        os.read_sectors() -> None
        Описание: Пересчитывает параметры корневого каталога и перечитывает служебные сектора диска FAT12.
        Возвращает: None
        Пример:
        os.read_sectors()
        """
        ctx.parent.asm_code.append("    call compute_root_params")
        return "none"

    # os.touch(filename: str) -> None
    # Описание: Создаёт новый пустой файл нулевого размера в корневом каталоге FAT12, если он ещё не существует.
    # Параметры:
    #   - filename: Имя создаваемого файла в формате 8.3.
    # Возвращает: None
    # Пример:
    #   os.touch("NEWFILE.TXT")
    @registry.register('os', 'touch', 'none', ['os_touch', 'write_sector', 'read_sector', 'init_disk_params'])
    def gen_os_touch(ctx, args, is_stmt):
        """
        os.touch(filename: str) -> None
        Описание: Создаёт новый пустой файл нулевого размера в корневом каталоге FAT12, если он ещё не существует.
        Параметры:
        - filename: Имя создаваемого файла в формате 8.3.
        Возвращает: None
        Пример:
        os.touch("NEWFILE.TXT")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call os_touch")
        return "none"
