[<- Глава 17. Компилятор TLCC, ассемблер LASM и IDE](./17_self_hosted_compiler_and_lasm.md) | [Оглавление](./00_index.md)

---

# Глава 18. Справочник ABI LamaOS v5.0 (`INT 0x80..0x82`, `KCB`, `TLX1`)

Справочная таблица двоичного интерфейса ядра и серверов LamaOS v5.0.

## Конвенция вызова (`INT 0x80`, `0x81`, `0x82`)

| Регистр | На входе | На выходе (`IRET`) |
| :---: | :--- | :--- |
| `AX` | Номер вызова (`sys_num`) | Результат (`0xFFF0..0xFFFF` — ошибка) или `lo16` |
| `BX`, `CX`, `DX` | Аргументы 1, 2, 3 | `DX` = `hi16` для 32-битных вызовов (`SEEK32`/`TELL32`/`SIZE`) |
| `DS` | Сегмент данных клиента | Сохраняется |
| `ES:DI` | Доп. дальний буфер (`int86x`) | Сохраняются |

### Коды ошибок

| Код | Hex | Значение |
| :--- | :---: | :--- |
| `E_OK` | `0x0000` | Успех |
| `E_NOENT` | `0xFFFF` | Файл, каталог или хост не найден |
| `E_IO` | `0xFFFE` | Ошибка диска/DMA или неверный заголовок |
| `E_NOMEM` | `0xFFFD` | Нет свободных параграфов в `MCB` |
| `E_BADF` | `0xFFFC` | Неверный `fd` или `win_id` |
| `E_EXIST` | `0xFFFB` | Уже существует |
| `E_NOSPC` | `0xFFFA` | Нет свободных кластеров или слотов каталога |
| `E_NOTDIR` | `0xFFF9` | Не каталог (или непустой при `rmdir`) |
| `E_TIMEOUT` | `0xFFF8` | Сетевой таймаут |

## Системные вызовы ядра `INT 0x80` (`AX = 0..47`)

### Ядро, куча, питание (`0..9`)

| `AX` | Имя | Аргументы | Возврат |
| :---: | :--- | :--- | :--- |
| `0` | `SYS_GET_VERSION` | — | `0x0500` |
| `1` | `SYS_GET_TICKS` | — | `u16` |
| `2` | `SYS_GET_SYSCALLS` | — | `u16` |
| `3` | `SYS_KHEAP_ALLOC` | `BX=size` | `off` / `0` |
| `4` | `SYS_KHEAP_FREE_BYTES` | — | `u16` |
| `5` | `SYS_KHEAP_USED_BYTES` | — | `u16` |
| `6` | `SYS_SERIAL_LOG` | `BX=str_off` | `len` |
| `7` | `SYS_SOUND_BEEP` | `BX=hz`, `CX=dur` | `1` |
| `8` | `SYS_POWER_CTRL` | `BX=1` reboot, `2` off | — |
| `9` | `SYS_TASK_STEP` | `BX=slot (0..3)` | `status` |

### Файлы, аргументы, RTC, ENV, IPC (`10..25`)

| `AX` | Имя | Аргументы | Возврат |
| :---: | :--- | :--- | :--- |
| `10` | `SYS_FS_EXISTS` | `BX=path` | `1` / `0` |
| `11` | `SYS_FS_SIZE16` | `BX=path` | `AX=lo`, `DX=hi` |
| `12` | `SYS_FS_READ_ALL` | `BX=path`, `CX=buf`, `DX=max` | `bytes` |
| `13` | `SYS_FS_WRITE_ALL` | `BX=path`, `CX=buf`, `DX=len` | `0` / `err` |
| `14` | `SYS_FS_DELETE` | `BX=path` | `0` / `err` |
| `15` | `SYS_FS_READDIR_IDX` | `BX=idx`, `CX=out (0=count)` | `count` / `ok` |
| `16` | `SYS_SET_CMDLINE` | `BX=str` | `len` |
| `17` | `SYS_GET_CMDLINE` | `BX=dst`, `CX=max` | `len` |
| `18` | `SYS_RTC_QUERY` | `BX=0` time, `1` date, `2` sec | `packed u16` |
| `19` | `SYS_DRV_STATUS` | `BX=0` mask, `1` NIC, `2` PCI | `u16` |
| `20` | `SYS_ENV_GET` | `BX=key`, `CX=val_out` | `len` / `0` |
| `21` | `SYS_ENV_SET` | `BX=key`, `CX=val` | `1` / `0` |
| `22` | `SYS_CLIP_SET` | `BX=str` | `len` |
| `23` | `SYS_CLIP_GET` | `BX=dst`, `CX=max` | `len` |
| `24` | `SYS_IPC_SEND` | `BX=ch`, `CX=msg`, `DX=len` | `1` / `0` |
| `25` | `SYS_IPC_RECV` | `BX=ch`, `CX=dst`, `DX=peek` | `len` / `0` |

### `MCB` и оверлеи (`26..31`)

