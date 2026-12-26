# LamaOS

16-bit x86 Real Mode operating system written in [TensorLang](../README.md).

LamaOS boots from a 1.44 MB hierarchical FAT12 floppy image (`/BIN`, `/SYS`, `/ETC`, `/DOC`, `/SRC`, `/HOME`) and runs in QEMU.

## Build & Run

From the repository root (requires Python 3.10+, `nasm`, `qemu-system-x86_64`, `make`):

```bash
make image          # build bootloader, kernel, sysui, sysnet, programs, and os-image.img
make run            # boot os-image.img in QEMU (with PC Speaker audio and ne2k_isa networking)
```

Incremental rebuild of a single program:

```bash
make update shell
```

## Layout

| Path | Description |
| :--- | :--- |
| `bootloader/` | Stage-1 FAT12 boot sector (`boot.asm`) |
| `kernel/` | Core kernel (`kernel.tns`), memory (`kmemory`, `kmcb`), processes/tasks (`kproc`, `ktasks`), IPC (`kipc`), syscalls (`ksyscalls`), environment (`kenv`), filesystem (`fs/`) |
| `drivers/` | Hardware drivers: disk, network, PCI, RTC, serial, sound, video |
| `sysui/` | Graphical UI subsystem (`SYSUI.BIN`) |
| `sysnet/` | Network stack (`SYSNET.BIN`) |
| `api/` | System API headers/helpers for userland programs |
| `programs/` | Userland apps and utilities (`shell`, `gui`, `explorer`, `editor`, `ide`, `debug`, `hexview`, `sysmon`, `top`, `netstat`, `ping`, `browser`, `pkg`, `tlcc`, `lasm`, games, etc.) |
| `disk_root/` | Static files packed into the floppy image |

## Tests

From the repository root:

```bash
make test-qemu
```
