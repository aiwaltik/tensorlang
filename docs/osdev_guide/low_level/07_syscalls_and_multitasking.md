[<- Контроллер PIC и таймер PIT](./06_pic_pit_and_timers.md) | [Оглавление](../00_index.md) | [Сборка проекта и шпаргалка ->](../cheatsheet.md)

---

# Глава 9. Системные вызовы (`INT 0x80`) и задачи

Когда в системе появляется больше одной программы, им нужен общий и предсказуемый способ просить что-то у ядра — например, напечатать строку или узнать системное время. В UNIX-подобных ОС (и в примерах TensorLang) для этого используют программное прерывание **`INT 0x80`**.

В этой главе разберём, как устроен шлюз `INT 0x80`, как оформляется таблица задач **TCB (Task Control Block)** и как работают примитивы `cpu.init_iret_frame`, `cpu.func_addr` и `irq.set_return_stack` на примере `examples_os/03_multitasking_syscall_os/`.

---

## Системный вызов `INT 0x80`

Пользовательский код вызывает `irq.syscall(sys_num, bx=0, cx=0, dx=0)`: компилятор кладёт номер функции в `AX`, аргументы в `BX`, `CX`, `DX` и выполняет `int 0x80`.

Обработчик `@irq.handler` получает эти регистры как обычные параметры функции (`def syscall_isr(sys_num, arg1, arg2, arg3)`), выполняет нужную операцию и возвращает результат через `irq.set_return_regs(result, 0, 0, 0)`.

```mermaid
sequenceDiagram
    participant App as Программа
    participant CPU as CPU (INT 0x80)
    participant ISR as syscall_isr (@irq.handler)
    App->>CPU: irq.syscall(2, 130, 290, 0)
    CPU->>ISR: AX=2, BX=130, CX=290
    ISR->>ISR: res = arg1 + arg2 (420)
    ISR-->>CPU: irq.set_return_regs(420, 0, 0, 0)
    CPU-->>App: IRET -> AX = 420
```

### Минимальный обработчик `INT 0x80`

```python
import irq
import bios

syscall_ticks = 0

@irq.handler
def on_syscall(sys_num, arg1, arg2, arg3):
    global syscall_ticks
    syscall_ticks = syscall_ticks + 1

    if sys_num == 1:
        bios.println("Hello via INT 0x80!", 0x1F)
        irq.set_return_regs(1, 0, 0, 0)
    elif sys_num == 2:
        irq.set_return_regs(arg1 + arg2, 0, 0, 0)
    elif sys_num == 3:
        irq.set_return_regs(syscall_ticks, 0, 0, 0)
    else:
        irq.set_return_regs(0xFFFF, 0, 0, 0)

def init_syscalls():
    irq.install(0x80, on_syscall)
```

---

## Блок управления задачей (TCB) и стартовый кадр стека

Чтобы переключаться между задачами, ядро хранит для каждой из них **свой стек** и небольшую запись в таблице **TCB**. В `examples_os/03_multitasking_syscall_os/task_mgr.tns` каждая запись занимает 16 байт:

| Смещение | Поле | Смысл |
| :---: | :--- | :--- |
| `+0` | `slot` | Идентификатор задачи |
| `+2` | `saved_sp` | Указатель на вершину стека с сохранённым IRET-кадром |
| `+4` | `saved_ss` | Сегмент стека задачи |
| `+6` | `entry_ip` | Адрес функции точки входа (`cpu.func_addr(fn)`) |
| `+8` | `state` | `0=UNUSED`, `1=READY`, `2=RUNNING`, `3=DONE` |

Чтобы задачу можно было впервые запустить инструкцией `IRET`, компилятор предоставляет интринсик:

```python
new_sp = cpu.init_iret_frame(cpu.cs(), stack_top, entry_ip, 0x0202)
```

Он кладёт на стек `stack_top` готовый 12-словный кадр (`FLAGS=0x0202` с включённым флагом прерываний `IF=1`, `CS`, `IP=entry_ip`, обнулённые `AX..DI`, `DS`, `ES`) и возвращает новое значение `SP` (`stack_top - 24`).

### Защита таблицы задач спинлоком (`sync`)

В `task_mgr.tns` доступ к таблице защищён через `tensorlang/stdlib/sync.tns`:

- `sync.spin_init(seg, off)` — инициализация блокировки.
- `sync.spin_lock(seg, off)` / `sync.spin_unlock(seg, off)` — захват и освобождение через атомарный `mem.xchg8`.

### Как происходит переключение контекста

В обработчике таймера `@irq.handler` планировщик:
1. Сохраняет `irq.caller_ss()` и `irq.caller_sp()` в TCB текущей задачи.
2. Выбирает следующую задачу в состоянии `READY`.
3. Вызывает **`irq.set_return_stack(next_ss, next_sp)`**.
4. Когда обработчик завершается, трамплин переключает `SS:SP`, снимает со стека регистры новой задачи и выполняет `IRET` — управление оказывается уже в другой задаче.

Для прямого переключения вне прерывания есть `cpu.switch_task(new_ss, new_sp)`.

Посмотреть рабочий пример можно командой:

```bash
make run-ex3
```

---

[<- Контроллер PIC и таймер PIT](./06_pic_pit_and_timers.md) | [Оглавление](../00_index.md) | [Сборка проекта и шпаргалка ->](../cheatsheet.md)