| `AX` | Имя | Аргументы | Возврат |
| :---: | :--- | :--- | :--- |
| `26` | `SYS_MCB_ALLOC_LO` | `BX=para`, `CX=flags` | `seg` / `0` |
| `27` | `SYS_MCB_ALLOC_HI` | `BX=para`, `CX=flags` | `seg` / `0` |
| `28` | `SYS_MCB_FREE` | `BX=seg` | `1` / `0` |
| `29` | `SYS_MCB_RESIZE` | `BX=seg`, `CX=new_para` | `1` / `0` |
| `30` | `SYS_MCB_STAT` | `BX=arena (0/1)`, `CX=out` | `free_para` |
| `31` | `SYS_OVL_CALL` | `BX=path`, `CX=ax`, `DX=bx` | `ret` |

### Иерархическая VFS FAT12 (`32..41`)

| `AX` | Имя | Аргументы | Возврат |
| :---: | :--- | :--- | :--- |
| `32` | `SYS_VFS_OPEN` | `BX=path`, `CX=mode (1=R, 2=W, 4=CREAT)` | `fd` / `err` |
| `33` | `SYS_VFS_CLOSE` | `BX=fd` | `0` / `err` |
| `34` | `SYS_VFS_READ` | `BX=fd`, `CX=buf`, `DX=count` | `bytes` |
| `35` | `SYS_VFS_WRITE` | `BX=fd`, `CX=buf`, `DX=count` | `bytes` |
| `36` | `SYS_VFS_SEEK32` | `BX=fd`, `CX=pos_hi`, `DX=pos_lo` | `0` / `err` |
| `37` | `SYS_VFS_TELL32` | `BX=fd` | `AX=lo`, `DX=hi` |
| `38` | `SYS_VFS_MKDIR` | `BX=path` | `0` / `err` |
| `39` | `SYS_VFS_RMDIR` | `BX=path` | `0` / `err` |
| `40` | `SYS_VFS_CHDIR` | `BX=path` | `0` / `err` |
| `41` | `SYS_VFS_GETCWD` | `BX=dst`, `CX=max` | `len` |

### Процессы (`42..47`)

| `AX` | Имя | Аргументы | Возврат |
| :---: | :--- | :--- | :--- |
| `42` | `SYS_PROC_SPAWN` | `BX=path`, `CX=args` | `exit_code` |
| `43` | `SYS_PROC_EXEC` | `BX=path`, `CX=args` | — / `err` |
| `44` | `SYS_PROC_EXIT` | `BX=exit_code` | — |
| `45` | `SYS_PROC_GETPID` | — | `pid` |
| `46` | `SYS_PROC_WAIT` | `BX=child_pid` | `exit_code` |
| `47` | `SYS_PROC_KILL` | `BX=pid`, `CX=sig` | `0` / `err` |

## `KCB` (`0x0800:0x0000`)

| Смещение | Размер | Поле |
| :--- | :---: | :--- |
| `0x0000..0x0003` | 4 Б | `kcb_magic` (`"KCB5"`) |
| `0x0004..0x000F` | 12 Б | `abi_ver`, `ticks_u32`, `syscalls_u32`, `cur_pid` |
| `0x0010..0x001F` | 16 Б | `saved_kernel_sp/ss`, `trampoline_vec` |
| `0x0020..0x003F` | 32 Б | `mcb_spinlock`, `mcb0_head` (`0x3000`), `mcb1_head` (`0x9000`) |
| `0x0040..0x007F` | 64 Б | Статусы и векторы `SYSUI` (`0x2000`) и `SYSNET` (`0x2800`) |
| `0x0080..0x009F` | 32 Б | Состояние мыши PS/2 (`IRQ12`) |
| `0x00A0..0x00FF` | 96 Б | `cmdline_arg`, `sys_errno` |
| `0x0100..0x03FF` | 768 Б | `pcb_table[16]` (16 × 48 Б) |
| `0x0400..0x05FF` | 512 Б | `sft_table[16]` (16 × 32 Б) |
| `0x0600..0x0DFF` | 2048 Б | `env` и каналы `IPC` |
| `0x0E00..0x15FF` | 2048 Б | Временные буферы VFS и заголовков `TLX1`/`OVL1` |
| `0x1600..0x35FF` | 8192 Б | `isa_dma_bounce_buf` (`0x09600..0x0B5FF`) |

## Каталоги системного тома `A:\`

- `A:\SYS\` — `KERNEL.SYS`, `SYSUI.SYS`, `SYSNET.SYS`, `TLCC_*.OVL`
- `A:\BIN\` — `SHELL.TLX`, `GUI.TLX`, `IDE.TLX`, `TLCC.TLX`, `LASM.TLX`, `BROWSER.TLX`, `PING.TLX`, `EXPLORER.TLX`
- `A:\ETC\` — `SYS.CFG`, `NET.CFG`, `AUTOEXEC.SH`
- `A:\DOC\` — `README.TXT`, `ABI.TXT`
- `A:\SRC\` — `LIB\`, `HELLO\`
- `A:\HOME\` — `NOTES.TXT`, `DOWNLOAD\`

---

[<- Глава 17. Компилятор TLCC, ассемблер LASM и IDE](./17_self_hosted_compiler_and_lasm.md) | [Оглавление](./00_index.md)
