# tensorlang/codegen/optimizer/jump_threading.py
import re
from typing import Dict, List, Optional, Tuple
from tensorlang.optimizer.base_pass import OptimizationPass


class JumpThreadingOptimizer(OptimizationPass):
    """
    Control-flow and jump-threading optimizer for compiler-emitted 16-bit x86 NASM assembly:
    - Rule 1: Fallthrough jump removal (`jmp L` followed by `L:`)
    - Rule 2: Branch-over-jump inversion (`<jcc> L1; jmp L2; L1:` -> `<inv_jcc> L2; L1:`)
    - Rule 3: Jump-to-jump threading (`L1: jmp L2` redirects jumps targeting `L1` to `L2`)
    - Rule 4: Dead/unreachable instruction removal immediately following an unconditional `jmp`
    """
    name = "codegen_jump_threading"

    _RE_JMP = re.compile(r"^jmp\s+(\.?[a-zA-Z0-9_]+)$", re.IGNORECASE)
    _RE_LBL = re.compile(r"^(\.?[a-zA-Z0-9_]+):$")
    _RE_JCC = re.compile(
        r"^(je|jne|jz|jnz|jl|jge|jg|jle|jb|jae|ja|jbe|jc|jnc|js|jns)\s+(\.?[a-zA-Z0-9_]+)$",
        re.IGNORECASE,
    )
    _RE_DIRECTIVE = re.compile(
        r"^(?:db|dw|dd|times|section|bits|org|\[|%)\b",
        re.IGNORECASE,
    )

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

    @staticmethod
    def _find_cutoff(asm_lines: List[str]) -> int:
        for idx, line in enumerate(asm_lines):
            s = line.strip()
            if s.startswith("; ========== БИБЛИОТЕЧНЫЕ ФУНКЦИИ") or s.startswith("; ========== СЕКЦИЯ ДАННЫХ"):
                return idx
        return len(asm_lines)

    @staticmethod
    def _scoped_key(cur_global: str, label: str) -> Tuple[str, str]:
        if label.startswith('.'):
            return (cur_global, label)
        return ('', label)

    def _build_jump_redirect_map(self, lines: List[str]) -> Dict[Tuple[str, str], Tuple[str, str]]:
        """
        Maps `(scope, L1) -> (target_scope, L2)` whenever `L1:` is immediately followed
        (allowing intervening comments, blanks, or alias labels) by `jmp L2`.
        """
        raw_map: Dict[Tuple[str, str], Tuple[str, str]] = {}
        cur_global = ""
        n = len(lines)

        for i in range(n):
            s = lines[i].strip()
            m_lbl = self._RE_LBL.match(s)
            if not m_lbl:
                continue
            lbl_name = m_lbl.group(1)
            if not lbl_name.startswith('.'):
                cur_global = lbl_name
            src_key = self._scoped_key(cur_global, lbl_name)

            # Look ahead past comments, blanks, or stacked labels for an immediate `jmp L2`
            scan_global = cur_global
            k = i + 1
            while k < n:
                kl = lines[k].strip()
                if not kl or kl.startswith(';'):
                    k += 1
                    continue
                m_next_lbl = self._RE_LBL.match(kl)
                if m_next_lbl:
                    nl = m_next_lbl.group(1)
                    if not nl.startswith('.'):
                        scan_global = nl
                    k += 1
                    continue
                m_jmp = self._RE_JMP.match(kl)
                if m_jmp:
                    target_lbl = m_jmp.group(1)
                    dst_key = self._scoped_key(scan_global, target_lbl)
                    if dst_key != src_key:
                        # Only redirect to a dot-label if it belongs to the same global scope
                        if not target_lbl.startswith('.') or dst_key[0] == src_key[0]:
                            raw_map[src_key] = dst_key
                break

        # Transitively resolve chains with cycle protection
        resolved: Dict[Tuple[str, str], Tuple[str, str]] = {}
        for k_src, k_dst in raw_map.items():
            seen = {k_src}
            curr = k_dst
            hops = 0
            while curr in raw_map and curr not in seen and hops < 16:
                nxt = raw_map[curr]
                # Do not thread into a dot-label of a different scope
                if nxt[1].startswith('.') and nxt[0] != k_src[0]:
                    break
                seen.add(curr)
                curr = nxt
                hops += 1
            if curr != k_src:
                resolved[k_src] = curr

        return resolved

    def optimize(self, asm_lines: List[str]) -> List[str]:
        cutoff = self._find_cutoff(asm_lines)
        lines = list(asm_lines[:cutoff])
        tail = list(asm_lines[cutoff:])

        changed = True
        iterations = 0
        max_iterations = 8

        while changed and iterations < max_iterations:
            changed = False
            iterations += 1

            redirect_map = self._build_jump_redirect_map(lines)
            new_lines: List[str] = []
            cur_global = ""
            i = 0
            n = len(lines)

            while i < n:
                raw_line = lines[i]
                curr = raw_line.strip()

                if not curr or curr.startswith(';'):
                    new_lines.append(raw_line)
                    i += 1
                    continue

                m_lbl = self._RE_LBL.match(curr)
                if m_lbl:
                    lbl_name = m_lbl.group(1)
                    if not lbl_name.startswith('.'):
                        cur_global = lbl_name
                    new_lines.append(raw_line)
                    i += 1
                    continue

                indent = raw_line[:len(raw_line) - len(curr)]

                # Unconditional jump: Rule 3 (Jump-to-Jump Threading), Rule 1 (Fallthrough), Rule 4 (Unreachable code)
                m_jmp = self._RE_JMP.match(curr)
                if m_jmp:
                    target_lbl = m_jmp.group(1)
                    t_key = self._scoped_key(cur_global, target_lbl)

                    # Rule 3: Thread jump target if `target_lbl` jumps straight to another label
                    if t_key in redirect_map:
                        new_target = redirect_map[t_key][1]
                        if new_target != target_lbl:
                            target_lbl = new_target
                            t_key = self._scoped_key(cur_global, target_lbl)
                            raw_line = f"{indent}jmp {target_lbl}"
                            curr = raw_line.strip()
                            changed = True

                    # Rule 1: Fallthrough jump removal (`jmp L` followed by `L:`)
                    k = i + 1
                    scan_global = cur_global
                    redundant = False
                    while k < n:
                        kl = lines[k].strip()
                        if not kl or kl.startswith(';'):
                            k += 1
                            continue
                        m_next_lbl = self._RE_LBL.match(kl)
                        if m_next_lbl:
                            nl = m_next_lbl.group(1)
                            if not nl.startswith('.'):
                                scan_global = nl
                            if self._scoped_key(scan_global, nl) == t_key:
                                redundant = True
                                break
                            k += 1
                            continue
                        break

                    if redundant:
                        changed = True
                        i += 1
                        continue

                    new_lines.append(raw_line)
                    i += 1

                    # Rule 4: Remove unreachable instructions immediately after unconditional `jmp`
                    while i < n:
                        nxt_s = lines[i].strip()
                        if (
                            not nxt_s
                            or nxt_s.startswith(';')
                            or nxt_s.endswith(':')
                            or self._RE_DIRECTIVE.match(nxt_s)
                        ):
                            break
                        changed = True
                        i += 1
                    continue

                # Conditional jump: Rule 2 (Branch-Over-Jump Inversion) & Rule 3 (Jump-to-Jump Threading)
                if curr[0].lower() == 'j':
                    m_jcc = self._RE_JCC.match(curr)
                    if m_jcc:
                        jcc_op = m_jcc.group(1).lower()
                        target_lbl = m_jcc.group(2)
                        t_key = self._scoped_key(cur_global, target_lbl)

                        # Rule 2: <jcc> L1; jmp L2; L1: -> <inverted_jcc> L2; L1:
                        if i + 2 < n:
                            m_jmp_next = self._RE_JMP.match(lines[i + 1].strip())
                            m_lbl_after = self._RE_LBL.match(lines[i + 2].strip())
                            if m_jmp_next and m_lbl_after:
                                lbl_after = m_lbl_after.group(1)
                                after_global = cur_global if lbl_after.startswith('.') else lbl_after
                                if self._scoped_key(after_global, lbl_after) == t_key:
                                    target_b = m_jmp_next.group(1)
                                    if not target_b.startswith(("for_step_", "for_end_")):
                                        b_key = self._scoped_key(cur_global, target_b)
                                        if b_key in redirect_map:
                                            target_b = redirect_map[b_key][1]
                                        inv_op = self._JCC_INVERT[jcc_op]
                                        new_lines.append(f"{indent}{inv_op} {target_b}")
                                        changed = True
                                        i += 2
                                        continue

                        # Rule 3: Thread conditional jump target
                        if t_key in redirect_map:
                            new_target = redirect_map[t_key][1]
                            if new_target != target_lbl:
                                new_lines.append(f"{indent}{jcc_op} {new_target}")
                                changed = True
                                i += 1
                                continue

                new_lines.append(raw_line)
                i += 1

            lines = new_lines

        return lines + tail

    def run(self, asm_lines: List[str]) -> List[str]:
        return self.optimize(asm_lines)
