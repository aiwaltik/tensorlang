# tensorlang/codegen/runtime_builder.py
import re
from typing import Dict, List, Optional, Set, Tuple
from .base_generator import BaseGenerator


class RuntimeBuilder(BaseGenerator):
    """Builds and strips the runtime assembly section for CodeGenerator."""

    _DATA_DIRECTIVES = {
        'db', 'dw', 'dd', 'dq', 'dt',
        'resb', 'resw', 'resd', 'equ', 'times',
    }
    _NON_LABEL_KEYWORDS = _DATA_DIRECTIVES | {
        'section', 'bits', 'org', 'global', 'extern', 'segment', 'align',
    }
    _UNCONDITIONAL_TERMINATORS = {
        'ret', 'retn', 'retf', 'iret', 'iretw', 'jmp',
    }
    _CONTIGUOUS_DATA_DEPS = {
        'font_cp866_part1_reg': {'font_cp866_part1_box'},
        'font_cp866_part2_box': {'font_cp866_part2_rus'},
        'rtc_year': {
            'rtc_month', 'rtc_day', 'rtc_hour',
            'rtc_min', 'rtc_sec', 'rtc_dow', 'rtc_yday',
        },
    }
    _RE_ZERO_TIMES_INLINE = re.compile(
        r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*:?\s+times\s+(\d+)\s+(db|dw|dd)\s+0\s*$',
        re.IGNORECASE,
    )
    _RE_ZERO_TIMES_BODY = re.compile(
        r'^times\s+(\d+)\s+(db|dw|dd)\s+0\s*$',
        re.IGNORECASE,
    )
    _RE_SOLO_LABEL = re.compile(r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*$')
    _UNIT_BYTES = {'db': 1, 'dw': 2, 'dd': 4}
    _RES_DIRECTIVE = {'db': 'resb', 'dw': 'resw', 'dd': 'resd'}

    def __init__(self, parent_generator):
        super().__init__(parent_generator)

    def _split_zero_runtime_buffers(self, asm_lines: List[str]) -> Tuple[List[str], List[str]]:
        protected: Set[str] = set(self._CONTIGUOUS_DATA_DEPS.keys())
        for deps in self._CONTIGUOUS_DATA_DEPS.values():
            protected.update(deps)

        text_lines: List[str] = []
        bss_lines: List[str] = []
        i = 0
        n = len(asm_lines)
        while i < n:
            line = asm_lines[i]
            code_part = self._strip_asm_comment(line).strip()
            if code_part:
                m_inline = self._RE_ZERO_TIMES_INLINE.match(code_part)
                if m_inline:
                    lbl = m_inline.group(1)
                    count = int(m_inline.group(2))
                    unit = m_inline.group(3).lower()
                    if (
                        lbl.lower() not in self._NON_LABEL_KEYWORDS
                        and lbl not in protected
                        and count * self._UNIT_BYTES[unit] >= 16
                    ):
                        bss_lines.append(f"{lbl} {self._RES_DIRECTIVE[unit]} {count}")
                        i += 1
                        continue

                m_lbl = self._RE_SOLO_LABEL.match(code_part)
                if m_lbl and i + 1 < n:
                    lbl = m_lbl.group(1)
                    next_code = self._strip_asm_comment(asm_lines[i + 1]).strip()
                    m_body = self._RE_ZERO_TIMES_BODY.match(next_code)
                    if (
                        m_body
                        and lbl.lower() not in self._NON_LABEL_KEYWORDS
                        and lbl not in protected
                    ):
                        count = int(m_body.group(1))
                        unit = m_body.group(2).lower()
                        if count * self._UNIT_BYTES[unit] >= 16:
                            bss_lines.append(f"{lbl} {self._RES_DIRECTIVE[unit]} {count}")
                            i += 2
                            continue

            text_lines.append(line)
            i += 1

        return text_lines, bss_lines

    def build_runtime_asm_sections(
        self,
        root_asm_lines: Optional[List[str]] = None,
        split_bss: bool = True,
    ) -> Tuple[List[str], List[str]]:
        if getattr(self.parent, 'custom_org', None) is None:
            self.parent.used_functions.update(['print_char', 'read_char'])
            if getattr(self.parent, 'is_kernel', False):
                self.parent.used_functions.add('load_cp866_font')

        if getattr(self.parent, '_used_str_index', False):
            self.parent.used_functions.update(['len_string', 'raise_dispatch'])

        emit_raise = (
            self.parent.has_exceptions
            or getattr(self.parent, '_emit_raise', False)
            or ('raise_dispatch' in self.parent.used_functions)
        )
        if emit_raise:
            self.parent._emit_raise = True
            self.parent.used_functions.update([
                'print_string', 'print_string_no_newline', 'print_newline', 'print_char'
            ])

        req_syms = self.parent.used_functions - {'raise_dispatch'}
        is_prog_mode = (
            not getattr(self.parent, 'is_kernel', False)
            and getattr(self.parent, 'custom_org', None) is None
        )
        if is_prog_mode:
            all_syms = self.parent.linker.resolve_dependencies(req_syms)
            linked_asm = ["", "; ========== СТАНДАРТНЫЕ ФУНКЦИИ РАНТАЙМА ==========", ""]
            for sym in sorted(all_syms):
                if sym == 'load_cp866_font':
                    linked_asm.extend([
                        "load_cp866_font:",
                        "    push ax",
                        "    push bx",
                        "    push cx",
                        "    push dx",
                        "    push es",
                        "    xor ax, ax",
                        "    mov es, ax",
                        "    cmp word [es:0x0202], 0",
                        "    je .skip_kfont",
                        "    mov ax, 26",
                        "    mov bx, 4",
                        "    xor cx, cx",
                        "    xor dx, dx",
                        "    int 0x80",
                        ".skip_kfont:",
                        "    pop es",
                        "    pop dx",
                        "    pop cx",
                        "    pop bx",
                        "    pop ax",
                        "    ret",
                        "",
                    ])
                else:
                    template = self.parent.linker.repo.get_function(sym)
                    if template:
                        linked_asm.extend(template)
                        linked_asm.append("")
        else:
            linked_asm = list(self.parent.linker.link(req_syms))
        if emit_raise:
            exit_ins = "    jmp $" if getattr(self.parent, 'is_kernel', False) else "    retf"
            val_pfx = (
                getattr(self.parent, '_val_err_pfx_lbl', None)
                or self.parent.data_gen.add_string("ValueError: ")
            )
            linked_asm.extend([
                "",
                "raise_dispatch:",
                "    cmp word [exc_depth], 0",
                "    jg .raise_caught",
                "    cmp word [exc_type], 10",
                "    jne .raise_no_vpfx",
                "    mov si, [exc_msg]",
                "    or si, si",
                "    jz .raise_no_vpfx",
                "    cmp byte [si], 'V'",
                "    je .raise_no_vpfx",
                f"    mov si, {val_pfx}",
                "    call print_string_no_newline",
                ".raise_no_vpfx:",
                "    mov si, [exc_msg]",
                "    or si, si",
                "    jz .raise_halt",
                "    call print_string_no_newline",
                "    mov si, [exc_bad_str]",
                "    or si, si",
                "    jz .raise_nl",
                "    mov al, ':'",
                "    call print_char",
                "    mov al, ' '",
                "    call print_char",
                "    mov al, 39",
                "    call print_char",
                "    mov si, [exc_bad_str]",
                "    call print_string_no_newline",
                "    mov al, 39",
                "    call print_char",
                ".raise_nl:",
                "    call print_newline",
                ".raise_halt:",
                "    mov sp, [exc_initial_sp]",
                exit_ins,
                ".raise_caught:",
                "    mov word [exc_bad_str], 0",
                "    dec word [exc_depth]",
                "    mov bx, [exc_depth]",
                "    shl bx, 1",
                "    mov sp, [exc_sp_stack + bx]",
                "    jmp word [exc_handler_stack + bx]",
            ])

        if getattr(self.parent, '_used_strcpy', False):
            linked_asm.extend([
                "",
                "strcpy_si_di:",
                "    lodsb",
                "    stosb",
                "    or al, al",
                "    jnz strcpy_si_di",
                "    ret",
            ])

        if getattr(self.parent, '_used_alloc_str_slot', False) or getattr(self.parent, '_used_str_index', False):
            is_krn = getattr(self.parent, 'is_kernel', False) and getattr(self.parent, 'custom_org', None) is None
            slot_step = 128 if is_krn else 256
            slot_mask = "0x07FF" if is_krn else "0x0FFF"
            linked_asm.extend([
                "",
                "alloc_str_slot:",
                "    mov di, str_buffer",
                "    add di, [str_buf_offset]",
                f"    add word [str_buf_offset], {slot_step}",
                f"    and word [str_buf_offset], {slot_mask}",
                "    ret",
            ])

        if getattr(self.parent, '_used_str_index', False):
            idx_msg_lbl = self.parent.data_gen.add_string("string index out of range")
            linked_asm.extend([
                "",
                "str_index_ord:",
                "    push cx",
                "    call len_string",
                "    cmp bx, 0",
                "    jge .nonneg",
                "    add bx, cx",
                ".nonneg:",
                "    cmp bx, 0",
                "    jl .err",
                "    cmp bx, cx",
                "    jge .err",
                "    add si, bx",
                "    xor ax, ax",
                "    mov al, [si]",
                "    pop cx",
                "    ret",
                ".err:",
                "    pop cx",
                f"    mov word [exc_msg], {idx_msg_lbl}",
                "    mov word [exc_obj], 0",
                "    mov word [exc_type], 8",
                "    call raise_dispatch",
                "    xor ax, ax",
                "    ret",
                "",
                "str_index_str:",
                "    call str_index_ord",
                "    call alloc_str_slot",
                "    mov [di], al",
                "    mov byte [di+1], 0",
                "    mov si, di",
                "    mov ax, si",
                "    ret",
            ])

        base_lines = root_asm_lines if root_asm_lines is not None else self.parent.asm_code
        stripped_asm = self._strip_unused_asm_procedures(linked_asm, base_lines)
        if split_bss:
            return self._split_zero_runtime_buffers(stripped_asm)
        return stripped_asm, []

    def build_runtime_asm(self) -> List[str]:
        stripped_asm, _ = self.build_runtime_asm_sections(self.parent.asm_code, split_bss=False)
        self.parent.asm_code.extend(stripped_asm)
        return stripped_asm

    @staticmethod
    def _strip_asm_comment(line: str) -> str:
        in_single = False
        in_double = False
        for i, ch in enumerate(line):
            if ch == "'" and not in_double:
                in_single = not in_single
            elif ch == '"' and not in_single:
                in_double = not in_double
            elif ch == ';' and not in_single and not in_double:
                return line[:i]
        return line

    @classmethod
    def _strip_string_literals(cls, code_part: str) -> str:
        return re.sub(r"'[^']*'|\"[^\"]*\"", " ", code_part)

    @classmethod
    def _extract_identifiers(cls, code_part: str) -> Set[str]:
        cleaned = cls._strip_string_literals(code_part)
        return set(re.findall(r'(?<![.\w])([a-zA-Z_][a-zA-Z0-9_]*)\b', cleaned))

    @classmethod
    def _match_top_level_label(cls, code_part: str):
        m_colon = re.match(r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*:(.*)$', code_part)
        if m_colon:
            lbl = m_colon.group(1)
            if lbl.lower() not in cls._NON_LABEL_KEYWORDS:
                return lbl, m_colon.group(2).strip()

        m_data = re.match(
            r'^([a-zA-Z_][a-zA-Z0-9_]*)\s+(db|dw|dd|dq|dt|resb|resw|resd|equ|times)\b(.*)$',
            code_part,
            re.IGNORECASE,
        )
        if m_data:
            lbl = m_data.group(1)
            if lbl.lower() not in cls._NON_LABEL_KEYWORDS:
                rest = f"{m_data.group(2)} {m_data.group(3)}".strip()
                return lbl, rest

        return None, None

    @classmethod
    def _compute_falls_through(cls, body_statements: List[str]) -> bool:
        exec_stmts = []
        for stmt in body_statements:
            parts = stmt.split()
            if not parts:
                continue
            first_word = parts[0].lower()
            if first_word in cls._DATA_DIRECTIVES:
                continue
            exec_stmts.append(first_word)
        if not exec_stmts:
            return False
        return exec_stmts[-1] not in cls._UNCONDITIONAL_TERMINATORS

    def _strip_unused_asm_procedures(
        self,
        runtime_lines: List[str],
        root_asm_lines: Optional[List[str]] = None,
    ) -> List[str]:
        if not runtime_lines:
            return []

        if root_asm_lines is None:
            root_asm_lines = getattr(self.parent, 'asm_code', [])

        header_lines: List[str] = []
        idx = 0
        while idx < len(runtime_lines):
            stripped = runtime_lines[idx].strip()
            if stripped.startswith('; ===') or (header_lines and stripped == ''):
                header_lines.append(runtime_lines[idx])
                idx += 1
                if stripped == '':
                    break
            else:
                break

        blocks: List[Dict] = []
        current_block: Optional[Dict] = None
        pending_comments: List[str] = []

        for line in runtime_lines[idx:]:
            code_part = self._strip_asm_comment(line).strip()
            if not code_part:
                pending_comments.append(line)
                continue

            lbl, remainder = self._match_top_level_label(code_part)
            if lbl is not None:
                if current_block is not None and not current_block['has_body']:
                    current_block['lines'].extend(pending_comments)
                    pending_comments = []
                    current_block['lines'].append(line)
                    current_block['labels'].add(lbl)
                    if remainder:
                        current_block['has_body'] = True
                        current_block['body_statements'].append(remainder)
                        current_block['refs'].update(self._extract_identifiers(remainder))
                else:
                    if current_block is not None:
                        blocks.append(current_block)
                    current_block = {
                        'labels': {lbl},
                        'lines': pending_comments + [line],
                        'has_body': bool(remainder),
                        'body_statements': [remainder] if remainder else [],
                        'refs': self._extract_identifiers(remainder) if remainder else set(),
                    }
                    pending_comments = []
                continue

            if current_block is None:
                header_lines.extend(pending_comments)
                pending_comments = []
                header_lines.append(line)
                continue

            current_block['lines'].extend(pending_comments)
            pending_comments = []
            current_block['lines'].append(line)
            current_block['has_body'] = True

            stmt_rest = re.sub(r'^\.[a-zA-Z0-9_]+\s*:\s*', '', code_part).strip()
            if stmt_rest:
                current_block['body_statements'].append(stmt_rest)
                current_block['refs'].update(self._extract_identifiers(stmt_rest))

        if current_block is not None:
            blocks.append(current_block)

        if not blocks:
            return runtime_lines

        for blk in blocks:
            for lbl in list(blk['labels']):
                if lbl in self._CONTIGUOUS_DATA_DEPS:
                    blk['refs'].update(self._CONTIGUOUS_DATA_DEPS[lbl])
            blk['refs'] -= blk['labels']
            blk['falls_through'] = self._compute_falls_through(blk['body_statements'])

        reachable_symbols: Set[str] = set()
        for line in root_asm_lines:
            code_part = self._strip_asm_comment(line).strip()
            if code_part:
                reachable_symbols.update(self._extract_identifiers(code_part))

        for line in getattr(self.parent, 'tail_asm_lines', []) or []:
            code_part = self._strip_asm_comment(line).strip()
            if code_part:
                reachable_symbols.update(self._extract_identifiers(code_part))

        if getattr(self.parent, 'has_exceptions', False):
            reachable_symbols.add('raise_dispatch')

        reachable_blocks: Set[int] = set()
        changed = True
        while changed:
            changed = False
            for b_idx, blk in enumerate(blocks):
                if b_idx in reachable_blocks:
                    continue
                if blk['labels'] & reachable_symbols:
                    reachable_blocks.add(b_idx)
                    reachable_symbols.update(blk['refs'])
                    changed = True
                    ft_idx = b_idx
                    while blocks[ft_idx]['falls_through'] and (ft_idx + 1) < len(blocks):
                        nxt_idx = ft_idx + 1
                        if nxt_idx not in reachable_blocks:
                            reachable_blocks.add(nxt_idx)
                            reachable_symbols.update(blocks[nxt_idx]['refs'])
                            changed = True
                        ft_idx = nxt_idx

        if not reachable_blocks:
            return []

        result: List[str] = list(header_lines)
        for b_idx, blk in enumerate(blocks):
            if b_idx in reachable_blocks:
                result.extend(blk['lines'])
        return result
