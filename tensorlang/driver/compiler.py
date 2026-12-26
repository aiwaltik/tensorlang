# tensorlang/driver/compiler.py
import os
import sys
import math
from typing import List, Optional, Tuple, Union
from tensorlang.frontend.parser.base_parser import Parser
from tensorlang.frontend.parser.indentation import validate_indentation
from tensorlang.frontend.tnsx import TNSXTranspiler
from tensorlang.frontend.preprocessor import ImportResolver
from tensorlang.codegen import CodeGenerator
from tensorlang.backend import Assembler
from tensorlang.ast import Program
from tensorlang.core.diagnostics import Diagnostics
from tensorlang.core.progress import ProgressSpinner


class TensorLangCompiler:
    """
    Main Compiler Pipeline Coordinator:
    1. Preprocesses TNSX markup to pure .tns code
    2. Parses source code into AST
    3. Resolves local module imports & namespaces
    4. Runs AST & ASM optimization passes
    5. Generates 16-bit x86 Real Mode NASM assembly
    6. Links required runtime subroutines
    7. Assembles to flat binary using NASM
    """
    def __init__(self, opt_level: int = 1, target: str = "x86_16"):
        self.opt_level = opt_level
        self.target = target
        self.parser = Parser()
        if target == "x86_32":
            from tensorlang.codegen.x86_32 import CodeGenerator32
            self.generator = CodeGenerator32(opt_level=opt_level)
        else:
            self.generator = CodeGenerator(opt_level=opt_level)
        self.assembler = Assembler()
        self.import_resolver = ImportResolver(
            parser_factory=Parser,
            transpiler_factory=TNSXTranspiler
        )
        self._last_raw_source_lines: List[str] = []

    def _preprocess_source(
        self,
        source_file: str,
        spinner: Optional[ProgressSpinner] = None,
    ) -> Tuple[List[str], List[str], str]:
        """Reads source lines, validates indentation, and transpiles TNSX markup."""
        self._last_raw_source_lines = []
        if spinner:
            spinner.set_stage("Чтение и препроцессинг TNSX...")
        with open(source_file, 'r', encoding='utf-8') as f:
            raw_source_lines = f.readlines()
        self._last_raw_source_lines = raw_source_lines
        source_lines = list(raw_source_lines)

        validate_indentation(source_lines, source_file)

        base_dir = os.path.dirname(os.path.abspath(source_file))
        transpiler = TNSXTranspiler(base_dir=base_dir)
        source_lines = transpiler.transpile(source_lines)
        return raw_source_lines, source_lines, base_dir

    def _parse_and_resolve_imports(
        self,
        source_lines: List[str],
        base_dir: str,
        debug: bool = False,
        spinner: Optional[ProgressSpinner] = None,
    ) -> Program:
        """Parses preprocessed source lines into an AST and resolves module imports."""
        if spinner:
            spinner.set_stage("Синтаксический анализ AST...")
        ast = self.parser.parse(source_lines, validate=False)

        if spinner:
            spinner.set_stage("Разрешение модулей и импортов...")
        ast, _ = self.import_resolver.resolve(ast, base_dir)
        if debug:
            Diagnostics.info("Парсинг и разрешение импортов завершены")
        return ast

    def _generate_assembly(
        self,
        ast: Program,
        is_kernel: bool = True,
        debug: bool = False,
        spinner: Optional[ProgressSpinner] = None,
    ) -> List[str]:
        """Synchronizes global attributes and generates optimized 16-bit x86 NASM assembly."""
        if spinner:
            spinner.set_stage("Оптимизация и генерация x86 ASM...")
        self.generator.global_attributes_map = self.parser.global_attributes_map
        self.generator.current_source_file = getattr(self, '_current_source_file', None)
        asm_code = self.generator.generate(ast, is_kernel)
        if debug:
            Diagnostics.info("Генерация и оптимизация ASM кода завершена")
        return asm_code

    def _assemble_binary(
        self,
        asm_file: str,
        output_bin: Optional[Union[str, bool]] = None,
        source_file: Optional[str] = None,
        debug: bool = False,
        spinner: Optional[ProgressSpinner] = None,
    ) -> Optional[str]:
        """Assembles the generated NASM file into a flat binary when requested."""
        base_stem = os.path.splitext(source_file or asm_file)[0]
        bin_file = (
            output_bin
            if (output_bin is not None and not isinstance(output_bin, bool))
            else (base_stem + '.bin')
        )
        if output_bin is not False:
            if spinner:
                spinner.set_stage("Ассемблирование NASM...")
            success = self.assembler.assemble(asm_file, bin_file, silent=not debug)
            if not success:
                raise RuntimeError(f"NASM assembly failed for {asm_file}")
            try:
                self._verify_16bit_segment_budget(asm_file, bin_file)
            except RuntimeError as budget_err:
                if not is_kernel and 'segment overflow' in str(budget_err):
                    from tools.pack_tlx2 import build_tlx2_small_from_asm
                    build_tlx2_small_from_asm(asm_file, bin_file)
                    self._verify_16bit_segment_budget(asm_file, bin_file)
                else:
                    raise
            return bin_file
        return None

    @staticmethod
    def _verify_16bit_segment_budget(asm_file: str, bin_file: str) -> None:
        """Ensure 16-bit Real-Mode (.text + .data + .bss + stack) never wraps past 64 KB."""
        if not os.path.isfile(bin_file) or not os.path.isfile(asm_file):
            return
        with open(bin_file, 'rb') as bf:
            hdr = bf.read(32)
            bf.seek(0, os.SEEK_END)
            bin_sz = bf.tell()
        if len(hdr) >= 32 and hdr[:4] == b'TLX2':
            from tools.pack_tlx2 import parse_tlx2_header
            with open(bin_file, 'rb') as bf:
                parsed = parse_tlx2_header(bf.read())
            for si, (_foff, fsz, mpara, bs, be) in enumerate(parsed.segs):
                if fsz > 65520 or (mpara << 4) > 0x10000:
                    raise RuntimeError(
                        f"TLX2 segment {si} overflow in {bin_file}: file_size={fsz} B, mem_para={mpara}"
                    )
                if be < bs:
                    raise RuntimeError(
                        f"TLX2 segment {si} invalid bss range in {bin_file}: {bs}..{be}"
                    )
            return
        if bin_sz > 65536:
            raise RuntimeError(
                f"16-bit Real-Mode segment overflow in {bin_file}: binary size {bin_sz} B > 65536 B"
            )
        with open(asm_file, 'r', encoding='utf-8', errors='ignore') as af:
            asm_txt = af.read()
        if 'times 510 - ($ - $$) db 0' in asm_txt and bin_sz == 512:
            with open(bin_file, 'rb') as bf:
                raw_sector = bf.read(512)
            if len(raw_sector) == 512 and raw_sector[510:512] == b'\x55\xaa':
                pad_bytes = 0
                idx = 509
                while idx >= 0 and raw_sector[idx] == 0:
                    pad_bytes += 1
                    idx -= 1
                if pad_bytes <= 16:
                    Diagnostics.warning(
                        f"Boot sector {bin_file} is nearly full ({510 - pad_bytes}/510 B used, ~{pad_bytes} B free before 0xAA55)."
                    )
        if 'section .bss' not in asm_txt:
            return
        bss_part = asm_txt.split('section .bss', 1)[1]
        import re as _re
        bss_sz = sum(
            int(m.group(2)) * (1 if m.group(1) == 'resb' else (2 if m.group(1) == 'resw' else 4))
            for m in _re.finditer(r'\b(resb|resw|resd)\s+(\d+)', bss_part)
        )
        total_mem = bin_sz + bss_sz
        min_stack = 2048
        if len(hdr) >= 12 and hdr[2:6] == b'TLX1':
            import struct as _struct
            bss_s, bss_e = _struct.unpack_from('<HH', hdr, 6)
            if bss_e < bss_s or total_mem + min_stack > 0xFFF0:
                raise RuntimeError(
                    f"16-bit Real-Mode segment overflow in {bin_file}: "
                    f"code+data={bin_sz} B + bss={bss_sz} B = {total_mem} B (max {0xFFF0 - min_stack} B)"
                )
        elif total_mem + min_stack > 0xFFF0:
            raise RuntimeError(
                f"16-bit Real-Mode segment overflow in {bin_file}: "
                f"code+data={bin_sz} B + bss={bss_sz} B = {total_mem} B (max {0xFFF0 - min_stack} B)"
            )

    def _format_compile_error(
        self,
        error: Exception,
        source_file: str,
        raw_source_lines: List[str],
        spinner: Optional[ProgressSpinner] = None,
    ) -> str:
        """Formats a compiler error into a rich Python-like traceback and reports it."""
        err_line = (
            getattr(error, 'line_num', 0)
            or getattr(self.generator, 'current_line_num', 0)
            or getattr(self.parser, 'line_num', 0)
        )
        err_src = (
            getattr(error, 'source_line', '')
            or getattr(self.generator, 'current_source_line', '')
            or None
        )
        err_scope = (
            getattr(error, 'scope_name', '')
            or getattr(self.generator, 'current_function', None)
            or '<module>'
        )
        tb_text = Diagnostics.format_python_traceback(
            error,
            source_file=source_file,
            source_lines=raw_source_lines,
            line_num=err_line,
            source_line=err_src,
            scope_name=err_scope,
        )
        error.python_traceback = tb_text
        if spinner:
            spinner.finish_error(tb_text)
        else:
            print(tb_text, file=sys.stderr)
        return tb_text

    def compile(self, source_file: str,
                output_asm: Optional[str] = None,
                output_bin: Optional[Union[str, bool]] = None,
                debug: bool = False,
                is_kernel: bool = True,
                use_spinner: bool = True) -> str:
        """Compiles a .tns source file into an assembly file and optional binary."""
        spinner = None
        target_name = os.path.basename(source_file)
        if not debug and use_spinner:
            spinner = ProgressSpinner(target_name)
            spinner.start()

        raw_source_lines: List[str] = []
        self._last_raw_source_lines = []
        try:
            raw_source_lines, source_lines, base_dir = self._preprocess_source(
                source_file, spinner=spinner
            )

            mode_str = "Ядро" if is_kernel else "Программа"
            if debug:
                Diagnostics.info(
                    f"Компиляция файла: {source_file} (Режим: {mode_str}, Opt: -O{self.opt_level}) [TNSX Enabled]"
                )

            ast = self._parse_and_resolve_imports(
                source_lines, base_dir, debug=debug, spinner=spinner
            )
            self._current_source_file = source_file
            asm_code = self._generate_assembly(
                ast, is_kernel=is_kernel, debug=debug, spinner=spinner
            )

            asm_file = output_asm or (os.path.splitext(source_file)[0] + '.asm')
            self._save_asm(asm_file, asm_code)
            if debug:
                Diagnostics.success(f"ASM файл создан: {asm_file}")
                if hasattr(self.generator, 'get_debug_info'):
                    self.generator.get_debug_info().print_debug_info()

            bin_file = self._assemble_binary(
                asm_file,
                output_bin=output_bin,
                source_file=source_file,
                debug=debug,
                spinner=spinner,
            )

            if spinner:
                size = os.path.getsize(bin_file) if (bin_file and os.path.exists(bin_file)) else 0
                sectors = math.ceil(size / 512) if size > 0 else 0
                out_name = os.path.basename(bin_file if bin_file else asm_file)
                spinner.finish_success(out_name, size, sectors)

            return asm_file

        except Exception as e:
            if not raw_source_lines and self._last_raw_source_lines:
                raw_source_lines = self._last_raw_source_lines
            self._format_compile_error(e, source_file, raw_source_lines, spinner=spinner)
            raise

    def _save_asm(self, filename: str, asm_code: list):
        """Saves generated assembly lines to disk."""
        os.makedirs(os.path.dirname(os.path.abspath(filename)), exist_ok=True)
        with open(filename, 'w', encoding='utf-8') as f:
            f.write('\n'.join(asm_code) + '\n')
