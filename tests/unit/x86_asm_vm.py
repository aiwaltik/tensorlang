# tests/unit/x86_asm_vm.py
"""
Full 16-bit x86 Real-Mode Segmented Assembly VM (1 MB physical address space)
for end-to-end verification of TensorLang's generated NASM assembly, TLX1
executables, multi-segment far calls, and LamaOS kernel/user-space syscalls.
"""
import inspect
import re
from typing import Callable, Dict, List, Optional, Set, Tuple

_RE_LABEL = re.compile(r'^([a-zA-Z_\.][a-zA-Z0-9_\.]*)\s*:\s*(.*)$')
_RE_EQU = re.compile(r'^([a-zA-Z_\.][a-zA-Z0-9_\.]*)\s*:?\s+[eE][qQ][uU]\s+(.+)$')
_RE_ORG = re.compile(r'^\[?\s*[oO][rR][gG]\s+([^\]]+?)\s*\]?$')
_RE_BITS = re.compile(r'^\[?\s*[bB][iI][tT][sS]\s+\d+\s*\]?$')
_RE_SECTION = re.compile(r'^\[?\s*(?:section|segment)\s+([a-zA-Z0-9_\.]+).*\]?$', re.IGNORECASE)
_RE_DATA_START = re.compile(r'^(db|dw|dd|dq|times)\b', re.IGNORECASE)
_RE_BSS_START = re.compile(r'^(resb|resw|resd|resq|alignb)\b', re.IGNORECASE)
_RE_ALIGN = re.compile(r'^align\s+(.+)$', re.IGNORECASE)
_RE_INLINE_DATA = re.compile(
    r'^([a-zA-Z_\.][a-zA-Z0-9_\.]*)\s+((?:db|dw|dd|dq|times)\b.*)$',
    re.IGNORECASE,
)
_RE_INLINE_BSS = re.compile(
    r'^([a-zA-Z_\.][a-zA-Z0-9_\.]*)\s+((?:resb|resw|resd|resq)\b.*)$',
    re.IGNORECASE,
)
_RE_TIMES = re.compile(r'^times\s+(.+?)\s+(db|dw|dd|dq)\s+(.+)$', re.IGNORECASE)
_RE_DATA_DIR = re.compile(r'^(db|dw|dd|dq)\s+(.+)$', re.IGNORECASE)
_RE_RES_DIR = re.compile(r'^(resb|resw|resd|resq)\s+(.+)$', re.IGNORECASE)
_RE_ALIGNB_DIR = re.compile(r'^alignb\s+(.+)$', re.IGNORECASE)

_MNEMONIC_KEYWORDS = {
    'mov', 'add', 'adc', 'sub', 'sbb', 'cmp', 'jmp', 'call', 'ret', 'retn', 'retf',
    'iret', 'iretw', 'push', 'pop', 'pushf', 'popf', 'pusha', 'popa', 'inc', 'dec',
    'shl', 'sal', 'shr', 'sar', 'rol', 'ror', 'rcl', 'rcr', 'xor', 'or', 'and',
    'test', 'mul', 'imul', 'div', 'idiv', 'neg', 'not', 'lea', 'xchg', 'cbw', 'cwd',
    'clc', 'stc', 'cmc', 'cld', 'std', 'cli', 'sti', 'nop', 'int', 'in', 'out',
    'rdtsc', 'lodsb', 'lodsw', 'stosb', 'stosw', 'movsb', 'movsw', 'scasb', 'scasw',
    'cmpsb', 'cmpsw', 'rep', 'repe', 'repz', 'repne', 'repnz',
    'je', 'jz', 'jne', 'jnz', 'jl', 'jnge', 'jle', 'jng', 'jg', 'jnle', 'jge', 'jnl',
    'jb', 'jc', 'jnae', 'jbe', 'jna', 'ja', 'jnbe', 'jae', 'jnc', 'jnb',
    'js', 'jns', 'jo', 'jno', 'jcxz', 'loop', 'loope', 'loopz', 'loopne', 'loopnz',
}

_EXPR_TOKEN_RE = re.compile(
    r"""
    (?:'[^']*'|"[^"]*")          |  # character / string literal
    0[xX][0-9a-fA-F]+            |  # 0x hex
    0[bB][01]+                   |  # 0b binary
    [0-9][0-9a-fA-F]*[hH]\b      |  # NNNh hex
    [01]+[bB]\b                  |  # NNNb binary
    \d+                          |  # decimal
    \$\$                         |  # NASM section start
    \$                           |  # NASM current offset
    <<|>>|//                     |  # multi-char operators
    [+\-*/%&|^~()]               |  # single-char operators
    [a-zA-Z_\.][a-zA-Z0-9_\.]*      # identifier / register / label
    """,
    re.VERBOSE,
)


def _strip_comment(line: str) -> str:
    in_q = None
    out = []
    for ch in line:
        if ch in ("'", '"'):
            if in_q is None:
                in_q = ch
            elif in_q == ch:
                in_q = None
        elif ch == ';' and in_q is None:
            break
        out.append(ch)
    return "".join(out).strip()


def _align_up(val: int, align: int) -> int:
    if align <= 1:
        return val
    rem = val % align
    return val if rem == 0 else val + (align - rem)


class _SegmentImage:
    """Loaded code & symbol metadata for a 16-bit segment."""

    def __init__(self, seg: int, org: int = 0):
        self.seg = seg & 0xFFFF
        self.org = org & 0xFFFF
        # Each entry: (ins_str, scope_str, raw_line, offset, next_offset)
        self.instructions: List[Tuple[str, str, str, int, int]] = []
        self.offset_to_idx: Dict[int, int] = {}
        self.labels: Dict[str, int] = {}
        self.data_addrs: Dict[str, int] = {}
        self.equs: Dict[str, int] = {}
        self.symbols: Dict[str, int] = {}
        self.has_tlx_header: bool = False
        self.first_instr_is_header_jmp: bool = False


