[<- Прерывания, IVT и @irq.handler](./05_interrupts_and_ivt.md) | [Оглавление](../00_index.md) | [Системные вызовы INT 0x80 и задачи ->](./07_syscalls_and_multitasking.md)

---

# Глава 8. Контроллер PIC 8259A и системный таймер PIT 8253

Чтобы таймер и клавиатура могли регулярно прерывать процессор, между устройствами и CPU стоят две микросхемы:

- **PIC 8259A** — контроллер прерываний, который собирает линии `IRQ0`–`IRQ15` и говорит процессору, какой вектор вызвать.
- **PIT 8253/8254** — программируемый таймер, канал 0 которого подключён к `IRQ0` и задаёт системный «пульс».

В этой главе разберём оба модуля из стандартной библиотеки: `tensorlang/stdlib/pic.tns` и `tensorlang/stdlib/pit.tns`.

---

## Контроллер прерываний PIC 8259A (`pic`)

На IBM PC стоят два чипа 8259A в каскаде:
- **Master PIC** (порты `0x20` команда, `0x21` данные/маска) — обслуживает `IRQ0`–`IRQ7`.
- **Slave PIC** (порты `0xA0` команда, `0xA1` данные/маска) — обслуживает `IRQ8`–`IRQ15`, подключён к линии `IRQ2` ведущего контроллера.

По умолчанию в Real Mode линии `IRQ0`–`IRQ7` попадают на векторы `0x08`–`0x0F`, а `IRQ8`–`IRQ15` — на `0x70`–`0x77`. Если вы переходите к собственной схеме прерываний (или к защищённому режиму, где векторы `0x00`–`0x1F` заняты исключениями CPU), их переносят на `0x20`–`0x2F` с помощью **`pic.remap(0x20, 0x28)`**.

### Функции `tensorlang/stdlib/pic.tns`

| Функция | Что делает |
| :--- | :--- |
| `pic.remap(offset1=0x20, offset2=0x28)` | Переназначает базовые векторы Master и Slave PIC (ICW1–ICW4), сохраняя текущие маски |
| `pic.eoi(irq_line)` | Отправляет End-Of-Interrupt (`0x20`) в Master (и в Slave при `irq_line >= 8`) |
| `pic.eoi_master()` / `pic.eoi_slave()` | Прямой `EOI` для ведущего или обоих контроллеров |
| `pic.mask_irq(irq_line)` | Запрещает линию `IRQ` (ставит соответствующий бит в `IMR` в `1`) |
| `pic.unmask_irq(irq_line)` | Разрешает линию `IRQ` (сбрасывает бит в `0`) |
| `pic.get_mask_master()` / `get_mask_slave()` | Читает регистр маски `IMR` (`0x21` / `0xA1`) |
| `pic.set_mask_master(mask)` / `set_mask_slave(mask)` | Записывает полную 8-битную маску |

> [!TIP]
> Бит `1` в маске `IMR` означает «линия **замаскирована** (выключена)», бит `0` — «линия **разрешена**».

---

## Системный таймер PIT 8253/8254 (`pit`)

Базовая частота кварца PIT — `1 193 180 Гц`. По умолчанию BIOS оставляет в канале 0 делитель `0` (что означает `65 536`), и прерывание `IRQ0` приходит примерно **18.2 раза в секунду**.

Если нужна частота 100 Гц (тик каждые 10 мс), в `tensorlang/stdlib/pit.tns` делитель вычисляется без переполнения 16-битных чисел:

```python
scaled = cpu.udiv(59659, hz)
div = scaled * 20
```

### Функции `tensorlang/stdlib/pit.tns`

| Функция | Что делает |
| :--- | :--- |
| `pit.set_frequency(hz)` | Ставит частоту канала 0 (`19..59659` Гц), например `pit.set_frequency(100)` |
| `pit.set_divisor(divisor)` | Записывает сырой 16-битный делитель (`0` = `65536`, ~18.2 Гц) |
| `pit.compute_divisor(hz)` | Считает делитель для заданной частоты |
| `pit.read_counter()` | Фиксирует (Latch) и читает текущее значение убывающего счётчика канала 0 |
| `pit.reset_default()` | Возвращает стандартные ~18.2 Гц |
| `pit.prof_start()` / `pit.prof_elapsed(start_cnt)` | Простой замер длительности участка кода в аппаратных тиках (~1.193 МГц) |

---

## Пример: счётчик тиков uptime на `IRQ0`

```python
import cpu
import irq
import pic
import pit
import vram

ticks = 0

@irq.handler
def on_timer():
    global ticks
    ticks = ticks + 1
    irq.eoi(0)

def main():
    vram.text_clear(0x1F)
    vram.text_puts(0, 2, "PIT Timer Demo (100 Hz)", 0x1E)

    # Сохраняем прежний вектор 0x08 (если нужно будет вернуть BIOS)
    cpu.cli()
    irq.install(0x08, on_timer)
    pit.set_frequency(100)
    pic.unmask_irq(0)
    cpu.sti()

    while ticks < 200:
        cpu.hlt()

    vram.text_puts(2, 2, "2 seconds elapsed (200 ticks)!", 0x1A)
    pit.reset_default()
    cpu.cli()
    cpu.hlt()

main()
```

### Зачем здесь `cpu.hlt()` в цикле?

Без `cpu.hlt()` цикл `while ticks < 200:` будет впустую крутиться на 100% загрузки ядра. С `cpu.hlt()` процессор засыпает и просыпается только на каждом тике таймера (каждые 10 мс), проверяет условие и снова спит.

---

[<- Прерывания, IVT и @irq.handler](./05_interrupts_and_ivt.md) | [Оглавление](../00_index.md) | [Системные вызовы INT 0x80 и задачи ->](./07_syscalls_and_multitasking.md)
