// extension.js - TensorLang Language Server with Full Dynamic Source-Code Discovery
const vscode = require('vscode');
const path = require('path');
const fs = require('fs');
const { AsyncWorkspaceIndexer, debounce, DEBOUNCE_MS } = require('./v5_indexer');
const { registerV5Providers } = require('./v5_providers');

// ====================================================================
// VGA Цвета
// ====================================================================
const VGA_COLORS = {
    "BLACK": { r: 0, g: 0, b: 0, hex: "#000000" },
    "BLUE": { r: 0, g: 0, b: 0.67, hex: "#0000AA" },
    "GREEN": { r: 0, g: 0.67, b: 0, hex: "#00AA00" },
    "CYAN": { r: 0, g: 0.67, b: 0.67, hex: "#00AAAA" },
    "RED": { r: 0.67, g: 0, b: 0, hex: "#AA0000" },
    "MAGENTA": { r: 0.67, g: 0, b: 0.67, hex: "#AA00AA" },
    "BROWN": { r: 0.67, g: 0.33, b: 0, hex: "#AA5500" },
    "LIGHT_GRAY": { r: 0.67, g: 0.67, b: 0.67, hex: "#AAAAAA" },
    "DARK_GRAY": { r: 0.33, g: 0.33, b: 0.33, hex: "#555555" },
    "LIGHT_BLUE": { r: 0.33, g: 0.33, b: 1.0, hex: "#5555FF" },
    "LIGHT_GREEN": { r: 0.33, g: 1.0, b: 0.33, hex: "#55FF55" },
    "LIGHT_CYAN": { r: 0.33, g: 1.0, b: 1.0, hex: "#55FFFF" },
    "LIGHT_RED": { r: 1.0, g: 0.33, b: 0.33, hex: "#FF5555" },
    "LIGHT_MAGENTA": { r: 1.0, g: 0.33, b: 1.0, hex: "#FF55FF" },
    "YELLOW": { r: 1.0, g: 1.0, b: 0.33, hex: "#FFFF55" },
    "WHITE": { r: 1.0, g: 1.0, b: 1.0, hex: "#FFFFFF" }
};

// ====================================================================
// Базовая статическая база документации (Fallback)
// ====================================================================
const STATIC_DOCS = {
    "type": {
        sig: "type(obj: any) -> str",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает строковое представление типа объекта (например: \"<class 'int'>\", \"<class 'str'>\", \"<class 'bool'>\").",
        returns: "str — строковое обозначение типа в формате <class 'type'>.",
        params: [
            { name: "obj", doc: "Объект или выражение для проверки типа." }
        ],
        example: "userId = \"abc\"\nprint(type(userId))  # <class 'str'>"
    },
    "print": {
        sig: "print(*args, sep: str = ' ', end: str = '\\n') -> None",
        kind: "Встроенная функция (TensorLang)",
        desc: "Выводит переданные аргументы на экран. Поддерживает цветной вывод в режиме color, строки, числа и F-строки.",
        params: [
            { name: "args", doc: "Значения для вывода." },
            { name: "sep", doc: "Разделитель между значениями (по умолчанию пробел)." },
            { name: "end", doc: "Символ окончания строки (по умолчанию перевод строки \\n)." }
        ],
        example: "print(\"Hello\", \"World\", sep=\" \", end=\"\\n\")"
    },
    "len": {
        sig: "len(obj: str | list) -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает длину строки или количество элементов массива/списка.",
        returns: "int — длина объекта.",
        params: [{ name: "obj", doc: "Строка или массив." }],
        example: "l = len(\"hello\")"
    },
    "range": {
        sig: "range(start: int, stop: int, step: int = 1) -> iterable",
        kind: "Встроенная функция (TensorLang)",
        desc: "Генерирует последовательность целых чисел для цикла for.",
        params: [
            { name: "start", doc: "Начальное значение (включительно)." },
            { name: "stop", doc: "Конечное значение (не включительно)." },
            { name: "step", doc: "Шаг приращения." }
        ],
        example: "for i in range(0, 10):\n    print(i)"
    },
    "int": {
        sig: "int(x: str | float) -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Преобразует строку или число с фиксированной точкой в целое число (atoi / усечение).",
        returns: "int — числовое значение.",
        params: [{ name: "x", doc: "Строка с числом или число." }],
        example: "n = int(\"123\")"
    },
    "round": {
        sig: "round(x: float | int) -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Округляет число с фиксированной точкой 16.16 до ближайшего целого числа (half away from zero).",
        returns: "int — округлённое целое число.",
        params: [{ name: "x", doc: "Числовое выражение или элемент массива float (16.16)." }],
        example: "a = [100, 2.49]\nprint(round(a[1]))  # 2"
    },
    "str": {
        sig: "str(x: int | bool) -> str",
        kind: "Встроенная функция (TensorLang)",
        desc: "Преобразует число или булево значение в строковое представление.",
        returns: "str — строковое представление.",
        params: [{ name: "x", doc: "Значение для преобразования." }],
        example: "s = str(42)"
    },
    "chr": {
        sig: "chr(code: int) -> str",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает односимвольную строку по её ASCII-коду.",
        returns: "str — строка из одного символа.",
        params: [{ name: "code", doc: "ASCII-код (0..255)." }],
        example: "c = chr(65)  # 'A'"
    },
    "ord": {
        sig: "ord(c: str) -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает ASCII-код первого символа переданной строки.",
        returns: "int — числовой код ASCII.",
        params: [{ name: "c", doc: "Строка из одного или более символов." }],
        example: "code = ord(\"A\")  # 65"
    },
    "input": {
        sig: "input(prompt: str = \"\") -> str",
        kind: "Встроенная функция (TensorLang)",
        desc: "Считывает введённую пользователем строку с клавиатуры с поддержкой Backspace.",
        returns: "str — введённая строка.",
        params: [{ name: "prompt", doc: "Приглашение для ввода." }],
        example: "name = input(\"Enter name: \")"
    },
    "input_num": {
        sig: "input_num(prompt: str = \"\") -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Считывает целое число с клавиатуры с визуальным вводом.",
        returns: "int — введённое число.",
        params: [{ name: "prompt", doc: "Приглашение для ввода." }],
        example: "age = input_num(\"Enter age: \")"
    },
    "ustr": {
        sig: "ustr(num: int) -> str",
        kind: "Встроенная функция (TensorLang)",
        desc: "Преобразует беззнаковое целое число (uint) в строковое представление.",
        returns: "str — строка с десятичным представлением числа.",
        params: [{ name: "num", doc: "Целое число для преобразования." }],
        example: "val_str = ustr(sens)"
    },
    "getch": {
        sig: "getch() -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Ожидает нажатия клавиши в блокирующем режиме и возвращает её 16-битный код BIOS.",
        returns: "int — скан-код в AH и ASCII-код в AL.",
        example: "k = getch()"
    },
    "check_key": {
        sig: "check_key() -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Проверяет наличие нажатой клавиши в буфере клавиатуры без блокировки (non-blocking).",
        returns: "int — 16-битный код клавиши, либо 0 если клавиша не нажата.",
        example: "k = check_key()\nif k != 0:\n    pass"
    },
    "pop_char": {
        sig: "pop_char(s: str) -> None",
        kind: "Встроенная функция (TensorLang)",
        desc: "Удаляет последний символ из изменяемой строки (уменьшает длину на 1 и ставит нуль-терминатор).",
        params: [{ name: "s", doc: "Указатель на строку." }],
        example: "pop_char(buffer)"
    },
    "ctrl_pressed": {
        sig: "ctrl_pressed() -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Проверяет состояние клавиши Ctrl через байт флагов BIOS (0x0040:0x0017).",
        returns: "int — 1 если Ctrl зажат, 0 в противном случае.",
        example: "if ctrl_pressed():\n    pass"
    },
    "cpu_idle": {
        sig: "cpu_idle() -> None",
        kind: "Встроенная функция (TensorLang)",
        desc: "Переводит процессор в режим пониженного энергопотребления до следующего прерывания (команда HLT).",
        example: "cpu_idle()"
    },
    "rect": {
        sig: "rect(x: int, y: int, w: int, h: int, c: int) -> None",
        kind: "Функция библиотеки (library.tns)",
        desc: "Отрисовывает контур прямоугольника указанным цветом.",
        params: [
            { name: "x", doc: "Координата X." },
            { name: "y", doc: "Координата Y." },
            { name: "w", doc: "Ширина." },
            { name: "h", doc: "Высота." },
            { name: "c", doc: "Индекс цвета контура." }
        ],
        example: "rect(10, 10, 100, 50, WHITE)"
    },
    "circle": {
        sig: "circle(xc: int, yc: int, r: int, c: int) -> None",
        kind: "Функция библиотеки (library.tns)",
        desc: "Отрисовывает окружность заданного радиуса методом средней точки (Bresenham / Midpoint).",
        params: [
            { name: "xc", doc: "Центр окружности X." },
            { name: "yc", doc: "Центр окружности Y." },
            { name: "r", doc: "Радиус окружности в пикселях." },
            { name: "c", doc: "Индекс цвета." }
        ]
    },
    "grid": {
        sig: "grid(x: int, y: int, cols: int, rows: int, cell_size: int, c: int) -> None",
        kind: "Функция библиотеки (library.tns)",
        desc: "Отрисовывает координатную сетку с заданным числом колонок, строк и шагом ячейки.",
        params: [
            { name: "x", doc: "Начальный X." },
            { name: "y", doc: "Начальный Y." },
            { name: "cols", doc: "Число колонок." },
            { name: "rows", doc: "Число строк." },
            { name: "cell_size", doc: "Размер ячейки." },
            { name: "c", doc: "Цвет линий сетки." }
        ]
    },
    "button_frame": {
        sig: "button_frame(x: int, y: int, w: int, h: int, light_c: int, dark_c: int) -> None",
        kind: "Функция библиотеки (library.tns)",
        desc: "Отрисовывает 3D-рамку кнопки со скошенными светлыми и тёмными гранями.",
        params: [
            { name: "x", doc: "Координата X." },
            { name: "y", doc: "Координата Y." },
            { name: "w", doc: "Ширина." },
            { name: "h", doc: "Высота." },
            { name: "light_c", doc: "Цвет светлой грани." },
            { name: "dark_c", doc: "Цвет темной грани." }
        ]
    },
    "update_mouse": {
        sig: "update_mouse(old_x: int, old_y: int, new_x: int, new_y: int) -> None",
        kind: "Функция библиотеки (library.tns)",
        desc: "Обновляет положение курсора мыши на экране, стирая старое положение и рисуя новое.",
        params: [
            { name: "old_x", doc: "Предыдущий X." },
            { name: "old_y", doc: "Предыдущий Y." },
            { name: "new_x", doc: "Текущий X." },
            { name: "new_y", doc: "Текущий Y." }
        ]
    },
    "vga.init": {
        sig: "vga.init() -> None",
        kind: "Функция модуля vga",
        desc: "Инициализирует графический режим VGA 320x200 (13h, 256 цветов).",
        example: "vga.init()"
    },
    "vga.pixel": {
        sig: "vga.pixel(x: int, y: int, color: int) -> None",
        kind: "Функция модуля vga",
        desc: "Устанавливает цвет пикселя по координатам (x, y) в видеобуфере VGA.",
        params: [
            { name: "x", doc: "Координата X (0..319)." },
            { name: "y", doc: "Координата Y (0..199)." },
            { name: "color", doc: "Индекс цвета палитры VGA (0..255)." }
        ],
        example: "vga.pixel(160, 100, WHITE)"
    },
    "vga.fill_rect": {
        sig: "vga.fill_rect(x: int, y: int, w: int, h: int, color: int) -> None",
        kind: "Функция модуля vga",
        desc: "Заливает сплошным цветом прямоугольную область.",
        params: [
            { name: "x", doc: "Координата X." },
            { name: "y", doc: "Координата Y." },
            { name: "w", doc: "Ширина." },
            { name: "h", doc: "Высота." },
            { name: "color", doc: "Цвет заливки." }
        ]
    },
    "vga.draw": {
        sig: "vga.draw(x: int, y: int, w: int, h: int, sprite_ptr: int) -> None",
        kind: "Функция модуля vga",
        desc: "Отрисовывает растровый спрайт из памяти по указанным координатам.",
        params: [
            { name: "x", doc: "Координата X." },
            { name: "y", doc: "Координата Y." },
            { name: "w", doc: "Ширина." },
            { name: "h", doc: "Высота." },
            { name: "sprite_ptr", doc: "Адрес данных спрайта." }
        ]
    },
    "vga.text": {
        sig: "vga.text(x: int, y: int, text: str, color: int) -> None",
        kind: "Функция модуля vga",
        desc: "Выводит текстовую строку встроенным шрифтом по координатам в пикселях.",
        params: [
            { name: "x", doc: "Координата X в пикселях." },
            { name: "y", doc: "Координата Y в пикселях." },
            { name: "text", doc: "Строка для отрисовки." },
            { name: "color", doc: "Цвет символов." }
        ],
        example: "vga.text(10, 10, \"Hello!\", WHITE)"
    },
    "vga.flip": {
        sig: "vga.flip() -> None",
        kind: "Функция модуля vga",
        desc: "Копирует содержимое теневого буфера (Double Buffer) в реальную видеопамять VGA 0xA000.",
        example: "vga.flip()"
    },
    "os.cat": {
        sig: "os.cat(filename: str) -> str",
        kind: "Функция модуля os",
        desc: "Считывает содержимое файла с диска FAT12 и возвращает указатель на буфер строки.",
        returns: "str — указатель на содержимое файла.",
        params: [{ name: "filename", doc: "Имя файла в формате 8.3 (например, \"TEST.TXT\")." }],
        example: "content = os.cat(\"SETTINGS.CFG\")"
    },
    "os.size": {
        sig: "os.size(filename: str) -> int",
        kind: "Функция модуля os",
        desc: "Возвращает размер файла в байтах из файловой структуры FAT12.",
        returns: "int — размер в байтах, либо 0 если файл не найден.",
        params: [{ name: "filename", doc: "Имя файла 8.3." }]
    },
    "os.write": {
        sig: "os.write(filename: str, content: str) -> int",
        kind: "Функция модуля os",
        desc: "Записывает текстовую строку в файл на диске FAT12.",
        returns: "int — статус записи (1 = успех, 0 = ошибка).",
        params: [
            { name: "filename", doc: "Имя файла для создания/перезаписи." },
            { name: "content", doc: "Записываемое содержимое." }
        ]
    },
    "mouse.init": {
        sig: "mouse.init() -> None",
        kind: "Функция модуля mouse",
        desc: "Инициализирует контроллер мыши PS/2 через порт 0x64/0x60 и BIOS.",
        example: "mouse.init()"
    },
    "mouse.update": {
        sig: "mouse.update() -> None",
        kind: "Функция модуля mouse",
        desc: "Опрашивает пакеты PS/2 мыши и обновляет координаты и кнопки.",
        example: "mouse.update()"
    },
    "mouse.x": {
        sig: "mouse.x() -> int",
        kind: "Функция модуля mouse",
        desc: "Возвращает текущую экранную X-координату курсора мыши (0..319).",
        returns: "int — координата X.",
        example: "mx = mouse.x()"
    },
    "mouse.y": {
        sig: "mouse.y() -> int",
        kind: "Функция модуля mouse",
        desc: "Возвращает текущую экранную Y-координату курсора мыши (0..199).",
        returns: "int — координата Y.",
        example: "my = mouse.y()"
    },
    "mouse.click": {
        sig: "mouse.click() -> int",
        kind: "Функция модуля mouse",
        desc: "Возвращает маску состояния кнопок мыши: 1 — ЛКМ, 2 — ПКМ, 4 — СКМ.",
        returns: "int — битовая маска нажатых кнопок.",
        example: "if mouse.click() & 1:\n    print(\"LMB clicked\")"
    },
      "__init__": {
        sig: "def __init__(self, *args) -> None",
        kind: "Специальный метод (Конструктор класса)",
        desc: "Конструктор класса. Автоматически вызывается при создании нового экземпляра для инициализации его атрибутов.",
        params: [{ name: "self", doc: "Ссылка на создаваемый экземпляр класса." }],
        example: "class Person:\n    def __init__(self, name, age):\n        self.name = name\n        self.age = age"
      },
      "__del__": {
        sig: "def __del__(self) -> None",
        kind: "Специальный метод (Деструктор класса)",
        desc: "Деструктор объекта. Автоматически вызывается при выходе локального объекта из области видимости или в конце программы.",
        params: [{ name: "self", doc: "Ссылка на удаляемый экземпляр класса." }],
        example: "def __del__(self):\n    print(\"Удален человек с именем\", self.name)"
      },
      "__str__": {
        sig: "def __str__(self) -> str",
        kind: "Специальный метод (Строковое представление)",
        desc: "Определяет строковое представление объекта при вызове print(obj), str(obj) или в f-строках.",
        returns: "str — строковое представление объекта.",
        example: "def __str__(self):\n    return f\"Name: {self.name}  Age: {self.age}\""
      },
      "__bool__": {
        sig: "def __bool__(self) -> bool",
        kind: "Специальный метод (Истинность объекта)",
        desc: "Определяет истинность объекта (True или False) в конструкциях if, while, операторе not и функции bool().",
        returns: "bool — булево значение истинности.",
        example: "def __bool__(self):\n    return self.value > 0"
      },
      "__add__": {
        sig: "def __add__(self, other) -> any",
        kind: "Специальный метод (Перегрузка оператора +)",
        desc: "Перегружает оператор сложения (self + other и +=) для экземпляров класса.",
        params: [{ name: "self", doc: "Левый операнд." }, { name: "other", doc: "Правый операнд." }],
        example: "def __add__(self, other):\n    return Counter(self.value + other.value)"
      },
      "__sub__": {
        sig: "def __sub__(self, other) -> any",
        kind: "Специальный метод (Перегрузка оператора -)",
        desc: "Перегружает оператор вычитания (self - other и -=) для экземпляров класса.",
        params: [{ name: "self", doc: "Левый операнд." }, { name: "other", doc: "Правый операнд." }]
      },
      "__mul__": {
        sig: "def __mul__(self, other) -> any",
        kind: "Специальный метод (Перегрузка оператора *)",
        desc: "Перегружает оператор умножения (self * other и *=) для экземпляров класса.",
        params: [{ name: "self", doc: "Левый операнд." }, { name: "other", doc: "Правый операнд." }]
      },
      "__truediv__": {
        sig: "def __truediv__(self, other) -> any",
        kind: "Специальный метод (Перегрузка оператора /)",
        desc: "Перегружает оператор деления (self / other) для экземпляров класса.",
        params: [{ name: "self", doc: "Левый операнд." }, { name: "other", doc: "Правый операнд." }]
      },
      "__floordiv__": {
        sig: "def __floordiv__(self, other) -> any",
        kind: "Специальный метод (Перегрузка оператора //)",
        desc: "Перегружает оператор целочисленного деления (self // other) для экземпляров класса.",
        params: [{ name: "self", doc: "Левый операнд." }, { name: "other", doc: "Правый операнд." }]
      },
      "__mod__": {
        sig: "def __mod__(self, other) -> any",
        kind: "Специальный метод (Перегрузка оператора %)",
        desc: "Перегружает оператор остатка от деления (self % other) для экземпляров класса.",
        params: [{ name: "self", doc: "Левый операнд." }, { name: "other", doc: "Правый операнд." }]
      },
      "__eq__": {
        sig: "def __eq__(self, other) -> bool",
        kind: "Специальный метод (Оператор сравнения ==)",
        desc: "Перегружает оператор проверки на равенство (self == other).",
        returns: "bool — True если объекты равны."
      },
      "__ne__": {
        sig: "def __ne__(self, other) -> bool",
        kind: "Специальный метод (Оператор сравнения !=)",
        desc: "Перегружает оператор проверки на неравенство (self != other).",
        returns: "bool — True если объекты не равны."
      },
      "__lt__": {
        sig: "def __lt__(self, other) -> bool",
        kind: "Специальный метод (Оператор сравнения <)",
        desc: "Перегружает оператор «меньше» (self < other).",
        returns: "bool — True если self < other."
      },
      "__gt__": {
        sig: "def __gt__(self, other) -> bool",
        kind: "Специальный метод (Оператор сравнения >)",
        desc: "Перегружает оператор «больше» (self > other).",
        returns: "bool — True если self > other."
      },
      "__le__": {
        sig: "def __le__(self, other) -> bool",
        kind: "Специальный метод (Оператор сравнения <=)",
        desc: "Перегружает оператор «меньше или равно» (self <= other).",
        returns: "bool — True если self <= other."
      },
      "__ge__": {
        sig: "def __ge__(self, other) -> bool",
        kind: "Специальный метод (Оператор сравнения >=)",
        desc: "Перегружает оператор «больше или равно» (self >= other).",
        returns: "bool — True если self >= other."
      },
      "__getitem__": {
        sig: "def __getitem__(self, key) -> any",
        kind: "Специальный метод (Доступ по индексу/ключу)",
        desc: "Перегружает операцию обращения к элементу по индексу или ключу: obj[key].",
        params: [{ name: "self", doc: "Экземпляр класса." }, { name: "key", doc: "Индекс или строковый ключ." }],
        example: "def __getitem__(self, prop):\n    if prop == \"name\": return self.__name\n    return None"
      },
      "__setitem__": {
        sig: "def __setitem__(self, key, value) -> None",
        kind: "Специальный метод (Запись по индексу/ключу)",
        desc: "Перегружает операцию присваивания элементу по индексу или ключу: obj[key] = value.",
        params: [{ name: "self", doc: "Экземпляр класса." }, { name: "key", doc: "Ключ." }, { name: "value", doc: "Новое значение." }]
      },
      "__contains__": {
        sig: "def __contains__(self, item) -> bool",
        kind: "Специальный метод (Оператор in)",
        desc: "Перегружает проверку вхождения элемента: item in obj.",
        params: [{ name: "self", doc: "Экземпляр класса." }, { name: "item", doc: "Проверяемое значение." }],
        returns: "bool — True если элемент присутствует в объекте.",
        example: "def __contains__(self, prop):\n    if prop == \"name\" or prop == \"age\": return True\n    return False"
      },
      "super": {
        sig: "super() -> proxy",
        kind: "Встроенная функция ООП (TensorLang)",
        desc: "Возвращает прокси-объект для вызова методов и конструктора базового (родительского) класса.",
        example: "super().__init__(name)\nsuper().display_info()"
      },
      "isinstance": {
        sig: "isinstance(obj: any, classinfo: type) -> bool",
        kind: "Встроенная функция ООП (TensorLang)",
        desc: "Проверяет, является ли объект экземпляром указанного класса или его подкласса.",
        params: [{ name: "obj", doc: "Проверяемый объект." }, { name: "classinfo", doc: "Класс (или базовый класс)." }],
        returns: "bool — True если obj является экземпляром classinfo.",
        example: "if isinstance(person, Student):\n    person.study()"
      },
      "property": {
        sig: "@property",
        kind: "Встроенный декоратор свойства (TensorLang)",
        desc: "Объявляет метод-геттер свойства класса. Для создания сеттера используется декоратор @<имя_свойства>.setter.",
        example: "@property\ndef age(self):\n    return self.__age\n\n@age.setter\ndef age(self, value):\n    self.__age = value"
      },
      "staticmethod": {
        sig: "@staticmethod",
        kind: "Встроенный декоратор (TensorLang)",
        desc: "Объявляет статический метод класса, который вызывается без параметра self через класс или экземпляр.",
        example: "@staticmethod\ndef print_type():\n    print(Person.type)"
      },
      "abstractmethod": {
        sig: "@abstractmethod",
        kind: "Декоратор абстрактного метода (модуль abc)",
        desc: "Объявляет абстрактный метод, который обязан быть переопределён в дочерних неабстрактных классах.",
        example: "class Shape(abc.ABC):\n    @abc.abstractmethod\n    def area(self): pass"
      },
      "abc.abstractmethod": {
        sig: "@abc.abstractmethod",
        kind: "Декоратор абстрактного метода (модуль abc)",
        desc: "Объявляет абстрактный метод, который обязан быть переопределён в дочерних неабстрактных классах.",
        example: "class Shape(abc.ABC):\n    @abc.abstractmethod\n    def area(self): pass"
      },
      "irq.handler": {
        sig: "@irq.handler(vec: int = ...)",
        kind: "Декоратор обработчика прерывания ISR (модуль irq)",
        desc: "Генерирует аппаратный пролог и эпилог обработчика прерывания (PUSHA/POPA/IRET, сохранение сегментов и 12-словный кадр контекста). Если указан номер вектора vec (0..255), автоматически регистрирует обработчик в таблице IVT при старте программы.",
        params: [{ name: "vec: int", doc: "Необязательный номер вектора прерывания (0x00..0xFF) для автоматической установки в IVT." }],
        example: "@irq.handler(0x21)\ndef on_keyboard():\n    sc = cpu.inb(0x60)\n    irq.eoi(1)"
      },
      "ABC": {
        sig: "class ABC",
        kind: "Базовый класс абстрактных классов (модуль abc)",
        desc: "Базовый класс для создания абстрактных классов (Abstract Base Classes).",
        example: "import abc\nclass Shape(abc.ABC):\n    @abc.abstractmethod\n    def area(self): pass"
      },
      "abc.ABC": {
        sig: "class abc.ABC",
        kind: "Базовый класс абстрактных классов (модуль abc)",
        desc: "Базовый класс для создания абстрактных классов (Abstract Base Classes).",
        example: "import abc\nclass Shape(abc.ABC):\n    @abc.abstractmethod\n    def area(self): pass"
      },
      "self": {
        sig: "self: Self",
        kind: "Ссылка на экземпляр класса (TensorLang)",
        desc: "Первый параметр методов класса, указывающий на текущий экземпляр объекта."
      },
      "object": {
        sig: "class object",
        kind: "Корневой базовый класс (TensorLang)",
        desc: "Базовый тип для всех классов в иерархии объектов."
      },
      "filter": {
        sig: "filter(fun: callable, iter: iterable) -> filter_iterator (list)",
        kind: "Встроенная функция (TensorLang)",
        desc: "Фильтрует элементы последовательности iter с помощью функции-предиката fun(elem) -> bool. Если первым аргументом передан None, оставляет все истинные (truthy) элементы.",
        params: [
          { name: "fun", doc: "Функция условия (принимает элемент и возвращает True/False), лямбда-выражение или None." },
          { name: "iter", doc: "Фильтруемая последовательность (список, кортеж, множество, диапазон)." }
        ],
        returns: "list — последовательность элементов, для которых fun(elem) вернула True.",
        example: "numbers = [-5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5]\ndef condition(number): return number > 1\nresult = filter(condition, numbers)\nfor n in result: print(n, end=\" \")  # 2 3 4 5"
      },
      "map": {
        sig: "map(fun: callable, iter: iterable) -> map_iterator (list)",
        kind: "Встроенная функция (TensorLang)",
        desc: "Применяет функцию преобразования fun к каждому элементу последовательности iter и возвращает последовательность преобразованных значений.",
        params: [
          { name: "fun", doc: "Функция преобразования (или лямбда-выражение), вызываемая для каждого элемента." },
          { name: "iter", doc: "Исходная последовательность элементов." }
        ],
        returns: "list — последовательность результатов применения fun к элементам iter.",
        example: "numbers = [1, 2, 3, 4, 5]\nresult = map(lambda n: n * n, numbers)\nfor n in result: print(n, end=\" \")  # 1 4 9 16 25"
      },
      "zip": {
        sig: "zip(*iterables) -> list[tuple]",
        kind: "Встроенная функция (TensorLang)",
        desc: "Объединяет соответствующие по индексу элементы из нескольких последовательностей в кортежи. Длина результата равна длине самой короткой последовательности.",
        params: [
          { name: "iterables", doc: "Две или более последовательности (списки, кортежи, строки, множества)." }
        ],
        returns: "list[tuple] — последовательность кортежей из объединённых элементов.",
        example: "numbers = [1, 2, 3]\nwords = [\"one\", \"two\", \"three\"]\nfor n, w in zip(numbers, words):\n    print(n, w)"
      },
      "enumerate": {
        sig: "enumerate(iterable: any, start: int = 0) -> list[tuple[int, any]]",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает последовательность пар (index, item), нумеруя элементы коллекции начиная со значения start.",
        params: [
          { name: "iterable", doc: "Перебираемая последовательность." },
          { name: "start", doc: "Начальное значение счётчика индекса (по умолчанию 0)." }
        ],
        returns: "list[tuple[int, any]] — пары (индекс, элемент).",
        example: "people = [\"Tom\", \"Bob\", \"Alice\"]\nfor idx, name in enumerate(people, 1):\n    print(idx, name)"
      },
      "min": {
        sig: "min(iterable: any) -> any",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает минимальный элемент последовательности или наименьший из переданных аргументов.",
        params: [
          { name: "iterable", doc: "Последовательность элементов или несколько позиционных аргументов." }
        ],
        returns: "int | float | str — наименьший элемент.",
        example: "numbers = [9, 21, 12, 1, 3, 15, 18]\nprint(min(numbers))  # 1"
      },
      "max": {
        sig: "max(iterable: any) -> any",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает максимальный элемент последовательности или наибольший из переданных аргументов.",
        params: [
          { name: "iterable", doc: "Последовательность элементов или несколько позиционных аргументов." }
        ],
        returns: "int | float | str — наибольший элемент.",
        example: "numbers = [9, 21, 12, 1, 3, 15, 18]\nprint(max(numbers))  # 21"
      },
      "sum": {
        sig: "sum(iterable: any, start: int = 0) -> int | float",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает сумму всех числовых элементов последовательности, прибавляя к начальному значению start.",
        params: [
          { name: "iterable", doc: "Последовательность чисел." },
          { name: "start", doc: "Начальное значение суммы (по умолчанию 0)." }
        ],
        returns: "int | float — сумма элементов.",
        example: "numbers = [1, 2, 3, 4, 5]\nprint(sum(numbers))  # 15"
      },
      "sorted": {
        sig: "sorted(iterable: any, key: any = None, reverse: bool = False) -> list",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает новый отсортированный список из элементов переданной последовательности, не изменяя исходную коллекцию.",
        params: [
          { name: "iterable", doc: "Сортируемая последовательность." },
          { name: "key", doc: "Функция ключа сортировки (например, key=str.lower)." },
          { name: "reverse", doc: "Если True — сортировка по убыванию." }
        ],
        returns: "list — новый отсортированный список.",
        example: "people = [\"Tom\", \"bob\", \"alice\"]\nsorted_people = sorted(people, key=str.lower)"
      },
      "reversed": {
        sig: "reversed(seq: iterable) -> list",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает элементы последовательности seq в обратном порядке.",
        params: [
          { name: "seq", doc: "Исходная последовательность (список, кортеж, строка, диапазон)." }
        ],
        returns: "list — элементы последовательности в обратном порядке.",
        example: "for n in reversed([1, 2, 3]):\n    print(n, end=\" \")  # 3 2 1"
      },
      "any": {
        sig: "any(iterable: any) -> bool",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает True, если хотя бы один элемент последовательности истинен (truthy). Для пустой коллекции возвращает False.",
        params: [
          { name: "iterable", doc: "Проверяемая последовательность." }
        ],
        returns: "bool — True, если есть хотя бы один истинный элемент.",
        example: "print(any([0, False, 5]))  # True"
      },
      "all": {
        sig: "all(iterable: any) -> bool",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает True, если все элементы последовательности истинны (truthy) или коллекция пуста.",
        params: [
          { name: "iterable", doc: "Проверяемая последовательность." }
        ],
        returns: "bool — True, если все элементы истинны.",
        example: "print(all([1, 2, 3]))  # True"
      },
      "frozenset": {
        sig: "frozenset(iterable: any = ()) -> frozenset",
        kind: "Встроенный класс коллекции (TensorLang)",
        desc: "Создаёт неизменяемое (замороженное) множество уникальных элементов.",
        params: [
          { name: "iterable", doc: "Последовательность элементов для инициализации неизменяемого множества." }
        ],
        returns: "frozenset — неизменяемое множество уникальных элементов.",
        example: "users = frozenset({\"Tom\", \"Bob\", \"Alice\"})"
      },
      "abs": {
        sig: "abs(x: int | float) -> int | float",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает абсолютное значение (модуль) числа x.",
        params: [
          { name: "x", doc: "Целое число или число с фиксированной точкой." }
        ],
        returns: "int | float — модуль числа x.",
        example: "print(abs(-5))  # 5"
      },
    "random.randint": {
        sig: "random.randint(min: int, max: int) -> int",
        kind: "Функция модуля random",
        desc: "Генерирует псевдослучайное целое число в диапазоне от min до max включительно.",
        params: [
            { name: "min", doc: "Минимальная граница диапазона." },
            { name: "max", doc: "Максимальная граница диапазона." }
        ]
    },
    "__name__": {
        sig: "__name__: str",
        kind: "Специальная переменная модуля (Python / TensorLang)",
        desc: "Содержит имя текущего модуля. Если модуль запускается как главный сценарий, значение __name__ равно \"__main__\".",
        example: "if __name__ == \"__main__\":\n    main()"
    },
    "dataclass": {
        sig: "@dataclass(init=True, repr=True, eq=True, order=False, unsafe_hash=False, frozen=False)",
        kind: "Декоратор data-класса (модуль dataclasses)",
        desc: "Автоматически генерирует специальные методы __init__(), __repr__(), __eq__() на основе аннотаций типов полей класса.",
        example: "from dataclasses import dataclass\n\n@dataclass\nclass Person:\n    name: str\n    age: int = 18"
    },
    "dataclasses.dataclass": {
        sig: "@dataclasses.dataclass(init=True, repr=True, eq=True, order=False, unsafe_hash=False, frozen=False)",
        kind: "Декоратор data-класса (модуль dataclasses)",
        desc: "Автоматически генерирует специальные методы __init__(), __repr__(), __eq__() на основе аннотаций типов полей класса."
    },
    "Decimal": {
        sig: "Decimal(value: str | int = '0') -> Decimal",
        kind: "Класс десятичных чисел с фиксированной точностью (модуль decimal)",
        desc: "Представляет десятичное число с высокой точностью без погрешностей двоичного представления float. Поддерживает арифметические операции и округление методом quantize().",
        params: [{ name: "value", doc: "Строковое или целочисленное представление десятичного числа (например, \"0.1\")." }],
        returns: "Decimal — объект десятичного числа.",
        example: "from decimal import Decimal\nnumber = Decimal(\"0.1\") + Decimal(\"0.1\") + Decimal(\"0.1\")\nprint(number)  # 0.3"
    },
    "decimal.Decimal": {
        sig: "decimal.Decimal(value: str | int = '0') -> Decimal",
        kind: "Класс десятичных чисел (модуль decimal)",
        desc: "Представляет десятичное число с фиксированной точностью.",
        params: [{ name: "value", doc: "Строка или целое число." }],
        returns: "Decimal — объект десятичного числа."
    },
    "quantize": {
        sig: "Decimal.quantize(exp: Decimal, rounding: str = None) -> Decimal",
        kind: "Метод округления (decimal.Decimal)",
        desc: "Округляет число Decimal до указанного количества знаков после запятой по шаблону exp (например, Decimal(\"1.00\")) с заданным режимом округления.",
        params: [
            { name: "exp", doc: "Объект Decimal, задающий формат точности (например, Decimal(\"1.00\"))." },
            { name: "rounding", doc: "Режим округления: ROUND_HALF_UP, ROUND_HALF_EVEN, ROUND_HALF_DOWN, ROUND_CEILING, ROUND_FLOOR, ROUND_DOWN, ROUND_UP, ROUND_05UP." }
        ],
        returns: "Decimal — округлённое число."
    },
    "Decimal.quantize": {
        sig: "Decimal.quantize(exp: Decimal, rounding: str = None) -> Decimal",
        kind: "Метод округления (decimal.Decimal)",
        desc: "Округляет объект Decimal до точности образца exp с выбранной стратегией округления.",
        returns: "Decimal — округлённое число."
    },
    "random.random": {
        sig: "random.random() -> float",
        kind: "Функция модуля random",
        desc: "Генерирует псевдослучайное число с плавающей точкой в полуинтервале [0.0, 1.0).",
        returns: "float — случайное число от 0.0 до 1.0."
    },
    "random.randrange": {
        sig: "random.randrange(start: int, stop: int = ..., step: int = 1) -> int",
        kind: "Функция модуля random",
        desc: "Возвращает случайно выбранное целое число из диапазона range(start, stop, step).",
        params: [
            { name: "start", doc: "Начальное значение диапазона (или верхняя граница, если передан один аргумент)." },
            { name: "stop", doc: "Верхняя граница диапазона (не включается)." },
            { name: "step", doc: "Шаг изменения числа в диапазоне (по умолчанию 1)." }
        ],
        returns: "int — случайное число из указанного диапазона."
    },
    "randrange": {
        sig: "randrange(start: int, stop: int = ..., step: int = 1) -> int",
        kind: "Функция модуля random",
        desc: "Возвращает случайно выбранное целое число из диапазона range(start, stop, step)."
    },
    "randint": {
        sig: "randint(a: int, b: int) -> int",
        kind: "Функция модуля random",
        desc: "Генерирует псевдослучайное целое число в диапазоне от a до b включительно."
    },
    "random.shuffle": {
        sig: "random.shuffle(x: list) -> None",
        kind: "Функция модуля random",
        desc: "Перемешивает элементы изменяемой последовательности (списка) x случайным образом на месте."
    },
    "shuffle": {
        sig: "shuffle(x: list) -> None",
        kind: "Функция модуля random",
        desc: "Перемешивает элементы списка x случайным образом на месте."
    },
    "random.choice": {
        sig: "random.choice(seq: sequence) -> any",
        kind: "Функция модуля random",
        desc: "Возвращает случайный элемент из непустой последовательности seq."
    },
    "choice": {
        sig: "choice(seq: sequence) -> any",
        kind: "Функция модуля random / secrets",
        desc: "Возвращает случайный элемент из непустой последовательности seq."
    },
    "random.seed": {
        sig: "random.seed(a: int = None) -> None",
        kind: "Функция модуля random",
        desc: "Инициализирует генератор псевдослучайных чисел заданным начальным значением a."
    },
    "math.pow": {
        sig: "math.pow(x: float | int, y: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возводит число x в степень y и возвращает результат типа float."
    },
    "math.sqrt": {
        sig: "math.sqrt(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает квадратный корень числа x."
    },
    "math.ceil": {
        sig: "math.ceil(x: float | int) -> int",
        kind: "Функция модуля math",
        desc: "Округляет число x вверх до ближайшего наибольшего целого."
    },
    "math.floor": {
        sig: "math.floor(x: float | int) -> int",
        kind: "Функция модуля math",
        desc: "Округляет число x вниз до ближайшего наименьшего целого."
    },
    "math.factorial": {
        sig: "math.factorial(n: int) -> int",
        kind: "Функция модуля math",
        desc: "Возвращает факториал целого неотрицательного числа n (n!)."
    },
    "math.gcd": {
        sig: "math.gcd(a: int, b: int) -> int",
        kind: "Функция модуля math",
        desc: "Возвращает наибольший общий делитель (НОД) двух целых чисел."
    },
    "math.degrees": {
        sig: "math.degrees(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Переводит угол x из радиан в градусы."
    },
    "math.radians": {
        sig: "math.radians(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Переводит угол x из градусов в радианы."
    },
    "math.cos": {
        sig: "math.cos(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает косинус угла x (в радианах)."
    },
    "math.sin": {
        sig: "math.sin(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает синус угла x (в радианах)."
    },
    "math.tan": {
        sig: "math.tan(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает тангенс угла x (в радианах)."
    },
    "math.acos": {
        sig: "math.acos(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает арккосинус числа x в радианах."
    },
    "math.asin": {
        sig: "math.asin(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает арксинус числа x в радианах."
    },
    "math.atan": {
        sig: "math.atan(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает арктангенс числа x в радианах."
    },
    "math.log": {
        sig: "math.log(x: float | int, base: float = math.e) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает логарифм числа x по основанию base (по умолчанию натуральный логарифм)."
    },
    "math.log10": {
        sig: "math.log10(x: float | int) -> float",
        kind: "Функция модуля math",
        desc: "Возвращает десятичный логарифм числа x."
    },
    "secrets.choice": {
        sig: "secrets.choice(seq: sequence) -> any",
        kind: "Функция модуля secrets",
        desc: "Возвращает криптографически стойкий случайный элемент из непустой последовательности seq."
    },
    "secrets.randbelow": {
        sig: "secrets.randbelow(exclusive_upper_bound: int) -> int",
        kind: "Функция модуля secrets",
        desc: "Возвращает случайное целое число в полуинтервале [0, exclusive_upper_bound)."
    },
    "secrets.randbits": {
        sig: "secrets.randbits(k: int) -> int",
        kind: "Функция модуля secrets",
        desc: "Возвращает неотрицательное целое число с k случайными битами."
    },
    "secrets.token_bytes": {
        sig: "secrets.token_bytes(nbytes: int = 32) -> bytes",
        kind: "Функция модуля secrets",
        desc: "Возвращает случайную байтовую строку, содержащую nbytes байт."
    },
    "secrets.token_hex": {
        sig: "secrets.token_hex(nbytes: int = 32) -> str",
        kind: "Функция модуля secrets",
        desc: "Возвращает случайную текстовую строку в шестнадцатеричном формате (nbytes случайных байт)."
    },
    "secrets.token_urlsafe": {
        sig: "secrets.token_urlsafe(nbytes: int = 32) -> str",
        kind: "Функция модуля secrets",
        desc: "Возвращает случайную URL-безопасную текстовую строку в кодировке Base64."
    },
    "secrets.compare_digest": {
        sig: "secrets.compare_digest(a: str | bytes, b: str | bytes) -> bool",
        kind: "Функция модуля secrets",
        desc: "Сравнивает две строки или байтовые последовательности за константное время."
    },
    "timeit.timeit": {
        sig: "timeit.timeit(stmt='pass', setup='pass', timer=default_timer, number: int = 1000000, globals=None) -> float",
        kind: "Функция модуля timeit",
        desc: "Выполняет выражение stmt указанное количество раз (number) и возвращает общее время выполнения в секундах."
    },
    "timeit.default_timer": {
        sig: "timeit.default_timer() -> float",
        kind: "Функция модуля timeit",
        desc: "Таймер по умолчанию с наивысшим доступным разрешением."
    },
    "sched.scheduler": {
        sig: "sched.scheduler(timefunc=time.monotonic, delayfunc=time.sleep) -> scheduler",
        kind: "Класс модуля sched",
        desc: "Создаёт объект планировщика событий общего назначения с методами enter(), enterabs(), cancel() и run().",
        params: [
            { name: "timefunc: callable = time.monotonic", doc: "Функция без аргументов, возвращающая текущее время (например, time.time)." },
            { name: "delayfunc: callable = time.sleep", doc: "Функция задержки с одним аргументом (например, time.sleep)." }
        ],
        returns: "sched.scheduler — экземпляр планировщика событий."
    },
    "scheduler": {
        sig: "sched.scheduler(timefunc=time.monotonic, delayfunc=time.sleep) -> scheduler",
        kind: "Класс модуля sched",
        desc: "Создаёт объект планировщика событий общего назначения с методами enter(), enterabs(), cancel() и run()."
    },
    "sched.enter": {
        sig: "scheduler.enter(delay: float | int, priority: int, action: callable, argument: tuple = (), kwargs: dict = {}) -> Event",
        kind: "Метод планировщика sched.scheduler",
        desc: "Планирует выполнение функции action через заданную задержку delay (в секундах). События с меньшим priority выполняются раньше при совпадении времени.",
        params: [
            { name: "delay: float | int", doc: "Задержка перед выполнением задачи в секундах." },
            { name: "priority: int", doc: "Приоритет события (меньшее число — более высокий приоритет)." },
            { name: "action: callable", doc: "Функция, вызываемая при наступлении события." },
            { name: "argument: tuple = ()", doc: "Кортеж позиционных аргументов для функции action." },
            { name: "kwargs: dict = {}", doc: "Словарь именованных аргументов для функции action." }
        ],
        returns: "Event — идентификатор запланированного события."
    },
    "scheduler.enter": {
        sig: "scheduler.enter(delay: float | int, priority: int, action: callable, argument: tuple = (), kwargs: dict = {}) -> Event",
        kind: "Метод планировщика sched.scheduler",
        desc: "Планирует выполнение функции action через заданную задержку delay (в секундах)."
    },
    "enter": {
        sig: "scheduler.enter(delay: float | int, priority: int, action: callable, argument: tuple = (), kwargs: dict = {}) -> Event",
        kind: "Метод планировщика sched.scheduler",
        desc: "Планирует выполнение функции action через заданную задержку delay (в секундах).",
        params: [
            { name: "delay: float | int", doc: "Задержка перед выполнением задачи в секундах." },
            { name: "priority: int", doc: "Приоритет события (меньшее число — более высокий приоритет)." },
            { name: "action: callable", doc: "Функция, вызываемая при наступлении события." },
            { name: "argument: tuple = ()", doc: "Кортеж позиционных аргументов для функции action." },
            { name: "kwargs: dict = {}", doc: "Словарь именованных аргументов для функции action." }
        ],
        returns: "Event — идентификатор запланированного события."
    },
    "sched.enterabs": {
        sig: "scheduler.enterabs(time: float, priority: int, action: callable, argument: tuple = (), kwargs: dict = {}) -> Event",
        kind: "Метод планировщика sched.scheduler",
        desc: "Планирует выполнение функции action в абсолютный момент времени time."
    },
    "enterabs": {
        sig: "scheduler.enterabs(time: float, priority: int, action: callable, argument: tuple = (), kwargs: dict = {}) -> Event",
        kind: "Метод планировщика sched.scheduler",
        desc: "Планирует выполнение функции action в абсолютный момент времени time."
    },
    "sched.cancel": {
        sig: "scheduler.cancel(event: Event) -> None",
        kind: "Метод планировщика sched.scheduler",
        desc: "Удаляет запланированное событие event из очереди планировщика."
    },
    "cancel": {
        sig: "scheduler.cancel(event: Event) -> None",
        kind: "Метод планировщика sched.scheduler",
        desc: "Удаляет запланированное событие event из очереди планировщика."
    },
    "sched.run": {
        sig: "scheduler.run(blocking: bool = True) -> float | None",
        kind: "Метод планировщика sched.scheduler",
        desc: "Запускает выполнение всех запланированных событий в очереди планировщика в порядке времени и приоритета.",
        params: [
            { name: "blocking: bool = True", doc: "Ожидать и выполнить все события очереди (по умолчанию True)." }
        ],
        returns: "None"
    },
    "run": {
        sig: "scheduler.run(blocking: bool = True) -> float | None",
        kind: "Метод планировщика sched.scheduler",
        desc: "Запускает выполнение всех запланированных событий в очереди планировщика в порядке времени и приоритета.",
        params: [
            { name: "blocking: bool = True", doc: "Ожидать и выполнить все события очереди (по умолчанию True)." }
        ],
        returns: "None"
    },
    "time.time": {
        sig: "time.time() -> float",
        kind: "Функция модуля time",
        desc: "Возвращает текущее время в секундах с начала эпохи Unix (1 января 1970, 00:00:00 UTC)."
    },
    "time.sleep": {
        sig: "time.sleep(secs: float | int) -> None",
        kind: "Функция модуля time",
        desc: "Приостанавливает выполнение программы на заданное количество секунд secs.",
        params: [{ name: "secs: float | int", doc: "Длительность паузы в секундах." }]
    },
    "time.localtime": {
        sig: "time.localtime(secs: float = None) -> time.struct_time",
        kind: "Функция модуля time",
        desc: "Преобразует секунды с начала эпохи (или текущее системное время) в кортеж локального времени struct_time (UTC+3).",
        params: [{ name: "secs: float | int = None", doc: "Количество секунд с начала эпохи (необязательно)." }]
    },
    "time.gmtime": {
        sig: "time.gmtime(secs: float = None) -> time.struct_time",
        kind: "Функция модуля time",
        desc: "Преобразует секунды с начала эпохи (или текущее время) в кортеж времени UTC struct_time."
    },
    "time.strftime": {
        sig: "time.strftime(format: str, t: time.struct_time = None) -> str",
        kind: "Функция модуля time",
        desc: "Форматирует структуру времени t (или текущее локальное время) в строку по шаблону format.",
        params: [
            { name: "format: str", doc: "Строка формата (%H, %M, %S, %d, %m, %Y и др.)." },
            { name: "t: time.struct_time = None", doc: "Структура времени (по умолчанию time.localtime())." }
        ]
    },
    "time.asctime": {
        sig: "time.asctime(t: time.struct_time = None) -> str",
        kind: "Функция модуля time",
        desc: "Преобразует структуру времени struct_time в 24-символьную строку вида 'Thu Jan  1 03:00:00 1970'."
    },
    "time.ctime": {
        sig: "time.ctime(secs: float = None) -> str",
        kind: "Функция модуля time",
        desc: "Преобразует время в секундах с начала эпохи в 24-символьную строку даты и времени."
    },
    "time.mktime": {
        sig: "time.mktime(t: time.struct_time) -> float",
        kind: "Функция модуля time",
        desc: "Преобразует структуру локального времени struct_time обратно в секунды с начала эпохи."
    },
    "py_compile.compile": {
        sig: "py_compile.compile(file: str, cfile: str = None, dfile: str = None, doraise: bool = False, optimize: int = -1) -> str",
        kind: "Функция модуля py_compile",
        desc: "Компилирует исходный файл Python (.py) в байткод (.pyc)."
    },
      "index": {
        sig: "seq.index(item[, start[, end]]) / str.index(sub[, start[, end]]) -> int",
        kind: "Метод последовательности / строки (list, tuple, str)",
        desc: "Возвращает индекс первого вхождения элемента item в списке/кортеже или подстроки sub в строке (начиная с индекса start до end). Если элемент или подстрока не найдены, генерирует исключение ValueError.",
        params: [
          { name: "sub: any", doc: "Искомый элемент последовательности или подстрока." },
          { name: "start: int = 0", doc: "Индекс начала поиска (необязательно)." },
          { name: "end: int = len(seq)", doc: "Индекс окончания поиска (необязательно)." }
        ],
        returns: "int — индекс первого найденного вхождения.",
        example: "welcome = \"Hello world! Goodbye world!\"\nindex = welcome.index(\"wor\")\nprint(index)  # 6"
      },
      "str.index": {
        sig: "str.index(sub: str[, start: int[, end: int]]) -> int",
        kind: "Метод строки (str)",
        desc: "Ищет в строке подстроку sub и возвращает индекс первого вхождения (начиная с индекса start до end). Если подстрока не найдена, генерирует исключение ValueError.",
        params: [
          { name: "sub: str", doc: "Искомая подстрока." },
          { name: "start: int = 0", doc: "Индекс, с которого начинается поиск (необязательно)." },
          { name: "end: int = len(str)", doc: "Индекс, до которого ведётся поиск (необязательно)." }
        ],
        returns: "int — индекс первого вхождения подстроки.",
        example: "welcome = \"Hello world! Goodbye world!\"\nindex = welcome.index(\"wor\", 10)\nprint(index)  # 21"
      },
      "count": {
        sig: "seq.count(item) / str.count(sub[, start[, end]]) -> int",
        kind: "Метод последовательности / строки (list, tuple, str)",
        desc: "Возвращает количество вхождений элемента item в последовательности или непересекающихся вхождений подстроки sub в строке (в срезе [start:end]).",
        params: [
          { name: "sub: any", doc: "Элемент или подстрока для подсчёта вхождений." },
          { name: "start: int = 0", doc: "Начальный индекс поиска в строке (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс поиска в строке (необязательно)." }
        ],
        returns: "int — количество найденных вхождений.",
        example: "welcome = \"Hello world! Goodbye world!\"\nprint(welcome.count(\"wor\"))  # 2"
      },
      "str.count": {
        sig: "str.count(sub: str[, start: int[, end: int]]) -> int",
        kind: "Метод строки (str)",
        desc: "Возвращает количество непересекающихся вхождений подстроки sub в строку (или в её срез [start:end]).",
        params: [
          { name: "sub: str", doc: "Искомая подстрока для подсчёта." },
          { name: "start: int = 0", doc: "Начальный индекс среза (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс среза (необязательно)." }
        ],
        returns: "int — число непересекающихся вхождений подстроки.",
        example: "welcome = \"Hello world! Goodbye world!\"\nprint(welcome.count(\"wor\"))  # 2"
      },
      "isalpha": {
        sig: "str.isalpha() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и состоит только из алфавитных символов (букв любого алфавита Unicode). Если в строке есть пробелы, цифры или знаки препинания, возвращает False.",
        params: [],
        returns: "bool — True, если все символы строки являются буквами.",
        example: "str1 = \"hello\"\nprint(str1.isalpha())  # True\nstr2 = \"hello world\"\nprint(str2.isalpha())  # False"
      },
      "str.isalpha": {
        sig: "str.isalpha() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и состоит только из алфавитных символов.",
        params: [],
        returns: "bool — True, если все символы строки являются буквами.",
        example: "str1 = \"hello\"\nprint(str1.isalpha())  # True"
      },
      "islower": {
        sig: "str.islower() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка содержит хотя бы один буквенный символ и все буквенные символы строки находятся в нижнем регистре.",
        params: [],
        returns: "bool — True, если все буквы строки в нижнем регистре.",
        example: "print(\"hello\".islower())  # True\nprint(\"Hello\".islower())  # False"
      },
      "str.islower": {
        sig: "str.islower() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка состоит только из символов в нижнем регистре.",
        params: [],
        returns: "bool — True, если все буквы строки в нижнем регистре.",
        example: "print(\"hello\".islower())  # True"
      },
      "isupper": {
        sig: "str.isupper() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка содержит хотя бы один буквенный символ и все буквенные символы строки находятся в верхнем регистре.",
        params: [],
        returns: "bool — True, если все буквы строки в верхнем регистре.",
        example: "print(\"HELLO\".isupper())  # True\nprint(\"Hello\".isupper())  # False"
      },
      "str.isupper": {
        sig: "str.isupper() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если все буквенные символы строки находятся в верхнем регистре.",
        params: [],
        returns: "bool — True, если все буквы строки в верхнем регистре.",
        example: "print(\"HELLO\".isupper())  # True"
      },
      "isdigit": {
        sig: "str.isdigit() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и все символы строки являются цифрами.",
        params: [],
        returns: "bool — True, если все символы строки — цифры.",
        example: "string = input(\"Введите число: \")\nif string.isdigit():\n    number = int(string)\n    print(number)"
      },
      "str.isdigit": {
        sig: "str.isdigit() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и все символы строки являются цифрами.",
        params: [],
        returns: "bool — True, если все символы строки — цифры.",
        example: "print(\"12345\".isdigit())  # True"
      },
      "isnumeric": {
        sig: "str.isnumeric() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и представляет собой число (все символы строки являются числовыми символами Unicode, включая цифры и дроби).",
        params: [],
        returns: "bool — True, если строка состоит только из числовых символов.",
        example: "print(\"12345\".isnumeric())  # True\nprint(\"12.34\".isnumeric())  # False"
      },
      "str.isnumeric": {
        sig: "str.isnumeric() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка представляет собой число (все символы являются числовыми).",
        params: [],
        returns: "bool — True, если строка состоит только из числовых символов.",
        example: "print(\"12345\".isnumeric())  # True"
      },
      "isalnum": {
        sig: "str.isalnum() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и состоит только из букв и/или цифр (без пробелов и знаков препинания).",
        params: [],
        returns: "bool — True, если все символы буквенно-цифровые.",
        example: "print(\"abc123\".isalnum())  # True\nprint(\"abc 123\".isalnum())  # False"
      },
      "str.isalnum": {
        sig: "str.isalnum() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и состоит только из букв и/или цифр.",
        params: [],
        returns: "bool — True, если все символы буквенно-цифровые.",
        example: "print(\"abc123\".isalnum())  # True"
      },
      "isspace": {
        sig: "str.isspace() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и содержит только пробельные символы (пробел ' ', табуляция '\\t', перевод строки '\\n').",
        params: [],
        returns: "bool — True, если все символы пробельные.",
        example: "print(\"   \".isspace())  # True\nprint(\" a \".isspace())  # False"
      },
      "str.isspace": {
        sig: "str.isspace() -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка не пуста и содержит только пробельные символы.",
        params: [],
        returns: "bool — True, если все символы пробельные.",
        example: "print(\"   \".isspace())  # True"
      },
      "startswith": {
        sig: "str.startswith(prefix: str[, start: int[, end: int]]) -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка (или её срез [start:end]) начинается с указанной подстроки prefix (регистрозависимо).",
        params: [
          { name: "prefix: str | tuple[str, ...]", doc: "Проверяемый префикс (подстрока или кортеж префиксов)." },
          { name: "start: int = 0", doc: "Начальный индекс проверки (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс проверки (необязательно)." }
        ],
        returns: "bool — True, если строка начинается с prefix.",
        example: "phone = \"+1-234-567-89-10\"\nif phone.startswith(\"+1\"):\n    print(\"Код США\")"
      },
      "str.startswith": {
        sig: "str.startswith(prefix: str[, start: int[, end: int]]) -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка начинается с подстроки prefix.",
        params: [
          { name: "prefix: str | tuple[str, ...]", doc: "Проверяемый префикс (подстрока или кортеж префиксов)." },
          { name: "start: int = 0", doc: "Начальный индекс проверки (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс проверки (необязательно)." }
        ],
        returns: "bool — True, если строка начинается с prefix.",
        example: "phone = \"+1-234-567-89-10\"\nprint(phone.startswith(\"+1\"))  # True"
      },
      "endswith": {
        sig: "str.endswith(suffix: str[, start: int[, end: int]]) -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка (или её срез [start:end]) оканчивается на указанную подстроку suffix (регистрозависимо).",
        params: [
          { name: "suffix: str | tuple[str, ...]", doc: "Проверяемый суффикс (подстрока или кортеж суффиксов)." },
          { name: "start: int = 0", doc: "Начальный индекс проверки (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс проверки (необязательно)." }
        ],
        returns: "bool — True, если строка оканчивается на suffix.",
        example: "filename = \"hello.py\"\nif filename.endswith(\".py\"):\n    print(\"Файл Python\")"
      },
      "str.endswith": {
        sig: "str.endswith(suffix: str[, start: int[, end: int]]) -> bool",
        kind: "Метод строки (str)",
        desc: "Возвращает True, если строка оканчивается на подстроку suffix.",
        params: [
          { name: "suffix: str | tuple[str, ...]", doc: "Проверяемый суффикс (подстрока или кортеж суффиксов)." },
          { name: "start: int = 0", doc: "Начальный индекс проверки (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс проверки (необязательно)." }
        ],
        returns: "bool — True, если строка оканчивается на suffix.",
        example: "filename = \"hello.py\"\nprint(filename.endswith(\".py\"))  # True"
      },
      "lower": {
        sig: "str.lower() -> str",
        kind: "Метод строки (str)",
        desc: "Возвращает новую строку, в которой все буквенные символы переведены в нижний регистр.",
        params: [],
        returns: "str — строка в нижнем регистре.",
        example: "str1 = \"Hello World\"\nprint(str1.lower())  # hello world"
      },
      "str.lower": {
        sig: "str.lower() -> str",
        kind: "Метод строки (str)",
        desc: "Переводит все символы строки в нижний регистр.",
        params: [],
        returns: "str — строка в нижнем регистре.",
        example: "print(\"Hello World\".lower())  # hello world"
      },
      "upper": {
        sig: "str.upper() -> str",
        kind: "Метод строки (str)",
        desc: "Возвращает новую строку, в которой все буквенные символы переведены в верхний регистр.",
        params: [],
        returns: "str — строка в верхнем регистре.",
        example: "str1 = \"Hello World\"\nprint(str1.upper())  # HELLO WORLD"
      },
      "str.upper": {
        sig: "str.upper() -> str",
        kind: "Метод строки (str)",
        desc: "Переводит все символы строки в верхний регистр.",
        params: [],
        returns: "str — строка в верхнем регистре.",
        example: "print(\"Hello World\".upper())  # HELLO WORLD"
      },
      "title": {
        sig: "str.title() -> str",
        kind: "Метод строки (str)",
        desc: "Возвращает копию строки, в которой начальные символы всех слов переведены в верхний регистр, а остальные символы — в нижний.",
        params: [],
        returns: "str — строка с заглавными первыми буквами каждого слова.",
        example: "print(\"hello world\".title())  # Hello World"
      },
      "str.title": {
        sig: "str.title() -> str",
        kind: "Метод строки (str)",
        desc: "Начальные символы всех слов в строке переводятся в верхний регистр, а остальные — в нижний.",
        params: [],
        returns: "str — строка с заглавными первыми буквами каждого слова.",
        example: "print(\"hello world\".title())  # Hello World"
      },
      "capitalize": {
        sig: "str.capitalize() -> str",
        kind: "Метод строки (str)",
        desc: "Переводит в верхний регистр первую букву только самого первого слова строки, а все остальные буквы переводит в нижний регистр.",
        params: [],
        returns: "str — строка с первой заглавной буквой.",
        example: "print(\"hello world\".capitalize())  # Hello world"
      },
      "str.capitalize": {
        sig: "str.capitalize() -> str",
        kind: "Метод строки (str)",
        desc: "Переводит в верхний регистр первую букву только самого первого слова строки.",
        params: [],
        returns: "str — строка с первой заглавной буквой.",
        example: "print(\"hello world\".capitalize())  # Hello world"
      },
      "swapcase": {
        sig: "str.swapcase() -> str",
        kind: "Метод строки (str)",
        desc: "Возвращает копию строки, в которой строчные буквы заменены на заглавные, а заглавные — на строчные.",
        params: [],
        returns: "str — строка с инвертированным регистром символов.",
        example: "print(\"Hello World\".swapcase())  # hELLO wORLD"
      },
      "str.swapcase": {
        sig: "str.swapcase() -> str",
        kind: "Метод строки (str)",
        desc: "Меняет регистр всех буквенных символов строки на противоположный.",
        params: [],
        returns: "str — строка с инвертированным регистром символов.",
        example: "print(\"Hello World\".swapcase())  # hELLO wORLD"
      },
      "lstrip": {
        sig: "str.lstrip([chars: str]) -> str",
        kind: "Метод строки (str)",
        desc: "Удаляет начальные (ведущие) пробелы или символы из набора chars слева от строки.",
        params: [
          { name: "chars: str = None", doc: "Строка с набором удаляемых символов (по умолчанию удаляются пробельные символы)." }
        ],
        returns: "str — строка без начальных пробелов (или символов chars).",
        example: "string = \"   hello  world!  \"\nprint(string.lstrip())  # \"hello  world!  \""
      },
      "str.lstrip": {
        sig: "str.lstrip([chars: str]) -> str",
        kind: "Метод строки (str)",
        desc: "Удаляет начальные пробелы (или указанные в chars символы) из строки.",
        params: [
          { name: "chars: str = None", doc: "Строка с набором удаляемых символов (по умолчанию пробелы)." }
        ],
        returns: "str — строка без начальных пробелов.",
        example: "string = \"   hello  world!  \"\nprint(string.lstrip())  # \"hello  world!  \""
      },
      "rstrip": {
        sig: "str.rstrip([chars: str]) -> str",
        kind: "Метод строки (str)",
        desc: "Удаляет конечные (замыкающие) пробелы или символы из набора chars справа от строки.",
        params: [
          { name: "chars: str = None", doc: "Строка с набором удаляемых символов (по умолчанию удаляются пробельные символы)." }
        ],
        returns: "str — строка без конечных пробелов (или символов chars).",
        example: "string = \"   hello  world!  \"\nprint(string.rstrip())  # \"   hello  world!\""
      },
      "str.rstrip": {
        sig: "str.rstrip([chars: str]) -> str",
        kind: "Метод строки (str)",
        desc: "Удаляет конечные пробелы (или указанные в chars символы) из строки.",
        params: [
          { name: "chars: str = None", doc: "Строка с набором удаляемых символов (по умолчанию пробелы)." }
        ],
        returns: "str — строка без конечных пробелов.",
        example: "string = \"   hello  world!  \"\nprint(string.rstrip())  # \"   hello  world!\""
      },
      "strip": {
        sig: "str.strip([chars: str]) -> str",
        kind: "Метод строки (str)",
        desc: "Удаляет начальные и конечные пробелы (или символы из набора chars) с обеих сторон строки.",
        params: [
          { name: "chars: str = None", doc: "Строка с набором удаляемых символов (по умолчанию удаляются пробельные символы)." }
        ],
        returns: "str — очищенная с краёв строка.",
        example: "string = \"   hello  world!  \"\nprint(string.strip())  # \"hello  world!\""
      },
      "str.strip": {
        sig: "str.strip([chars: str]) -> str",
        kind: "Метод строки (str)",
        desc: "Удаляет начальные и конечные пробелы (или указанные в chars символы) из строки.",
        params: [
          { name: "chars: str = None", doc: "Строка с набором удаляемых символов (по умолчанию пробелы)." }
        ],
        returns: "str — очищенная с краёв строка.",
        example: "string = \"   hello  world!  \"\nprint(string.strip())  # \"hello  world!\""
      },
      "ljust": {
        sig: "str.ljust(width: int[, fillchar: str = ' ']) -> str",
        kind: "Метод строки (str)",
        desc: "Если длина строки меньше параметра width, то справа от строки добавляются символы fillchar (по умолчанию пробелы), чтобы дополнить длину строки до width.",
        params: [
          { name: "width: int", doc: "Требуемая минимальная ширина результирующей строки." },
          { name: "fillchar: str = ' '", doc: "Символ-заполнитель (по умолчанию пробел)." }
        ],
        returns: "str — выровненная по левому краю строка.",
        example: "print(\"iPhone 7:\".ljust(15), \"52000\".rjust(10))"
      },
      "str.ljust": {
        sig: "str.ljust(width: int[, fillchar: str = ' ']) -> str",
        kind: "Метод строки (str)",
        desc: "Дополняет строку справа символами fillchar (по умолчанию пробелами) до длины width.",
        params: [
          { name: "width: int", doc: "Требуемая минимальная ширина строки." },
          { name: "fillchar: str = ' '", doc: "Символ-заполнитель (по умолчанию пробел)." }
        ],
        returns: "str — выровненная по левому краю строка.",
        example: "print(\"iPhone 7:\".ljust(15), \"52000\".rjust(10))"
      },
      "rjust": {
        sig: "str.rjust(width: int[, fillchar: str = ' ']) -> str",
        kind: "Метод строки (str)",
        desc: "Если длина строки меньше параметра width, то слева от строки добавляются символы fillchar (по умолчанию пробелы), чтобы дополнить длину строки до width.",
        params: [
          { name: "width: int", doc: "Требуемая минимальная ширина результирующей строки." },
          { name: "fillchar: str = ' '", doc: "Символ-заполнитель (по умолчанию пробел)." }
        ],
        returns: "str — выровненная по правому краю строка.",
        example: "print(\"iPhone 7:\".ljust(15), \"52000\".rjust(10))"
      },
      "str.rjust": {
        sig: "str.rjust(width: int[, fillchar: str = ' ']) -> str",
        kind: "Метод строки (str)",
        desc: "Дополняет строку слева символами fillchar (по умолчанию пробелами) до длины width.",
        params: [
          { name: "width: int", doc: "Требуемая минимальная ширина строки." },
          { name: "fillchar: str = ' '", doc: "Символ-заполнитель (по умолчанию пробел)." }
        ],
        returns: "str — выровненная по правому краю строка.",
        example: "print(\"52000\".rjust(10))"
      },
      "center": {
        sig: "str.center(width: int[, fillchar: str = ' ']) -> str",
        kind: "Метод строки (str)",
        desc: "Если длина строки меньше параметра width, то слева и справа от строки равномерно добавляются символы fillchar (по умолчанию пробелы), чтобы выровнять строку по центру до ширины width.",
        params: [
          { name: "width: int", doc: "Требуемая итоговая ширина строки." },
          { name: "fillchar: str = ' '", doc: "Символ-заполнитель (по умолчанию пробел)." }
        ],
        returns: "str — отцентрированная строка длины не менее width.",
        example: "print(\"Welcome to Python\".center(25, \"*\"))  # ****Welcome to Python****"
      },
      "str.center": {
        sig: "str.center(width: int[, fillchar: str = ' ']) -> str",
        kind: "Метод строки (str)",
        desc: "Выравнивает строку по центру до ширины width, дополняя её слева и справа символами fillchar.",
        params: [
          { name: "width: int", doc: "Требуемая итоговая ширина строки." },
          { name: "fillchar: str = ' '", doc: "Символ-заполнитель (по умолчанию пробел)." }
        ],
        returns: "str — отцентрированная строка.",
        example: "print(\"Welcome\".center(15, \"*\"))"
      },
      "zfill": {
        sig: "str.zfill(width: int) -> str",
        kind: "Метод строки (str)",
        desc: "Дополняет строку нулями '0' слева до указанной длины width. Если строка начинается со знака '+' или '-', нули вставляются после знака.",
        params: [
          { name: "width: int", doc: "Требуемая минимальная длина строки." }
        ],
        returns: "str — строка, дополненная ведущими нулями.",
        example: "print(\"42\".zfill(5))   # 00042\nprint(\"-42\".zfill(5))  # -0042"
      },
      "str.zfill": {
        sig: "str.zfill(width: int) -> str",
        kind: "Метод строки (str)",
        desc: "Дополняет числовую строку нулями '0' слева до длины width (сохраняя ведущий знак '+' или '-').",
        params: [
          { name: "width: int", doc: "Требуемая минимальная длина строки." }
        ],
        returns: "str — строка, дополненная ведущими нулями.",
        example: "print(\"42\".zfill(5))  # 00042"
      },
      "find": {
        sig: "str.find(sub: str[, start: int[, end: int]]) -> int",
        kind: "Метод строки (str)",
        desc: "Ищет в строке подстроку sub и возвращает индекс первого вхождения (начиная с индекса start до end). Если подстрока не найдена, возвращает число -1.",
        params: [
          { name: "sub: str", doc: "Искомая подстрока." },
          { name: "start: int = 0", doc: "Индекс, с которого начинается поиск (необязательно)." },
          { name: "end: int = len(str)", doc: "Индекс, до которого ведётся поиск (необязательно)." }
        ],
        returns: "int — индекс первого вхождения подстроки или -1, если ничего не найдено.",
        example: "welcome = \"Hello world! Goodbye world!\"\nindex = welcome.find(\"wor\")\nprint(index)  # 6\nprint(welcome.find(\"wor\", 10, 15))  # -1"
      },
      "str.find": {
        sig: "str.find(sub: str[, start: int[, end: int]]) -> int",
        kind: "Метод строки (str)",
        desc: "Возвращает индекс первого вхождения подстроки sub (или -1, если подстрока не найдена).",
        params: [
          { name: "sub: str", doc: "Искомая подстрока." },
          { name: "start: int = 0", doc: "Индекс начала поиска (необязательно)." },
          { name: "end: int = len(str)", doc: "Индекс окончания поиска (необязательно)." }
        ],
        returns: "int — индекс первого вхождения или -1.",
        example: "welcome = \"Hello world! Goodbye world!\"\nprint(welcome.find(\"wor\"))  # 6"
      },
      "rfind": {
        sig: "str.rfind(sub: str[, start: int[, end: int]]) -> int",
        kind: "Метод строки (str)",
        desc: "Ищет в строке подстроку sub с конца (справа налево) и возвращает наивысший индекс вхождения. Если подстрока не найдена, возвращает число -1.",
        params: [
          { name: "sub: str", doc: "Искомая подстрока." },
          { name: "start: int = 0", doc: "Индекс начала среза для поиска (необязательно)." },
          { name: "end: int = len(str)", doc: "Индекс окончания среза для поиска (необязательно)." }
        ],
        returns: "int — индекс последнего вхождения подстроки или -1.",
        example: "welcome = \"Hello world! Goodbye world!\"\nindex = welcome.rfind(\"wor\")\nprint(index)  # 21"
      },
      "str.rfind": {
        sig: "str.rfind(sub: str[, start: int[, end: int]]) -> int",
        kind: "Метод строки (str)",
        desc: "Возвращает наивысший индекс вхождения подстроки sub (поиск с конца строки, или -1 если не найдено).",
        params: [
          { name: "sub: str", doc: "Искомая подстрока." },
          { name: "start: int = 0", doc: "Начальный индекс поиска (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс поиска (необязательно)." }
        ],
        returns: "int — индекс последнего вхождения или -1.",
        example: "welcome = \"Hello world! Goodbye world!\"\nprint(welcome.rfind(\"wor\"))  # 21"
      },
      "rindex": {
        sig: "str.rindex(sub: str[, start: int[, end: int]]) -> int",
        kind: "Метод строки (str)",
        desc: "Ищет в строке подстроку sub с конца (справа налево) и возвращает наивысший индекс вхождения. Если подстрока не найдена, генерирует исключение ValueError.",
        params: [
          { name: "sub: str", doc: "Искомая подстрока." },
          { name: "start: int = 0", doc: "Начальный индекс поиска (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс поиска (необязательно)." }
        ],
        returns: "int — индекс последнего вхождения подстроки.",
        example: "welcome = \"Hello world! Goodbye world!\"\nindex = welcome.rindex(\"wor\")\nprint(index)  # 21"
      },
      "str.rindex": {
        sig: "str.rindex(sub: str[, start: int[, end: int]]) -> int",
        kind: "Метод строки (str)",
        desc: "Возвращает наивысший индекс вхождения подстроки sub (или вызывает ValueError, если не найдено).",
        params: [
          { name: "sub: str", doc: "Искомая подстрока." },
          { name: "start: int = 0", doc: "Начальный индекс поиска (необязательно)." },
          { name: "end: int = len(str)", doc: "Конечный индекс поиска (необязательно)." }
        ],
        returns: "int — индекс последнего вхождения подстроки.",
        example: "welcome = \"Hello world! Goodbye world!\"\nprint(welcome.rindex(\"wor\"))  # 21"
      },
      "replace": {
        sig: "str.replace(old: str, new: str[, count: int = -1]) -> str",
        kind: "Метод строки (str)",
        desc: "Заменяет в строке одну подстроку (old) на другую (new). Если передан аргумент count, заменяются только первые count вхождений (по умолчанию заменяются все вхождения).",
        params: [
          { name: "old: str", doc: "Подстрока, которую необходимо заменить." },
          { name: "new: str", doc: "Подстрока, на которую производится замена." },
          { name: "count: int = -1", doc: "Максимальное количество замен (по умолчанию -1 — заменить все)." }
        ],
        returns: "str — новая строка с выполненными заменами.",
        example: "phone = \"+1-234-567-89-10\"\nedited_phone = phone.replace(\"-\", \" \")\nprint(edited_phone)  # +1 234 567 89 10\nprint(phone.replace(\"-\", \"\", 2))  # +1234567-89-10"
      },
      "str.replace": {
        sig: "str.replace(old: str, new: str[, count: int = -1]) -> str",
        kind: "Метод строки (str)",
        desc: "Заменяет в строке подстроку old на new (не более count раз, если указано).",
        params: [
          { name: "old: str", doc: "Заменяемая подстрока." },
          { name: "new: str", doc: "Новая подстрока." },
          { name: "count: int = -1", doc: "Максимальное число замен." }
        ],
        returns: "str — новая строка с заменами.",
        example: "phone = \"+1-234-567-89-10\"\nprint(phone.replace(\"-\", \" \"))"
      },
      "split": {
        sig: "str.split(sep: str = None, maxsplit: int = -1) -> list[str]",
        kind: "Метод строки (str)",
        desc: "Разбивает строку на список подстрок в зависимости от разделителя sep. Если разделитель не указан (None), разбиение выполняется по любым последовательностям пробельных символов. Параметр maxsplit ограничивает число разбиений.",
        params: [
          { name: "sep: str = None", doc: "Строка-разделитель (по умолчанию пробелы)." },
          { name: "maxsplit: int = -1", doc: "Максимальное количество разбиений (по умолчанию -1 — без ограничений)." }
        ],
        returns: "list[str] — список подстрок, полученных при разбиении.",
        example: "text = \"Это был огромный, в два обхвата дуб\"\nsplitted_text = text.split()\nprint(splitted_text)\nprint(text.split(\",\", 1))"
      },
      "str.split": {
        sig: "str.split(sep: str = None, maxsplit: int = -1) -> list[str]",
        kind: "Метод строки (str)",
        desc: "Разбивает строку на список подстрок по разделителю sep (слева направо).",
        params: [
          { name: "sep: str = None", doc: "Строка-разделитель (по умолчанию пробелы)." },
          { name: "maxsplit: int = -1", doc: "Максимальное количество разбиений." }
        ],
        returns: "list[str] — список подстрок.",
        example: "words = \"one,two,three\".split(\",\")"
      },
      "rsplit": {
        sig: "str.rsplit(sep: str = None, maxsplit: int = -1) -> list[str]",
        kind: "Метод строки (str)",
        desc: "Разбивает строку на список подстрок по разделителю sep, начиная с правого конца строки (справа налево). Если задан maxsplit, выполняется не более maxsplit разбиений с конца.",
        params: [
          { name: "sep: str = None", doc: "Строка-разделитель (по умолчанию пробелы)." },
          { name: "maxsplit: int = -1", doc: "Максимальное количество разбиений справа." }
        ],
        returns: "list[str] — список подстрок.",
        example: "text = \"one,two,three,four\"\nprint(text.rsplit(\",\", 2))  # ['one,two', 'three', 'four']"
      },
      "str.rsplit": {
        sig: "str.rsplit(sep: str = None, maxsplit: int = -1) -> list[str]",
        kind: "Метод строки (str)",
        desc: "Разбивает строку на список подстрок по разделителю sep, начиная с конца строки.",
        params: [
          { name: "sep: str = None", doc: "Строка-разделитель (по умолчанию пробелы)." },
          { name: "maxsplit: int = -1", doc: "Максимальное количество разбиений справа." }
        ],
        returns: "list[str] — список подстрок.",
        example: "print(\"a,b,c\".rsplit(\",\", 1))  # ['a,b', 'c']"
      },
      "splitlines": {
        sig: "str.splitlines(keepends: bool = False) -> list[str]",
        kind: "Метод строки (str)",
        desc: "Разделяет многострочный текст на список отдельных строк по символам перевода строки ('\\n', '\\r\\n', '\\r').",
        params: [
          { name: "keepends: bool = False", doc: "Если True, символы конца строки сохраняются в элементах результирующего списка." }
        ],
        returns: "list[str] — список строк текста.",
        example: "text = \"Первая строка\\nВторая строка\\nТретья строка\"\nlines = text.splitlines()\nprint(lines)"
      },
      "str.splitlines": {
        sig: "str.splitlines(keepends: bool = False) -> list[str]",
        kind: "Метод строки (str)",
        desc: "Разделяет строку по границам строк ('\\n', '\\r\\n') и возвращает список строк.",
        params: [
          { name: "keepends: bool = False", doc: "Сохранять ли символы перевода строки в конце каждой подстроки." }
        ],
        returns: "list[str] — список строк текста.",
        example: "lines = \"line1\\nline2\".splitlines()"
      },
      "partition": {
        sig: "str.partition(sep: str) -> tuple[str, str, str]",
        kind: "Метод строки (str)",
        desc: "Ищет первое вхождение разделителя sep в строке и возвращает кортеж из трёх строк: часть строки перед разделителем, сам разделитель sep и часть строки после разделителя. Если sep не найден, возвращает кортеж (str, '', '').",
        params: [
          { name: "sep: str", doc: "Непустая строка-разделитель." }
        ],
        returns: "tuple[str, str, str] — кортеж из трёх элементов (head, sep, tail).",
        example: "text = \"name=Tom=Admin\"\nprint(text.partition(\"=\"))  # ('name', '=', 'Tom=Admin')"
      },
      "str.partition": {
        sig: "str.partition(sep: str) -> tuple[str, str, str]",
        kind: "Метод строки (str)",
        desc: "Разбивает строку по первому вхождению sep на кортеж из трёх элементов (head, sep, tail).",
        params: [
          { name: "sep: str", doc: "Непустая строка-разделитель." }
        ],
        returns: "tuple[str, str, str] — кортеж (до разделителя, разделитель, после разделителя).",
        example: "print(\"a=b\".partition(\"=\"))  # ('a', '=', 'b')"
      },
      "rpartition": {
        sig: "str.rpartition(sep: str) -> tuple[str, str, str]",
        kind: "Метод строки (str)",
        desc: "Ищет последнее вхождение разделителя sep (справа налево) и возвращает кортеж из трёх строк: часть перед разделителем, сам разделитель sep и часть после него. Если sep не найден, возвращает ('', '', str).",
        params: [
          { name: "sep: str", doc: "Непустая строка-разделитель." }
        ],
        returns: "tuple[str, str, str] — кортеж из трёх элементов (head, sep, tail).",
        example: "text = \"name=Tom=Admin\"\nprint(text.rpartition(\"=\"))  # ('name=Tom', '=', 'Admin')"
      },
      "str.rpartition": {
        sig: "str.rpartition(sep: str) -> tuple[str, str, str]",
        kind: "Метод строки (str)",
        desc: "Разбивает строку по последнему вхождению sep на кортеж из трёх элементов (head, sep, tail).",
        params: [
          { name: "sep: str", doc: "Непустая строка-разделитель." }
        ],
        returns: "tuple[str, str, str] — кортеж (до разделителя, разделитель, после разделителя).",
        example: "print(\"a=b=c\".rpartition(\"=\"))  # ('a=b', '=', 'c')"
      },
      "join": {
        sig: "str.join(iterable: Iterable[str]) -> str",
        kind: "Метод строки (str)",
        desc: "Объединяет список или другую последовательность строк в единую строку, вставляя текущую строку-разделитель между элементами.",
        params: [
          { name: "iterable: Iterable[str]", doc: "Список, кортеж или иная последовательность строк для соединения." }
        ],
        returns: "str — объединённая строка.",
        example: "words = [\"Let\", \"me\", \"speak\", \"from\", \"my\", \"heart\", \"in\", \"English\"]\nsentence = \" \".join(words)\nprint(sentence)  # Let me speak from my heart in English"
      },
      "str.join": {
        sig: "str.join(iterable: Iterable[str]) -> str",
        kind: "Метод строки (str)",
        desc: "Объединяет элементы последовательности строк через текущую строку-разделитель.",
        params: [
          { name: "iterable: Iterable[str]", doc: "Последовательность строк." }
        ],
        returns: "str — объединённая строка.",
        example: "sentence = \" \".join([\"Hello\", \"world\"])"
      },
      "format": {
        sig: "str.format(*args, **kwargs) -> str",
        kind: "Метод строки (str)",
        desc: "Форматирует строку, подставляя позиционные и именованные аргументы на место полей замены в фигурных скобках {} (поддерживает индексы {0}, имена {name} и спецификаторы формата {:,.2f}, {:d}, {:e}, {:>10}).",
        params: [
          { name: "*args: any", doc: "Позиционные аргументы для подстановки в поля {}, {0}, {1} и т.д." },
          { name: "**kwargs: any", doc: "Именованные аргументы для подстановки по ключу, например {name}, {age}." }
        ],
        returns: "str — отформатированная строка.",
        example: "text = \"Hello, {first_name}!\".format(first_name=\"Tom\")\ninfo = \"Name: {0}  Age: {1}\".format(\"Bob\", 23)\nprint(f\"{123456789:,d}\")"
      },
      "str.format": {
        sig: "str.format(*args, **kwargs) -> str",
        kind: "Метод строки (str)",
        desc: "Форматирует строку, подставляя позиционные и именованные аргументы на место полей замены {}.",
        params: [
          { name: "*args: any", doc: "Позиционные аргументы для подстановки." },
          { name: "**kwargs: any", doc: "Именованные аргументы для подстановки." }
        ],
        returns: "str — отформатированная строка.",
        example: "info = \"Name: {0}  Age: {1}\".format(\"Bob\", 23)"
      },
      "float": {
        sig: "float(x=0) -> float",
        kind: "Встроенный тип / Функция (TensorLang)",
        desc: "Преобразует число или строку в вещественное число с фиксированной точкой 16.16 (32-битное представление: 16 бит целая часть и 16 бит дробная часть).",
        params: [
          { name: "x: int | str | float = 0", doc: "Число или строка для преобразования в вещественный тип." }
        ],
        returns: "float — вещественное число 16.16 fixed-point.",
        example: "val = float(3)\npi_approx = float(\"3.1415\")"
      },
      "complex": {
        sig: "complex(real=0, imag=0) -> complex",
        kind: "Встроенный тип / Функция (TensorLang)",
        desc: "Создаёт комплексное число из действительной (real) и мнимой (imag) частей или из строкового представления.",
        params: [
          { name: "real: int | float | str = 0", doc: "Действительная часть или строка вида 'a+bj'." },
          { name: "imag: int | float = 0", doc: "Мнимая часть комплексного числа." }
        ],
        returns: "complex — комплексное число.",
        example: "z = complex(3, 4)"
      },
      "id": {
        sig: "id(obj) -> int",
        kind: "Встроенная функция (TensorLang)",
        desc: "Возвращает уникальный 16-битный числовой идентификатор (адрес в оперативной памяти сегмента DS) объекта, массива или строки.",
        params: [
          { name: "obj: any", doc: "Объект, переменная, список или строка." }
        ],
        returns: "int — адрес объекта в памяти.",
        example: "addr = id(my_list)"
      },
      "keyb.ctrl": {
        sig: "keyb.ctrl() -> int",
        kind: "Функция модуля keyb",
        desc: "Проверяет состояние клавиши-модификатора Ctrl через область данных BIOS (BDA 0040:0017).",
        params: [],
        returns: "int — 1, если клавиша Ctrl удерживается нажатой, иначе 0.",
        example: "if keyb.ctrl() == 1:\n    bios.println(\"Ctrl pressed\")"
      },
      "irq.handler": {
        sig: "@irq.handler(vec: int = ...)",
        kind: "Декоратор прерывания (модуль irq)",
        desc: "Объявляет функцию аппаратным или программным обработчиком прерывания (ISR). Компилятор автоматически генерирует пролог сохранения всех регистров (AX..DI, DS, ES), переключение DS на сегмент ядра, вызов функции и выход по инструкции IRET.",
        params: [
          { name: "vec: int (необязательный)", doc: "Номер вектора прерывания (0..255) для автоматической установки или регистрации через irq.install(vec, fn)." }
        ],
        returns: "ISR function — функция-обработчик прерывания.",
        example: "@irq.handler\ndef on_timer():\n    irq.eoi(0)"
      }
};

const COLLECTION_METHODS = [
    { name: 'append', args: '${1:item}', sig: 'list.append(item) -> None', desc: 'Добавляет элемент в конец списка.' },
    { name: 'insert', args: '${1:index}, ${2:item}', sig: 'list.insert(index, item) -> None', desc: 'Вставляет элемент в список по указанному индексу.' },
    { name: 'extend', args: '${1:iterable}', sig: 'list.extend(iterable) -> None', desc: 'Расширяет список элементами другой последовательности.' },
    { name: 'remove', args: '${1:item}', sig: 'remove(item) -> None', desc: 'Удаляет первое вхождение элемента из списка или множества.' },
    { name: 'clear', args: '', sig: 'clear() -> None', desc: 'Удаляет все элементы из списка, словаря или множества.' },
    { name: 'index', args: '${1:sub}', sig: 'seq.index(item[, start[, end]]) / str.index(sub[, start[, end]]) -> int', desc: 'Возвращает индекс первого вхождения элемента или подстроки (или вызывает ValueError).' },
    { name: 'pop', args: '${1:}', sig: 'pop([index_or_key]) -> any', desc: 'Удаляет и возвращает элемент списка по индексу или значение словаря по ключу.' },
    { name: 'count', args: '${1:sub}', sig: 'seq.count(item) / str.count(sub[, start[, end]]) -> int', desc: 'Возвращает количество вхождений элемента в последовательности или непересекающихся вхождений подстроки в строке.' },
    { name: 'sort', args: '${1:}', sig: 'list.sort(key=None, reverse=False) -> None', desc: 'Сортирует элементы списка на месте.' },
    { name: 'reverse', args: '', sig: 'list.reverse() -> None', desc: 'Перестраивает элементы списка в обратном порядке.' },
    { name: 'copy', args: '', sig: 'copy() -> list | dict | set', desc: 'Возвращает поверхностную копию списка, словаря или множества.' },
    { name: 'get', args: '${1:key}', sig: 'dict.get(key, default=None) -> any', desc: 'Возвращает значение словаря по ключу или default, если ключ отсутствует.' },
    { name: 'keys', args: '', sig: 'dict.keys() -> dict_keys', desc: 'Возвращает представление всех ключей словаря.' },
    { name: 'values', args: '', sig: 'dict.values() -> dict_values', desc: 'Возвращает представление всех значений словаря.' },
    { name: 'items', args: '', sig: 'dict.items() -> dict_items', desc: 'Возвращает представление пар (ключ, значение) словаря.' },
    { name: 'update', args: '${1:other}', sig: 'dict.update(other) -> None', desc: 'Обновляет словарь парами ключ-значение из другого словаря.' },
    { name: 'add', args: '${1:elem}', sig: 'set.add(elem) -> None', desc: 'Добавляет элемент во множество.' },
    { name: 'discard', args: '${1:elem}', sig: 'set.discard(elem) -> None', desc: 'Удаляет элемент из множества без ошибки при его отсутствии.' },
    { name: 'union', args: '${1:other}', sig: 'set.union(other) -> set', desc: 'Возвращает объединение множеств (a | b).' },
    { name: 'intersection', args: '${1:other}', sig: 'set.intersection(other) -> set', desc: 'Возвращает пересечение множеств (a & b).' },
    { name: 'intersection_update', args: '${1:other}', sig: 'set.intersection_update(other) -> None', desc: 'Оставляет во множестве только общие элементы с other (a &= b).' },
    { name: 'difference', args: '${1:other}', sig: 'set.difference(other) -> set', desc: 'Возвращает разность множеств (a - b).' },
    { name: 'difference_update', args: '${1:other}', sig: 'set.difference_update(other) -> None', desc: 'Удаляет из множества все элементы, входящие в other (a -= b).' },
    { name: 'symmetric_difference', args: '${1:other}', sig: 'set.symmetric_difference(other) -> set', desc: 'Возвращает симметрическую разность множеств (a ^ b).' },
    { name: 'issubset', args: '${1:other}', sig: 'set.issubset(other) -> bool', desc: 'Проверяет, является ли множество подмножеством other (a <= b).' },
    { name: 'issuperset', args: '${1:other}', sig: 'set.issuperset(other) -> bool', desc: 'Проверяет, является ли множество надмножеством other (a >= b).' },
    { name: 'quantize', args: '${1:Decimal("1.00")}', sig: 'Decimal.quantize(exp, rounding=None) -> Decimal', desc: 'Округляет число Decimal до точности шаблона exp с заданным режимом округления.' },
    { name: 'enter', args: '${1:delay}, ${2:priority}, ${3:action}', sig: 'scheduler.enter(delay, priority, action, argument=(), kwargs={}) -> Event', desc: 'Планирует выполнение функции action через delay единиц времени.' },
    { name: 'enterabs', args: '${1:time}, ${2:priority}, ${3:action}', sig: 'scheduler.enterabs(time, priority, action, argument=(), kwargs={}) -> Event', desc: 'Планирует выполнение функции action в абсолютный момент времени time.' },
    { name: 'cancel', args: '${1:event}', sig: 'scheduler.cancel(event) -> None', desc: 'Отменяет запланированное событие в очереди планировщика.' },
    { name: 'run', args: '', sig: 'scheduler.run(blocking=True) -> None', desc: 'Запускает выполнение всех запланированных событий в очереди.' }
];

const STRING_AND_OBJECT_METHODS = [
    { name: 'isalpha', args: '', sig: 'str.isalpha() -> bool', desc: 'Возвращает True, если строка состоит только из алфавитных символов.' },
    { name: 'islower', args: '', sig: 'str.islower() -> bool', desc: 'Возвращает True, если строка состоит только из символов в нижнем регистре.' },
    { name: 'isupper', args: '', sig: 'str.isupper() -> bool', desc: 'Возвращает True, если все буквенные символы строки находятся в верхнем регистре.' },
    { name: 'isdigit', args: '', sig: 'str.isdigit() -> bool', desc: 'Возвращает True, если все символы строки — цифры.' },
    { name: 'isnumeric', args: '', sig: 'str.isnumeric() -> bool', desc: 'Возвращает True, если строка представляет собой число (включая числовые символы Unicode).' },
    { name: 'isalnum', args: '', sig: 'str.isalnum() -> bool', desc: 'Возвращает True, если все символы строки являются буквами или цифрами.' },
    { name: 'isspace', args: '', sig: 'str.isspace() -> bool', desc: 'Возвращает True, если строка содержит только пробельные символы.' },
    { name: 'startswith', args: '$1', sig: 'str.startswith(prefix[, start[, end]]) -> bool', desc: 'Возвращает True, если строка начинается с подстроки prefix.', params: [{ name: 'prefix: str | tuple[str, ...]', doc: 'Проверяемый префикс.' }, { name: 'start: int = 0', doc: 'Начальный индекс среза.' }, { name: 'end: int = len(str)', doc: 'Конечный индекс среза.' }] },
    { name: 'endswith', args: '$1', sig: 'str.endswith(suffix[, start[, end]]) -> bool', desc: 'Возвращает True, если строка оканчивается на подстроку suffix.', params: [{ name: 'suffix: str | tuple[str, ...]', doc: 'Проверяемый суффикс.' }, { name: 'start: int = 0', doc: 'Начальный индекс среза.' }, { name: 'end: int = len(str)', doc: 'Конечный индекс среза.' }] },
    { name: 'lower', args: '', sig: 'str.lower() -> str', desc: 'Переводит все символы строки в нижний регистр.' },
    { name: 'upper', args: '', sig: 'str.upper() -> str', desc: 'Переводит все символы строки в верхний регистр.' },
    { name: 'title', args: '', sig: 'str.title() -> str', desc: 'Начальные символы всех слов в строке переводятся в верхний регистр, а остальные — в нижний.' },
    { name: 'capitalize', args: '', sig: 'str.capitalize() -> str', desc: 'Переводит в верхний регистр первую букву только самого первого слова строки.' },
    { name: 'swapcase', args: '', sig: 'str.swapcase() -> str', desc: 'Меняет регистр всех буквенных символов строки на противоположный.' },
    { name: 'lstrip', args: '$1', sig: 'str.lstrip([chars]) -> str', desc: 'Удаляет начальные пробелы (или указанные в chars символы) из строки.', params: [{ name: 'chars: str = None', doc: 'Набор удаляемых символов слева.' }] },
    { name: 'rstrip', args: '$1', sig: 'str.rstrip([chars]) -> str', desc: 'Удаляет конечные пробелы (или указанные в chars символы) из строки.', params: [{ name: 'chars: str = None', doc: 'Набор удаляемых символов справа.' }] },
    { name: 'strip', args: '$1', sig: 'str.strip([chars]) -> str', desc: 'Удаляет начальные и конечные пробелы (или указанные в chars символы) из строки.', params: [{ name: 'chars: str = None', doc: 'Набор удаляемых символов с обеих сторон.' }] },
    { name: 'ljust', args: '$1', sig: 'str.ljust(width[, fillchar=" "]) -> str', desc: 'Делает длину строки равной width, дополняя строку справа символами fillchar (по умолчанию пробелами).', params: [{ name: 'width: int', doc: 'Требуемая минимальная ширина строки.' }, { name: 'fillchar: str = " "', doc: 'Символ заполнения.' }] },
    { name: 'rjust', args: '$1', sig: 'str.rjust(width[, fillchar=" "]) -> str', desc: 'Делает длину строки равной width, дополняя строку слева символами fillchar (по умолчанию пробелами).', params: [{ name: 'width: int', doc: 'Требуемая минимальная ширина строки.' }, { name: 'fillchar: str = " "', doc: 'Символ заполнения.' }] },
    { name: 'center', args: '$1', sig: 'str.center(width[, fillchar=" "]) -> str', desc: 'Выравнивает строку по центру до ширины width, дополняя её слева и справа символами fillchar.', params: [{ name: 'width: int', doc: 'Итоговая ширина строки.' }, { name: 'fillchar: str = " "', doc: 'Символ заполнения.' }] },
    { name: 'zfill', args: '$1', sig: 'str.zfill(width) -> str', desc: 'Дополняет числовую строку нулями слева до длины width (сохраняя ведущий знак + или -).', params: [{ name: 'width: int', doc: 'Итоговая минимальная длина строки.' }] },
    { name: 'find', args: '$1', sig: 'str.find(sub[, start[, end]]) -> int', desc: 'Возвращает индекс первого вхождения подстроки sub (или -1, если подстрока не найдена).', params: [{ name: 'sub: str', doc: 'Искомая подстрока.' }, { name: 'start: int = 0', doc: 'Начальный индекс поиска.' }, { name: 'end: int = len(str)', doc: 'Конечный индекс поиска.' }] },
    { name: 'rfind', args: '$1', sig: 'str.rfind(sub[, start[, end]]) -> int', desc: 'Возвращает наивысший индекс вхождения подстроки sub (поиск справа налево, или -1).', params: [{ name: 'sub: str', doc: 'Искомая подстрока.' }, { name: 'start: int = 0', doc: 'Начальный индекс поиска.' }, { name: 'end: int = len(str)', doc: 'Конечный индекс поиска.' }] },
    { name: 'index', args: '$1', sig: 'seq.index(item[, start[, end]]) / str.index(sub[, start[, end]]) -> int', desc: 'Возвращает индекс первого вхождения подстроки sub (или вызывает ValueError, если не найдена).', params: [{ name: 'sub: str', doc: 'Искомая подстрока или элемент.' }, { name: 'start: int = 0', doc: 'Начальный индекс поиска.' }, { name: 'end: int = len(str)', doc: 'Конечный индекс поиска.' }] },
    { name: 'rindex', args: '$1', sig: 'str.rindex(sub[, start[, end]]) -> int', desc: 'Возвращает наивысший индекс вхождения подстроки sub (или вызывает ValueError, если не найдена).', params: [{ name: 'sub: str', doc: 'Искомая подстрока.' }, { name: 'start: int = 0', doc: 'Начальный индекс поиска.' }, { name: 'end: int = len(str)', doc: 'Конечный индекс поиска.' }] },
    { name: 'count', args: '$1', sig: 'seq.count(item) / str.count(sub[, start[, end]]) -> int', desc: 'Возвращает количество непересекающихся вхождений подстроки sub в строку (или элемента в последовательность).', params: [{ name: 'sub: str', doc: 'Искомая подстрока или элемент.' }, { name: 'start: int = 0', doc: 'Начальный индекс среза.' }, { name: 'end: int = len(str)', doc: 'Конечный индекс среза.' }] },
    { name: 'replace', args: '$1', sig: 'str.replace(old, new[, count=-1]) -> str', desc: 'Заменяет в строке одну подстроку (old) на другую (new).', params: [{ name: 'old: str', doc: 'Заменяемая подстрока.' }, { name: 'new: str', doc: 'Новая подстрока.' }, { name: 'count: int = -1', doc: 'Максимальное число замен.' }] },
    { name: 'split', args: '$1', sig: 'str.split(sep=None, maxsplit=-1) -> list[str]', desc: 'Разбивает строку на список подстрок в зависимости от разделителя sep.', params: [{ name: 'sep: str = None', doc: 'Разделитель (по умолчанию пробел).' }, { name: 'maxsplit: int = -1', doc: 'Максимальное количество разбиений.' }] },
    { name: 'rsplit', args: '$1', sig: 'str.rsplit(sep=None, maxsplit=-1) -> list[str]', desc: 'Разбивает строку на список подстрок по разделителю sep, начиная с правого конца строки.', params: [{ name: 'sep: str = None', doc: 'Разделитель (по умолчанию пробел).' }, { name: 'maxsplit: int = -1', doc: 'Максимальное количество разбиений справа.' }] },
    { name: 'splitlines', args: '$1', sig: 'str.splitlines(keepends=False) -> list[str]', desc: 'Разделяет многострочный текст по границам строк и возвращает список строк.', params: [{ name: 'keepends: bool = False', doc: 'Сохранять ли символы перевода строки.' }] },
    { name: 'partition', args: '$1', sig: 'str.partition(sep) -> tuple[str, str, str]', desc: 'Ищет первое вхождение разделителя sep и возвращает кортеж из трёх элементов (head, sep, tail).', params: [{ name: 'sep: str', doc: 'Непустая строка-разделитель.' }] },
    { name: 'rpartition', args: '$1', sig: 'str.rpartition(sep) -> tuple[str, str, str]', desc: 'Ищет последнее вхождение разделителя sep и возвращает кортеж из трёх элементов (head, sep, tail).', params: [{ name: 'sep: str', doc: 'Непустая строка-разделитель.' }] },
    { name: 'join', args: '$1', sig: 'str.join(iterable) -> str', desc: 'Объединяет список или другую последовательность строк, вставляя текущую строку между ними в качестве разделителя.', params: [{ name: 'iterable: Iterable[str]', doc: 'Последовательность строк для объединения.' }] },
    { name: 'format', args: '$1', sig: 'str.format(*args, **kwargs) -> str', desc: 'Форматирует строку, подставляя позиционные и именованные аргументы на место полей замены {}.', params: [{ name: '*args: any', doc: 'Позиционные аргументы.' }, { name: '**kwargs: any', doc: 'Именованные аргументы.' }] }
];

const MODULES = {
    "os": "Модуль файловой системы LamaOS: чтение и запись файлов FAT12, запуск программ и аргументы.",
    "net": "Сетевой стек: отправка/приём кадров Ethernet, ICMP Ping, DNS-резолвер и драйвер NE2000 ISA.",
    "vga": "Графический драйвер: видеорежимы 0x03/0x13, двойная буферизация и отрисовка примитивов.",
    "color": "Модуль управления палитрой и цветом VGA текста (BLACK, BLUE, GREEN, CYAN, RED, WHITE и др.).",
    "mouse": "Драйвер аппаратной PS/2 мыши: опрос кнопок, колеса и экранных координат (x, y).",
    "keyb": "Драйвер клавиатуры и коды клавиш (ENTER, ESC, SPACE, стрелки, F1-F10).",
    "cpu": "Низкоуровневые инструкции x86: порты ввода-вывода (inb/outb/inw/outw/out32/in32_lo/in32_hi), регистры (cs/ds/es/ss/sp/bp/flags/cr0), битовая арифметика, задачи и прерывания.",
    "mem": "Низкоуровневый доступ к физической памяти 16-бит (seg:off): read8/16, write8/16, xchg8/16, copy, fill, fill16, compare, find8, read_str, write_str, addr.",
    "irq": "Модуль аппаратных и программных прерываний x86: int86, int86x, регистры ax..es/flags/cf/zf, таблица векторов IVT, @irq.handler и eoi.",
    "bios": "Пакет сервисов BIOS (INT 10h, 11h, 12h, 13h, 15h, 16h, 1Ah): объединяет подмодули video, kbd, disk, system.",
    "video": "Модуль видеосервисов BIOS (INT 10h): set_mode, putc, prints, println, set_cursor, clear_screen, put_pixel, get_pixel.",
    "kbd": "Модуль клавиатурных сервисов BIOS (INT 16h): wait_key, get_ascii, get_scancode, key_ready, poll_ascii, flush_buffer.",
    "disk": "Модуль дисковых сервисов BIOS (INT 13h): reset_disk, disk_status, read_chs, write_chs, read_lba144, write_lba144.",
    "system": "Модуль системных сервисов BIOS: base_memory_kb, equipment_list, sleep_us, sleep_ms, get_rtc_ticks, apm_shutdown, warm_reboot, cold_reboot.",
    "serial": "Драйвер последовательного порта UART 16550 (COM1, 0x3F8): init, read_byte, write_byte, write_str, log_line, write_hex8, write_hex16.",
    "cmos": "Драйвер CMOS и часов реального времени RTC (порты 0x70/0x71): seconds, minutes, hours, day, month, year, base_mem_kb, ext_mem_kb.",
    "speaker": "Драйвер системного динамика PC Speaker через таймер PIT Канал 2 (порты 0x42/0x43/0x61): tone_on, tone_off, is_enabled, beep.",
    "pci": "Драйвер шины PCI Configuration Mechanism #1 (порты 0xCF8/0xCFC): vendor_id, device_id, class_id, bar0_lo/hi, device_exists.",
    "pic": "Драйвер программируемого контроллера прерываний 8259A PIC (порты 0x20/0x21, 0xA0/0xA1): remap, mask_irq, unmask_irq, eoi.",
    "pit": "Драйвер программируемого интервального таймера 8253/8254 PIT (порты 0x40/0x43): set_divisor, set_frequency, read_counter, reset_default.",
    "sync": "Примитивы синхронизации и критических секций: enter_critical, exit_critical, spin_init, spin_lock, spin_trylock, spin_unlock, atomic_inc16/dec16.",
    "alloc": "Процедурный аллокатор памяти в куче/арене (Bump Allocator): bump_init, bump_alloc, bump_reset, bump_used, bump_free_bytes.",
    "vram": "Драйвер прямого доступа к видеопамяти Text Mode (0xB800) и VGA Mode 13h (0xA000): text_clear, text_putc, text_puts, text_box, gfx_clear, gfx_putpixel, gfx_rect, gfx_vsync.",
    "time": "Системное время через RTC и тики таймера BIOS.",
    "random": "Генератор случайных чисел (random, randint, randrange, shuffle, choice).",
    "math": "Математические функции и константы (sin, cos, tan, sqrt, pow, ceil, floor, radians, degrees, log, pi, e).",
    "re": "Модуль поиска по регулярным выражениям.",
    "abc": "Модуль абстрактных базовых классов (ABC, abstractmethod).",
    "decimal": "Модуль точных десятичных вычислений с фиксированной точностью (Decimal, ROUND_HALF_UP, ROUND_HALF_EVEN и др.).",
    "dataclasses": "Модуль для создания data-классов с помощью декоратора @dataclass.",
    "locale": "Модуль настройки региональной локали и форматирования чисел и валют (setlocale, currency, format_string, LC_ALL).",
    "secrets": "Модуль генерации криптографически безопасных случайных чисел и токенов.",
    "string": "Модуль строковых констант и утилит ASCII (ascii_letters, ascii_lowercase, ascii_uppercase, digits, punctuation).",
    "timeit": "Модуль измерения времени выполнения фрагментов кода.",
    "sched": "Модуль планировщика задач и событий.",
    "py_compile": "Модуль компиляции исходных файлов Python (.py) в байткод (.pyc)."
};

const BUILTIN_MODULES = new Set([
    'os', 'net', 'vga', 'color', 'mouse', 'keyb', 'cpu', 'mem', 'irq',
    'bios', 'video', 'kbd', 'disk', 'system', 'serial', 'cmos', 'speaker',
    'pci', 'pic', 'pit', 'sync', 'alloc', 'vram',
    'time', 'random', 'math', 're', 'abc',
    'decimal', 'dataclasses', 'locale', 'secrets', 'timeit', 'sched', 'string', 'py_compile',
    'sys', 'typing', 'functools', 'itertools', 'collections', 'json', 'csv', 'datetime',
    'calendar', 'copy', 'pathlib', 'shutil', 'glob', 'io', 'pickle', 'sqlite3', 'hashlib',
    'hmac', 'uuid', 'enum', 'operator', 'statistics', 'fractions', 'cmath', 'bisect',
    'heapq', 'array', 'queue', 'threading', 'multiprocessing', 'asyncio', 'socket', 'urllib',
    'http', 'logging', 'unittest', 'argparse', 'configparser', 'platform', 'subprocess',
    'signal', 'errno', 'ctypes', 'struct', 'codecs', 'unicodedata', 'textwrap', 'difflib',
    'pprint', 'types', 'inspect', 'traceback', 'warnings', 'contextlib', 'atexit', 'gc',
    '__future__', 'builtins', 'library'
]);

const TNSX_TAGS = {
    "Window": "Главный контейнер окна TNSX с заголовком и стилями (title, x, y, width, height, padding, gap).",
    "Text": "Текстовая надпись (text, color, x, y, align, shadow).",
    "Button": "Интерактивная 3D-кнопка (text, width, height, pressed, onClick, onPress).",
    "Input": "Поле текстового ввода (value, placeholder, focus, width, height, onChange).",
    "Table": "Табличный компонент данных (cols, rows, header, width, height).",
    "ProgressBar": "Индикатор прогресса (value, color, bg, width, height).",
    "Checkbox": "Флажок-переключатель (label, checked, onChange).",
    "Slider": "Ползунок диапазона значений 0..100 (value, width, onChange).",
    "Link": "Импорт внешнего файла стилей TCSS (src=\"style.tcss\").",
    "Render": "Точка рендеринга GUI приложения: отрисовывает дерево компонентов (component, bd, bg).",
    "Taskbar": "Панель задач операционной системы с кнопкой меню и часами.",
    "VStack": "Вертикальный контейнер с авто-раскладкой.",
    "HStack": "Горизонтальный контейнер с авто-раскладкой.",
    "Screen": "Базовый экран/рабочий стол (bg, width, height).",
    "StatusBox": "Статусная плашка для отображения состояния.",
    "ClockBox": "Блок часов реального времени.",
    "RepaintClock": "Таймер перерисовки часов.",
    "MenuItem": "Пункт контекстного или главного меню.",
    "Icon": "Иконка на рабочем столе с подписью.",
    "Card": "Карточка-панель для группировки содержимого.",
    "StyleSheet": "Встроенный блок стилей.",
    "Style": "Правило стиля TCSS.",
    "TCSS": "Корневой контейнер стилей.",
    "App": "Корневой компонент приложения TNSX.",
    "Component": "Пользовательский компонент интерфейса."
};

const KEYWORDS = new Set([
    'if', 'elif', 'else', 'while', 'for', 'in', 'return', 'yield', 'pass', 'break', 'continue',
    'import', 'from', 'as', 'def', 'class', 'lambda', 'global', 'nonlocal', 'del', 'assert', 'with', 'raise', 'and', 'or', 'not', 'is', 'try', 'except', 'finally',
    'True', 'False', 'None', 'self'
]);

const BUILTIN_TYPES_SET = new Set([
    'int', 'str', 'float', 'bool', 'list', 'dict', 'set', 'frozenset', 'tuple',
    'object', 'type', 'super', 'ABC', 'Decimal', 'Any', 'any', 'BaseException', 'Exception',
    'ArithmeticError', 'ZeroDivisionError', 'OverflowError', 'FloatingPointError',
    'LookupError', 'IndexError', 'KeyError', 'ValueError', 'TypeError',
    'NameError', 'AttributeError', 'RuntimeError', 'OSError', 'FileNotFoundError'
]);

const STATIC_BUILTIN_SET = new Set([
    'print', 'len', 'range', 'int', 'round', 'str', 'chr', 'ord', 'input', 'input_num',
    'getch', 'check_key', 'pop_char', 'cpu_idle', 'ctrl_pressed', 'button_frame', 'fill_rect',
    'ustr', 'rect', 'circle', 'grid', 'update_mouse', 'yield',
    'syscall', 'inb', 'outb', 'inw', 'outw', 'peek', 'poke', 'malloc', 'free', 'realloc', 'memcpy', 'memset',
    'type', 'bool', 'float', 'list', 'dict', 'set', 'frozenset', 'tuple',
    'filter', 'map', 'zip', 'enumerate', 'min', 'max', 'sum', 'sorted', 'reversed', 'any', 'all', 'abs',
    'object', 'self', 'isinstance', 'super', 'property', 'staticmethod', 'abstractmethod', 'ABC',
    '__name__', '__main__', 'dataclass', 'Decimal', 'Any',
    'ROUND_HALF_UP', 'ROUND_HALF_EVEN', 'ROUND_HALF_DOWN', 'ROUND_CEILING', 'ROUND_FLOOR', 'ROUND_DOWN', 'ROUND_UP', 'ROUND_05UP',
    'LC_ALL', 'LC_NUMERIC', 'LC_MONETARY',
    'BaseException', 'Exception', 'ArithmeticError', 'ZeroDivisionError', 'OverflowError', 'FloatingPointError',
    'LookupError', 'IndexError', 'KeyError', 'ValueError', 'TypeError', 'NameError', 'AttributeError', 'RuntimeError', 'OSError', 'FileNotFoundError'
]);

const BUILTIN_SYMBOLS = STATIC_BUILTIN_SET;
const BUILTINS = STATIC_BUILTIN_SET;
const BUILTIN_FUNCTIONS = STATIC_BUILTIN_SET;

const CONSTANTS_SET = new Set([
    'True', 'False', 'None', '__name__', '__main__',
    'ROUND_HALF_UP', 'ROUND_HALF_EVEN', 'ROUND_HALF_DOWN', 'ROUND_CEILING', 'ROUND_FLOOR', 'ROUND_DOWN', 'ROUND_UP', 'ROUND_05UP',
    'LC_ALL', 'LC_NUMERIC', 'LC_MONETARY',
    'BLACK', 'BLUE', 'GREEN', 'CYAN', 'RED', 'MAGENTA', 'BROWN', 'LIGHT_GRAY',
    'DARK_GRAY', 'LIGHT_BLUE', 'LIGHT_GREEN', 'LIGHT_CYAN', 'LIGHT_RED', 'LIGHT_MAGENTA', 'YELLOW', 'WHITE', 'RESET',
    'ENTER', 'ESC', 'SPACE', 'BACKSPACE', 'TAB', 'CTRL_BACKSPACE',
    'UP', 'DOWN', 'LEFT', 'RIGHT', 'CTRL_LEFT', 'CTRL_RIGHT',
    'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'F7', 'F8', 'F9', 'F10',
    'HOME', 'END', 'PAGE_UP', 'PAGE_DOWN', 'DELETE', 'DEL', 'INSERT',
    'CTRL_S', 'CTRL_R', 'CTRL_Q', 'W', 'A', 'S', 'D', 'Q', 'E', 'C'
]);

// ====================================================================
// ДИНАМИЧЕСКИЙ ДВИЖОК: ИНДЕКСАЦИЯ ИСХОДНОГО КОДА TENSORLANG
// ====================================================================
let DYNAMIC_DOCS = new Map();
let DYNAMIC_BUILTINS = new Set(['type']);
let DYNAMIC_MODULES = new Map();
let DYNAMIC_MODULE_FUNCTIONS = new Map();
let DYNAMIC_CONSTANTS = new Set();
let DYNAMIC_LIBRARY_FUNCTIONS = new Map();

function parseDocCommentOrDocstring(comments, docstring, fnName, fnArgs) {
    let rawText = "";
    if (docstring) {
        rawText = docstring.replace(/^("""|''')/, '').replace(/("""|''')$/, '').trim();
    }
    if (!rawText && comments) {
        rawText = comments.split(/\r?\n/)
            .map(line => line.replace(/^[ \t]*#[ \t]?/, '').trim())
            .filter(line => !line.startsWith('====='))
            .join('\n')
            .trim();
    }

    let sig = "";
    let desc = "";
    let params = [];
    let returns = "";
    let example = "";

    if (rawText) {
        const lines = rawText.split(/\r?\n/);
        let section = "desc";
        let descLines = [];
        let exampleLines = [];

        for (let i = 0; i < lines.length; i++) {
            const line = lines[i].trim();
            if (!line) continue;

            if (i === 0) {
                const sigDescM = line.match(/^(?:def\s+)?([a-zA-Z_][\w.]*\s*\([^)]*\)(?:\s*->\s*[a-zA-Z_][\w.\[\], |]*?)?)\s*(?:—|--|:\s+|\s+-\s+)(.+)$/);
                if (sigDescM) {
                    sig = sigDescM[1].trim();
                    descLines.push(sigDescM[2].trim());
                    continue;
                }
                const pureSigM = line.match(/^(?:def\s+)?([a-zA-Z_][\w.]*\s*\([^)]*\)(?:\s*->\s*[a-zA-Z_][\w.\[\], |]*?)?)$/);
                if (pureSigM) {
                    sig = pureSigM[1].trim();
                    continue;
                }
            }

            const lower = line.toLowerCase();

            if (lower.startsWith('@param')) {
                const rest = line.replace(/^@params?\s+/i, '').trim();
                const pm = rest.match(/^([a-zA-Z_]\w*(?:\s*:\s*[^:]+)?)\s*(?::|[-—])\s*(.+)$/);
                if (pm) {
                    params.push({ name: pm[1].trim(), doc: pm[2].trim() });
                } else {
                    const parts = rest.split(/\s+/);
                    if (parts.length >= 2) {
                        params.push({ name: parts[0].trim(), doc: parts.slice(1).join(' ').trim() });
                    }
                }
                continue;
            }
            if (lower.startsWith('@return') || lower.startsWith('@returns')) {
                returns = line.replace(/^@returns?\s*:?\s*/i, '').trim();
                continue;
            }
            if (lower.startsWith('@example')) {
                section = "example";
                const afterTag = line.replace(/^@examples?\s*:?\s*/i, '').trim();
                if (afterTag) exampleLines.push(afterTag);
                continue;
            }

            if (lower.startsWith('параметры:') || lower.startsWith('parameters:') || lower.startsWith('args:')) {
                section = "params";
                continue;
            }
            if (lower.startsWith('возвращает:') || lower.startsWith('returns:')) {
                section = "returns";
                returns = line.substring(line.indexOf(':') + 1).trim();
                continue;
            }
            if (lower.startsWith('пример:') || lower.startsWith('примеры:') || lower.startsWith('example:') || lower.startsWith('examples:')) {
                section = "example";
                continue;
            }
            if (lower.startsWith('описание:') || lower.startsWith('description:')) {
                section = "desc";
                const afterColon = line.substring(line.indexOf(':') + 1).trim();
                if (afterColon) descLines.push(afterColon);
                continue;
            }

            if (section === "params") {
                const pMatch = line.match(/^[-*]?\s*([a-zA-Z_]\w*(?:\s*:\s*[^:]+)?)\s*:\s*(.+)$/);
                if (pMatch) {
                    params.push({ name: pMatch[1].trim(), doc: pMatch[2].trim() });
                } else {
                    const simpleMatch = line.match(/^[-*]?\s*([a-zA-Z_]\w*)\s*[-—]\s*(.+)$/);
                    if (simpleMatch) {
                        params.push({ name: simpleMatch[1].trim(), doc: simpleMatch[2].trim() });
                    }
                }
            } else if (section === "example") {
                exampleLines.push(line);
            } else if (section === "returns") {
                if (!returns) returns = line;
                else returns += " " + line;
            } else {
                descLines.push(line);
            }
        }

        desc = descLines.join('\n').trim();
        example = exampleLines.join('\n').trim();
    }

    return { sig, desc, params, returns, example };
}

function parsePythonModuleSource(content, fileName, store) {
    const blockRegex = /((?:[ \t]*#[^\r\n]*\r?\n)*)((?:[ \t]*@registry\.register\([^)]*\)\s*(?:#[^\r\n]*)?\r?\n)+)[ \t]*def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\):(?:\s*\r?\n[ \t]*("""[\s\S]*?"""|'''[\s\S]*?'''))?/g;
    const regCallRegex = /@registry\.register\(\s*(None|'[^']*'|"[^"]*")\s*,\s*('[^']*'|"[^"]*")\s*,\s*('[^']*'|"[^"]*")/g;

    let m;
    while ((m = blockRegex.exec(content)) !== null) {
        const preComments = m[1] || "";
        const decorators = m[2] || "";
        const fnName = m[3];
        const fnArgs = m[4] || "";
        const docstring = m[5] || "";

        const parsedDoc = parseDocCommentOrDocstring(preComments, docstring, fnName, fnArgs);

        let decM;
        while ((decM = regCallRegex.exec(decorators)) !== null) {
            const modRaw = decM[1];
            const nameRaw = decM[2];
            const retRaw = decM[3];

            const mod = modRaw === 'None' ? null : modRaw.slice(1, -1);
            const name = nameRaw.slice(1, -1);
            if (mod === 'random' && name === 'random_float') continue;
            const rawRetType = retRaw.slice(1, -1);
            const retTypeMap = { 'none': 'None', 'number': 'int', 'str_ptr': 'str', 'bool': 'bool', 'float': 'float', 'array': 'list' };
            const retType = retTypeMap[rawRetType] || rawRetType;
            const fullName = mod ? `${mod}.${name}` : name;

            const cleanArgs = fnArgs.split(',')
                .map(a => a.trim())
                .filter(a => a && a !== 'ctx' && a !== 'args' && a !== 'is_stmt' && a !== 'is_statement');

            let sig = "";
            if (parsedDoc.sig && parsedDoc.sig.includes('(')) {
                sig = `${fullName}${parsedDoc.sig.substring(parsedDoc.sig.indexOf('('))}`;
            } else {
                sig = parsedDoc.sig || (mod ? `${mod}.${name}(${cleanArgs.join(', ')}) -> ${retType}` : `${name}(${cleanArgs.join(', ')}) -> ${retType}`);
            }
            const kind = mod ? `Функция модуля ${mod}` : `Встроенная функция (TensorLang)`;
            const desc = parsedDoc.desc || `Функция ${name}${mod ? ` модуля ${mod}` : ' (встроенная)'} в ядре TensorLang.`;

            const docEntry = {
                sig: sig,
                kind: kind,
                desc: desc,
                params: parsedDoc.params,
                returns: parsedDoc.returns || retType,
                example: parsedDoc.example
            };

            store.newDocs.set(fullName, docEntry);
            if (!mod) {
                store.newBuiltins.add(name);
                store.newDocs.set(name, docEntry);
            } else {
                if (!store.newModuleFuncs.has(mod)) {
                    store.newModuleFuncs.set(mod, new Map());
                }
                store.newModuleFuncs.get(mod).set(name, docEntry);
                store.newModules.set(mod, `Модуль ${mod} ядра TensorLang`);
            }
        }
    }

    // Parse declarative BuiltinSpec(module, name, return_type, ...) in builtin_specs.py
    const specRegex = /BuiltinSpec\(\s*(None|'[^']*'|"[^"]*")\s*,\s*('[^']*'|"[^"]*")\s*,\s*('[^']*'|"[^"]*")/g;
    let specM;
    while ((specM = specRegex.exec(content)) !== null) {
        const modRaw = specM[1];
        const nameRaw = specM[2];
        const retRaw = specM[3];
        const mod = modRaw === 'None' ? null : modRaw.slice(1, -1);
        const name = nameRaw.slice(1, -1);
        if (name.startsWith('__')) continue;
        const rawRetType = retRaw.slice(1, -1);
        const retTypeMap = { 'none': 'None', 'number': 'int', 'str_ptr': 'str', 'bool': 'bool', 'float': 'float', 'array': 'list' };
        const retType = retTypeMap[rawRetType] || rawRetType;
        const fullName = mod ? `${mod}.${name}` : name;
        if (!store.newDocs.has(fullName)) {
            const statFallback = STATIC_DOCS[fullName] || (!mod ? STATIC_DOCS[name] : null);
            const docEntry = statFallback ? Object.assign({}, statFallback) : {
                sig: `${fullName}(...) -> ${retType}`,
                kind: mod ? `Функция модуля ${mod}` : `Встроенная функция (TensorLang)`,
                desc: `Встроенная функция \`${fullName}\` компилятора TensorLang.`,
                params: [],
                returns: retType,
                example: ""
            };
            store.newDocs.set(fullName, docEntry);
            if (!mod) {
                store.newBuiltins.add(name);
                if (!store.newDocs.has(name)) store.newDocs.set(name, docEntry);
            } else {
                if (!store.newModuleFuncs.has(mod)) {
                    store.newModuleFuncs.set(mod, new Map());
                }
                if (!store.newModuleFuncs.get(mod).has(name)) {
                    store.newModuleFuncs.get(mod).set(name, docEntry);
                }
                if (!store.newModules.has(mod)) {
                    store.newModules.set(mod, `Модуль ${mod} ядра TensorLang`);
                }
            }
        } else if (mod) {
            if (!store.newModuleFuncs.has(mod)) {
                store.newModuleFuncs.set(mod, new Map());
            }
            if (!store.newModuleFuncs.get(mod).has(name)) {
                store.newModuleFuncs.get(mod).set(name, store.newDocs.get(fullName));
            }
        } else {
            store.newBuiltins.add(name);
        }
    }
}

function parseTnsSource(content, fileName, store) {
    const tnsFuncRegex = /((?:[ \t]*#[^\r\n]*\r?\n)*)[ \t]*def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\):(?:\s*\r?\n[ \t]*("""[\s\S]*?"""|'''[\s\S]*?'''))?/g;
    let m;
    while ((m = tnsFuncRegex.exec(content)) !== null) {
        const preComments = m[1] || "";
        const fnName = m[2];
        const fnArgs = m[3] || "";
        const docstring = m[4] || "";

        const parsedDoc = parseDocCommentOrDocstring(preComments, docstring, fnName, fnArgs);
        const sig = parsedDoc.sig || `${fnName}(${fnArgs.trim()}) -> None`;
        const kind = `Функция библиотеки (${fileName})`;
        const desc = parsedDoc.desc || `Функция ${fnName} из файла ${fileName}.`;

        const docEntry = {
            sig: sig,
            kind: kind,
            desc: desc,
            params: parsedDoc.params,
            returns: parsedDoc.returns,
            example: parsedDoc.example
        };

        const isCoreBuiltin = (store.newBuiltins && store.newBuiltins.has(fnName)) || STATIC_BUILTIN_SET.has(fnName);
        if (fileName === "library.tns") {
            if (!isCoreBuiltin || !store.newDocs.has(fnName)) {
                store.newDocs.set(fnName, docEntry);
            }
            store.newLibFuncs.set(fnName, docEntry);
        } else if (!isCoreBuiltin && !store.newDocs.has(fnName) && parsedDoc.desc) {
            store.newDocs.set(fnName, docEntry);
        }
    }
}

function findTensorLangRoots() {
    const roots = new Set();
    if (vscode.workspace.workspaceFolders) {
        for (const folder of vscode.workspace.workspaceFolders) {
            const fsPath = folder.uri.fsPath;
            if (fs.existsSync(path.join(fsPath, 'tensorlang')) || fs.existsSync(path.join(fsPath, 'lama_os'))) {
                roots.add(fsPath);
            }
        }
    }
    if (vscode.window.activeTextEditor) {
        let dir = path.dirname(vscode.window.activeTextEditor.document.uri.fsPath);
        for (let i = 0; i < 5; i++) {
            if (fs.existsSync(path.join(dir, 'tensorlang')) || fs.existsSync(path.join(dir, 'lama_os'))) {
                roots.add(dir);
                break;
            }
            const parent = path.dirname(dir);
            if (parent === dir) break;
            dir = parent;
        }
    }
    const defaultProj = 'c:\\Projects\\TensorLang';
    if (fs.existsSync(defaultProj)) {
        roots.add(defaultProj);
    }
    return Array.from(roots);
}

function scanDirectoryForTns(dirPath, store, depth) {
    if (depth <= 0) return;
    try {
        const entries = fs.readdirSync(dirPath, { withFileTypes: true });
        for (const entry of entries) {
            const fullPath = path.join(dirPath, entry.name);
            if (entry.isDirectory()) {
                if (entry.name !== '.git' && entry.name !== 'node_modules' && entry.name !== 'build') {
                    scanDirectoryForTns(fullPath, store, depth - 1);
                }
            } else if (entry.isFile() && entry.name.endsWith('.tns')) {
                try {
                    const content = fs.readFileSync(fullPath, 'utf8');
                    parseTnsSource(content, entry.name, store);
                } catch (e) {}
            }
        }
    } catch (e) {}
}

function scanDirectoryForPyModules(dirPath, store) {
    try {
        const entries = fs.readdirSync(dirPath, { withFileTypes: true });
        for (const entry of entries) {
            const fullPath = path.join(dirPath, entry.name);
            if (entry.isDirectory()) {
                if (entry.name !== '__pycache__' && entry.name !== '.git') {
                    scanDirectoryForPyModules(fullPath, store);
                }
            } else if (entry.isFile() && entry.name.endsWith('.py')) {
                try {
                    const content = fs.readFileSync(fullPath, 'utf8');
                    parsePythonModuleSource(content, entry.name, store);
                } catch (e) {}
            }
        }
    } catch (e) {}
}

function scanStdlibDirectory(stdlibDir, store) {
    if (!fs.existsSync(stdlibDir)) return;
    const registerStdlibFile = (fullPath, modNames) => {
        try {
            const content = fs.readFileSync(fullPath, 'utf8');
            const fileName = path.basename(fullPath);
            const details = extractDetailsFromSourceText(content, fileName);
            for (const mName of modNames) {
                if (!store.newModules.has(mName)) {
                    store.newModules.set(mName, MODULES[mName] || `Стандартный модуль ${mName} (tensorlang/stdlib)`);
                }
                if (!store.newModuleFuncs.has(mName)) {
                    store.newModuleFuncs.set(mName, new Map());
                }
                for (const [symName, symInfo] of details) {
                    const fullSym = `${mName}.${symName}`;
                    const docEntry = {
                        sig: symInfo.sig ? symInfo.sig.replace(/^def\s+/, `def ${mName}.`) : fullSym,
                        kind: symInfo.kind === 'constant' ? `Константа модуля ${mName}` : `Функция модуля ${mName}`,
                        desc: symInfo.desc || `Символ \`${symName}\` стандартного модуля \`${mName}\`.`,
                        params: symInfo.parsedParams || [],
                        returns: symInfo.returns || symInfo.type || 'None',
                        example: symInfo.example || ''
                    };
                    if (!store.newDocs.has(fullSym)) store.newDocs.set(fullSym, docEntry);
                    if (!store.newModuleFuncs.get(mName).has(symName)) {
                        store.newModuleFuncs.get(mName).set(symName, docEntry);
                    }
                }
            }
        } catch (e) {}
    };
    try {
        const entries = fs.readdirSync(stdlibDir, { withFileTypes: true });
        for (const entry of entries) {
            const fullPath = path.join(stdlibDir, entry.name);
            if (entry.isFile() && entry.name.endsWith('.tns') && entry.name !== '__init__.tns') {
                const modName = path.basename(entry.name, '.tns');
                registerStdlibFile(fullPath, [modName]);
            } else if (entry.isDirectory() && entry.name !== '__pycache__') {
                const pkgName = entry.name;
                const subEntries = fs.readdirSync(fullPath, { withFileTypes: true });
                for (const sub of subEntries) {
                    if (sub.isFile() && sub.name.endsWith('.tns') && sub.name !== '__init__.tns') {
                        const subMod = path.basename(sub.name, '.tns');
                        registerStdlibFile(path.join(fullPath, sub.name), [pkgName, subMod, `${pkgName}.${subMod}`]);
                    }
                }
            }
        }
    } catch (e) {}
}

function reloadDynamicDocs() {
    try {
        const roots = findTensorLangRoots();
        if (roots.length === 0) return;

        const newDocs = new Map();
        const newBuiltins = new Set(['type']);
        const newModules = new Map();
        const newModuleFuncs = new Map();
        const newConstants = new Set();
        const newLibFuncs = new Map();

        for (const root of roots) {
            // 1. Модули рантайма TensorLang (включая подпакеты cpu_pkg, mem_pkg, irq_pkg)
            const modDir = path.join(root, 'tensorlang', 'runtime', 'modules');
            if (fs.existsSync(modDir)) {
                scanDirectoryForPyModules(modDir, {
                    newDocs, newBuiltins, newModules, newModuleFuncs, newConstants
                });
            }

            // 1b. Стандартная библиотека tensorlang/stdlib
            const stdlibDir = path.join(root, 'tensorlang', 'stdlib');
            scanStdlibDirectory(stdlibDir, {
                newDocs, newBuiltins, newModules, newModuleFuncs, newConstants
            });

            // 2. Библиотечные файлы .tns
            const tnsDirs = [
                stdlibDir,
                path.join(root, 'lama_os', 'programs'),
                path.join(root, 'programs'),
                root
            ];
            for (const d of tnsDirs) {
                if (fs.existsSync(d)) {
                    scanDirectoryForTns(d, { newDocs, newBuiltins, newLibFuncs, newConstants }, 3);
                }
            }
        }

        // 3. Встроенные виртуальные модули и константы (color, keyb, cpu и др.)
        for (const [modName, symMapObj] of Object.entries(BUILTIN_VIRTUAL_MODULE_SYMBOLS)) {
            if (!newModuleFuncs.has(modName)) {
                newModuleFuncs.set(modName, new Map());
            }
            for (const sym of Object.values(symMapObj)) {
                const fullName = `${modName}.${sym.name}`;
                let sigRet = '';
                if (sym.sig && sym.sig.includes('->')) {
                    sigRet = sym.sig.split('->').pop().trim();
                }
                const docEntry = {
                    sig: sym.sig || fullName,
                    kind: (sym.kind === 'variable' || sym.kind === 'constant') ? `Константа модуля ${modName}` : `Функция модуля ${modName}`,
                    desc: sym.desc || `Символ ${sym.name} модуля ${modName}.`,
                    params: sym.parsedParams || [],
                    returns: sym.returns || sym.type || sym.vType || sigRet || 'None',
                    example: sym.example || ""
                };
                if (!newDocs.has(fullName)) {
                    newDocs.set(fullName, docEntry);
                } else {
                    const ex = newDocs.get(fullName);
                    if ((!ex.desc || ex.desc.includes('в ядре TensorLang') || ex.desc.includes('компилятора TensorLang')) && docEntry.desc) {
                        ex.desc = docEntry.desc;
                        ex.sig = docEntry.sig || ex.sig;
                    }
                    if (!ex.returns || ex.returns === 'any') {
                        ex.returns = docEntry.returns;
                    }
                }
                if (!newModuleFuncs.get(modName).has(sym.name)) {
                    newModuleFuncs.get(modName).set(sym.name, newDocs.get(fullName) || docEntry);
                }
            }
        }

        DYNAMIC_DOCS = newDocs;
        DYNAMIC_BUILTINS = newBuiltins;
        DYNAMIC_MODULES = newModules;
        DYNAMIC_MODULE_FUNCTIONS = newModuleFuncs;
        DYNAMIC_CONSTANTS = newConstants;
        DYNAMIC_LIBRARY_FUNCTIONS = newLibFuncs;

        if (vscode.workspace && vscode.workspace.textDocuments) {
            vscode.workspace.textDocuments.forEach(doc => {
                try { updateDiagnostics(doc); } catch (e) {}
            });
        }

        console.log(`[TensorLang] Dynamic indexing: loaded ${DYNAMIC_DOCS.size} docs, ${DYNAMIC_BUILTINS.size} builtins, ${DYNAMIC_LIBRARY_FUNCTIONS.size} lib functions.`);
    } catch (err) {
        console.error('[TensorLang] Dynamic reload error:', err);
    }
}

function getDoc(word) {
    if (!word) return null;
    const dyn = DYNAMIC_DOCS.get(word);
    const stat = STATIC_DOCS[word];
    if (dyn && stat) {
        const isGenericDesc = !dyn.desc || (dyn.desc.startsWith("Функция ") && (dyn.desc.includes("ядра TensorLang") || dyn.desc.includes("ядре TensorLang") || dyn.desc.includes("из файла ")));
        const hasRichReturns = dyn.returns && dyn.returns !== "number" && dyn.returns !== "string" && dyn.returns !== "none" && dyn.returns !== "float" && dyn.returns !== "array" && dyn.returns !== "str_ptr";
        return {
            sig: stat.sig || dyn.sig,
            kind: stat.kind || dyn.kind,
            desc: (!isGenericDesc ? dyn.desc : stat.desc) || stat.desc || dyn.desc,
            params: (stat.params && stat.params.length > 0) ? stat.params : (dyn.params || []),
            returns: stat.returns || (hasRichReturns ? dyn.returns : (dyn.returns || "")),
            example: stat.example || dyn.example || ""
        };
    }
    if (stat) return stat;
    if (dyn) {
        const isGenericDesc = !dyn.desc || (dyn.desc.startsWith("Функция ") && (dyn.desc.includes("ядра TensorLang") || dyn.desc.includes("ядре TensorLang") || dyn.desc.includes("из файла ")));
        if (!isGenericDesc) return dyn;
    }
    if (word.includes('.')) {
        const dotIdx = word.lastIndexOf('.');
        const symPart = word.slice(dotIdx + 1);
        if (STATIC_DOCS['str.' + symPart]) return STATIC_DOCS['str.' + symPart];
        if (STATIC_DOCS[symPart]) return STATIC_DOCS[symPart];
        const cmAfter = COLLECTION_METHODS.find(m => m.name === symPart) || STRING_AND_OBJECT_METHODS.find(m => m.name === symPart);
        if (cmAfter) {
            return {
                sig: cmAfter.sig,
                kind: "Метод объекта / коллекции",
                desc: cmAfter.desc,
                params: cmAfter.params || [],
                returns: cmAfter.returns || ""
            };
        }
    }
    const cmDirect = COLLECTION_METHODS.find(m => m.name === word) || STRING_AND_OBJECT_METHODS.find(m => m.name === word);
    if (cmDirect) {
        return {
            sig: cmDirect.sig,
            kind: "Метод объекта / коллекции",
            desc: cmDirect.desc,
            params: cmDirect.params || [],
            returns: cmDirect.returns || ""
        };
    }
    if (dyn) return dyn;
    return null;
}

function isBuiltin(word) {
    return DYNAMIC_BUILTINS.has(word) || STATIC_BUILTIN_SET.has(word);
}

function isConstant(word) {
    return DYNAMIC_CONSTANTS.has(word) || CONSTANTS_SET.has(word);
}

function isModule(word) {
    return BUILTIN_MODULES.has(word) || DYNAMIC_MODULES.has(word) || DYNAMIC_MODULE_FUNCTIONS.has(word) || !!MODULES[word];
}

function hasTopLevelComma(expr) {
    let depth = 0;
    let inQuote = null;
    for (let i = 0; i < expr.length; i++) {
        const ch = expr[i];
        if (inQuote) {
            if (ch === '\\') { i++; continue; }
            if (ch === inQuote) inQuote = null;
            continue;
        }
        if (ch === '"' || ch === "'") {
            inQuote = ch;
            continue;
        }
        if (ch === '(' || ch === '[' || ch === '{') depth++;
        else if (ch === ')' || ch === ']' || ch === '}') depth--;
        else if (ch === ',' && depth === 0) return true;
    }
    return false;
}

function inferType(rhs) {
    if (!rhs) return "any";
    rhs = rhs.trim();

    if (rhs.startsWith('Decimal(') || /^decimal\.Decimal\s*\(/.test(rhs) || /\.quantize\s*\(/.test(rhs)) {
        return "Decimal";
    }
    if (/^lambda\b/.test(rhs)) {
        return "function (lambda)";
    }
    if (/\.(?:partition|rpartition)\s*\([^)]*\)$/.test(rhs)) {
        return "tuple";
    }
    if (/\.(?:split|rsplit|splitlines)\s*\([^)]*\)$/.test(rhs)) {
        return "list";
    }
    if (/\.(?:isalpha|islower|isupper|isdigit|isnumeric|isalnum|isspace|startswith|endswith)\s*\([^)]*\)$/.test(rhs)) {
        return "bool";
    }
    if (/\.(?:find|rfind|index|rindex|count)\s*\([^)]*\)$/.test(rhs)) {
        return "int";
    }
    if (/\.(?:lower|upper|title|capitalize|swapcase|strip|lstrip|rstrip|ljust|rjust|center|zfill|replace|join|format)\s*\([^)]*\)$/.test(rhs)) {
        return "str";
    }
    const strippedForBool = rhs.replace(/(?:[fFrRbB]{0,2})(?:"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')/g, '""');
    if (rhs === 'True' || rhs === 'False' || rhs.startsWith('bool(') || /^(?:not\b|.*(?:==|!=|<=|>=|<|>|\band\b|\bor\b|\bnot\s+in\b|\bin\b))/.test(strippedForBool)) {
        return "bool";
    }
    if (/^[fFrRbB]{1,2}["']/.test(rhs) || rhs.startsWith('"') || rhs.startsWith("'") || /^(?:[fFrRbB]{0,2}["'].*["']\s*\*\s*\d+|\d+\s*\*\s*[fFrRbB]{0,2}["'].*["'])$/.test(rhs) || /^[fFrRbB]{0,2}["'].*["']\s*%/.test(rhs) || rhs.includes('os.arg(') || rhs.includes('os.cat(') || rhs.includes('input(') || rhs.includes('str(') || rhs.includes('chr(') || rhs.includes('net.ip(') || rhs.includes('net.mac(') || rhs.includes('net.resolve(') || rhs.includes('type(')) {
        return "str";
    }
    if (rhs.startsWith('[') && rhs.includes(']*')) {
        const m = rhs.match(/\[(\w+)\]\s*\*\s*(\d+)/);
        if (m) return `array[int, ${m[2]}]`;
        return "list";
    }
    if (rhs.startsWith('[') || rhs.startsWith('list(') || rhs.startsWith('sorted(')) {
        return "list";
    }
    if (rhs.startsWith('tuple(') || (rhs.startsWith('(') && rhs.endsWith(')') && hasTopLevelComma(rhs.slice(1, -1))) || (!rhs.startsWith('(') && !rhs.startsWith('[') && !rhs.startsWith('{') && hasTopLevelComma(rhs))) {
        return "tuple";
    }
    if (rhs.startsWith('set(') || rhs.startsWith('frozenset(')) {
        return "set";
    }
    if (rhs.startsWith('{')) {
        if (rhs === '{}') return "dict";
        const inner = rhs.slice(1, rhs.endsWith('}') ? -1 : rhs.length);
        let depth = 0, inQ = null, hasTopColon = false;
        for (let k = 0; k < inner.length; k++) {
            const ch = inner[k];
            if (inQ) {
                if (ch === '\\') { k++; continue; }
                if (ch === inQ) inQ = null;
                continue;
            }
            if (ch === '"' || ch === "'") { inQ = ch; continue; }
            if (ch === '(' || ch === '[' || ch === '{') depth++;
            else if (ch === ')' || ch === ']' || ch === '}') depth--;
            else if (ch === ':' && depth === 0) { hasTopColon = true; break; }
        }
        return hasTopColon ? "dict" : "set";
    }
    if (rhs.startsWith('dict(')) {
        return "dict";
    }
    if (rhs.startsWith('range(')) {
        return "range";
    }
    if (/^-?\d+\.\d+$/.test(rhs) || rhs.startsWith('float(') || rhs.includes('math.sin(') || rhs.includes('math.cos(') || rhs.includes('math.radians(')) {
        return "float (16.16 fixed-point)";
    }
    if (/^0x[0-9a-fA-F]+$/.test(rhs) || /^-?\d+$/.test(rhs) || rhs.includes('round(') || rhs.includes('getch(') || rhs.includes('check_key(') || rhs.includes('len(') || rhs.includes('int(') || rhs.includes('ord(') || rhs.includes('random.randint(') || rhs.includes('mouse.x(') || rhs.includes('mouse.y(') || rhs.includes('mouse.click(') || rhs.includes('os.size(') || rhs.includes('ctrl_pressed(')) {
        return "int";
    }

    return "any";
}

// ====================================================================
// Парсер спанов строк, F-строк и комментариев
// ====================================================================
function parseLineSegments(text) {
    const stringSpans = [];
    const fstringExprSpans = [];
    const n = text.length;
    let i = 0;
    let commentStart = null;
    const TRIPLE_DQ = '"""';
    const TRIPLE_SQ = "'''";

    while (i < n) {
        const ch = text[i];
        if (ch === '#') {
            commentStart = i;
            break;
        }

        const mPref = text.substring(i).match(/^[fFrRbB]{1,2}/);
        if (mPref) {
            const prefixLen = mPref[0].length;
            const nextCh = text[i + prefixLen];
            if (nextCh === '"' || nextCh === "'") {
                const prefStr = mPref[0].toLowerCase();
                const isF = prefStr.includes('f');
                const isR = prefStr.includes('r');
                const isTriple = text.substring(i + prefixLen, i + prefixLen + 3) === (nextCh === '"' ? TRIPLE_DQ : TRIPLE_SQ);
                const quoteCh = nextCh;
                const quoteSeq = isTriple ? (nextCh === '"' ? TRIPLE_DQ : TRIPLE_SQ) : nextCh;
                const strStart = i;
                i += prefixLen + quoteSeq.length;

                while (i < n) {
                    if (!isR && text[i] === '\\') {
                        i += 2;
                        continue;
                    }
                    if (isF && text[i] === '{') {
                        if (i + 1 < n && text[i + 1] === '{') {
                            i += 2;
                            continue;
                        }
                        let segStart = i + 1;
                        i++;
                        let braceDepth = 1;
                        let parenDepth = 0;
                        let inFormatSpec = false;
                        while (i < n && braceDepth > 0) {
                            if (text[i] === '"' || text[i] === "'") {
                                if (!inFormatSpec && segStart < i) {
                                    fstringExprSpans.push({ start: segStart, end: i });
                                }
                                const innerQuote = text[i];
                                i++;
                                while (i < n && text[i] !== innerQuote) {
                                    if (text[i] === '\\') {
                                        i += 2;
                                        continue;
                                    }
                                    i++;
                                }
                                if (i < n && text[i] === innerQuote) i++;
                                if (!inFormatSpec) segStart = i;
                                continue;
                            }
                            if (text[i] === '(' || text[i] === '[') {
                                parenDepth++;
                                i++;
                                continue;
                            }
                            if (text[i] === ')' || text[i] === ']') {
                                if (parenDepth > 0) parenDepth--;
                                i++;
                                continue;
                            }
                            if (braceDepth === 1 && parenDepth === 0 && !inFormatSpec) {
                                if ((text[i] === ':' && text[i + 1] !== '=') || (text[i] === '!' && text[i + 1] !== '=')) {
                                    if (segStart < i) {
                                        fstringExprSpans.push({ start: segStart, end: i });
                                    }
                                    inFormatSpec = true;
                                    i++;
                                    continue;
                                }
                            }
                            if (text[i] === '{') {
                                braceDepth++;
                                i++;
                                continue;
                            }
                            if (text[i] === '}') {
                                braceDepth--;
                                if (braceDepth === 0) break;
                                i++;
                                continue;
                            }
                            i++;
                        }
                        if (!inFormatSpec && segStart < i) {
                            fstringExprSpans.push({ start: segStart, end: i });
                        }
                        if (i < n && text[i] === '}') i++;
                        continue;
                    }
                    if (isTriple) {
                        if (text.substring(i, i + 3) === quoteSeq) {
                            i += 3;
                            break;
                        }
                    } else if (text[i] === quoteCh) {
                        i++;
                        break;
                    }
                    i++;
                }
                stringSpans.push({ start: strStart, end: i });
                continue;
            }
        }

        if (ch === '"' || ch === "'") {
            const strStart = i;
            const isTriple = text.substring(i, i + 3) === (ch === '"' ? TRIPLE_DQ : TRIPLE_SQ);
            const quoteSeq = isTriple ? (ch === '"' ? TRIPLE_DQ : TRIPLE_SQ) : ch;
            i += quoteSeq.length;
            while (i < n) {
                if (text[i] === '\\') {
                    i += 2;
                    continue;
                }
                if (isTriple) {
                    if (text.substring(i, i + 3) === quoteSeq) {
                        i += 3;
                        break;
                    }
                } else if (text[i] === ch) {
                    i++;
                    break;
                }
                i++;
            }
            stringSpans.push({ start: strStart, end: i });
            continue;
        }

        i++;
    }

    return { stringSpans, fstringExprSpans, commentStart };
}

function isInSpans(idx, spans) {
    for (const span of spans) {
        if (idx >= span.start && idx < span.end) return true;
    }
    return false;
}

function findMatchingParen(text, openIndex) {
    let depth = 1;
    let inQuote = null;
    for (let i = openIndex + 1; i < text.length; i++) {
        const ch = text[i];
        if (inQuote) {
            if (ch === '\\') { i++; continue; }
            if (ch === inQuote) inQuote = null;
            continue;
        }
        if (ch === '"' || ch === "'") {
            inQuote = ch;
            continue;
        }
        if (ch === '(') depth++;
        else if (ch === ')') {
            depth--;
            if (depth === 0) return i;
        }
    }
    return -1;
}

function isInsideCall(lineUntilPos, funcName) {
    const idx = lineUntilPos.lastIndexOf(funcName + "(");
    if (idx === -1) return false;
    const afterOpen = lineUntilPos.substring(idx + funcName.length + 1);
    let depth = 1;
    let inQuote = null;
    for (let i = 0; i < afterOpen.length; i++) {
        const ch = afterOpen[i];
        if (inQuote) {
            if (ch === '\\') { i++; continue; }
            if (ch === inQuote) inQuote = null;
            continue;
        }
        if (ch === '"' || ch === "'") {
            inQuote = ch;
            continue;
        }
        if (ch === '(') depth++;
        else if (ch === ')') depth--;
    }
    return depth > 0;
}

const IMPORTED_FILE_SYMBOLS_CACHE = new Map();

const BUILTIN_VIRTUAL_MODULE_SYMBOLS = {
    random: {
        random: { name: 'random', kind: 'function', params: '', sig: 'def random.random() -> float', desc: 'Генерирует псевдослучайное число с плавающей точкой в полуинтервале `[0.0, 1.0)`.' },
        randint: { name: 'randint', kind: 'function', params: 'a, b', sig: 'def random.randint(a: int, b: int) -> int', desc: 'Генерирует псевдослучайное целое число в диапазоне `[a, b]` включительно.' },
        randrange: { name: 'randrange', kind: 'function', params: 'start, stop=None, step=1', sig: 'def random.randrange(start: int, stop: int = ..., step: int = 1) -> int', desc: 'Возвращает случайно выбранное целое число из диапазона `range(start, stop, step)`.' },
        shuffle: { name: 'shuffle', kind: 'function', params: 'x', sig: 'def random.shuffle(x: list) -> None', desc: 'Перемешивает изменяемую последовательность (список) `x` случайным образом на месте.' },
        choice: { name: 'choice', kind: 'function', params: 'seq', sig: 'def random.choice(seq: sequence) -> any', desc: 'Возвращает случайный элемент из непустой последовательности `seq`.' },
        seed: { name: 'seed', kind: 'function', params: 'a=None', sig: 'def random.seed(a: int = None) -> None', desc: 'Инициализирует генератор псевдослучайных чисел заданным начальным значением `a`.' },
        uniform: { name: 'uniform', kind: 'function', params: 'a, b', sig: 'def random.uniform(a: float, b: float) -> float', desc: 'Возвращает случайное число с плавающей точкой в диапазоне `[a, b]`.' },
        sample: { name: 'sample', kind: 'function', params: 'population, k', sig: 'def random.sample(population: sequence, k: int) -> list', desc: 'Возвращает список из `k` уникальных элементов последовательности.' },
        choices: { name: 'choices', kind: 'function', params: 'population, weights=None, k=1', sig: 'def random.choices(population: sequence, weights=None, k: int = 1) -> list', desc: 'Возвращает список размера `k` из элементов последовательности с возможными повторениями.' },
        getrandbits: { name: 'getrandbits', kind: 'function', params: 'k', sig: 'def random.getrandbits(k: int) -> int', desc: 'Возвращает неотрицательное целое число с `k` случайными битами.' }
    },
    string: {
        ascii_letters: { name: 'ascii_letters', kind: 'constant', type: 'str', sig: '(constant) string.ascii_letters: str', desc: 'Конкатенация `ascii_lowercase` и `ascii_uppercase` (`"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"`).' },
        ascii_lowercase: { name: 'ascii_lowercase', kind: 'constant', type: 'str', sig: '(constant) string.ascii_lowercase: str', desc: 'Строчные латинские буквы `"abcdefghijklmnopqrstuvwxyz"`.' },
        ascii_uppercase: { name: 'ascii_uppercase', kind: 'constant', type: 'str', sig: '(constant) string.ascii_uppercase: str', desc: 'Прописные латинские буквы `"ABCDEFGHIJKLMNOPQRSTUVWXYZ"`.' },
        digits: { name: 'digits', kind: 'constant', type: 'str', sig: '(constant) string.digits: str', desc: 'Десятичные цифры `"0123456789"`.' },
        hexdigits: { name: 'hexdigits', kind: 'constant', type: 'str', sig: '(constant) string.hexdigits: str', desc: 'Шестнадцатеричные цифры `"0123456789abcdefABCDEF"`.' },
        octdigits: { name: 'octdigits', kind: 'constant', type: 'str', sig: '(constant) string.octdigits: str', desc: 'Восьмеричные цифры `"01234567"`.' },
        punctuation: { name: 'punctuation', kind: 'constant', type: 'str', sig: '(constant) string.punctuation: str', desc: 'Символы пунктуации ASCII.' },
        whitespace: { name: 'whitespace', kind: 'constant', type: 'str', sig: '(constant) string.whitespace: str', desc: 'Пробельные символы ASCII.' },
        printable: { name: 'printable', kind: 'constant', type: 'str', sig: '(constant) string.printable: str', desc: 'Все печатаемые символы ASCII.' }
    },
    math: {
        pow: { name: 'pow', kind: 'function', params: 'x, y', sig: 'def math.pow(x: float | int, y: float | int) -> float', desc: 'Возводит число `x` в степень `y`.' },
        sqrt: { name: 'sqrt', kind: 'function', params: 'x', sig: 'def math.sqrt(x: float | int) -> float', desc: 'Возвращает квадратный корень числа `x`.' },
        ceil: { name: 'ceil', kind: 'function', params: 'x', sig: 'def math.ceil(x: float | int) -> int', desc: 'Округляет число `x` вверх до ближайшего наибольшего целого.' },
        floor: { name: 'floor', kind: 'function', params: 'x', sig: 'def math.floor(x: float | int) -> int', desc: 'Округляет число `x` вниз до ближайшего наименьшего целого.' },
        factorial: { name: 'factorial', kind: 'function', params: 'n', sig: 'def math.factorial(n: int) -> int', desc: 'Возвращает факториал целого неотрицательного числа `n`.' },
        gcd: { name: 'gcd', kind: 'function', params: 'a, b', sig: 'def math.gcd(a: int, b: int) -> int', desc: 'Возвращает наибольший общий делитель (НОД) двух целых чисел.' },
        lcm: { name: 'lcm', kind: 'function', params: 'a, b', sig: 'def math.lcm(a: int, b: int) -> int', desc: 'Возвращает наименьшее общее кратное (НОК) двух целых чисел.' },
        degrees: { name: 'degrees', kind: 'function', params: 'x', sig: 'def math.degrees(x: float | int) -> float', desc: 'Переводит угол `x` из радиан в градусы.' },
        radians: { name: 'radians', kind: 'function', params: 'x', sig: 'def math.radians(x: float | int) -> float', desc: 'Переводит угол `x` из градусов в радианы.' },
        cos: { name: 'cos', kind: 'function', params: 'x', sig: 'def math.cos(x: float | int) -> float', desc: 'Возвращает косинус угла `x` (в радианах).' },
        sin: { name: 'sin', kind: 'function', params: 'x', sig: 'def math.sin(x: float | int) -> float', desc: 'Возвращает синус угла `x` (в радианах).' },
        tan: { name: 'tan', kind: 'function', params: 'x', sig: 'def math.tan(x: float | int) -> float', desc: 'Возвращает тангенс угла `x` (в радианах).' },
        acos: { name: 'acos', kind: 'function', params: 'x', sig: 'def math.acos(x: float | int) -> float', desc: 'Возвращает арккосинус числа `x` в радианах.' },
        asin: { name: 'asin', kind: 'function', params: 'x', sig: 'def math.asin(x: float | int) -> float', desc: 'Возвращает арксинус числа `x` в радианах.' },
        atan: { name: 'atan', kind: 'function', params: 'x', sig: 'def math.atan(x: float | int) -> float', desc: 'Возвращает арктангенс числа `x` в радианах.' },
        atan2: { name: 'atan2', kind: 'function', params: 'y, x', sig: 'def math.atan2(y: float | int, x: float | int) -> float', desc: 'Возвращает `atan(y / x)` в радианах.' },
        log: { name: 'log', kind: 'function', params: 'x, base=math.e', sig: 'def math.log(x: float | int, base: float = math.e) -> float', desc: 'Возвращает логарифм числа `x` по основанию `base`.' },
        log10: { name: 'log10', kind: 'function', params: 'x', sig: 'def math.log10(x: float | int) -> float', desc: 'Возвращает десятичный логарифм числа `x`.' },
        log2: { name: 'log2', kind: 'function', params: 'x', sig: 'def math.log2(x: float | int) -> float', desc: 'Возвращает двоичный логарифм числа `x`.' },
        exp: { name: 'exp', kind: 'function', params: 'x', sig: 'def math.exp(x: float | int) -> float', desc: 'Возвращает `e` в степени `x`.' },
        fabs: { name: 'fabs', kind: 'function', params: 'x', sig: 'def math.fabs(x: float | int) -> float', desc: 'Возвращает абсолютное значение числа `x` (float).' },
        trunc: { name: 'trunc', kind: 'function', params: 'x', sig: 'def math.trunc(x: float | int) -> int', desc: 'Усекает дробную часть числа `x` до целого.' },
        isnan: { name: 'isnan', kind: 'function', params: 'x', sig: 'def math.isnan(x: float) -> bool', desc: 'Проверяет, является ли значение `x` NaN.' },
        isinf: { name: 'isinf', kind: 'function', params: 'x', sig: 'def math.isinf(x: float) -> bool', desc: 'Проверяет, является ли значение `x` бесконечностью.' },
        pi: { name: 'pi', kind: 'constant', type: 'float', sig: '(constant) math.pi: float = 3.141592653589793', desc: 'Математическая константа π (отношение длины окружности к её диаметру).' },
        e: { name: 'e', kind: 'constant', type: 'float', sig: '(constant) math.e: float = 2.718281828459045', desc: 'Математическая константа e (основание натурального логарифма).' },
        inf: { name: 'inf', kind: 'constant', type: 'float', sig: '(constant) math.inf: float', desc: 'Положительная бесконечность с плавающей точкой.' },
        nan: { name: 'nan', kind: 'constant', type: 'float', sig: '(constant) math.nan: float', desc: 'Значение «не число» (Not a Number).' },
        tau: { name: 'tau', kind: 'constant', type: 'float', sig: '(constant) math.tau: float = 6.283185307179586', desc: 'Математическая константа τ = 2π.' }
    },
    secrets: {
        choice: { name: 'choice', kind: 'function', params: 'seq', sig: 'def secrets.choice(seq: sequence) -> any', desc: 'Возвращает криптографически стойкий случайный элемент из последовательности `seq`.' },
        randbelow: { name: 'randbelow', kind: 'function', params: 'exclusive_upper_bound', sig: 'def secrets.randbelow(exclusive_upper_bound: int) -> int', desc: 'Возвращает случайное целое число в полуинтервале `[0, exclusive_upper_bound)`.' },
        randbits: { name: 'randbits', kind: 'function', params: 'k', sig: 'def secrets.randbits(k: int) -> int', desc: 'Возвращает неотрицательное целое число с `k` случайными битами.' },
        token_bytes: { name: 'token_bytes', kind: 'function', params: 'nbytes=None', sig: 'def secrets.token_bytes(nbytes: int = 32) -> bytes', desc: 'Возвращает случайную байтовую строку из `nbytes` байт.' },
        token_hex: { name: 'token_hex', kind: 'function', params: 'nbytes=None', sig: 'def secrets.token_hex(nbytes: int = 32) -> str', desc: 'Возвращает случайную шестнадцатеричную текстовую строку.' },
        token_urlsafe: { name: 'token_urlsafe', kind: 'function', params: 'nbytes=None', sig: 'def secrets.token_urlsafe(nbytes: int = 32) -> str', desc: 'Возвращает случайную URL-безопасную строку в кодировке Base64.' },
        compare_digest: { name: 'compare_digest', kind: 'function', params: 'a, b', sig: 'def secrets.compare_digest(a: str | bytes, b: str | bytes) -> bool', desc: 'Сравнивает две строки за константное время.' }
    },
    locale: {
        setlocale: { name: 'setlocale', kind: 'function', params: "category, locale=''", sig: "def locale.setlocale(category: int, locale: str = '') -> str", desc: 'Устанавливает региональную локаль для указанной категории.' },
        getlocale: { name: 'getlocale', kind: 'function', params: 'category=LC_ALL', sig: 'def locale.getlocale(category: int = LC_ALL) -> tuple[str, str]', desc: 'Возвращает текущие настройки локали.' },
        format_string: { name: 'format_string', kind: 'function', params: 'format, val, grouping=False', sig: 'def locale.format_string(format: str, val: any, grouping: bool = False) -> str', desc: 'Форматирует число по спецификатору `format` с учётом текущей локали.' },
        currency: { name: 'currency', kind: 'function', params: 'val, symbol=True, grouping=False', sig: 'def locale.currency(val: float | int, symbol: bool = True, grouping: bool = False) -> str', desc: 'Форматирует число как денежную сумму в соответствии с текущей локалью.' },
        LC_ALL: { name: 'LC_ALL', kind: 'constant', type: 'int', sig: '(constant) locale.LC_ALL: int = 6', desc: 'Категория локали для всех настроек форматирования.' },
        LC_NUMERIC: { name: 'LC_NUMERIC', kind: 'constant', type: 'int', sig: '(constant) locale.LC_NUMERIC: int = 1', desc: 'Категория локали для форматирования чисел.' },
        LC_MONETARY: { name: 'LC_MONETARY', kind: 'constant', type: 'int', sig: '(constant) locale.LC_MONETARY: int = 2', desc: 'Категория локали для форматирования валюты.' },
        LC_TIME: { name: 'LC_TIME', kind: 'constant', type: 'int', sig: '(constant) locale.LC_TIME: int = 3', desc: 'Категория локали для форматирования даты и времени.' },
        LC_COLLATE: { name: 'LC_COLLATE', kind: 'constant', type: 'int', sig: '(constant) locale.LC_COLLATE: int = 4', desc: 'Категория локали для сортировки строк.' },
        LC_CTYPE: { name: 'LC_CTYPE', kind: 'constant', type: 'int', sig: '(constant) locale.LC_CTYPE: int = 5', desc: 'Категория локали для классификации символов.' }
    },
    decimal: {
        Decimal: { name: 'Decimal', kind: 'class', sig: 'class decimal.Decimal(value="0")', desc: 'Класс десятичных чисел фиксированной точности.' },
        ROUND_HALF_UP: { name: 'ROUND_HALF_UP', kind: 'constant', type: 'str', sig: '(constant) decimal.ROUND_HALF_UP: str', desc: 'Округление к ближайшему (0.5 округляется от нуля).' },
        ROUND_HALF_EVEN: { name: 'ROUND_HALF_EVEN', kind: 'constant', type: 'str', sig: '(constant) decimal.ROUND_HALF_EVEN: str', desc: 'Банковское округление к ближайшему чётному.' },
        ROUND_HALF_DOWN: { name: 'ROUND_HALF_DOWN', kind: 'constant', type: 'str', sig: '(constant) decimal.ROUND_HALF_DOWN: str', desc: 'Округление к ближайшему (0.5 округляется к нулю).' },
        ROUND_UP: { name: 'ROUND_UP', kind: 'constant', type: 'str', sig: '(constant) decimal.ROUND_UP: str', desc: 'Округление от нуля.' },
        ROUND_DOWN: { name: 'ROUND_DOWN', kind: 'constant', type: 'str', sig: '(constant) decimal.ROUND_DOWN: str', desc: 'Округление к нулю (усечение).' },
        ROUND_CEILING: { name: 'ROUND_CEILING', kind: 'constant', type: 'str', sig: '(constant) decimal.ROUND_CEILING: str', desc: 'Округление к +∞.' },
        ROUND_FLOOR: { name: 'ROUND_FLOOR', kind: 'constant', type: 'str', sig: '(constant) decimal.ROUND_FLOOR: str', desc: 'Округление к -∞.' },
        ROUND_05UP: { name: 'ROUND_05UP', kind: 'constant', type: 'str', sig: '(constant) decimal.ROUND_05UP: str', desc: 'Округление от нуля, если последняя цифра 0 или 5.' }
    },
    dataclasses: {
        dataclass: { name: 'dataclass', kind: 'function', params: 'cls=None', sig: '@dataclasses.dataclass', desc: 'Декоратор для автоматической генерации `__init__`, `__repr__` и `__eq__` в классе.' },
        field: { name: 'field', kind: 'function', params: '*, default=..., default_factory=..., init=True, repr=True, compare=True', sig: 'def dataclasses.field(...) -> Field', desc: 'Настраивает параметры отдельного поля data-класса.' },
        asdict: { name: 'asdict', kind: 'function', params: 'obj', sig: 'def dataclasses.asdict(obj) -> dict', desc: 'Преобразует экземпляр data-класса в словарь.' },
        astuple: { name: 'astuple', kind: 'function', params: 'obj', sig: 'def dataclasses.astuple(obj) -> tuple', desc: 'Преобразует экземпляр data-класса в кортеж.' }
    },
    timeit: {
        timeit: { name: 'timeit', kind: 'function', params: "stmt='pass', setup='pass', timer=default_timer, number=1000000, globals=None", sig: "def timeit.timeit(stmt='pass', setup='pass', timer=default_timer, number: int = 1000000, globals=None) -> float", desc: 'Выполняет выражение `stmt` указанное количество раз и возвращает общее время в секундах.' },
        repeat: { name: 'repeat', kind: 'function', params: "stmt='pass', setup='pass', timer=default_timer, repeat=5, number=1000000, globals=None", sig: 'def timeit.repeat(...) -> list[float]', desc: 'Многократно вызывает `timeit()` и возвращает список результатов.' },
        default_timer: { name: 'default_timer', kind: 'function', params: '', sig: 'def timeit.default_timer() -> float', desc: 'Таймер по умолчанию с наивысшим доступным разрешением.' },
        Timer: { name: 'Timer', kind: 'class', params: "stmt='pass', setup='pass', timer=default_timer, globals=None", sig: "class timeit.Timer(stmt='pass', setup='pass', timer=default_timer, globals=None)", desc: 'Класс для замера времени выполнения фрагментов кода.' }
    },
    sched: {
        scheduler: { name: 'scheduler', kind: 'class', params: 'timefunc=time.monotonic, delayfunc=time.sleep', sig: 'class sched.scheduler(timefunc=time.monotonic, delayfunc=time.sleep)', desc: 'Класс планировщика событий общего назначения (методы `enter`, `enterabs`, `cancel`, `run`).' },
        Event: { name: 'Event', kind: 'class', params: 'time, priority, sequence, action, argument, kwargs', sig: 'class sched.Event', desc: 'Именованный кортеж запланированного события планировщика.' }
    },
    py_compile: {
        compile: { name: 'compile', kind: 'function', params: 'file, cfile=None, dfile=None, doraise=False', sig: 'def py_compile.compile(file: str) -> str', desc: 'Компилирует исходный файл `.py` в байткод `.pyc`.' },
        PyCompileError: { name: 'PyCompileError', kind: 'class', params: '', sig: 'class py_compile.PyCompileError(Exception)', desc: 'Исключение при ошибке компиляции исходного файла.' }
    },
    time: {
        time: { name: 'time', kind: 'function', params: '', sig: 'def time.time() -> float', desc: 'Возвращает текущее время в секундах с начала эпохи.' },
        sleep: { name: 'sleep', kind: 'function', params: 'secs', sig: 'def time.sleep(secs: float | int) -> None', desc: 'Приостанавливает выполнение на `secs` секунд.' },
        localtime: { name: 'localtime', kind: 'function', params: 'secs=None', sig: 'def time.localtime(secs: float = None) -> struct_time', desc: 'Преобразует время в кортеж локального времени.' },
        strftime: { name: 'strftime', kind: 'function', params: 'format, t=None', sig: 'def time.strftime(format: str, t: tuple = None) -> str', desc: 'Форматирует время в строку по шаблону `format`.' },
        monotonic: { name: 'monotonic', kind: 'function', params: '', sig: 'def time.monotonic() -> float', desc: 'Возвращает значение монотонных часов в секундах.' }
    },
    abc: {
        ABC: { name: 'ABC', kind: 'class', params: '', sig: 'class abc.ABC', desc: 'Базовый класс для создания абстрактных классов.' },
        abstractmethod: { name: 'abstractmethod', kind: 'function', params: 'funcobj', sig: '@abc.abstractmethod', desc: 'Декоратор, объявляющий абстрактный метод.' }
    },
    color: Object.assign(
        {
            set: { name: 'set', kind: 'function', params: 'fg, bg=0', sig: 'def color.set(fg: int, bg: int = 0) -> None', desc: 'Устанавливает текущий цвет текста и фона.' },
            reset: { name: 'reset', kind: 'function', params: '', sig: 'def color.reset() -> None', desc: 'Сбрасывает цвет текста к стандартному белому на чёрном фоне.' }
        },
        Object.fromEntries(
            ['BLACK', 'BLUE', 'GREEN', 'CYAN', 'RED', 'MAGENTA', 'BROWN', 'LIGHT_GRAY', 'DARK_GRAY', 'LIGHT_BLUE', 'LIGHT_GREEN', 'LIGHT_CYAN', 'LIGHT_RED', 'LIGHT_MAGENTA', 'YELLOW', 'WHITE', 'RESET'].map((c, i) => [
                c,
                { name: c, kind: 'constant', type: 'int', sig: `(constant) color.${c}: int = ${i}`, desc: `Константа цвета VGA \`color.${c}\`.` }
            ])
        )
    ),
    keyb: Object.assign(
        {
            read_key: { name: 'read_key', kind: 'function', params: '', sig: 'def keyb.read_key() -> int', desc: 'Ожидает нажатия клавиши и возвращает 16-битный код BIOS.' },
            check_key: { name: 'check_key', kind: 'function', params: '', sig: 'def keyb.check_key() -> int', desc: 'Неблокирующая проверка нажатой клавиши в буфере.' },
            ctrl: { name: 'ctrl', kind: 'function', params: '', sig: 'def keyb.ctrl() -> int', desc: 'Возвращает 1, если зажата клавиша Ctrl.' },
            shift: { name: 'shift', kind: 'function', params: '', sig: 'def keyb.shift() -> int', desc: 'Возвращает 1, если зажата клавиша Shift.' },
            alt: { name: 'alt', kind: 'function', params: '', sig: 'def keyb.alt() -> int', desc: 'Возвращает 1, если зажата клавиша Alt.' }
        },
        Object.fromEntries(
            ['ENTER', 'ESC', 'SPACE', 'BACKSPACE', 'TAB', 'CTRL_BACKSPACE', 'UP', 'DOWN', 'LEFT', 'RIGHT', 'CTRL_LEFT', 'CTRL_RIGHT', 'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'F7', 'F8', 'F9', 'F10', 'HOME', 'END', 'PAGE_UP', 'PAGE_DOWN', 'DELETE', 'DEL', 'INSERT', 'CTRL_S', 'CTRL_R', 'CTRL_Q', 'CTRL_C', 'CTRL_V', 'W', 'A', 'S', 'D', 'Q', 'E', 'C'].map(k => [
                k,
                { name: k, kind: 'constant', type: 'int', sig: `(constant) keyb.${k}: int`, desc: `Константа клавиши \`keyb.${k}\`.` }
            ])
        )
    ),
    cpu: {
        cpuid: { name: 'cpuid', kind: 'function', params: '', sig: 'def cpu.cpuid() -> str', desc: 'Возвращает строку идентификатора производителя процессора (12 байт CPUID).' },
        inb: { name: 'inb', kind: 'function', params: 'port: int', sig: 'def cpu.inb(port: int) -> int', desc: 'Считывает 8-битный байт из аппаратного порта ввода-вывода x86 (IN AL, DX).' },
        outb: { name: 'outb', kind: 'function', params: 'port: int, val: int', sig: 'def cpu.outb(port: int, val: int) -> None', desc: 'Записывает 8-битный байт в аппаратный порт ввода-вывода x86 (OUT DX, AL).' },
        inw: { name: 'inw', kind: 'function', params: 'port: int', sig: 'def cpu.inw(port: int) -> int', desc: 'Считывает 16-битное слово из аппаратного порта ввода-вывода x86 (IN AX, DX).' },
        outw: { name: 'outw', kind: 'function', params: 'port: int, val: int', sig: 'def cpu.outw(port: int, val: int) -> None', desc: 'Записывает 16-битное слово в аппаратный порт ввода-вывода x86 (OUT DX, AX).' },
        out32: { name: 'out32', kind: 'function', params: 'port: int, lo16: int, hi16: int', sig: 'def cpu.out32(port: int, lo16: int, hi16: int) -> None', desc: 'Записывает 32-битное двойное слово (hi16:lo16) в аппаратный порт x86 (OUT DX, EAX).' },
        in32_lo: { name: 'in32_lo', kind: 'function', params: 'port: int', sig: 'def cpu.in32_lo(port: int) -> int', desc: 'Читает 32-битное двойное слово из порта x86 (IN EAX, DX), возвращает младшие 16 бит и сохраняет старшие.' },
        in32_hi: { name: 'in32_hi', kind: 'function', params: '', sig: 'def cpu.in32_hi() -> int', desc: 'Возвращает старшие 16 бит последнего 32-битного чтения порта (cpu.in32_lo).' },
        io_wait: { name: 'io_wait', kind: 'function', params: '', sig: 'def cpu.io_wait() -> None', desc: 'Выполняет короткую аппаратную задержку шины ввода-вывода (OUT 0x80, AL).' },
        cli: { name: 'cli', kind: 'function', params: '', sig: 'def cpu.cli() -> None', desc: 'Запрещает аппаратные прерывания (CLI).' },
        sti: { name: 'sti', kind: 'function', params: '', sig: 'def cpu.sti() -> None', desc: 'Разрешает аппаратные прерывания (STI).' },
        hlt: { name: 'hlt', kind: 'function', params: '', sig: 'def cpu.hlt() -> None', desc: 'Выполняет инструкцию процессора HLT.' },
        nop: { name: 'nop', kind: 'function', params: '', sig: 'def cpu.nop() -> None', desc: 'Выполняет пустую инструкцию процессора (NOP).' },
        pause: { name: 'pause', kind: 'function', params: '', sig: 'def cpu.pause() -> None', desc: 'Подсказка процессору для циклов спин-блокировок (PAUSE).' },
        idle: { name: 'idle', kind: 'function', params: '', sig: 'def cpu.idle() -> None', desc: 'Переводит процессор в режим ожидания прерывания (HLT).' },
        sleep: { name: 'sleep', kind: 'function', params: 'ticks=1', sig: 'def cpu.sleep(ticks: int = 1) -> None', desc: 'Приостанавливает выполнение на заданное число тиков системного таймера BIOS (по ~55 мс на тик).', parsedParams: [{ name: 'ticks: int = 1', doc: 'Количество тиков таймера для ожидания (18.2 тика в секунду).' }], returns: 'None', example: 'cpu.sleep(18)  # Пауза ~1 секунда' },
        irq_save: { name: 'irq_save', kind: 'function', params: '', sig: 'def cpu.irq_save() -> int', desc: 'Сохраняет регистр флагов FLAGS и запрещает прерывания (PUSHF + CLI).' },
        irq_restore: { name: 'irq_restore', kind: 'function', params: 'flags: int', sig: 'def cpu.irq_restore(flags: int) -> None', desc: 'Восстанавливает регистр флагов FLAGS (POPF).' },
        cs: { name: 'cs', kind: 'function', params: '', sig: 'def cpu.cs() -> int', desc: 'Возвращает текущее значение сегментного регистра CS.' },
        get_cs: { name: 'get_cs', kind: 'function', params: '', sig: 'def cpu.get_cs() -> int', desc: 'Возвращает текущее значение сегментного регистра CS.' },
        ds: { name: 'ds', kind: 'function', params: '', sig: 'def cpu.ds() -> int', desc: 'Возвращает текущее значение сегментного регистра DS.' },
        get_ds: { name: 'get_ds', kind: 'function', params: '', sig: 'def cpu.get_ds() -> int', desc: 'Возвращает текущее значение сегментного регистра DS.' },
        es: { name: 'es', kind: 'function', params: '', sig: 'def cpu.es() -> int', desc: 'Возвращает текущее значение сегментного регистра ES.' },
        get_es: { name: 'get_es', kind: 'function', params: '', sig: 'def cpu.get_es() -> int', desc: 'Возвращает текущее значение сегментного регистра ES.' },
        ss: { name: 'ss', kind: 'function', params: '', sig: 'def cpu.ss() -> int', desc: 'Возвращает текущее значение сегментного регистра стека SS.' },
        get_ss: { name: 'get_ss', kind: 'function', params: '', sig: 'def cpu.get_ss() -> int', desc: 'Возвращает текущее значение сегментного регистра стека SS.' },
        sp: { name: 'sp', kind: 'function', params: '', sig: 'def cpu.sp() -> int', desc: 'Возвращает текущее значение указателя вершины стека SP.' },
        get_sp: { name: 'get_sp', kind: 'function', params: '', sig: 'def cpu.get_sp() -> int', desc: 'Возвращает текущее значение указателя вершины стека SP.' },
        bp: { name: 'bp', kind: 'function', params: '', sig: 'def cpu.bp() -> int', desc: 'Возвращает текущее значение указателя кадра стека BP.' },
        get_bp: { name: 'get_bp', kind: 'function', params: '', sig: 'def cpu.get_bp() -> int', desc: 'Возвращает текущее значение указателя кадра стека BP.' },
        flags: { name: 'flags', kind: 'function', params: '', sig: 'def cpu.flags() -> int', desc: 'Возвращает текущее 16-битное значение регистра флагов FLAGS.' },
        get_flags: { name: 'get_flags', kind: 'function', params: '', sig: 'def cpu.get_flags() -> int', desc: 'Возвращает текущее 16-битное значение регистра флагов FLAGS.' },
        set_ds: { name: 'set_ds', kind: 'function', params: 'seg: int', sig: 'def cpu.set_ds(seg: int) -> None', desc: 'Устанавливает значение сегментного регистра DS.' },
        set_es: { name: 'set_es', kind: 'function', params: 'seg: int', sig: 'def cpu.set_es(seg: int) -> None', desc: 'Устанавливает значение сегментного регистра ES.' },
        set_ss: { name: 'set_ss', kind: 'function', params: 'seg: int, sp: int = ...', sig: 'def cpu.set_ss(seg: int, sp: int = ...) -> None', desc: 'Устанавливает сегмент стека SS (и при передаче второго аргумента — указатель вершины стека SP).' },
        set_sp: { name: 'set_sp', kind: 'function', params: 'sp: int', sig: 'def cpu.set_sp(sp: int) -> None', desc: 'Устанавливает 16-битный указатель вершины стека SP (MOV SP, sp).' },
        reboot: { name: 'reboot', kind: 'function', params: '', sig: 'def cpu.reboot() -> None', desc: 'Выполняет аппаратную перезагрузку системы через контроллер 8042 (порт 0x64).' },
        rdtsc_lo: { name: 'rdtsc_lo', kind: 'function', params: '', sig: 'def cpu.rdtsc_lo() -> int', desc: 'Возвращает младшие 16 бит счётчика тактов процессора RDTSC.' },
        rdtsc_hi: { name: 'rdtsc_hi', kind: 'function', params: '', sig: 'def cpu.rdtsc_hi() -> int', desc: 'Возвращает биты 16..31 счётчика тактов процессора RDTSC.' },
        hl: { name: 'hl', kind: 'function', params: 'hi: int, lo: int', sig: 'def cpu.hl(hi: int, lo: int) -> int', desc: 'Упаковывает старший (hi) и младший (lo) байты в 16-битное слово.' },
        lo: { name: 'lo', kind: 'function', params: 'val: int', sig: 'def cpu.lo(val: int) -> int', desc: 'Извлекает младший байт (0..255) из 16-битного слова.' },
        hi: { name: 'hi', kind: 'function', params: 'val: int', sig: 'def cpu.hi(val: int) -> int', desc: 'Извлекает старший байт (0..255) из 16-битного слова.' },
        bswap16: { name: 'bswap16', kind: 'function', params: 'val: int', sig: 'def cpu.bswap16(val: int) -> int', desc: 'Меняет местами старший и младший байты 16-битного слова (Big/Little Endian).' },
        shr: { name: 'shr', kind: 'function', params: 'val: int, bits: int', sig: 'def cpu.shr(val: int, bits: int) -> int', desc: 'Логический беззнаковый сдвиг 16-битного значения вправо на bits бит.' },
        shl: { name: 'shl', kind: 'function', params: 'val: int, bits: int', sig: 'def cpu.shl(val: int, bits: int) -> int', desc: 'Логический сдвиг 16-битного значения влево на bits бит.' },
        udiv: { name: 'udiv', kind: 'function', params: 'a: int, b: int', sig: 'def cpu.udiv(a: int, b: int) -> int', desc: 'Беззнаковое целочисленное 16-битное деление (a // b).' },
        umod: { name: 'umod', kind: 'function', params: 'a: int, b: int', sig: 'def cpu.umod(a: int, b: int) -> int', desc: 'Остаток от беззнакового 16-битного деления (a % b).' },
        ult: { name: 'ult', kind: 'function', params: 'a: int, b: int', sig: 'def cpu.ult(a: int, b: int) -> int', desc: 'Беззнаковое сравнение «меньше» (a < b).' },
        ugt: { name: 'ugt', kind: 'function', params: 'a: int, b: int', sig: 'def cpu.ugt(a: int, b: int) -> int', desc: 'Беззнаковое сравнение «больше» (a > b).' },
        ule: { name: 'ule', kind: 'function', params: 'a: int, b: int', sig: 'def cpu.ule(a: int, b: int) -> int', desc: 'Беззнаковое сравнение «меньше или равно» (a <= b).' },
        uge: { name: 'uge', kind: 'function', params: 'a: int, b: int', sig: 'def cpu.uge(a: int, b: int) -> int', desc: 'Беззнаковое сравнение «больше или равно» (a >= b).' },
        far_call: { name: 'far_call', kind: 'function', params: 'seg: int, off: int, arg_ax: int = 0, arg_bx: int = 0', sig: 'def cpu.far_call(seg: int, off: int, arg_ax: int = 0, arg_bx: int = 0) -> int', desc: 'Межсегментный вызов процедуры.' },
        init_iret_frame: { name: 'init_iret_frame', kind: 'function', params: 'seg: int, sp: int, ip: int, flags: int = 0x0202', sig: 'def cpu.init_iret_frame(seg: int, sp: int, ip: int, flags: int = 0x0202) -> int', desc: 'Инициализирует 12-словный IRET-фрейм задачи на стеке.' },
        switch_task: { name: 'switch_task', kind: 'function', params: 'new_ss: int, new_sp: int', sig: 'def cpu.switch_task(new_ss: int, new_sp: int) -> None', desc: 'Переключает контекст стека на новую задачу.' },
        func_addr: { name: 'func_addr', kind: 'function', params: 'fn', sig: 'def cpu.func_addr(fn) -> int', desc: 'Возвращает адрес (смещение) функции в сегменте кода.' },
        lgdt: { name: 'lgdt', kind: 'function', params: 'limit: int, base_lo: int, base_hi: int = 0', sig: 'def cpu.lgdt(limit: int, base_lo: int, base_hi: int = 0) -> None', desc: 'Загружает регистр глобальной таблицы дескрипторов GDTR.' },
        lidt: { name: 'lidt', kind: 'function', params: 'limit: int, base_lo: int, base_hi: int = 0', sig: 'def cpu.lidt(limit: int, base_lo: int, base_hi: int = 0) -> None', desc: 'Загружает регистр таблицы дескрипторов прерываний IDTR.' },
        cr0_read: { name: 'cr0_read', kind: 'function', params: '', sig: 'def cpu.cr0_read() -> int', desc: 'Читает младшие 16 бит управляющего регистра CR0.' },
        cr0_write: { name: 'cr0_write', kind: 'function', params: 'val: int', sig: 'def cpu.cr0_write(val: int) -> None', desc: 'Записывает младшие 16 бит управляющего регистра CR0.' },
        org: { name: 'org', kind: 'function', params: 'addr: int', sig: 'def cpu.org(addr: int) -> None', desc: 'Задаёт базовое смещение бинарного образа ([ORG addr]) без стандартного заголовка ядра (например, 0x7C00 для загрузчика MBR).' },
        set_ss: { name: 'set_ss', kind: 'function', params: 'seg: int, sp: int', sig: 'def cpu.set_ss(seg: int, sp: int) -> None', desc: 'Устанавливает сегмент стека SS и указатель вершины стека SP.' },
        far_jmp: { name: 'far_jmp', kind: 'function', params: 'seg: int, off: int', sig: 'def cpu.far_jmp(seg: int, off: int) -> None', desc: 'Выполняет прямой межсегментный переход (JMP seg:off) для передачи управления ядру.' },
        pad_to: { name: 'pad_to', kind: 'function', params: 'offset: int, fill: int = 0', sig: 'def cpu.pad_to(offset: int, fill: int = 0) -> None', desc: 'Выравнивает бинарный образ до смещения offset байтом fill (times offset - ($ - $$) db fill).' },
        db8: { name: 'db8', kind: 'function', params: 'val: int', sig: 'def cpu.db8(val: int) -> None', desc: 'Записывает сырой байт (db val) в бинарный образ.' },
        db16: { name: 'db16', kind: 'function', params: 'val: int', sig: 'def cpu.db16(val: int) -> None', desc: 'Записывает сырое 16-битное слово (dw val) в бинарный образ (например, 0xAA55 для сигнатуры MBR).' }
    },
    mem: {
        read8: { name: 'read8', kind: 'function', params: 'seg: int, off: int', sig: 'def mem.read8(seg: int, off: int) -> int', desc: 'Считывает 1 байт (uint8) из физической памяти по адресу seg:off.' },
        peek8: { name: 'peek8', kind: 'function', params: 'seg: int, off: int', sig: 'def mem.peek8(seg: int, off: int) -> int', desc: 'Считывает 1 байт (uint8) из физической памяти по адресу seg:off.' },
        write8: { name: 'write8', kind: 'function', params: 'seg: int, off: int, val: int', sig: 'def mem.write8(seg: int, off: int, val: int) -> None', desc: 'Записывает 1 байт (uint8) в физическую память по адресу seg:off.' },
        poke8: { name: 'poke8', kind: 'function', params: 'seg: int, off: int, val: int', sig: 'def mem.poke8(seg: int, off: int, val: int) -> None', desc: 'Записывает 1 байт (uint8) в физическую память по адресу seg:off.' },
        read16: { name: 'read16', kind: 'function', params: 'seg: int, off: int', sig: 'def mem.read16(seg: int, off: int) -> int', desc: 'Считывает 16-битное слово (uint16) из физической памяти по адресу seg:off.' },
        peek16: { name: 'peek16', kind: 'function', params: 'seg: int, off: int', sig: 'def mem.peek16(seg: int, off: int) -> int', desc: 'Считывает 16-битное слово (uint16) из физической памяти по адресу seg:off.' },
        write16: { name: 'write16', kind: 'function', params: 'seg: int, off: int, val: int', sig: 'def mem.write16(seg: int, off: int, val: int) -> None', desc: 'Записывает 16-битное слово (uint16) в физическую память по адресу seg:off.' },
        poke16: { name: 'poke16', kind: 'function', params: 'seg: int, off: int, val: int', sig: 'def mem.poke16(seg: int, off: int, val: int) -> None', desc: 'Записывает 16-битное слово (uint16) в физическую память по адресу seg:off.' },
        xchg8: { name: 'xchg8', kind: 'function', params: 'seg: int, off: int, val: int', sig: 'def mem.xchg8(seg: int, off: int, val: int) -> int', desc: 'Атомарно обменивает 8-битное значение с ячейкой памяти seg:off и возвращает старое значение.' },
        xchg16: { name: 'xchg16', kind: 'function', params: 'seg: int, off: int, val: int', sig: 'def mem.xchg16(seg: int, off: int, val: int) -> int', desc: 'Атомарно обменивает 16-битное слово с ячейкой памяти seg:off и возвращает старое значение.' },
        addr: { name: 'addr', kind: 'function', params: 'obj', sig: 'def mem.addr(obj) -> int', desc: 'Возвращает 16-битное смещение (offset) переменной, массива, объекта или строки в сегменте DS.' },
        copy: { name: 'copy', kind: 'function', params: 'dst_seg: int, dst_off: int, src_seg: int, src_off: int, count: int', sig: 'def mem.copy(dst_seg: int, dst_off: int, src_seg: int, src_off: int, count: int) -> None', desc: 'Копирует блок из count байт из src_seg:src_off в dst_seg:dst_off.' },
        fill: { name: 'fill', kind: 'function', params: 'seg: int, off: int, val: int, count: int', sig: 'def mem.fill(seg: int, off: int, val: int, count: int) -> None', desc: 'Заполняет блок памяти seg:off длиной count байт значением val.' },
        fill16: { name: 'fill16', kind: 'function', params: 'seg: int, off: int, word_val: int, word_count: int', sig: 'def mem.fill16(seg: int, off: int, word_val: int, word_count: int) -> None', desc: 'Заполняет память seg:off 16-битными словами word_val в количестве word_count (REP STOSW).' },
        compare: { name: 'compare', kind: 'function', params: 'seg1: int, off1: int, seg2: int, off2: int, count: int', sig: 'def mem.compare(seg1: int, off1: int, seg2: int, off2: int, count: int) -> int', desc: 'Сравнивает два участка памяти seg1:off1 и seg2:off2 длиной count байт (1 при равенстве, иначе 0).' },
        find8: { name: 'find8', kind: 'function', params: 'seg: int, off: int, val: int, count: int', sig: 'def mem.find8(seg: int, off: int, val: int, count: int) -> int', desc: 'Ищет байт val в блоке seg:off длиной count и возвращает смещение найденного байта или 0xFFFF.' },
        read_str: { name: 'read_str', kind: 'function', params: 'seg: int, off: int, max_len: int = 64', sig: 'def mem.read_str(seg: int, off: int, max_len: int = 64) -> str', desc: 'Считывает ASCIIZ-строку из физической памяти seg:off до нулевого байта или max_len символов.' },
        write_str: { name: 'write_str', kind: 'function', params: 'seg: int, off: int, s: str', sig: 'def mem.write_str(seg: int, off: int, s: str) -> int', desc: 'Записывает ASCIIZ-строку s по адресу seg:off и возвращает длину записанной строки.' }
    },
    irq: {
        int86: { name: 'int86', kind: 'function', params: 'vec: int, ax: int = 0, bx: int = 0, cx: int = 0, dx: int = 0', sig: 'def irq.int86(vec: int, ax: int = 0, bx: int = 0, cx: int = 0, dx: int = 0) -> int', desc: 'Вызывает программное прерывание x86 (INT vec) с передачей регистров AX, BX, CX, DX и возвращает AX.' },
        int86x: { name: 'int86x', kind: 'function', params: 'vec: int, ax: int, bx: int, cx: int, dx: int, es: int, di: int = 0', sig: 'def irq.int86x(vec: int, ax: int, bx: int, cx: int, dx: int, es: int, di: int = 0) -> int', desc: 'Вызывает программное прерывание x86 (INT vec) с установкой сегментного регистра ES и DI.' },
        ax: { name: 'ax', kind: 'function', params: '', sig: 'def irq.ax() -> int', desc: 'Возвращает выходное значение регистра AX после прерывания или входа в ISR.' },
        bx: { name: 'bx', kind: 'function', params: '', sig: 'def irq.bx() -> int', desc: 'Возвращает выходное значение регистра BX после прерывания или входа в ISR.' },
        cx: { name: 'cx', kind: 'function', params: '', sig: 'def irq.cx() -> int', desc: 'Возвращает выходное значение регистра CX после прерывания или входа в ISR.' },
        dx: { name: 'dx', kind: 'function', params: '', sig: 'def irq.dx() -> int', desc: 'Возвращает выходное значение регистра DX после прерывания или входа в ISR.' },
        si: { name: 'si', kind: 'function', params: '', sig: 'def irq.si() -> int', desc: 'Возвращает выходное значение регистра SI после прерывания.' },
        di: { name: 'di', kind: 'function', params: '', sig: 'def irq.di() -> int', desc: 'Возвращает выходное значение регистра DI после прерывания.' },
        es: { name: 'es', kind: 'function', params: '', sig: 'def irq.es() -> int', desc: 'Возвращает выходное значение сегментного регистра ES после прерывания.' },
        flags: { name: 'flags', kind: 'function', params: '', sig: 'def irq.flags() -> int', desc: 'Возвращает регистр флагов FLAGS после вызова прерывания.' },
        cf: { name: 'cf', kind: 'function', params: '', sig: 'def irq.cf() -> int', desc: 'Возвращает флаг переноса CF (1 или 0) после вызова прерывания.' },
        zf: { name: 'zf', kind: 'function', params: '', sig: 'def irq.zf() -> int', desc: 'Возвращает флаг нуля ZF (1 или 0) после вызова прерывания.' },
        get_vector_off: { name: 'get_vector_off', kind: 'function', params: 'vec: int', sig: 'def irq.get_vector_off(vec: int) -> int', desc: 'Читает 16-битное смещение обработчика вектора vec из таблицы IVT (0000:vec*4).' },
        get_vector_seg: { name: 'get_vector_seg', kind: 'function', params: 'vec: int', sig: 'def irq.get_vector_seg(vec: int) -> int', desc: 'Читает 16-битный сегмент обработчика вектора vec из таблицы IVT (0000:vec*4+2).' },
        set_vector: { name: 'set_vector', kind: 'function', params: 'vec: int, seg: int, off: int', sig: 'def irq.set_vector(vec: int, seg: int, off: int) -> None', desc: 'Атомарно записывает пару seg:off в таблицу векторов прерываний IVT для вектора vec.' },
        install: { name: 'install', kind: 'function', params: 'vec: int, handler_fn', sig: 'def irq.install(vec: int, handler_fn) -> None', desc: 'Устанавливает функцию с декоратором @irq.handler в таблицу IVT по номеру вектора vec.' },
        caller_cs: { name: 'caller_cs', kind: 'function', params: '', sig: 'def irq.caller_cs() -> int', desc: 'Возвращает сегмент кода CS прерванной программы внутри @irq.handler.' },
        caller_ds: { name: 'caller_ds', kind: 'function', params: '', sig: 'def irq.caller_ds() -> int', desc: 'Возвращает сегмент данных DS прерванной программы внутри @irq.handler.' },
        caller_es: { name: 'caller_es', kind: 'function', params: '', sig: 'def irq.caller_es() -> int', desc: 'Возвращает сегмент ES прерванной программы внутри @irq.handler.' },
        caller_ss: { name: 'caller_ss', kind: 'function', params: '', sig: 'def irq.caller_ss() -> int', desc: 'Возвращает сегмент стека SS прерванной программы внутри @irq.handler.' },
        caller_sp: { name: 'caller_sp', kind: 'function', params: '', sig: 'def irq.caller_sp() -> int', desc: 'Возвращает указатель стека SP прерванной программы внутри @irq.handler.' },
        set_return_regs: { name: 'set_return_regs', kind: 'function', params: 'ax: int, bx: int = 0, cx: int = 0, dx: int = 0', sig: 'def irq.set_return_regs(ax: int, bx: int = 0, cx: int = 0, dx: int = 0) -> None', desc: 'Модифицирует сохранённые в стеке ISR регистры AX, BX, CX, DX для возврата значений вызывающему коду.' },
        set_return_stack: { name: 'set_return_stack', kind: 'function', params: 'ss: int, sp: int', sig: 'def irq.set_return_stack(ss: int, sp: int) -> None', desc: 'Переключает стек возврата из прерывания (SS:SP) перед выполнением IRET (вытесняющая многозадачность).' },
        eoi: { name: 'eoi', kind: 'function', params: 'irq_line: int = 0', sig: 'def irq.eoi(irq_line: int = 0) -> None', desc: 'Отправляет команду End-Of-Interrupt (0x20) контроллеру прерываний 8259A PIC (ведущему и ведомому при irq_line >= 8).' },
        handler: { name: 'handler', kind: 'function', params: 'vec: int = ...', sig: '@irq.handler(vec: int = ...)', desc: 'Декоратор обработчика аппаратного или программного прерывания ISR (генерирует IRET-кадр).' }
    }
};

function getWorkspaceModuleSearchDirs(currentDocument) {
    const docDir = currentDocument && currentDocument.fileName ? path.dirname(currentDocument.fileName) : '';
    const searchDirs = [];
    const seen = new Set();
    const addDir = (d) => {
        if (d && !seen.has(d)) {
            seen.add(d);
            searchDirs.push(d);
        }
    };
    if (docDir) {
        addDir(docDir);
        addDir(path.dirname(docDir));
    }
    for (const root of findTensorLangRoots()) {
        addDir(root);
        addDir(path.join(root, 'tensorlang', 'stdlib'));
        addDir(path.join(root, 'tensorlang', 'stdlib', 'bios'));
        addDir(path.join(root, 'lama_os'));
        addDir(path.join(root, 'lama_os', 'programs'));
        addDir(path.join(root, 'lama_os', 'programs', 'lib'));
        addDir(path.join(root, 'lama_os', 'programs', 'test'));
        addDir(path.join(root, 'programs'));
    }
    return searchDirs;
}

function extractDetailsFromSourceText(text, sourceLabel) {
    const details = new Map();
    const lines = text.split(/\r?\n/);
    for (let idx = 0; idx < lines.length; idx++) {
        const raw = lines[idx];
        const trimmed = raw.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;

        const defM = raw.match(/^def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\)/);
        if (defM) {
            const fnName = defM[1];
            const fnParams = (defM[2] || '').trim();
            const preLines = [];
            for (let k = idx - 1; k >= 0; k--) {
                const pTrim = lines[k].trim();
                if (pTrim.startsWith('#')) {
                    preLines.unshift(lines[k]);
                } else if (pTrim.startsWith('@')) {
                    continue;
                } else {
                    break;
                }
            }
            const parsedDoc = parseDocCommentOrDocstring(preLines.join('\n'), '', fnName, fnParams);
            let inferredRetType = 'None';
            if (parsedDoc.returns) {
                const rtMatch = parsedDoc.returns.match(/^([a-zA-Z_][\w.\[\], |]*)/);
                if (rtMatch) inferredRetType = rtMatch[1].trim();
            }
            details.set(fnName, {
                name: fnName,
                kind: 'function',
                params: fnParams,
                line: idx + 1,
                sig: parsedDoc.sig ? `def ${parsedDoc.sig}` : `def ${fnName}(${fnParams}) -> ${inferredRetType}`,
                desc: parsedDoc.desc || `Функция \`${fnName}\` модуля \`${sourceLabel.replace(/\.(tns|py)$/, '')}\`.`,
                parsedParams: parsedDoc.params || [],
                returns: parsedDoc.returns || 'None — ничего не возвращает (процедура).',
                example: parsedDoc.example || ''
            });
            continue;
        }

        const clsM = raw.match(/^class\s+([a-zA-Z_]\w*)(?:\s*\(([^)]*)\))?/);
        if (clsM) {
            const clsName = clsM[1];
            const bases = (clsM[2] || '').trim();
            const baseSuffix = bases ? `(${bases})` : '';
            details.set(clsName, {
                name: clsName,
                kind: 'class',
                params: '',
                line: idx + 1,
                sig: `class ${clsName}${baseSuffix}`,
                desc: `Класс \`${clsName}\` из модуля \`${sourceLabel}\` (строка ${idx + 1}):\n\`\`\`python\n${trimmed}\n\`\`\``
            });
            continue;
        }

        const fromM = raw.split('#')[0].trim().match(/^from\s+([a-zA-Z_][\w.]*)\s+import\s+(.+)$/);
        if (fromM) {
            const srcMod = fromM[1];
            const itemsStr = fromM[2].trim().replace(/^\(|\)$/g, '');
            if (itemsStr !== '*') {
                for (const rawItem of itemsStr.split(',')) {
                    const im = rawItem.trim().match(/^([a-zA-Z_]\w*)(?:\s+as\s+([a-zA-Z_]\w*))?$/);
                    if (im) {
                        const origName = im[1];
                        const localName = im[2] || origName;
                        if (!details.has(localName)) {
                            details.set(localName, {
                                name: localName,
                                kind: 'function',
                                params: '',
                                line: idx + 1,
                                sig: `${localName} (imported from ${srcMod})`,
                                desc: `Символ \`${localName}\`, реэкспортированный из модуля \`${srcMod}\` в \`${sourceLabel}\` (строка ${idx + 1}).`
                            });
                        }
                    }
                }
            }
            continue;
        }

        const multiM = raw.match(/^([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)+)\s*=\s*(.+)$/);
        if (multiM) {
            const rhs = multiM[2].trim();
            for (const rawV of multiM[1].split(',')) {
                const vName = rawV.trim();
                if (/^[a-zA-Z_]\w*$/.test(vName) && !KEYWORDS.has(vName)) {
                    const isConst = /^[A-Z][A-Z0-9_]*$/.test(vName);
                    details.set(vName, {
                        name: vName,
                        kind: isConst ? 'constant' : 'variable',
                        type: 'any',
                        value: rhs,
                        line: idx + 1,
                        sig: `(${isConst ? 'constant' : 'variable'}) ${vName} = ${rhs}`,
                        desc: `Переменная \`${vName}\` из модуля \`${sourceLabel}\` (строка ${idx + 1}):\n\`\`\`python\n${trimmed}\n\`\`\``
                    });
                }
            }
            continue;
        }

        const assignM = raw.match(/^([a-zA-Z_]\w*)\s*(?::\s*([a-zA-Z_][\w.\[\], |]*)\s*)?=\s*(.+)$/);
        if (assignM) {
            const vName = assignM[1];
            const annType = (assignM[2] || '').trim();
            const rhs = (assignM[3] || '').trim();
            if (KEYWORDS.has(vName)) continue;
            const lamM = rhs.match(/^\(*\s*lambda(?:\s+([^:]*))?:/);
            if (lamM) {
                const lParams = (lamM[1] || '').trim();
                details.set(vName, {
                    name: vName,
                    kind: 'function',
                    params: lParams,
                    line: idx + 1,
                    sig: `def ${vName}(${lParams}) -> any`,
                    desc: `Lambda-функция \`${vName}\` из модуля \`${sourceLabel}\` (строка ${idx + 1}):\n\`\`\`python\n${trimmed}\n\`\`\``
                });
            } else {
                const hashPos = rhs.indexOf('#');
                const cleanRhs = (hashPos !== -1 ? rhs.slice(0, hashPos) : rhs).trim();
                const inlineComment = hashPos !== -1 ? rhs.slice(hashPos + 1).trim() : '';
                let preComment = '';
                if (idx > 0 && lines[idx - 1].trim().startsWith('#')) {
                    const pc = lines[idx - 1].trim().replace(/^#+\s*/, '');
                    if (!pc.startsWith('=====')) preComment = pc;
                }
                const vType = annType || inferType(cleanRhs);
                const isConst = /^[A-Z][A-Z0-9_]*$/.test(vName);
                const rhsPreview = cleanRhs.length > 60 ? cleanRhs.slice(0, 57) + '...' : cleanRhs;
                const modTitle = sourceLabel.replace(/\.(tns|py)$/, '');
                const customDesc = inlineComment || preComment || (isConst
                    ? `Константа \`${vName}\` = \`${rhsPreview}\` стандартного модуля \`${modTitle}\`.`
                    : `Переменная \`${vName}\` = \`${rhsPreview}\` модуля \`${modTitle}\`.`);
                details.set(vName, {
                    name: vName,
                    kind: isConst ? 'constant' : 'variable',
                    type: vType,
                    value: rhsPreview,
                    line: idx + 1,
                    sig: `(${isConst ? 'constant' : 'variable'}) ${vName}: ${vType} = ${rhsPreview}`,
                    desc: customDesc,
                    returns: `${vType} (${rhsPreview})`
                });
            }
        }
    }
    return details;
}

function parseDocumentImports(document) {
    const moduleAliases = new Map();
    const fromImports = new Map();
    const starImports = new Set();
    if (!document) return { moduleAliases, fromImports, starImports };
    const lineCount = document.lineCount;
    for (let i = 0; i < lineCount; i++) {
        const raw = document.lineAt(i).text;
        const hashIdx = raw.indexOf('#');
        const clean = (hashIdx !== -1 ? raw.slice(0, hashIdx) : raw).trim();
        if (!clean) continue;
        const impM = clean.match(/^import\s+(.+)/);
        if (impM) {
            for (const part of impM[1].split(',')) {
                const asParts = part.trim().split(/\s+as\s+/);
                const modName = asParts[0] ? asParts[0].trim().split(/\s+/)[0] : '';
                const alias = asParts[1] ? asParts[1].trim().split(/\s+/)[0] : modName;
                if (modName && alias) {
                    moduleAliases.set(alias, modName);
                    const rootMod = modName.split('.')[0];
                    if (!asParts[1] && rootMod) {
                        moduleAliases.set(rootMod, rootMod);
                    }
                }
            }
            continue;
        }
        const fromM = clean.match(/^from\s+([a-zA-Z_.][\w.]*)\s+import\s+(.+)/);
        if (fromM) {
            const modName = fromM[1].replace(/^\.+/, '');
            const imps = fromM[2].trim().replace(/^\(|\)$/g, '').trim();
            if (imps === '*') {
                if (modName) starImports.add(modName);
            } else {
                for (const item of imps.split(',')) {
                    const asParts = item.trim().split(/\s+as\s+/);
                    const origName = asParts[0] ? asParts[0].trim().split(/\s+/)[0] : '';
                    const localName = asParts[1] ? asParts[1].trim().split(/\s+/)[0] : origName;
                    if (origName && localName) {
                        fromImports.set(localName, { modName, origName });
                    }
                }
            }
        }
    }
    return { moduleAliases, fromImports, starImports };
}

function getModuleSymbolDetails(modName, currentDocument) {
    const result = new Map();
    if (!modName) return result;
    const cleanMod = modName.replace(/^\.+/, '');
    const shortMod = cleanMod.includes('.') ? cleanMod.split('.').pop() : cleanMod;

    // 1. Virtual / stdlib module symbols
    for (const key of [cleanMod, shortMod]) {
        const virt = BUILTIN_VIRTUAL_MODULE_SYMBOLS[key];
        if (virt) {
            for (const [symName, symInfo] of Object.entries(virt)) {
                result.set(symName, symInfo);
            }
        }
    }

    // 2. Check open textDocuments in VS Code first (live unsaved buffers)
    if (vscode.workspace && vscode.workspace.textDocuments) {
        for (const doc of vscode.workspace.textDocuments) {
            const base = path.basename(doc.fileName, path.extname(doc.fileName));
            if (base === shortMod || base === cleanMod) {
                const liveMap = extractDetailsFromSourceText(doc.getText(), path.basename(doc.fileName));
                for (const [symName, symInfo] of liveMap) {
                    result.set(symName, symInfo);
                }
            }
        }
    }

    // 3. Check files in the same directory or workspace roots
    const searchDirs = getWorkspaceModuleSearchDirs(currentDocument);
    const modRel = cleanMod.replace(/\./g, path.sep);
    for (const dir of searchDirs) {
        for (const ext of ['.py', '.tns']) {
            for (const sub of [modRel + ext, shortMod + ext]) {
                const cand = path.join(dir, sub);
                if (fs.existsSync(cand) && fs.statSync(cand).isFile()) {
                    try {
                        const content = fs.readFileSync(cand, 'utf8');
                        const fileMap = extractDetailsFromSourceText(content, path.basename(cand));
                        for (const [symName, symInfo] of fileMap) {
                            result.set(symName, symInfo);
                        }
                    } catch (e) {}
                }
            }
        }
        const pkgDir = path.join(dir, modRel);
        if (fs.existsSync(pkgDir) && fs.statSync(pkgDir).isDirectory()) {
            try {
                const pkgFiles = fs.readdirSync(pkgDir).filter(f => (f.endsWith('.tns') || f.endsWith('.py')) && !f.startsWith('__init__'));
                for (const pf of pkgFiles) {
                    const subModName = path.basename(pf, path.extname(pf));
                    result.set(subModName, {
                        name: subModName,
                        kind: 'module',
                        params: '',
                        sig: `(module) ${cleanMod}.${subModName}`,
                        desc: `Подмодуль \`${cleanMod}.${subModName}\``
                    });
                    const content = fs.readFileSync(path.join(pkgDir, pf), 'utf8');
                    const fileMap = extractDetailsFromSourceText(content, pf);
                    for (const [symName, symInfo] of fileMap) {
                        result.set(symName, symInfo);
                    }
                }
            } catch (e) {}
        }
    }

    // 4. Dynamic module functions & STATIC_DOCS
    for (const key of [cleanMod, shortMod]) {
        if (DYNAMIC_MODULE_FUNCTIONS.has(key)) {
            for (const [fnName, doc] of DYNAMIC_MODULE_FUNCTIONS.get(key)) {
                const existing = result.get(fnName);
                if (!existing || (doc.params && doc.params.length > 0 && (!existing.parsedParams || existing.parsedParams.length === 0))) {
                    result.set(fnName, {
                        name: fnName,
                        kind: 'function',
                        params: existing ? existing.params : '',
                        sig: doc.sig || (existing && existing.sig) || `${key}.${fnName}()`,
                        desc: doc.desc || (existing && existing.desc) || `Функция модуля \`${key}\``,
                        parsedParams: doc.params || (existing && existing.parsedParams) || [],
                        returns: doc.returns || (existing && existing.returns) || '',
                        example: doc.example || (existing && existing.example) || ''
                    });
                }
            }
        }
        for (const [docKey, doc] of Object.entries(STATIC_DOCS)) {
            if (docKey.startsWith(key + '.')) {
                const memberName = docKey.substring(key.length + 1);
                if (!result.has(memberName)) {
                    const isCls = (doc.sig || '').startsWith('class ');
                    result.set(memberName, {
                        name: memberName,
                        kind: isCls ? 'class' : 'function',
                        params: '',
                        sig: doc.sig || docKey,
                        desc: doc.desc || '',
                        parsedParams: doc.params || [],
                        returns: doc.returns || '',
                        example: doc.example || ''
                    });
                }
            }
        }
    }

    return result;
}

function isWorkspaceModule(modName, currentDocument) {
    if (!modName) return false;
    const cleanMod = modName.replace(/^\.+/, '');
    if (!cleanMod) return false;
    const shortMod = cleanMod.includes('.') ? cleanMod.split('.').pop() : cleanMod;

    if (vscode.workspace && vscode.workspace.textDocuments) {
        for (const doc of vscode.workspace.textDocuments) {
            const base = path.basename(doc.fileName, path.extname(doc.fileName));
            if (base === shortMod || base === cleanMod) {
                return true;
            }
        }
    }

    const searchDirs = getWorkspaceModuleSearchDirs(currentDocument);
    const modRel = cleanMod.replace(/\./g, path.sep);
    for (const dir of searchDirs) {
        for (const ext of ['.py', '.tns']) {
            for (const sub of [modRel + ext, shortMod + ext]) {
                if (fs.existsSync(path.join(dir, sub))) {
                    return true;
                }
            }
        }
    }
    return false;
}

function doesModuleExist(modName, currentDocument) {
    if (!modName) return false;
    const cleanMod = modName.replace(/^\.+/, '');
    if (!cleanMod) return true;
    const rootMod = cleanMod.split('.')[0];

    if (
        isModule(cleanMod) ||
        isModule(rootMod) ||
        Boolean(BUILTIN_VIRTUAL_MODULE_SYMBOLS[cleanMod]) ||
        Boolean(BUILTIN_VIRTUAL_MODULE_SYMBOLS[rootMod])
    ) {
        return true;
    }

    if (isWorkspaceModule(modName, currentDocument)) {
        return true;
    }

    const searchDirs = getWorkspaceModuleSearchDirs(currentDocument);
    const modRel = cleanMod.replace(/\./g, path.sep);
    for (const dir of searchDirs) {
        if (fs.existsSync(path.join(dir, modRel)) || fs.existsSync(path.join(dir, rootMod))) {
            return true;
        }
    }
    return false;
}

function getCachedFileSymbols(filePath) {
    try {
        const stat = fs.statSync(filePath);
        const cached = IMPORTED_FILE_SYMBOLS_CACHE.get(filePath);
        if (cached && cached.mtimeMs === stat.mtimeMs) {
            return cached.symbols;
        }
        const content = fs.readFileSync(filePath, 'utf8');
        const syms = [];
        const lines = content.split(/\r?\n/);
        for (const line of lines) {
            const defM = line.match(/^def\s+([a-zA-Z_]\w*)/);
            if (defM) syms.push(defM[1]);
            const classM = line.match(/^class\s+([a-zA-Z_]\w*)/);
            if (classM) syms.push(classM[1]);
            const assignM = line.match(/^([a-zA-Z_]\w*)\s*(?::\s*[a-zA-Z_][\w.\[\], |]*\s*)?=/);
            if (assignM) syms.push(assignM[1]);
            const fromM = line.match(/^from\s+([a-zA-Z_.][\w.]*)\s+import\s+(.+)/);
            if (fromM) {
                const imps = fromM[2].trim().replace(/^\(|\)$/g, '').trim();
                if (imps && imps !== '*') {
                    for (const item of imps.split(',')) {
                        const parts = item.trim().split(/\s+as\s+/);
                        const orig = parts[0] ? parts[0].trim().split(/\s+/)[0] : '';
                        const alias = parts[1] ? parts[1].trim().split(/\s+/)[0] : '';
                        const exported = alias || orig;
                        if (exported && /^[a-zA-Z_]\w*$/.test(exported)) {
                            syms.push(exported);
                        }
                    }
                }
            }
        }
        IMPORTED_FILE_SYMBOLS_CACHE.set(filePath, { mtimeMs: stat.mtimeMs, symbols: syms });
        return syms;
    } catch (e) {
        return [];
    }
}

function collectDefinedSymbols(document) {
    const symbols = new Set();
    const searchDirs = getWorkspaceModuleSearchDirs(document);

    function parseSymbolsFromFile(filePath) {
        for (const sym of getCachedFileSymbols(filePath)) {
            symbols.add(sym);
        }
    }

    for (let i = 0; i < document.lineCount; i++) {
        const text = document.lineAt(i).text;
        const trimmed = text.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;

        const multiMatch = text.match(/^\s*([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)+)\s*=/);
        if (multiMatch) {
            multiMatch[1].split(',').forEach(v => symbols.add(v.trim()));
        }

        const assignMatch = text.match(/^\s*([a-zA-Z_]\w*)(?:\s*\[[^\]]+\])*\s*(?:[+\-*/%&|^]?=)/);
        if (assignMatch) symbols.add(assignMatch[1]);

        const annAssignMatch = text.match(/^\s*([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_][\w.\[\], |]*)(?:\s*=\s*(.+))?$/);
        if (annAssignMatch && !KEYWORDS.has(annAssignMatch[1])) {
            symbols.add(annAssignMatch[1]);
        }

        const defMatch = text.match(/^\s*def\s+([a-zA-Z_]\w*)\s*(?:\(([^)]*)\))?/);
        if (defMatch) {
            symbols.add(defMatch[1]);
            if (defMatch[2]) {
                defMatch[2].split(',').forEach(p => {
                    const pName = p.trim().split(':')[0].trim().split('=')[0].trim();
                    if (pName) symbols.add(pName);
                });
            }
        }

        const classMatch = text.match(/^\s*class\s+([a-zA-Z_]\w*)/);
        if (classMatch) symbols.add(classMatch[1]);

        const lambdaRe = /\blambda\s+([^:]+):/g;
        let lm;
        while ((lm = lambdaRe.exec(text)) !== null) {
            lm[1].split(',').forEach(p => {
                const pName = p.trim().replace(/^\*+/, '').split(':')[0].trim().split('=')[0].trim();
                if (/^[a-zA-Z_]\w*$/.test(pName)) symbols.add(pName);
            });
        }

        const forMatch = text.match(/^\s*for\s+([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s+in/);
        if (forMatch) {
            forMatch[1].split(',').forEach(v => symbols.add(v.trim()));
        }

        const compForRe = /\bfor\s+([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s+in\b/g;
        let cfm;
        while ((cfm = compForRe.exec(text)) !== null) {
            cfm[1].split(',').forEach(v => {
                const vn = v.trim();
                if (/^[a-zA-Z_]\w*$/.test(vn)) symbols.add(vn);
            });
        }

        const impMatch = text.match(/^\s*import\s+(.+)/);
        if (impMatch) {
            impMatch[1].split(',').forEach(m => {
                const parts = m.trim().split(/\s+as\s+/);
                const mName = parts[0] ? parts[0].trim().split(/\s+/)[0] : '';
                const alias = parts[1] ? parts[1].trim().split(/\s+/)[0] : '';
                if (alias) symbols.add(alias);
                if (mName) {
                    symbols.add(mName);
                    const rootMod = mName.split('.')[0];
                    if (rootMod) symbols.add(rootMod);
                    const modRel = mName.replace(/\./g, path.sep);
                    for (const dir of searchDirs) {
                        for (const ext of ['.tns', '.py']) {
                            const cand = path.join(dir, modRel + ext);
                            if (fs.existsSync(cand)) {
                                parseSymbolsFromFile(cand);
                            }
                        }
                    }
                }
            });
        }

        const fromMatch = text.match(/^\s*from\s+([a-zA-Z_.][\w.]*)\s+import\s+(.+)/);
        if (fromMatch) {
            const modName = fromMatch[1];
            const imports = fromMatch[2].trim().replace(/^\(|\)$/g, '').trim();
            if (modName === 'library') {
                ['rect', 'fill_rect', 'circle', 'grid', 'button_frame', 'update_mouse'].forEach(s => symbols.add(s));
            }
            if (imports === '*') {
                const modRel = modName.replace(/^\.+/, '').replace(/\./g, path.sep);
                for (const dir of searchDirs) {
                    for (const ext of ['.tns', '.py']) {
                        const cand = path.join(dir, modRel + ext);
                        if (fs.existsSync(cand)) {
                            parseSymbolsFromFile(cand);
                        }
                    }
                }
            } else {
                imports.split(',').forEach(item => {
                    const parts = item.trim().split(/\s+as\s+/);
                    const orig = parts[0] ? parts[0].trim().split(/\s+/)[0] : '';
                    const alias = parts[1] ? parts[1].trim().split(/\s+/)[0] : '';
                    if (orig) symbols.add(orig);
                    if (alias) symbols.add(alias);
                });
            }
        }
    }

    for (const [key] of DYNAMIC_LIBRARY_FUNCTIONS) {
        symbols.add(key);
    }

    return symbols;
}

// ====================================================================
// ДИАГНОСТИКА СИНТАКСИСА И ПАРСИНГА (PYREFLY PARITY)
// ====================================================================
const diagnosticsCollection = vscode.languages.createDiagnosticCollection('tensorlang');

function scanLineTripleQuoteState(line, initialTripleQuote) {
    const TRIPLE_DQ = '"""';
    const TRIPLE_SQ = "'''";
    let inTriple = initialTripleQuote || null;
    let inSingle = null;
    const n = line.length;
    let i = 0;
    while (i < n) {
        const ch = line[i];
        if (inTriple) {
            if (ch === '\\') { i += 2; continue; }
            if (line.substring(i, i + 3) === inTriple) {
                inTriple = null;
                i += 3;
                continue;
            }
            i++;
            continue;
        }
        if (inSingle) {
            if (ch === '\\') { i += 2; continue; }
            if (ch === inSingle) inSingle = null;
            i++;
            continue;
        }
        if (ch === '#') break;
        if (ch === '"' || ch === "'") {
            const tq = ch === '"' ? TRIPLE_DQ : TRIPLE_SQ;
            if (line.substring(i, i + 3) === tq) {
                inTriple = tq;
                i += 3;
                continue;
            }
            inSingle = ch;
            i++;
            continue;
        }
        i++;
    }
    return inTriple;
}

function getIndent(str) {
    let ind = 0;
    for (let j = 0; j < str.length; j++) {
        const ch = str[j];
        if (ch === ' ') ind += 1;
        else if (ch === '\t') ind = Math.floor(ind / 4 + 1) * 4;
        else break;
    }
    return ind;
}

function countBracketDelta(line) {
    const TRIPLE_DQ = '"""';
    const TRIPLE_SQ = "'''";
    let inQuote = null;
    let delta = 0;
    for (let i = 0; i < line.length; i++) {
        const ch = line[i];
        if (inQuote !== null) {
            if (ch === '\\') { i++; continue; }
            if (inQuote.length === 3) {
                if (line.substring(i, i + 3) === inQuote) {
                    inQuote = null;
                    i += 2;
                }
            } else if (ch === inQuote) {
                inQuote = null;
            }
            continue;
        }
        if (ch === '"' || ch === "'") {
            const tq = ch === '"' ? TRIPLE_DQ : TRIPLE_SQ;
            if (line.substring(i, i + 3) === tq) {
                inQuote = tq;
                i += 2;
            } else {
                inQuote = ch;
            }
        } else {
            if (ch === '(' || ch === '[' || ch === '{') delta += 1;
            else if (ch === ')' || ch === ']' || ch === '}') delta -= 1;
            else if (ch === '#') break;
        }
    }
    return delta;
}

function removeComment(line) {
    const TRIPLE_DQ = '"""';
    const TRIPLE_SQ = "'''";
    let inQuote = null;
    let res = "";
    for (let i = 0; i < line.length; i++) {
        const ch = line[i];
        if (inQuote !== null) {
            if (ch === '\\') {
                res += line.substring(i, i + 2);
                i++;
                continue;
            }
            if (inQuote.length === 3) {
                if (line.substring(i, i + 3) === inQuote) {
                    res += inQuote;
                    inQuote = null;
                    i += 2;
                    continue;
                }
            } else if (ch === inQuote) {
                inQuote = null;
            }
            res += ch;
            continue;
        }
        if (ch === '"' || ch === "'") {
            const tq = ch === '"' ? TRIPLE_DQ : TRIPLE_SQ;
            if (line.substring(i, i + 3) === tq) {
                inQuote = tq;
                res += tq;
                i += 2;
                continue;
            }
            inQuote = ch;
            res += ch;
        } else if (ch === '#') {
            break;
        } else {
            res += ch;
        }
    }
    return res.trim();
}

function validateDocumentIndentation(document, diagnostics) {
    let indentStack = [0];
    let expectBlockIndent = false;
    let openBrackets = 0;
    let lastBlockLine = 0;
    let lastBlockStmt = "";
    let inMultilineQuote = null;
    let inLineContinuation = false;
    let bracketStartStmt = "";
    let allowOptionalTnsxIndent = false;

    for (let lineIndex = 0; lineIndex < document.lineCount; lineIndex++) {
        const line = document.lineAt(lineIndex);
        const text = line.text;
        const trimmed = text.trim();

        if (inMultilineQuote) {
            inMultilineQuote = scanLineTripleQuoteState(text, inMultilineQuote);
            continue;
        }

        if (!trimmed || trimmed.startsWith('#')) continue;

        if (inLineContinuation) {
            const cleanCont = removeComment(text);
            openBrackets += countBracketDelta(text);
            if (openBrackets < 0) openBrackets = 0;
            inLineContinuation = /\\\s*$/.test(cleanCont);
            inMultilineQuote = scanLineTripleQuoteState(text, null);
            if (!inLineContinuation && openBrackets === 0 && !inMultilineQuote && /:\s*$/.test(cleanCont)) {
                expectBlockIndent = true;
                lastBlockLine = lineIndex + 1;
                lastBlockStmt = bracketStartStmt || cleanCont.split(/\s|\(/)[0] || ':';
                bracketStartStmt = "";
            }
            continue;
        }

        if (openBrackets > 0) {
            const cleanCont = removeComment(text);
            openBrackets += countBracketDelta(text);
            if (openBrackets < 0) openBrackets = 0;
            inLineContinuation = /\\\s*$/.test(cleanCont);
            inMultilineQuote = scanLineTripleQuoteState(text, null);
            if (openBrackets === 0 && !inLineContinuation && !inMultilineQuote && /:\s*$/.test(cleanCont) && bracketStartStmt) {
                expectBlockIndent = true;
                lastBlockLine = lineIndex + 1;
                lastBlockStmt = bracketStartStmt;
                bracketStartStmt = "";
            } else if (openBrackets === 0) {
                bracketStartStmt = "";
            }
            continue;
        }

        if (/^(?:[fFrRbB]{1,2})?(?:'''|""")/.test(trimmed)) {
            const indent = getIndent(text);
            const indentLen = text.length - text.trimStart().length;

            if (expectBlockIndent) {
                if (indent <= indentStack[indentStack.length - 1]) {
                    const range = new vscode.Range(lineIndex, 0, lineIndex, Math.max(1, indentLen));
                    const diag = new vscode.Diagnostic(
                        range,
                        `IndentationError: expected an indented block after '${lastBlockStmt}' on line ${lastBlockLine}`,
                        vscode.DiagnosticSeverity.Error
                    );
                    diag.source = "Pyrefly";
                    diagnostics.push(diag);
                } else {
                    indentStack.push(indent);
                    expectBlockIndent = false;
                }
            } else {
                if (indent > indentStack[indentStack.length - 1]) {
                    if (allowOptionalTnsxIndent) {
                        indentStack.push(indent);
                    } else {
                        const range = new vscode.Range(lineIndex, 0, lineIndex, Math.max(1, indentLen));
                        const diag = new vscode.Diagnostic(
                            range,
                            "IndentationError: unexpected indent",
                            vscode.DiagnosticSeverity.Error
                        );
                        diag.source = "Pyrefly";
                        diagnostics.push(diag);
                    }
                }
            }
            allowOptionalTnsxIndent = false;

            inMultilineQuote = scanLineTripleQuoteState(text, null);
            continue;
        }

        const currentIndent = getIndent(text);
        const indentLen = text.length - text.trimStart().length;

        if (expectBlockIndent) {
            if (currentIndent <= indentStack[indentStack.length - 1]) {
                const range = new vscode.Range(lineIndex, 0, lineIndex, Math.max(1, indentLen));
                const diag = new vscode.Diagnostic(
                    range,
                    `IndentationError: expected an indented block after '${lastBlockStmt}' on line ${lastBlockLine}`,
                    vscode.DiagnosticSeverity.Error
                );
                diag.source = "Pyrefly";
                diagnostics.push(diag);
            } else {
                indentStack.push(currentIndent);
                expectBlockIndent = false;
            }
        } else {
            const topIndent = indentStack[indentStack.length - 1];
            if (currentIndent > topIndent) {
                if (allowOptionalTnsxIndent) {
                    indentStack.push(currentIndent);
                } else {
                    const range = new vscode.Range(lineIndex, 0, lineIndex, Math.max(1, indentLen));
                    const diag = new vscode.Diagnostic(
                        range,
                        "IndentationError: unexpected indent",
                        vscode.DiagnosticSeverity.Error
                    );
                    diag.source = "Pyrefly";
                    diagnostics.push(diag);
                }
            } else if (currentIndent < topIndent) {
                while (indentStack.length > 0 && indentStack[indentStack.length - 1] > currentIndent) {
                    indentStack.pop();
                }
                if (indentStack.length === 0 || indentStack[indentStack.length - 1] !== currentIndent) {
                    const range = new vscode.Range(lineIndex, 0, lineIndex, Math.max(1, indentLen));
                    const diag = new vscode.Diagnostic(
                        range,
                        "IndentationError: unindent does not match any outer indentation level",
                        vscode.DiagnosticSeverity.Error
                    );
                    diag.source = "Pyrefly";
                    diagnostics.push(diag);
                    indentStack.push(currentIndent);
                }
            }
        }
        allowOptionalTnsxIndent = false;

        const cleanLine = removeComment(text);
        const stmtHeadM = cleanLine.match(/^(if|elif|else|while|for|def|class|try|except|finally)\b/);
        const delta = countBracketDelta(text);
        openBrackets += delta;
        if (openBrackets < 0) openBrackets = 0;
        inLineContinuation = /\\\s*$/.test(cleanLine);
        inMultilineQuote = scanLineTripleQuoteState(text, null);
        if (openBrackets > 0 || inLineContinuation || inMultilineQuote) {
            bracketStartStmt = stmtHeadM ? stmtHeadM[1] : "";
            continue;
        }
        bracketStartStmt = "";
        const blockMatch = cleanLine.match(/^(?:if|elif|else|while|for|def|class|try|except|finally)\b.*:\s*$/);
        if (blockMatch) {
            expectBlockIndent = true;
            lastBlockLine = lineIndex + 1;
            lastBlockStmt = cleanLine.split(/\s|\(/)[0];
        } else if (/^<[A-Z][a-zA-Z0-9_]*\b(?:[^>"']|"[^"]*"|'[^']*')*>$/.test(cleanLine) && !cleanLine.endsWith('/>')) {
            allowOptionalTnsxIndent = true;
        }
    }
}

function updateDiagnostics(document) {
    if (document.languageId !== 'tensorlang' && !document.fileName.endsWith('.tns')) {
        return;
    }

    const diagnostics = [];
    const definedSymbols = collectDefinedSymbols(document);

    validateDocumentIndentation(document, diagnostics);

    let exprMultilineQuote = null;
    for (let lineIndex = 0; lineIndex < document.lineCount; lineIndex++) {
        const line = document.lineAt(lineIndex);
        const text = line.text;
        const trimmed = text.trim();

        if (exprMultilineQuote) {
            exprMultilineQuote = scanLineTripleQuoteState(text, exprMultilineQuote);
            continue;
        }

        if (!trimmed || trimmed.startsWith('#')) continue;
        exprMultilineQuote = scanLineTripleQuoteState(text, null);
        if (exprMultilineQuote) continue;

        const assignMatch = text.match(/^(\s*)([a-zA-Z_]\w*)\s*([+\-*/%&|^]?=)\s*$/);
        if (assignMatch) {
            const op = assignMatch[3];
            const opEndPos = text.lastIndexOf(op) + op.length;
            const startChar = text.length > opEndPos ? text.length - 1 : text.length;
            const endChar = Math.max(text.length, startChar + 1);

            const range = new vscode.Range(lineIndex, startChar, lineIndex, endChar);
            const diag = new vscode.Diagnostic(
                range,
                "Parse error: Expected an expression [parse-error]",
                vscode.DiagnosticSeverity.Error
            );
            diag.source = "Pyrefly";
            diagnostics.push(diag);
            continue;
        }

        const singleIdentMatch = text.match(/^(\s*)([a-zA-Z_]\w*)\s*$/);
        if (false && singleIdentMatch) {
            const ident = singleIdentMatch[2];
            if (!KEYWORDS.has(ident) && !isBuiltin(ident) && !isConstant(ident) && !isModule(ident) && !definedSymbols.has(ident)) {
                const startChar = singleIdentMatch[1].length;
                const endChar = startChar + ident.length;
                const range = new vscode.Range(lineIndex, startChar, lineIndex, endChar);
                const diag = new vscode.Diagnostic(
                    range,
                    `Could not find name '${ident}' [unknown-name]`,
                    vscode.DiagnosticSeverity.Error
                );
                diag.source = "Pyrefly";
                diagnostics.push(diag);
                continue;
            }
        }

        const exprDanglingOp = text.match(/^(\s*)([a-zA-Z_]\w*\s*=\s*.*?([+\-*/%&|^]|==|!=|<=|>=|<|>))\s*$/);
        if (exprDanglingOp) {
            const op = exprDanglingOp[3];
            const opEndPos = text.lastIndexOf(op) + op.length;
            const startChar = text.length > opEndPos ? text.length - 1 : text.length;
            const endChar = Math.max(text.length, startChar + 1);
            const range = new vscode.Range(lineIndex, startChar, lineIndex, endChar);
            const diag = new vscode.Diagnostic(
                range,
                "Parse error: Expected an expression [parse-error]",
                vscode.DiagnosticSeverity.Error
            );
            diag.source = "Pyrefly";
            diagnostics.push(diag);
            continue;
        }

        const incompleteCtrl = text.match(/^(\s*)(if|while|elif)\s*$/);
        if (incompleteCtrl) {
            const kwLen = incompleteCtrl[1].length + incompleteCtrl[2].length;
            const startChar = text.length > kwLen ? text.length - 1 : text.length;
            const endChar = Math.max(text.length, startChar + 1);
            const range = new vscode.Range(lineIndex, startChar, lineIndex, endChar);
            const diag = new vscode.Diagnostic(
                range,
                "Parse error: Expected an expression [parse-error]",
                vscode.DiagnosticSeverity.Error
            );
            diag.source = "Pyrefly";
            diagnostics.push(diag);
            continue;
        }

        const incompleteDef = text.match(/^(\s*)def\s*$/);
        if (incompleteDef) {
            const defLen = incompleteDef[1].length + 3;
            const startChar = text.length > defLen ? text.length - 1 : text.length;
            const endChar = Math.max(text.length, startChar + 1);
            const range = new vscode.Range(lineIndex, startChar, lineIndex, endChar);
            const diag = new vscode.Diagnostic(
                range,
                "Parse error: Expected an identifier [parse-error]",
                vscode.DiagnosticSeverity.Error
            );
            diag.source = "Pyrefly";
            diagnostics.push(diag);
            continue;
        }

        const incompleteFor = text.match(/^(\s*)for\s*$/);
        if (incompleteFor) {
            const forLen = incompleteFor[1].length + 3;
            const startChar = text.length > forLen ? text.length - 1 : text.length;
            const endChar = Math.max(text.length, startChar + 1);
            const range = new vscode.Range(lineIndex, startChar, lineIndex, endChar);
            const diag = new vscode.Diagnostic(
                range,
                "Parse error: Expected an expression [parse-error]",
                vscode.DiagnosticSeverity.Error
            );
            diag.source = "Pyrefly";
            diagnostics.push(diag);
            continue;
        }
    }

    // Python-style Lexical Scope & NameError Diagnostics (local vs global variables)
    {
        const lineCount = document.lineCount;
        const searchDirs = getWorkspaceModuleSearchDirs(document);
        const importedSyms = new Set();
        const importedModules = new Set();
        const importedModuleAliasesMap = new Map();
        const classFields = new Map();
        for (const [key] of DYNAMIC_LIBRARY_FUNCTIONS) importedSyms.add(key);
        let hasStarImport = false;

        function pushScopeError(lineIdx0, startCol0, endCol0, msg) {
            const diag = new vscode.Diagnostic(
                new vscode.Range(lineIdx0, startCol0, lineIdx0, Math.max(startCol0 + 1, endCol0)),
                msg,
                vscode.DiagnosticSeverity.Error
            );
            diag.source = "Pyrefly";
            diagnostics.push(diag);
        }

        for (let i = 0; i < lineCount; i++) {
            const rawLine = document.lineAt(i).text;
            const ln = removeComment(rawLine);
            if (!ln) continue;
            const impM = ln.match(/^import\s+(.+)/);
            if (impM) {
                const importKwEnd = rawLine.indexOf('import') + 6;
                let searchFrom = importKwEnd;
                impM[1].split(',').forEach(m => {
                    const parts = m.trim().split(/\s+as\s+/);
                    const mName = parts[0] ? parts[0].trim().split(/\s+/)[0] : '';
                    const alias = parts[1] ? parts[1].trim().split(/\s+/)[0] : mName;
                    if (mName) {
                        const mPos = rawLine.indexOf(mName, searchFrom);
                        if (mPos !== -1) searchFrom = mPos + mName.length;
                        if (!doesModuleExist(mName, document)) {
                            const colStart = mPos !== -1 ? mPos : importKwEnd;
                            pushScopeError(i, colStart, colStart + mName.length, `ModuleNotFoundError: No module named '${mName}'`);
                        }
                    }
                    if (alias) {
                        importedModules.add(alias);
                        importedSyms.add(alias);
                        definedSymbols.add(alias);
                        if (mName) importedModuleAliasesMap.set(alias, mName);
                    }
                    if (mName) {
                        const rootMod = mName.split('.')[0];
                        importedModules.add(mName);
                        if (rootMod) {
                            importedModules.add(rootMod);
                            if (!parts[1]) importedModuleAliasesMap.set(rootMod, rootMod);
                        }
                        importedSyms.add(mName);
                        if (rootMod) importedSyms.add(rootMod);
                        definedSymbols.add(mName);
                        if (rootMod) definedSymbols.add(rootMod);
                        const modRel = mName.replace(/\./g, path.sep);
                        for (const dir of searchDirs) {
                            for (const ext of ['.tns', '.py']) {
                                const cand = path.join(dir, modRel + ext);
                                if (fs.existsSync(cand)) {
                                    getCachedFileSymbols(cand).forEach(s => {
                                        importedSyms.add(s);
                                        definedSymbols.add(s);
                                    });
                                }
                            }
                        }
                    }
                });
            }
            const fromM = ln.match(/^from\s+([a-zA-Z_.][\w.]*)\s+import\s+(.+)/);
            if (fromM) {
                const modName = fromM[1];
                const imps = fromM[2].trim().replace(/^\(|\)$/g, '').trim();
                const fromKwEnd = rawLine.indexOf('from') + 4;
                const modPos = rawLine.indexOf(modName, fromKwEnd);
                const modExists = doesModuleExist(modName, document);
                if (!modExists) {
                    const colStart = modPos !== -1 ? modPos : fromKwEnd;
                    pushScopeError(i, colStart, colStart + modName.length, `ModuleNotFoundError: No module named '${modName}'`);
                }
                if (imps === '*') {
                    hasStarImport = true;
                    const modRel = modName.replace(/^\.+/, '').replace(/\./g, path.sep);
                    for (const dir of searchDirs) {
                        for (const ext of ['.tns', '.py']) {
                            const cand = path.join(dir, modRel + ext);
                            if (fs.existsSync(cand)) {
                                getCachedFileSymbols(cand).forEach(s => {
                                    importedSyms.add(s);
                                    definedSymbols.add(s);
                                });
                            }
                        }
                    }
                } else {
                    const isWsMod = modExists && isWorkspaceModule(modName, document);
                    const wsModSyms = isWsMod ? getModuleSymbolDetails(modName, document) : null;
                    const wsValidSyms = (wsModSyms && wsModSyms.size > 0) ? wsModSyms : null;
                    let impSearchFrom = rawLine.indexOf('import', fromKwEnd) + 6;
                    imps.split(',').forEach(item => {
                        const parts = item.trim().split(/\s+as\s+/);
                        const orig = parts[0] ? parts[0].trim().split(/\s+/)[0] : '';
                        const alias = parts[1] ? parts[1].trim().split(/\s+/)[0] : '';
                        if (orig && wsValidSyms) {
                            const sPos = rawLine.indexOf(orig, impSearchFrom);
                            if (sPos !== -1) impSearchFrom = sPos + orig.length;
                            if (!wsValidSyms.has(orig)) {
                                const colStart = sPos !== -1 ? sPos : impSearchFrom;
                                pushScopeError(i, colStart, colStart + orig.length, `ImportError: cannot import name '${orig}' from '${modName}'`);
                            }
                        }
                        const sym = alias || orig;
                        if (sym) {
                            importedSyms.add(sym);
                            definedSymbols.add(sym);
                        }
                    });
                }
            }
        }

        const rootScope = {
            type: 'module',
            name: '<module>',
            indent: -1,
            params: new Set(),
            defs: new Set(),
            assigned: new Set(importedSyms),
            globalsDeclared: new Set(),
            nonlocalsDeclared: new Set(),
            definedSoFar: new Set(importedSyms),
            parent: null
        };
        const scopeStack = [rootScope];
        const lineScopes = new Array(lineCount);
        const funcScopesByLine = new Map();
        let scanMultilineQuote = null;
        let scanOpenBrackets = 0;
        let activeClassIndent = -1;
        let activeClassName = null;

        for (let lineIdx = 0; lineIdx < lineCount; lineIdx++) {
            const raw = document.lineAt(lineIdx).text;
            const trim = raw.trim();
            lineScopes[lineIdx] = scopeStack[scopeStack.length - 1];
            if (scanMultilineQuote) {
                scanMultilineQuote = scanLineTripleQuoteState(raw, scanMultilineQuote);
                continue;
            }
            if (!trim || trim.startsWith('#')) continue;
            if (/^(?:[fFrRbB]{1,2})?(?:'''|""")/.test(trim)) {
                scanMultilineQuote = scanLineTripleQuoteState(raw, null);
                continue;
            }
            if (scanOpenBrackets === 0) {
                const ind = getIndent(raw);
                while (scopeStack.length > 1 && ind <= scopeStack[scopeStack.length - 1].indent) {
                    scopeStack.pop();
                }
                if (activeClassIndent >= 0 && ind <= activeClassIndent && !trim.startsWith('@')) {
                    activeClassIndent = -1;
                    activeClassName = null;
                }
            }
            const curScope = scopeStack[scopeStack.length - 1];
            lineScopes[lineIdx] = curScope;
            scanOpenBrackets += countBracketDelta(raw);
            if (scanOpenBrackets < 0) scanOpenBrackets = 0;
            const nextScanTriple = scanLineTripleQuoteState(raw, null);

            const clean = removeComment(raw);
            if (!clean) {
                scanMultilineQuote = nextScanTriple;
                continue;
            }

            if (/^@[a-zA-Z_][\w.]*/.test(clean)) {
                scanMultilineQuote = nextScanTriple;
                continue;
            }

            const globM = clean.match(/^global\s+(.+)$/);
            if (globM) {
                globM[1].split(',').forEach(v => {
                    const vn = v.trim();
                    if (/^[a-zA-Z_]\w*$/.test(vn)) curScope.globalsDeclared.add(vn);
                });
                scanMultilineQuote = nextScanTriple;
                continue;
            }
            const nonlocM = clean.match(/^nonlocal\s+(.+)$/);
            if (nonlocM) {
                nonlocM[1].split(',').forEach(v => {
                    const vn = v.trim();
                    if (/^[a-zA-Z_]\w*$/.test(vn)) curScope.nonlocalsDeclared.add(vn);
                });
                scanMultilineQuote = nextScanTriple;
                continue;
            }
            const defM = clean.match(/^def\s+([a-zA-Z_]\w*)\s*(?:\(([^)]*)\))?/);
            if (defM) {
                const fnName = defM[1];
                if (curScope === rootScope || curScope.globalsDeclared.has(fnName)) {
                    rootScope.defs.add(fnName);
                } else {
                    curScope.defs.add(fnName);
                }
                const paramSet = new Set();
                if (defM[2]) {
                    defM[2].split(',').forEach(p => {
                        const pClean = p.trim().replace(/^\*+/, '').split(':')[0].trim().split('=')[0].trim();
                        if (/^[a-zA-Z_]\w*$/.test(pClean)) paramSet.add(pClean);
                    });
                }
                const fnScope = {
                    type: 'def',
                    name: fnName,
                    indent: getIndent(raw),
                    params: paramSet,
                    defs: new Set(),
                    assigned: new Set(),
                    globalsDeclared: new Set(),
                    nonlocalsDeclared: new Set(),
                    definedSoFar: new Set(paramSet),
                    parent: curScope
                };
                funcScopesByLine.set(lineIdx, fnScope);
                scopeStack.push(fnScope);
                scanMultilineQuote = nextScanTriple;
                continue;
            }
            const clsM = clean.match(/^class\s+([a-zA-Z_]\w*)/);
            if (clsM) {
                curScope.defs.add(clsM[1]);
                activeClassIndent = getIndent(raw);
                activeClassName = clsM[1];
                if (!classFields.has(activeClassName)) classFields.set(activeClassName, new Set());
                scanMultilineQuote = nextScanTriple;
                continue;
            }
            const annAssignM = clean.match(/^([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_][\w.\[\], |]*)(?:\s*=(?!=)\s*(.+))?$/);
            if (annAssignM && !KEYWORDS.has(annAssignM[1])) {
                const vn = annAssignM[1];
                if (activeClassName && classFields.has(activeClassName)) {
                    classFields.get(activeClassName).add(vn);
                }
                if (curScope === rootScope || curScope.globalsDeclared.has(vn)) rootScope.assigned.add(vn);
                else if (!curScope.nonlocalsDeclared.has(vn)) curScope.assigned.add(vn);
                scanMultilineQuote = nextScanTriple;
                continue;
            }
            const forM = clean.match(/^for\s+([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s+in\b/);
            if (forM) {
                forM[1].split(',').forEach(v => {
                    const vn = v.trim();
                    if (/^[a-zA-Z_]\w*$/.test(vn)) {
                        if (curScope === rootScope || curScope.globalsDeclared.has(vn)) rootScope.assigned.add(vn);
                        else if (!curScope.nonlocalsDeclared.has(vn)) curScope.assigned.add(vn);
                    }
                });
                scanMultilineQuote = nextScanTriple;
                continue;
            }
            const excM = clean.match(/^except\b.*\bas\s+([a-zA-Z_]\w*)\s*:/);
            if (excM) {
                if (curScope === rootScope) rootScope.assigned.add(excM[1]);
                else curScope.assigned.add(excM[1]);
                scanMultilineQuote = nextScanTriple;
                continue;
            }
            const multiAssignM = clean.match(/^([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)+)\s*=(?!=)/);
            if (multiAssignM) {
                multiAssignM[1].split(',').forEach(v => {
                    const vn = v.trim();
                    if (/^[a-zA-Z_]\w*$/.test(vn)) {
                        if (curScope === rootScope || curScope.globalsDeclared.has(vn)) rootScope.assigned.add(vn);
                        else if (!curScope.nonlocalsDeclared.has(vn)) curScope.assigned.add(vn);
                    }
                });
                scanMultilineQuote = nextScanTriple;
                continue;
            }
            const singleAssignM = clean.match(/^([a-zA-Z_]\w*)\s*(?:[+\-*/%&|^]?=)(?!=)/);
            if (singleAssignM) {
                const vn = singleAssignM[1];
                if (activeClassName && classFields.has(activeClassName) && curScope === rootScope) {
                    classFields.get(activeClassName).add(vn);
                }
                if (curScope === rootScope || curScope.globalsDeclared.has(vn)) rootScope.assigned.add(vn);
                else if (!curScope.nonlocalsDeclared.has(vn)) curScope.assigned.add(vn);
            }
            scanMultilineQuote = nextScanTriple;
        }

        rootScope.defs.forEach(d => rootScope.definedSoFar.add(d));
        for (const fnScope of funcScopesByLine.values()) {
            fnScope.defs.forEach(d => fnScope.definedSoFar.add(d));
        }

        const allFuncLocalOnly = new Set();
        for (const fnScope of funcScopesByLine.values()) {
            fnScope.assigned.forEach(v => {
                if (!rootScope.assigned.has(v) && !rootScope.defs.has(v) && !importedSyms.has(v)) {
                    allFuncLocalOnly.add(v);
                }
            });
        }

        function checkIdentifierInScope(ident, scope) {
            if (
                KEYWORDS.has(ident) ||
                BUILTIN_TYPES_SET.has(ident) ||
                ident === 'lambda' || ident === 'global' || ident === 'nonlocal' ||
                ident === 'del' || ident === 'assert' || ident === 'with' || ident === 'raise' ||
                isBuiltin(ident) || isConstant(ident) || isModule(ident) ||
                importedModules.has(ident) || importedSyms.has(ident) ||
                TNSX_TAGS[ident] || ident.startsWith('tnsx_')
            ) {
                return { ok: true };
            }
            if (scope.type === 'module') {
                if (scope.definedSoFar.has(ident) || importedSyms.has(ident) || rootScope.defs.has(ident)) {
                    return { ok: true };
                }
                if (hasStarImport && !allFuncLocalOnly.has(ident)) {
                    return { ok: true };
                }
                return { ok: false, msg: `NameError: name '${ident}' is not defined` };
            }
            if (scope.globalsDeclared.has(ident)) {
                if (rootScope.assigned.has(ident) || rootScope.defs.has(ident) || importedSyms.has(ident) || (hasStarImport && !allFuncLocalOnly.has(ident))) {
                    return { ok: true };
                }
                return { ok: false, msg: `NameError: name '${ident}' is not defined` };
            }
            if (scope.nonlocalsDeclared.has(ident)) {
                let p = scope.parent;
                while (p && p.type === 'def') {
                    if (p.params.has(ident) || p.assigned.has(ident) || p.defs.has(ident)) return { ok: true };
                    p = p.parent;
                }
                return { ok: false, msg: `NameError: name '${ident}' is not defined` };
            }
            if (scope.definedSoFar.has(ident)) {
                return { ok: true };
            }
            if (scope.assigned.has(ident)) {
                let existsInOuter = rootScope.assigned.has(ident) || rootScope.defs.has(ident) || importedSyms.has(ident);
                let p = scope.parent;
                while (p && p.type === 'def') {
                    if (p.params.has(ident) || p.assigned.has(ident) || p.defs.has(ident)) existsInOuter = true;
                    p = p.parent;
                }
                if (existsInOuter) {
                    return { ok: false, msg: `NameError: cannot access local variable '${ident}' where it is not associated with a value` };
                }
                return { ok: false, msg: `NameError: name '${ident}' is not defined` };
            }
            let p = scope.parent;
            while (p && p.type === 'def') {
                if (p.definedSoFar.has(ident) || p.params.has(ident) || p.assigned.has(ident) || p.defs.has(ident)) {
                    return { ok: true };
                }
                p = p.parent;
            }
            if (rootScope.assigned.has(ident) || rootScope.defs.has(ident) || importedSyms.has(ident)) {
                return { ok: true };
            }
            if (hasStarImport && !allFuncLocalOnly.has(ident)) {
                return { ok: true };
            }
            return { ok: false, msg: `NameError: name '${ident}' is not defined` };
        }

        let checkMultilineQuote = null;
        for (let lineIdx = 0; lineIdx < lineCount; lineIdx++) {
            const raw = document.lineAt(lineIdx).text;
            const trim = raw.trim();
            if (checkMultilineQuote) {
                checkMultilineQuote = scanLineTripleQuoteState(raw, checkMultilineQuote);
                continue;
            }
            if (!trim || trim.startsWith('#')) continue;
            if (/^(?:[fFrRbB]{1,2})?(?:'''|""")/.test(trim)) {
                checkMultilineQuote = scanLineTripleQuoteState(raw, null);
                continue;
            }
            const nextCheckTriple = scanLineTripleQuoteState(raw, null);
            if (trim.startsWith('<') && !trim.includes('{')) {
                checkMultilineQuote = nextCheckTriple;
                continue;
            }

            const curScope = lineScopes[lineIdx] || rootScope;
            const clean = removeComment(raw);
            if (!clean) {
                checkMultilineQuote = nextCheckTriple;
                continue;
            }
            if (/^(?:import|from|global|pass|break|continue)\b/.test(clean)) {
                checkMultilineQuote = nextCheckTriple;
                continue;
            }
            if (/^@[a-zA-Z_][\w.]*(?:\s*\(.*\))?\s*$/.test(clean)) {
                checkMultilineQuote = nextCheckTriple;
                continue;
            }

            const nonlocM = clean.match(/^nonlocal\s+(.+)$/);
            if (nonlocM) {
                nonlocM[1].split(',').forEach(v => {
                    const vn = v.trim();
                    if (/^[a-zA-Z_]\w*$/.test(vn)) {
                        let bound = false;
                        let p = curScope.parent;
                        while (p && p.type === 'def') {
                            if (p.params.has(vn) || p.assigned.has(vn) || p.defs.has(vn)) { bound = true; break; }
                            p = p.parent;
                        }
                        if (!bound) {
                            const pos = raw.indexOf(vn);
                            pushScopeError(lineIdx, pos !== -1 ? pos : 0, pos !== -1 ? pos + vn.length : raw.length, `SyntaxError: no binding for nonlocal '${vn}' found`);
                        }
                    }
                });
                checkMultilineQuote = nextCheckTriple;
                continue;
            }

            if (/^def\s+[a-zA-Z_]\w*/.test(clean)) {
                const defNameM = clean.match(/^def\s+([a-zA-Z_]\w*)/);
                if (defNameM) curScope.definedSoFar.add(defNameM[1]);
                checkMultilineQuote = nextCheckTriple;
                continue;
            }
            if (/^class\s+[a-zA-Z_]\w*/.test(clean)) {
                const clsNameM = clean.match(/^class\s+([a-zA-Z_]\w*)/);
                if (clsNameM) curScope.definedSoFar.add(clsNameM[1]);
                checkMultilineQuote = nextCheckTriple;
                continue;
            }

            const annFieldM = clean.match(/^([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_][\w.\[\], |]*)(?:\s*=(?!=)\s*(.+))?$/);
            if (annFieldM && !KEYWORDS.has(annFieldM[1])) {
                const fieldName = annFieldM[1];
                if (curScope === rootScope || curScope.globalsDeclared.has(fieldName)) {
                    rootScope.definedSoFar.add(fieldName);
                } else {
                    curScope.definedSoFar.add(fieldName);
                }
                if (!annFieldM[3]) {
                    checkMultilineQuote = nextCheckTriple;
                    continue;
                }
            }

            const { stringSpans, fstringExprSpans, commentStart } = parseLineSegments(raw);
            let minCheckIdx = 0;
            const pendingDefinedVars = [];
            const lineTempVars = new Set();

            const forHeadM = raw.match(/^(\s*for\s+([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s+in\b)/);
            if (forHeadM) {
                minCheckIdx = forHeadM[1].length;
                forHeadM[2].split(',').forEach(v => {
                    const vn = v.trim();
                    if (/^[a-zA-Z_]\w*$/.test(vn)) pendingDefinedVars.push(vn);
                });
            } else {
                const annLhsM = raw.match(/^(\s*([a-zA-Z_]\w*)\s*:\s*[a-zA-Z_][\w.\[\], |]*\s*=(?!=))/);
                if (annLhsM && !KEYWORDS.has(annLhsM[2])) {
                    minCheckIdx = annLhsM[1].length;
                    pendingDefinedVars.push(annLhsM[2]);
                } else {
                    const lhsM = raw.match(/^(\s*([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s*=(?!=))/);
                    if (lhsM) {
                        minCheckIdx = lhsM[1].length;
                        lhsM[2].split(',').forEach(v => {
                            const vn = v.trim();
                            if (/^[a-zA-Z_]\w*$/.test(vn)) pendingDefinedVars.push(vn);
                        });
                    }
                }
            }

            const compForRegex = /\bfor\s+([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s+in\b/g;
            let cfM;
            while ((cfM = compForRegex.exec(clean)) !== null) {
                cfM[1].split(',').forEach(v => {
                    const vn = v.trim();
                    if (/^[a-zA-Z_]\w*$/.test(vn)) lineTempVars.add(vn);
                });
            }
            const lambdaRegex = /\blambda(?:\s+([^:]+))?:/g;
            let lamM;
            while ((lamM = lambdaRegex.exec(clean)) !== null) {
                if (lamM[1]) {
                    lamM[1].split(',').forEach(p => {
                        const pn = p.trim().replace(/^\*+/, '').split('=')[0].trim();
                        if (/^[a-zA-Z_]\w*$/.test(pn)) lineTempVars.add(pn);
                    });
                }
                pendingDefinedVars.forEach(vn => lineTempVars.add(vn));
                curScope.assigned.forEach(vn => lineTempVars.add(vn));
                rootScope.assigned.forEach(vn => lineTempVars.add(vn));
            }
            const excAsM = clean.match(/^except\b.*\bas\s+([a-zA-Z_]\w*)\s*:/);
            if (excAsM) {
                lineTempVars.add(excAsM[1]);
                pendingDefinedVars.push(excAsM[1]);
            }

            const identRegex = /\b([a-zA-Z_]\w*)\b/g;
            let idM;
            while ((idM = identRegex.exec(raw)) !== null) {
                const word = idM[1];
                const idx = idM.index;
                if (idx < minCheckIdx) continue;
                if (commentStart !== null && idx >= commentStart) continue;
                if (isInSpans(idx, stringSpans) && !isInSpans(idx, fstringExprSpans)) continue;
                if (idx > 0 && /[0-9.]/.test(raw[idx - 1])) continue;
                if (word === '_' || lineTempVars.has(word)) continue;

                const afterWord = raw.substring(idx + word.length);
                if (/^\s*=(?!=)/.test(afterWord)) {
                    const beforeWord = raw.substring(0, idx);
                    let pDepth = 0;
                    for (let k = 0; k < beforeWord.length; k++) {
                        if (isInSpans(k, stringSpans)) continue;
                        if (beforeWord[k] === '(') pDepth++;
                        else if (beforeWord[k] === ')') pDepth--;
                    }
                    if (pDepth > 0) continue;
                }

                const checkRes = checkIdentifierInScope(word, curScope);
                if (!checkRes.ok) {
                    const chainM = afterWord.match(/^(\s*\.\s*[a-zA-Z_]\w*)+/);
                    const errEnd = chainM ? idx + word.length + chainM[0].length : idx + word.length;
                    pushScopeError(lineIdx, idx, errEnd, checkRes.msg);
                } else if (importedModuleAliasesMap.has(word)) {
                    const realMod = importedModuleAliasesMap.get(word);
                    if (!doesModuleExist(realMod, document)) {
                        const chainM = afterWord.match(/^(\s*\.\s*[a-zA-Z_]\w*)+/);
                        const errEnd = chainM ? idx + word.length + chainM[0].length : idx + word.length;
                        pushScopeError(lineIdx, idx, errEnd, `ModuleNotFoundError: No module named '${realMod}'`);
                    } else {
                        const dotAttrM = afterWord.match(/^\s*\.\s*([a-zA-Z_]\w*)/);
                        if (dotAttrM) {
                            const attrName = dotAttrM[1];
                            const validAttrs = getModuleSymbolDetails(realMod, document);
                            if (!attrName.startsWith('__') && (isWorkspaceModule(realMod, document) || validAttrs.size > 0)) {
                                if (!validAttrs.has(attrName)) {
                                    const attrOffset = afterWord.indexOf(attrName);
                                    const attrStart = idx + word.length + (attrOffset !== -1 ? attrOffset : 1);
                                    pushScopeError(lineIdx, attrStart, attrStart + attrName.length, `AttributeError: module '${realMod}' has no attribute '${attrName}'`);
                                }
                            }
                        }
                    }
                }
            }

            for (const vn of pendingDefinedVars) {
                if (curScope === rootScope || curScope.globalsDeclared.has(vn)) {
                    rootScope.definedSoFar.add(vn);
                } else {
                    curScope.definedSoFar.add(vn);
                }
            }
            checkMultilineQuote = nextCheckTriple;
        }
    }

    // Static type diagnostics (Python-strict TypeError on str + non-str, item assignment, etc.)
    const inferredVarTypes = new Map();
    const inferOperandType = (tok) => {
        const s = tok.trim();
        if (/\.(?:partition|rpartition)\s*\([^)]*\)$/.test(s)) return 'tuple';
        if (/\.(?:split|rsplit|splitlines)\s*\([^)]*\)$/.test(s)) return 'list';
        if (/\.(?:isalpha|islower|isupper|isdigit|isnumeric|isalnum|isspace|startswith|endswith)\s*\([^)]*\)$/.test(s)) return 'bool';
        if (/\.(?:find|rfind|index|rindex|count)\s*\([^)]*\)$/.test(s)) return 'int';
        if (/\.(?:lower|upper|title|capitalize|swapcase|strip|lstrip|rstrip|ljust|rjust|center|zfill|replace|join|format)\s*\([^)]*\)$/.test(s)) return 'str';
        if (/^(?:[fFrRbB]{0,2}(?:"""[\s\S]*?"""|'''[\s\S]*?'''|'[^']*'|"[^"]*"))/.test(s) || /^(?:[fFrRbB]{0,2}["'].*["']\s*\*\s*\d+|\d+\s*\*\s*[fFrRbB]{0,2}["'].*["'])$/.test(s) || /^[fFrRbB]{0,2}["'].*["']\s*%/.test(s) || /^(?:chr|str|input)\s*\(/.test(s) || /^color\.[A-Z_]+$/.test(s)) return 'str';
        if (s === 'True' || s === 'False' || /^bool\s*\(/.test(s)) return 'bool';
        if (/^-?\d+$/.test(s) || /^0[xXbBoO][0-9a-fA-F]+$/.test(s) || /^(?:ord|len|int|input_num)\s*\(/.test(s)) return 'int';
        if (/^-?\d+\.\d+$/.test(s) || /^float\s*\(/.test(s)) return 'float';
        if ((s.startsWith('[') && s.endsWith(']')) || /^(?:list|sorted)\s*\(/.test(s)) return 'list';
        if (/^tuple\s*\(/.test(s) || (s.startsWith('(') && s.endsWith(')') && hasTopLevelComma(s.slice(1, -1)))) return 'tuple';
        if (/^(?:set|frozenset)\s*\(/.test(s)) return 'set';
        if (s.startsWith('{') && s.endsWith('}')) return s.includes(':') || s === '{}' ? 'dict' : 'set';
        if (/^dict\s*\(/.test(s)) return 'dict';
        if (/^range\s*\(/.test(s)) return 'range';
        if (/^[a-zA-Z_]\w*$/.test(s)) return inferredVarTypes.get(s) || null;
        return null;
    };
    let activeTryIndent = -1;
    let typeMultilineQuote = null;
    for (let lineIndex = 0; lineIndex < document.lineCount; lineIndex++) {
        const rawLine = document.lineAt(lineIndex).text;
        if (typeMultilineQuote) {
            typeMultilineQuote = scanLineTripleQuoteState(rawLine, typeMultilineQuote);
            continue;
        }
        const clean = removeComment(rawLine);
        const nextTypeTriple = scanLineTripleQuoteState(rawLine, null);
        if (!clean) {
            typeMultilineQuote = nextTypeTriple;
            continue;
        }

        const curInd = getIndent(rawLine);
        if (/^try\s*:/.test(clean)) {
            if (activeTryIndent < 0) activeTryIndent = curInd;
        } else if (activeTryIndent >= 0 && curInd <= activeTryIndent && !/^(?:except|finally)\b/.test(clean)) {
            activeTryIndent = -1;
        }

        const simpleAssign = clean.match(/^([a-zA-Z_]\w*)\s*=\s*(.+)$/);
        if (simpleAssign) {
            const varName = simpleAssign[1];
            const rhs = simpleAssign[2].trim();
            const inferred = inferOperandType(rhs);
            if (inferred) {
                inferredVarTypes.set(varName, inferred);
            } else if (/\.(?:partition|rpartition)\s*\([^)]*\)$/.test(rhs)) {
                inferredVarTypes.set(varName, 'tuple');
            } else if (/\.(?:split|rsplit|splitlines)\s*\([^)]*\)$/.test(rhs)) {
                inferredVarTypes.set(varName, 'list');
            } else if (/\.(?:isalpha|islower|isupper|isdigit|isnumeric|isalnum|isspace|startswith|endswith)\s*\([^)]*\)$/.test(rhs)) {
                inferredVarTypes.set(varName, 'bool');
            } else if (/\.(?:find|rfind|index|rindex|count)\s*\([^)]*\)$/.test(rhs)) {
                inferredVarTypes.set(varName, 'int');
            } else if (/\.(?:lower|upper|title|capitalize|swapcase|strip|lstrip|rstrip|ljust|rjust|center|zfill|replace|join|format)\s*\([^)]*\)$/.test(rhs)) {
                inferredVarTypes.set(varName, 'str');
            } else if (/^(?:[fFrRbB]{0,2}['"]{1,3})/.test(rhs)) {
                inferredVarTypes.set(varName, 'str');
            } else if (rhs.startsWith('[') || /^(?:list|sorted)\s*\(/.test(rhs)) {
                inferredVarTypes.set(varName, 'list');
            } else if (/^tuple\s*\(/.test(rhs) || (rhs.startsWith('(') && hasTopLevelComma(rhs.slice(1, rhs.endsWith(')') ? -1 : rhs.length))) || (!rhs.startsWith('(') && !rhs.startsWith('[') && !rhs.startsWith('{') && hasTopLevelComma(rhs))) {
                inferredVarTypes.set(varName, 'tuple');
            } else if (/^(?:set|frozenset)\s*\(/.test(rhs)) {
                inferredVarTypes.set(varName, 'set');
            } else if (rhs.startsWith('{')) {
                inferredVarTypes.set(varName, (rhs === '{}' || rhs.includes(':')) ? 'dict' : 'set');
            } else if (/^dict\s*\(/.test(rhs)) {
                inferredVarTypes.set(varName, 'dict');
            } else if (/^range\s*\(/.test(rhs)) {
                inferredVarTypes.set(varName, 'range');
            }
        }

        // String subscript assignment check: string[1] = "R"
        const subAssign = clean.match(/^([a-zA-Z_]\w*)\s*\[[^\]]+\]\s*(?:[+\-*/%&|^]?=)(?!=)/);
        if (subAssign && activeTryIndent < 0) {
            const targetVar = subAssign[1];
            if (inferredVarTypes.get(targetVar) === 'str') {
                const startCol = rawLine.indexOf(targetVar);
                const diag = new vscode.Diagnostic(
                    new vscode.Range(lineIndex, startCol !== -1 ? startCol : 0, lineIndex, rawLine.length),
                    `TypeError: 'str' object does not support item assignment`,
                    vscode.DiagnosticSeverity.Error
                );
                diag.source = "Pyrefly";
                diagnostics.push(diag);
            }
        }

        // Binary '+' type mismatch check (str + int/float/bool/list or vice versa) outside string literals
        const { stringSpans: lineStrSpans } = parseLineSegments(rawLine);
        const binPlusRegex = /((?:[fFrRbB]{0,2}["'][^"']*["'])|-?\d+\.\d+|-?\d+|[a-zA-Z_]\w*(?:\s*\([^()]*\))?)\s*\+\s*((?:[fFrRbB]{0,2}["'][^"']*["'])|-?\d+\.\d+|-?\d+|[a-zA-Z_]\w*(?:\s*\([^()]*\))?)/g;
        let plusMatch;
        while ((plusMatch = binPlusRegex.exec(clean)) !== null) {
            if (activeTryIndent >= 0) break;
            const fullExpr = plusMatch[0];
            const exprPos = rawLine.indexOf(fullExpr);
            if (exprPos !== -1 && isInSpans(exprPos, lineStrSpans)) continue;
            const lType = inferOperandType(plusMatch[1]);
            const rType = inferOperandType(plusMatch[2]);
            if (lType && rType) {
                const startCol = exprPos !== -1 ? exprPos : 0;
                const endCol = exprPos !== -1 ? exprPos + fullExpr.length : rawLine.length;
                if (lType === 'str' && rType !== 'str') {
                    const diag = new vscode.Diagnostic(
                        new vscode.Range(lineIndex, startCol, lineIndex, endCol),
                        `TypeError: can only concatenate str (not "${rType}") to str`,
                        vscode.DiagnosticSeverity.Error
                    );
                    diag.source = "Pyrefly";
                    diagnostics.push(diag);
                } else if (rType === 'str' && lType !== 'str') {
                    const diag = new vscode.Diagnostic(
                        new vscode.Range(lineIndex, startCol, lineIndex, endCol),
                        `TypeError: unsupported operand type(s) for +: '${lType}' and 'str'`,
                        vscode.DiagnosticSeverity.Error
                    );
                    diag.source = "Pyrefly";
                    diagnostics.push(diag);
                }
            }
        }

        if (activeTryIndent < 0) {
            const chrRegex = /\bchr\s*\(\s*([^)]*?)\s*\)/g;
            let chrM;
            while ((chrM = chrRegex.exec(clean)) !== null) {
                const callPos = rawLine.indexOf(chrM[0]);
                if (callPos !== -1 && isInSpans(callPos, lineStrSpans)) continue;
                const argStr = chrM[1].trim();
                const startCol = callPos !== -1 ? callPos : 0;
                const endCol = callPos !== -1 ? callPos + chrM[0].length : rawLine.length;
                if (!argStr) {
                    const diag = new vscode.Diagnostic(
                        new vscode.Range(lineIndex, startCol, lineIndex, endCol),
                        `TypeError: chr() takes exactly one argument (0 given)`,
                        vscode.DiagnosticSeverity.Error
                    );
                    diag.source = "Pyrefly";
                    diagnostics.push(diag);
                } else {
                    const argType = inferOperandType(argStr);
                    if (argType && argType !== 'int') {
                        const diag = new vscode.Diagnostic(
                            new vscode.Range(lineIndex, startCol, lineIndex, endCol),
                            `TypeError: '${argType}' object cannot be interpreted as an integer`,
                            vscode.DiagnosticSeverity.Error
                        );
                        diag.source = "Pyrefly";
                        diagnostics.push(diag);
                    } else if (/^-?\d+$/.test(argStr)) {
                        const codeVal = parseInt(argStr, 10);
                        if (codeVal < 0 || codeVal > 0x10FFFF) {
                            const diag = new vscode.Diagnostic(
                                new vscode.Range(lineIndex, startCol, lineIndex, endCol),
                                `ValueError: chr() arg not in range(0x110000)`,
                                vscode.DiagnosticSeverity.Error
                            );
                            diag.source = "Pyrefly";
                            diagnostics.push(diag);
                        }
                    }
                }
            }
            const ordRegex = /\bord\s*\(\s*([^)]*?)\s*\)/g;
            let ordM;
            while ((ordM = ordRegex.exec(clean)) !== null) {
                const callPos = rawLine.indexOf(ordM[0]);
                if (callPos !== -1 && isInSpans(callPos, lineStrSpans)) continue;
                const argStr = ordM[1].trim();
                const startCol = callPos !== -1 ? callPos : 0;
                const endCol = callPos !== -1 ? callPos + ordM[0].length : rawLine.length;
                if (!argStr) {
                    const diag = new vscode.Diagnostic(
                        new vscode.Range(lineIndex, startCol, lineIndex, endCol),
                        `TypeError: ord() takes exactly one argument (0 given)`,
                        vscode.DiagnosticSeverity.Error
                    );
                    diag.source = "Pyrefly";
                    diagnostics.push(diag);
                } else {
                    const argType = inferOperandType(argStr);
                    if (argType && argType !== 'str') {
                        const diag = new vscode.Diagnostic(
                            new vscode.Range(lineIndex, startCol, lineIndex, endCol),
                            `TypeError: ord() expected string of length 1, but ${argType} found`,
                            vscode.DiagnosticSeverity.Error
                        );
                        diag.source = "Pyrefly";
                        diagnostics.push(diag);
                    }
                }
            }
        }
        typeMultilineQuote = nextTypeTriple;
    }

    diagnosticsCollection.set(document.uri, diagnostics);
}

// ====================================================================
// SEMANTIC TOKENS PROVIDER (ПОЛНАЯ ПОДСВЕТКА ФУНКЦИЙ И СИМВОЛОВ)
// ====================================================================
// index 0: variable
// index 1: function
// index 2: parameter
// index 3: property
// index 4: class
// index 5: module
// index 6: storage.type
const tokenTypes = ['variable', 'function', 'parameter', 'property', 'class', 'module', 'storage.type'];
const tokenModifiers = ['declaration', 'definition', 'readonly'];
const legend = new vscode.SemanticTokensLegend(tokenTypes, tokenModifiers);

function activate(context) {
    console.log("TensorLang Language Server activated with Full Dynamic Source-Code Discovery!");

    // Индексируем встроенные функции и документацию из исходников (с дебаунсом 250ms)
    const debouncedReloadDynamicDocs = debounce(() => reloadDynamicDocs(), DEBOUNCE_MS);
    const debouncedUpdateDiagnostics = debounce(doc => updateDiagnostics(doc), DEBOUNCE_MS);
    const v5Indexer = new AsyncWorkspaceIndexer();
    reloadDynamicDocs();

    // Следим за изменениями файлов .py и .tns в проекте
    const watcher = vscode.workspace.createFileSystemWatcher('**/*.{py,tns}');
    watcher.onDidChange(() => debouncedReloadDynamicDocs());
    watcher.onDidCreate(() => debouncedReloadDynamicDocs());
    watcher.onDidDelete(() => debouncedReloadDynamicDocs());
    context.subscriptions.push(watcher);

    vscode.workspace.onDidSaveTextDocument(doc => {
        if (doc.fileName.endsWith('.py') || doc.fileName.endsWith('.tns')) {
            debouncedReloadDynamicDocs();
        }
    }, null, context.subscriptions);

    const tnsSelector = [
        { language: 'tensorlang' },
        { language: 'python', pattern: '**/*.tns' },
        { pattern: '**/*.tns' }
    ];

    const tcssSelector = [
        { language: 'tcss' },
        { language: 'css', pattern: '**/*.tcss' },
        { pattern: '**/*.tcss' }
    ];

    // 1. Диагностика (250ms debounce на набор текста, без блокировки UI-потока)
    context.subscriptions.push(diagnosticsCollection);
    vscode.workspace.onDidOpenTextDocument(doc => updateDiagnostics(doc), null, context.subscriptions);
    vscode.workspace.onDidChangeTextDocument(e => debouncedUpdateDiagnostics(e.document), null, context.subscriptions);
    vscode.workspace.onDidCloseTextDocument(doc => diagnosticsCollection.delete(doc.uri), null, context.subscriptions);
    vscode.workspace.textDocuments.forEach(doc => updateDiagnostics(doc));

    registerV5Providers(vscode, context, tnsSelector, v5Indexer);

    // 2. SEMANTIC TOKENS PROVIDER
    const semanticTokensProvider = vscode.languages.registerDocumentSemanticTokensProvider(
        tnsSelector,
        {
            provideDocumentSemanticTokens(document, token) {
                const builder = new vscode.SemanticTokensBuilder(legend);
                const definedSymbols = collectDefinedSymbols(document);
                const docImports = parseDocumentImports(document);
                const definedClasses = new Set(BUILTIN_TYPES_SET);
                const definedFunctions = new Set();
                if (docImports.fromImports) {
                    for (const [impAlias, impInfo] of docImports.fromImports.entries()) {
                        const modName = impInfo.modName || impInfo.mod || impInfo.module;
                        const modDetails = getModuleSymbolDetails(modName, document);
                        const found = modDetails && modDetails.get ? modDetails.get(impInfo.origName) : null;
                        if (found) {
                            if (found.kind === 'function') definedFunctions.add(impAlias);
                            else if (found.kind === 'class') definedClasses.add(impAlias);
                        }
                    }
                }
                if (docImports.starImports) {
                    for (const starMod of docImports.starImports) {
                        const modDetails = getModuleSymbolDetails(starMod, document);
                        if (modDetails && modDetails.values) {
                            for (const sym of modDetails.values()) {
                                if (sym.kind === 'function') definedFunctions.add(sym.name);
                                else if (sym.kind === 'class') definedClasses.add(sym.name);
                            }
                        }
                    }
                }
                for (let lnIdx = 0; lnIdx < document.lineCount; lnIdx++) {
                    const lnText = document.lineAt(lnIdx).text;
                    const cm = lnText.match(/^\s*class\s+([a-zA-Z_]\w*)/);
                    if (cm) definedClasses.add(cm[1]);
                    const dm = lnText.match(/^\s*def\s+([a-zA-Z_]\w*)/);
                    if (dm) definedFunctions.add(dm[1]);
                    const lm = lnText.match(/^\s*([a-zA-Z_]\w*)\s*=\s*\(*\s*lambda\b/);
                    if (lm) definedFunctions.add(lm[1]);
                }

                let semMultilineQuote = null;
                for (let i = 0; i < document.lineCount; i++) {
                    const text = document.lineAt(i).text;
                    const trimText = text.trim();
                    if (semMultilineQuote) {
                        semMultilineQuote = scanLineTripleQuoteState(text, semMultilineQuote);
                        continue;
                    }
                    if (!trimText || trimText.startsWith('#')) continue;
                    if (/^(?:[fFrRbB]{1,2})?(?:'''|""")/.test(trimText)) {
                        semMultilineQuote = scanLineTripleQuoteState(text, null);
                        continue;
                    }
                    const nextSemTriple = scanLineTripleQuoteState(text, null);
                    if (trimText.startsWith('<') && !text.includes('{')) {
                        semMultilineQuote = nextSemTriple;
                        continue;
                    }

                    const { stringSpans, fstringExprSpans, commentStart } = parseLineSegments(text);

                    const identRegex = /\b([a-zA-Z_]\w*)\b/g;
                    let m;
                    while ((m = identRegex.exec(text)) !== null) {
                        const word = m[1];
                        const idx = m.index;

                        if (commentStart !== null && idx >= commentStart) continue;
                        if (isInSpans(idx, stringSpans) && !isInSpans(idx, fstringExprSpans)) continue;

                        const before = text.substring(0, idx);
                        const after = text.substring(idx + word.length);

                        if ((word === 'self' || word === 'cls') && !/\.\s*$/.test(before)) {
                            builder.push(i, idx, word.length, 6, 0); // 6 = storage.type (#569CD6)
                            continue;
                        }
                        if (word === 'def' || word === 'class' || word === 'lambda' || word === 'global' || word === 'nonlocal' || word === 'async' || word === 'await' || word === 'and' || word === 'or' || word === 'not' || word === 'is') {
                            builder.push(i, idx, word.length, 6, 0); // 6 = storage.type (#569CD6)
                            continue;
                        }
                        if (KEYWORDS.has(word)) continue;
                        if (CONSTANTS_SET.has(word) || DYNAMIC_CONSTANTS.has(word)) continue;
                        if (TNSX_TAGS[word] || word.startsWith('tnsx_')) continue;

                        // Декораторы (@property, @staticmethod, @age.setter, @abc.abstractmethod)
                        if (/^\s*@\s*$/.test(before)) {
                            if (isModule(word) && /^\s*\./.test(after)) {
                                builder.push(i, idx, word.length, 5, 0); // 5 = module
                            } else {
                                builder.push(i, idx, word.length, 1, 0); // 1 = function
                            }
                            continue;
                        }
                        if (/^\s*@[a-zA-Z_][\w.]*\.\s*$/.test(before)) {
                            builder.push(i, idx, word.length, 1, 0); // 1 = function
                            continue;
                        }

                        // Проверяем def func(...)
                        if (/def\s+$/.test(before)) {
                            builder.push(i, idx, word.length, 1, 1); // 1 = function, declaration
                            continue;
                        }

                        // Проверяем class Cls:
                        if (/class\s+$/.test(before)) {
                            builder.push(i, idx, word.length, 4, 1); // 4 = class
                            continue;
                        }

                        // Проверяем обращение к модулю: vga.pixel -> vga = module
                        const resolvedMod = docImports.moduleAliases.get(word) || word;
                        if (/^\s*from\s+$/.test(before) || (/^\s*import\s+/.test(text) && !/^\s*from\b/.test(text))) {
                            if (doesModuleExist(resolvedMod, document)) {
                                builder.push(i, idx, word.length, 5, 0); // 5 = module
                            }
                            continue;
                        }
                        if ((doesModuleExist(resolvedMod, document) || docImports.moduleAliases.has(word)) && (!/\.\s*$/.test(before)) && (/^\s*\./.test(after) || docImports.moduleAliases.has(word))) {
                            builder.push(i, idx, word.length, 5, 0); // 5 = module
                            continue;
                        }

                        // Проверяем метод или свойство после точки: vga.pixel(...), self.name, "52000".rjust(...)
                        const dotMatch = before.match(/([a-zA-Z_]\w*|[\]\)\}"'])\s*\.\s*$/);
                        if (dotMatch) {
                            if (dotMatch[1] === 'abc' && word === 'ABC') {
                                builder.push(i, idx, word.length, 4, 0); // 4 = class
                                continue;
                            }
                            if (/^\s*\(/.test(after) || getDoc(`${dotMatch[1]}.${word}`)) {
                                builder.push(i, idx, word.length, 1, 0); // 1 = function
                                continue;
                            }
                            builder.push(i, idx, word.length, 3, 0); // 3 = property
                            continue;
                        }

                        // Классы и встроенные типы (Person, int, str, float, bool, super, ABC...)
                        if (definedClasses.has(word)) {
                            builder.push(i, idx, word.length, 4, 0); // 4 = class (#4EC9B0)
                            continue;
                        }

                        // Проверяем встроенные функции и ссылки на локальные функции (print, len, range, filter, condition...)
                        if (isBuiltin(word) || definedFunctions.has(word)) {
                            builder.push(i, idx, word.length, 1, 0); // 1 = function
                            continue;
                        }

                        // Любой вызов функции func(...)
                        if (/^\s*\(/.test(after)) {
                            builder.push(i, idx, word.length, 1, 0); // 1 = function
                            continue;
                        }

                        if (/^[A-Z][A-Z0-9_]+$/.test(word) && word.length >= 2) {
                            builder.push(i, idx, word.length, 0, 4); // 0 = variable, readonly
                            continue;
                        }

                        // Присваивание переменной: x = ...
                        if (/^\s*([+\-*/%&|^]?=)(?!=)/.test(after)) {
                            builder.push(i, idx, word.length, 0, 1); // 0 = variable, definition
                            continue;
                        }

                        // Известные переменные и символы
                        if (definedSymbols.has(word)) {
                            builder.push(i, idx, word.length, 0, 0); // 0 = variable
                        }
                    }
                    semMultilineQuote = nextSemTriple;
                }
                return builder.build();
            }
        },
        legend
    );
    context.subscriptions.push(semanticTokensProvider);

    // 3. HOVER PROVIDER
    const tnsHoverProvider = vscode.languages.registerHoverProvider(tnsSelector, {
        provideHover(document, position, token) {
            try {
                const wordRange = document.getWordRangeAtPosition(position, /[a-zA-Z0-9_\.]+/);
                if (!wordRange) return null;

                const fullWord = document.getText(wordRange);
                const lineText = document.lineAt(position.line).text;
                const singleWordRange = document.getWordRangeAtPosition(position, /[a-zA-Z0-9_]+/);
                const wordAtCursor = singleWordRange ? document.getText(singleWordRange) : fullWord;

                function formatDocHover(doc, range) {
                    const md = new vscode.MarkdownString();
                    md.appendCodeblock(doc.sig, "python");
                    md.appendMarkdown(`*(${doc.kind})*\n\n${doc.desc}\n\n`);
                    if (doc.params && doc.params.length > 0) {
                        md.appendMarkdown(`**Параметры:**\n`);
                        doc.params.forEach(p => md.appendMarkdown(`- \`${p.name}\`: ${p.doc}\n`));
                        md.appendMarkdown(`\n`);
                    }
                    if (doc.returns) {
                        md.appendMarkdown(`**Возвращает:** \`${doc.returns}\`\n\n`);
                    }
                    if (doc.example) {
                        md.appendMarkdown(`**Пример:**\n`);
                        md.appendCodeblock(doc.example, "python");
                    }
                    return new vscode.Hover(md, range);
                }

                const docImports = parseDocumentImports(document);

                // 1. Проверяем полное имя (например, vga.pixel)
                const fullDoc = getDoc(fullWord);
                if (fullDoc) {
                    return formatDocHover(fullDoc, wordRange);
                }

                // 2. Проверяем префикс точки, если курсор на слове после точки: vga.[pixel], message.[hello]
                if (singleWordRange && singleWordRange.start.character > 0) {
                    const prevChar = lineText[singleWordRange.start.character - 1];
                    if (prevChar === '.') {
                        const prefixRange = document.getWordRangeAtPosition(
                            new vscode.Position(position.line, singleWordRange.start.character - 2),
                            /[a-zA-Z0-9_]+/
                        );
                        if (prefixRange) {
                            const modName = document.getText(prefixRange);
                            const realMod = docImports.moduleAliases.get(modName) || modName;
                            const combined = `${realMod}.${wordAtCursor}`;
                            const cDoc = getDoc(combined);
                            if (cDoc) {
                                return formatDocHover(cDoc, singleWordRange);
                            }
                            const modDetails = getModuleSymbolDetails(realMod, document);
                            if (modDetails.has(wordAtCursor)) {
                                const symInfo = modDetails.get(wordAtCursor);
                                return formatDocHover({
                                    sig: symInfo.sig ? symInfo.sig.replace(/^def\s+/, `def ${realMod}.`) : `(${symInfo.kind}) ${realMod}.${wordAtCursor}`,
                                    kind: symInfo.kind === 'constant' ? `Константа модуля ${realMod}` : `Функция модуля ${realMod}`,
                                    desc: symInfo.desc || `Символ \`${wordAtCursor}\` модуля \`${realMod}\`.`,
                                    params: symInfo.parsedParams || [],
                                    returns: symInfo.returns || symInfo.type || '',
                                    example: symInfo.example || ''
                                }, singleWordRange);
                            }
                        }
                        const mDoc = getDoc('str.' + wordAtCursor) || getDoc(wordAtCursor);
                        if (mDoc) {
                            return formatDocHover(mDoc, singleWordRange);
                        }
                    }
                }

                // 3. Проверяем имя функции/символа под курсором (например, type)
                const curDoc = getDoc(wordAtCursor);
                if (curDoc) {
                    return formatDocHover(curDoc, singleWordRange);
                }

                // 3b. Проверяем импортированные символы (`from message import hello, print_message`)
                if (docImports.fromImports.has(wordAtCursor)) {
                    const impInfo = docImports.fromImports.get(wordAtCursor);
                    const directImpDoc = getDoc(`${impInfo.modName}.${impInfo.origName}`);
                    if (directImpDoc) {
                        return formatDocHover(directImpDoc, singleWordRange);
                    }
                    const modDetails = getModuleSymbolDetails(impInfo.modName, document);
                    const symInfo = modDetails.get(impInfo.origName);
                    if (symInfo) {
                        return formatDocHover({
                            sig: symInfo.sig || `(${symInfo.kind}) ${wordAtCursor}`,
                            kind: `Импортировано из модуля ${impInfo.modName}`,
                            desc: symInfo.desc || `Импортировано из модуля \`${impInfo.modName}\`.`,
                            params: symInfo.parsedParams || [],
                            returns: symInfo.returns || symInfo.type || '',
                            example: symInfo.example || ''
                        }, singleWordRange);
                    }
                    const md = new vscode.MarkdownString();
                    md.appendCodeblock(`(imported) ${wordAtCursor} (from ${impInfo.modName})`, "python");
                    md.appendMarkdown(`Импортировано из модуля \`${impInfo.modName}\``);
                    return new vscode.Hover(md, singleWordRange);
                }
                for (const starMod of docImports.starImports) {
                    const starDoc = getDoc(`${starMod}.${wordAtCursor}`);
                    if (starDoc) {
                        return formatDocHover(starDoc, singleWordRange);
                    }
                    const modDetails = getModuleSymbolDetails(starMod, document);
                    if (modDetails.has(wordAtCursor)) {
                        const symInfo = modDetails.get(wordAtCursor);
                        return formatDocHover({
                            sig: symInfo.sig || `(${symInfo.kind}) ${wordAtCursor}`,
                            kind: `Импортировано из модуля ${starMod}`,
                            desc: symInfo.desc || `Импортировано из модуля \`${starMod}\`.`,
                            params: symInfo.parsedParams || [],
                            returns: symInfo.returns || symInfo.type || '',
                            example: symInfo.example || ''
                        }, singleWordRange);
                    }
                }

                // 4. Модули и псевдонимы модулей (`import message as mes`)
                const resolvedMod = docImports.moduleAliases.get(wordAtCursor) || wordAtCursor;
                const modSymCheck = getModuleSymbolDetails(resolvedMod, document);
                if (isModule(resolvedMod) || docImports.moduleAliases.has(wordAtCursor) || modSymCheck.size > 0) {
                    const modDesc = DYNAMIC_MODULES.get(resolvedMod) || MODULES[resolvedMod] || `Модуль \`${resolvedMod}\` (${modSymCheck.size} символов)`;
                    const exportedNames = Array.from(modSymCheck.keys()).slice(0, 24).map(s => `\`${s}\``).join(', ');
                    const symPreview = exportedNames ? `\n\n**Экспортируемые символы:** ${exportedNames}${modSymCheck.size > 24 ? ', ...' : ''}` : '';
                    const md = new vscode.MarkdownString();
                    md.appendCodeblock(resolvedMod === wordAtCursor ? `(module) ${wordAtCursor}` : `(module) ${wordAtCursor} -> ${resolvedMod}`, "python");
                    md.appendMarkdown(`**Модуль TensorLang / Python:**\n\n${modDesc}${symPreview}`);
                    return new vscode.Hover(md, singleWordRange);
                }

                // 5. TNSX Теги
                if (TNSX_TAGS[wordAtCursor]) {
                    const md = new vscode.MarkdownString();
                    md.appendCodeblock(`<${wordAtCursor} ... />`, "html");
                    md.appendMarkdown(`**UI-компонент TNSX:**\n\n${TNSX_TAGS[wordAtCursor]}`);
                    return new vscode.Hover(md, singleWordRange);
                }

                // 6. Локальные функции, классы и lambda-функции в файле (с комментариями, docstring и телом функции)
                function extractLocalFuncHover(defLineIdx0, fnName, rawParams) {
                    const totalL = document.lineCount;
                    const defLine = document.lineAt(defLineIdx0).text;
                    const defIndent = defLine.length - defLine.trimStart().length;
                    const commentLines = [];
                    for (let k = defLineIdx0 - 1; k >= 0; k--) {
                        const prevTrim = document.lineAt(k).text.trim();
                        if (prevTrim.startsWith('#')) {
                            commentLines.unshift(prevTrim.replace(/^#+\s*/, ''));
                        } else if (prevTrim.startsWith('@')) {
                            continue;
                        } else {
                            break;
                        }
                    }
                    let docstringText = '';
                    const bodyLines = [];
                    let k = defLineIdx0 + 1;
                    if (k < totalL) {
                        const firstBodyTrim = document.lineAt(k).text.trim();
                        const qMatch = firstBodyTrim.match(/^("""|''')([\s\S]*)$/);
                        if (qMatch) {
                            const q = qMatch[1];
                            const afterQ = qMatch[2];
                            if (afterQ.endsWith(q) && afterQ.length >= 3) {
                                docstringText = afterQ.slice(0, -3).trim();
                                k++;
                            } else {
                                const dsParts = [afterQ];
                                k++;
                                while (k < totalL) {
                                    const curL = document.lineAt(k).text;
                                    const endIdx = curL.indexOf(q);
                                    if (endIdx >= 0) {
                                        dsParts.push(curL.slice(0, endIdx));
                                        k++;
                                        break;
                                    }
                                    dsParts.push(curL.trim());
                                    k++;
                                }
                                docstringText = dsParts.join('\n').trim();
                            }
                        }
                    }
                    let inferredRet = 'None';
                    for (; k < totalL; k++) {
                        const rawB = document.lineAt(k).text;
                        const trimB = rawB.trim();
                        if (!trimB) continue;
                        const indB = rawB.length - rawB.trimStart().length;
                        if (indB <= defIndent && !trimB.startsWith('#')) break;
                        if (bodyLines.length < 8) bodyLines.push(rawB);
                        const retM = trimB.match(/^return(?:\s+(.+))?$/);
                        if (retM && retM[1]) inferredRet = inferType(retM[1]);
                    }
                    const userDoc = docstringText || commentLines.join('\n').trim();
                    const md = new vscode.MarkdownString();
                    md.appendCodeblock(`(function) def ${fnName}(${rawParams}) -> ${inferredRet}`, "python");
                    md.appendMarkdown(`*(Пользовательская функция, строка ${defLineIdx0 + 1})*\n\n${userDoc || 'Пользовательская функция в текущем модуле.'}\n\n`);
                    if (bodyLines.length > 0) {
                        md.appendMarkdown(`**Тело функции:**\n`);
                        md.appendCodeblock(`${defLine}\n${bodyLines.join('\n')}`, "python");
                    }
                    return new vscode.Hover(md, singleWordRange);
                }

                const funcRegex = new RegExp(`^\\s*def\\s+(${wordAtCursor})\\s*\\(([^)]*)\\):`);
                const classRegex = new RegExp(`^\\s*class\\s+(${wordAtCursor})(?:\\s*\\(([^)]*)\\))?\\s*:`);
                const lambdaHoverRegex = new RegExp(`^\\s*(${wordAtCursor})\\s*=\\s*\\(*\\s*lambda(?:\\s+([^:]*))?:\\s*(.+)$`);
                for (let i = 0; i < document.lineCount; i++) {
                    const line = document.lineAt(i).text;
                    const m = line.match(funcRegex);
                    if (m) {
                        return extractLocalFuncHover(i, m[1], m[2]);
                    }
                    const cm = line.match(classRegex);
                    if (cm) {
                        const bases = cm[2] ? `(${cm[2]})` : '';
                        const md = new vscode.MarkdownString();
                        md.appendCodeblock(`(class) class ${cm[1]}${bases}`, "python");
                        md.appendMarkdown(`*Класс, определён в строке ${i + 1}*`);
                        return new vscode.Hover(md, singleWordRange);
                    }
                    const lm = line.match(lambdaHoverRegex);
                    if (lm) {
                        const lParams = (lm[2] || '').trim();
                        const md = new vscode.MarkdownString();
                        md.appendCodeblock(`(function) ${lm[1]}(${lParams}) -> any`, "python");
                        md.appendMarkdown(`*Анонимная функция (lambda), определена в строке ${i + 1}:*\n`);
                        md.appendCodeblock(line.trim(), "python");
                        return new vscode.Hover(md, singleWordRange);
                    }
                }

                // 7. Локальные переменные и поля классов (включая аннотации типов `name: str` / `age: int = 18`)
                const annVarRegex = new RegExp(`^\\s*(${wordAtCursor})\\s*:\\s*([a-zA-Z_][\\w.\\[\\], |]*)(?:\\s*=\\s*(.+))?$`);
                const varRegex = new RegExp(`^\\s*(${wordAtCursor})(?:\\s*\\[[^\\]]+\\])*\\s*=\\s*(.+)$`);
                for (let i = 0; i < document.lineCount; i++) {
                    const line = document.lineAt(i).text;
                    const am = line.match(annVarRegex);
                    if (am) {
                        const varName = am[1];
                        const annType = am[2].trim();
                        const md = new vscode.MarkdownString();
                        md.appendCodeblock(`(field/variable) ${varName}: ${annType}`, "python");
                        md.appendMarkdown(`*Объявлено в строке ${i + 1}:*\n`);
                        md.appendCodeblock(line.trim(), "python");
                        return new vscode.Hover(md, singleWordRange);
                    }
                    const m = line.match(varRegex);
                    if (m) {
                        const varName = m[1];
                        const rhs = m[2].trim();
                        const vType = inferType(rhs);
                        const md = new vscode.MarkdownString();
                        md.appendCodeblock(`(variable) ${varName}: ${vType}`, "python");
                        md.appendMarkdown(`*Объявлена в строке ${i + 1}:*\n`);
                        md.appendCodeblock(line.trim(), "python");
                        return new vscode.Hover(md, singleWordRange);
                    }
                }

                return null;
            } catch (err) {
                console.error("TensorLang Hover error:", err);
                return null;
            }
        }
    });

    // 4. DEFINITION PROVIDER (F12 / Ctrl+Click, включая переход в импортированные модули)
    const tnsDefinitionProvider = vscode.languages.registerDefinitionProvider(tnsSelector, {
        provideDefinition(document, position, token) {
            const wordRange = document.getWordRangeAtPosition(position, /[a-zA-Z0-9_]+/);
            if (!wordRange) return null;
            const word = document.getText(wordRange);

            const funcRegex = new RegExp(`^\\s*def\\s+(${word})\\s*\\(`);
            const classRegex = new RegExp(`^\\s*class\\s+(${word})\\b`);
            const varRegex = new RegExp(`^\\s*(${word})(?:\\s*\\[[^\\]]+\\])*\\s*(?::\\s*[a-zA-Z_][\\w.\\[\\], |]*\\s*)?=\\s*`);
            for (let i = 0; i < document.lineCount; i++) {
                const line = document.lineAt(i).text;
                if (funcRegex.test(line) || classRegex.test(line) || varRegex.test(line)) {
                    const col = Math.max(0, line.indexOf(word));
                    return new vscode.Location(document.uri, new vscode.Position(i, col));
                }
            }

            // Поиск в файлах модулей рабочего пространства
            const searchDirs = getWorkspaceModuleSearchDirs(document);
            const docImports = parseDocumentImports(document);
            const candidateMods = new Set();
            if (docImports.fromImports.has(word)) {
                candidateMods.add(docImports.fromImports.get(word).modName);
            }
            for (const sm of docImports.starImports) candidateMods.add(sm);
            for (const rm of docImports.moduleAliases.values()) candidateMods.add(rm);

            for (const modName of candidateMods) {
                const modRel = modName.replace(/^\.+/, '').replace(/\./g, path.sep);
                for (const dir of searchDirs) {
                    for (const ext of ['.tns', '.py']) {
                        const cand = path.join(dir, modRel + ext);
                        if (fs.existsSync(cand)) {
                            try {
                                const lines = fs.readFileSync(cand, 'utf8').split(/\r?\n/);
                                for (let i = 0; i < lines.length; i++) {
                                    const ln = lines[i];
                                    if (funcRegex.test(ln) || classRegex.test(ln) || varRegex.test(ln)) {
                                        const col = Math.max(0, ln.indexOf(word));
                                        return new vscode.Location(vscode.Uri.file(cand), new vscode.Position(i, col));
                                    }
                                }
                            } catch (e) {}
                        }
                    }
                }
            }

            return null;
        }
    });

    // 5. SIGNATURE HELP PROVIDER (с поддержкой вложенных вызовов, псевдонимов модулей и локальных функций)
    const tnsSignatureHelpProvider = vscode.languages.registerSignatureHelpProvider(
        tnsSelector,
        {
            provideSignatureHelp(document, position, token, context) {
                const lineText = document.lineAt(position.line).text;
                const lineUntilPos = lineText.substring(0, position.character);

                let parenDepth = 0;
                let openParenIdx = -1;
                let activeParam = 0;
                for (let i = lineUntilPos.length - 1; i >= 0; i--) {
                    const ch = lineUntilPos[i];
                    if (ch === ')' || ch === ']' || ch === '}') {
                        parenDepth++;
                    } else if (ch === '(' || ch === '[' || ch === '{') {
                        if (parenDepth > 0) {
                            parenDepth--;
                        } else if (ch === '(') {
                            openParenIdx = i;
                            break;
                        }
                    } else if (ch === ',' && parenDepth === 0) {
                        activeParam++;
                    }
                }
                if (openParenIdx < 0) return null;

                const beforeParen = lineUntilPos.substring(0, openParenIdx);
                const fnMatch = beforeParen.match(/([a-zA-Z_][a-zA-Z0-9_\.]*)\s*$/);
                if (!fnMatch) return null;

                const rawFnName = fnMatch[1];
                const docImports = parseDocumentImports(document);
                let resolvedFnName = rawFnName;
                if (rawFnName.includes('.')) {
                    const dotI = rawFnName.indexOf('.');
                    const pMod = rawFnName.slice(0, dotI);
                    const rest = rawFnName.slice(dotI + 1);
                    if (docImports.moduleAliases.has(pMod)) {
                        resolvedFnName = `${docImports.moduleAliases.get(pMod)}.${rest}`;
                    }
                } else if (docImports.fromImports.has(rawFnName)) {
                    const impInfo = docImports.fromImports.get(rawFnName);
                    resolvedFnName = `${impInfo.modName}.${impInfo.origName}`;
                }

                let doc = getDoc(resolvedFnName) || getDoc(rawFnName);
                if (!doc && !rawFnName.includes('.')) {
                    const localDefRe = new RegExp(`^\\s*def\\s+(${rawFnName})\\s*\\(([^)]*)\\):`);
                    for (let li = 0; li < document.lineCount; li++) {
                        const dm = document.lineAt(li).text.match(localDefRe);
                        if (dm) {
                            const pNames = dm[2].split(',').map(p => p.trim()).filter(Boolean);
                            doc = {
                                sig: `def ${dm[1]}(${dm[2]})`,
                                desc: `Пользовательская функция (определена в строке ${li + 1}).`,
                                params: pNames.map(p => ({ name: p, doc: `Параметр функции ${dm[1]}().` }))
                            };
                            break;
                        }
                    }
                }
                if (!doc) return null;

                const sigHelp = new vscode.SignatureHelp();
                const sigInfo = new vscode.SignatureInformation(doc.sig, new vscode.MarkdownString(doc.desc));

                if (doc.params && doc.params.length > 0) {
                    sigInfo.parameters = doc.params.map(p => new vscode.ParameterInformation(p.name, p.doc));
                }

                sigHelp.signatures = [sigInfo];
                sigHelp.activeSignature = 0;
                sigHelp.activeParameter = Math.min(activeParam, Math.max(0, (sigInfo.parameters ? sigInfo.parameters.length - 1 : 0)));

                return sigHelp;
            }
        },
        '(', ','
    );

    // 6. COMPLETION ITEM PROVIDER
    const tnsCompletionProvider = vscode.languages.registerCompletionItemProvider(
        tnsSelector,
        {
            provideCompletionItems(document, position, token, context) {
                const lineText = document.lineAt(position.line).text;
                const lineUntilPos = lineText.substring(0, position.character);
                if (lineUntilPos.endsWith('<') && !/^\s*<$/.test(lineUntilPos)) {
                    return [];
                }
                const items = [];

                // Парсинг классов, методов, @property, @staticmethod и полей в текущем документе для ООП IntelliSense
                const docClasses = new Map();
                const docVarClasses = new Map();
                {
                    let curCls = null;
                    let curClsIndent = -1;
                    let pendingProp = false;
                    let pendingStatic = false;
                    for (let li = 0; li < document.lineCount; li++) {
                        const rawL = document.lineAt(li).text;
                        const trimL = rawL.trim();
                        if (!trimL || trimL.startsWith('#')) continue;
                        const indL = rawL.length - rawL.trimStart().length;
                        if (curCls && indL <= curClsIndent && !trimL.startsWith('@')) {
                            curCls = null;
                        }
                        const cMatch = rawL.match(/^(\s*)class\s+([a-zA-Z_]\w*)(?:\s*\(([^)]*)\))?\s*:/);
                        if (cMatch) {
                            const cName = cMatch[2];
                            const bases = (cMatch[3] || '').split(',').map(b => b.trim()).filter(Boolean);
                            curCls = { name: cName, bases: bases, methods: new Map(), properties: new Set(), attrs: new Set(), line: li };
                            curClsIndent = cMatch[1].length;
                            docClasses.set(cName, curCls);
                            pendingProp = false;
                            pendingStatic = false;
                            continue;
                        }
                        if (curCls) {
                            if (trimL === '@property') { pendingProp = true; continue; }
                            if (trimL === '@staticmethod') { pendingStatic = true; continue; }
                            if (trimL.startsWith('@')) { continue; }
                            const mMatch = rawL.match(/^\s*def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\)/);
                            if (mMatch) {
                                const mName = mMatch[1];
                                const mParams = mMatch[2].split(',').map(p => p.trim()).filter(Boolean);
                                const userParams = pendingStatic ? mParams : mParams.slice(1);
                                if (pendingProp) {
                                    curCls.properties.add(mName);
                                    curCls.attrs.add(mName);
                                } else if (!curCls.properties.has(mName)) {
                                    curCls.methods.set(mName, { params: userParams.join(', '), allParams: mParams.join(', '), isStatic: pendingStatic, line: li });
                                }
                                pendingProp = false;
                                pendingStatic = false;
                                continue;
                            }
                            const selfAttrM = rawL.match(/\bself\.([a-zA-Z_]\w*)\s*=/);
                            if (selfAttrM) curCls.attrs.add(selfAttrM[1]);
                            const clsAttrM = rawL.match(/^\s*([a-zA-Z_]\w*)\s*=(?!=)/);
                            if (clsAttrM && indL > curClsIndent && !rawL.slice(0, rawL.indexOf('=')).includes('.')) {
                                curCls.attrs.add(clsAttrM[1]);
                            }
                            const annAttrM = rawL.match(/^\s*([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_][\w.\[\], |]*)(?:\s*=(?!=)\s*(.*))?$/);
                            if (annAttrM && indL > curClsIndent && !KEYWORDS.has(annAttrM[1])) {
                                curCls.attrs.add(annAttrM[1]);
                            }
                        }
                    }
                    for (let li = 0; li < document.lineCount; li++) {
                        const rawL = document.lineAt(li).text;
                        const instM = rawL.match(/^\s*([a-zA-Z_]\w*)\s*=\s*([a-zA-Z_]\w*)\s*\(/);
                        if (instM && docClasses.has(instM[2])) {
                            docVarClasses.set(instM[1], instM[2]);
                        }
                        const excAsM = rawL.match(/^\s*except\s+([a-zA-Z_]\w*)\s+as\s+([a-zA-Z_]\w*)\s*:/);
                        if (excAsM && docClasses.has(excAsM[1])) {
                            docVarClasses.set(excAsM[2], excAsM[1]);
                        }
                    }
                }

                function collectClassMembers(clsName, visited = new Set()) {
                    const res = { methods: new Map(), properties: new Set(), attrs: new Set() };
                    if (!clsName || visited.has(clsName) || !docClasses.has(clsName)) return res;
                    visited.add(clsName);
                    const cObj = docClasses.get(clsName);
                    for (const [k, v] of cObj.methods) res.methods.set(k, v);
                    for (const p of cObj.properties) res.properties.add(p);
                    for (const a of cObj.attrs) res.attrs.add(a);
                    for (const b of cObj.bases) {
                        const bRes = collectClassMembers(b, visited);
                        for (const [k, v] of bRes.methods) if (!res.methods.has(k)) res.methods.set(k, v);
                        for (const p of bRes.properties) res.properties.add(p);
                        for (const a of bRes.attrs) res.attrs.add(a);
                    }
                    return res;
                }

                function findEnclosingClass(lineIdx0) {
                    let best = null;
                    for (const cObj of docClasses.values()) {
                        if (cObj.line <= lineIdx0) {
                            if (!best || cObj.line > best.line) best = cObj;
                        }
                    }
                    return best;
                }

                // 1. Декораторы после `@` (@dataclass, @property, @staticmethod, @abstractmethod, @<prop>.setter)
                const decMatch = lineUntilPos.match(/^\s*@([a-zA-Z0-9_.]*)$/);
                if (decMatch) {
                    const decItems = [
                        { label: 'irq.handler', detail: '@irq.handler(vec) — обработчик прерывания ISR (модуль irq)', insertText: 'irq.handler(${1:0x20})' },
                        { label: 'dataclass', detail: '@dataclass — объявить data-класс (модуль dataclasses)', insertText: 'dataclass' },
                        { label: 'property', detail: '@property — объявить метод свойством-геттером', insertText: 'property' },
                        { label: 'staticmethod', detail: '@staticmethod — объявить статический метод класса', insertText: 'staticmethod' },
                        { label: 'abstractmethod', detail: '@abstractmethod — объявить абстрактный метод', insertText: 'abstractmethod' },
                        { label: 'abc.abstractmethod', detail: '@abc.abstractmethod — объявить абстрактный метод (модуль abc)', insertText: 'abc.abstractmethod' }
                    ];
                    const encCls = findEnclosingClass(position.line);
                    if (encCls) {
                        for (const propName of encCls.properties) {
                            decItems.unshift({
                                label: `${propName}.setter`,
                                detail: `@${propName}.setter — сеттер для свойства ${propName}`,
                                insertText: `${propName}.setter\ndef ${propName}(self, \${1:value}):\n\t\${0:pass}`
                            });
                        }
                    }
                    for (const d of decItems) {
                        const item = new vscode.CompletionItem(d.label, vscode.CompletionItemKind.Method);
                        item.detail = d.detail;
                        item.insertText = new vscode.SnippetString(d.insertText);
                        items.push(item);
                    }
                    return items;
                }

                // 2. Автодополнение `super().<method>`
                const superDotMatch = lineUntilPos.match(/\bsuper\s*\(\s*\)\.\s*([a-zA-Z_]\w*)?$/);
                if (superDotMatch) {
                    const encCls = findEnclosingClass(position.line);
                    const seenSuper = new Set();
                    if (encCls) {
                        for (const bName of encCls.bases) {
                            const bMembers = collectClassMembers(bName);
                            for (const [mName, mInfo] of bMembers.methods) {
                                if (seenSuper.has(mName)) continue;
                                seenSuper.add(mName);
                                const item = new vscode.CompletionItem(mName, vscode.CompletionItemKind.Method);
                                item.sortText = mName === '__init__' ? '00___init__' : '01_' + mName;
                                item.detail = `(method) ${bName}.${mName}(${mInfo.params})`;
                                item.insertText = new vscode.SnippetString(mInfo.params ? `${mName}(\${1:${mInfo.params}})` : `${mName}()`);
                                items.push(item);
                            }
                        }
                    }
                    if (!seenSuper.has('__init__')) {
                        const item = new vscode.CompletionItem('__init__', vscode.CompletionItemKind.Constructor);
                        item.sortText = '00___init__';
                        item.detail = 'super().__init__(...)';
                        item.insertText = new vscode.SnippetString('__init__($1)');
                        items.push(item);
                    }
                    return items;
                }

                // 2b. Автодополнение для `from <module> import ...`
                const fromImportLineMatch = lineUntilPos.match(/^\s*from\s+([a-zA-Z_.][\w.]*)\s+import\s+(?:[a-zA-Z_]\w*\s*(?:\s+as\s+[a-zA-Z_]\w*)?\s*,\s*)*([a-zA-Z_]\w*)?$/);
                if (fromImportLineMatch) {
                    const targetMod = fromImportLineMatch[1];
                    const modDetails = getModuleSymbolDetails(targetMod, document);
                    for (const [symName, symInfo] of modDetails) {
                        const isFn = symInfo.kind === 'function';
                        const isCls = symInfo.kind === 'class';
                        const item = new vscode.CompletionItem(
                            symName,
                            isFn
                                ? vscode.CompletionItemKind.Function
                                : isCls
                                    ? vscode.CompletionItemKind.Class
                                    : symInfo.kind === 'constant'
                                        ? vscode.CompletionItemKind.Constant
                                        : vscode.CompletionItemKind.Variable
                        );
                        item.sortText = "00_" + symName;
                        item.detail = symInfo.sig || `(${symInfo.kind}) ${targetMod}.${symName}`;
                        item.documentation = new vscode.MarkdownString(symInfo.desc || `Символ \`${symName}\` из модуля \`${targetMod}\``);
                        items.push(item);
                    }
                    return items;
                }

                // 2c. Автодополнение имени модуля в `import <module>` или `from <module>`
                const modStmtMatch = lineUntilPos.match(/^\s*(?:import|from)\s+([a-zA-Z_]\w*)?$/);
                if (modStmtMatch) {
                    const seenMods = new Set();
                    const addModItem = (mName, desc) => {
                        if (!mName || seenMods.has(mName)) return;
                        seenMods.add(mName);
                        const item = new vscode.CompletionItem(mName, vscode.CompletionItemKind.Module);
                        item.sortText = "00_" + mName;
                        item.detail = desc || `(module) ${mName}`;
                        items.push(item);
                    };
                    for (const mName of Object.keys(BUILTIN_VIRTUAL_MODULE_SYMBOLS)) {
                        addModItem(mName, MODULES[mName] || `Стандартный модуль ${mName}`);
                    }
                    for (const [mName, desc] of DYNAMIC_MODULES) {
                        addModItem(mName, desc);
                    }
                    for (const [mName, desc] of Object.entries(MODULES)) {
                        addModItem(mName, desc);
                    }
                    return items;
                }

                // Автодополнение модулей: vga.pixel, os.cat, message.hello, message.print_message
                const dotMatch = lineUntilPos.match(/([a-zA-Z_]\w*)\.\s*([a-zA-Z_]\w*)?$/);
                if (dotMatch) {
                    const modName = dotMatch[1];
                    const docImports = parseDocumentImports(document);
                    const realModName = docImports.moduleAliases.get(modName) || modName;
                    const seenMethods = new Set();

                    // 1. Все символы модуля (переменные, константы, функции, классы из файлов проекта, открытых вкладок и виртуальных модулей)
                    const modSymbolDetails = getModuleSymbolDetails(realModName, document);
                    for (const [symName, symInfo] of modSymbolDetails) {
                        seenMethods.add(symName);
                        const isFn = symInfo.kind === 'function';
                        const isCls = symInfo.kind === 'class';
                        const item = new vscode.CompletionItem(
                            symName,
                            isFn
                                ? vscode.CompletionItemKind.Function
                                : isCls
                                    ? vscode.CompletionItemKind.Class
                                    : symInfo.kind === 'constant'
                                        ? vscode.CompletionItemKind.Constant
                                        : vscode.CompletionItemKind.Variable
                        );
                        item.sortText = (isFn || isCls ? '00_02_' : '00_01_') + symName;
                        item.detail = symInfo.sig || `(${symInfo.kind}) ${realModName}.${symName}`;
                        item.documentation = new vscode.MarkdownString(symInfo.desc || `Символ \`${symName}\` из модуля \`${realModName}\``);
                        if (isFn) {
                            const hasParams = Boolean(symInfo.params && symInfo.params.trim());
                            item.insertText = new vscode.SnippetString(hasParams ? `${symName}($1)` : `${symName}()`);
                        } else {
                            item.insertText = symName;
                        }
                        items.push(item);
                    }

                    // 2. Динамические функции модуля
                    if (DYNAMIC_MODULE_FUNCTIONS.has(realModName)) {
                        for (const [mName, doc] of DYNAMIC_MODULE_FUNCTIONS.get(realModName)) {
                            if (seenMethods.has(mName)) continue;
                            seenMethods.add(mName);
                            const item = new vscode.CompletionItem(mName, vscode.CompletionItemKind.Method);
                            item.detail = doc.sig;
                            item.documentation = new vscode.MarkdownString(doc.desc);
                            item.insertText = new vscode.SnippetString(`${mName}($1)`);
                            items.push(item);
                        }
                    }

                    // 3. Статические функции модуля
                    for (const [key, doc] of Object.entries(STATIC_DOCS)) {
                        if (key.startsWith(realModName + ".")) {
                            const methodName = key.substring(realModName.length + 1);
                            if (!seenMethods.has(methodName)) {
                                seenMethods.add(methodName);
                                const item = new vscode.CompletionItem(methodName, vscode.CompletionItemKind.Method);
                                item.detail = doc.sig;
                                item.documentation = new vscode.MarkdownString(doc.desc);
                                item.insertText = new vscode.SnippetString(`${methodName}($1)`);
                                items.push(item);
                            }
                        }
                    }

                    if (realModName === "color") {
                        for (const colorName of Object.keys(VGA_COLORS)) {
                            const item = new vscode.CompletionItem(colorName, vscode.CompletionItemKind.Color);
                            item.detail = `color.${colorName} (VGA Color)`;
                            items.push(item);
                        }
                    } else if (realModName === "keyb") {
                        const keys = ["ENTER", "ESC", "SPACE", "BACKSPACE", "TAB", "CTRL_BACKSPACE", "UP", "DOWN", "LEFT", "RIGHT", "CTRL_LEFT", "CTRL_RIGHT", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "HOME", "END", "PAGE_UP", "PAGE_DOWN", "DELETE", "DEL", "INSERT", "CTRL_S", "CTRL_R", "CTRL_Q", "W", "A", "S", "D", "Q", "E", "C"];
                        for (const k of keys) {
                            const item = new vscode.CompletionItem(k, vscode.CompletionItemKind.Constant);
                            item.detail = `keyb.${k} (Scan code)`;
                            items.push(item);
                        }
                    }

                    // 4. ООП-поля, свойства (@property) и методы класса (self.<member>, ClassName.<member>, instance.<member>)
                    let targetClsName = null;
                    if (modName === 'self') {
                        const enc = findEnclosingClass(position.line);
                        if (enc) targetClsName = enc.name;
                    } else if (docClasses.has(modName)) {
                        targetClsName = modName;
                    } else if (docVarClasses.has(modName)) {
                        targetClsName = docVarClasses.get(modName);
                    } else {
                        const enc = findEnclosingClass(position.line);
                        if (enc && enc.properties.has(modName)) {
                            const sItem = new vscode.CompletionItem('setter', vscode.CompletionItemKind.Property);
                            sItem.detail = `@${modName}.setter — сеттер свойства ${modName}`;
                            sItem.insertText = new vscode.SnippetString(`setter\ndef ${modName}(self, \${1:value}):\n\t\${0:pass}`);
                            items.push(sItem);
                        }
                    }

                    if (targetClsName) {
                        const members = collectClassMembers(targetClsName);
                        for (const attrName of members.attrs) {
                            if (modName !== 'self' && attrName.startsWith('__') && !attrName.endsWith('__')) continue;
                            if (seenMethods.has(attrName)) continue;
                            seenMethods.add(attrName);
                            const isProp = members.properties.has(attrName);
                            const item = new vscode.CompletionItem(
                                attrName,
                                isProp ? vscode.CompletionItemKind.Property : vscode.CompletionItemKind.Field
                            );
                            item.sortText = "00_00_" + attrName;
                            item.detail = isProp ? `(property) ${targetClsName}.${attrName}` : `(attribute) ${targetClsName}.${attrName}`;
                            items.push(item);
                        }
                        for (const [mName, mInfo] of members.methods) {
                            if (mName.startsWith('__') && mName !== '__init__' && mName !== '__str__') continue;
                            if (seenMethods.has(mName)) continue;
                            seenMethods.add(mName);
                            const item = new vscode.CompletionItem(mName, vscode.CompletionItemKind.Method);
                            item.sortText = "00_01_" + mName;
                            item.detail = `(method) def ${targetClsName}.${mName}(${mInfo.allParams})`;
                            item.insertText = new vscode.SnippetString(mInfo.params ? `${mName}(\${1:${mInfo.params}})` : `${mName}()`);
                            items.push(item);
                        }
                    }

                    // Если это не модуль, добавляем методы коллекций/строк/объектов (включая Decimal.quantize) и поля классов
                    const isKnownMod = isModule(realModName) || docImports.moduleAliases.has(modName) || modSymbolDetails.size > 0;
                    if (!isKnownMod && modName !== 'self' && !docClasses.has(modName)) {
                        for (const cm of [...COLLECTION_METHODS, ...STRING_AND_OBJECT_METHODS]) {
                            if (!seenMethods.has(cm.name)) {
                                seenMethods.add(cm.name);
                                const item = new vscode.CompletionItem(cm.name, vscode.CompletionItemKind.Method);
                                item.sortText = "01_" + cm.name;
                                item.detail = cm.sig;
                                item.documentation = new vscode.MarkdownString(cm.desc);
                                item.insertText = new vscode.SnippetString(`${cm.name}(${cm.args || ''})`);
                                items.push(item);
                            }
                        }
                        for (let i = 0; i < document.lineCount; i++) {
                            const ln = document.lineAt(i).text;
                            const selfAttrM = ln.match(/^\s*self\.([a-zA-Z_]\w*)\s*=/);
                            if (selfAttrM && !seenMethods.has(selfAttrM[1])) {
                                seenMethods.add(selfAttrM[1]);
                                const item = new vscode.CompletionItem(selfAttrM[1], vscode.CompletionItemKind.Field);
                                item.detail = `(property) ${selfAttrM[1]}`;
                                items.push(item);
                            }
                            const annFieldM = ln.match(/^\s+([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_][\w.\[\], |]*)(?:\s*=\s*(.+))?$/);
                            if (annFieldM && !seenMethods.has(annFieldM[1]) && !KEYWORDS.has(annFieldM[1])) {
                                seenMethods.add(annFieldM[1]);
                                const item = new vscode.CompletionItem(annFieldM[1], vscode.CompletionItemKind.Field);
                                item.detail = `(field) ${annFieldM[1]}: ${annFieldM[2].trim()}`;
                                items.push(item);
                            }
                        }
                    }

                    return items;
                }

                // Автодополнение после индексации, скобок или строкового литерала: people[0].display(), "52000".rjust(10), " ".join(...)
                const exprDotMatch = lineUntilPos.match(/[\]\)\}"']\.\s*([a-zA-Z_]\w*)?$/);
                if (exprDotMatch) {
                    const seenExpr = new Set();
                    for (const cm of [...COLLECTION_METHODS, ...STRING_AND_OBJECT_METHODS]) {
                        if (!seenExpr.has(cm.name)) {
                            seenExpr.add(cm.name);
                            const item = new vscode.CompletionItem(cm.name, vscode.CompletionItemKind.Method);
                            item.sortText = "00_" + cm.name;
                            item.detail = cm.sig;
                            item.documentation = new vscode.MarkdownString(cm.desc);
                            item.insertText = new vscode.SnippetString(`${cm.name}(${cm.args || ''})`);
                            items.push(item);
                        }
                    }
                    for (let i = 0; i < document.lineCount; i++) {
                        const ln = document.lineAt(i).text;
                        const selfAttrM = ln.match(/^\s*self\.([a-zA-Z_]\w*)\s*=/);
                        if (selfAttrM && !seenExpr.has(selfAttrM[1])) {
                            seenExpr.add(selfAttrM[1]);
                            const item = new vscode.CompletionItem(selfAttrM[1], vscode.CompletionItemKind.Field);
                            item.sortText = "00_01_" + selfAttrM[1];
                            item.detail = `(property) ${selfAttrM[1]}`;
                            items.push(item);
                        }
                        const clsMethodM = ln.match(/^\s+def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\)/);
                        if (clsMethodM && !clsMethodM[1].startsWith('__') && !seenExpr.has(clsMethodM[1])) {
                            const mName = clsMethodM[1];
                            const rawParams = clsMethodM[2].split(',').map(p => p.trim()).filter(p => p && p !== 'self' && p !== 'cls');
                            seenExpr.add(mName);
                            const item = new vscode.CompletionItem(mName, vscode.CompletionItemKind.Method);
                            item.sortText = "00_02_" + mName;
                            item.detail = `(method) def ${mName}(${rawParams.join(', ')})`;
                            item.insertText = new vscode.SnippetString(rawParams.length > 0 ? `${mName}($1)` : `${mName}()`);
                            items.push(item);
                        }
                    }
                    return items;
                }

                if (isInsideCall(lineUntilPos, "print") && !/\.\s*[a-zA-Z_0-9]*$/.test(lineUntilPos)) {
                    const endEq = new vscode.CompletionItem("end=", vscode.CompletionItemKind.Snippet);
                    endEq.sortText = "00_end_eq";
                    endEq.filterText = "end=";
                    endEq.detail = 'end="" (параметр print)';
                    endEq.documentation = new vscode.MarkdownString("Символ окончания вывода функции print. Например, end=\"\" убирает автоматический перевод строки.");
                    endEq.insertText = new vscode.SnippetString('end="${1:}"');
                    items.push(endEq);

                    const endProp = new vscode.CompletionItem("end", vscode.CompletionItemKind.Property);
                    endProp.sortText = "01_end";
                    endProp.filterText = "end";
                    endProp.detail = 'end: str = "\\n"';
                    endProp.documentation = new vscode.MarkdownString("Именованный аргумент функции print. По умолчанию равен \\n.");
                    endProp.insertText = new vscode.SnippetString('end="${1:}"');
                    items.push(endProp);
                }

                // Локальные переменные, параметры, функции и классы текущего файла
                const seenLocal = new Set();
                for (let i = 0; i < document.lineCount; i++) {
                    const ln = document.lineAt(i).text;
                    const trimmed = ln.trim();
                    if (!trimmed || trimmed.startsWith('#')) continue;

                    const defM = ln.match(/^\s*def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\)/);
                    if (defM) {
                        const fnName = defM[1];
                        const fnArgs = (defM[2] || '').trim();
                        if (!seenLocal.has(fnName) && !KEYWORDS.has(fnName)) {
                            seenLocal.add(fnName);
                            const item = new vscode.CompletionItem(fnName, vscode.CompletionItemKind.Function);
                            item.sortText = "02_" + fnName;
                            item.detail = `(function) def ${fnName}(${fnArgs})`;
                            item.documentation = new vscode.MarkdownString(`Локальная функция (строка ${i + 1}):\n\`\`\`python\n${trimmed}\n\`\`\``);
                            item.insertText = new vscode.SnippetString(fnArgs ? `${fnName}($1)` : `${fnName}()`);
                            items.push(item);
                        }
                        if (fnArgs) {
                            for (const rawParam of fnArgs.split(',')) {
                                const pName = rawParam.trim().split(':')[0].trim().split('=')[0].trim();
                                if (pName && /^[a-zA-Z_]\w*$/.test(pName) && !seenLocal.has(pName) && !KEYWORDS.has(pName)) {
                                    seenLocal.add(pName);
                                    const pItem = new vscode.CompletionItem(pName, vscode.CompletionItemKind.Variable);
                                    pItem.sortText = "01_" + pName;
                                    pItem.detail = `(parameter) ${pName} — параметр ${fnName}()`;
                                    items.push(pItem);
                                }
                            }
                        }
                        continue;
                    }

                    const clsM = ln.match(/^\s*class\s+([a-zA-Z_]\w*)/);
                    if (clsM) {
                        const clsName = clsM[1];
                        if (!seenLocal.has(clsName) && !KEYWORDS.has(clsName)) {
                            seenLocal.add(clsName);
                            const item = new vscode.CompletionItem(clsName, vscode.CompletionItemKind.Class);
                            item.sortText = "02_" + clsName;
                            item.detail = `(class) ${clsName}`;
                            items.push(item);
                        }
                        continue;
                    }

                    const forM = ln.match(/^\s*for\s+([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s+in\b/);
                    if (forM) {
                        for (const rawV of forM[1].split(',')) {
                            const vName = rawV.trim();
                            if (vName && !seenLocal.has(vName) && !KEYWORDS.has(vName)) {
                                seenLocal.add(vName);
                                const item = new vscode.CompletionItem(vName, vscode.CompletionItemKind.Variable);
                                item.sortText = "01_" + vName;
                                item.detail = `(variable) ${vName}: int | any`;
                                item.documentation = new vscode.MarkdownString(`Переменная цикла (строка ${i + 1}):\n\`\`\`python\n${trimmed}\n\`\`\``);
                                items.push(item);
                            }
                        }
                        continue;
                    }

                    const multiM = ln.match(/^\s*([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)+)\s*=\s*(.+)$/);
                    if (multiM) {
                        for (const rawV of multiM[1].split(',')) {
                            const vName = rawV.trim();
                            if (vName && !seenLocal.has(vName) && !KEYWORDS.has(vName)) {
                                seenLocal.add(vName);
                                const item = new vscode.CompletionItem(vName, vscode.CompletionItemKind.Variable);
                                item.sortText = "01_" + vName;
                                item.detail = `(variable) ${vName}`;
                                item.documentation = new vscode.MarkdownString(`Объявлена в строке ${i + 1}:\n\`\`\`python\n${trimmed}\n\`\`\``);
                                items.push(item);
                            }
                        }
                        continue;
                    }

                    const annAssignM = ln.match(/^\s*([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_][\w.\[\], |]*)(?:\s*=\s*(.*))?$/);
                    if (annAssignM && !trimmed.startsWith('def ') && !trimmed.startsWith('class ')) {
                        const vName = annAssignM[1];
                        const vType = annAssignM[2].trim();
                        if (vName && !seenLocal.has(vName) && !KEYWORDS.has(vName)) {
                            seenLocal.add(vName);
                            const item = new vscode.CompletionItem(vName, vscode.CompletionItemKind.Field);
                            item.sortText = "01_" + vName;
                            item.detail = `(field/variable) ${vName}: ${vType}`;
                            item.documentation = new vscode.MarkdownString(`Объявлено в строке ${i + 1}:\n\`\`\`python\n${trimmed}\n\`\`\``);
                            items.push(item);
                        }
                        continue;
                    }

                    const assignM = ln.match(/^\s*([a-zA-Z_]\w*)(?:\s*\[[^\]]+\])*\s*(?:[+\-*/%&|^]?=)(?!=)\s*(.*)$/);
                    if (assignM) {
                        const vName = assignM[1];
                        const rhs = (assignM[2] || '').trim();
                        if (vName && !seenLocal.has(vName) && !KEYWORDS.has(vName)) {
                            seenLocal.add(vName);
                            const lamM = rhs.match(/^\(*\s*lambda(?:\s+([^:]*))?:/);
                            if (lamM) {
                                const lArgs = (lamM[1] || '').trim();
                                const item = new vscode.CompletionItem(vName, vscode.CompletionItemKind.Function);
                                item.sortText = "02_" + vName;
                                item.detail = `(function) ${vName}(${lArgs})`;
                                item.documentation = new vscode.MarkdownString(`Lambda-функция (строка ${i + 1}):\n\`\`\`python\n${trimmed}\n\`\`\``);
                                item.insertText = new vscode.SnippetString(lArgs ? `${vName}($1)` : `${vName}()`);
                                items.push(item);
                            } else {
                                const vType = inferType(rhs);
                                const item = new vscode.CompletionItem(vName, vscode.CompletionItemKind.Variable);
                                item.sortText = "01_" + vName;
                                item.detail = `(variable) ${vName}: ${vType}`;
                                item.documentation = new vscode.MarkdownString(`Объявлена в строке ${i + 1}:\n\`\`\`python\n${trimmed}\n\`\`\``);
                                items.push(item);
                            }
                        }
                    }
                }

                // Импортированные модули (`import message`, `import message as mes`) и символы (`from message import hello`, `from message import *`)
                const docImports = parseDocumentImports(document);
                for (const [alias, realMod] of docImports.moduleAliases) {
                    if (!seenLocal.has(alias)) {
                        seenLocal.add(alias);
                        const item = new vscode.CompletionItem(alias, vscode.CompletionItemKind.Module);
                        item.sortText = "01_00_" + alias;
                        item.detail = alias === realMod ? `module ${realMod}` : `module ${alias} (alias of ${realMod})`;
                        item.documentation = new vscode.MarkdownString(`Импортированный модуль \`${realMod}\``);
                        items.push(item);
                    }
                    const modDetails = getModuleSymbolDetails(realMod, document);
                    for (const [symName, symInfo] of modDetails) {
                        const qualLabel = `${alias}.${symName}`;
                        if (seenLocal.has(qualLabel)) continue;
                        seenLocal.add(qualLabel);
                        const isFn = symInfo.kind === 'function';
                        const isCls = symInfo.kind === 'class';
                        const item = new vscode.CompletionItem(
                            qualLabel,
                            isFn
                                ? vscode.CompletionItemKind.Function
                                : isCls
                                    ? vscode.CompletionItemKind.Class
                                    : symInfo.kind === 'constant'
                                        ? vscode.CompletionItemKind.Constant
                                        : vscode.CompletionItemKind.Variable
                        );
                        item.filterText = `${symName} ${qualLabel}`;
                        item.sortText = "01_07_" + symName;
                        item.detail = symInfo.sig || `(${symInfo.kind}) ${qualLabel}`;
                        item.documentation = new vscode.MarkdownString(symInfo.desc || `Из импортированного модуля \`${realMod}\``);
                        if (isFn || isCls) item.insertText = new vscode.SnippetString(`${qualLabel}($1)`);
                        items.push(item);
                    }
                }
                for (const [localSym, impInfo] of docImports.fromImports) {
                    if (seenLocal.has(localSym)) continue;
                    seenLocal.add(localSym);
                    const modDetails = getModuleSymbolDetails(impInfo.modName, document);
                    const symInfo = modDetails.get(impInfo.origName);
                    if (symInfo) {
                        const isFn = symInfo.kind === 'function';
                        const isCls = symInfo.kind === 'class';
                        const item = new vscode.CompletionItem(
                            localSym,
                            isFn
                                ? vscode.CompletionItemKind.Function
                                : isCls
                                    ? vscode.CompletionItemKind.Class
                                    : symInfo.kind === 'constant'
                                        ? vscode.CompletionItemKind.Constant
                                        : vscode.CompletionItemKind.Variable
                        );
                        item.sortText = "01_05_" + localSym;
                        item.detail = symInfo.sig || `(${symInfo.kind}) ${localSym}`;
                        item.documentation = new vscode.MarkdownString(symInfo.desc || `Импортировано из модуля \`${impInfo.modName}\``);
                        if (isFn) item.insertText = new vscode.SnippetString(`${localSym}($1)`);
                        items.push(item);
                    } else {
                        const item = new vscode.CompletionItem(localSym, vscode.CompletionItemKind.Variable);
                        item.sortText = "01_05_" + localSym;
                        item.detail = `(imported) ${localSym} (из ${impInfo.modName})`;
                        items.push(item);
                    }
                }
                for (const starMod of docImports.starImports) {
                    const modDetails = getModuleSymbolDetails(starMod, document);
                    for (const [symName, symInfo] of modDetails) {
                        if (seenLocal.has(symName)) continue;
                        seenLocal.add(symName);
                        const isFn = symInfo.kind === 'function';
                        const isCls = symInfo.kind === 'class';
                        const item = new vscode.CompletionItem(
                            symName,
                            isFn
                                ? vscode.CompletionItemKind.Function
                                : isCls
                                    ? vscode.CompletionItemKind.Class
                                    : symInfo.kind === 'constant'
                                        ? vscode.CompletionItemKind.Constant
                                        : vscode.CompletionItemKind.Variable
                        );
                        item.sortText = "01_06_" + symName;
                        item.detail = symInfo.sig || `(${symInfo.kind}) ${symName}`;
                        item.documentation = new vscode.MarkdownString(symInfo.desc || `Импортировано через \`from ${starMod} import *\``);
                        if (isFn) item.insertText = new vscode.SnippetString(`${symName}($1)`);
                        items.push(item);
                    }
                }

                // Встроенные функции (динамические + статические)
                const addedBuiltins = new Set(seenLocal);
                for (const bName of DYNAMIC_BUILTINS) {
                    addedBuiltins.add(bName);
                    const doc = getDoc(bName);
                    const item = new vscode.CompletionItem(bName, vscode.CompletionItemKind.Function);
                    item.sortText = "05_" + bName;
                    if (doc) {
                        item.detail = doc.sig;
                        item.documentation = new vscode.MarkdownString(doc.desc);
                    }
                    item.insertText = new vscode.SnippetString(`${bName}($1)`);
                    items.push(item);
                }

                for (const bName of STATIC_BUILTIN_SET) {
                    if (!addedBuiltins.has(bName)) {
                        addedBuiltins.add(bName);
                        const doc = getDoc(bName);
                        const item = new vscode.CompletionItem(bName, vscode.CompletionItemKind.Function);
                        item.sortText = "05_" + bName;
                        if (doc) {
                            item.detail = doc.sig;
                            item.documentation = new vscode.MarkdownString(doc.desc);
                        }
                        item.insertText = new vscode.SnippetString(`${bName}($1)`);
                        items.push(item);
                    }
                }

                // Библиотечные функции
                for (const [lName, doc] of DYNAMIC_LIBRARY_FUNCTIONS) {
                    if (!addedBuiltins.has(lName)) {
                        addedBuiltins.add(lName);
                        const item = new vscode.CompletionItem(lName, vscode.CompletionItemKind.Function);
                        item.sortText = "06_" + lName;
                        item.detail = doc.sig;
                        item.documentation = new vscode.MarkdownString(doc.desc);
                        item.insertText = new vscode.SnippetString(`${lName}($1)`);
                        items.push(item);
                    }
                }

                // Константы
                const allConstants = new Set([...CONSTANTS_SET, ...DYNAMIC_CONSTANTS]);
                for (const c of allConstants) {
                    const item = new vscode.CompletionItem(c, vscode.CompletionItemKind.Constant);
                    item.sortText = "08_" + c;
                    items.push(item);
                }

                // Модули
                const allModules = new Set([...Object.keys(MODULES), ...DYNAMIC_MODULES.keys(), ...DYNAMIC_MODULE_FUNCTIONS.keys()]);
                for (const modName of allModules) {
                    const item = new vscode.CompletionItem(modName, vscode.CompletionItemKind.Module);
                    item.detail = `Модуль ${modName}`;
                    item.sortText = "15_" + modName;
                    items.push(item);
                }

                // TNSX теги
                for (const [tag, tagDesc] of Object.entries(TNSX_TAGS)) {
                    const item = new vscode.CompletionItem(`<${tag}>`, vscode.CompletionItemKind.Class);
                    item.detail = `UI-компонент <${tag}>`;
                    item.documentation = new vscode.MarkdownString(tagDesc);
                    if (tag === "Window") {
                        item.insertText = new vscode.SnippetString("<Window title=\"${1:App}\">\n\t$0\n</Window>");
                    } else if (tag === "Text") {
                        item.insertText = new vscode.SnippetString("<Text text=\"${1:Hello}\" />");
                    } else if (tag === "Button") {
                        item.insertText = new vscode.SnippetString("<Button text=\"${1:Click}\" onClick=\"${2:action}\" />");
                    } else if (tag === "Link") {
                        item.insertText = new vscode.SnippetString("<Link src=\"${1:style.tcss}\" />");
                    } else if (tag === "Render") {
                        item.insertText = new vscode.SnippetString("<Render component=${1:App} />");
                    } else {
                        item.insertText = new vscode.SnippetString(`<${tag} $1 />`);
                    }
                    items.push(item);
                }

                // Специальные методы ООП (__init__, __del__, __str__, __add__, __eq__, __getitem__ и др.)
                const dunderNames = [
                    ["__init__", "self${1:, args}", "${0:pass}"],
                    ["__del__", "self", "${0:pass}"],
                    ["__str__", "self", "return f\"${0:}\""],
                    ["__bool__", "self", "return ${0:True}"],
                    ["__add__", "self, ${1:other}", "return ${0:self}"],
                    ["__sub__", "self, ${1:other}", "return ${0:self}"],
                    ["__mul__", "self, ${1:other}", "return ${0:self}"],
                    ["__truediv__", "self, ${1:other}", "return ${0:self}"],
                    ["__floordiv__", "self, ${1:other}", "return ${0:self}"],
                    ["__mod__", "self, ${1:other}", "return ${0:self}"],
                    ["__eq__", "self, ${1:other}", "return ${0:False}"],
                    ["__ne__", "self, ${1:other}", "return not (self == ${1:other})"],
                    ["__lt__", "self, ${1:other}", "return ${0:False}"],
                    ["__gt__", "self, ${1:other}", "return ${0:False}"],
                    ["__le__", "self, ${1:other}", "return not (self > ${1:other})"],
                    ["__ge__", "self, ${1:other}", "return not (self < ${1:other})"],
                    ["__getitem__", "self, ${1:key}", "return ${0:None}"],
                    ["__setitem__", "self, ${1:key}, ${2:value}", "${0:pass}"],
                    ["__contains__", "self, ${1:item}", "return ${0:False}"]
                ];
                const isAfterDef = /^\s*def\s+[a-zA-Z0-9_]*$/.test(lineUntilPos);
                for (const [dName, dArgs, dBody] of dunderNames) {
                    const dDoc = getDoc(dName);
                    const dItem = new vscode.CompletionItem(dName, dName === "__init__" ? vscode.CompletionItemKind.Constructor : vscode.CompletionItemKind.Method);
                    dItem.sortText = dName === "__init__" ? "00_00___init__" : "00_01_" + dName;
                    if (dDoc) {
                        dItem.detail = dDoc.sig;
                        dItem.documentation = new vscode.MarkdownString(dDoc.desc);
                    }
                    dItem.insertText = new vscode.SnippetString(isAfterDef ? `${dName}(${dArgs}):\n\t${dBody}` : dName);
                    items.push(dItem);
                }

                // Сниппеты
                const kwSnippets = [
                    { name: "class", snippet: "class ${1:ClassName}:\n\tdef __init__(self${2:, args}):\n\t\t${0:pass}", doc: "Определение класса с конструктором __init__" },
                    { name: "def", snippet: "def ${1:name}(${2:args}):\n\t${0:pass}", doc: "Определение функции" },
                    { name: "lambda", snippet: "lambda ${1:x}: ${0:x}", doc: "Анонимная функция (lambda)" },
                    { name: "if", snippet: "if ${1:condition}:\n\t${0:pass}", doc: "Условный оператор if" },
                    { name: "while", snippet: "while ${1:condition}:\n\t${0:pass}", doc: "Цикл while" },
                    { name: "for", snippet: "for ${1:i} in range(${2:count}):\n\t${0:pass}", doc: "Цикл for с range" },
                    { name: "import", snippet: "import ${1:module}", doc: "Импорт модуля" },
                    { name: "end=", snippet: 'end="${1:}"', doc: "Параметр end для print" }
                ];
                for (const kw of kwSnippets) {
                    const item = new vscode.CompletionItem(kw.name, vscode.CompletionItemKind.Snippet);
                    item.insertText = new vscode.SnippetString(kw.snippet);
                    item.detail = kw.doc;
                    items.push(item);
                }

                return items;
            }
        },
        ".", "<", "(", ",", " ", "=", "_", "@"
    );

    // 7. TCSS COMPLETION
    const tcssCompletionProvider = vscode.languages.registerCompletionItemProvider(
        tcssSelector,
        {
            provideCompletionItems(document, position, token, context) {
                const lineText = document.lineAt(position.line).text;
                const lineUntilPos = lineText.substring(0, position.character);
                const items = [];

                if (lineUntilPos.includes(":")) {
                    for (const [cName, cVal] of Object.entries(VGA_COLORS)) {
                        const item = new vscode.CompletionItem(cName, vscode.CompletionItemKind.Color);
                        item.detail = `${cVal.hex} (VGA Color)`;
                        item.insertText = `${cName};`;
                        items.push(item);
                    }
                    const numValues = ["0;", "10;", "14;", "16;", "20;", "100;", "120;", "160;", "176;", "200;", "320;"];
                    for (const num of numValues) {
                        const item = new vscode.CompletionItem(num, vscode.CompletionItemKind.Value);
                        item.detail = "Значение свойства";
                        items.push(item);
                    }
                    return items;
                }

                const props = [
                    { name: "width", doc: "Ширина компонента" },
                    { name: "height", doc: "Высота компонента" },
                    { name: "color", doc: "Цвет текста (WHITE, CYAN, RED...)" },
                    { name: "bg", doc: "Цвет фона" },
                    { name: "background", doc: "Цвет фона" },
                    { name: "margin", doc: "Внешний отступ" },
                    { name: "padding", doc: "Внутренний отступ" },
                    { name: "x", doc: "Координата X (0..319)" },
                    { name: "y", doc: "Координата Y (0..199)" },
                    { name: "gap", doc: "Расстояние между элементами" },
                    { name: "align", doc: "Выравнивание (left, center, right)" },
                    { name: "shadow", doc: "Тень элемента" },
                    { name: "title", doc: "Заголовок окна" },
                    { name: "text", doc: "Текст элемента" }
                ];

                for (const p of props) {
                    const item = new vscode.CompletionItem(p.name, vscode.CompletionItemKind.Property);
                    item.detail = `(property) ${p.name}`;
                    item.documentation = new vscode.MarkdownString(p.doc);
                    item.insertText = new vscode.SnippetString(`${p.name}: \${1:value};`);
                    items.push(item);
                }

                for (const [tag, tagDesc] of Object.entries(TNSX_TAGS)) {
                    const item = new vscode.CompletionItem(tag, vscode.CompletionItemKind.Class);
                    item.detail = `Селектор TCSS: ${tag}`;
                    item.documentation = new vscode.MarkdownString(tagDesc);
                    item.insertText = new vscode.SnippetString(`${tag} {\n\t\${1:width}: \${2:100};\n}`);
                    items.push(item);
                }

                return items;
            }
        },
        ":", " ", "\t"
    );

    // 8. COLOR PROVIDER
    const colorProvider = {
        provideDocumentColors(document, token) {
            const colors = [];
            const text = document.getText();
            const colorRegex = /\b(BLACK|BLUE|GREEN|CYAN|RED|MAGENTA|BROWN|LIGHT_GRAY|DARK_GRAY|LIGHT_BLUE|LIGHT_GREEN|LIGHT_CYAN|LIGHT_RED|LIGHT_MAGENTA|YELLOW|WHITE)\b/g;

            let match;
            while ((match = colorRegex.exec(text)) !== null) {
                const colorName = match[1];
                const vColor = VGA_COLORS[colorName];
                if (vColor) {
                    const startPos = document.positionAt(match.index);
                    const endPos = document.positionAt(match.index + colorName.length);
                    const range = new vscode.Range(startPos, endPos);
                    const colorObj = new vscode.Color(vColor.r, vColor.g, vColor.b, 1.0);
                    colors.push(new vscode.ColorInformation(range, colorObj));
                }
            }
            return colors;
        },
        provideColorPresentations(color, context, token) {
            let bestName = "WHITE";
            let bestDiff = 999;
            for (const [name, c] of Object.entries(VGA_COLORS)) {
                const diff = Math.abs(c.r - color.red) + Math.abs(c.g - color.green) + Math.abs(c.b - color.blue);
                if (diff < bestDiff) {
                    bestDiff = diff;
                    bestName = name;
                }
            }
            return [new vscode.ColorPresentation(bestName)];
        }
    };

    const tcssColorRegistration = vscode.languages.registerColorProvider(tcssSelector, colorProvider);
    const tnsColorRegistration = vscode.languages.registerColorProvider(tnsSelector, colorProvider);

    context.subscriptions.push(tnsHoverProvider);
    context.subscriptions.push(tnsDefinitionProvider);
    context.subscriptions.push(tnsSignatureHelpProvider);
    context.subscriptions.push(tnsCompletionProvider);
    context.subscriptions.push(tcssCompletionProvider);
    context.subscriptions.push(tcssColorRegistration);
    context.subscriptions.push(tnsColorRegistration);
}

function deactivate() {
    diagnosticsCollection.clear();
}

module.exports = {
    activate,
    deactivate
};
