# tensorlang/codegen/optimizer/peephole.py
import re
from typing import List, Optional, Tuple
from tensorlang.optimizer.base_pass import OptimizationPass


class PeepholeOptimizer(OptimizationPass):
    """
    Window-based peephole optimizer for compiler-emitted 16-bit x86 NASM assembly.
    Operates strictly on compiler-generated code prior to runtime library routines
    and data sections.
    """
    name = "codegen_peephole"

    REG_SUB = {
        'ax': ['ax', 'al', 'ah', 'eax'],
        'bx': ['bx', 'bl', 'bh', 'ebx'],
        'cx': ['cx', 'cl', 'ch', 'ecx'],
        'dx': ['dx', 'dl', 'dh', 'edx'],
        'si': ['si', 'esi'],
        'di': ['di', 'edi'],
        'bp': ['bp', 'ebp'],
        'sp': ['sp', 'esp'],
        'es': ['es'],
        'ds': ['ds'],
    }

    _JCC_INVERT = {
        'je': 'jne',
        'jne': 'je',
        'jz': 'jnz',
        'jnz': 'jz',
        'jl': 'jge',
        'jge': 'jl',
        'jg': 'jle',
        'jle': 'jg',
        'jb': 'jae',
        'jae': 'jb',
        'ja': 'jbe',
        'jbe': 'ja',
        'jc': 'jnc',
        'jnc': 'jc',
        'js': 'jns',
        'jns': 'js',
    }

    _RE_SELF = re.compile(
        r"^mov\s+(ax|bx|cx|dx|si|di|sp|bp|al|ah|bl|bh|cl|ch|dl|dh),\s+\1$",
        re.IGNORECASE,
    )
    _RE_ZERO = re.compile(r"^mov\s+(ax|bx|cx|dx|si|di),\s+0$", re.IGNORECASE)
    _RE_OV = re.compile(r"^mov\s+(ax|bx|cx|dx|si|di),\s+(.+)$", re.IGNORECASE)
    _RE_LOAD = re.compile(r"^mov\s+(?:word\s+|byte\s+)?([a-z0-9]+),\s+(\[.+\])$", re.IGNORECASE)
    _RE_STORE = re.compile(r"^mov\s+(?:word\s+|byte\s+)?(\[.+\]),\s+([a-z0-9]+)$", re.IGNORECASE)
    _RE_MOV_REG = re.compile(r"^mov\s+([a-z]+),\s+([a-z]+)$", re.IGNORECASE)
    _RE_PUSH = re.compile(r"^push\s+(ax|bx|cx|dx|si|di|es|ds)$", re.IGNORECASE)
    _RE_POP = re.compile(r"^pop\s+(ax|bx|cx|dx|si|di|es|ds)$", re.IGNORECASE)
    _RE_POP_ANY = re.compile(r"^pop\s+([a-zA-Z]+)$", re.IGNORECASE)
    _RE_BARRIER = re.compile(
        r"\b(push|pop|pusha|popa|pushf|popf|call|int|ret|retf|iret|jmp|jz|jnz|je|jne|jg|jge|jl|jle|ja|jae|jb|jbe|jc|jnc|jo|jno|js|jns|jcxz|loop|loope|loopne|rep|repe|repz|repne|repnz|movsb|movsw|cmpsb|cmpsw|stosb|stosw|lodsb|lodsw|scasb|scasw|mul|imul|div|idiv|cbw|cwd|xlat|in|out)\b",
        re.IGNORECASE,
    )
    _RE_JMP = re.compile(r"^jmp\s+(\.?[a-zA-Z0-9_]+)$", re.IGNORECASE)
    _RE_LBL = re.compile(r"^(\.?[a-zA-Z0-9_]+):$")
    _RE_JCC = re.compile(
        r"^(je|jne|jz|jnz|jl|jge|jg|jle|jb|jae|ja|jbe|jc|jnc|js|jns)\s+(\.?[a-zA-Z0-9_]+)$",
        re.IGNORECASE,
    )
    _RE_CMP_TRUE_JCC = re.compile(
        r"^(je|jne|jz|jnz|jl|jge|jg|jle|jb|jae|ja|jbe|jc|jnc|js|jns)\s+((?:\.|_L_)cmp_true_(\d+))$",
        re.IGNORECASE,
    )
    _RE_COND_FALSE_JCC = re.compile(
        r"^(je|jne|jz|jnz|jl|jge|jg|jle|jb|jae|ja|jbe|jc|jnc|js|jns)\s+((?:\.|_L_)cond_val_false_(\d+))$",
        re.IGNORECASE,
    )
    _RE_TEST_AX_ZERO = re.compile(
        r"^(?:cmp\s+ax,\s*0|test\s+ax,\s*ax|or\s+ax,\s*ax)$",
        re.IGNORECASE,
    )
    _RE_JE_JNE = re.compile(r"^(je|jne|jz|jnz)\s+(\.?[a-zA-Z0-9_]+)$", re.IGNORECASE)
    _RE_MOV_BX = re.compile(r"^mov\s+bx,\s+([^;]+?)(?:\s*;.*)?$", re.IGNORECASE)
    _RE_XOR_BX = re.compile(r"^xor\s+bx,\s+bx$", re.IGNORECASE)
    _RE_POP_VAR = re.compile(r"^pop\s+word\s+\[(var_[a-zA-Z0-9_+]+)\]$", re.IGNORECASE)
    _RE_MOV_AX_VAR = re.compile(r"^mov\s+ax,\s+\[(var_[a-zA-Z0-9_]+)\]$", re.IGNORECASE)
    _RE_MOV_VAR_AX = re.compile(r"^mov\s+(?:word\s+)?\[(var_[a-zA-Z0-9_]+)\],\s+ax$", re.IGNORECASE)
    _RE_MOV_DX_CONST = re.compile(r"^mov\s+dx,\s+(-?\d+|0x[0-9a-fA-F]+)$", re.IGNORECASE)
    _RE_MOV_SREG_AX = re.compile(r"^mov\s+(ds|es|ss|fs|gs),\s+ax$", re.IGNORECASE)
    _RE_MOV_BX_CONST = re.compile(r"^mov\s+bx,\s+(-?\d+|0x[0-9a-fA-F]+)$", re.IGNORECASE)
    _RE_ADD_SUB_AX_CONST = re.compile(r"^(add|sub)\s+ax,\s+(-?\d+|0x[0-9a-fA-F]+)$", re.IGNORECASE)
    _RE_ADD_SUB_AX_RHS = re.compile(
        r"^(add|sub)\s+ax,\s+(-?\d+|0x[0-9a-fA-F]+|\[var_[a-zA-Z0-9_]+\])$",
        re.IGNORECASE,
    )
    _RE_DX_ONLY_WRITER = re.compile(
        r"^(?:cwd|xor\s+dx,\s*dx|adc\s+dx,\s*0|sbb\s+dx,\s*0|(?:sar|shr)\s+dx,\s*(?:\d+|0x[0-9a-fA-F]+)|shld\s+dx,\s*ax,\s*(?:\d+|0x[0-9a-fA-F]+))$",
        re.IGNORECASE,
    )
    _RE_AX_PURE_16 = re.compile(
        r"^(?:add|sub|and|or|xor|shl)\s+ax,\s+(?:-?\d+|0x[0-9a-fA-F]+|\[var_[a-zA-Z0-9_]+\]|bx|cx|si|di)$",
        re.IGNORECASE,
    )
    _RE_IMPLICIT_DX = re.compile(r"\b(?:div|idiv|mul|imul|cwd|iret|retf|out|in)\b", re.IGNORECASE)
    _RE_MOV_VAR_DIRECT = re.compile(r"^mov\s+(?:word\s+)?\[var_[a-zA-Z0-9_+]+\],\s+[^;]+$", re.IGNORECASE)
    _RE_NOOP_MATH = re.compile(r"^(add|sub|or|xor|shl|shr)\s+([a-zA-Z0-9]+),\s+0$", re.IGNORECASE)
    _RE_INC_DEC = re.compile(r"^(add|sub)\s+(ax|bx|cx|dx|si|di|bp),\s+1$", re.IGNORECASE)
    _RE_CARRY_READER = re.compile(r"^(adc|sbb|jc|jnc|jb|jae|ja|jbe)\b", re.IGNORECASE)
    _RE_FLAG_READER = re.compile(
        r"^(adc|sbb|rcl|rcr|pushf|lahf|set[a-z]+|cmov[a-z]+|j(?:e|ne|z|nz|l|ge|g|le|b|ae|a|be|c|nc|s|ns|o|no|p|np|pe|po))\b",
        re.IGNORECASE,
    )
    _RE_FLAG_CLOBBER = re.compile(
        r"^(cmp|test|add|sub|and|or|xor|shl|shr|sal|sar|rol|ror|inc|dec|neg|mul|imul|div|idiv|scas|cmps|popf|sahf|clc|stc|cmc|call|int|ret|retf|iret|jmp)\b",
        re.IGNORECASE,
    )
    _RE_DATA_LINE = re.compile(
        r"^(?:[a-zA-Z0-9_.]+\s*:?\s+)?(?:db|dw|dd|dq|dt|resb|resw|resd|resq|equ|times|section|align)\b|^\[(?:bits|org)\b",
        re.IGNORECASE,
    )

    _REG_WORD_RE = {
        reg: re.compile(r"\b(?:" + "|".join(subs) + r")\b", re.IGNORECASE)
        for reg, subs in REG_SUB.items()
    }
    _BX_CX_WORD_RE = re.compile(r"\b(?:bx|bl|bh|ebx|cx|cl|ch|ecx)\b", re.IGNORECASE)

    @staticmethod
    def _find_cutoff(asm_lines: List[str]) -> int:
        for idx, line in enumerate(asm_lines):
            s = line.strip()
            s_low = s.lower()
            if (
                s.startswith("; ========== БИБЛИОТЕЧНЫЕ ФУНКЦИИ")
                or s.startswith("; ========== СТАНДАРТНЫЕ ФУНКЦИИ РАНТАЙМА")
                or s.startswith("; ========== СЕКЦИЯ ДАННЫХ")
                or s_low.startswith("section .data")
                or s_low.startswith("section .bss")
            ):
                return idx
        return len(asm_lines)

    def _match_bx_load(self, s: str) -> Optional[str]:
        m = self._RE_MOV_BX.match(s)
        if m:
            return m.group(1).strip()
        if self._RE_XOR_BX.match(s):
            return "0"
        return None

    def _try_optimize_param_passing(
        self, lines: List[str], i: int, n: int, indent: str
    ) -> Optional[Tuple[List[str], int]]:
        vals = []
        m = 0
        while i + 2 * m + 1 < n:
            s0 = lines[i + 2 * m].strip()
            s1 = lines[i + 2 * m + 1].strip()
            val = self._match_bx_load(s0)
            if val is not None and s1.lower() == "push bx":
                vals.append(val)
                m += 1
            else:
                break

        if m == 0 or i + 3 * m > n:
            return None

        targets = []
        for p in range(m):
            sp = lines[i + 2 * m + p].strip()
            mp = self._RE_POP_VAR.match(sp)
            if not mp:
                return None
            targets.append(mp.group(1))

        ordered_targets = list(reversed(targets))
        for k in range(m):
            t_var = ordered_targets[k]
            t_re = re.compile(r"\b" + re.escape(t_var) + r"\b", re.IGNORECASE)
            for j in range(k + 1, m):
                if t_re.search(vals[j]) or self._REG_WORD_RE['bx'].search(vals[j]):
                    return None

        out = []
        for k in range(m):
            x_val = vals[k]
            t_var = ordered_targets[k]
            if x_val.lower() in ('cs', 'ds', 'es', 'ss'):
                out.append(f"{indent}mov [{t_var}], {x_val}")
            elif '[' not in x_val:
                out.append(f"{indent}mov word [{t_var}], {x_val}")
            else:
                out.append(f"{indent}mov bx, {x_val}")
                out.append(f"{indent}mov [{t_var}], bx")
        return out, 3 * m

    def _match_ax_load(self, s: str) -> Optional[str]:
        if s.lower() == "xor ax, ax":
            return "0"
        m = self._RE_OV.match(s)
        if m and m.group(1).lower() == "ax":
            val = m.group(2).split(';')[0].strip()
            if not self._REG_WORD_RE['ax'].search(val) and not self._REG_WORD_RE['sp'].search(val):
                return val
        return None

    def _try_optimize_ax_push_pop(
        self, lines: List[str], i: int, n: int, indent: str
    ) -> Optional[Tuple[List[str], int]]:
        vals: List[str] = []
        m = 0
        while i + 2 * m + 1 < n:
            s0 = lines[i + 2 * m].strip()
            s1 = lines[i + 2 * m + 1].strip()
            val = self._match_ax_load(s0)
            if val is not None and s1.lower() == "push ax":
                vals.append(val)
                m += 1
            else:
                break

        if m < 2:
            return None

        mid_lines: List[str] = []
        mid_regs: List[str] = []
        mid_rhses: List[str] = []
        pos = i + 2 * m
        while pos < n and len(mid_lines) < 2:
            sm = lines[pos].strip()
            sm_low = sm.lower()
            if sm_low.startswith("pop "):
                break
            m_mid_ov = self._RE_OV.match(sm)
            if m_mid_ov:
                mr = m_mid_ov.group(1).lower()
                mrhs = m_mid_ov.group(2).split(';')[0].strip()
                if (
                    mr in ("bx", "cx", "dx", "si", "di")
                    and not self._REG_WORD_RE['ax'].search(mrhs)
                    and not self._REG_WORD_RE['sp'].search(mrhs)
                ):
                    mid_lines.append(lines[pos])
                    mid_regs.append(mr)
                    mid_rhses.append(mrhs)
                    pos += 1
                    continue
            if sm_low in ("xor bx, bx", "xor cx, cx", "xor dx, dx", "xor si, si", "xor di, di"):
                mr = sm_low.split()[1].rstrip(',')
                mid_lines.append(lines[pos])
                mid_regs.append(mr)
                mid_rhses.append("0")
                pos += 1
                continue
            return None

        if pos + m > n:
            return None

        targets: List[str] = []
        for p in range(m):
            sp = lines[pos + p].strip()
            mp = self._RE_POP.match(sp)
            if not mp:
                return None
            tr = mp.group(1).lower()
            if tr not in ("ax", "bx", "cx", "dx", "si", "di"):
                return None
            targets.append(tr)

        ordered_targets = list(reversed(targets))
        if len(set(ordered_targets + mid_regs)) != m + len(mid_regs):
            return None

        if "ax" not in ordered_targets:
            after_idx = pos + m
            if after_idx >= n:
                return None
            sa = lines[after_idx].strip()
            sa_low = sa.lower()
            ax_overwritten = sa_low == "xor ax, ax" or sa_low.startswith(("call sys_mem_", "call vga_"))
            if not ax_overwritten:
                m_sa = self._RE_OV.match(sa)
                if m_sa and m_sa.group(1).lower() == "ax" and not self._REG_WORD_RE['ax'].search(m_sa.group(2)):
                    ax_overwritten = True
            if not ax_overwritten:
                return None

        for k in range(m):
            t_reg = ordered_targets[k]
            t_re = self._REG_WORD_RE[t_reg]
            for j in range(k + 1, m):
                if t_re.search(vals[j]):
                    return None
            for mrhs in mid_rhses:
                if t_re.search(mrhs):
                    return None

        out: List[str] = []
        for k in range(m):
            x_val = vals[k]
            t_reg = ordered_targets[k]
            if x_val.lower() != t_reg:
                out.append(f"{indent}mov {t_reg}, {x_val}")
        out.extend(mid_lines)
        return out, (pos + m) - i

    def _reg_dead_after_call_arg(self, lines: List[str], idx: int, n: int, reg: str) -> bool:
        reg_re = self._REG_WORD_RE[reg]
        steps = 0
        for k in range(idx, min(idx + 8, n)):
            s = lines[k].strip()
            if not s or s.startswith(';'):
                continue
            if s.endswith(':'):
                return False
            s_low = s.lower()
            if s_low.startswith("call user_func_"):
                return True
            if s_low == f"xor {reg}, {reg}":
                return True
            m_ov = self._RE_OV.match(s)
            if m_ov and m_ov.group(1).lower() == reg and not reg_re.search(m_ov.group(2)):
                return True
            if reg_re.search(s) or self._RE_BARRIER.search(s):
                if self._RE_POP_VAR.match(s) or s_low == "push bx":
                    steps += 1
                    continue
                return False
            steps += 1
            if steps >= 6:
                break
        return False

    def _is_dead_dx_chain(self, lines: List[str], i: int, n: int) -> bool:
        steps = 0
        for k in range(i + 1, min(i + 8, n)):
            s = lines[k].strip()
            if not s or s.startswith(';'):
                continue
            if s.endswith(':'):
                return False
            if self._RE_AX_PURE_16.match(s):
                steps += 1
                if steps >= 6:
                    return False
                continue

            # Check unambiguous 16-bit consumers of AX where DX and prior flags are dead
            s_low = s.lower()
            if self._RE_MOV_VAR_AX.match(s):
                seen_after = 0
                for m in range(k + 1, min(k + 6, n)):
                    sm = lines[m].strip()
                    if not sm or sm.startswith(';'):
                        continue
                    sm_low = sm.lower()
                    if sm_low in ("cwd", "xor dx, dx"):
                        return True
                    if self._REG_WORD_RE['dx'].search(sm) or self._RE_IMPLICIT_DX.search(sm):
                        return False
                    if seen_after == 0 and self._RE_FLAG_READER.match(sm):
                        return False
                    seen_after += 1
                    if seen_after >= 2 or sm.endswith(':') or sm_low.startswith(("jmp ", "call ", "ret")):
                        break
                return True

            if s_low == "mov bx, ax" and k + 1 < n:
                sn = lines[k + 1].strip()
                sn_low = sn.lower()
                if (
                    sn_low == "push bx"
                    or "[es:bx" in sn_low
                    or sn_low.startswith(("add bx,", "shl bx,"))
                ):
                    sn2 = lines[k + 2].strip() if k + 2 < n else ""
                    if (
                        not self._REG_WORD_RE['dx'].search(sn)
                        and not self._REG_WORD_RE['dx'].search(sn2)
                        and not self._RE_IMPLICIT_DX.search(sn2)
                    ):
                        return True
                return False

            if s_low == "mov si, ax" and k + 1 < n:
                sn_low = lines[k + 1].strip().lower()
                if sn_low.startswith(("jmp user_func_", "user_func_")):
                    return True
                return False

            if (s_low.startswith("cmp ax,") or self._RE_TEST_AX_ZERO.match(s)) and k + 1 < n:
                if not self._REG_WORD_RE['dx'].search(s):
                    sn = lines[k + 1].strip()
                    sn2 = lines[k + 2].strip() if k + 2 < n else ""
                    if self._RE_JCC.match(sn) and not self._REG_WORD_RE['dx'].search(sn2):
                        return True
                return False

            return False
        return False

    def _try_collapse_bool_condition(
        self, lines: List[str], i: int, n: int, indent: str
    ) -> Optional[Tuple[str, int]]:
        if i + 7 >= n:
            return None
        s0 = lines[i].strip()
        s1 = lines[i + 1].strip().lower()
        s2 = lines[i + 2].strip()
        s3 = lines[i + 3].strip()
        s4 = lines[i + 4].strip().lower()
        s5 = lines[i + 5].strip()
        s6 = lines[i + 6].strip()
        s7 = lines[i + 7].strip()

        if not self._RE_TEST_AX_ZERO.match(s6):
            return None
        m_br = self._RE_JE_JNE.match(s7)
        if not m_br:
            return None
        br_op = m_br.group(1).lower()
        target = m_br.group(2)

        # Pattern A: .cmp_true_N / .cmp_end_N
        m_cmp = self._RE_CMP_TRUE_JCC.match(s0)
        if m_cmp:
            jcc = m_cmp.group(1).lower()
            true_lbl = m_cmp.group(2)
            uid = m_cmp.group(3)
            prefix = ".cmp_end_" if true_lbl.startswith(".") else "_L_cmp_end_"
            end_lbl = f"{prefix}{uid}"
            if (
                s1 in ("xor ax, ax", "mov ax, 0")
                and s2.lower() == f"jmp {end_lbl}".lower()
                and s3 == f"{true_lbl}:"
                and s4 == "mov ax, 1"
                and s5 == f"{end_lbl}:"
            ):
                # Ensure true_lbl / end_lbl are not referenced in preceding lines
                for prev_idx in range(max(0, i - 25), i):
                    pl = lines[prev_idx]
                    if true_lbl in pl or end_lbl in pl:
                        return None
                final_jcc = self._JCC_INVERT[jcc] if br_op in ("je", "jz") else jcc
                return f"{indent}{final_jcc} {target}", 8

        # Pattern B: .cond_val_false_N / .cond_val_done_N
        m_cv = self._RE_COND_FALSE_JCC.match(s0)
        if m_cv:
            jcc_false = m_cv.group(1).lower()
            false_lbl = m_cv.group(2)
            uid = m_cv.group(3)
            prefix = ".cond_val_done_" if false_lbl.startswith(".") else "_L_cond_val_done_"
            done_lbl = f"{prefix}{uid}"
            if (
                s1 == "mov ax, 1"
                and s2.lower() == f"jmp {done_lbl}".lower()
                and s3 == f"{false_lbl}:"
                and s4 in ("xor ax, ax", "mov ax, 0")
                and s5 == f"{done_lbl}:"
            ):
                for prev_idx in range(max(0, i - 25), i):
                    pl = lines[prev_idx]
                    if false_lbl in pl or done_lbl in pl:
                        return None
                final_jcc = jcc_false if br_op in ("je", "jz") else self._JCC_INVERT[jcc_false]
                return f"{indent}{final_jcc} {target}", 8

        return None

    def optimize(self, asm_lines: List[str]) -> List[str]:
        cutoff = self._find_cutoff(asm_lines)
        lines = list(asm_lines[:cutoff])
        tail = list(asm_lines[cutoff:])

        changed = True
        iterations = 0
        max_iterations = 10

        while changed and iterations < max_iterations:
            changed = False
            iterations += 1
            new_lines = []
            cur_global = ""
            i = 0
            n = len(lines)

            while i < n:
                curr = lines[i].strip()
                if not curr or curr[0] == ';' or curr.endswith(':') or self._RE_DATA_LINE.match(curr):
                    if curr.endswith(':'):
                        m_glbl = self._RE_LBL.match(curr)
                        if m_glbl and not m_glbl.group(1).startswith('.'):
                            cur_global = m_glbl.group(1)
                    new_lines.append(lines[i])
                    i += 1
                    continue

                indent = lines[i][:len(lines[i]) - len(curr)]
                prefix4 = curr[:4].lower()

                # Never touch short header jumps (e.g. `jmp short program_start` in TLX1 header)
                if prefix4 in ("jmp ", "jmp\t") and curr.lower().startswith("jmp short "):
                    new_lines.append(lines[i])
                    i += 1
                    continue

                # Boolean Condition Collapse (Pattern A & Pattern B)
                if curr[0].lower() == 'j':
                    bool_opt = self._try_collapse_bool_condition(lines, i, n, indent)
                    if bool_opt is not None:
                        rep_line, consumed = bool_opt
                        new_lines.append(rep_line)
                        changed = True
                        i += consumed
                        continue

                    if prefix4 in ("jmp ", "jmp\t"):
                        m_jmp = self._RE_JMP.match(curr)
                        if m_jmp:
                            target_lbl = m_jmp.group(1)
                            scan_global = cur_global
                            k = i + 1
                            redundant = False
                            while k < n:
                                kl = lines[k].strip()
                                if not kl or kl.startswith(';'):
                                    k += 1
                                    continue
                                if kl.endswith(':'):
                                    m_lbl = self._RE_LBL.match(kl)
                                    if m_lbl:
                                        nl = m_lbl.group(1)
                                        if not nl.startswith('.'):
                                            scan_global = nl
                                        same_scope = (not target_lbl.startswith('.')) or (scan_global == cur_global)
                                        if nl == target_lbl and same_scope:
                                            redundant = True
                                            break
                                    k += 1
                                    continue
                                break
                            if redundant:
                                changed = True
                                i += 1
                                continue
                        new_lines.append(lines[i])
                        i += 1
                        continue

                    if i + 2 < n:
                        m_jcc = self._RE_JCC.match(curr)
                        if m_jcc:
                            m_jmp = self._RE_JMP.match(lines[i + 1].strip())
                            m_lbl = self._RE_LBL.match(lines[i + 2].strip())
                            if m_jmp and m_lbl and m_jcc.group(2) == m_lbl.group(1):
                                lbl_after = m_lbl.group(1)
                                same_scope = lbl_after.startswith('.') or not m_jcc.group(2).startswith('.')
                                target_b = m_jmp.group(1)
                                if same_scope and not target_b.startswith(("for_step_", "for_end_")):
                                    inv_op = self._JCC_INVERT[m_jcc.group(1).lower()]
                                    new_lines.append(f"{indent}{inv_op} {target_b}")
                                    changed = True
                                    i += 2
                                    continue

                if prefix4 in ("mov ", "mov\t"):
                    next_line = lines[i + 1].strip() if i + 1 < n else ""

                    # Self-move: mov R, R
                    if self._RE_SELF.match(curr):
                        changed = True
                        i += 1
                        continue

                    # 5-instruction fast-path 32-bit sequence for 16-bit var_X = var_X +/- RHS:
                    # mov ax, [var_X]; cwd/xor dx,dx; add/sub ax, RHS; adc/sbb dx, 0; mov [var_Y], ax
                    if i + 4 < n:
                        m_ld_fast = self._RE_MOV_AX_VAR.match(curr)
                        if m_ld_fast:
                            s1_f = next_line.lower()
                            m_add_f = self._RE_ADD_SUB_AX_RHS.match(lines[i + 2].strip())
                            s3_f = lines[i + 3].strip().lower()
                            m_st_fast = self._RE_MOV_VAR_AX.match(lines[i + 4].strip())
                            if (
                                s1_f in ("cwd", "xor dx, dx")
                                and m_add_f
                                and m_st_fast
                                and s3_f == ("adc dx, 0" if m_add_f.group(1).lower() == "add" else "sbb dx, 0")
                                and (i + 5 >= n or not self._REG_WORD_RE['dx'].search(lines[i + 5]))
                            ):
                                var_lhs = m_ld_fast.group(1)
                                var_dst = m_st_fast.group(1)
                                is_add = m_add_f.group(1).lower() == "add"
                                c_val = m_add_f.group(2)
                                ax_live_next = (
                                    i + 5 < n
                                    and (
                                        bool(self._REG_WORD_RE['ax'].search(lines[i + 5]))
                                        or lines[i + 5].strip().startswith(('.cmp_', '.cond_'))
                                    )
                                )
                                if var_lhs == var_dst and not ax_live_next and not c_val.startswith('['):
                                    if c_val == "1":
                                        op_ins = "inc" if is_add else "dec"
                                        new_lines.append(f"{indent}{op_ins} word [{var_lhs}]")
                                    else:
                                        op_ins = "add" if is_add else "sub"
                                        new_lines.append(f"{indent}{op_ins} word [{var_lhs}], {c_val}")
                                else:
                                    new_lines.append(f"{indent}mov ax, [{var_lhs}]")
                                    if c_val == "1":
                                        op_ins = "inc" if is_add else "dec"
                                        new_lines.append(f"{indent}{op_ins} ax")
                                    else:
                                        op_ins = "add" if is_add else "sub"
                                        new_lines.append(f"{indent}{op_ins} ax, {c_val}")
                                    new_lines.append(f"{indent}mov [{var_dst}], ax")
                                changed = True
                                i += 5
                                continue

                    # Fold `mov ax, <src>; mov bx, ax; push bx` -> `mov bx, <src>; push bx`
                    if i + 2 < n and next_line.lower() == "mov bx, ax" and lines[i + 2].strip().lower() == "push bx":
                        m_ov_arg = self._RE_OV.match(curr)
                        if m_ov_arg and m_ov_arg.group(1).lower() == "ax":
                            arg_src = m_ov_arg.group(2).strip()
                            if (
                                not self._REG_WORD_RE['bx'].search(arg_src)
                                and self._reg_dead_after_call_arg(lines, i + 3, n, 'ax')
                            ):
                                new_lines.append(f"{indent}mov bx, {arg_src}")
                                changed = True
                                i += 2
                                continue

                    # Fold `mov bx, ax; push bx; [mov [var_other], ...]*; pop word [var_target]` -> `mov [var_target], ax`
                    if curr.lower() == "mov bx, ax" and next_line.lower() == "push bx":
                        pop_t_idx = -1
                        pop_t_var = ""
                        ax_arg_safe = True
                        for k in range(i + 2, min(i + 12, n)):
                            ks = lines[k].strip()
                            if not ks or ks.startswith(';'):
                                continue
                            if ks.endswith(':'):
                                ax_arg_safe = False
                                break
                            mp_t = self._RE_POP_VAR.match(ks)
                            if mp_t:
                                pop_t_idx = k
                                pop_t_var = mp_t.group(1)
                                break
                            if (
                                self._RE_BARRIER.search(ks)
                                or self._REG_WORD_RE['ax'].search(ks)
                                or not (self._RE_MOV_VAR_DIRECT.match(ks) or self._RE_MOV_BX.match(ks))
                            ):
                                ax_arg_safe = False
                                break
                        if ax_arg_safe and pop_t_idx != -1:
                            t_var_re = re.compile(r"\b" + re.escape(pop_t_var) + r"\b", re.IGNORECASE)
                            for k in range(i + 2, pop_t_idx):
                                if t_var_re.search(lines[k]):
                                    ax_arg_safe = False
                                    break
                            if ax_arg_safe and self._reg_dead_after_call_arg(lines, pop_t_idx + 1, n, 'bx'):
                                del lines[pop_t_idx]
                                n -= 1
                                new_lines.append(f"{indent}mov [{pop_t_var}], ax")
                                changed = True
                                i += 2
                                continue

                    # Dead `mov ax, si` immediately before `mov di, ...` + `<label>:` + `lodsb` + `stosb` + `or al, al` + `jnz <label>`
                    if curr.lower() == "mov ax, si" and i + 6 < n:
                        s1 = lines[i + 1].strip().lower()
                        s2 = lines[i + 2].strip()
                        s3 = lines[i + 3].strip().lower()
                        s4 = lines[i + 4].strip().lower()
                        s5 = lines[i + 5].strip().lower()
                        s6 = lines[i + 6].strip().lower()
                        if (
                            s1.startswith("mov di,")
                            and s2.endswith(":")
                            and s3 == "lodsb"
                            and s4 == "stosb"
                            and s5 in ("or al, al", "test al, al")
                            and s6 == f"jnz {s2[:-1].lower()}"
                        ):
                            changed = True
                            i += 1
                            continue

                    # Call parameter passing via push bx / pop word [var_...]
                    param_opt = self._try_optimize_param_passing(lines, i, n, indent)
                    if param_opt is not None:
                        rep_lines, consumed = param_opt
                        new_lines.extend(rep_lines)
                        changed = True
                        i += consumed
                        continue

                    # Intrinsic multi-arg register loading via push ax / pop <GPR>
                    ax_pp_opt = self._try_optimize_ax_push_pop(lines, i, n, indent)
                    if ax_pp_opt is not None:
                        rep_lines, consumed = ax_pp_opt
                        new_lines.extend(rep_lines)
                        changed = True
                        i += consumed
                        continue

                    # mov ax, [var_X] + mov reg, ax + pop ax -> mov reg, [var_X] + pop ax
                    if i + 2 < n and lines[i + 2].strip().lower() == "pop ax":
                        m_ax_ld = self._RE_MOV_AX_VAR.match(curr)
                        m_mv_rg = self._RE_MOV_REG.match(next_line)
                        if m_ax_ld and m_mv_rg and m_mv_rg.group(2).lower() == "ax":
                            dst_r = m_mv_rg.group(1).lower()
                            if dst_r in ("bx", "cx", "dx", "si", "di"):
                                new_lines.append(f"{indent}mov {dst_r}, [{m_ax_ld.group(1)}]")
                                changed = True
                                i += 2
                                continue

                    # Zero register idiom: mov reg, 0 -> xor reg, reg (ONLY when flags are not live!)
                    m_zero = self._RE_ZERO.match(curr)
                    if m_zero:
                        flags_live = False
                        for fk in range(i + 1, min(i + 6, n)):
                            fl_s = lines[fk].strip()
                            if not fl_s or fl_s.startswith(';'):
                                continue
                            if fl_s.endswith(':'):
                                break
                            if self._RE_FLAG_READER.match(fl_s):
                                flags_live = True
                                break
                            if self._RE_FLAG_CLOBBER.match(fl_s):
                                break
                        if not flags_live:
                            reg = m_zero.group(1).lower()
                            new_lines.append(f"{indent}xor {reg}, {reg}")
                            changed = True
                            i += 1
                            continue

                    if i + 1 < n and next_line[:4].lower() in ("mov ", "mov\t"):
                        # Consecutive register overwrite
                        m_ov1 = self._RE_OV.match(curr)
                        m_ov2 = self._RE_OV.match(next_line)
                        if m_ov1 and m_ov2 and m_ov1.group(1).lower() == m_ov2.group(1).lower():
                            reg = m_ov1.group(1).lower()
                            rhs2 = m_ov2.group(2)
                            reg_re = self._REG_WORD_RE.get(reg)
                            if not (reg_re and reg_re.search(rhs2)):
                                changed = True
                                i += 1
                                continue

                        # Redundant load then store: mov R, [MEM]; mov [MEM], R
                        m_load = self._RE_LOAD.match(curr)
                        if m_load:
                            m_store = self._RE_STORE.match(next_line)
                            if m_store and m_load.group(1).lower() == m_store.group(2).lower() and m_load.group(2) == m_store.group(1):
                                new_lines.append(lines[i])
                                changed = True
                                i += 2
                                continue

                        # Redundant store then load: mov [MEM], R; mov R, [MEM]
                        m_store = self._RE_STORE.match(curr)
                        if m_store:
                            m_load = self._RE_LOAD.match(next_line)
                            if m_load and m_store.group(2).lower() == m_load.group(1).lower() and m_store.group(1) == m_load.group(2):
                                new_lines.append(lines[i])
                                changed = True
                                i += 2
                                continue

                        # Redundant inverse register move: mov R1, R2; mov R2, R1
                        m_mov1 = self._RE_MOV_REG.match(curr)
                        if m_mov1:
                            m_mov2 = self._RE_MOV_REG.match(next_line)
                            if m_mov2:
                                r1, r2 = m_mov1.group(1).lower(), m_mov1.group(2).lower()
                                r3, r4 = m_mov2.group(1).lower(), m_mov2.group(2).lower()
                                if r1 == r4 and r2 == r3:
                                    new_lines.append(lines[i])
                                    changed = True
                                    i += 2
                                    continue

                    # Eliminate redundant `mov dx, IMM` when DX still holds the exact same IMM
                    m_dx_c = self._RE_MOV_DX_CONST.match(curr)
                    if m_dx_c:
                        dx_imm = int(m_dx_c.group(1), 0) & 0xFFFF
                        k = i + 1
                        steps_dx = 0
                        while k < n and steps_dx < 8:
                            kl = lines[k].strip()
                            if not kl or kl.startswith(';'):
                                k += 1
                                continue
                            if kl.endswith(':'):
                                break
                            kl_low = kl.lower()
                            if kl_low.startswith(('jmp ', 'call ', 'ret', 'iret', 'j', 'int ', 'loop')):
                                break
                            m_dx2 = self._RE_MOV_DX_CONST.match(kl)
                            if m_dx2:
                                if (int(m_dx2.group(1), 0) & 0xFFFF) == dx_imm:
                                    del lines[k]
                                    n -= 1
                                    changed = True
                                    continue
                                break
                            if self._REG_WORD_RE['dx'].search(kl) or self._RE_IMPLICIT_DX.search(kl):
                                # `out dx, al` / `out dx, ax` only reads DX without modifying it
                                if not kl_low.startswith('out dx,'):
                                    break
                            steps_dx += 1
                            k += 1

                    new_lines.append(lines[i])
                    i += 1
                    continue

                if prefix4 == "push":
                    next_line = lines[i + 1].strip() if i + 1 < n else ""
                    m_push = self._RE_PUSH.match(curr)
                    if m_push:
                        r_push_low = m_push.group(1).lower()

                        # 11-instruction 32-bit sequence for 16-bit var_X = var_X +/- C
                        if r_push_low == "bx" and i + 10 < n:
                            s1 = next_line.lower()
                            m_ld_ax = self._RE_MOV_AX_VAR.match(lines[i + 2].strip())
                            s3 = lines[i + 3].strip().lower()
                            s4 = lines[i + 4].strip()
                            m_c = self._RE_MOV_BX_CONST.match(s4)
                            c_val = m_c.group(1) if m_c else ("0" if self._RE_XOR_BX.match(s4) else None)
                            s5 = lines[i + 5].strip().lower()
                            s6 = lines[i + 6].strip().lower()
                            s7 = lines[i + 7].strip().lower()
                            s8 = lines[i + 8].strip().lower()
                            s9 = lines[i + 9].strip().lower()
                            m_st_ax = self._RE_MOV_VAR_AX.match(lines[i + 10].strip())
                            if (
                                s1 == "push cx"
                                and m_ld_ax
                                and s3 in ("cwd", "xor dx, dx")
                                and c_val is not None
                                and s5 == "xor cx, cx"
                                and s6 in ("add ax, bx", "sub ax, bx")
                                and s7 == ("adc dx, cx" if s6.startswith("add") else "sbb dx, cx")
                                and s8 == "pop cx"
                                and s9 == "pop bx"
                                and m_st_ax
                                and (i + 11 >= n or not self._REG_WORD_RE['dx'].search(lines[i + 11]))
                            ):
                                var_lhs = m_ld_ax.group(1)
                                var_dst = m_st_ax.group(1)
                                is_add = s6.startswith("add")
                                if var_lhs == var_dst:
                                    if c_val == "1":
                                        op_ins = "inc" if is_add else "dec"
                                        new_lines.append(f"{indent}{op_ins} word [{var_lhs}]")
                                    else:
                                        op_ins = "add" if is_add else "sub"
                                        new_lines.append(f"{indent}{op_ins} word [{var_lhs}], {c_val}")
                                    changed = True
                                    i += 11
                                    continue
                                else:
                                    new_lines.append(f"{indent}mov ax, [{var_lhs}]")
                                    if c_val == "1":
                                        op_ins = "inc" if is_add else "dec"
                                        new_lines.append(f"{indent}{op_ins} ax")
                                    else:
                                        op_ins = "add" if is_add else "sub"
                                        new_lines.append(f"{indent}{op_ins} ax, {c_val}")
                                    new_lines.append(f"{indent}mov [{var_dst}], ax")
                                    changed = True
                                    i += 11
                                    continue

                        # Empty Dual-Register Guard Elimination: push bx + push cx + <1..8 safe instrs> + pop cx + pop bx
                        if r_push_low == "bx" and next_line.lower() == "push cx":
                            pop_cx_idx = -1
                            dual_safe = True
                            ins_count = 0
                            for k in range(i + 2, min(i + 12, n - 1)):
                                kl = lines[k].strip()
                                if not kl or kl.startswith(';'):
                                    continue
                                if kl.endswith(':'):
                                    dual_safe = False
                                    break
                                if kl.lower() == "pop cx" and lines[k + 1].strip().lower() == "pop bx":
                                    pop_cx_idx = k
                                    break
                                ins_count += 1
                                if ins_count > 8 or self._RE_BARRIER.search(kl) or self._BX_CX_WORD_RE.search(kl):
                                    dual_safe = False
                                    break
                            if dual_safe and pop_cx_idx != -1:
                                changed = True
                                del lines[pop_cx_idx:pop_cx_idx + 2]
                                del lines[i:i + 2]
                                n -= 4
                                continue

                        # Immediate push/pop pair
                        if i + 1 < n:
                            m_pop = self._RE_POP.match(next_line)
                            if m_pop:
                                r_pop = m_pop.group(1).lower()
                                if r_push_low == r_pop:
                                    changed = True
                                    i += 2
                                    continue
                                if r_push_low not in ('es', 'ds') and r_pop not in ('es', 'ds'):
                                    new_lines.append(f"{indent}mov {r_pop}, {r_push_low}")
                                    changed = True
                                    i += 2
                                    continue

                        # Windowed non-interfering push/pop pair (up to 8 instructions)
                        reg_re = self._REG_WORD_RE.get(r_push_low)
                        pair_idx = -1
                        safe = True
                        ins_seen = 0
                        for k in range(i + 1, min(i + 12, n)):
                            k_line = lines[k].strip()
                            if not k_line or k_line.startswith(';'):
                                continue
                            if k_line.endswith(':'):
                                safe = False
                                break
                            m_pop_k = self._RE_POP_ANY.match(k_line)
                            if m_pop_k:
                                if m_pop_k.group(1).lower() == r_push_low:
                                    pair_idx = k
                                else:
                                    safe = False
                                break
                            ins_seen += 1
                            if ins_seen > 8 or self._RE_BARRIER.search(k_line) or (reg_re and reg_re.search(k_line)):
                                safe = False
                                break

                        if safe and pair_idx != -1:
                            changed = True
                            del lines[pair_idx]
                            del lines[i]
                            n -= 2
                            continue

                    new_lines.append(lines[i])
                    i += 1
                    continue

                if self._RE_DX_ONLY_WRITER.match(curr) and self._is_dead_dx_chain(lines, i, n):
                    changed = True
                    i += 1
                    continue

                if prefix4 in ("add ", "sub ", "or  ", "xor ", "shl ", "shr ") or curr[:3].lower() == "or ":
                    if prefix4 == "xor ":
                        if self._RE_XOR_BX.match(curr):
                            param_opt = self._try_optimize_param_passing(lines, i, n, indent)
                            if param_opt is not None:
                                rep_lines, consumed = param_opt
                                new_lines.extend(rep_lines)
                                changed = True
                                i += consumed
                                continue
                        if curr.lower() == "xor ax, ax":
                            k_sr = i + 1
                            while k_sr < n and (
                                not lines[k_sr].strip()
                                or lines[k_sr].strip().startswith(';')
                                or self._RE_MOV_SREG_AX.match(lines[k_sr].strip())
                            ):
                                k_sr += 1
                            if k_sr > i + 1 and k_sr < n and lines[k_sr].strip().lower() == "xor ax, ax":
                                del lines[k_sr]
                                n -= 1
                                changed = True
                                continue
                            ax_pp_opt = self._try_optimize_ax_push_pop(lines, i, n, indent)
                            if ax_pp_opt is not None:
                                rep_lines, consumed = ax_pp_opt
                                new_lines.extend(rep_lines)
                                changed = True
                                i += consumed
                                continue

                    # Neutral arithmetic/bitwise/shift operations
                    if self._RE_NOOP_MATH.match(curr):
                        changed = True
                        i += 1
                        continue

                    # Strength reduction: add/sub R, 1 -> inc/dec R
                    m_inc_dec = self._RE_INC_DEC.match(curr)
                    if m_inc_dec:
                        next_line = lines[i + 1].strip() if i + 1 < n else ""
                        if not self._RE_CARRY_READER.match(next_line):
                            op_word = "inc" if m_inc_dec.group(1).lower() == "add" else "dec"
                            reg = m_inc_dec.group(2).lower()
                            new_lines.append(f"{indent}{op_word} {reg}")
                            changed = True
                            i += 1
                            continue

                new_lines.append(lines[i])
                i += 1

            lines = new_lines

        return lines + tail

    def run(self, asm_lines: List[str]) -> List[str]:
        return self.optimize(asm_lines)
