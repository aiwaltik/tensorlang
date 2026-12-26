# tensorlang/runtime/modules/re_mod.py
from tensorlang.ast import Variable

def register_module(registry):
    # =====================================================================
    # RE (Регулярные выражения и сопоставление шаблонов)
    # =====================================================================

    # re.match(pattern: str, text: str) -> int
    # Описание: Проверяет, соответствует ли начало строки text регулярному выражению pattern (поддерживаются метасимволы ^, $, ., *, +, \d, \w, \s).
    # Параметры:
    #   - pattern: Шаблон регулярного выражения.
    #   - text: Проверяемая строка.
    # Возвращает: int — 1 если совпадение найдено с начала строки, 0 если нет.
    # Пример:
    #   if re.match("^mov", line):
    #       print("Инструкция MOV")
    @registry.register('re', 'match', 'number', ['re_match_proc'])
    def gen_re_match(ctx, args, is_stmt):
        """
        re.match(pattern: str, text: str) -> int
        Описание: Проверяет, соответствует ли начало строки text регулярному выражению pattern (поддерживаются метасимволы ^, $, ., *, +, \\d, \\w, \\s).
        Параметры:
        - pattern: Шаблон регулярного выражения.
        - text: Проверяемая строка.
        Возвращает: int — 1 если совпадение найдено с начала строки, 0 если нет.
        Пример:
        if re.match("^mov", line):
            print("Инструкция MOV")
        """
        ctx.parent.used_functions.add('re_match_proc')
        ctx._load_string_arg(args[0], 'di')
        ctx.parent.asm_code.append("    push di")
        ctx._load_string_arg(args[1], 'si')
        ctx.parent.asm_code.extend([
            "    pop di",
            "    call re_match_proc"
        ])
        return "ax"

    # re.search(pattern: str, text: str) -> int
    # Описание: Ищет первое вхождение шаблона регулярного выражения pattern в любом месте строки text.
    # Параметры:
    #   - pattern: Шаблон регулярного выражения.
    #   - text: Строка, в которой выполняется поиск.
    # Возвращает: int — 1 если подстрока найдена, 0 если совпадений нет.
    # Пример:
    #   found = re.search("\\d+", "ax, 42")
    @registry.register('re', 'search', 'number', ['re_search_proc', 're_match_proc'])
    def gen_re_search(ctx, args, is_stmt):
        """
        re.search(pattern: str, text: str) -> int
        Описание: Ищет первое вхождение шаблона регулярного выражения pattern в любом месте строки text.
        Параметры:
        - pattern: Шаблон регулярного выражения.
        - text: Строка, в которой выполняется поиск.
        Возвращает: int — 1 если подстрока найдена, 0 если совпадений нет.
        Пример:
        found = re.search("\\d+", "ax, 42")
        """
        ctx.parent.used_functions.add('re_search_proc')
        ctx.parent.used_functions.add('re_match_proc')
        ctx._load_string_arg(args[0], 'di')
        ctx.parent.asm_code.append("    push di")
        ctx._load_string_arg(args[1], 'si')
        ctx.parent.asm_code.extend([
            "    pop di",
            "    call re_search_proc"
        ])
        return "ax"

    # re.find(pattern: str, text: str) -> str
    # Описание: Извлекает и возвращает первую подстроку из text, совпавшую с шаблоном регулярного выражения pattern.
    # Параметры:
    #   - pattern: Шаблон регулярного выражения для извлечения.
    #   - text: Исходная строка поиска.
    # Возвращает: str — найденная подстрока (или пустая строка "", если совпадений нет).
    # Пример:
    #   num_str = re.find("\\d+", "port 8080")
    @registry.register('re', 'find', 'string', ['re_find_proc', 're_match_proc'])
    def gen_re_find(ctx, args, is_stmt):
        """
        re.find(pattern: str, text: str) -> str
        Описание: Извлекает и возвращает первую подстроку из text, совпавшую с шаблоном регулярного выражения pattern.
        Параметры:
        - pattern: Шаблон регулярного выражения для извлечения.
        - text: Исходная строка поиска.
        Возвращает: str — найденная подстрока (или пустая строка "", если совпадений нет).
        Пример:
        num_str = re.find("\\d+", "port 8080")
        """
        ctx.parent.used_functions.add('re_find_proc')
        ctx.parent.used_functions.add('re_match_proc')
        ctx.parent.data_gen.require_str_buffer()
        ctx._load_string_arg(args[0], 'di')
        ctx.parent.asm_code.append("    push di")
        ctx._load_string_arg(args[1], 'si')
        ctx.parent.asm_code.extend([
            "    pop di",
            "    call re_find_proc"
        ])
        return "ax"