class X86AsmVM:
    MEM_SIZE = 0x100000  # 1 MB (1,048,576 bytes)
    BDA_START = 0x00400
    BDA_END = 0x005FF

    REG16 = {'ax', 'bx', 'cx', 'dx', 'si', 'di', 'bp', 'sp', 'cs', 'ds', 'es', 'ss'}
    SEG_REGS = {'cs', 'ds', 'es', 'ss'}
    REG8_LOW = {'al': 'ax', 'bl': 'bx', 'cl': 'cx', 'dl': 'dx'}
    REG8_HIGH = {'ah': 'ax', 'bh': 'bx', 'ch': 'cx', 'dh': 'dx'}

    def __init__(
        self,
        asm_text: str = "",
        *,
        cs: int = 0,
        ds: Optional[int] = None,
        es: Optional[int] = None,
        ss: Optional[int] = None,
        sp: int = 0xFFFE,
        org: Optional[int] = None,
        protect_bda: bool = False,
    ):
        self.mem = bytearray(self.MEM_SIZE)
        self.regs: Dict[str, int] = {r: 0 for r in self.REG16}
        self.regs['cs'] = cs & 0xFFFF
        self.regs['ds'] = (cs if ds is None else ds) & 0xFFFF
        self.regs['es'] = (cs if es is None else es) & 0xFFFF
        self.regs['ss'] = (cs if ss is None else ss) & 0xFFFF
        self.regs['sp'] = sp & 0xFFFF

        self.zf = False
        self.sf = False
        self.cf = False
        self.of = False
        self.df = False
        self.if_flag = True

        self.protect_bda: bool = protect_bda
        self._check_bda_active: bool = False

        # Primary/flat compatibility views + per-segment image map
        self.segments: Dict[int, _SegmentImage] = {}
        self.labels: Dict[str, int] = {}
        self.data_addrs: Dict[str, int] = {}
        self.equs: Dict[str, int] = {}
        self.symbols: Dict[str, int] = {}
        self.instructions: List[Tuple[str, str, str]] = []

        self.int_handlers: Dict[int, Callable] = {}
        self.stdout: List[str] = []
        self.virt_clock: int = 1700000000

        if asm_text and asm_text.strip():
            self.load_module(asm_text, seg=self.regs['cs'], org=org, set_primary=True)
        self._check_bda_active = True

    # ------------------------------------------------------------------
    # Physical & Segmented Memory Access
    # ------------------------------------------------------------------
    @staticmethod
    def phys_addr(seg: int, offset: int) -> int:
        return (((seg & 0xFFFF) << 4) + (offset & 0xFFFF)) & 0xFFFFF

    def _write_phys_byte(self, paddr: int, val: int) -> None:
        paddr &= 0xFFFFF
        if self._check_bda_active and self.protect_bda and (self.BDA_START <= paddr <= self.BDA_END):
            raise RuntimeError("BDA memory violation")
        self.mem[paddr] = val & 0xFF

    def _read_phys_byte(self, paddr: int) -> int:
        return self.mem[paddr & 0xFFFFF]

    def _write_seg_int(self, seg: int, offset: int, val: int, size: int) -> None:
        seg &= 0xFFFF
        val &= (1 << (8 * size)) - 1
        for k in range(size):
            paddr = (((seg << 4) + ((offset + k) & 0xFFFF)) & 0xFFFFF)
            self._write_phys_byte(paddr, (val >> (8 * k)) & 0xFF)

    def _read_seg_int(self, seg: int, offset: int, size: int) -> int:
        seg &= 0xFFFF
        val = 0
        for k in range(size):
            paddr = (((seg << 4) + ((offset + k) & 0xFFFF)) & 0xFFFFF)
            val |= self.mem[paddr] << (8 * k)
        return val

    # Legacy flat helper wrappers (use ds when flat or physical 0-based during load)
    def _write_mem_int(self, addr: int, val: int, size: int, seg: int = 0) -> None:
        self._write_seg_int(seg, addr, val, size)

    def _read_mem_int(self, addr: int, size: int, seg: int = 0) -> int:
        return self._read_seg_int(seg, addr, size)

    # Public segmented memory helpers for tests & mocks
    def read8(self, seg: int, offset: int) -> int:
        return self._read_seg_int(seg, offset, 1)

    def write8(self, seg: int, offset: int, val: int) -> None:
        self._write_seg_int(seg, offset, val, 1)

    def read16(self, seg: int, offset: int) -> int:
        return self._read_seg_int(seg, offset, 2)

    def write16(self, seg: int, offset: int, val: int) -> None:
        self._write_seg_int(seg, offset, val, 2)

    def read32(self, seg: int, offset: int) -> int:
        return self._read_seg_int(seg, offset, 4)

    def write32(self, seg: int, offset: int, val: int) -> None:
        self._write_seg_int(seg, offset, val, 4)

    def read_bytes(self, seg: int, offset: int, length: int) -> bytes:
        seg &= 0xFFFF
        return bytes(
            self.mem[(((seg << 4) + ((offset + k) & 0xFFFF)) & 0xFFFFF)]
            for k in range(max(0, length))
        )

    def write_bytes(self, seg: int, offset: int, data: bytes) -> None:
        seg &= 0xFFFF
        for k, b in enumerate(data):
            paddr = (((seg << 4) + ((offset + k) & 0xFFFF)) & 0xFFFFF)
            self._write_phys_byte(paddr, b)

    def read_cstr(self, seg: int, offset: int, max_len: int = 256, encoding: str = 'cp866') -> str:
        raw = bytearray()
        for k in range(max_len):
            b = self.read8(seg, (offset + k) & 0xFFFF)
            if b == 0:
                break
            raw.append(b)
        return raw.decode(encoding, errors='replace')

    def write_cstr(self, seg: int, offset: int, text: str, max_len: int = 256, encoding: str = 'cp866') -> int:
        encoded = text.encode(encoding, errors='replace')
        limit = max(0, max_len - 1) if max_len > 0 else 0
        chunk = encoded[:limit]
        self.write_bytes(seg, offset, chunk)
        if max_len > 0:
            self.write8(seg, (offset + len(chunk)) & 0xFFFF, 0)
        return len(chunk)

    def register_int_handler(self, vec: int, fn: Callable) -> None:
        self.int_handlers[vec & 0xFF] = fn

    # ------------------------------------------------------------------
    # TLX1 Binary Header Inspection & BSS Zeroing Helper
    # ------------------------------------------------------------------
    def parse_tlx_header(self, seg: int, org: int = 0) -> Optional[Dict[str, int]]:
        """Inspect segment memory at `seg:org` for a TLX1 header."""
        head = self.read_bytes(seg, org, 16)
        idx = head.find(b'TLX1')
        if idx == -1 or idx > 4:
            return None
        bss_start = self.read16(seg, org + idx + 4)
        second_word = self.read16(seg, org + idx + 6)
        return {
            'magic_offset': org + idx,
            'jmp_opcode': head[0],
            'jmp_disp': head[1],
            'entry_offset': (org + 2 + (head[1] - 256 if head[1] >= 128 else head[1])) & 0xFFFF
            if head[0] == 0xEB else org,
            'bss_start': bss_start,
            'bss_word2': second_word,
        }

    # ------------------------------------------------------------------
    # Literal & Expression Evaluation
    # ------------------------------------------------------------------
    def _parse_int(self, tok: str) -> int:
        tok = tok.strip()
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            inner = tok[1:-1]
            if not inner:
                return 0
            raw = inner.encode('cp866', errors='replace')
            val = 0
            for idx, b in enumerate(raw[:4]):
                val |= b << (8 * idx)
            return val
        neg = False
        if tok.startswith('-'):
            neg = True
            tok = tok[1:].strip()
        elif tok.startswith('+'):
            tok = tok[1:].strip()
        if tok.startswith(('0x', '0X')):
            v = int(tok, 16)
        elif tok.startswith(('0b', '0B')):
            v = int(tok, 2)
        elif tok.endswith(('h', 'H')) and len(tok) > 1:
            v = int(tok[:-1], 16)
        elif tok.endswith(('b', 'B')) and len(tok) > 1 and all(c in '01' for c in tok[:-1]):
            v = int(tok[:-1], 2)
        else:
            v = int(tok, 10)
        return -v if neg else v

    def _resolve_symbol(
        self,
        ident: str,
        cur_scope: str,
        seg: int,
        extra_symbols: Optional[Dict[str, int]] = None,
        allow_regs: bool = True,
        used_regs: Optional[Set[str]] = None,
    ) -> int:
        low = ident.lower()
        if allow_regs:
            if low in self.REG16:
                if used_regs is not None:
                    used_regs.add(low)
                return self.regs[low]
            if low in self.REG8_LOW:
                if used_regs is not None:
                    used_regs.add(low)
                return self.regs[self.REG8_LOW[low]] & 0xFF
            if low in self.REG8_HIGH:
                if used_regs is not None:
                    used_regs.add(low)
                return (self.regs[self.REG8_HIGH[low]] >> 8) & 0xFF

        scoped = f"{cur_scope}{ident}" if ident.startswith('.') else ident

        if extra_symbols is not None:
            if scoped in extra_symbols:
                return extra_symbols[scoped]
            if ident in extra_symbols:
                return extra_symbols[ident]

        img = self.segments.get(seg & 0xFFFF)
        if img is not None:
            if scoped in img.symbols:
                return img.symbols[scoped]
            if ident in img.symbols:
                return img.symbols[ident]

        if scoped in self.symbols:
            return self.symbols[scoped]
        if ident in self.symbols:
            return self.symbols[ident]

        for other_img in self.segments.values():
            if scoped in other_img.symbols:
                return other_img.symbols[scoped]
            if ident in other_img.symbols:
                return other_img.symbols[ident]

        raise KeyError(f"Undefined symbol: {ident} (scope={cur_scope!r}, seg=0x{seg:04X})")

    def _eval_full_expr(
        self,
        expr: str,
        cur_scope: str = "",
        seg: int = 0,
        *,
        allow_regs: bool = True,
        extra_symbols: Optional[Dict[str, int]] = None,
        dollar_pos: Optional[int] = None,
        sec_start_pos: Optional[int] = None,
    ) -> Tuple[int, Set[str]]:
        expr = expr.strip()
        used_regs: Set[str] = set()
        if not expr:
            return 0, used_regs

        # Fast path for single quoted char
        if len(expr) >= 2 and expr[0] == expr[-1] and expr[0] in ("'", '"'):
            # Ensure quote isn't closed and reopened in the middle (e.g. `'a' + 1`)
            q = expr[0]
            if expr.find(q, 1) == len(expr) - 1:
                return self._parse_int(expr), used_regs

        tokens = _EXPR_TOKEN_RE.findall(expr)
        if not tokens:
            return self._parse_int(expr), used_regs

        pos = 0
        n = len(tokens)

        def peek() -> Optional[str]:
            return tokens[pos] if pos < n else None

        def consume() -> str:
            nonlocal pos
            t = tokens[pos]
            pos += 1
            return t

        def parse_bitor() -> int:
            val = parse_bitxor()
            while peek() == '|':
                consume()
                val = val | parse_bitxor()
            return val

        def parse_bitxor() -> int:
            val = parse_bitand()
            while peek() == '^':
                consume()
                val = val ^ parse_bitand()
            return val

        def parse_bitand() -> int:
            val = parse_shift()
            while peek() == '&':
                consume()
                val = val & parse_shift()
            return val

        def parse_shift() -> int:
            val = parse_add()
            while peek() in ('<<', '>>'):
                op = consume()
                rhs = parse_add()
                if op == '<<':
                    val = val << max(0, rhs)
                else:
                    val = val >> max(0, rhs)
            return val

        def parse_add() -> int:
            val = parse_mul()
            while peek() in ('+', '-'):
                op = consume()
                rhs = parse_mul()
                val = (val + rhs) if op == '+' else (val - rhs)
            return val

        def parse_mul() -> int:
            val = parse_unary()
            while peek() in ('*', '/', '//', '%'):
                op = consume()
                rhs = parse_unary()
                if op == '*':
                    val = val * rhs
                elif op in ('/', '//'):
                    val = int(val // rhs) if rhs != 0 else 0
                else:
                    val = int(val % rhs) if rhs != 0 else 0
            return val

        def parse_unary() -> int:
            tok = peek()
            if tok == '+':
                consume()
                return parse_unary()
            if tok == '-':
                consume()
                return -parse_unary()
            if tok == '~':
                consume()
                return ~parse_unary()
            if tok == '(':
                consume()
                val = parse_bitor()
                if peek() == ')':
                    consume()
                return val
            t = consume()
            if t == '$$':
                if sec_start_pos is None:
                    raise KeyError("$$ not available in this context")
                return sec_start_pos
            if t == '$':
                if dollar_pos is None:
                    raise KeyError("$ not available in this context")
                return dollar_pos
            if t[0] in ("'", '"') or t[0].isdigit():
                return self._parse_int(t)
            return self._resolve_symbol(
                t,
                cur_scope,
                seg,
                extra_symbols=extra_symbols,
                allow_regs=allow_regs,
                used_regs=used_regs,
            )

        result = parse_bitor()
        return result, used_regs

    def _eval_expr(self, expr: str, cur_scope: str, seg: Optional[int] = None) -> int:
        expr = expr.strip()
        low = expr.lower()
        for pfx in ('cs:', 'ds:', 'es:', 'ss:'):
            if low.startswith(pfx):
                expr = expr[3:].strip()
                break
        use_seg = self.regs['cs'] if seg is None else seg
        val, _ = self._eval_full_expr(expr, cur_scope, use_seg, allow_regs=True)
        return val & 0xFFFF

    # ------------------------------------------------------------------
    # Two-Pass Section-Aware Assembler Loader
    # ------------------------------------------------------------------
    @staticmethod
    def _is_any_data_stmt(s: str) -> bool:
        if _RE_DATA_START.match(s):
            return True
        m_lbl = _RE_LABEL.match(s)
        if m_lbl and _RE_DATA_START.match(m_lbl.group(2).strip()):
            return True
        m_in = _RE_INLINE_DATA.match(s)
        if m_in and m_in.group(1).lower() not in _MNEMONIC_KEYWORDS:
            return True
        return False

    @staticmethod
    def _is_any_bss_stmt(s: str) -> bool:
        if _RE_BSS_START.match(s):
            return True
        m_lbl = _RE_LABEL.match(s)
        if m_lbl and _RE_BSS_START.match(m_lbl.group(2).strip()):
            return True
        m_in = _RE_INLINE_BSS.match(s)
        if m_in and m_in.group(1).lower() not in _MNEMONIC_KEYWORDS:
            return True
        return False

    def _load(self, asm_text: str) -> None:
        prev_bda = self._check_bda_active
        self._check_bda_active = False
        try:
            self.load_module(asm_text, seg=self.regs['cs'], org=None, set_primary=True)
        finally:
            self._check_bda_active = prev_bda

    def load_module(
        self,
        asm_text: str,
        seg: int = 0,
        org: Optional[int] = None,
        *,
        set_primary: bool = False,
    ) -> Dict[str, int]:
        """Assemble `asm_text` into segment `seg` using 2-pass resolution."""
        prev_bda = self._check_bda_active
        self._check_bda_active = False
        try:
            return self._load_module_impl(asm_text, seg, org, set_primary=set_primary)
        finally:
            self._check_bda_active = prev_bda

    def _load_module_impl(
        self,
        asm_text: str,
        seg: int,
        org: Optional[int],
        *,
        set_primary: bool,
    ) -> Dict[str, int]:
        seg &= 0xFFFF
        raw_lines = asm_text.splitlines()
        cleaned_lines = [_strip_comment(ln) for ln in raw_lines]

        org_val = 0 if org is None else (org & 0xFFFF)
        cur_sec = '.text'
        cur_scope = ""

        text_rel = 0
        data_rel = 0
        bss_rel = 0
        max_bss_align = 2

        # Track TLX1 / header region at top of .text (between initial `jmp [short] <lbl>` and `<lbl>:`)
        header_jmp_target: Optional[str] = None
        in_header_region = False

        # Symbol tables storing (section, rel_offset)
        sym_locs: Dict[str, Tuple[str, int]] = {}
        sym_kinds: Dict[str, str] = {}  # 'code' | 'data' | 'bss'
        # equ defs: (name, expr_str, scope, sec, rel_offset_at_def)
        equ_defs: List[Tuple[str, str, str, str, int]] = []
        early_consts: Dict[str, int] = {}

        # Deferred memory emissions: (sec, rel_off, kind_tag, payload, scope)
        data_emissions: List[Tuple[str, int, str, str, str]] = []
        # Collected code records: (ins_str, scope_str, raw_line, text_rel_off, next_text_rel_off)
        raw_instructions: List[Tuple[str, str, str, int, int]] = []

        def try_early_eval(expr_s: str, scope_s: str, sec_s: str, cur_rel: int) -> int:
            val, _ = self._eval_full_expr(
                expr_s,
                scope_s,
                seg,
                allow_regs=False,
                extra_symbols=early_consts,
                dollar_pos=cur_rel,
                sec_start_pos=0,
            )
            return val

        def next_substantive_line(start_idx: int) -> Tuple[Optional[str], str]:
            """Look ahead past blank lines and standalone labels to inspect what follows."""
            look_sec = cur_sec
            j = start_idx
            while j < len(cleaned_lines):
                cand = cleaned_lines[j]
                j += 1
                if not cand or _RE_BITS.match(cand) or _RE_ORG.match(cand):
                    continue
                m_sec = _RE_SECTION.match(cand)
                if m_sec:
                    return cand, m_sec.group(1).lower()
                m_l = _RE_LABEL.match(cand)
                if m_l and not m_l.group(2).strip():
                    continue
                return cand, look_sec
            return None, look_sec

        def measure_data_stmt(d_str: str, cur_rel: int, scope_s: str, sec_s: str) -> int:
            d_str = d_str.strip()
            m_t = _RE_TIMES.match(d_str)
            if m_t:
                cnt = try_early_eval(m_t.group(1), scope_s, sec_s, cur_rel)
                kind = m_t.group(2).lower()
                step = {'db': 1, 'dw': 2, 'dd': 4, 'dq': 8}[kind]
                return max(0, cnt) * step
            m_d = _RE_DATA_DIR.match(d_str)
            if m_d:
                kind = m_d.group(1).lower()
                step = {'db': 1, 'dw': 2, 'dd': 4, 'dq': 8}[kind]
                items = self._split_args(m_d.group(2))
                total_sz = 0
                for it in items:
                    it = it.strip()
                    if kind == 'db' and len(it) >= 2 and it[0] == it[-1] and it[0] in ("'", '"'):
                        # Ensure it is a pure string literal, not `'a' + 1`
                        if it.find(it[0], 1) == len(it) - 1:
                            total_sz += len(it[1:-1].encode('cp866', errors='replace'))
                            continue
                    total_sz += step
                return total_sz
            return 0

        def handle_bss_stmt(b_str: str, scope_s: str) -> None:
            nonlocal bss_rel, max_bss_align
            b_str = b_str.strip()
            m_al = _RE_ALIGNB_DIR.match(b_str)
            if m_al:
                al = max(1, try_early_eval(m_al.group(1), scope_s, '.bss', bss_rel))
                if al > max_bss_align:
                    max_bss_align = al
                bss_rel = _align_up(bss_rel, al)
                return
            m_r = _RE_RES_DIR.match(b_str)
            if m_r:
                kind = m_r.group(1).lower()
                cnt = max(0, try_early_eval(m_r.group(2), scope_s, '.bss', bss_rel))
                step = {'resb': 1, 'resw': 2, 'resd': 4, 'resq': 8}[kind]
                bss_rel += cnt * step

        first_code_or_data_seen = False

        for idx, s in enumerate(cleaned_lines):
            raw = raw_lines[idx]
            if not s:
                continue

            if _RE_BITS.match(s):
                continue

            m_org = _RE_ORG.match(s)
            if m_org:
                if org is None:
                    org_val = try_early_eval(m_org.group(1), cur_scope, cur_sec, 0) & 0xFFFF
                continue

            m_sec = _RE_SECTION.match(s)
            if m_sec:
                sec_name = m_sec.group(1).lower()
                if sec_name in ('.bss', 'bss', '_bss'):
                    cur_sec = '.bss'
                elif sec_name in ('.data', 'data', '_data', '.rodata', 'rodata'):
                    cur_sec = '.data'
                else:
                    cur_sec = '.text'
                in_header_region = False
                continue

            # Check `NAME equ EXPR` (before label check so `foo: equ 1` also matches)
            m_equ = _RE_EQU.match(s)
            if m_equ and m_equ.group(1).lower() not in _MNEMONIC_KEYWORDS:
                eq_raw_name, eq_expr = m_equ.group(1), m_equ.group(2).strip()
                eq_name = f"{cur_scope}{eq_raw_name}" if eq_raw_name.startswith('.') else eq_raw_name
                sec_cur_rel = {'text': text_rel, '.text': text_rel, '.data': data_rel, '.bss': bss_rel}[cur_sec]
                equ_defs.append((eq_name, eq_expr, cur_scope, cur_sec, sec_cur_rel))
                try:
                    early_consts[eq_name] = try_early_eval(eq_expr, cur_scope, cur_sec, sec_cur_rel)
                except Exception:
                    pass
                continue

            # Check `align N`
            m_align = _RE_ALIGN.match(s)
            if m_align:
                al = max(1, try_early_eval(m_align.group(1), cur_scope, cur_sec, 0))
                if cur_sec == '.bss':
                    max_bss_align = max(max_bss_align, al)
                    bss_rel = _align_up(bss_rel, al)
                elif cur_sec == '.data':
                    pad = _align_up(data_rel, al) - data_rel
                    if pad > 0:
                        data_emissions.append(('.data', data_rel, 'zero', str(pad), cur_scope))
                        data_rel += pad
                else:
                    text_rel = _align_up(text_rel, al)
                continue

            # Check `label: [rest]`
            m_lbl = _RE_LABEL.match(s)
            if m_lbl:
                lbl_name, rest = m_lbl.group(1), m_lbl.group(2).strip()
                if lbl_name.startswith('.'):
                    full_lbl = f"{cur_scope}{lbl_name}"
                else:
                    cur_scope = lbl_name
                    full_lbl = lbl_name

                if in_header_region and full_lbl == header_jmp_target:
                    in_header_region = False

                if rest:
                    # Inline directive or instruction after `label:`
                    if _RE_BSS_START.match(rest):
                        sym_locs[full_lbl] = ('.bss', bss_rel)
                        sym_kinds[full_lbl] = 'bss'
                        handle_bss_stmt(rest, cur_scope)
                        continue
                    if _RE_DATA_START.match(rest):
                        if in_header_region and cur_sec == '.text':
                            sym_locs[full_lbl] = ('.text', text_rel)
                            sym_kinds[full_lbl] = 'data'
                            sz = measure_data_stmt(rest, text_rel, cur_scope, '.text')
                            data_emissions.append(('.text', text_rel, 'data', rest, cur_scope))
                            text_rel += sz
                        else:
                            sym_locs[full_lbl] = ('.data', data_rel)
                            sym_kinds[full_lbl] = 'data'
                            sz = measure_data_stmt(rest, data_rel, cur_scope, '.data')
                            data_emissions.append(('.data', data_rel, 'data', rest, cur_scope))
                            data_rel += sz
                        continue
                    # Otherwise rest is an instruction
                    sym_locs[full_lbl] = ('.text', text_rel)
                    sym_kinds[full_lbl] = 'code'
                    s = rest
                else:
                    # Standalone `label:` — inspect context & lookahead
                    nxt_stmt, _ = next_substantive_line(idx + 1)
                    if full_lbl in ('_bss_start', '_bss_end') or (
                        cur_sec == '.bss'
                        and (nxt_stmt is None or not (
                            not self._is_any_bss_stmt(nxt_stmt)
                            and not self._is_any_data_stmt(nxt_stmt)
                            and not _RE_SECTION.match(nxt_stmt)
                            and not _RE_EQU.match(nxt_stmt)
                            and not _RE_ALIGN.match(nxt_stmt)
                        ))
                    ):
                        sym_locs[full_lbl] = ('.bss', bss_rel)
                        sym_kinds[full_lbl] = 'bss'
                        continue
                    if nxt_stmt is not None and self._is_any_bss_stmt(nxt_stmt):
                        sym_locs[full_lbl] = ('.bss', bss_rel)
                        sym_kinds[full_lbl] = 'bss'
                        continue
                    if nxt_stmt is not None and self._is_any_data_stmt(nxt_stmt):
                        if in_header_region and cur_sec == '.text':
                            sym_locs[full_lbl] = ('.text', text_rel)
                            sym_kinds[full_lbl] = 'data'
                        else:
                            sym_locs[full_lbl] = ('.data', data_rel)
                            sym_kinds[full_lbl] = 'data'
                        continue
                    if cur_sec == '.data' and (
                        nxt_stmt is None
                        or _RE_SECTION.match(nxt_stmt)
                        or _RE_EQU.match(nxt_stmt)
                    ):
                        sym_locs[full_lbl] = ('.data', data_rel)
                        sym_kinds[full_lbl] = 'data'
                        continue
                    sym_locs[full_lbl] = ('.text', text_rel)
                    sym_kinds[full_lbl] = 'code'
                    continue

            # Inline BSS without colon: `buf resb 64`
            m_ibss = _RE_INLINE_BSS.match(s)
            if m_ibss and m_ibss.group(1).lower() not in _MNEMONIC_KEYWORDS:
                lbl_name, b_rest = m_ibss.group(1), m_ibss.group(2)
                full_lbl = f"{cur_scope}{lbl_name}" if lbl_name.startswith('.') else lbl_name
                sym_locs[full_lbl] = ('.bss', bss_rel)
                sym_kinds[full_lbl] = 'bss'
                handle_bss_stmt(b_rest, cur_scope)
                continue

            # Unlabelled BSS directive: `resb 16`, `alignb 4`
            if _RE_BSS_START.match(s):
                handle_bss_stmt(s, cur_scope)
                continue

            # Inline data without colon: `var_0 dw 0`, `buf times 16 db 0`
            m_idata = _RE_INLINE_DATA.match(s)
            if m_idata and m_idata.group(1).lower() not in _MNEMONIC_KEYWORDS:
                lbl_name, d_rest = m_idata.group(1), m_idata.group(2)
                full_lbl = f"{cur_scope}{lbl_name}" if lbl_name.startswith('.') else lbl_name
                if in_header_region and cur_sec == '.text':
                    sym_locs[full_lbl] = ('.text', text_rel)
                    sym_kinds[full_lbl] = 'data'
                    sz = measure_data_stmt(d_rest, text_rel, cur_scope, '.text')
                    data_emissions.append(('.text', text_rel, 'data', d_rest, cur_scope))
                    text_rel += sz
                else:
                    sym_locs[full_lbl] = ('.data', data_rel)
                    sym_kinds[full_lbl] = 'data'
                    sz = measure_data_stmt(d_rest, data_rel, cur_scope, '.data')
                    data_emissions.append(('.data', data_rel, 'data', d_rest, cur_scope))
                    data_rel += sz
                continue

            # Unlabelled data directive: `db 'TLX1'`, `dw _bss_start`, `dw 0`
            if _RE_DATA_START.match(s):
                if (in_header_region or not first_code_or_data_seen) and cur_sec == '.text':
                    sz = measure_data_stmt(s, text_rel, cur_scope, '.text')
                    data_emissions.append(('.text', text_rel, 'data', s, cur_scope))
                    text_rel += sz
                else:
                    sz = measure_data_stmt(s, data_rel, cur_scope, '.data')
                    data_emissions.append(('.data', data_rel, 'data', s, cur_scope))
                    data_rel += sz
                first_code_or_data_seen = True
                continue

            # Executable CPU instruction!
            parts = s.split(None, 1)
            mnem_low = parts[0].lower()
            rest_str = parts[1].strip() if len(parts) > 1 else ""

            if not first_code_or_data_seen and mnem_low == 'jmp':
                jmp_tgt = rest_str
                if jmp_tgt.lower().startswith('short '):
                    jmp_tgt = jmp_tgt[6:].strip()
                elif jmp_tgt.lower().startswith('near '):
                    jmp_tgt = jmp_tgt[5:].strip()
                if re.match(r'^[a-zA-Z_\.][a-zA-Z0-9_\.]*$', jmp_tgt):
                    header_jmp_target = jmp_tgt
                    in_header_region = True
                    data_emissions.append(('.text', text_rel, 'jmp_short', jmp_tgt, cur_scope))

            if in_header_region and mnem_low == 'nop':
                ins_len = 1
                data_emissions.append(('.text', text_rel, 'nop', '', cur_scope))
            else:
                ins_len = 2

            first_code_or_data_seen = True
            nxt_rel = text_rel + ins_len
            raw_instructions.append((s, cur_scope, raw, text_rel, nxt_rel))
            text_rel = nxt_rel

        # ------------------------------------------------------------------
        # Finalize Section Base Offsets within `seg`
        # ------------------------------------------------------------------
        text_base = org_val & 0xFFFF
        text_end = text_base + text_rel
        if seg == 0 and org_val < 0x0600:
            # Keep flat-mode .data and .bss safely above IVT (0x0000..0x03FF) and BDA (0x0400..0x05FF)
            data_base = max(_align_up(text_end, 2), 0x1000)
        else:
            data_base = _align_up(text_end, 2)
        bss_base = _align_up(data_base + data_rel, max_bss_align)

        sec_bases = {
            '.text': text_base,
            'text': text_base,
            '.data': data_base,
            '.bss': bss_base,
        }

        img = _SegmentImage(seg=seg, org=org_val)
        img.first_instr_is_header_jmp = header_jmp_target is not None

        for name, (sec_name, rel_off) in sym_locs.items():
            addr = (sec_bases[sec_name] + rel_off) & 0xFFFF
            kind = sym_kinds[name]
            if kind == 'code':
                img.labels[name] = addr
            else:
                img.data_addrs[name] = addr
            img.symbols[name] = addr

        # Build finalized instruction table & offset map
        for i_idx, (ins_s, sc_s, raw_s, r_off, nr_off) in enumerate(raw_instructions):
            abs_off = (text_base + r_off) & 0xFFFF
            abs_nxt = (text_base + nr_off) & 0xFFFF
            img.instructions.append((ins_s, sc_s, raw_s, abs_off, abs_nxt))
            if abs_off not in img.offset_to_idx:
                img.offset_to_idx[abs_off] = i_idx
        end_code_off = (text_base + text_rel) & 0xFFFF
        img.offset_to_idx.setdefault(end_code_off, len(img.instructions))

        # Register segment image before resolving `equ` and data expressions
        self.segments[seg] = img

        # Resolve `equ` constants iteratively (supports forward/chained equs)
        pending_equs = list(equ_defs)
        for _ in range(len(pending_equs) + 2):
            if not pending_equs:
                break
            still_pending = []
            progressed = False
            for eq_name, eq_expr, eq_scope, eq_sec, eq_rel in pending_equs:
                s_base = sec_bases[eq_sec]
                try:
                    val, _ = self._eval_full_expr(
                        eq_expr,
                        eq_scope,
                        seg,
                        allow_regs=False,
                        extra_symbols=img.symbols,
                        dollar_pos=(s_base + eq_rel) & 0xFFFF,
                        sec_start_pos=s_base & 0xFFFF,
                    )
                    # Preserve full signed/unsigned integer in equs, masked when used in 16-bit ops
                    img.equs[eq_name] = val
                    img.symbols[eq_name] = val
                    progressed = True
                except KeyError:
                    still_pending.append((eq_name, eq_expr, eq_scope, eq_sec, eq_rel))
            pending_equs = still_pending
            if not progressed:
                break
        if pending_equs:
            eq_name, eq_expr, eq_scope, eq_sec, eq_rel = pending_equs[0]
            s_base = sec_bases[eq_sec]
            val, _ = self._eval_full_expr(
                eq_expr,
                eq_scope,
                seg,
                allow_regs=False,
                extra_symbols=img.symbols,
                dollar_pos=(s_base + eq_rel) & 0xFFFF,
                sec_start_pos=s_base & 0xFFFF,
            )
            img.equs[eq_name] = val
            img.symbols[eq_name] = val

        # Pass 2: Emit header opcodes & initialized data into 1 MB physical memory
        for sec_name, rel_off, kind_tag, payload, sc_s in data_emissions:
            s_base = sec_bases[sec_name]
            abs_ptr = (s_base + rel_off) & 0xFFFF
            if kind_tag == 'nop':
                self.write8(seg, abs_ptr, 0x90)
            elif kind_tag == 'jmp_short':
                tgt_addr = self._resolve_symbol(payload, sc_s, seg, extra_symbols=img.symbols, allow_regs=False)
                disp8 = (tgt_addr - (abs_ptr + 2)) & 0xFF
                self.write8(seg, abs_ptr, 0xEB)
                self.write8(seg, (abs_ptr + 1) & 0xFFFF, disp8)
            elif kind_tag == 'zero':
                cnt = int(payload)
                for k in range(cnt):
                    self.write8(seg, (abs_ptr + k) & 0xFFFF, 0)
            elif kind_tag == 'data':
                self._emit_data_line(seg, abs_ptr, s_base, payload, sc_s, img.symbols)

        if self.parse_tlx_header(seg, org_val) is not None:
            img.has_tlx_header = True

        if set_primary or not self.labels and not self.data_addrs and not self.instructions:
            self.labels = dict(img.labels)
            self.data_addrs = dict(img.data_addrs)
            self.equs = dict(img.equs)
            self.symbols = dict(img.symbols)
            self.instructions = [(ins, sc, raw) for (ins, sc, raw, _, _) in img.instructions]

        return dict(img.symbols)

    def _emit_data_line(
        self,
        seg: int,
        ptr: int,
        sec_base: int,
        d_str: str,
        cur_scope: str,
        sym_map: Dict[str, int],
    ) -> int:
        d_str = d_str.strip()
        m_times = _RE_TIMES.match(d_str)
        if m_times:
            cnt, _ = self._eval_full_expr(
                m_times.group(1),
                cur_scope,
                seg,
                allow_regs=False,
                extra_symbols=sym_map,
                dollar_pos=ptr,
                sec_start_pos=sec_base,
            )
            kind = m_times.group(2).lower()
            val, _ = self._eval_full_expr(
                m_times.group(3),
                cur_scope,
                seg,
                allow_regs=False,
                extra_symbols=sym_map,
                dollar_pos=ptr,
                sec_start_pos=sec_base,
            )
            step = {'db': 1, 'dw': 2, 'dd': 4, 'dq': 8}[kind]
            for _ in range(max(0, cnt)):
                self._write_seg_int(seg, ptr, val, step)
                ptr = (ptr + step) & 0xFFFF
            return ptr

        m_dir = _RE_DATA_DIR.match(d_str)
        if m_dir:
            kind = m_dir.group(1).lower()
            items_str = m_dir.group(2)
            step = {'db': 1, 'dw': 2, 'dd': 4, 'dq': 8}[kind]
            items = self._split_args(items_str)
            for it in items:
                it = it.strip()
                if (
                    kind == 'db'
                    and len(it) >= 2
                    and it[0] == it[-1]
                    and it[0] in ("'", '"')
                    and it.find(it[0], 1) == len(it) - 1
                ):
                    for b in it[1:-1].encode('cp866', errors='replace'):
                        self.write8(seg, ptr, b)
                        ptr = (ptr + 1) & 0xFFFF
                else:
                    val, _ = self._eval_full_expr(
                        it,
                        cur_scope,
                        seg,
                        allow_regs=False,
                        extra_symbols=sym_map,
                        dollar_pos=ptr,
                        sec_start_pos=sec_base,
                    )
                    self._write_seg_int(seg, ptr, val, step)
                    ptr = (ptr + step) & 0xFFFF
        return ptr

    # ------------------------------------------------------------------
    # Operand Parsing & Segmented Effective Address Resolution
    # ------------------------------------------------------------------
    def _split_args(self, s: str) -> List[str]:
        res, cur, in_q, brk = [], [], None, 0
        for ch in s:
            if ch in ("'", '"'):
                if in_q is None:
                    in_q = ch
                elif in_q == ch:
                    in_q = None
            elif in_q is None:
                if ch == '[':
                    brk += 1
                elif ch == ']':
                    brk -= 1
                elif ch == ',' and brk == 0:
                    res.append("".join(cur).strip())
                    cur = []
                    continue
            cur.append(ch)
        if cur:
            res.append("".join(cur).strip())
        return res

    @staticmethod
    def _strip_size_prefix(op: str) -> Tuple[Optional[int], str]:
        op = op.strip()
        low = op.lower()
        if low.startswith('byte '):
            rest = op[5:].strip()
            if rest.lower().startswith('ptr '):
                rest = rest[4:].strip()
            return 1, rest
        if low.startswith('word '):
            rest = op[5:].strip()
            if rest.lower().startswith('ptr '):
                rest = rest[4:].strip()
            return 2, rest
        if low.startswith('dword '):
            rest = op[6:].strip()
            if rest.lower().startswith('ptr '):
                rest = rest[4:].strip()
            return 4, rest
        return None, op

    def _operand_size(self, op: str) -> int:
        explicit_sz, clean = self._strip_size_prefix(op)
        if explicit_sz is not None:
            return explicit_sz
        low = clean.lower()
        if low in self.REG8_LOW or low in self.REG8_HIGH:
            return 1
        if low in self.REG16:
            return 2
        return 0

    def _resolve_mem_addr(self, mem_op: str, cur_scope: str, code_seg: int) -> Tuple[int, int]:
        """Resolve `[seg:expr]` or `seg:[expr]` or `[expr]` -> `(seg_val, offset_16)`."""
        s = mem_op.strip()
        explicit_seg: Optional[str] = None

        # Check outer segment override: `es:[di]`
        if len(s) > 4 and s[2] == ':' and s[:2].lower() in self.SEG_REGS:
            explicit_seg = s[:2].lower()
            s = s[3:].strip()

        if not (s.startswith('[') and s.endswith(']')):
            raise RuntimeError(f"Invalid memory operand: {mem_op}")

        inner = s[1:-1].strip()
        if len(inner) > 3 and inner[2] == ':' and inner[:2].lower() in self.SEG_REGS:
            explicit_seg = inner[:2].lower()
            inner = inner[3:].strip()

        val, used_regs = self._eval_full_expr(inner, cur_scope, code_seg, allow_regs=True)
        offset = val & 0xFFFF

        if explicit_seg is not None:
            seg_val = self.regs[explicit_seg]
        elif 'bp' in used_regs or 'sp' in used_regs:
            seg_val = self.regs['ss']
        else:
            seg_val = self.regs['ds']

        return seg_val & 0xFFFF, offset

    def _is_mem_operand(self, op: str) -> bool:
        _, s = self._strip_size_prefix(op)
        if len(s) > 4 and s[2] == ':' and s[:2].lower() in self.SEG_REGS:
            s = s[3:].strip()
        return s.startswith('[') and s.endswith(']')

    def _read_op(self, op: str, cur_scope: str, default_size: int = 2) -> Tuple[int, int]:
        explicit_sz, clean = self._strip_size_prefix(op)
        size = explicit_sz if explicit_sz is not None else default_size
        low = clean.lower()
        cs = self.regs['cs']

        if low in self.REG16:
            return self.regs[low], 2
        if low in self.REG8_LOW:
            return self.regs[self.REG8_LOW[low]] & 0xFF, 1
        if low in self.REG8_HIGH:
            return (self.regs[self.REG8_HIGH[low]] >> 8) & 0xFF, 1
        if self._is_mem_operand(clean):
            seg_val, offset = self._resolve_mem_addr(clean, cur_scope, cs)
            return self._read_seg_int(seg_val, offset, size), size

        val, _ = self._eval_full_expr(clean, cur_scope, cs, allow_regs=True)
        mask = (1 << (8 * size)) - 1
        return val & mask, size

    def _write_op(self, op: str, val: int, cur_scope: str, default_size: int = 2) -> None:
        explicit_sz, clean = self._strip_size_prefix(op)
        size = explicit_sz if explicit_sz is not None else default_size
        low = clean.lower()
        cs = self.regs['cs']

        if low in self.REG16:
            self.regs[low] = val & 0xFFFF
            return
        if low in self.REG8_LOW:
            r16 = self.REG8_LOW[low]
            self.regs[r16] = (self.regs[r16] & 0xFF00) | (val & 0xFF)
            return
        if low in self.REG8_HIGH:
            r16 = self.REG8_HIGH[low]
            self.regs[r16] = (self.regs[r16] & 0x00FF) | ((val & 0xFF) << 8)
            return
        if self._is_mem_operand(clean):
            seg_val, offset = self._resolve_mem_addr(clean, cur_scope, cs)
            self._write_seg_int(seg_val, offset, val, size)
            return
        raise RuntimeError(f"Cannot write to operand: {op}")

    # ------------------------------------------------------------------
    # Flags & Stack Helpers
    # ------------------------------------------------------------------
    def _pack_flags(self) -> int:
        return (
            0x0002
            | (0x0001 if self.cf else 0)
            | (0x0040 if self.zf else 0)
            | (0x0080 if self.sf else 0)
            | (0x0200 if self.if_flag else 0)
            | (0x0400 if self.df else 0)
            | (0x0800 if self.of else 0)
        )

    def _unpack_flags(self, fl: int) -> None:
        self.cf = bool(fl & 0x0001)
        self.zf = bool(fl & 0x0040)
        self.sf = bool(fl & 0x0080)
        self.if_flag = bool(fl & 0x0200)
        self.df = bool(fl & 0x0400)
        self.of = bool(fl & 0x0800)

    def _push16(self, val: int) -> None:
        sp = (self.regs['sp'] - 2) & 0xFFFF
        self.regs['sp'] = sp
        self._write_seg_int(self.regs['ss'], sp, val & 0xFFFF, 2)

    def _pop16(self) -> int:
        sp = self.regs['sp']
        val = self._read_seg_int(self.regs['ss'], sp, 2)
        self.regs['sp'] = (sp + 2) & 0xFFFF
        return val

    def _set_flags_add(self, a: int, b: int, carry_in: int, size: int) -> int:
        bits = 8 * size
        mask = (1 << bits) - 1
        sign_bit = 1 << (bits - 1)
        ua = a & mask
        ub = b & mask
        uc = 1 if carry_in else 0
        u_total = ua + ub + uc
        res = u_total & mask
        self.cf = u_total > mask
        self.zf = res == 0
        self.sf = bool(res & sign_bit)
        sa = ua - (mask + 1) if (ua & sign_bit) else ua
        sb = ub - (mask + 1) if (ub & sign_bit) else ub
        s_total = sa + sb + uc
        self.of = not (-sign_bit <= s_total < sign_bit)
        return res

    def _set_flags_sub(self, a: int, b: int, borrow_in: int, size: int) -> int:
        bits = 8 * size
        mask = (1 << bits) - 1
        sign_bit = 1 << (bits - 1)
        ua = a & mask
        ub = b & mask
        uc = 1 if borrow_in else 0
        u_diff = ua - ub - uc
        res = u_diff & mask
        self.cf = ua < (ub + uc)
        self.zf = res == 0
        self.sf = bool(res & sign_bit)
        sa = ua - (mask + 1) if (ua & sign_bit) else ua
        sb = ub - (mask + 1) if (ub & sign_bit) else ub
        s_diff = sa - sb - uc
        self.of = not (-sign_bit <= s_diff < sign_bit)
        return res

    def _set_flags_arith(self, res_unmasked: int, a: int, b: int, size: int, is_sub: bool) -> None:
        if is_sub:
            self._set_flags_sub(a, b, 0, size)
        else:
            self._set_flags_add(a, b, 0, size)

    def _set_flags_logic(self, res: int, size: int) -> None:
        mask = (1 << (8 * size)) - 1
        sign_bit = 1 << (8 * size - 1)
        res &= mask
        self.zf = res == 0
        self.sf = bool(res & sign_bit)
        self.cf = False
        self.of = False

    # ------------------------------------------------------------------
    # Entry Point & Jump Target Resolution
    # ------------------------------------------------------------------
    def _determine_entry_offset(self, img: _SegmentImage, entry: Optional[str]) -> int:
        if entry is not None:
            if entry in img.labels:
                return img.labels[entry]
            return self._parse_int(entry) & 0xFFFF
        if img.first_instr_is_header_jmp and img.instructions:
            return img.instructions[0][3]
        for start_lbl in ('program_start', '_tlx_start', '_start', 'kernel_start', 'main'):
            if start_lbl in img.labels:
                return img.labels[start_lbl]
        if img.instructions:
            return img.instructions[0][3]
        return img.org

    def _resolve_jump_offset(self, target_expr: str, cur_scope: str, target_seg: int) -> int:
        t = target_expr.strip()
        low = t.lower()
        if low.startswith('short '):
            t = t[6:].strip()
        elif low.startswith('near '):
            t = t[5:].strip()

        if self._is_mem_operand(t) or t.lower().startswith('word ') or t.lower() in self.REG16:
            val, _ = self._read_op(t, cur_scope, 2)
            return val & 0xFFFF

        scoped = f"{cur_scope}{t}" if t.startswith('.') else t
        img = self.segments.get(target_seg & 0xFFFF)
        if img is not None:
            if scoped in img.labels:
                return img.labels[scoped]
            if t in img.labels:
                return img.labels[t]
        val, _ = self._eval_full_expr(t, cur_scope, target_seg, allow_regs=True)
        return val & 0xFFFF

    def _invoke_registered_int(self, fn: Callable, vec: int) -> None:
        try:
            sig = inspect.signature(fn)
            params = [
                p for p in sig.parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
            if len(params) >= 2 or (has_varargs and len(params) != 1):
                fn(self, vec)
            else:
                fn(self)
        except (ValueError, TypeError):
            fn(self)

    # ------------------------------------------------------------------
    # Execution Loop
    # ------------------------------------------------------------------
    def run(self, max_steps: int = 500000, entry: Optional[str] = None) -> str:
        cur_cs = self.regs['cs'] & 0xFFFF
        cur_img = self.segments.get(cur_cs)
        if cur_img is None:
            return "".join(self.stdout)

        entry_sp = self.regs['sp'] & 0xFFFF
        near_depth = 0
        far_depth = 0

        cur_offset = self._determine_entry_offset(cur_img, entry)
        ip_idx = cur_img.offset_to_idx.get(cur_offset, len(cur_img.instructions))
        steps = 0

        def jump_to(new_cs: int, new_offset: int) -> None:
            nonlocal cur_cs, cur_img, ip_idx
            new_cs &= 0xFFFF
            new_offset &= 0xFFFF
            self.regs['cs'] = new_cs
            if new_cs != cur_cs:
                cur_cs = new_cs
                cur_img = self.segments.get(cur_cs)
                if cur_img is None:
                    raise RuntimeError(
                        f"Far jump/call into unloaded code segment 0x{cur_cs:04X}:0x{new_offset:04X}"
                    )
            if new_offset not in cur_img.offset_to_idx:
                raise RuntimeError(
                    f"Invalid code offset 0x{cur_cs:04X}:0x{new_offset:04X}"
                )
            ip_idx = cur_img.offset_to_idx[new_offset]

        while cur_img is not None and 0 <= ip_idx < len(cur_img.instructions):
            steps += 1
            if steps > max_steps:
                raise RuntimeError(
                    f"X86AsmVM exceeded max_steps ({max_steps}) at 0x{cur_cs:04X}:0x{cur_img.instructions[ip_idx][3]:04X}: "
                    f"{cur_img.instructions[ip_idx][0]}"
                )

            ins, cur_scope, raw, ins_off, next_off = cur_img.instructions[ip_idx]
            ip_idx += 1

            parts = ins.split(None, 1)
            mnem = parts[0].lower()
            rest = parts[1].strip() if len(parts) > 1 else ""

            # Optional segment override prefix before string instruction (e.g. `cs lodsb`)
            str_src_seg_override: Optional[int] = None
            if mnem in self.SEG_REGS and rest:
                str_src_seg_override = self.regs[mnem]
                sub_parts = rest.split(None, 1)
                mnem = sub_parts[0].lower()
                rest = sub_parts[1].strip() if len(sub_parts) > 1 else ""

            if mnem == 'nop':
                continue
            if mnem == 'cli':
                self.if_flag = False
                continue
            if mnem == 'sti':
                self.if_flag = True
                continue
            if mnem == 'cld':
                self.df = False
                continue
            if mnem == 'std':
                self.df = True
                continue
            if mnem == 'clc':
                self.cf = False
                continue
            if mnem == 'stc':
                self.cf = True
                continue
            if mnem == 'cmc':
                self.cf = not self.cf
                continue
            if mnem == 'pushf':
                self._push16(self._pack_flags())
                continue
            if mnem == 'popf':
                self._unpack_flags(self._pop16())
                continue
            if mnem == 'pusha':
                orig_sp = self.regs['sp']
                for r in ('ax', 'cx', 'dx', 'bx', 'sp', 'bp', 'si', 'di'):
                    self._push16(orig_sp if r == 'sp' else self.regs[r])
                continue
            if mnem == 'popa':
                for r in ('di', 'si', 'bp', '_skip_sp', 'bx', 'dx', 'cx', 'ax'):
                    v = self._pop16()
                    if r != '_skip_sp':
                        self.regs[r] = v
                continue

            if mnem == 'jmp' and rest == '$':
                break

            if mnem == 'retf':
                if far_depth == 0 and (self.regs['sp'] & 0xFFFF) == entry_sp:
                    break
                ret_ip = self._pop16()
                ret_cs = self._pop16()
                if rest:
                    extra_pop = self._eval_expr(rest, cur_scope, cur_cs)
                    self.regs['sp'] = (self.regs['sp'] + extra_pop) & 0xFFFF
                if far_depth > 0:
                    far_depth -= 1
                jump_to(ret_cs, ret_ip)
                continue

            if mnem in ('ret', 'retn'):
                if near_depth == 0 and far_depth == 0 and (self.regs['sp'] & 0xFFFF) == entry_sp:
                    break
                ret_ip = self._pop16()
                if rest:
                    extra_pop = self._eval_expr(rest, cur_scope, cur_cs)
                    self.regs['sp'] = (self.regs['sp'] + extra_pop) & 0xFFFF
                if near_depth > 0:
                    near_depth -= 1
                jump_to(cur_cs, ret_ip)
                continue

            if mnem in ('iret', 'iretw'):
                ret_ip = self._pop16()
                ret_cs = self._pop16()
                fl = self._pop16()
                self._unpack_flags(fl)
                jump_to(ret_cs, ret_ip)
                continue

            if mnem == 'rdtsc':
                import random as _vm_rnd
                self.regs['ax'] = _vm_rnd.randint(1, 0xFFFF)
                self.regs['dx'] = _vm_rnd.randint(1, 0xFFFF)
                continue

            if mnem == 'out':
                continue

            if mnem == 'in':
                import random as _vm_rnd
                in_args = self._split_args(rest)
                if in_args:
                    self._write_op(in_args[0], _vm_rnd.randint(1, 0xFF), cur_scope, 1)
                continue

            if mnem == 'int':
                imm = self._eval_expr(rest, cur_scope, cur_cs) & 0xFF
                if imm in self.int_handlers:
                    self._invoke_registered_int(self.int_handlers[imm], imm)
                    continue

                # Check Real-Mode IVT at physical 0x0000:(vec * 4)
                ivt_off = self.read16(0x0000, imm * 4)
                ivt_seg = self.read16(0x0000, imm * 4 + 2)
                if (ivt_off != 0 or ivt_seg != 0) and (ivt_seg in self.segments):
                    self._push16(self._pack_flags())
                    self.if_flag = False
                    self._push16(cur_cs)
                    self._push16(next_off)
                    jump_to(ivt_seg, ivt_off)
                    continue

                # Built-in BIOS fallback handlers
                if imm == 0x10:
                    ah = (self.regs['ax'] >> 8) & 0xFF
                    al = self.regs['ax'] & 0xFF
                    if ah in (0x09, 0x0E):
                        ch = '€' if al == 0xFD else bytes([al]).decode('cp866')
                        if ch != '\r':
                            self.stdout.append(ch)
                elif imm == 0x1A:
                    ah = (self.regs['ax'] >> 8) & 0xFF
                    if ah == 0x02:
                        import time as _vm_time
                        lt = _vm_time.localtime(self.virt_clock)
                        self.regs['cx'] = (
                            ((lt.tm_hour // 10) << 12)
                            | ((lt.tm_hour % 10) << 8)
                            | ((lt.tm_min // 10) << 4)
                            | (lt.tm_min % 10)
                        )
                        self.regs['dx'] = (
                            ((lt.tm_sec // 10) << 12)
                            | ((lt.tm_sec % 10) << 8)
                        )
                    elif ah == 0x04:
                        import time as _vm_time
                        lt = _vm_time.localtime(self.virt_clock)
                        cent = lt.tm_year // 100
                        yr = lt.tm_year % 100
                        self.regs['cx'] = (
                            ((cent // 10) << 12)
                            | ((cent % 10) << 8)
                            | ((yr // 10) << 4)
                            | (yr % 10)
                        )
                        self.regs['dx'] = (
                            ((lt.tm_mon // 10) << 12)
                            | ((lt.tm_mon % 10) << 8)
                            | ((lt.tm_mday // 10) << 4)
                            | (lt.tm_mday % 10)
                        )
                    else:
                        import random as _vm_rnd
                        self.regs['cx'] = _vm_rnd.randint(1, 0xFFFF)
                        self.regs['dx'] = _vm_rnd.randint(1, 0xFFFF)
                continue

            if mnem == 'call':
                target = rest.strip()
                if target in ('load_cp866_font', 'check_ctrl_c'):
                    continue
                if target == 'time_sleep':
                    secs = self.regs['ax']
                    if 0 < secs < 0x8000:
                        self.virt_clock += secs
                    continue
                if target == 'float_mul':
                    op1 = (self.regs['dx'] << 16) | self.regs['ax']
                    if op1 & 0x80000000:
                        op1 -= 0x100000000
                    op2 = (self.regs['cx'] << 16) | self.regs['bx']
                    if op2 & 0x80000000:
                        op2 -= 0x100000000
                    prod = (op1 * op2 + 0x8000) >> 16
                    self.regs['ax'] = prod & 0xFFFF
                    self.regs['dx'] = (prod >> 16) & 0xFFFF
                    continue
                if target == 'float_div':
                    op1 = (self.regs['dx'] << 16) | self.regs['ax']
                    if op1 & 0x80000000:
                        op1 -= 0x100000000
                    op2 = (self.regs['cx'] << 16) | self.regs['bx']
                    if op2 & 0x80000000:
                        op2 -= 0x100000000
                    if op2 == 0:
                        self.regs['ax'] = 0
                        self.regs['dx'] = 0
                    else:
                        quot = int((op1 << 16) / op2)
                        self.regs['ax'] = quot & 0xFFFF
                        self.regs['dx'] = (quot >> 16) & 0xFFFF
                    continue
                if target == 'print_char':
                    al = self.regs['ax'] & 0xFF
                    ch = '€' if al == 0xFD else bytes([al]).decode('cp866')
                    if ch != '\r':
                        self.stdout.append(ch)
                    continue
                if target == 'print_newline':
                    self.stdout.append('\n')
                    continue

                t_low = target.lower()
                is_far = False
                far_body = target
                if t_low.startswith('far '):
                    is_far = True
                    far_body = target[4:].strip()
                elif t_low.startswith('dword ') and self._is_mem_operand(target):
                    is_far = True
                    far_body = target[6:].strip()
                elif ':' in target and not self._is_mem_operand(target):
                    is_far = True
                    far_body = target

                if is_far:
                    if self._is_mem_operand(far_body):
                        _, clean_mem = self._strip_size_prefix(far_body)
                        m_seg, m_off = self._resolve_mem_addr(clean_mem, cur_scope, cur_cs)
                        new_ip = self.read16(m_seg, m_off)
                        new_cs = self.read16(m_seg, (m_off + 2) & 0xFFFF)
                    else:
                        seg_expr, off_expr = far_body.split(':', 1)
                        new_cs = self._eval_expr(seg_expr, cur_scope, cur_cs)
                        new_ip = self._resolve_jump_offset(off_expr, cur_scope, new_cs)
                    self._push16(cur_cs)
                    self._push16(next_off)
                    far_depth += 1
                    jump_to(new_cs, new_ip)
                    continue

                # Near call
                t_ip = self._resolve_jump_offset(target, cur_scope, cur_cs)
                self._push16(next_off)
                near_depth += 1
                jump_to(cur_cs, t_ip)
                continue

            if mnem == 'push':
                if rest.lower().startswith('byte '):
                    bval, _ = self._read_op(rest, cur_scope, 1)
                    val = (bval | 0xFF00) if (bval & 0x80) else bval
                else:
                    val, _ = self._read_op(rest, cur_scope, 2)
                self._push16(val)
                continue

            if mnem == 'pop':
                val = self._pop16()
                self._write_op(rest, val, cur_scope, 2)
                continue

            # String operations using DS:SI (or segment override) and ES:DI
            if mnem in (
                'lodsb', 'lodsw', 'stosb', 'stosw',
                'movsb', 'movsw', 'scasb', 'scasw', 'cmpsb', 'cmpsw',
            ):
                src_seg = self.regs['ds'] if str_src_seg_override is None else str_src_seg_override
                self._exec_string_step(mnem, src_seg)
                continue

            if mnem in ('rep', 'repe', 'repz', 'repne', 'repnz'):
                sub_parts = rest.split(None, 1)
                sub = sub_parts[0].lower() if sub_parts else ""
                src_seg = self.regs['ds']
                if sub in self.SEG_REGS and len(sub_parts) > 1:
                    src_seg = self.regs[sub]
                    sub = sub_parts[1].strip().lower()
                cx = self.regs['cx'] & 0xFFFF
                if sub in ('movsb', 'movsw', 'stosb', 'stosw', 'lodsb', 'lodsw'):
                    while cx > 0:
                        self._exec_string_step(sub, src_seg)
                        cx -= 1
                    self.regs['cx'] = 0
                elif sub in ('scasb', 'scasw', 'cmpsb', 'cmpsw'):
                    while cx > 0:
                        self._exec_string_step(sub, src_seg)
                        cx -= 1
                        if mnem in ('repne', 'repnz'):
                            if self.zf:
                                break
                        else:
                            if not self.zf:
                                break
                    self.regs['cx'] = cx & 0xFFFF
                continue

            if mnem == 'cwd':
                self.regs['dx'] = 0xFFFF if (self.regs['ax'] & 0x8000) else 0x0000
                continue

            if mnem == 'cbw':
                al = self.regs['ax'] & 0xFF
                self.regs['ax'] = (0xFF00 | al) if (al & 0x80) else al
                continue

            # Jumps (including `jmp far seg:off`, conditional jumps, `loop*`)
            if mnem in (
                'jmp', 'je', 'jz', 'jne', 'jnz', 'jl', 'jnge', 'jle', 'jng',
                'jg', 'jnle', 'jge', 'jnl', 'jb', 'jc', 'jnae', 'jbe', 'jna',
                'ja', 'jnbe', 'jae', 'jnc', 'jnb', 'js', 'jns', 'jo', 'jno',
                'jcxz', 'loop', 'loope', 'loopz', 'loopne', 'loopnz',
            ):
                if mnem == 'loop':
                    self.regs['cx'] = (self.regs['cx'] - 1) & 0xFFFF
                    cond = self.regs['cx'] != 0
                elif mnem in ('loope', 'loopz'):
                    self.regs['cx'] = (self.regs['cx'] - 1) & 0xFFFF
                    cond = (self.regs['cx'] != 0) and self.zf
                elif mnem in ('loopne', 'loopnz'):
                    self.regs['cx'] = (self.regs['cx'] - 1) & 0xFFFF
                    cond = (self.regs['cx'] != 0) and (not self.zf)
                elif mnem == 'jcxz':
                    cond = self.regs['cx'] == 0
                elif mnem == 'jmp':
                    cond = True
                elif mnem in ('je', 'jz'):
                    cond = self.zf
                elif mnem in ('jne', 'jnz'):
                    cond = not self.zf
                elif mnem in ('jl', 'jnge'):
                    cond = self.sf != self.of
                elif mnem in ('jle', 'jng'):
                    cond = self.zf or (self.sf != self.of)
                elif mnem in ('jg', 'jnle'):
                    cond = (not self.zf) and (self.sf == self.of)
                elif mnem in ('jge', 'jnl'):
                    cond = self.sf == self.of
                elif mnem in ('jb', 'jc', 'jnae'):
                    cond = self.cf
                elif mnem in ('jbe', 'jna'):
                    cond = self.cf or self.zf
                elif mnem in ('ja', 'jnbe'):
                    cond = (not self.cf) and (not self.zf)
                elif mnem in ('jae', 'jnc', 'jnb'):
                    cond = not self.cf
                elif mnem == 'js':
                    cond = self.sf
                elif mnem == 'jns':
                    cond = not self.sf
                elif mnem == 'jo':
                    cond = self.of
                elif mnem == 'jno':
                    cond = not self.of
                else:
                    cond = False

                if cond:
                    j_target = rest.strip()
                    jt_low = j_target.lower()
                    if mnem == 'jmp' and (
                        jt_low.startswith('far ')
                        or (jt_low.startswith('dword ') and self._is_mem_operand(j_target))
                        or (':' in j_target and not self._is_mem_operand(j_target))
                    ):
                        f_body = j_target[4:].strip() if jt_low.startswith('far ') else (
                            j_target[6:].strip() if jt_low.startswith('dword ') else j_target
                        )
                        if self._is_mem_operand(f_body):
                            _, clean_mem = self._strip_size_prefix(f_body)
                            m_seg, m_off = self._resolve_mem_addr(clean_mem, cur_scope, cur_cs)
                            new_ip = self.read16(m_seg, m_off)
                            new_cs = self.read16(m_seg, (m_off + 2) & 0xFFFF)
                        else:
                            seg_expr, off_expr = f_body.split(':', 1)
                            new_cs = self._eval_expr(seg_expr, cur_scope, cur_cs)
                            new_ip = self._resolve_jump_offset(off_expr, cur_scope, new_cs)
                        jump_to(new_cs, new_ip)
                    else:
                        t_ip = self._resolve_jump_offset(j_target, cur_scope, cur_cs)
                        jump_to(cur_cs, t_ip)
                continue

            args = self._split_args(rest)

            if len(args) == 1:
                op = args[0]
                sz = self._operand_size(op) or 2
                val, sz = self._read_op(op, cur_scope, sz)
                if mnem == 'inc':
                    old_cf = self.cf
                    res = self._set_flags_add(val, 1, 0, sz)
                    self.cf = old_cf
                    self._write_op(op, res, cur_scope, sz)
                elif mnem == 'dec':
                    old_cf = self.cf
                    res = self._set_flags_sub(val, 1, 0, sz)
                    self.cf = old_cf
                    self._write_op(op, res, cur_scope, sz)
                elif mnem == 'neg':
                    res = self._set_flags_sub(0, val, 0, sz)
                    self.cf = (val & ((1 << (8 * sz)) - 1)) != 0
                    self._write_op(op, res, cur_scope, sz)
                elif mnem == 'not':
                    mask = (1 << (8 * sz)) - 1
                    self._write_op(op, (~val) & mask, cur_scope, sz)
                elif mnem == 'mul':
                    if sz == 1:
                        res = (self.regs['ax'] & 0xFF) * (val & 0xFF)
                        self.regs['ax'] = res & 0xFFFF
                        self.cf = self.of = (res >> 8) != 0
                    else:
                        res = (self.regs['ax'] & 0xFFFF) * (val & 0xFFFF)
                        self.regs['ax'] = res & 0xFFFF
                        self.regs['dx'] = (res >> 16) & 0xFFFF
                        self.cf = self.of = (res >> 16) != 0
                elif mnem == 'imul':
                    if sz == 1:
                        al = self.regs['ax'] & 0xFF
                        sa = al - 0x100 if (al & 0x80) else al
                        sb = (val & 0xFF) - 0x100 if (val & 0x80) else (val & 0xFF)
                        res = sa * sb
                        self.regs['ax'] = res & 0xFFFF
                        self.cf = self.of = not (-128 <= res <= 127)
                    else:
                        ax = self.regs['ax'] & 0xFFFF
                        sa = ax - 0x10000 if (ax & 0x8000) else ax
                        sb = (val & 0xFFFF) - 0x10000 if (val & 0x8000) else (val & 0xFFFF)
                        res = sa * sb
                        self.regs['ax'] = res & 0xFFFF
                        self.regs['dx'] = (res >> 16) & 0xFFFF
                        self.cf = self.of = not (-32768 <= res <= 32767)
                elif mnem == 'div':
                    if val == 0:
                        if 0 in self.int_handlers:
                            self._invoke_registered_int(self.int_handlers[0], 0)
                            continue
                        raise ZeroDivisionError("Unsigned division by zero in X86AsmVM")
                    if sz == 1:
                        num = self.regs['ax'] & 0xFFFF
                        q = num // val
                        r = num % val
                        if q > 0xFF:
                            raise OverflowError("8-bit DIV quotient overflow")
                        self.regs['ax'] = ((r & 0xFF) << 8) | (q & 0xFF)
                    else:
                        num = ((self.regs['dx'] & 0xFFFF) << 16) | (self.regs['ax'] & 0xFFFF)
                        q = num // val
                        r = num % val
                        if q > 0xFFFF:
                            raise OverflowError("16-bit DIV quotient overflow")
                        self.regs['ax'] = q & 0xFFFF
                        self.regs['dx'] = r & 0xFFFF
                elif mnem == 'idiv':
                    if val == 0:
                        if 0 in self.int_handlers:
                            self._invoke_registered_int(self.int_handlers[0], 0)
                            continue
                        raise ZeroDivisionError("Signed division by zero in X86AsmVM")
                    if sz == 1:
                        num = self.regs['ax'] & 0xFFFF
                        if num & 0x8000:
                            num -= 0x10000
                        sb = (val & 0xFF) - 0x100 if (val & 0x80) else (val & 0xFF)
                        q = int(num / sb)
                        r = num - q * sb
                        if not (-128 <= q <= 127):
                            raise OverflowError("8-bit IDIV quotient overflow")
                        self.regs['ax'] = ((r & 0xFF) << 8) | (q & 0xFF)
                    else:
                        num = ((self.regs['dx'] & 0xFFFF) << 16) | (self.regs['ax'] & 0xFFFF)
                        if num & 0x80000000:
                            num -= 0x100000000
                        sb = (val & 0xFFFF) - 0x10000 if (val & 0x8000) else (val & 0xFFFF)
                        q = int(num / sb)
                        r = num - q * sb
                        if not (-32768 <= q <= 32767):
                            raise OverflowError("16-bit IDIV quotient overflow")
                        self.regs['ax'] = q & 0xFFFF
                        self.regs['dx'] = r & 0xFFFF
                continue

            if len(args) == 2:
                dst, src = args[0], args[1]
                sz = self._operand_size(dst) or self._operand_size(src) or 2

                if mnem == 'lea':
                    _, clean_src = self._strip_size_prefix(src)
                    if self._is_mem_operand(clean_src):
                        _, eff_off = self._resolve_mem_addr(clean_src, cur_scope, cur_cs)
                    else:
                        eff_off = self._eval_expr(clean_src, cur_scope, cur_cs)
                    self._write_op(dst, eff_off & 0xFFFF, cur_scope, 2)
                    continue

                if mnem == 'mov':
                    sval, _ = self._read_op(src, cur_scope, sz)
                    self._write_op(dst, sval, cur_scope, sz)
                    continue

                if mnem == 'xchg':
                    dval, _ = self._read_op(dst, cur_scope, sz)
                    sval, _ = self._read_op(src, cur_scope, sz)
                    self._write_op(dst, sval, cur_scope, sz)
                    self._write_op(src, dval, cur_scope, sz)
                    continue

                dval, _ = self._read_op(dst, cur_scope, sz)
                sval, _ = self._read_op(src, cur_scope, sz)

                if mnem == 'add':
                    res = self._set_flags_add(dval, sval, 0, sz)
                    self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'adc':
                    res = self._set_flags_add(dval, sval, 1 if self.cf else 0, sz)
                    self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'sub':
                    res = self._set_flags_sub(dval, sval, 0, sz)
                    self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'sbb':
                    res = self._set_flags_sub(dval, sval, 1 if self.cf else 0, sz)
                    self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'cmp':
                    self._set_flags_sub(dval, sval, 0, sz)
                elif mnem == 'imul':
                    sa = dval - (1 << (8 * sz)) if (dval & (1 << (8 * sz - 1))) else dval
                    sb = sval - (1 << (8 * sz)) if (sval & (1 << (8 * sz - 1))) else sval
                    prod = sa * sb
                    sign_lim = 1 << (8 * sz - 1)
                    self.cf = self.of = not (-sign_lim <= prod < sign_lim)
                    self._write_op(dst, prod, cur_scope, sz)
                elif mnem == 'and':
                    res = dval & sval
                    self._set_flags_logic(res, sz)
                    self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'or':
                    res = dval | sval
                    self._set_flags_logic(res, sz)
                    self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'xor':
                    res = dval ^ sval
                    self._set_flags_logic(res, sz)
                    self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'test':
                    res = dval & sval
                    self._set_flags_logic(res, sz)
                elif mnem in ('shl', 'sal'):
                    cnt = sval & 0x1F
                    if cnt > 0:
                        bits = 8 * sz
                        mask = (1 << bits) - 1
                        sign_bit = 1 << (bits - 1)
                        ud = dval & mask
                        self.cf = bool((ud << (cnt - 1)) & sign_bit)
                        res = (ud << cnt) & mask
                        self.zf = res == 0
                        self.sf = bool(res & sign_bit)
                        self.of = (bool(res & sign_bit) != self.cf) if cnt == 1 else False
                        self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'shr':
                    cnt = sval & 0x1F
                    if cnt > 0:
                        bits = 8 * sz
                        mask = (1 << bits) - 1
                        sign_bit = 1 << (bits - 1)
                        ud = dval & mask
                        self.cf = bool((ud >> (cnt - 1)) & 1)
                        res = (ud >> cnt) & mask
                        self.zf = res == 0
                        self.sf = bool(res & sign_bit)
                        self.of = bool(ud & sign_bit) if cnt == 1 else False
                        self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'sar':
                    cnt = sval & 0x1F
                    if cnt > 0:
                        bits = 8 * sz
                        mask = (1 << bits) - 1
                        sign_bit = 1 << (bits - 1)
                        ud = dval & mask
                        signed_d = ud - (mask + 1) if (ud & sign_bit) else ud
                        self.cf = bool((signed_d >> (cnt - 1)) & 1)
                        res = (signed_d >> cnt) & mask
                        self.zf = res == 0
                        self.sf = bool(res & sign_bit)
                        self.of = False
                        self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'rol':
                    cnt = sval & 0x1F
                    if cnt > 0:
                        bits = 8 * sz
                        mask = (1 << bits) - 1
                        sign_bit = 1 << (bits - 1)
                        ud = dval & mask
                        eff = cnt % bits
                        res = (((ud << eff) | (ud >> (bits - eff))) & mask) if eff else ud
                        self.cf = bool(res & 1)
                        if cnt == 1:
                            self.of = bool(res & sign_bit) != self.cf
                        self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'ror':
                    cnt = sval & 0x1F
                    if cnt > 0:
                        bits = 8 * sz
                        mask = (1 << bits) - 1
                        sign_bit = 1 << (bits - 1)
                        ud = dval & mask
                        eff = cnt % bits
                        res = (((ud >> eff) | (ud << (bits - eff))) & mask) if eff else ud
                        self.cf = bool(res & sign_bit)
                        if cnt == 1:
                            self.of = bool(res & sign_bit) != bool(res & (sign_bit >> 1))
                        self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'rcl':
                    cnt = sval & 0x1F
                    if cnt > 0:
                        bits = 8 * sz
                        mask = (1 << bits) - 1
                        sign_bit = 1 << (bits - 1)
                        res = dval & mask
                        c_bit = 1 if self.cf else 0
                        for _ in range(cnt % (bits + 1)):
                            new_c = 1 if (res & sign_bit) else 0
                            res = ((res << 1) | c_bit) & mask
                            c_bit = new_c
                        self.cf = bool(c_bit)
                        if cnt == 1:
                            self.of = bool(res & sign_bit) != self.cf
                        self._write_op(dst, res, cur_scope, sz)
                elif mnem == 'rcr':
                    cnt = sval & 0x1F
                    if cnt > 0:
                        bits = 8 * sz
                        mask = (1 << bits) - 1
                        sign_bit = 1 << (bits - 1)
                        res = dval & mask
                        c_bit = 1 if self.cf else 0
                        for _ in range(cnt % (bits + 1)):
                            new_c = res & 1
                            res = (res >> 1) | (sign_bit if c_bit else 0)
                            c_bit = new_c
                        self.cf = bool(c_bit)
                        if cnt == 1:
                            self.of = bool(res & sign_bit) != bool(res & (sign_bit >> 1))
                        self._write_op(dst, res, cur_scope, sz)
                continue

            if len(args) == 3 and mnem == 'imul':
                dst, src1, src2 = args
                sz = self._operand_size(dst) or 2
                v1, _ = self._read_op(src1, cur_scope, sz)
                v2, _ = self._read_op(src2, cur_scope, sz)
                sa = v1 - (1 << (8 * sz)) if (v1 & (1 << (8 * sz - 1))) else v1
                sb = v2 - (1 << (8 * sz)) if (v2 & (1 << (8 * sz - 1))) else v2
                prod = sa * sb
                sign_lim = 1 << (8 * sz - 1)
                self.cf = self.of = not (-sign_lim <= prod < sign_lim)
                self._write_op(dst, prod, cur_scope, sz)
                continue

        return "".join(self.stdout)

    def _exec_string_step(self, mnem: str, src_seg: int) -> None:
        es = self.regs['es']
        si = self.regs['si']
        di = self.regs['di']
        step1 = -1 if self.df else 1
        step2 = -2 if self.df else 2

        if mnem == 'lodsb':
            al = self._read_seg_int(src_seg, si, 1)
            self.regs['ax'] = (self.regs['ax'] & 0xFF00) | al
            self.regs['si'] = (si + step1) & 0xFFFF
        elif mnem == 'lodsw':
            self.regs['ax'] = self._read_seg_int(src_seg, si, 2)
            self.regs['si'] = (si + step2) & 0xFFFF
        elif mnem == 'stosb':
            self._write_seg_int(es, di, self.regs['ax'] & 0xFF, 1)
            self.regs['di'] = (di + step1) & 0xFFFF
        elif mnem == 'stosw':
            self._write_seg_int(es, di, self.regs['ax'], 2)
            self.regs['di'] = (di + step2) & 0xFFFF
        elif mnem == 'movsb':
            b = self._read_seg_int(src_seg, si, 1)
            self._write_seg_int(es, di, b, 1)
            self.regs['si'] = (si + step1) & 0xFFFF
            self.regs['di'] = (di + step1) & 0xFFFF
        elif mnem == 'movsw':
            w = self._read_seg_int(src_seg, si, 2)
            self._write_seg_int(es, di, w, 2)
            self.regs['si'] = (si + step2) & 0xFFFF
            self.regs['di'] = (di + step2) & 0xFFFF
        elif mnem == 'scasb':
            al = self.regs['ax'] & 0xFF
            val = self._read_seg_int(es, di, 1)
            self._set_flags_sub(al, val, 0, 1)
            self.regs['di'] = (di + step1) & 0xFFFF
        elif mnem == 'scasw':
            ax = self.regs['ax'] & 0xFFFF
            val = self._read_seg_int(es, di, 2)
            self._set_flags_sub(ax, val, 0, 2)
            self.regs['di'] = (di + step2) & 0xFFFF
        elif mnem == 'cmpsb':
            a = self._read_seg_int(src_seg, si, 1)
            b = self._read_seg_int(es, di, 1)
            self._set_flags_sub(a, b, 0, 1)
            self.regs['si'] = (si + step1) & 0xFFFF
            self.regs['di'] = (di + step1) & 0xFFFF
        elif mnem == 'cmpsw':
            a = self._read_seg_int(src_seg, si, 2)
            b = self._read_seg_int(es, di, 2)
            self._set_flags_sub(a, b, 0, 2)
            self.regs['si'] = (si + step2) & 0xFFFF
            self.regs['di'] = (di + step2) & 0xFFFF


X86SegVM = X86AsmVM

__all__ = ["X86AsmVM", "X86SegVM"]
