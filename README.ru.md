<div align="center">
  <img src="icons/tensorlang-banner.png" alt="TensorLang — 16-bit x86 Systems Language" width="100%">

  <br>

  [English](README.md) · [Введение](docs/language_guide/01_getting_started.md) · [Руководство по языку](docs/language_guide/00_index.md) · [Руководство по OSDev](docs/osdev_guide/00_index.md) · [Справочник API](API_REFERENCE.md) · [LamaOS](lama_os/README.md)
</div>

<br>

TensorLang — компилируемый язык программирования с Python-подобным синтаксисом для 16-битного x86 Real Mode. Исходные файлы (`.tns`) компилируются в ассемблер x86 и собираются в бинарники через NASM.

## Требования

- Python 3.10+ (`pip install -r requirements.txt`)
- [NASM](https://www.nasm.us/)
- [QEMU](https://www.qemu.org/) (`qemu-system-x86_64`)

## Использование

```bash
python main.py file.tns                      # скомпилировать в file.asm и file.bin
python main.py file.tns --run                # скомпилировать и запустить в QEMU
python main.py file.tns -o out.asm -b out.bin
python main.py file.tns --no-bin             # только .asm, без запуска NASM
python main.py file.tns --program            # собрать программу (не ядро ОС)
```

## Документация

- [Руководство по языку](docs/language_guide/00_index.md)
- [Руководство по OSDev](docs/osdev_guide/00_index.md)
- [Справочник API](API_REFERENCE.md)
- [Расширение для VS Code](https://marketplace.visualstudio.com/items?itemName=tensorlang.tensorlang-support) ([исходники](tensorlang-support/))

## Лицензия

MIT — см. [LICENSE](LICENSE).
