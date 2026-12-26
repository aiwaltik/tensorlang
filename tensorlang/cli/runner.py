# tensorlang/cli/runner.py
import os
import sys
from tensorlang.cli.args import create_argument_parser
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.backend.assembler import Assembler
from tensorlang.core.diagnostics import Diagnostics

def main():
    if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')

    parser = create_argument_parser()
    args = parser.parse_args()

    base_name = os.path.splitext(args.input)[0]

    output_asm = args.output or f"{base_name}.asm"
    output_bin = args.bin if not args.no_bin else None
    if output_bin is None and not args.no_bin:
        output_bin = f"{base_name}.bin"

    if not os.path.exists(args.input):
        Diagnostics.error(f"Файл не найден: {args.input}")
        sys.exit(1)

    compiler = TensorLangCompiler(opt_level=args.opt_level, target=getattr(args, 'target', 'x86_16'))
    norm_path = args.input.replace('\\', '/')
    is_program = getattr(args, 'program', False) or ('/programs/' in norm_path)
    try:
        with open(args.input, 'r', encoding='utf-8', errors='ignore') as f:
            if 'cpu.kernel_entry(' in f.read():
                is_program = False
    except Exception:
        pass
    try:
        compiler.compile(
            source_file=args.input,
            output_asm=output_asm,
            output_bin=output_bin if not args.no_bin else False,
            debug=args.debug,
            is_kernel=not is_program
        )
    except Exception:
        sys.exit(1)

    if args.run and not args.no_bin and output_bin:
        if os.path.exists(output_bin):
            Assembler.run_in_qemu(output_bin)

if __name__ == '__main__':
    main()
