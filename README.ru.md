<div align="center">
  <img src="icons/tensorlang-banner.png" alt="TensorLang — 16-bit x86 Systems Language" width="100%">

  <br>

  [English](README.md) · [Введение](docs/language_guide/01_getting_started.md) · [Руководство по языку](docs/language_guide/00_index.md) · [Руководство по OSDev](docs/osdev_guide/00_index.md) · [Справочник API](API_REFERENCE.md) · [LamaOS](lama_os/README.md)
</div>

<br>

TensorLang — компилируемый язык программирования с Python-подобным синтаксисом для 16-битного x86 Real Mode. Исходные файлы (`.tns`) компилируются в ассемблер x86 и собираются в бинарники через NASM.

## Установка

Нужны Python 3.10+, [NASM](https://www.nasm.us/) и [QEMU](https://www.qemu.org/).

**Ubuntu / Debian:**
```bash
sudo apt update && sudo apt install -y python3 python3-pip nasm qemu-system-x86
```

**macOS (Homebrew):**
```bash
brew install python nasm qemu
```

**Windows (winget):**
```powershell
winget install --id Python.Python.3.12
winget install --id NASM.NASM
winget install --id SoftwareFreedomConservancy.QEMU
```

Клонируйте репозиторий и установите Python-зависимости:

```bash
git clone https://github.com/aiwaltik/tensorlang.git
cd tensorlang
python3 -m pip install -r requirements.txt   # на Windows: python -m pip install -r requirements.txt
```

Проверка (на Windows используйте `python` вместо `python3`):

```bash
python3 main.py path/to/file.tns --run
```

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
