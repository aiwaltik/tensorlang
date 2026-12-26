# tensorlang/cli/args.py
import argparse

def create_argument_parser() -> argparse.ArgumentParser:
    """Configures the command-line interface arguments for TensorLang."""
    parser = argparse.ArgumentParser(description="TensorLang OS Compiler & Toolchain")
    parser.add_argument('input', help='Входной .tns файл')
    parser.add_argument('-o', '--output', help='Выходной ASM файл')
    parser.add_argument('-b', '--bin', help='Выходной BIN файл')
    parser.add_argument('--no-bin', action='store_true', help='Не компилировать в BIN')
    parser.add_argument('--program', action='store_true', help='Компилировать как программу (не ядро)')
    parser.add_argument('--run', action='store_true', help='Запустить в QEMU')
    parser.add_argument('-O', '--opt-level', type=int, default=1, choices=[0, 1, 2], help='Уровень оптимизации (0=выкл, 1=стандарт, 2=максимум)')
    parser.add_argument('--target', default='x86_16', choices=['x86_16', 'x86_32'], help='Целевая архитектура (x86_16=Real Mode, x86_32=32-bit Protected Mode)')
    parser.add_argument('--debug', action='store_true', help='Выводить подробную отладочную информацию (по умолчанию выключено)')
    return parser
