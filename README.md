<div align="center">
  <img src="icons/tensorlang-banner.png" alt="TensorLang — 16-bit x86 Systems Language" width="100%">

  <br>

  [Русская версия](README.ru.md) · [Getting Started](docs/language_guide/01_getting_started.md) · [Language Guide](docs/language_guide/00_index.md) · [OSDev Guide](docs/osdev_guide/00_index.md) · [API Reference](API_REFERENCE.md) · [LamaOS](lama_os/README.md)
</div>

<br>

TensorLang is a compiled programming language with Python-like syntax for 16-bit x86 Real Mode. Source files (`.tns`) compile to x86 assembly and assemble into flat binaries via NASM.

## Requirements

- Python 3.10+ (`pip install -r requirements.txt`)
- [NASM](https://www.nasm.us/)
- [QEMU](https://www.qemu.org/) (`qemu-system-x86_64`)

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
