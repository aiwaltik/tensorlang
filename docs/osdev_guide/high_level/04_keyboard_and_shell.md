[<- Модули и стандартная библиотека](./03_modules_and_stdlib.md) | [Оглавление](../00_index.md) | [Диски и простая файловая система ->](./05_disks_and_custom_fs.md)

---

# Глава 6. Клавиатура, скан-коды и простая оболочка (Shell)

После вывода текста на экран следующий шаг — научить ОС принимать команды от пользователя. В этой главе разберём, чем ASCII-код отличается от скан-кода, как читать клавиши через `bios` и как написать небольшой командный интерпретатор.

---

## От клавиши до программы

Когда вы нажимаете клавишу, контроллер клавиатуры (PS/2 8042) отправляет байт в порт `0x60`:

- **Make-код** (нажатие): бит 7 равен `0` (`0x01..0x7F`). Например, `Esc` → `0x01`, `A` → `0x1E`.
- **Break-код** (отпускание): бит 7 равен `1` (`Make | 0x80`). Например, отпускание `Esc` → `0x81`.

Контроллер дёргает линию прерывания `IRQ1` (`INT 09h`). Обработчик BIOS читает порт `0x60`, учитывает `Shift`/`Caps Lock`, переводит нажатие в ASCII и кладёт 16-битное слово `(scancode << 8) | ascii` в кольцевой буфер в BDA (`0x0040:0x001E`).

Чтобы забрать нажатие из буфера, мы вызываем `INT 16h` через `tensorlang/stdlib/bios/kbd.tns`:

- **Старший байт (`cpu.hi(key)`)** — аппаратный скан-код (`0x1E` для `A`, `0x48` для стрелки вверх).
- **Младший байт (`cpu.lo(key)`)** — ASCII-код (`'a' = 0x61`, `'A' = 0x41`, а для стрелок и `F1`–`F12` равен `0`).

> [!NOTE]
> У стрелок, `Home`, `End` и `F1`–`F12` нет ASCII-кода, поэтому для них `cpu.lo(key) == 0`, а сама клавиша определяется по `cpu.hi(key)`.

---

## Функции клавиатуры в модуле `bios`

| Функция | Что делает |
| :--- | :--- |
| `bios.wait_key()` | Блокирующе ждёт нажатие, возвращает `(scancode << 8) \| ascii` |
| `bios.get_ascii()` | Блокирующе ждёт нажатие, возвращает только ASCII (`AL`) |
| `bios.get_scancode()` | Блокирующе ждёт нажатие, возвращает только скан-код (`AH`) |
| `bios.key_ready()` | Неблокирующая проверка: `1` если в буфере есть клавиша, иначе `0` |
| `bios.poll_ascii()` / `bios.poll_scancode()` | Неблокирующее чтение (возвращает `0`, если буфер пуст) |
| `bios.shift_flags()` | Текущее состояние `Shift`, `Ctrl`, `Alt`, `Caps Lock` |
| `bios.flush_buffer()` | Очищает очередь накопленных нажатий |

Частые коды клавиш:

| Клавиша | Код | Где |
| :--- | :---: | :--- |
| `Backspace` | `8` (`0x08`) | ASCII (`AL`) |
| `Tab` | `9` (`0x09`) | ASCII (`AL`) |
| `Enter` | `13` (`0x0D`) | ASCII (`AL`) |
| `Esc` | `27` (`0x1B`) | ASCII (`AL`) |
| `Space` | `32` (`0x20`) | ASCII (`AL`) |
| `F1`–`F4` | `0x3B`–`0x3E` | Скан-код (`AH`) |
| `Up` / `Down` | `0x48` / `0x50` | Скан-код (`AH`) |
| `Left` / `Right` | `0x4B` / `0x4D` | Скан-код (`AH`) |

---

## Чтение строки с `Backspace`

В простой оболочке обычно выделяют буфер (например, 64 байта), в цикле читают `bios.wait_key()`:

- при `Enter` (`13`) дописывают нулевой байт `\0` и выходят;
- при `Backspace` (`8`), если длина строки `> 0`, уменьшают счётчик, сдвигают курсор назад и затирают символ пробелом;
- при печатном символе (`32 <= ch <= 126`) дописывают его в буфер и выводят через `bios.putc`.

```python
import cpu
import mem
import bios

def read_line(buf_off, max_len):
    seg = cpu.ds()
    length = 0
    while True:
        key = bios.wait_key()
        ch = cpu.lo(key)
        if ch == 13:
            mem.write8(seg, buf_off + length, 0)
            bios.putc(13, 0x07)
            bios.putc(10, 0x07)
            return length
        elif ch == 8:
            if length > 0:
                length = length - 1
                bios.putc(8, 0x07)
                bios.putc(32, 0x07)
                bios.putc(8, 0x07)
        elif ch >= 32 and ch <= 126 and length < max_len - 1:
            mem.write8(seg, buf_off + length, ch)
            length = length + 1
            bios.putc(ch, 0x0F)
```

---

## Минимальная оболочка (Shell)

Сравнить введённую строку с именем команды удобно через `mem.compare` (или обычное сравнение строк в TensorLang, если строка прочитана через `mem.read_str`):

```python
import cpu
import mem
import bios
import vram

def is_cmd(seg, buf_off, expected):
    exp_len = mem.str_len(seg, mem.addr(expected), 32)
    got_len = mem.str_len(seg, buf_off, 32)
    if exp_len != got_len:
        return 0
    return mem.compare(seg, buf_off, seg, mem.addr(expected), exp_len)

def main():
    bios.set_mode(0x03)
    bios.println("MiniShell ready. Type 'help', 'clear' or 'halt'.", 0x0B)
    buf = mem.buffer(64)
    seg = cpu.ds()

    while True:
        bios.prints("> ", 0x0A)
        n = read_line(buf, 64)
        if n == 0:
            continue
        if is_cmd(seg, buf, "help") == 1:
            bios.println("Commands: help, clear, halt", 0x0F)
        elif is_cmd(seg, buf, "clear") == 1:
            vram.text_clear(0x07)
            bios.set_cursor(0, 0, 0)
        elif is_cmd(seg, buf, "halt") == 1:
            bios.println("Halting CPU.", 0x0E)
            cpu.cli()
            cpu.hlt()
        else:
            bios.println("Unknown command", 0x0C)

main()
```

### Как развивать оболочку дальше

- Проверяйте `bios.shift_flags()` для горячих клавиш вроде `Ctrl+L` (очистка экрана).
- Добавьте команду `beep` (через `speaker.beep`), `time` (через `cmos`) или `reboot` (через `cpu.reboot()`).
- Обрабатывайте `cpu.hi(key) == 0x48` (стрелка вверх) для подстановки предыдущей команды из простого буфера истории.

---

[<- Модули и стандартная библиотека](./03_modules_and_stdlib.md) | [Оглавление](../00_index.md) | [Диски и простая файловая система ->](./05_disks_and_custom_fs.md)
