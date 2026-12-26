# tensorlang/codegen/base_generator.py
import re
from typing import List, Optional

_DOT_UID_LABEL_RE = re.compile(r'(?<![a-zA-Z0-9_])\.([a-zA-Z_][a-zA-Z0-9_]*_\d+)\b')


class BaseGenerator:
    """Базовый класс для всех генераторов ассемблерного кода."""

    def __init__(self, parent):
        """
        parent: ссылка на основной CodeGenerator (для доступа к общим данным)
        """
        self.parent = parent

    @property
    def asm_code(self) -> List[str]:
        return self.parent.asm_code

    @property
    def data_gen(self):
        return self.parent.data_gen

    @property
    def expr_gen(self):
        return self.parent.expr_gen

    @property
    def cond_gen(self):
        return self.parent.cond_gen

    @property
    def stmt_gen(self):
        return self.parent.stmt_gen

    @property
    def print_gen(self):
        return self.parent.print_gen

    @property
    def collection_gen(self):
        return self.parent.collection_gen

    @property
    def used_functions(self):
        return self.parent.used_functions

    def emit(self, line: str) -> None:
        if '.' in line and not line.lstrip().startswith((';', 'db ')):
            line = _DOT_UID_LABEL_RE.sub(r'_L_\1', line)
        self.parent.asm_code.append(line)

    def emit_lines(self, lines: List[str]) -> None:
        for line in lines:
            self.emit(line)

    def emit_strcpy(
        self,
        label_prefix: str = "copy_loop",
        src_si: Optional[str] = None,
        dst_di: Optional[str] = None,
        prefix: Optional[str] = None
    ) -> None:
        """Генерирует компактный вызов копирования нуль-терминированной строки из DS:SI в ES/DS:DI."""
        if src_si is not None:
            self.parent.asm_code.append(f"    mov si, {src_si}")
        if dst_di is not None:
            self.parent.asm_code.append(f"    mov di, {dst_di}")
        self.parent._used_strcpy = True
        self.parent.asm_code.append("    call strcpy_si_di")

    def emit_alloc_str_buffer(self) -> None:
        """Выделяет слот в кольцевом буфере str_buffer и сохраняет DI в стек."""
        self.parent.data_gen.require_str_buffer()
        self.parent._used_alloc_str_slot = True
        self.parent.asm_code.extend([
            "    call alloc_str_slot",
            "    push di"
        ])