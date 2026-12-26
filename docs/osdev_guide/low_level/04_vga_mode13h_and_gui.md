[<- Текстовая видеопамять 0xB800](./03_text_vram_and_tui.md) | [Оглавление](../00_index.md) | [Прерывания, IVT и @irq.handler ->](./05_interrupts_and_ivt.md)

---

# Глава 11. Графика VGA Mode 13h (`320×200×256`)

Для графики в Real Mode чаще всего используют видеорежим **VGA Mode 13h** (`bios.set_mode(0x13)`). Его удобно программировать: весь экран — это один линейный массив из `64 000` байт (`320 × 200`), начиная с адреса **`0xA000:0x0000`**.

Один байт — один пиксель, значение `0..255` выбирает цвет из палитры VGA.

Смещение пикселя `(x, y)`:

```text
offset = y * 320 + x
```

## Графические функции `tensorlang/stdlib/vram.tns`

| Функция | Что делает |
| :--- | :--- |
| `vram.gfx_clear(color=0)` | Заливает все 64 000 байт `0xA000` одним цветом |
| `vram.gfx_putpixel(x, y, color)` | Ставит пиксель по `(x, y)` |
| `vram.gfx_getpixel(x, y)` | Возвращает индекс цвета пикселя |
| `vram.gfx_hline(x, y, w, color)` | Горизонтальная линия шириной `w` |
| `vram.gfx_rect(x, y, w, h, color)` | Закрашенный прямоугольник |
| `vram.gfx_set_palette(idx, r, g, b)` | Задаёт цвет в палитре DAC (порты `0x3C8`/`0x3C9`, значения `0..63`) |
| `vram.gfx_vsync()` | Ждёт обратного хода луча (порт `0x3DA`, бит 3), чтобы кадр не мерцал |
| `vram.gfx_fill_seg(dst_seg, color)` | Быстро заливает теневой буфер 64 КБ (`rep stosw`) |
| `vram.gfx_copy_seg(dst_seg, src_seg)` | Копирует готовый кадр из теневого буфера в `0xA000` (`rep movsw`) |
| `vram.gfx_draw_span(seg, y, x0, x1, color)` | Горизонтальный отрезок с отсечением |
| `vram.gfx_draw_column(seg, x, y0, y1, color)` | Вертикальный отрезок с отсечением |
| `vram.gfx_fill_triangle(seg, x0, y0, x1, y1, x2, y2, color)` | Закрашенный треугольник |

## Настройка палитры (6-битный RGB)

Компоненты `r`, `g`, `b` в палитре VGA DAC имеют диапазон **`0..63`** (а не `0..255`):

```python
import bios
import vram
import cpu

def main():
    bios.set_mode(0x13)
    vram.gfx_set_palette(1, 6, 24, 34)   # тёмно-бирюзовый фон
    vram.gfx_set_palette(2, 63, 54, 10)  # жёлтый

    vram.gfx_clear(1)
    vram.gfx_rect(60, 40, 200, 120, 2)
    vram.gfx_vsync()

    bios.wait_key()
    bios.set_mode(0x03)
    cpu.hlt()

main()
```

## Двойная буферизация

Если рисовать сложный кадр прямо в `0xA000`, можно заметить мерцание. Чтобы его убрать:

1. Рисуйте весь кадр в свободный 64 КБ сегмент (например, `0x4000` или `0x8000`).
2. Дождитесь `vram.gfx_vsync()`.
3. Перенесите готовый кадр в видеопамять через `vram.gfx_copy_seg(0xA000, 0x4000)`.

Посмотреть готовый рабочий стол с окнами и палитрой из `examples_os/04_direct_vga_os/`:

```bash
make run-ex4
```

---

[<- Текстовая видеопамять 0xB800](./03_text_vram_and_tui.md) | [Оглавление](../00_index.md) | [Прерывания, IVT и @irq.handler ->](./05_interrupts_and_ivt.md)
