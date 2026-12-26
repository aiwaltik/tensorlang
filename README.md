<div align="center">
  <img src="icons/tensorlang-banner.png" alt="TensorLang — 16-bit x86 Systems Language" width="100%">

  <br>

  [Русская версия](README.ru.md) · [Getting Started](docs/language_guide/01_getting_started.md) · [Language Guide](docs/language_guide/00_index.md) · [OSDev Guide](docs/osdev_guide/00_index.md) · [API Reference](API_REFERENCE.md) · [LamaOS](lama_os/README.md)
</div>

<br>

TensorLang is a compiled programming language with Python-like syntax for 16-bit x86 Real Mode. Source files (`.tns`) compile to x86 assembly and assemble into flat binaries via NASM.

## Installation

Requires Python 3.10+, [NASM](https://www.nasm.us/), and [QEMU](https://www.qemu.org/).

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

Then clone the repository and install Python dependencies:

```bash
git clone https://github.com/aiwaltik/tensorlang.git
cd tensorlang
python3 -m pip install -r requirements.txt   # on Windows: python -m pip install -r requirements.txt
```

Verify the install (on Windows use `python` instead of `python3`):

```bash
python3 main.py path/to/file.tns --run
```

## Usage

```bash
python main.py file.tns                      # compile to file.asm and file.bin
python main.py file.tns --run                # compile and run in QEMU
python main.py file.tns -o out.asm -b out.bin
python main.py file.tns --no-bin             # emit assembly only
python main.py file.tns --program            # compile a userland program
```

## Documentation

- [Language Guide](docs/language_guide/00_index.md)
- [OSDev Guide](docs/osdev_guide/00_index.md)
- [API Reference](API_REFERENCE.md)
- [VS Code Extension](https://marketplace.visualstudio.com/items?itemName=tensorlang.tensorlang-support) ([source](tensorlang-support/))

## License

MIT — see [LICENSE](LICENSE).
