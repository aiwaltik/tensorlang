# Разработка ОС на TensorLang

Руководство по созданию операционных систем для x86 на TensorLang — от минимального 512-байтного загрузчика до прерываний, файловых систем, графики и задач.

Если вы ещё не знакомы с самим языком, сначала загляните в [Основы языка TensorLang](../language_guide/00_index.md). Справочник всех функций и модулей: [API_REFERENCE.md](../../API_REFERENCE.md).

## 1. Высокоуровневая разработка (`high_level/`)

- [Первый загрузчик (`boot.tns`)](./high_level/01_bootloader.md)
- [Загрузка первого ядра (`kernel.tns`)](./high_level/02_first_kernel.md)
- [Модули и стандартная библиотека](./high_level/03_modules_and_stdlib.md)
- [Клавиатура и простая оболочка](./high_level/04_keyboard_and_shell.md)
- [Диски и простая файловая система](./high_level/05_disks_and_custom_fs.md)

## 2. Низкоуровневая разработка (`low_level/`)

- [Память в Real Mode (`seg:off`) и куча](./low_level/01_memory_and_segments.md)
- [Порты ввода-вывода, часы, звук и COM-порт](./low_level/02_cpu_ports_and_devices.md)
- [Текстовая видеопамять `0xB800` и TUI](./low_level/03_text_vram_and_tui.md)
- [Графика VGA Mode 13h (`0xA000`)](./low_level/04_vga_mode13h_and_gui.md)
- [Прерывания, IVT и `@irq.handler`](./low_level/05_interrupts_and_ivt.md)
- [Контроллер PIC и таймер PIT](./low_level/06_pic_pit_and_timers.md)
- [Системные вызовы `INT 0x80` и задачи](./low_level/07_syscalls_and_multitasking.md)

## Справочник

- [Сборка проекта и шпаргалка](./cheatsheet.md)

## Готовые примеры (`examples_os/`)

| Команда | Папка | Что показывает |
| :--- | :--- | :--- |
| `make run-ex1` | `examples_os/01_bios_hw_os/` | Текстовая панель `0xB800`, CMOS RTC, PCI, COM1 и звук |
| `make run-ex2` | `examples_os/02_custom_fs_os/` | Простая ФС SimpleFS на дискете и куча |
| `make run-ex3` | `examples_os/03_multitasking_syscall_os/` | Таблица задач TCB и системные вызовы `INT 0x80` |
| `make run-ex4` | `examples_os/04_direct_vga_os/` | Графика VGA Mode 13h (`320×200×256`) |
| `make run-ex5` | `examples_os/05_custom_bootloader_os/` | Загрузчик `boot.tns` вручную (`cpu.org`) и ядро |
| `make run-ex6` | `examples_os/06_protected_mode_32bit_os/` | Сборка в 32-битном режиме (`--target x86_32`) |
