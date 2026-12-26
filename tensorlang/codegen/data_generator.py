# tensorlang/codegen/data_generator.py
import math
import re
from typing import Dict, List, Optional, Tuple
from .base_generator import BaseGenerator
from .string_generator import normalize_temp_str_name


class DataGenerator(BaseGenerator):
    _UNSIGNED_TYPES = frozenset({
        'u8', 'u16', 'u32', 'uint8', 'uint16', 'uint32', 'uint', 'word', 'byte',
    })
    _RE_EXTRA_ZERO_TIMES = re.compile(
        r'^([a-zA-Z_][a-zA-Z0-9_]*)\s*:?\s+times\s+(\d+)\s+(db|dw|dd)\s+0\s*(?:;.*)?$',
        re.IGNORECASE,
    )
    _RES_DIRECTIVE = {'db': 'resb', 'dw': 'resw', 'dd': 'resd'}

    _RE_VAR_REF = re.compile(r'\bvar_\d+\b')
    _RE_JUMP_INST = re.compile(
        r'^(?:jmp|je|jne|jz|jnz|jl|jle|jg|jge|jb|jbe|ja|jae|js|jns|jp|jnp|jo|jno|loop|loope|loopne)\s+([A-Za-z0-9_.$]+)$'
    )
    _RE_DIRECT_CALL = re.compile(r'^call\s+(user_func_[A-Za-z0-9_]+)$')
    _EXCEPTION_PARENTS = frozenset({
        'Exception', 'BaseException', 'ValueError', 'RuntimeError',
        'IndexError', 'ZeroDivisionError', 'KeyError', 'TypeError',
    })

    def _only_exception_classes(self) -> bool:
        classes = getattr(self.parent, 'classes', None) or {}
        if not classes:
            return False
        return all(
            isinstance(info, dict) and info.get('parent') in self._EXCEPTION_PARENTS
            for info in classes.values()
        )

    def _propagate_pointer_lifetimes(
        self,
        asm_lines: List[str],
        candidate_labels: List[str],
        fn_ranges: Dict[str, Tuple[int, int]],
        call_sites: Dict[str, List[Tuple[int, str]]],
        all_var_fns: Dict[str, set],
        all_var_occ_in_fn: Dict[Tuple[str, str], List[int]],
        top_reads: set,
        var_occ: Dict[str, List[int]],
        var_fns: Dict[str, set],
        escaped: set,
    ) -> None:
        """Extend buffer liveness across pointer-argument calls and detect escaping pointers."""
        fn_reads_word: Dict[str, set] = {}
        ptr_flows_to: Dict[str, set] = {}
        ptr_returns: set = set()

        for fn, (f0, f1) in fn_ranges.items():
            for idx in range(f0, f1 + 1):
                s = asm_lines[idx].split(';', 1)[0].strip()
                if not s:
                    continue
                is_pure_write = bool(
                    re.match(r'^(?:mov\s+(?:word\s+)?\[var_\d+\],|pop\s+(?:word\s+)?\[var_\d+\]$)', s)
                )
                mr = re.match(r'^mov\s+(ax|bx|cx|dx|si|di),\s*\[(var_\d+)\]$', s)
                if mr:
                    reg, vp = mr.group(1), mr.group(2)
                    fn_reads_word.setdefault(vp, set()).add(fn)
                    if reg == 'ax' and idx + 1 <= f1:
                        nxt_r = asm_lines[idx + 1].split(';', 1)[0].strip()
                        if nxt_r == 'ret' or (nxt_r.startswith('jmp ') and nxt_r.endswith('_exit')):
                            ptr_returns.add(vp)
                    for k in range(idx + 1, min(f1 + 1, idx + 4)):
                        sk = asm_lines[k].split(';', 1)[0].strip()
                        if sk == f"mov ax, {reg}":
                            ptr_returns.add(vp)
                        mq = re.match(rf'^mov\s+(?:word\s+)?\[(var_\d+)\],\s*{reg}$', sk)
                        if mq:
                            ptr_flows_to.setdefault(vp, set()).add(mq.group(1))
                elif not is_pure_write:
                    for vp in self._RE_VAR_REF.findall(s):
                        if f"[{vp}]" in s:
                            fn_reads_word.setdefault(vp, set()).add(fn)

        esc_ptr_vars = set(ptr_returns) | top_reads
        for vp, rfns in fn_reads_word.items():
            if len(rfns) > 1:
                esc_ptr_vars.add(vp)
        chg_ptr = True
        while chg_ptr:
            chg_ptr = False
            for vp, qs in ptr_flows_to.items():
                if vp not in esc_ptr_vars and any(q in esc_ptr_vars for q in qs):
                    esc_ptr_vars.add(vp)
                    chg_ptr = True

        for v in candidate_labels:
            if len(var_fns[v]) != 1 or '<TOP>' in var_fns[v] or not var_occ[v]:
                continue
            fn = next(iter(var_fns[v]))
            f0, f1 = fn_ranges[fn]
            for idx in list(var_occ[v]):
                s = asm_lines[idx].split(';', 1)[0].strip()
                if s == f"mov di, {v}":
                    if idx + 1 <= f1:
                        nxt_di = asm_lines[idx + 1].split(';', 1)[0].strip()
                        if (
                            nxt_di in ('push di', 'mov ax, di')
                            or re.match(r'^mov\s+(?:word\s+)?\[var_\d+\],\s*di$', nxt_di)
                        ):
                            escaped.add(v)
                    continue
                if s == f"mov si, {v}":
                    for k in range(idx + 1, min(f1 + 1, idx + 4)):
                        sk = asm_lines[k].split(';', 1)[0].strip()
                        if sk == 'mov ax, si':
                            escaped.add(v)
                            break
                        ms = re.match(r'^mov\s+(?:word\s+)?\[(var_\d+)\],\s*si$', sk)
                        if ms:
                            vt = ms.group(1)
                            if all_var_fns.get(vt, set()) == {fn}:
                                var_occ[v].extend(all_var_occ_in_fn[(fn, vt)])
                            else:
                                escaped.add(v)
                            break
                        if sk == 'push si':
                            matched_pop = None
                            saw_call = False
                            for kp in range(k + 1, f1 + 1):
                                sp_ln = asm_lines[kp].split(';', 1)[0].strip()
                                if self._RE_DIRECT_CALL.match(sp_ln):
                                    saw_call = True
                                if sp_ln == 'pop si' and not saw_call:
                                    matched_pop = kp
                                    break
                            if matched_pop is not None:
                                var_occ[v].append(matched_pop)
                            else:
                                escaped.add(v)
                            break
                        if sk.startswith('call '):
                            break
                    continue
                mw = re.match(rf'^mov\s+word\s+\[(var_\d+)\],\s*{v}$', s)
                if mw:
                    vp = mw.group(1)
                    if vp in esc_ptr_vars or fn in fn_reads_word.get(vp, set()):
                        escaped.add(v)
                    else:
                        target_readers = fn_reads_word.get(vp, set())
                        matched_c = None
                        for c_idx, callee in call_sites[fn]:
                            if c_idx > idx and (callee in target_readers or not target_readers):
                                matched_c = c_idx
                                break
                        if matched_c is None:
                            escaped.add(v)
                        else:
                            var_occ[v].append(matched_c)
                else:
                    escaped.add(v)

    def _color_disjoint_local_string_buffers(self, candidate_labels: List[str]) -> List[List[str]]:
        """Group non-escaping 128-byte local string buffers with disjoint lifetimes into shared slots."""
        if len(candidate_labels) < 2:
            return [[v] for v in candidate_labels]
        if getattr(self.parent, 'is_kernel', False) or getattr(self.parent, 'custom_org', None) is not None:
            return [[v] for v in candidate_labels]
        if getattr(self.parent, 'auto_irq_vectors', None):
            return [[v] for v in candidate_labels]

        asm_lines = getattr(self.parent, 'asm_code', None) or []
        if not asm_lines:
            return [[v] for v in candidate_labels]

        cand_set = set(candidate_labels)
        fn_ranges: Dict[str, Tuple[int, int]] = {}
        labels: Dict[str, int] = {}
        cur_fn: Optional[str] = None
        fn_start = 0

        for idx, raw_ln in enumerate(asm_lines):
            s = raw_ln.split(';', 1)[0].strip()
            if not s:
                continue
            if s.startswith('isr_stub_') or 'irq_install' in s:
                return [[v] for v in candidate_labels]
            if s.endswith(':'):
                lbl = s[:-1].strip()
                labels[lbl] = idx
                if lbl.startswith('user_func_') and not lbl.endswith('_fptr') and not lbl.endswith('_exit'):
                    cur_fn = lbl
                    fn_start = idx
                elif cur_fn and lbl == f"{cur_fn}_exit":
                    fn_ranges[cur_fn] = (fn_start, idx)
                    cur_fn = None

        if not fn_ranges:
            return [[v] for v in candidate_labels]

        back_edges: Dict[str, List[Tuple[int, int]]] = {fn: [] for fn in fn_ranges}
        callees: Dict[str, set] = {fn: set() for fn in fn_ranges}
        call_sites: Dict[str, List[Tuple[int, str]]] = {fn: [] for fn in fn_ranges}
        has_indirect_or_try: Dict[str, bool] = {fn: False for fn in fn_ranges}
        all_var_fns: Dict[str, set] = {}
        all_var_occ_in_fn: Dict[Tuple[str, str], List[int]] = {}
        var_occ: Dict[str, List[int]] = {v: [] for v in candidate_labels}
        var_fns: Dict[str, set] = {v: set() for v in candidate_labels}
        escaped: set = set()
        fn_line_set = set()

        for fn, (f0, f1) in fn_ranges.items():
            fn_line_set.update(range(f0, f1 + 1))
            for idx in range(f0, f1 + 1):
                s = asm_lines[idx].split(';', 1)[0].strip()
                if not s:
                    continue
                if 'exc_handler_stack' in s:
                    has_indirect_or_try[fn] = True
                mj = self._RE_JUMP_INST.match(s)
                if mj and mj.group(1) in labels:
                    tgt = labels[mj.group(1)]
                    if f0 <= tgt <= idx:
                        back_edges[fn].append((tgt, idx))
                mc = self._RE_DIRECT_CALL.match(s)
                if mc:
                    callees[fn].add(mc.group(1))
                    call_sites[fn].append((idx, mc.group(1)))
                elif s.startswith('call '):
                    target_sym = s[5:].strip()
                    if target_sym.startswith('[') or target_sym.startswith('word') or target_sym in (
                        'ax', 'bx', 'cx', 'dx', 'si', 'di', 'bp'
                    ):
                        has_indirect_or_try[fn] = True
                        escaped.update(
                            v for v in self._RE_VAR_REF.findall(s) if v in cand_set
                        )
                for v in self._RE_VAR_REF.findall(s):
                    all_var_fns.setdefault(v, set()).add(fn)
                    all_var_occ_in_fn.setdefault((fn, v), []).append(idx)
                    if v in cand_set:
                        var_occ[v].append(idx)
                        var_fns[v].add(fn)

        top_reads: set = set()
        for idx, raw_ln in enumerate(asm_lines):
            if idx in fn_line_set:
                continue
            s_top = raw_ln.split(';', 1)[0].strip()
            if not s_top:
                continue
            m_top_wr = re.match(r'^mov\s+word\s+\[(var_\d+)\],\s*(.+)$', s_top)
            written_top = m_top_wr.group(1) if m_top_wr else None
            for v in self._RE_VAR_REF.findall(s_top):
                all_var_fns.setdefault(v, set()).add('<TOP>')
                if v != written_top:
                    top_reads.add(v)
                if v in cand_set:
                    var_fns[v].add('<TOP>')

        # If any function uses an indirect call (e.g. vtable / fptr), skip inter-function sharing conservatively
        for f0, f1 in fn_ranges.values():
            for i in range(f0, f1 + 1):
                s_ic = asm_lines[i].split(';', 1)[0].strip()
                if (
                    (s_ic.startswith('call ') and s_ic[5:].strip() in ('ax', 'bx', 'cx', 'dx', 'si', 'di', 'bp'))
                    or s_ic.startswith('call word [')
                    or s_ic.startswith('call [')
                ):
                    return [[v] for v in candidate_labels]

        reaches: Dict[str, set] = {fn: set(cs) for fn, cs in callees.items()}
        changed = True
        while changed:
            changed = False
            for fn in list(reaches):
                nr = set(reaches[fn])
                for c in list(reaches[fn]):
                    nr |= reaches.get(c, set())
                if len(nr) > len(reaches[fn]):
                    reaches[fn] = nr
                    changed = True

        self._propagate_pointer_lifetimes(
            asm_lines, candidate_labels, fn_ranges, call_sites,
            all_var_fns, all_var_occ_in_fn, top_reads, var_occ, var_fns, escaped,
        )

        intervals: Dict[str, Tuple[str, int, int]] = {}
        live_callees: Dict[str, set] = {}
        uncolored: List[str] = []

        for v in candidate_labels:
            if len(var_fns[v]) != 1 or '<TOP>' in var_fns[v] or v in escaped or not var_occ[v]:
                uncolored.append(v)
                continue
            fn = next(iter(var_fns[v]))
            if fn in reaches.get(fn, set()):
                uncolored.append(v)
                continue
            f0, f1 = fn_ranges[fn]
            if has_indirect_or_try[fn]:
                lo, hi = f0, f1
            else:
                lo, hi = min(var_occ[v]), max(var_occ[v])
                chg = True
                while chg:
                    chg = False
                    for b0, b1 in back_edges[fn]:
                        if b0 <= hi and b1 >= lo and (b0 < lo or b1 > hi):
                            lo, hi = min(lo, b0), max(hi, b1)
                            chg = True
            intervals[v] = (fn, lo, hi)
            lc = set()
            for c_idx, callee in call_sites[fn]:
                if lo <= c_idx <= hi:
                    lc.add(callee)
                    lc |= reaches.get(callee, set())
            live_callees[v] = lc

        slots: List[List[str]] = [[v] for v in uncolored]
        colored_slots: List[List[str]] = []
        for v in candidate_labels:
            if v not in intervals:
                continue
            fn_v, lv, hv = intervals[v]
            lc_v = live_callees[v]
            placed = False
            for group in colored_slots:
                ok = True
                for u in group:
                    fn_u, lu, hu = intervals[u]
                    if fn_v == fn_u:
                        if not (hv < lu or hu < lv):
                            ok = False
                            break
                    elif (fn_u in lc_v) or (fn_v in live_callees[u]):
                        ok = False
                        break
                if ok:
                    group.append(v)
                    placed = True
                    break
            if not placed:
                colored_slots.append([v])
        slots.extend(colored_slots)
        return slots

    def __init__(self, parent):
        super().__init__(parent)
        self.string_pool = {}
        self.object_instances = []
        self.added_labels = set()
        self._str_buffer_explicitly_needed = False
        self._obj_pool_needed = False
        self._obj_instantiation_count = 0

    TYPOGRAPHY_MAP = {
        '—': ord('-'),
        '–': ord('-'),
        '“': ord('"'),
        '”': ord('"'),
        '„': ord('"'),
        '«': ord('"'),
        '»': ord('"'),
        '…': ord('.'),
        '•': 0xF9,
        '·': 0xFA,
        '→': ord('>'),
        '←': ord('<'),
        '↑': ord('^'),
        '↓': ord('v'),
        '₽': ord('P'),
        '×': ord('x'),
        '№': 0xFC,
        '€': 0xFD,
        '\u00A0': 0x20,
    }

    @staticmethod
    def process_escapes(s: str) -> List[int]:
        result = []
        i = 0
        while i < len(s):
            if s[i] == '\\' and i + 1 < len(s):
                if s[i + 1] == 'n':
                    result.extend([0x0D, 0x0A])
                elif s[i + 1] == 't':
                    result.extend([0x20, 0x20, 0x20, 0x20])
                elif s[i + 1] == 'x' and i + 3 < len(s):
                    hex_str = s[i + 2:i + 4]
                    try:
                        result.append(int(hex_str, 16))
                    except ValueError:
                        result.extend([ord('\\'), ord('x')] + [ord(c) for c in hex_str])
                    i += 4
                    continue
                elif s[i + 1] in ('\\', '"', "'"):
                    result.append(ord(s[i + 1]))
                elif s[i + 1] == 'r':
                    result.append(0x0D)
                else:
                    result.append(ord('\\'))
                    ch_esc = s[i + 1]
                    if ch_esc in DataGenerator.TYPOGRAPHY_MAP:
                        result.append(DataGenerator.TYPOGRAPHY_MAP[ch_esc])
                    else:
                        try:
                            result.append(ch_esc.encode('cp866')[0])
                        except Exception:
                            result.append(ord('?'))
                i += 2
            else:
                ch = s[i]
                if ch == '\n':
                    result.extend([0x0D, 0x0A])
                elif ch == '\t':
                    result.extend([0x20, 0x20, 0x20, 0x20])
                elif ch in DataGenerator.TYPOGRAPHY_MAP:
                    result.append(DataGenerator.TYPOGRAPHY_MAP[ch])
                elif 0xE000 <= ord(ch) <= 0xE0FF:
                    result.append(ord(ch) - 0xE000)
                else:
                    try:
                        char_bytes = ch.encode('cp866')
                        result.append(char_bytes[0])
                    except UnicodeEncodeError:
                        result.append(ord('?'))
                i += 1
        return result

    def require_str_buffer(self):
        self._str_buffer_explicitly_needed = True

    def require_obj_pool(self):
        self._obj_pool_needed = True
        self._obj_instantiation_count += 1

    def add_object_instance(self, class_name: str, size: int = 64) -> str:
        label = f"obj_inst_{len(self.object_instances)}"
        self.object_instances.append((label, class_name, size))
        return label

    def add_string(self, string: str) -> str:
        if string in self.string_pool:
            return self.string_pool[string][0]
        label = f"str_{self.parent.string_counter}"
        self.parent.string_counter += 1
        self.string_pool[string] = (label, self.process_escapes(string))
        self.parent.strings.append(string)
        return label

    def get_variable(self, name: str, var_type: str = None, size: int = 1) -> Dict:
        name = normalize_temp_str_name(name)
        is_unsigned = False
        vt_low = str(var_type).strip().lower() if var_type else ''
        if vt_low in self._UNSIGNED_TYPES:
            is_unsigned = True
            if vt_low in ('u8', 'uint8', 'byte'):
                size = max(size, 1)
            elif vt_low in ('u32', 'uint32'):
                size = max(size, 4)
            else:
                size = max(size, 2)
            var_type = 'number'
        if var_type == 'float':
            size = 4
        if var_type == 'complex':
            size = 8
        if var_type == 'bool':
            size = 2
        if var_type and str(var_type).startswith('object:'):
            size = 2

        actual_name = name
        curr_func = getattr(self.parent, 'current_function', None)
        if curr_func and not name.startswith(('__closure_', '__fptr_arg_', '__clsattr_')):
            local_name = f"{curr_func}_{name}"
            func_params = getattr(self.parent, 'user_functions', {}).get(curr_func, ())
            if name in func_params or local_name in self.parent.variables or name not in self.parent.variables:
                actual_name = local_name

        sem = getattr(self.parent, 'semantic_analyzer', None)
        sem_unsigned = getattr(sem, 'unsigned_vars', set()) if sem else set()
        parent_unsigned = getattr(self.parent, 'unsigned_vars', set())
        if actual_name in parent_unsigned or actual_name in sem_unsigned or (not curr_func and (name in parent_unsigned or name in sem_unsigned)):
            is_unsigned = True
            u_type_map = getattr(self.parent, 'unsigned_var_types', {})
            u_ann = u_type_map.get(actual_name) or (u_type_map.get(name) if not curr_func else None)
            if u_ann in ('u32', 'uint32'):
                size = max(size, 4)
            elif u_ann in ('u16', 'uint16', 'word', 'uint'):
                size = max(size, 2)

        if curr_func and (var_type in ('number', 'unknown', None)):
            clean = name[len(curr_func) + 1:] if name.startswith(f"{curr_func}_") else name
            inferred_param_type = None
            if sem and curr_func in sem.param_types:
                inferred_param_type = sem.param_types[curr_func].get(clean)
            if inferred_param_type and str(inferred_param_type).lower() in self._UNSIGNED_TYPES:
                is_unsigned = True
                size = max(size, 2)
            elif inferred_param_type == 'str_ptr':
                var_type = 'str_ptr'
                size = 2
            elif inferred_param_type == 'complex':
                var_type = 'complex'
                size = 8
            elif inferred_param_type == 'float':
                var_type = 'float'
                size = 4
            elif inferred_param_type is None and not is_unsigned and (
                clean in ('name', 'line_str', 'str_val', 'txt', 'text', 'str')
                or clean.endswith('_str')
                or clean.startswith('str_')
            ):
                var_type = 'str_ptr'
                size = 2

        if actual_name not in self.parent.variables:
            self.parent.variables[actual_name] = {
                'id': self.parent.var_counter,
                'type': var_type if var_type else 'unknown',
                'size': size,
                'ever_string': (var_type == 'string'),
                **({'unsigned': True} if is_unsigned else {}),
            }
            self.parent.var_counter += 1
        else:
            var_info = self.parent.variables[actual_name]
            if is_unsigned:
                var_info['unsigned'] = True
            if var_type == 'string':
                var_info['ever_string'] = True
                var_info['type'] = 'string'
            elif var_type == 'str_ptr' and var_info['type'] in ('unknown', 'number'):
                var_info['type'] = 'str_ptr'
                var_info['size'] = 2
            elif var_type == 'float' and var_info['type'] in ('unknown', 'number', 'int'):
                var_info['type'] = 'float'
                var_info['size'] = 4
            elif var_type == 'complex' and var_info['type'] in ('unknown', 'number', 'int', 'float'):
                var_info['type'] = 'complex'
                var_info['size'] = 8

            if var_type == 'array' and var_info['type'] == 'unknown':
                var_info['type'] = 'array'
                var_info['element_type'] = 'string'
                var_info['element_size'] = 64
                var_info['length'] = 16
                var_info['label'] = f"var_{var_info['id']}"
            elif var_type and var_info['type'] == 'unknown':
                var_info['type'] = var_type

            if size > var_info.get('size', 1):
                var_info['size'] = size

        return self.parent.variables[actual_name]

    def _resolve_collection_var_name(self, name: str) -> str:
        curr_func = getattr(self.parent, 'current_function', None)
        if curr_func and not name.startswith(('__closure_', '__fptr_arg_', '__clsattr_', f"{curr_func}_")):
            local_name = f"{curr_func}_{name}"
            func_params = getattr(self.parent, 'user_functions', {}).get(curr_func, ())
            if name in func_params or local_name in self.parent.variables or name not in self.parent.variables:
                return local_name
        return name

    def _is_shared_var_info(self, actual_name: str) -> bool:
        if actual_name not in self.parent.variables:
            return False
        target = self.parent.variables[actual_name]
        return any(k != actual_name and v is target for k, v in self.parent.variables.items())

    def _add_sequence_var(self, name: str, seq_type: str, length: int, element_type: str = 'number', element_size: int = 2) -> Dict:
        actual_name = self._resolve_collection_var_name(name)
        if seq_type in ('tuple', 'frozenset'):
            capacity = max(1, length)
        else:
            capacity = max(24, length + 8) if element_size >= 64 else max(64, length + 16)
        if actual_name not in self.parent.variables or self._is_shared_var_info(actual_name):
            var_id = self.parent.var_counter
            self.parent.var_counter += 1
            self.parent.variables[actual_name] = {
                'id': var_id,
                'type': seq_type,
                'element_type': element_type,
                'length': length,
                'capacity': capacity,
                'element_size': element_size,
                'label': f"var_{var_id}"
            }
            self.parent.debug.add_variable(actual_name, f'{seq_type}[{length}] of {element_type}', 0, self.parent.current_scope)
        else:
            var_info = self.parent.variables[actual_name]
            var_info['type'] = seq_type
            var_info['element_type'] = element_type
            var_info['length'] = length
            var_info['capacity'] = max(capacity, var_info.get('capacity', 0))
            if element_size > var_info.get('element_size', 0):
                var_info['element_size'] = element_size
            else:
                var_info['element_size'] = element_size
            if 'label' not in var_info:
                var_info['label'] = f"var_{var_info['id']}"
        return self.parent.variables[actual_name]

    def add_array(self, name: str, length: int, element_type: str = 'number', element_size: int = 2) -> Dict:
        return self._add_sequence_var(name, 'array', length, element_type, element_size)

    def add_tuple(self, name: str, length: int, element_type: str = 'number', element_size: int = 2) -> Dict:
        actual_name = self._resolve_collection_var_name(name)
        self.parent.tuples.add(name)
        self.parent.tuples.add(actual_name)
        return self._add_sequence_var(name, 'tuple', length, element_type, element_size)

    def add_set(self, name: str, length: int, element_type: str = 'number', element_size: int = 2) -> Dict:
        actual_name = self._resolve_collection_var_name(name)
        self.parent.sets.add(name)
        self.parent.sets.add(actual_name)
        return self._add_sequence_var(name, 'set', length, element_type, element_size)

    def add_frozenset(self, name: str, length: int, element_type: str = 'number', element_size: int = 2) -> Dict:
        actual_name = self._resolve_collection_var_name(name)
        self.parent.frozensets.add(name)
        self.parent.frozensets.add(actual_name)
        return self._add_sequence_var(name, 'frozenset', length, element_type, element_size)

    def add_range(self, name: str, start=0, stop=0, step=1, is_dynamic: bool = False) -> Dict:
        actual_name = self._resolve_collection_var_name(name)
        self.parent.ranges[name] = (start, stop, step)
        self.parent.ranges[actual_name] = (start, stop, step)
        if actual_name not in self.parent.variables or self._is_shared_var_info(actual_name):
            var_id = self.parent.var_counter
            self.parent.var_counter += 1
            self.parent.variables[actual_name] = {
                'id': var_id,
                'type': 'range',
                'start': start,
                'stop': stop,
                'step': step,
                'is_dynamic': is_dynamic,
                'size': 6,
                'label': f"var_{var_id}"
            }
            self.parent.debug.add_variable(actual_name, f'range({start}, {stop}, {step})', 0, self.parent.current_scope)
        else:
            var_info = self.parent.variables[actual_name]
            var_info.update({
                'type': 'range',
                'start': start,
                'stop': stop,
                'step': step,
                'is_dynamic': is_dynamic,
                'size': 6,
            })
            if 'label' not in var_info:
                var_info['label'] = f"var_{var_info['id']}"
        return self.parent.variables[actual_name]

    def add_dict(self, name: str, count: int, capacity: int = 16, key_type: str = 'string', key_size: int = 64, value_type: str = 'number', value_size: int = 2) -> Dict:
        actual_name = self._resolve_collection_var_name(name)
        val_offset = 4 + capacity * key_size
        if actual_name not in self.parent.variables or self._is_shared_var_info(actual_name):
            var_id = self.parent.var_counter
            self.parent.var_counter += 1
            self.parent.variables[actual_name] = {
                'id': var_id,
                'type': 'dict',
                'count': count,
                'capacity': capacity,
                'key_type': key_type,
                'key_size': key_size,
                'value_type': value_type,
                'value_size': value_size,
                'val_offset': val_offset,
                'label': f"var_{var_id}"
            }
            self.parent.debug.add_variable(actual_name, f'dict[{capacity}]', 0, self.parent.current_scope)
        else:
            var_info = self.parent.variables[actual_name]
            var_info.update({
                'type': 'dict',
                'count': count,
                'capacity': capacity,
                'key_type': key_type,
                'key_size': key_size,
                'value_type': value_type,
                'value_size': value_size,
                'val_offset': val_offset,
            })
            if 'label' not in var_info:
                var_info['label'] = f"var_{var_info['id']}"
        return self.parent.variables[actual_name]

    def generate_data_and_bss_sections(
        self,
        single_section: bool = False,
        extra_data_lines: Optional[List[str]] = None,
        extra_bss_lines: Optional[List[str]] = None,
    ) -> Tuple[List[str], List[str]]:
        data_lines: List[str] = []
        bss_lines: List[str] = []
        is_boot_org = getattr(self.parent, 'custom_org', None) is not None
        ram_vars_base = getattr(self.parent, 'ram_vars_base', None)
        use_ram_equ = bool(is_boot_org and ram_vars_base is not None)
        ram_cursor = [ram_vars_base & 0xFFFF] if use_ram_equ else [0]

        def _alloc_ram_equ(lbl: str, byte_count: int, comment: str = ""):
            addr = ram_cursor[0] & 0xFFFF
            ram_cursor[0] = (addr + max(1, byte_count)) & 0xFFFF
            sfx = f" ; {comment}" if comment else ""
            data_lines.append(f"{lbl} equ {hex(addr)}{sfx}")

        def add_zero_bytes(lbl: str, count: int = 1, colon: bool = False, comment: str = ""):
            if use_ram_equ:
                _alloc_ram_equ(lbl, count, comment)
                return
            sfx = f" ; {comment}" if comment else ""
            sep = ": " if colon else " "
            if single_section:
                if count == 1:
                    bss_lines.append(f"{lbl}{sep}db 0{sfx}")
                else:
                    bss_lines.append(f"{lbl}{sep}times {count} db 0{sfx}")
            else:
                bss_lines.append(f"{lbl}{sep}resb {count}{sfx}")

        def add_zero_words(lbl: str, count: int = 1, colon: bool = False, comment: str = ""):
            if use_ram_equ:
                _alloc_ram_equ(lbl, count * 2, comment)
                return
            sfx = f" ; {comment}" if comment else ""
            sep = ": " if colon else " "
            if single_section:
                if count == 1:
                    bss_lines.append(f"{lbl}{sep}dw 0{sfx}")
                else:
                    bss_lines.append(f"{lbl}{sep}times {count} dw 0{sfx}")
            else:
                bss_lines.append(f"{lbl}{sep}resw {count}{sfx}")

        def add_zero_dwords(lbl: str, count: int = 1, colon: bool = False, comment: str = ""):
            if use_ram_equ:
                _alloc_ram_equ(lbl, count * 4, comment)
                return
            sfx = f" ; {comment}" if comment else ""
            sep = ": " if colon else " "
            if single_section:
                if count == 1:
                    bss_lines.append(f"{lbl}{sep}dd 0{sfx}")
                else:
                    bss_lines.append(f"{lbl}{sep}times {count} dd 0{sfx}")
            else:
                bss_lines.append(f"{lbl}{sep}resd {count}{sfx}")

        for original, (label, bytes_list) in self.string_pool.items():
            data_lines.append(f"{label}:")
            data_lines.append(f"    db {', '.join([str(b) for b in bytes_list] + ['0'])}")

        if self._obj_pool_needed and self._obj_instantiation_count > 0:
            pool_size = 1024 if self._only_exception_classes() else 8192
            if single_section:
                bss_lines.append(f"obj_pool times {pool_size} db 0")
                bss_lines.append("obj_pool_end:")
            else:
                bss_lines.append(f"obj_pool resb {pool_size}")
                bss_lines.append("obj_pool_end:")
                bss_lines.append("obj_pool_guard resb 2")
            data_lines.append("obj_pool_ptr dw obj_pool")

        if (
            getattr(self.parent, 'has_exceptions', False)
            or getattr(self.parent, '_emit_raise', False)
            or ('raise_dispatch' in self.parent.used_functions)
        ):
            add_zero_words("exc_depth")
            add_zero_words("exc_type")
            add_zero_words("exc_msg")
            add_zero_words("exc_obj")
            add_zero_words("exc_bad_str")
            add_zero_words("exc_initial_sp")
            add_zero_words("exc_sp_stack", 16)
            add_zero_words("exc_handler_stack", 16)

        for label, cls_name, size in self.object_instances:
            add_zero_bytes(label, size, colon=True, comment=f"instance of {cls_name}")

        string_128_labels: List[str] = []
        for var_name, var_info in self.parent.variables.items():
            if var_info['type'] in ('array', 'tuple', 'dict', 'set', 'frozenset', 'range'):
                continue
            v_lbl = f"var_{var_info['id']}"
            if v_lbl in self.added_labels:
                continue
            self.added_labels.add(v_lbl)

            if var_info['type'] == 'str_ptr':
                add_zero_words(v_lbl)
            elif var_info.get('ever_string') or var_info['type'] == 'string':
                string_128_labels.append(v_lbl)
            elif var_info['type'] == 'complex' or var_info.get('size') == 8:
                add_zero_dwords(v_lbl, 2)
            elif var_info['type'] in ('number', 'float', 'bool') or str(var_info['type']).startswith('object:'):
                size = var_info.get('size', 2)
                if size == 1:
                    add_zero_bytes(v_lbl)
                elif size == 2 or str(var_info['type']).startswith('object:') or var_info['type'] == 'bool':
                    add_zero_words(v_lbl)
                elif size == 4:
                    add_zero_dwords(v_lbl)
                elif size == 8:
                    add_zero_dwords(v_lbl, 2)
            else:
                if var_info.get('size', 1) == 2:
                    add_zero_words(v_lbl)
                else:
                    add_zero_bytes(v_lbl)

        if string_128_labels:
            if single_section:
                for v_lbl in string_128_labels:
                    add_zero_bytes(v_lbl, 128)
            else:
                for group in self._color_disjoint_local_string_buffers(string_128_labels):
                    for alias_lbl in group[:-1]:
                        bss_lines.append(f"{alias_lbl}:")
                    add_zero_bytes(group[-1], 128)

        needs_str_buf = (
            'int_to_string' in self.parent.used_functions
            or 'uint_to_string' in self.parent.used_functions
            or 'string_concat' in self.parent.used_functions
            or 'string_trim' in self.parent.used_functions
            or 're_find_proc' in self.parent.used_functions
            or 'sys_mem_str' in self.parent.used_functions
            or getattr(self.parent, '_used_alloc_str_slot', False)
            or getattr(self.parent, '_used_str_index', False)
            or self._str_buffer_explicitly_needed
        )
        if needs_str_buf:
            is_boot_org = getattr(self.parent, 'custom_org', None) is not None
            is_krn_buf = getattr(self.parent, 'is_kernel', False) and not is_boot_org
            if 'str_buffer' not in self.added_labels:
                if is_boot_org:
                    data_lines.append("str_buffer equ 0x0600        ; основной буфер для строк (BSS в RAM)")
                    data_lines.append("STR_BUF_SIZE equ 4096")
                    data_lines.append("STR_BUF_WRAP equ 3800")
                elif is_krn_buf:
                    add_zero_bytes("str_buffer", 2048, comment="компактный строковый буфер ядра (16 слотов по 128 Б)")
                    data_lines.append("STR_BUF_SIZE equ 2048")
                    data_lines.append("STR_BUF_WRAP equ 1792")
                else:
                    add_zero_bytes("str_buffer", 4096, comment="основной буфер для строк")
                    data_lines.append("STR_BUF_SIZE equ 4096")
                    data_lines.append("STR_BUF_WRAP equ 3800")
                self.added_labels.add('str_buffer')
            if 'str_buf_offset' not in self.added_labels:
                add_zero_words("str_buf_offset")
                self.added_labels.add('str_buf_offset')
            if 'str_buffer_temp' not in self.added_labels and (
                'int_to_string' in self.parent.used_functions
                or 'uint_to_string' in self.parent.used_functions
                or 'string_concat' in self.parent.used_functions
                or 'float_to_string' in self.parent.used_functions
                or 'sys_mem_str' in self.parent.used_functions
                or self._str_buffer_explicitly_needed
            ):
                if is_boot_org:
                    data_lines.append("str_buffer_temp equ 0x1600   ; временный буфер для чисел (BSS в RAM)")
                else:
                    add_zero_bytes("str_buffer_temp", 64, comment="временный буфер для чисел")
                self.added_labels.add('str_buffer_temp')
            if 'float_to_string' in self.parent.used_functions or 'float_print' in self.parent.used_functions:
                if 'float_to_string_buf_start' not in self.added_labels:
                    add_zero_words("float_to_string_buf_start")
                    self.added_labels.add('float_to_string_buf_start')

        if (
            any(fn in self.parent.used_functions for fn in ('sys_int86', 'sys_tasks', 'sys_port32', 'irq_sys_globals'))
            or (
                getattr(self.parent, 'custom_org', None) is None
                and any(m in getattr(self.parent, 'imported_modules', set()) for m in ('cpu', 'mem', 'irq'))
            )
        ):
            if 'irq_out_ax' not in self.added_labels:
                add_zero_bytes("irq_vec_num")
                for irq_w in (
                    'irq_in_ax', 'irq_in_bx', 'irq_in_cx', 'irq_in_dx',
                    'irq_in_si', 'irq_in_di', 'irq_in_es',
                    'irq_out_ax', 'irq_out_bx', 'irq_out_cx', 'irq_out_dx',
                    'irq_out_si', 'irq_out_di', 'irq_out_es', 'irq_out_flags',
                    'irq_caller_cs', 'irq_caller_ds', 'irq_caller_es', 'irq_caller_ss', 'irq_caller_sp',
                    'irq_override_ss', 'irq_override_sp',
                ):
                    add_zero_words(irq_w)
                add_zero_bytes("irq_has_override")
                add_zero_words("in32_hi_word")
                add_zero_bytes("sys_gdtr_buf", 6)
                add_zero_bytes("sys_idtr_buf", 6)
                self.added_labels.update([
                    'irq_vec_num', 'irq_in_ax', 'irq_in_bx', 'irq_in_cx', 'irq_in_dx',
                    'irq_in_si', 'irq_in_di', 'irq_in_es',
                    'irq_out_ax', 'irq_out_bx', 'irq_out_cx', 'irq_out_dx',
                    'irq_out_si', 'irq_out_di', 'irq_out_es', 'irq_out_flags',
                    'irq_caller_cs', 'irq_caller_ds', 'irq_caller_es', 'irq_caller_ss', 'irq_caller_sp',
                    'irq_override_ss', 'irq_override_sp', 'irq_has_override',
                    'in32_hi_word', 'sys_gdtr_buf', 'sys_idtr_buf',
                ])

        if 'format_time' in self.parent.used_functions or 'time_now' in self.parent.used_functions:
            if 'time_str' not in self.added_labels:
                add_zero_bytes("time_str", 16, comment="буфер для времени (HH:MM:SS)")
                self.added_labels.add('time_str')

        if 'split_string' in self.parent.used_functions:
            if 'split_result' not in self.added_labels:
                add_zero_bytes("split_result", 2 + 64 * 64, colon=True, comment="до 64 строк по 64 байта")
                self.added_labels.add('split_result')

        if 'sin' in self.parent.used_functions or 'cos' in self.parent.used_functions:
            if 'sin_table' not in self.added_labels:
                data_lines.extend(["", "; Таблица синусов для math (значения * 1000)", "sin_table:"])
                for i in range(91):
                    data_lines.append(f"    dw {int(math.sin(math.radians(i)) * 1000 + 0.5)}")
                self.added_labels.add('sin_table')
                data_lines.append("")

        if 'init_disk_params' in self.parent.used_functions:
            if 'bpb_bytes_per_sector' not in self.added_labels:
                add_zero_words("bpb_bytes_per_sector")
                add_zero_bytes("bpb_sectors_per_cluster")
                add_zero_words("bpb_reserved_sectors")
                add_zero_bytes("bpb_num_fats")
                add_zero_words("bpb_sectors_per_fat")
                add_zero_words("bpb_root_entries")
                add_zero_words("bpb_sectors_per_track")
                add_zero_words("bpb_num_heads")
                add_zero_bytes("bpb_drive_number")
                add_zero_words("root_start")
                add_zero_words("root_size")
                add_zero_words("data_sector")
                add_zero_words("cluster")
                self.added_labels.update([
                    'bpb_bytes_per_sector', 'bpb_sectors_per_cluster', 'bpb_reserved_sectors',
                    'bpb_num_fats', 'bpb_sectors_per_fat', 'bpb_root_entries',
                    'bpb_sectors_per_track', 'bpb_num_heads', 'bpb_drive_number',
                    'root_start', 'root_size', 'data_sector', 'cluster'
                ])

        if any(fn in self.parent.used_functions for fn in (
            'os_files', 'os_touch', 'os_ls', 'os_cat', 'os_rm', 'os_write', 'os_write_hex', 'os_bin_save', 'os_mkdir', 'os_chdir', 'os_save_matrix', 'os_load_matrix', 'os_size', 'os_exists', 'os_rename', 'os_copy'
        )):
            if 'os_temp_buffer' not in self.added_labels:
                add_zero_bytes("os_temp_buffer", 512, comment="временный буфер для дисковых операций")
                self.added_labels.add('os_temp_buffer')

        if 'os_files' in self.parent.used_functions:
            if 'os_files_result' not in self.added_labels:
                add_zero_bytes("os_files_result", 2 + 64 * 64, colon=True, comment="до 64 файловых имён по 64 байта")
                self.added_labels.add('os_files_result')

        if any(fn in self.parent.used_functions for fn in ('os_touch', 'os_write', 'os_write_hex', 'os_bin_save', 'os_rm')):
            if 'touch_name_buffer' not in self.added_labels:
                add_zero_bytes("touch_name_buffer", 12, comment="буфер для имени файла (max 11 символов)")
                self.added_labels.add('touch_name_buffer')

        if any(fn in self.parent.used_functions for fn in ('os_write_hex', 'os_bin_begin', 'os_bin_add_hex', 'os_bin_save')):
            if 'os_bin_buffer' not in self.added_labels:
                add_zero_words("os_bin_count")
                add_zero_bytes("os_bin_buffer", 2048, comment="буфер для записи бинарных файлов (2 KB)")
                self.added_labels.update(['os_bin_buffer', 'os_bin_count'])

        if any(fn in self.parent.used_functions for fn in ('os_cat', 'os_exec', 'os_size', 'os_exists')):
            if 'cat_filename_buffer' not in self.added_labels:
                add_zero_bytes("cat_filename_buffer", 12, comment="для имени файла в формате 8.3")
                self.added_labels.add('cat_filename_buffer')

        if 'os_cat' in self.parent.used_functions:
            if 'cat_buffer' not in self.added_labels:
                add_zero_bytes("cat_buffer", 2048, comment="содержимое файла (2 KB)")
                self.added_labels.add('cat_buffer')

        if any(fn in self.parent.used_functions for fn in ('os_cat', 'os_rm', 'os_write', 'os_write_hex', 'os_bin_save', 'os_mkdir', 'os_save_matrix', 'os_load_matrix', 'os_copy')):
            if 'fat_buffer' not in self.added_labels:
                add_zero_bytes("fat_buffer", 4608, comment="для FAT12 (9 секторов * 512 = 4608 байт)")
                self.added_labels.add('fat_buffer')

        for var_name, var_info in self.parent.variables.items():
            if var_info['type'] in ('array', 'tuple', 'set', 'frozenset'):
                label = var_info.get('label', f"var_{var_info['id']}")
                if label not in self.added_labels:
                    length = var_info.get('length', 0)
                    capacity = max(1, var_info.get('capacity', max(16, length)))
                    elem_size = var_info.get('element_size', 64)
                    elem_type = var_info.get('element_type', 'string')
                    if single_section:
                        data_lines.extend([f"{label}:", f"    dw {length}        ; длина"])
                        if elem_type in ('number', 'int', 'float', 'bool', 'array', 'tuple', 'dict', 'set', 'frozenset'):
                            if elem_size == 1:
                                data_lines.append(f"    times {capacity} db 0")
                            elif elem_size == 2:
                                data_lines.append(f"    times {capacity} dw 0")
                            else:
                                data_lines.append(f"    times {capacity} dd 0")
                        else:
                            slot_bytes = elem_size if elem_size in (64, 128) else 64
                            data_lines.append(f"    times {capacity * slot_bytes} db 0   ; {capacity} строк по {slot_bytes} байта")
                        data_lines.append("")
                    else:
                        if elem_type in ('number', 'int', 'float', 'bool', 'array', 'tuple', 'dict', 'set', 'frozenset'):
                            elem_bytes = 1 if elem_size == 1 else (2 if elem_size == 2 else 4)
                            total_bytes = 2 + capacity * elem_bytes
                        else:
                            slot_bytes = elem_size if elem_size in (64, 128) else 64
                            total_bytes = 2 + capacity * slot_bytes
                        bss_lines.append(f"{label}: resb {total_bytes}")
                    self.added_labels.add(label)
            elif var_info['type'] == 'range':
                label = var_info.get('label', f"var_{var_info['id']}")
                if label not in self.added_labels:
                    s_val = var_info.get('start', 0) if isinstance(var_info.get('start', 0), int) else 0
                    e_val = var_info.get('stop', 0) if isinstance(var_info.get('stop', 0), int) else 0
                    st_val = var_info.get('step', 1) if isinstance(var_info.get('step', 1), int) else 1
                    data_lines.extend([
                        f"{label}:",
                        f"    dw {s_val}        ; range start",
                        f"    dw {e_val}        ; range stop",
                        f"    dw {st_val}       ; range step",
                        ""
                    ])
                    self.added_labels.add(label)
            elif var_info['type'] == 'dict':
                label = var_info.get('label', f"var_{var_info['id']}")
                if label not in self.added_labels:
                    cnt = var_info.get('count', 0)
                    cap = var_info.get('capacity', 16)
                    k_size = var_info.get('key_size', 64)
                    v_size = var_info.get('value_size', 2)
                    if single_section:
                        data_lines.extend([
                            f"{label}:",
                            f"    dw {cnt}        ; количество элементов словаря",
                            f"    dw {cap}        ; емкость словаря",
                            f"    times {cap * k_size} db 0   ; таблица ключей",
                            f"    times {cap * v_size} db 0   ; таблица значений",
                            ""
                        ])
                    else:
                        total_bytes = 4 + cap * k_size + cap * v_size
                        bss_lines.append(f"{label}: resb {total_bytes}")
                    self.added_labels.add(label)

        if 'random' in self.parent.used_functions or 'randint' in self.parent.used_functions:
            if 'random_seed' not in self.added_labels:
                add_zero_words("random_seed")
                self.added_labels.add('random_seed')
        if 'time' in self.parent.used_functions:
            if 'time_buffer' not in self.added_labels:
                data_lines.append("time_buffer db '00:00:00', 0")
                self.added_labels.add('time_buffer')
        if 'mouse' in self.parent.used_functions:
            self.parent.used_functions.add('vga_flip')
        if getattr(self.parent, 'custom_org', None) is None or 'vga' in getattr(self.parent, 'imported_modules', set()):
            if 'current_vga_mode' not in self.added_labels:
                data_lines.append("current_vga_mode db 0x03   ; По умолчанию текстовый 80x25")
                self.added_labels.add('current_vga_mode')
            if 'vga_framebuffer' not in self.added_labels:
                data_lines.append("vga_framebuffer dw 0xA000  ; По умолчанию прямая запись в VGA видеопамять (0xA000)")
                self.added_labels.add('vga_framebuffer')

        if extra_data_lines:
            for line in extra_data_lines:
                if not single_section:
                    m_z = self._RE_EXTRA_ZERO_TIMES.match(line.strip())
                    if m_z:
                        lbl, cnt, unit = m_z.group(1), int(m_z.group(2)), m_z.group(3).lower()
                        bss_lines.append(f"{lbl} {self._RES_DIRECTIVE[unit]} {cnt}")
                        continue
                data_lines.append(line)

        if extra_bss_lines:
            bss_lines.extend(extra_bss_lines)

        is_boot_org = getattr(self.parent, 'custom_org', None) is not None
        if single_section:
            self.parent.asm_code.extend(data_lines)
            if not is_boot_org:
                self.parent.asm_code.append("_bss_start:")
                self.parent.asm_code.extend(bss_lines)
                self.parent.asm_code.append("_bss_end:")
            else:
                self.parent.asm_code.extend(bss_lines)
        else:
            if data_lines:
                self.parent.asm_code.extend(["", "section .data align=1"])
                self.parent.asm_code.extend(data_lines)
            if not is_boot_org and not bss_lines:
                bss_lines.append("_bss_pad resb 2")
            if not is_boot_org or bss_lines:
                self.parent.asm_code.extend(["", "section .bss align=1", "_bss_start:"])
                self.parent.asm_code.extend(bss_lines)
                self.parent.asm_code.append("_bss_end:")

        return data_lines, bss_lines

    def generate_data_section(self):
        self.generate_data_and_bss_sections(single_section=True)
