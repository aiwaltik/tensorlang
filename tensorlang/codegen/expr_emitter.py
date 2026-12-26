# tensorlang/codegen/expr_emitter.py
from typing import Callable, Dict, Optional, Tuple, Union
from tensorlang.ast import (
    Expression, Variable, FunctionCall, ArrayAccess, StringConcat, MethodCallExpr,
    FString, FloatLiteral, ModuleAttribute, AttributeAccess, ObjectInstantiation,
    BooleanLiteral, ComplexLiteral, Condition, LogicalCondition,
    ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral, StarredArg,
    DoubleStarredArg, SliceExpr, CompClause, ListComp, DictComp,
    TernaryExpr, KeywordArgument
)
from tensorlang.runtime import registry, get_module_constant
from tensorlang.semantics.types import TensorType
from tensorlang.core.compiler_warnings import warn_if_ds_clobbered_var
from .base_generator import BaseGenerator


_LITERAL_TYPE_MAP = {
    FloatLiteral: 'float',
    ComplexLiteral: 'complex',
    ArrayLiteral: 'array',
    TupleLiteral: 'tuple',
    SetLiteral: 'set',
    DictLiteral: 'dict',
    DictComp: 'dict',
    ModuleAttribute: 'int',
}

_BUILTIN_RETURN_TYPE_MAP: Dict[str, str] = {
    'list': 'array',
    'sorted': 'array',
    'reversed': 'array',
    'tuple': 'tuple',
    'set': 'set',
    'frozenset': 'frozenset',
    'dict': 'dict',
    'range': 'range',
    'any': 'bool',
    'all': 'bool',
    'float': 'float',
    'complex': 'complex',
    '__format_bin__': 'string',
    '__format_hex_addr__': 'string',
    '__format_spec__': 'string',
    'hex': 'string',
    'str': 'string',
}

_COLLECTION_METHOD_RETURN_MAP: Dict[str, str] = {
    'keys': 'array',
    'values': 'array',
    'items': 'array',
    'issubset': 'bool',
    'issuperset': 'bool',
    'isdisjoint': 'bool',
    'index': 'int',
    'count': 'int',
}

_SEQUENCE_BRACKETS: Dict[str, Tuple[str, str]] = {
    'array': ('[', ']'),
    'tuple': ('(', ')'),
    'set': ('{', '}'),
    'frozenset': ('{', '}'),
}

_ELEM_SIZE_SHIFT: Dict[int, int] = {2: 1, 4: 2, 64: 6, 128: 7}


class ExpressionEmitter(BaseGenerator):
    """Refactored table-driven expression code generator."""

    _INT_BINOP_TABLE: Dict[str, Tuple[str, ...]] = {
        '+': ("    add ax, bx", "    adc dx, cx"),
        '-': ("    sub ax, bx", "    sbb dx, cx"),
        '*': ("    imul bx",),
    }

    _BITWISE_OP_TABLE: Dict[str, Tuple[str, ...]] = {
        '&': ("    and ax, bx", "    cwd"),
        '|': ("    or ax, bx", "    cwd"),
        '^': ("    xor ax, bx", "    cwd"),
    }

    _FLOAT_BINOP_RUNTIME_MAP: Dict[str, Union[Tuple[str, ...], str]] = {
        '+': ("    add ax, bx", "    adc dx, cx"),
        '-': ("    sub ax, bx", "    sbb dx, cx"),
        '*': 'float_mul',
        '/': 'float_div',
        '//': 'float_div',
    }

    def __init__(self, parent):
        super().__init__(parent)

    @property
    def string_gen(self):
        return self.parent.string_gen

    _UNSIGNED_TYPES = frozenset({
        'u8', 'u16', 'u32', 'uint8', 'uint16', 'uint32', 'uint', 'word', 'byte',
    })

    def _is_known_var_name(self, name: str) -> bool:
        if not isinstance(name, str):
            return False
        if name in self.parent.variables or name in self.parent.current_var_types:
            return True
        if self.parent.current_function and f"{self.parent.current_function}_{name}" in self.parent.variables:
            return True
        return False

    def _is_unsigned_var_name(self, name: str, var_info: Optional[dict] = None) -> bool:
        if not isinstance(name, str) or name == 'None':
            return False
        if var_info is not None and (var_info.get('unsigned') or str(var_info.get('type', '')).lower() in self._UNSIGNED_TYPES):
            return True
        sem = getattr(self.parent, 'semantic_analyzer', None)
        unsigned_vars = set(getattr(self.parent, 'unsigned_vars', set()))
        if sem is not None:
            unsigned_vars.update(getattr(sem, 'unsigned_vars', set()))
        curr_func = getattr(self.parent, 'current_function', None)
        if curr_func:
            local_name = f"{curr_func}_{name}"
            if local_name in unsigned_vars:
                return True
            v_local = self.parent.variables.get(local_name)
            if v_local is not None:
                return bool(v_local.get('unsigned')) or str(v_local.get('type', '')).lower() in self._UNSIGNED_TYPES
        if name in unsigned_vars:
            return True
        if str(self.parent.current_var_types.get(name, '')).lower() in self._UNSIGNED_TYPES:
            return True
        v_glob = self.parent.variables.get(name)
        if v_glob is not None:
            return bool(v_glob.get('unsigned')) or str(v_glob.get('type', '')).lower() in self._UNSIGNED_TYPES
        return False

    def _is_unsigned_expr(self, node) -> bool:
        if node is None:
            return False
        eval_type = getattr(node, 'eval_type', None)
        if eval_type is not None:
            if getattr(eval_type, 'is_unsigned', False):
                return True
            if str(getattr(eval_type, 'name', eval_type)).strip().lower() in self._UNSIGNED_TYPES:
                return True
        if isinstance(node, Variable):
            return self._is_unsigned_var_name(node.name)
        if isinstance(node, Expression):
            return self._is_unsigned_expr(node.left) or self._is_unsigned_expr(node.right)
        if isinstance(node, FunctionCall):
            if node.module is None:
                if node.function in getattr(self.parent, 'unsigned_funcs', set()):
                    return True
                sem = getattr(self.parent, 'semantic_analyzer', None)
                if sem is not None and node.function in getattr(sem, 'unsigned_funcs', set()):
                    return True
                ret_t = str(getattr(self.parent, 'user_function_types', {}).get(node.function, '')).lower()
                if ret_t in self._UNSIGNED_TYPES:
                    return True
            return False
        if isinstance(node, TernaryExpr):
            return self._is_unsigned_expr(node.true_expr) and self._is_unsigned_expr(node.false_expr)
        return False

    @staticmethod
    def _norm_type(t: Optional[str]) -> str:
        return 'int' if t == 'number' else (t or 'int')

    def _resolve_eval_type(self, node) -> Optional[str]:
        eval_type = getattr(node, 'eval_type', None)
        if eval_type is not None:
            if isinstance(eval_type, TensorType):
                if not eval_type.is_unknown and not eval_type.is_none:
                    if eval_type.is_collection:
                        return eval_type.kind.value
                    return eval_type.to_codegen_type()
            elif isinstance(eval_type, str) and eval_type not in ('unknown', 'none', ''):
                tt = TensorType.from_legacy(eval_type)
                if not tt.is_unknown and not tt.is_none:
                    if tt.is_collection:
                        return tt.kind.value
                    return tt.to_codegen_type()
                return self._norm_type(eval_type)
        return None

    def _get_expr_type(self, node) -> str:
        if isinstance(node, Variable):
            if node.name == 'None':
                return 'str_ptr'
            if node.name in self.parent.current_var_types and self.parent.current_var_types[node.name] not in ('unknown', None):
                return self._norm_type(self.parent.current_var_types[node.name])
            if node.name in self.parent.variables:
                vt = self.parent.variables[node.name].get('type')
                if vt not in ('unknown', None):
                    return self._norm_type(vt)
            et = self._resolve_eval_type(node)
            if et is not None:
                return et
            var_info = self.parent.data_gen.get_variable(node.name)
            rt = self.parent.current_var_types.get(node.name, var_info.get('type', 'int'))
            if rt in ('unknown', None):
                rt = var_info.get('type', 'int')
            return self._norm_type(rt)

        if isinstance(node, (BooleanLiteral, bool, Condition, LogicalCondition)) and not isinstance(node, int):
            return 'bool'
        if isinstance(node, (str, FString, StringConcat)):
            return 'string'
        if isinstance(node, int):
            return 'int'
        lit_t = _LITERAL_TYPE_MAP.get(type(node))
        if lit_t is not None:
            return lit_t
        if isinstance(node, ListComp):
            ct = getattr(node, 'comp_type', 'list')
            if ct == 'set' or getattr(node, 'is_set', False):
                return 'set'
            if ct in ('tuple', 'frozenset'):
                return ct
            return 'array'
        if isinstance(node, SliceExpr):
            obj_expr = getattr(node, 'object', getattr(node, 'sequence', None))
            if isinstance(obj_expr, str) and self._is_known_var_name(obj_expr):
                obj_expr = Variable(obj_expr)
            src_info = self.parent.collection_gen._resolve_collection_var_info(obj_expr)
            if src_info is not None:
                return 'tuple' if src_info.get('type') == 'tuple' else 'array'
            seq_t = self._get_expr_type(obj_expr)
            if seq_t in ('string', 'str_ptr', 'char'):
                return 'string'
            return 'tuple' if seq_t == 'tuple' else 'array'
        if isinstance(node, TernaryExpr):
            t1, t2 = self._get_expr_type(node.true_expr), self._get_expr_type(node.false_expr)
            if t1 == t2:
                return t1
            if 'float' in (t1, t2) and t1 in ('int', 'float') and t2 in ('int', 'float'):
                return 'float'
            return t1
        if isinstance(node, AttributeAccess):
            sem = getattr(self.parent, 'semantic_analyzer', None)
            if sem:
                if isinstance(node.object, Variable):
                    obj_t = self.parent.current_var_types.get(node.object.name) or self.parent.data_gen.get_variable(node.object.name).get('type', '')
                    if str(obj_t).startswith('object:'):
                        key = f"{str(obj_t).split(':', 1)[1]}.{node.attribute}"
                        if key in sem.attribute_types:
                            return self._norm_type(sem.attribute_types[key])
                if node.attribute in sem.attribute_types:
                    return self._norm_type(sem.attribute_types[node.attribute])
            fb_var = getattr(node, 'fallback_cls_var', None)
            return self._get_expr_type(Variable(fb_var)) if fb_var else 'int'
        if isinstance(node, Expression):
            return self._infer_binary_expr_type(node)
        if isinstance(node, MethodCallExpr):
            return self._infer_method_call_type(node)
        if isinstance(node, FunctionCall):
            return self._infer_function_call_type(node)
        if isinstance(node, ArrayAccess):
            return self._infer_array_access_type(node)
        return 'int'

    def _infer_binary_expr_type(self, node: Expression) -> str:
        left_type = self._get_expr_type(node.left)
        right_type = self._get_expr_type(node.right)
        op = node.operator
        if op == '+':
            if left_type == 'tuple' and right_type == 'tuple':
                return 'tuple'
            if left_type == 'array' or right_type == 'array':
                return 'array'
            if left_type in ('string', 'str_ptr', 'char') or right_type in ('string', 'str_ptr', 'char'):
                return 'string'
        elif op == '*':
            if left_type in ('array', 'tuple'):
                return left_type
            if right_type in ('array', 'tuple'):
                return right_type
            if (left_type in ('string', 'str_ptr', 'char') and right_type in ('int', 'number', 'bool')) or (
                right_type in ('string', 'str_ptr', 'char') and left_type in ('int', 'number', 'bool')
            ):
                return 'string'
        elif op == '%' and left_type in ('string', 'str_ptr', 'char'):
            return 'string'
        elif op in ('|', '&', '-', '^') and (left_type in ('set', 'frozenset') or right_type in ('set', 'frozenset')):
            return 'frozenset' if left_type == 'frozenset' else 'set'
        if left_type == 'complex' or right_type == 'complex':
            return 'complex'
        if left_type == 'float' or right_type == 'float':
            return 'float'
        if op == '**' and isinstance(node.right, int) and not isinstance(node.right, bool) and node.right < 0:
            return 'float'
        return 'int'

    def _infer_method_call_type(self, node: MethodCallExpr) -> str:
        if self.parent.collection_gen.is_collection_method_call(node):
            m = node.method_name
            if m == 'copy':
                return self._get_expr_type(node.object)
            if m in _COLLECTION_METHOD_RETURN_MAP:
                return _COLLECTION_METHOD_RETURN_MAP[m]
            if m in ('union', 'intersection', 'difference', 'symmetric_difference'):
                return 'frozenset' if self._get_expr_type(node.object) == 'frozenset' else 'set'
            if m in ('get', 'pop', 'setdefault'):
                vi = self.parent.collection_gen._resolve_collection_var_info(node.object)
                if not vi and isinstance(node.object, Variable):
                    vi = self.parent.data_gen.get_variable(node.object.name)
                if vi:
                    if vi.get('type') == 'dict':
                        if node.args and isinstance(node.args[0], str) and vi.get('val_types_map') and node.args[0] in vi['val_types_map']:
                            return self._norm_type(vi['val_types_map'][node.args[0]])
                        if len(node.args) >= 2:
                            def_t = self._get_expr_type(node.args[1])
                            if vi.get('is_empty_init') or def_t in ('string', 'str_ptr'):
                                return 'string' if def_t == 'str_ptr' else def_t
                        return self._norm_type(vi.get('value_type', 'int'))
                    if vi.get('type') in ('array', 'set'):
                        return self._norm_type(vi.get('element_type', 'int'))
        str_ret = self.string_gen.get_method_return_type(node)
        return str_ret if str_ret is not None else 'int'

    def _infer_function_call_type(self, node: FunctionCall) -> str:
        if node.module is None:
            if node.function in _BUILTIN_RETURN_TYPE_MAP:
                return _BUILTIN_RETURN_TYPE_MAP[node.function]
            if node.function in ('min', 'max', 'sum'):
                if len(node.args) == 1:
                    arg0 = node.args[0]
                    if isinstance(arg0, Variable):
                        vi = self.parent.data_gen.get_variable(arg0.name)
                        vt = vi.get('type')
                        if vt in ('array', 'tuple', 'set', 'frozenset'):
                            return self._norm_type(vi.get('element_type', 'int'))
                        if vt == 'dict':
                            return self._norm_type(vi.get('key_type', 'int'))
                        if vt in ('string', 'str_ptr'):
                            return 'string'
                    elif isinstance(arg0, (ArrayLiteral, TupleLiteral, SetLiteral)) and arg0.elements:
                        return self._get_expr_type(arg0.elements[0])
                    elif isinstance(arg0, str):
                        return 'string'
                elif len(node.args) > 1:
                    arg_types = [self._get_expr_type(a) for a in node.args]
                    if any(t in ('string', 'str_ptr', 'char') for t in arg_types):
                        return 'string'
                    if any(t == 'float' for t in arg_types):
                        return 'float'
                    return 'int'
            if node.function == 'abs' and node.args:
                return 'float' if self._get_expr_type(node.args[0]) in ('float', 'complex') else 'int'
            if node.function == 'round':
                return 'float' if len(node.args) >= 2 else 'int'
        elif not registry.is_registered(node.module, node.function) and node.function in self.string_gen.ALL_STRING_METHODS:
            mc = MethodCallExpr(object=Variable(node.module), method_name=node.function, args=node.args)
            return self._get_expr_type(mc)
        fallback = getattr(self.parent, 'user_function_types', {}).get(node.function, 'int')
        return self._norm_type(registry.get_return_type(node.module, node.function, default=fallback))

    def _infer_array_access_type(self, node: ArrayAccess) -> str:
        if isinstance(node.array, ArrayAccess):
            outer_name = node.array.array
            if isinstance(outer_name, str):
                outer_info = self.parent.data_gen.get_variable(outer_name)
                tmpl = outer_info.get('inner_template') or outer_info.get('inner_dict_template')
                if isinstance(node.array.index, (str, int)) and outer_info.get('nested_dicts') and node.array.index in outer_info['nested_dicts']:
                    tmpl = self.parent.data_gen.get_variable(outer_info['nested_dicts'][node.array.index]) or tmpl
                if tmpl:
                    if outer_info.get('type') == 'dict':
                        if isinstance(node.index, str) and tmpl.get('val_types_map') and node.index in tmpl['val_types_map']:
                            return self._norm_type(tmpl['val_types_map'][node.index])
                        return self._norm_type(tmpl.get('value_type', 'string'))
                    elem_types = tmpl.get('element_types')
                    if isinstance(node.index, int) and not isinstance(node.index, bool) and elem_types:
                        idx = node.index if node.index >= 0 else len(elem_types) + node.index
                        if 0 <= idx < len(elem_types):
                            return self._norm_type(elem_types[idx])
                    return self._norm_type(tmpl.get('element_type', 'int'))
            return 'int'
        arr_target = node.array.name if isinstance(node.array, Variable) else node.array
        if isinstance(arr_target, str) and not self._is_known_var_name(arr_target):
            return 'char'
        if not isinstance(arr_target, str):
            target_t = self._get_expr_type(node.array)
            if target_t in ('string', 'str_ptr', 'char'):
                return 'char'
            if target_t in ('array', 'tuple') and isinstance(node.array, MethodCallExpr):
                if node.array.method_name in ('split', 'rsplit', 'splitlines', 'partition', 'rpartition'):
                    return 'string'
        arr_info = self.parent.data_gen.get_variable(arr_target) if isinstance(arr_target, str) else {}
        if arr_info.get('type') == 'range':
            return 'int'
        if arr_info.get('type') in ('string', 'str_ptr'):
            return 'char'
        if arr_info.get('type') == 'dict':
            if isinstance(node.index, str) and arr_info.get('val_types_map') and node.index in arr_info['val_types_map']:
                return self._norm_type(arr_info['val_types_map'][node.index])
            return self._norm_type(arr_info.get('value_type', 'int'))
        elem_types = arr_info.get('element_types') or (self.parent.mixed_element_types.get(node.array) if isinstance(node.array, str) else None)
        if isinstance(node.index, int) and not isinstance(node.index, bool) and elem_types:
            idx = node.index if node.index >= 0 else len(elem_types) + node.index
            if 0 <= idx < len(elem_types):
                return self._norm_type(elem_types[idx])
        return self._norm_type(arr_info.get('element_type', 'int'))

    @staticmethod
    def _emit_seq_words_from_ax(elem_bytes: int, max_words: int, ok_lbl: str) -> list:
        ins = []
        if elem_bytes == 1:
            ins.extend(["    inc ax", "    shr ax, 1", "    mov cx, ax"])
        elif elem_bytes == 2:
            ins.append("    mov cx, ax")
        elif elem_bytes == 4:
            ins.extend(["    mov cx, ax", "    shl cx, 1"])
        elif elem_bytes == 64:
            ins.extend(["    mov cx, ax", "    shl cx, 5"])
        else:
            ins.extend(["    mov cx, ax", "    shl cx, 6"])
        ins.extend([
            f"    cmp cx, {max_words}",
            f"    jbe {ok_lbl}",
            f"    mov cx, {max_words}",
            f"{ok_lbl}:",
        ])
        return ins

    def _push_current_function_locals(self) -> list:
        saved_vars = []
        if self.parent.current_function:
            prefix = f"{self.parent.current_function}_"
            for v_name, v_info in list(self.parent.variables.items()):
                if not v_name.startswith(prefix):
                    continue
                vtype = v_info.get('type')
                if vtype == 'string' or v_info.get('ever_string'):
                    saved_vars.append(('string', v_info))
                elif vtype in ('array', 'tuple'):
                    saved_vars.append(('seq', v_info))
                elif vtype not in ('dict', 'set', 'frozenset', 'range'):
                    saved_vars.append(('scalar', v_info))

            for kind, v_info in saved_vars:
                vid = v_info['id']
                if kind == 'string':
                    uid = self.parent.get_new_label_id()
                    lbl = v_info.get('label', f"var_{vid}")
                    self.parent.asm_code.extend([
                        f"    mov si, {lbl} + 126",
                        "    mov cx, 64",
                        f".rec_ps_{uid}:",
                        "    push word [si]",
                        "    sub si, 2",
                        f"    loop .rec_ps_{uid}",
                    ])
                elif kind == 'seq':
                    uid = self.parent.get_new_label_id()
                    lbl = v_info.get('label', f"var_{vid}")
                    length_est = v_info.get('length', 0)
                    capacity = max(1, v_info.get('capacity', max(16, length_est)))
                    elem_type = v_info.get('element_type', 'string')
                    elem_size = v_info.get('element_size', 64)
                    if elem_type in ('number', 'int', 'float', 'bool', 'array', 'tuple', 'dict', 'set', 'frozenset'):
                        elem_bytes = 1 if elem_size == 1 else (2 if elem_size == 2 else 4)
                    else:
                        elem_bytes = elem_size if elem_size in (64, 128) else 64
                    max_words = max(1, (capacity * elem_bytes + 1) // 2)
                    self.parent.asm_code.append(f"    mov ax, [{lbl}]")
                    self.parent.asm_code.extend(self._emit_seq_words_from_ax(elem_bytes, max_words, f".rec_pok_{uid}"))
                    self.parent.asm_code.extend([
                        "    jcxz .rec_pdone_" + str(uid),
                        "    mov si, cx",
                        "    dec si",
                        "    shl si, 1",
                        f"    add si, {lbl} + 2",
                        f".rec_pa_{uid}:",
                        "    push word [si]",
                        "    sub si, 2",
                        f"    loop .rec_pa_{uid}",
                        f".rec_pdone_{uid}:",
                        f"    push word [{lbl}]",
                    ])
                else:
                    sz = v_info.get('size', 1)
                    if sz == 8:
                        self.parent.asm_code.extend([
                            f"    push word [var_{vid}+6]",
                            f"    push word [var_{vid}+4]",
                            f"    push word [var_{vid}+2]",
                            f"    push word [var_{vid}]",
                        ])
                    elif sz == 4:
                        self.parent.asm_code.extend([f"    push word [var_{vid}+2]", f"    push word [var_{vid}]"])
                    else:
                        self.parent.asm_code.append(f"    push word [var_{vid}]")
        return saved_vars

    def _pop_current_function_locals(self, saved_vars: list):
        has_bulk = any(isinstance(entry, tuple) and entry[0] in ('string', 'seq') for entry in saved_vars)
        if has_bulk:
            v_ax = self.parent.data_gen.get_variable("__closure_rec_ax", 'number', 2)
            v_cx = self.parent.data_gen.get_variable("__closure_rec_cx", 'number', 2)
            v_di = self.parent.data_gen.get_variable("__closure_rec_di", 'number', 2)
            self.parent.asm_code.extend([
                f"    mov [var_{v_ax['id']}], ax",
                f"    mov [var_{v_cx['id']}], cx",
                f"    mov [var_{v_di['id']}], di",
            ])

        for entry in reversed(saved_vars):
            if isinstance(entry, tuple):
                kind, v_info = entry
            else:
                kind, v_info = 'scalar', entry
            vid = v_info['id']
            if kind == 'string':
                uid = self.parent.get_new_label_id()
                lbl = v_info.get('label', f"var_{vid}")
                self.parent.asm_code.extend([
                    f"    mov di, {lbl}",
                    "    mov cx, 64",
                    f".rec_rs_{uid}:",
                    "    pop word [di]",
                    "    add di, 2",
                    f"    loop .rec_rs_{uid}",
                ])
            elif kind == 'seq':
                uid = self.parent.get_new_label_id()
                lbl = v_info.get('label', f"var_{vid}")
                length_est = v_info.get('length', 0)
                capacity = max(1, v_info.get('capacity', max(16, length_est)))
                elem_type = v_info.get('element_type', 'string')
                elem_size = v_info.get('element_size', 64)
                if elem_type in ('number', 'int', 'float', 'bool', 'array', 'tuple', 'dict', 'set', 'frozenset'):
                    elem_bytes = 1 if elem_size == 1 else (2 if elem_size == 2 else 4)
                else:
                    elem_bytes = elem_size if elem_size in (64, 128) else 64
                max_words = max(1, (capacity * elem_bytes + 1) // 2)
                self.parent.asm_code.extend([
                    f"    pop word [{lbl}]",
                    f"    mov ax, [{lbl}]",
                ])
                self.parent.asm_code.extend(self._emit_seq_words_from_ax(elem_bytes, max_words, f".rec_rok_{uid}"))
                self.parent.asm_code.extend([
                    "    jcxz .rec_rdone_" + str(uid),
                    f"    mov di, {lbl} + 2",
                    f".rec_ra_{uid}:",
                    "    pop word [di]",
                    "    add di, 2",
                    f"    loop .rec_ra_{uid}",
                    f".rec_rdone_{uid}:",
                ])
            else:
                sz = v_info.get('size', 1)
                if sz == 8:
                    self.parent.asm_code.extend([
                        f"    pop word [var_{vid}]",
                        f"    pop word [var_{vid}+2]",
                        f"    pop word [var_{vid}+4]",
                        f"    pop word [var_{vid}+6]",
                    ])
                elif sz == 4:
                    self.parent.asm_code.extend([f"    pop word [var_{vid}]", f"    pop word [var_{vid}+2]"])
                else:
                    self.parent.asm_code.append(f"    pop word [var_{vid}]")

        if has_bulk:
            self.parent.asm_code.extend([
                f"    mov di, [var_{v_di['id']}]",
                f"    mov cx, [var_{v_cx['id']}]",
                f"    mov ax, [var_{v_ax['id']}]",
            ])

    def generate_function_call(self, call: FunctionCall, target_reg: str = 'ax', is_statement: bool = False) -> str:
        if registry.is_registered(call.module, call.function):
            res_reg = registry.generate_call(self, call.module, call.function, call.args, is_statement=is_statement)
            if not is_statement and target_reg != res_reg and res_reg != 'none':
                if res_reg == 'si' and target_reg != 'si':
                    if target_reg in ('ax', 'bx', 'cx', 'dx', 'di'):
                        self.parent.asm_code.append(f"    mov {target_reg}, si")
                elif res_reg in ('ax', 'dx:ax') and target_reg != 'dx:ax':
                    self.parent.asm_code.append(f"    mov {target_reg}, ax")
            return res_reg

        user_funcs = getattr(self.parent, 'user_functions', {})
        if call.module is None and call.function in user_funcs:
            params = user_funcs[call.function]
            can_reenter_fn = getattr(self.parent, 'can_reenter', None)
            needs_save = can_reenter_fn(self.parent.current_function, call.function) if callable(can_reenter_fn) else True
            saved_vars = self._push_current_function_locals() if needs_save else []

            param_var_infos = []
            for i, arg in enumerate(call.args[:len(params)]):
                param_name = params[i]
                sem = getattr(self.parent, 'semantic_analyzer', None)
                p_type = sem.get_param_type(call.function, param_name) if sem else 'number'
                if p_type in ('number', 'unknown') and self._get_expr_type(arg) in ('string', 'str_ptr', 'char'):
                    p_type = 'str_ptr'
                p_size = 8 if p_type == 'complex' else (4 if p_type == 'float' else 2)
                old_func = self.parent.current_function
                self.parent.current_function = call.function
                var_info = self.parent.data_gen.get_variable(param_name, p_type, p_size)
                self.parent.current_function = old_func
                param_var_infos.append(var_info)

                if var_info.get('type') == 'complex' or var_info.get('size', 2) == 8:
                    self._load_complex_operand(arg)
                    self.parent.asm_code.extend(["    push cx", "    push bx", "    push dx", "    push ax"])
                elif var_info.get('type') == 'float' or var_info.get('size', 2) == 4:
                    self._load_float_operand(arg, 'dx:ax')
                    self.parent.asm_code.extend(["    push dx", "    push ax"])
                elif var_info.get('type') in ('string', 'str_ptr') and isinstance(arg, ArrayAccess) and self._get_expr_type(arg) == 'char':
                    self.generate_array_access(arg, 'si')
                    self.parent.asm_code.append("    push si")
                else:
                    self._generate_value_to_reg(arg, 'bx')
                    self.parent.asm_code.append("    push bx")

            for var_info in reversed(param_var_infos):
                vid = var_info['id']
                if var_info.get('type') == 'complex' or var_info.get('size', 2) == 8:
                    self.parent.asm_code.extend([
                        f"    pop word [var_{vid}]",
                        f"    pop word [var_{vid}+2]",
                        f"    pop word [var_{vid}+4]",
                        f"    pop word [var_{vid}+6]",
                    ])
                elif var_info.get('type') == 'float' or var_info.get('size', 2) == 4:
                    self.parent.asm_code.extend([f"    pop word [var_{vid}]", f"    pop word [var_{vid}+2]"])
                else:
                    self.parent.asm_code.append(f"    pop word [var_{vid}]")

            self.parent.asm_code.append(f"    call user_func_{call.function}")
            ret_t = getattr(self.parent, 'user_function_types', {}).get(call.function, 'number')
            if (
                saved_vars
                and not is_statement
                and ret_t in ('string', 'str_ptr')
                and any(isinstance(e, tuple) and e[0] == 'string' for e in saved_vars)
            ):
                self.emit_alloc_str_buffer()
                self.parent.asm_code.extend([
                    "    mov si, ax",
                    "    call copy_string_to_di",
                    "    mov byte [di], 0",
                    "    pop ax",
                    "    mov si, ax",
                ])
                self.parent.used_functions.add('copy_string_to_di')
            if saved_vars:
                self._pop_current_function_locals(saved_vars)
            if ret_t == 'complex' and target_reg == 'dx:ax:cx:bx':
                return 'dx:ax:cx:bx'
            if ret_t == 'float' and target_reg == 'dx:ax':
                return 'dx:ax'
            if target_reg not in ('ax', 'dx:ax', 'dx:ax:cx:bx'):
                self.parent.asm_code.append(f"    mov {target_reg}, ax")
            return 'ax'

        if call.module is None and (
            call.function in self.parent.variables
            or call.function.startswith('__closure_')
            or (self.parent.current_function and f"{self.parent.current_function}_{call.function}" in self.parent.variables)
        ):
            saved_vars = self._push_current_function_locals()
            fptr_arg_infos = []
            for i, arg in enumerate(call.args):
                arg_info = self.parent.data_gen.get_variable(f"__fptr_arg_{i}", 'number', 2)
                fptr_arg_infos.append(arg_info)
                self._generate_value_to_reg(arg, 'bx')
                self.parent.asm_code.append("    push bx")

            for arg_info in reversed(fptr_arg_infos):
                self.parent.asm_code.append(f"    pop word [var_{arg_info['id']}]")

            fn_var_info = self.parent.data_gen.get_variable(call.function, 'number', 2)
            self.parent.asm_code.append(f"    call word [var_{fn_var_info['id']}]")
            self._pop_current_function_locals(saved_vars)

            if target_reg not in ('ax', 'dx:ax'):
                self.parent.asm_code.append(f"    mov {target_reg}, ax")
            return 'ax'

        if call.module is not None and call.function in self.string_gen.ALL_STRING_METHODS:
            mc = MethodCallExpr(object=Variable(call.module), method_name=call.function, args=call.args)
            ret_t = self._get_expr_type(mc)
            eff_reg = 'si' if ret_t in ('string', 'str_ptr') and target_reg == 'si' else target_reg
            self.generate_method_call(mc, eff_reg)
            return 'si' if ret_t in ('string', 'str_ptr') else 'ax'

        raise NameError(f"Функция {call.function} не найдена!")

    def _emit_collection_to_di(self, info: dict):
        t_kind = info.get('type', 'array')
        if t_kind == 'dict':
            self._emit_dict_to_di(info)
        else:
            open_c, close_c = _SEQUENCE_BRACKETS.get(t_kind, ('[', ']'))
            self._emit_sequence_to_di(info, open_char=open_c, close_char=close_c)

    def _emit_conv_and_copy_to_di(self, conv_fn: str, extra_used: Tuple[str, ...] = ()):
        self.parent.data_gen.require_str_buffer()
        self.parent.asm_code.extend([
            "    mov di, str_buffer_temp",
            f"    call {conv_fn}",
            "    mov si, str_buffer_temp",
            "    pop di",
            "    call copy_string_to_di",
        ])
        self.parent.used_functions.update((conv_fn, 'copy_string_to_di', *extra_used))

    def _emit_bool_copy_to_di(self, prefix: str, pop_di_first: bool = True, load_ins: Optional[list] = None):
        lbl = self.parent.get_new_label_id()
        t_lbl = self.parent.data_gen.add_string("True")
        f_lbl = self.parent.data_gen.add_string("False")
        if pop_di_first:
            self.parent.asm_code.append("    pop di")
        if load_ins:
            self.parent.asm_code.extend(load_ins)
        else:
            self.parent.asm_code.append("    cmp ax, 0")
        self.parent.asm_code.extend([
            f"    jne .{prefix}_t_{lbl}",
            f"    mov si, {f_lbl}",
            f"    jmp .{prefix}_c_{lbl}",
            f".{prefix}_t_{lbl}:",
            f"    mov si, {t_lbl}",
            f".{prefix}_c_{lbl}:",
            "    call copy_string_to_di",
        ])
        self.parent.used_functions.add('copy_string_to_di')

    def generate_fstring(self, fstring: FString):
        self.parent.asm_code.extend([
            "    push es", "    xor ax, ax", "    mov es, ax",
            "    mov ax, [es:0x04F0]", "    pop es", "    push ax",
        ])
        self.emit_alloc_str_buffer()
        for part in fstring.parts:
            if isinstance(part, str):
                self.parent.asm_code.extend([f"    mov si, {self.parent.data_gen.add_string(part)}", "    call copy_string_to_di"])
                self.parent.used_functions.add('copy_string_to_di')
            elif isinstance(part, BooleanLiteral) or (isinstance(part, bool) and not isinstance(part, int)):
                b_val = part.value if isinstance(part, BooleanLiteral) else part
                s_lbl = self.parent.data_gen.add_string("True" if b_val else "False")
                self.parent.asm_code.extend([f"    mov si, {s_lbl}", "    call copy_string_to_di"])
                self.parent.used_functions.add('copy_string_to_di')
            elif isinstance(part, int):
                self.parent.asm_code.extend(["    push di", f"    mov ax, {part & 0xFFFF}"])
                self._emit_conv_and_copy_to_di('int_to_string')
            elif isinstance(part, FloatLiteral):
                self.parent.asm_code.extend([
                    "    push di",
                    f"    mov ax, {part.value & 0xFFFF}",
                    f"    mov dx, {(part.value >> 16) & 0xFFFF}",
                ])
                self._emit_conv_and_copy_to_di('float_to_string', ('int_to_string',))
            elif isinstance(part, ComplexLiteral):
                s_lbl = self.parent.data_gen.add_string(str(part))
                self.parent.asm_code.extend([f"    mov si, {s_lbl}", "    call copy_string_to_di"])
                self.parent.used_functions.add('copy_string_to_di')
            elif isinstance(part, (ArrayLiteral, TupleLiteral, SetLiteral, DictLiteral, ListComp, DictComp, SliceExpr)):
                if isinstance(part, SliceExpr) and self._get_expr_type(part) in ('string', 'str_ptr', 'char'):
                    self.parent.asm_code.append("    push di")
                    self._load_string_arg(part, 'si')
                    self.parent.asm_code.extend(["    pop di", "    call copy_string_to_di"])
                    self.parent.used_functions.add('copy_string_to_di')
                else:
                    self._emit_collection_to_di(self._materialize_temp_collection(part))
            elif isinstance(part, Variable):
                var_info = self.parent.data_gen.get_variable(part.name)
                rt = self.parent.current_var_types.get(part.name, var_info.get('type', 'number'))
                vtype = var_info.get('type')
                vid = var_info['id']
                if rt in ('array', 'tuple', 'set', 'frozenset', 'dict') or vtype in ('array', 'tuple', 'set', 'frozenset', 'dict'):
                    self._emit_collection_to_di(var_info)
                elif rt in ('string', 'str') or (rt in ('unknown', 'str_ptr') and (vtype == 'string' or var_info.get('ever_string'))):
                    self.parent.asm_code.extend([f"    mov si, var_{vid}", "    call copy_string_to_di"])
                    self.parent.used_functions.add('copy_string_to_di')
                elif rt == 'str_ptr' or (rt == 'unknown' and vtype == 'str_ptr'):
                    self.parent.asm_code.extend([f"    mov si, [var_{vid}]", "    call copy_string_to_di"])
                    self.parent.used_functions.add('copy_string_to_di')
                elif rt == 'complex' or vtype == 'complex':
                    self.parent.asm_code.extend([
                        f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]",
                        f"    mov bx, [var_{vid}+4]", f"    mov cx, [var_{vid}+6]",
                        "    push di",
                    ])
                    self._emit_conv_and_copy_to_di('complex_to_string', ('float_to_string', 'int_to_string'))
                elif rt == 'bool' or vtype == 'bool':
                    load_ins = [f"    mov al, [var_{vid}]", "    cmp al, 0"] if var_info.get('size', 2) == 1 else [f"    mov ax, [var_{vid}]", "    cmp ax, 0"]
                    self._emit_bool_copy_to_di('fstr_bool', pop_di_first=False, load_ins=load_ins)
                elif rt == 'float' or vtype == 'float':
                    self.parent.asm_code.extend([f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]", "    push di"])
                    self._emit_conv_and_copy_to_di('float_to_string', ('int_to_string',))
                else:
                    if var_info.get('size', 1) == 1 and not var_info.get('ever_string'):
                        self.parent.asm_code.extend([f"    mov al, [var_{vid}]", "    xor ah, ah"])
                    else:
                        self.parent.asm_code.append(f"    mov ax, [var_{vid}]")
                    self.parent.asm_code.append("    push di")
                    self._emit_conv_and_copy_to_di('int_to_string')
            elif isinstance(part, StringConcat):
                self.parent.asm_code.append("    push di")
                self.generate_string_concat(part)
                self.parent.asm_code.extend(["    pop di", "    call copy_string_to_di"])
                self.parent.used_functions.add('copy_string_to_di')
            elif isinstance(part, FString):
                self.parent.asm_code.append("    push di")
                self.generate_fstring(part)
                self.parent.asm_code.extend(["    pop di", "    call copy_string_to_di"])
                self.parent.used_functions.add('copy_string_to_di')
            elif isinstance(part, Expression):
                expr_type = self._get_expr_type(part)
                self.parent.asm_code.append("    push di")
                if expr_type == 'string':
                    if part.operator == '*':
                        self.string_gen.generate_string_repeat(part, 'si')
                    elif part.operator == '%':
                        self.string_gen.generate_percent_format(part, 'si')
                    else:
                        self.generate_string_concat(part)
                    self.parent.asm_code.extend(["    pop di", "    call copy_string_to_di"])
                    self.parent.used_functions.add('copy_string_to_di')
                elif expr_type == 'complex':
                    self.generate_complex_expression(part)
                    self._emit_conv_and_copy_to_di('complex_to_string', ('float_to_string', 'int_to_string'))
                elif expr_type == 'float':
                    self.generate_expression(part)
                    self._emit_conv_and_copy_to_di('float_to_string', ('int_to_string',))
                else:
                    self.generate_expression(part, 'ax')
                    self._emit_conv_and_copy_to_di('int_to_string')
            elif isinstance(part, FunctionCall):
                self.parent.asm_code.append("    push di")
                ret_type = self._get_expr_type(part)
                res_reg = self.generate_function_call(
                    part,
                    'si' if ret_type in ('string', 'str_ptr') else ('dx:ax:cx:bx' if ret_type == 'complex' else ('dx:ax' if ret_type == 'float' else 'ax')),
                )
                if ret_type in ('string', 'str_ptr'):
                    if res_reg != 'si':
                        self.parent.asm_code.append(f"    mov si, {res_reg if res_reg else 'ax'}")
                    self.parent.asm_code.extend(["    pop di", "    call copy_string_to_di"])
                    self.parent.used_functions.add('copy_string_to_di')
                elif ret_type == 'complex':
                    self._emit_conv_and_copy_to_di('complex_to_string', ('float_to_string', 'int_to_string'))
                elif ret_type == 'float':
                    self._emit_conv_and_copy_to_di('float_to_string', ('int_to_string',))
                elif ret_type == 'bool':
                    self._emit_bool_copy_to_di('fstr_fcbool', pop_di_first=True)
                else:
                    self._emit_conv_and_copy_to_di('int_to_string')
            elif isinstance(part, MethodCallExpr):
                ret_t = self._get_expr_type(part)
                if ret_t in ('array', 'tuple', 'set', 'frozenset', 'dict'):
                    self._emit_collection_to_di(self._materialize_temp_collection(part))
                elif ret_t in ('string', 'str_ptr'):
                    self.parent.asm_code.append("    push di")
                    self.generate_method_call(part, 'si')
                    self.parent.asm_code.extend(["    pop di", "    call copy_string_to_di"])
                    self.parent.used_functions.add('copy_string_to_di')
                elif ret_t == 'bool':
                    self.parent.asm_code.append("    push di")
                    self.generate_method_call(part, 'ax')
                    self._emit_bool_copy_to_di('fstr_mcbool', pop_di_first=True)
                else:
                    self.parent.asm_code.append("    push di")
                    self.generate_method_call(part, 'ax')
                    self._emit_conv_and_copy_to_di('int_to_string')
            elif isinstance(part, ArrayAccess):
                elem_t = self._get_expr_type(part)
                self.parent.asm_code.append("    push di")
                if elem_t == 'char':
                    self.generate_array_access(part, 'ax')
                    self.parent.asm_code.extend(["    pop di", "    mov [di], al", "    inc di"])
                elif elem_t == 'float':
                    self._load_float_operand(part, 'dx:ax')
                    self._emit_conv_and_copy_to_di('float_to_string', ('int_to_string',))
                elif elem_t == 'bool':
                    self.generate_array_access(part, 'ax')
                    self._emit_bool_copy_to_di('fstr_abool', pop_di_first=True)
                elif elem_t in ('int', 'number'):
                    self.generate_array_access(part, 'ax')
                    self._emit_conv_and_copy_to_di('int_to_string')
                else:
                    self.generate_array_access(part, 'si')
                    self.parent.asm_code.extend(["    pop di", "    call copy_string_to_di"])
                    self.parent.used_functions.add('copy_string_to_di')
            elif isinstance(part, AttributeAccess):
                attr_t = self._get_expr_type(part)
                self.parent.asm_code.append("    push di")
                if attr_t in ('string', 'str_ptr'):
                    self.generate_attribute_access(part, 'si')
                    self.parent.asm_code.extend(["    pop di", "    call copy_string_to_di"])
                    self.parent.used_functions.add('copy_string_to_di')
                elif attr_t == 'float':
                    self.generate_attribute_access(part, 'dx:ax')
                    self._emit_conv_and_copy_to_di('float_to_string', ('int_to_string',))
                elif attr_t == 'bool':
                    self.generate_attribute_access(part, 'ax')
                    self._emit_bool_copy_to_di('fstr_atbool', pop_di_first=True)
                else:
                    self.generate_attribute_access(part, 'ax')
                    self._emit_conv_and_copy_to_di('int_to_string')
            elif isinstance(part, ModuleAttribute):
                val = get_module_constant(part.module, part.attribute, strict=True)
                if val is not None:
                    if part.module == 'color':
                        self.parent.asm_code.extend([
                            "    mov byte [di], 0x1B", "    inc di",
                            f"    mov byte [di], {val}", "    inc di",
                        ])
                    else:
                        self.parent.asm_code.extend(["    push di", f"    mov ax, {val}"])
                        self._emit_conv_and_copy_to_di('int_to_string')
        self.parent.asm_code.extend([
            "    mov byte [di], 0",
            "    pop si",
            "    pop ax",
            "    push es",
            "    xor bx, bx",
            "    mov es, bx",
            "    mov [es:0x04F0], ax",
            "    pop es",
            "    mov ax, si",
        ])

    def _get_python_type_label(self, node) -> str:
        t = self._get_expr_type(node)
        if t in ('string', 'str_ptr', 'char'):
            return 'str'
        if t in ('int', 'number'):
            return 'int'
        if t == 'array':
            return 'list'
        return t

    def _is_string_compatible(self, node) -> bool:
        if isinstance(node, ModuleAttribute) and node.module == 'color':
            return True
        return self._get_expr_type(node) in ('string', 'str_ptr', 'char')

    def _validate_string_concat(self, node):
        if isinstance(node, StringConcat):
            self._validate_string_concat(node.left)
            self._validate_string_concat(node.right)
            l_ok = self._is_string_compatible(node.left)
            r_ok = self._is_string_compatible(node.right)
            if l_ok and not r_ok:
                raise TypeError(f'can only concatenate str (not "{self._get_python_type_label(node.right)}") to str')
            if r_ok and not l_ok:
                raise TypeError(f"unsupported operand type(s) for +: '{self._get_python_type_label(node.left)}' and 'str'")
        elif isinstance(node, Expression):
            self._validate_string_concat(node.left)
            self._validate_string_concat(node.right)
            l_ok = self._is_string_compatible(node.left)
            r_ok = self._is_string_compatible(node.right)
            if node.operator == '+':
                if l_ok and not r_ok:
                    raise TypeError(f'can only concatenate str (not "{self._get_python_type_label(node.right)}") to str')
                if r_ok and not l_ok:
                    raise TypeError(f"unsupported operand type(s) for +: '{self._get_python_type_label(node.left)}' and 'str'")
            elif node.operator == '*' and (
                (l_ok and self._get_expr_type(node.right) in ('int', 'number', 'bool'))
                or (r_ok and self._get_expr_type(node.left) in ('int', 'number', 'bool'))
            ):
                pass
            elif node.operator == '%' and l_ok:
                pass
            elif l_ok or r_ok:
                l_py = 'str' if l_ok else self._get_python_type_label(node.left)
                r_py = 'str' if r_ok else self._get_python_type_label(node.right)
                raise TypeError(f"unsupported operand type(s) for {node.operator}: '{l_py}' and '{r_py}'")

    def generate_string_concat(self, concat: Union[StringConcat, Expression]):
        if isinstance(concat, Expression) and concat.operator == '*':
            self.string_gen.generate_string_repeat(concat, 'si')
            return
        if isinstance(concat, Expression) and concat.operator == '%':
            self.string_gen.generate_percent_format(concat, 'si')
            return
        self._validate_string_concat(concat)
        self.parent.used_functions.add('string_concat')
        concat_id = self.parent.string_concat_counter
        self.parent.string_concat_counter += 1
        self.parent.asm_code.append(f"    ; Конкатенация строк #{concat_id}")
        self.emit_alloc_str_buffer()
        self._emit_concat_recursive(concat, concat_id)
        self.parent.asm_code.extend([
            "    mov byte [di], 0",
            "    pop si",
            "    mov ax, si",
            "",
        ])

    def _emit_concat_recursive(self, node, concat_id: int):
        if isinstance(node, StringConcat) or (isinstance(node, Expression) and node.operator == '+'):
            self._emit_concat_recursive(node.left, concat_id)
            self._emit_concat_recursive(node.right, concat_id)
        else:
            part_index = getattr(self.parent, 'concat_part_counter', 0)
            self.parent.concat_part_counter = part_index + 1
            self._generate_concat_part(node, False, concat_id, part_index)

    def _generate_concat_part(self, part, is_first: bool, concat_id: int, part_index: int):
        self.parent.asm_code.append("    push di")
        if isinstance(part, BooleanLiteral) or (isinstance(part, bool) and not isinstance(part, int)):
            b_val = part.value if isinstance(part, BooleanLiteral) else part
            self.parent.asm_code.append(f"    mov si, {self.parent.data_gen.add_string('True' if b_val else 'False')}")
        elif isinstance(part, str):
            self.parent.asm_code.append(f"    mov si, {self.parent.data_gen.add_string(part)}")
        elif isinstance(part, (ArrayLiteral, TupleLiteral, DictLiteral)):
            self.parent.asm_code.append("    pop di")
            self._emit_collection_to_di(self._materialize_temp_collection(part))
            return
        elif isinstance(part, Variable):
            var_info = self.parent.data_gen.get_variable(part.name)
            rt = self.parent.current_var_types.get(part.name, var_info.get('type', 'number'))
            vtype = var_info.get('type')
            vid = var_info['id']
            if rt in ('array', 'tuple', 'dict') or vtype in ('array', 'tuple', 'dict'):
                self.parent.asm_code.append("    pop di")
                self._emit_collection_to_di(var_info)
                return
            elif rt == 'string' or vtype == 'string':
                self.parent.asm_code.append(f"    mov si, var_{vid}")
            elif rt == 'str_ptr' or vtype == 'str_ptr':
                self.parent.asm_code.append(f"    mov si, [var_{vid}]")
            elif rt == 'bool' or vtype == 'bool':
                lbl = self.parent.get_new_label_id()
                t_lbl = self.parent.data_gen.add_string("True")
                f_lbl = self.parent.data_gen.add_string("False")
                load_ins = [f"    mov al, [var_{vid}]", "    cmp al, 0"] if var_info.get('size', 2) == 1 else [f"    mov ax, [var_{vid}]", "    cmp ax, 0"]
                self.parent.asm_code.extend([
                    *load_ins,
                    f"    jne .concat_bool_true_{lbl}",
                    f"    mov si, {f_lbl}",
                    f"    jmp .concat_bool_done_{lbl}",
                    f".concat_bool_true_{lbl}:",
                    f"    mov si, {t_lbl}",
                    f".concat_bool_done_{lbl}:",
                ])
            elif rt == 'complex' or vtype == 'complex':
                self.parent.data_gen.require_str_buffer()
                self.parent.asm_code.extend([
                    f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]",
                    f"    mov bx, [var_{vid}+4]", f"    mov cx, [var_{vid}+6]",
                    "    mov di, str_buffer_temp", "    call complex_to_string", "    mov si, str_buffer_temp",
                ])
                self.parent.used_functions.update(['complex_to_string', 'float_to_string', 'int_to_string'])
            elif rt == 'float' or vtype == 'float':
                self.parent.data_gen.require_str_buffer()
                self.parent.asm_code.extend([
                    f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]",
                    "    mov di, str_buffer_temp", "    call float_to_string", "    mov si, str_buffer_temp",
                ])
                self.parent.used_functions.update(['float_to_string', 'int_to_string'])
            else:
                self.parent.data_gen.require_str_buffer()
                self.parent.asm_code.extend([
                    f"    mov ax, [var_{vid}]", "    mov di, str_buffer_temp",
                    "    call int_to_string", "    mov si, str_buffer_temp",
                ])
                self.parent.used_functions.add('int_to_string')
        elif isinstance(part, ArrayAccess):
            elem_t = self._get_expr_type(part)
            if elem_t == 'char':
                self.generate_array_access(part, 'ax')
                self.parent.asm_code.extend(["    pop di", "    mov [di], al", "    inc di"])
                return
            elif elem_t in ('string', 'str_ptr'):
                self.generate_array_access(part, 'si')
            else:
                self._load_string_arg(part, 'si')
        elif isinstance(part, FunctionCall):
            ret_t = self._get_expr_type(part)
            if ret_t in ('string', 'str_ptr'):
                res_reg = self.generate_function_call(part, 'si')
                if res_reg != 'si':
                    self.parent.asm_code.append(f"    mov si, {res_reg if res_reg else 'ax'}")
            else:
                self._load_string_arg(part, 'si')
        elif isinstance(part, FString):
            self.generate_fstring(part)
        elif isinstance(part, ModuleAttribute):
            val = get_module_constant(part.module, part.attribute, strict=True)
            if val is not None:
                if part.module == 'color':
                    self.parent.asm_code.extend([
                        "    pop di", "    mov byte [di], 0x1B", "    inc di",
                        f"    mov byte [di], {val}", "    inc di",
                    ])
                    return
                self.parent.asm_code.extend([
                    f"    mov ax, {val}", "    mov di, str_buffer_temp",
                    "    call int_to_string", "    mov si, str_buffer_temp",
                ])
                self.parent.used_functions.add('int_to_string')
        else:
            self._load_string_arg(part, 'si')
        self.parent.asm_code.append("    pop di")
        lbl = f"copy_part_{concat_id}_{part_index}"
        self.parent.asm_code.extend([
            f"{lbl}:",
            "    lodsb",
            "    or al, al",
            f"    jz {lbl}_done",
            "    stosb",
            f"    jmp {lbl}",
            f"{lbl}_done:",
        ])

    def _emit_zero_div_guard(self, prefix: str, msg: str, is_float: bool = False):
        if not getattr(self.parent, 'has_exceptions', False):
            return
        z_ok = f".{prefix}_ok_{self.parent.get_new_label_id()}"
        msg_lbl = self.parent.data_gen.add_string(msg)
        if is_float:
            self.parent.asm_code.extend(["    mov si, bx", "    or si, cx"])
        else:
            self.parent.asm_code.append("    test bx, bx")
        self.parent.asm_code.extend([
            f"    jnz {z_ok}",
            f"    mov word [exc_msg], {msg_lbl}",
            "    mov word [exc_obj], 0",
            "    mov word [exc_type], 4",
            "    call raise_dispatch",
            f"{z_ok}:",
        ])
        self.parent.used_functions.add('raise_dispatch')

    def _emit_float_binary_op(self, expr: Expression):
        if isinstance(expr.right, (int, FloatLiteral)):
            self._load_float_operand(expr.left, 'dx:ax')
            self._load_float_operand(expr.right, 'cx:bx')
        else:
            self._load_float_operand(expr.left, 'dx:ax')
            self.parent.asm_code.extend(["    push dx", "    push ax"])
            self._load_float_operand(expr.right, 'cx:bx')
            self.parent.asm_code.extend(["    pop ax", "    pop dx"])

        op = expr.operator
        mapped = self._FLOAT_BINOP_RUNTIME_MAP.get(op)
        if isinstance(mapped, tuple):
            self.parent.asm_code.extend(mapped)
        elif isinstance(mapped, str):
            if op in ('/', '//'):
                self._emit_zero_div_guard('fdiv', "float division by zero", is_float=True)
            self.parent.asm_code.append(f"    call {mapped}")
            self.parent.used_functions.add(mapped)
            if op == '//':
                self.parent.asm_code.append("    xor ax, ax")
        elif op == '**':
            lbl = self.parent.get_new_label_id()
            self.parent.asm_code.extend([
                "    push si",
                "    mov si, cx",
                "    mov bx, ax",
                "    mov cx, dx",
                "    mov dx, 1",
                "    xor ax, ax",
                "    cmp si, 0",
                f"    jge .fpow_loop_{lbl}",
                "    neg si",
                f".fpow_neg_loop_{lbl}:",
                "    cmp si, 0",
                f"    jle .fpow_neg_div_{lbl}",
                "    call float_mul",
                "    dec si",
                f"    jmp .fpow_neg_loop_{lbl}",
                f".fpow_neg_div_{lbl}:",
                "    mov bx, ax",
                "    mov cx, dx",
                "    mov dx, 1",
                "    xor ax, ax",
                "    call float_div",
                f"    jmp .fpow_done_{lbl}",
                f".fpow_loop_{lbl}:",
                "    cmp si, 0",
                f"    jle .fpow_done_{lbl}",
                "    call float_mul",
                "    dec si",
                f"    jmp .fpow_loop_{lbl}",
                f".fpow_done_{lbl}:",
                "    pop si",
            ])
            self.parent.used_functions.update(['float_mul', 'float_div'])
        elif op == '%':
            self.parent.asm_code.extend([
                "    push dx", "    push ax", "    push cx", "    push bx",
                "    call float_div",
                "    xor ax, ax",
                "    pop bx", "    pop cx",
                "    call float_mul",
                "    mov bx, ax", "    mov cx, dx",
                "    pop ax", "    pop dx",
                "    sub ax, bx", "    sbb dx, cx",
            ])
            self.parent.used_functions.update(['float_div', 'float_mul'])

    def _load_int32_left(self, node, unsigned: bool = False):
        is_u = unsigned or self._is_unsigned_expr(node)
        ext_dx = "    xor dx, dx" if is_u else "    cwd"
        if isinstance(node, int):
            self.parent.asm_code.extend([f"    mov ax, {node & 0xFFFF}", ext_dx])
        elif isinstance(node, Variable):
            var_info = self.parent.data_gen.get_variable(node.name)
            sz = var_info.get('size', 1)
            vid = var_info['id']
            v_u = is_u or self._is_unsigned_var_name(node.name, var_info)
            v_ext_dx = "    xor dx, dx" if v_u else "    cwd"
            if sz == 4:
                self.parent.asm_code.extend([f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]"])
            elif sz == 2:
                self.parent.asm_code.extend([f"    mov ax, [var_{vid}]", v_ext_dx])
            elif sz == 1:
                if v_u:
                    self.parent.asm_code.extend([f"    mov al, [var_{vid}]", "    xor ah, ah", "    xor dx, dx"])
                else:
                    self.parent.asm_code.extend([f"    mov al, [var_{vid}]", "    cbw", "    cwd"])
        elif isinstance(node, Expression):
            self.generate_expression(node)
        elif isinstance(node, FunctionCall):
            self.generate_function_call(node)
            self.parent.asm_code.append(ext_dx)
        elif isinstance(node, ArrayAccess):
            self.generate_array_access(node, 'ax')
            self.parent.asm_code.append(ext_dx)
        elif isinstance(node, MethodCallExpr):
            self.generate_method_call(node, 'ax')
            self.parent.asm_code.append(ext_dx)
        elif isinstance(node, AttributeAccess):
            self.generate_attribute_access(node, 'ax')
            self.parent.asm_code.append(ext_dx)

    def _load_int32_right(self, node):
        if isinstance(node, int):
            self.parent.asm_code.extend([f"    mov bx, {node & 0xFFFF}", "    xor cx, cx"])
        elif isinstance(node, Variable):
            var_info = self.parent.data_gen.get_variable(node.name)
            sz = var_info.get('size', 1)
            vid = var_info['id']
            if sz == 4:
                self.parent.asm_code.extend([f"    mov bx, [var_{vid}]", f"    mov cx, [var_{vid}+2]"])
            elif sz == 2:
                self.parent.asm_code.extend([f"    mov bx, [var_{vid}]", "    xor cx, cx"])
            elif sz == 1:
                self.parent.asm_code.extend([f"    mov bl, [var_{vid}]", "    xor bh, bh", "    xor cx, cx"])
        elif isinstance(node, Expression):
            self.generate_expression(node)
            self.parent.asm_code.extend(["    mov bx, ax", "    mov cx, dx"])
        elif isinstance(node, FunctionCall):
            self.generate_function_call(node)
            self.parent.asm_code.extend(["    mov bx, ax", "    xor cx, cx"])
        elif isinstance(node, ArrayAccess):
            self.generate_array_access(node, 'bx')
            self.parent.asm_code.append("    xor cx, cx")
        elif isinstance(node, MethodCallExpr):
            self.generate_method_call(node, 'ax')
            self.parent.asm_code.extend(["    mov bx, ax", "    xor cx, cx"])
        elif isinstance(node, AttributeAccess):
            self.generate_attribute_access(node, 'bx')
            self.parent.asm_code.append("    xor cx, cx")

    def _emit_int_or_bitwise_op(self, expr: Expression):
        op = expr.operator
        is_u = self._is_unsigned_expr(expr)
        if op == '*' and is_u:
            self.parent.asm_code.append("    mul bx")
        elif op in self._INT_BINOP_TABLE:
            self.parent.asm_code.extend(self._INT_BINOP_TABLE[op])
        elif op in self._BITWISE_OP_TABLE:
            if is_u:
                bw_mnemonic = {'&': 'and', '|': 'or', '^': 'xor'}[op]
                self.parent.asm_code.extend([f"    {bw_mnemonic} ax, bx", "    xor dx, dx"])
            else:
                self.parent.asm_code.extend(self._BITWISE_OP_TABLE[op])
        elif op == '/':
            if is_u:
                self._emit_zero_div_guard('udiv', "division by zero")
                self.parent.asm_code.extend(["    xor dx, dx", "    div bx", "    xor dx, dx"])
            else:
                self._emit_zero_div_guard('idiv', "division by zero")
                self.parent.asm_code.extend(["    cwd", "    idiv bx", "    cwd"])
        elif op == '//':
            if is_u:
                self._emit_zero_div_guard('udiv', "division by zero")
                self.parent.asm_code.extend(["    xor dx, dx", "    div bx", "    xor dx, dx"])
            else:
                self._emit_zero_div_guard('idiv', "division by zero")
                lbl = self.parent.get_new_label_id()
                self.parent.asm_code.extend([
                    "    cwd",
                    "    idiv bx",
                    "    test dx, dx",
                    f"    jz .idiv_fl_done_{lbl}",
                    "    mov cx, dx",
                    "    xor cx, bx",
                    f"    jns .idiv_fl_done_{lbl}",
                    "    dec ax",
                    f".idiv_fl_done_{lbl}:",
                    "    cwd",
                ])
        elif op == '%':
            if is_u:
                self._emit_zero_div_guard('umod', "integer modulo by zero")
                self.parent.asm_code.extend(["    xor dx, dx", "    div bx", "    mov ax, dx", "    xor dx, dx"])
            else:
                self._emit_zero_div_guard('imod', "integer modulo by zero")
                lbl = self.parent.get_new_label_id()
                self.parent.asm_code.extend([
                    "    cwd",
                    "    idiv bx",
                    "    test dx, dx",
                    f"    jz .imod_fl_done_{lbl}",
                    "    mov cx, dx",
                    "    xor cx, bx",
                    f"    jns .imod_fl_done_{lbl}",
                    "    add dx, bx",
                    f".imod_fl_done_{lbl}:",
                    "    mov ax, dx",
                    "    cwd",
                ])
        elif op == '**':
            lbl = self.parent.get_new_label_id()
            self.parent.asm_code.extend([
                "    mov cx, bx",
                "    mov bx, ax",
                "    mov ax, 1",
                f".pow_loop_{lbl}:",
                "    cmp cx, 0",
                f"    jle .pow_done_{lbl}",
                "    mul bx" if is_u else "    imul bx",
                "    dec cx",
                f"    jmp .pow_loop_{lbl}",
                f".pow_done_{lbl}:",
                "    xor dx, dx" if is_u else "    cwd",
            ])
        elif op == '>>':
            hi_shift = "shr" if is_u else "sar"
            if isinstance(expr.right, int) and not isinstance(expr.right, bool):
                if 1 <= expr.right <= 15:
                    self.parent.asm_code.extend([f"    shrd ax, dx, {expr.right}", f"    {hi_shift} dx, {expr.right}"])
                else:
                    self.parent.asm_code.extend([f"    mov cl, {expr.right}", "    shrd ax, dx, cl", f"    {hi_shift} dx, cl"])
            else:
                self.parent.asm_code.extend(["    mov cl, bl", "    shrd ax, dx, cl", f"    {hi_shift} dx, cl"])
        elif op == '<<':
            if isinstance(expr.right, int) and not isinstance(expr.right, bool):
                if 1 <= expr.right <= 15:
                    self.parent.asm_code.extend([f"    shld dx, ax, {expr.right}", f"    shl ax, {expr.right}"])
                else:
                    self.parent.asm_code.extend([f"    mov cl, {expr.right}", "    shld dx, ax, cl", "    shl ax, cl"])
            else:
                self.parent.asm_code.extend(["    mov cl, bl", "    shld dx, ax, cl", "    shl ax, cl"])

    def _can_emit_int_rhs_fast(self, expr: Expression, expr_type: str) -> bool:
        if not isinstance(expr, Expression) or expr_type not in ('int', 'number', 'bool'):
            return False
        op = expr.operator
        rhs = expr.right
        if isinstance(expr.left, int) and isinstance(rhs, int) and op not in ('>>', '<<'):
            return False
        if isinstance(rhs, int) and not isinstance(rhs, bool):
            if op in ('+', '-', '&', '|', '^'):
                return True
            if op in ('>>', '<<') and 1 <= rhs <= 15:
                return True
        elif isinstance(rhs, Variable) and op in ('+', '-', '&', '|', '^'):
            if rhs.name not in getattr(self.parent, 'deleted_vars', set()):
                var_info = self.parent.data_gen.get_variable(rhs.name)
                if var_info.get('size', 1) in (2, 4):
                    return True
        return False

    def _emit_int_rhs_fast(self, expr: Expression):
        op = expr.operator
        rhs = expr.right
        is_u = self._is_unsigned_expr(expr)
        ext_dx = "    xor dx, dx" if is_u else "    cwd"
        hi_shift = "shr" if is_u else "sar"
        if isinstance(rhs, int) and not isinstance(rhs, bool):
            imm = rhs & 0xFFFF
            if op == '+':
                self.parent.asm_code.extend([f"    add ax, {imm}", "    adc dx, 0"])
            elif op == '-':
                self.parent.asm_code.extend([f"    sub ax, {imm}", "    sbb dx, 0"])
            elif op == '&':
                self.parent.asm_code.extend([f"    and ax, {imm}", ext_dx])
            elif op == '|':
                self.parent.asm_code.extend([f"    or ax, {imm}", ext_dx])
            elif op == '^':
                self.parent.asm_code.extend([f"    xor ax, {imm}", ext_dx])
            elif op == '>>':
                self.parent.asm_code.extend([f"    shrd ax, dx, {rhs}", f"    {hi_shift} dx, {rhs}"])
            elif op == '<<':
                self.parent.asm_code.extend([f"    shld dx, ax, {rhs}", f"    shl ax, {rhs}"])
        elif isinstance(rhs, Variable):
            var_info = self.parent.data_gen.get_variable(rhs.name)
            sz = var_info.get('size', 1)
            vid = var_info['id']
            if sz == 4:
                if op == '+':
                    self.parent.asm_code.extend([f"    add ax, [var_{vid}]", f"    adc dx, [var_{vid}+2]"])
                elif op == '-':
                    self.parent.asm_code.extend([f"    sub ax, [var_{vid}]", f"    sbb dx, [var_{vid}+2]"])
                elif op == '&':
                    self.parent.asm_code.extend([f"    and ax, [var_{vid}]", ext_dx])
                elif op == '|':
                    self.parent.asm_code.extend([f"    or ax, [var_{vid}]", ext_dx])
                elif op == '^':
                    self.parent.asm_code.extend([f"    xor ax, [var_{vid}]", ext_dx])
            else:
                if op == '+':
                    self.parent.asm_code.extend([f"    add ax, [var_{vid}]", "    adc dx, 0"])
                elif op == '-':
                    self.parent.asm_code.extend([f"    sub ax, [var_{vid}]", "    sbb dx, 0"])
                elif op == '&':
                    self.parent.asm_code.extend([f"    and ax, [var_{vid}]", ext_dx])
                elif op == '|':
                    self.parent.asm_code.extend([f"    or ax, [var_{vid}]", ext_dx])
                elif op == '^':
                    self.parent.asm_code.extend([f"    xor ax, [var_{vid}]", ext_dx])

    def _expr_needs_dx32(self, node) -> bool:
        """True if evaluating node requires 32-bit DX:AX intermediate precision (e.g. '>>', float, complex, or 32-bit vars)."""
        if isinstance(node, Expression):
            if node.operator == '>>':
                return True
            nt = self._get_expr_type(node)
            if nt in ('float', 'complex', 'u32', 'i32', 'uint32', 'int32', 'string', 'array', 'tuple', 'set', 'frozenset', 'dict'):
                return True
            return self._expr_needs_dx32(node.left) or self._expr_needs_dx32(node.right)
        if isinstance(node, Variable):
            if node.name not in getattr(self.parent, 'deleted_vars', set()) and node.name != 'None':
                if self.parent.data_gen.get_variable(node.name).get('size', 1) > 2:
                    return True
        if isinstance(node, (FloatLiteral, ComplexLiteral, StringConcat)):
            return True
        return False

    def _load_int16_left(self, node, unsigned: bool = False):
        is_u = unsigned or self._is_unsigned_expr(node)
        if isinstance(node, int):
            imm = node & 0xFFFF
            self.parent.asm_code.append("    xor ax, ax" if imm == 0 else f"    mov ax, {imm}")
        elif isinstance(node, Variable):
            var_info = self.parent.data_gen.get_variable(node.name)
            sz = var_info.get('size', 1)
            vid = var_info['id']
            v_u = is_u or self._is_unsigned_var_name(node.name, var_info)
            if sz >= 2:
                self.parent.asm_code.append(f"    mov ax, [var_{vid}]")
            else:
                self.parent.asm_code.extend([
                    f"    mov al, [var_{vid}]",
                    "    xor ah, ah" if v_u else "    cbw",
                ])
        elif isinstance(node, Expression):
            self._generate_int16_expr(node)
        elif isinstance(node, FunctionCall):
            self.generate_function_call(node, 'ax')
        elif isinstance(node, ArrayAccess):
            self.generate_array_access(node, 'ax')
        elif isinstance(node, MethodCallExpr):
            self.generate_method_call(node, 'ax')
        elif isinstance(node, AttributeAccess):
            self.generate_attribute_access(node, 'ax')
        else:
            self._generate_value_to_reg(node, 'ax')

    def _load_int16_right(self, node):
        if isinstance(node, int):
            imm = node & 0xFFFF
            self.parent.asm_code.append("    xor bx, bx" if imm == 0 else f"    mov bx, {imm}")
        elif isinstance(node, Variable):
            var_info = self.parent.data_gen.get_variable(node.name)
            sz = var_info.get('size', 1)
            vid = var_info['id']
            if sz >= 2:
                self.parent.asm_code.append(f"    mov bx, [var_{vid}]")
            else:
                v_u = self._is_unsigned_var_name(node.name, var_info)
                if v_u:
                    self.parent.asm_code.extend([f"    mov bl, [var_{vid}]", "    xor bh, bh"])
                else:
                    self.parent.asm_code.extend(["    push ax", f"    mov al, [var_{vid}]", "    cbw", "    mov bx, ax", "    pop ax"])
        elif isinstance(node, Expression):
            self._generate_int16_expr(node)
            self.parent.asm_code.append("    mov bx, ax")
        elif isinstance(node, FunctionCall):
            self.generate_function_call(node, 'ax')
            self.parent.asm_code.append("    mov bx, ax")
        elif isinstance(node, ArrayAccess):
            self.generate_array_access(node, 'bx')
        elif isinstance(node, MethodCallExpr):
            self.generate_method_call(node, 'ax')
            self.parent.asm_code.append("    mov bx, ax")
        elif isinstance(node, AttributeAccess):
            self.generate_attribute_access(node, 'bx')
        else:
            self._generate_value_to_reg(node, 'bx')

    def _generate_int16_expr(self, expr: Expression):
        expr_type = self._get_expr_type(expr)
        op = expr.operator
        rhs = expr.right
        is_u = self._is_unsigned_expr(expr)

        # Fast inline RHS without touching BX or CX
        can_fast = False
        if not (isinstance(expr.left, int) and isinstance(rhs, int) and op not in ('>>', '<<')):
            if isinstance(rhs, int) and not isinstance(rhs, bool):
                if op in ('+', '-', '&', '|', '^') or (op == '<<' and 0 <= rhs <= 15):
                    can_fast = True
            elif isinstance(rhs, Variable) and op in ('+', '-', '&', '|', '^'):
                if rhs.name not in getattr(self.parent, 'deleted_vars', set()):
                    if self.parent.data_gen.get_variable(rhs.name).get('size', 1) == 2:
                        can_fast = True

        if can_fast:
            lhs_preserves_bx_cx = isinstance(expr.left, (int, Variable, Expression))
            if not lhs_preserves_bx_cx:
                self.parent.asm_code.extend(["    push bx", "    push cx"])
            self._load_int16_left(expr.left, unsigned=is_u)
            if isinstance(rhs, int) and not isinstance(rhs, bool):
                imm = rhs & 0xFFFF
                if op == '+':
                    if imm == 1:
                        self.parent.asm_code.append("    inc ax")
                    elif imm != 0:
                        self.parent.asm_code.append(f"    add ax, {imm}")
                elif op == '-':
                    if imm == 1:
                        self.parent.asm_code.append("    dec ax")
                    elif imm != 0:
                        self.parent.asm_code.append(f"    sub ax, {imm}")
                elif op == '&':
                    self.parent.asm_code.append("    xor ax, ax" if imm == 0 else (f"    and ax, {imm}" if imm != 0xFFFF else "    nop"))
                elif op == '|':
                    if imm != 0:
                        self.parent.asm_code.append(f"    or ax, {imm}")
                elif op == '^':
                    if imm != 0:
                        self.parent.asm_code.append(f"    xor ax, {imm}")
                elif op == '<<':
                    if imm > 0:
                        self.parent.asm_code.append(f"    shl ax, {imm}")
            else:
                vid = self.parent.data_gen.get_variable(rhs.name)['id']
                mnem = {'+': 'add', '-': 'sub', '&': 'and', '|': 'or', '^': 'xor'}[op]
                self.parent.asm_code.append(f"    {mnem} ax, [var_{vid}]")
            if not lhs_preserves_bx_cx:
                self.parent.asm_code.extend(["    pop cx", "    pop bx"])
            return

        needs_cx = op in ('/', '//', '%', '**', '<<') or not isinstance(rhs, (int, Variable, Expression))
        self.parent.asm_code.append("    push bx")
        if needs_cx:
            self.parent.asm_code.append("    push cx")

        is_simple_right = isinstance(rhs, (int, Variable)) and (
            not isinstance(rhs, Variable) or self.parent.data_gen.get_variable(rhs.name).get('size', 1) <= 2
        )
        self._load_int16_left(expr.left, unsigned=is_u)
        if not is_simple_right:
            self.parent.asm_code.append("    push ax")
        self._load_int16_right(rhs)
        if not is_simple_right:
            self.parent.asm_code.append("    pop ax")

        if op == '+':
            self.parent.asm_code.append("    add ax, bx")
        elif op == '-':
            self.parent.asm_code.append("    sub ax, bx")
        elif op == '*':
            self.parent.asm_code.append("    mul bx" if is_u else "    imul bx")
        elif op in ('&', '|', '^'):
            mnem = {'&': 'and', '|': 'or', '^': 'xor'}[op]
            self.parent.asm_code.append(f"    {mnem} ax, bx")
        elif op == '<<':
            if isinstance(rhs, int) and not isinstance(rhs, bool):
                if rhs > 0:
                    if rhs <= 15:
                        self.parent.asm_code.append(f"    shl ax, {rhs}")
                    else:
                        self.parent.asm_code.append("    xor ax, ax")
            else:
                self.parent.asm_code.extend(["    mov cl, bl", "    shl ax, cl"])
        else:
            self._emit_int_or_bitwise_op(expr)

        if needs_cx:
            self.parent.asm_code.append("    pop cx")
        self.parent.asm_code.append("    pop bx")

    def generate_expression(self, expr: Union[Expression, StringConcat], target_reg: str = 'ax'):
        if isinstance(expr, Expression):
            l_t = self._get_expr_type(expr.left)
            r_t = self._get_expr_type(expr.right)
            col_types = ('array', 'tuple', 'dict', 'set', 'frozenset')
            if (l_t in col_types or r_t in col_types) and l_t != r_t:
                is_seq_mul = expr.operator == '*' and (
                    (l_t in ('array', 'tuple') and r_t in ('int', 'bool'))
                    or (r_t in ('array', 'tuple') and l_t in ('int', 'bool'))
                )
                is_set_op = expr.operator in ('|', '&', '-', '^') and l_t in ('set', 'frozenset') and r_t in ('set', 'frozenset')
                is_str_mod = expr.operator == '%' and l_t in ('string', 'str_ptr', 'char')
                if not is_seq_mul and not is_set_op and not is_str_mod:
                    raise TypeError(
                        f"unsupported operand type(s) for {expr.operator}: "
                        f"'{self._get_python_type_label(expr.left)}' and '{self._get_python_type_label(expr.right)}'"
                    )
        expr_type = self._get_expr_type(expr)
        if isinstance(expr, Expression) and expr_type == 'complex':
            self.generate_complex_expression(expr)
            return
        if (
            isinstance(expr, Expression)
            and expr_type in ('int', 'number', 'bool', 'u8', 'i8', 'u16', 'i16')
            and not self._expr_needs_dx32(expr)
        ):
            self._generate_int16_expr(expr)
            return
        is_expr_u = isinstance(expr, Expression) and self._is_unsigned_expr(expr)
        if isinstance(expr, Expression) and self._can_emit_int_rhs_fast(expr, expr_type):
            lhs_preserves_bx_cx = isinstance(expr.left, (int, Variable, Expression))
            if not lhs_preserves_bx_cx:
                self.parent.asm_code.extend(["    push bx", "    push cx"])
            self._load_int32_left(expr.left, unsigned=is_expr_u)
            self._emit_int_rhs_fast(expr)
            if not lhs_preserves_bx_cx:
                self.parent.asm_code.extend(["    pop cx", "    pop bx"])
            return
        self.parent.asm_code.extend(["    push bx", "    push cx"])
        if isinstance(expr, Expression) and expr.operator == '*' and expr_type == 'string':
            self.string_gen.generate_string_repeat(expr, target_reg)
            self.parent.asm_code.extend(["    pop cx", "    pop bx"])
            return
        if isinstance(expr, Expression) and expr.operator == '%' and expr_type == 'string':
            self.string_gen.generate_percent_format(expr, target_reg)
            self.parent.asm_code.extend(["    pop cx", "    pop bx"])
            return
        if isinstance(expr, StringConcat) or (isinstance(expr, Expression) and expr.operator == '+' and expr_type == 'string'):
            self.generate_string_concat(expr)
            if target_reg not in ('ax', 'si'):
                self.parent.asm_code.append(f"    mov {target_reg}, si")
            self.parent.asm_code.extend(["    pop cx", "    pop bx"])
            return
        if expr_type == 'float':
            self._emit_float_binary_op(expr)
            self.parent.asm_code.extend(["    pop cx", "    pop bx"])
            return

        is_simple_right = isinstance(expr.right, (int, Variable)) and (
            not isinstance(expr.right, Variable) or self.parent.data_gen.get_variable(expr.right.name).get('size', 1) <= 2
        )
        self._load_int32_left(expr.left, unsigned=is_expr_u)
        if not is_simple_right:
            self.parent.asm_code.extend(["    push dx", "    push ax"])
        self._load_int32_right(expr.right)
        if not is_simple_right:
            self.parent.asm_code.extend(["    pop ax", "    pop dx"])

        self._emit_int_or_bitwise_op(expr)
        self.parent.asm_code.extend(["    pop cx", "    pop bx"])

    def _load_complex_operand(self, node, re_pair: str = 'dx:ax', im_pair: str = 'cx:bx'):
        re_hi, re_lo = re_pair.split(':')[0].strip(), re_pair.split(':')[1].strip()
        im_hi, im_lo = im_pair.split(':')[0].strip(), im_pair.split(':')[1].strip()
        if isinstance(node, ComplexLiteral):
            re_val = FloatLiteral.from_float(node.real).value
            im_val = FloatLiteral.from_float(node.imag).value
            self.parent.asm_code.extend([
                f"    mov {re_lo}, {re_val & 0xFFFF}",
                f"    mov {re_hi}, {(re_val >> 16) & 0xFFFF}",
                f"    mov {im_lo}, {im_val & 0xFFFF}",
                f"    mov {im_hi}, {(im_val >> 16) & 0xFFFF}",
            ])
        elif isinstance(node, FloatLiteral):
            self.parent.asm_code.extend([
                f"    mov {re_lo}, {node.value & 0xFFFF}",
                f"    mov {re_hi}, {(node.value >> 16) & 0xFFFF}",
                f"    xor {im_lo}, {im_lo}",
                f"    xor {im_hi}, {im_hi}",
            ])
        elif isinstance(node, BooleanLiteral) or (isinstance(node, bool) and not isinstance(node, int)):
            b_val = 1 if (node.value if isinstance(node, BooleanLiteral) else node) else 0
            self.parent.asm_code.extend([
                f"    mov {re_lo}, 0",
                f"    mov {re_hi}, {b_val}",
                f"    xor {im_lo}, {im_lo}",
                f"    xor {im_hi}, {im_hi}",
            ])
        elif isinstance(node, int):
            self.parent.asm_code.extend([
                f"    mov {re_lo}, 0",
                f"    mov {re_hi}, {node & 0xFFFF}",
                f"    xor {im_lo}, {im_lo}",
                f"    xor {im_hi}, {im_hi}",
            ])
        elif isinstance(node, Variable):
            var_info = self.parent.data_gen.get_variable(node.name)
            rt = self.parent.current_var_types.get(node.name, var_info.get('type', 'number'))
            vid = var_info['id']
            if rt == 'complex' or var_info.get('type') == 'complex':
                self.parent.asm_code.extend([
                    f"    mov {re_lo}, [var_{vid}]",
                    f"    mov {re_hi}, [var_{vid}+2]",
                    f"    mov {im_lo}, [var_{vid}+4]",
                    f"    mov {im_hi}, [var_{vid}+6]",
                ])
            elif rt == 'float' or var_info.get('type') == 'float':
                self.parent.asm_code.extend([
                    f"    mov {re_lo}, [var_{vid}]",
                    f"    mov {re_hi}, [var_{vid}+2]",
                    f"    xor {im_lo}, {im_lo}",
                    f"    xor {im_hi}, {im_hi}",
                ])
            else:
                if var_info.get('size', 1) == 1:
                    self.parent.asm_code.extend([f"    mov al, [var_{vid}]", "    cbw"])
                    if re_hi != 'ax':
                        self.parent.asm_code.append(f"    mov {re_hi}, ax")
                else:
                    self.parent.asm_code.append(f"    mov {re_hi}, [var_{vid}]")
                self.parent.asm_code.extend([
                    f"    xor {re_lo}, {re_lo}",
                    f"    xor {im_lo}, {im_lo}",
                    f"    xor {im_hi}, {im_hi}",
                ])
        elif isinstance(node, Expression) and self._get_expr_type(node) == 'complex':
            self.generate_complex_expression(node)
        elif isinstance(node, FunctionCall) and self._get_expr_type(node) == 'complex':
            self.generate_function_call(node, 'dx:ax:cx:bx')
        else:
            self._load_float_operand(node, 'dx:ax')
            self.parent.asm_code.extend(["    xor bx, bx", "    xor cx, cx"])

    def generate_complex_expression(self, expr: Expression):
        lbl = self.parent.get_new_label_id()
        re1_var = self.parent.data_gen.get_variable(f"__cplx_re1_{lbl}", 'float', 4)
        im1_var = self.parent.data_gen.get_variable(f"__cplx_im1_{lbl}", 'float', 4)
        re2_var = self.parent.data_gen.get_variable(f"__cplx_re2_{lbl}", 'float', 4)
        im2_var = self.parent.data_gen.get_variable(f"__cplx_im2_{lbl}", 'float', 4)

        if expr.operator == '**':
            self._load_complex_operand(expr.left)
            if isinstance(expr.right, int) and not isinstance(expr.right, bool) and expr.right == 2:
                self.parent.asm_code.extend([
                    f"    mov [var_{re1_var['id']}], ax", f"    mov [var_{re1_var['id']}+2], dx",
                    f"    mov [var_{im1_var['id']}], bx", f"    mov [var_{im1_var['id']}+2], cx",
                    "    mov cx, dx", "    mov bx, ax", "    call float_mul",
                    f"    mov [var_{re2_var['id']}], ax", f"    mov [var_{re2_var['id']}+2], dx",
                    f"    mov ax, [var_{im1_var['id']}]", f"    mov dx, [var_{im1_var['id']}+2]",
                    "    mov cx, dx", "    mov bx, ax", "    call float_mul",
                    f"    mov bx, [var_{re2_var['id']}]", f"    mov cx, [var_{re2_var['id']}+2]",
                    "    sub bx, ax", "    sbb cx, dx",
                    f"    mov [var_{re2_var['id']}], bx", f"    mov [var_{re2_var['id']}+2], cx",
                    f"    mov ax, [var_{re1_var['id']}]", f"    mov dx, [var_{re1_var['id']}+2]",
                    f"    mov bx, [var_{im1_var['id']}]", f"    mov cx, [var_{im1_var['id']}+2]",
                    "    call float_mul",
                    "    add ax, ax", "    adc dx, dx",
                    "    mov bx, ax", "    mov cx, dx",
                    f"    mov ax, [var_{re2_var['id']}]", f"    mov dx, [var_{re2_var['id']}+2]",
                ])
                self.parent.used_functions.add('float_mul')
                return
            self.parent.asm_code.extend(["    push dx", "    push ax", "    push cx", "    push bx"])
            self._load_float_operand(expr.right, 'cx:bx')
            acc_re = self.parent.data_gen.get_variable(f"__cplx_are_{lbl}", 'float', 4)
            acc_im = self.parent.data_gen.get_variable(f"__cplx_aim_{lbl}", 'float', 4)
            self.parent.asm_code.extend([
                "    push si", "    mov si, cx", "    pop bx",
                "    pop ax", f"    mov [var_{im1_var['id']}], ax",
                "    pop ax", f"    mov [var_{im1_var['id']}+2], ax",
                "    pop ax", f"    mov [var_{re1_var['id']}], ax",
                "    pop ax", f"    mov [var_{re1_var['id']}+2], ax",
                "    push bx",
                f"    mov word [var_{acc_re['id']}], 0", f"    mov word [var_{acc_re['id']}+2], 1",
                f"    mov word [var_{acc_im['id']}], 0", f"    mov word [var_{acc_im['id']}+2], 0",
                f".cpow_lp_{lbl}:",
                "    cmp si, 0", f"    jle .cpow_done_{lbl}",
                f"    mov ax, [var_{acc_re['id']}]", f"    mov dx, [var_{acc_re['id']}+2]",
                f"    mov bx, [var_{re1_var['id']}]", f"    mov cx, [var_{re1_var['id']}+2]",
                "    call float_mul",
                f"    mov [var_{re2_var['id']}], ax", f"    mov [var_{re2_var['id']}+2], dx",
                f"    mov ax, [var_{acc_im['id']}]", f"    mov dx, [var_{acc_im['id']}+2]",
                f"    mov bx, [var_{im1_var['id']}]", f"    mov cx, [var_{im1_var['id']}+2]",
                "    call float_mul",
                f"    mov bx, [var_{re2_var['id']}]", f"    mov cx, [var_{re2_var['id']}+2]",
                "    sub bx, ax", "    sbb cx, dx",
                f"    mov [var_{re2_var['id']}], bx", f"    mov [var_{re2_var['id']}+2], cx",
                f"    mov ax, [var_{acc_re['id']}]", f"    mov dx, [var_{acc_re['id']}+2]",
                f"    mov bx, [var_{im1_var['id']}]", f"    mov cx, [var_{im1_var['id']}+2]",
                "    call float_mul",
                f"    mov [var_{im2_var['id']}], ax", f"    mov [var_{im2_var['id']}+2], dx",
                f"    mov ax, [var_{acc_im['id']}]", f"    mov dx, [var_{acc_im['id']}+2]",
                f"    mov bx, [var_{re1_var['id']}]", f"    mov cx, [var_{re1_var['id']}+2]",
                "    call float_mul",
                f"    add ax, [var_{im2_var['id']}]", f"    adc dx, [var_{im2_var['id']}+2]",
                f"    mov [var_{acc_im['id']}], ax", f"    mov [var_{acc_im['id']}+2], dx",
                f"    mov ax, [var_{re2_var['id']}]", f"    mov dx, [var_{re2_var['id']}+2]",
                f"    mov [var_{acc_re['id']}], ax", f"    mov [var_{acc_re['id']}+2], dx",
                "    dec si", f"    jmp .cpow_lp_{lbl}",
                f".cpow_done_{lbl}:",
                "    pop si",
                f"    mov ax, [var_{acc_re['id']}]", f"    mov dx, [var_{acc_re['id']}+2]",
                f"    mov bx, [var_{acc_im['id']}]", f"    mov cx, [var_{acc_im['id']}+2]",
            ])
            self.parent.used_functions.add('float_mul')
            return

        if expr.operator == '<<' and isinstance(expr.right, int):
            self._load_complex_operand(expr.left)
            for _ in range(expr.right):
                self.parent.asm_code.extend([
                    "    add ax, ax", "    adc dx, dx",
                    "    add bx, bx", "    adc cx, cx",
                ])
            return

        self._load_complex_operand(expr.left)
        self.parent.asm_code.extend(["    push dx", "    push ax", "    push cx", "    push bx"])
        self._load_complex_operand(expr.right)
        self.parent.asm_code.extend([
            f"    mov [var_{re2_var['id']}], ax", f"    mov [var_{re2_var['id']}+2], dx",
            f"    mov [var_{im2_var['id']}], bx", f"    mov [var_{im2_var['id']}+2], cx",
            "    pop bx", "    pop cx", "    pop ax", "    pop dx",
        ])

        if expr.operator == '+':
            self.parent.asm_code.extend([
                f"    add ax, [var_{re2_var['id']}]", f"    adc dx, [var_{re2_var['id']}+2]",
                f"    add bx, [var_{im2_var['id']}]", f"    adc cx, [var_{im2_var['id']}+2]",
            ])
        elif expr.operator == '-':
            self.parent.asm_code.extend([
                f"    sub ax, [var_{re2_var['id']}]", f"    sbb dx, [var_{re2_var['id']}+2]",
                f"    sub bx, [var_{im2_var['id']}]", f"    sbb cx, [var_{im2_var['id']}+2]",
            ])
        elif expr.operator == '*':
            tmp1 = self.parent.data_gen.get_variable(f"__cplx_t1_{lbl}", 'float', 4)
            tmp2 = self.parent.data_gen.get_variable(f"__cplx_t2_{lbl}", 'float', 4)
            self.parent.asm_code.extend([
                f"    mov [var_{re1_var['id']}], ax", f"    mov [var_{re1_var['id']}+2], dx",
                f"    mov [var_{im1_var['id']}], bx", f"    mov [var_{im1_var['id']}+2], cx",
                f"    mov bx, [var_{re2_var['id']}]", f"    mov cx, [var_{re2_var['id']}+2]",
                "    call float_mul",
                f"    mov [var_{tmp1['id']}], ax", f"    mov [var_{tmp1['id']}+2], dx",
                f"    mov ax, [var_{im1_var['id']}]", f"    mov dx, [var_{im1_var['id']}+2]",
                f"    mov bx, [var_{im2_var['id']}]", f"    mov cx, [var_{im2_var['id']}+2]",
                "    call float_mul",
                f"    mov bx, [var_{tmp1['id']}]", f"    mov cx, [var_{tmp1['id']}+2]",
                "    sub bx, ax", "    sbb cx, dx",
                f"    mov [var_{tmp1['id']}], bx", f"    mov [var_{tmp1['id']}+2], cx",
                f"    mov ax, [var_{re1_var['id']}]", f"    mov dx, [var_{re1_var['id']}+2]",
                f"    mov bx, [var_{im2_var['id']}]", f"    mov cx, [var_{im2_var['id']}+2]",
                "    call float_mul",
                f"    mov [var_{tmp2['id']}], ax", f"    mov [var_{tmp2['id']}+2], dx",
                f"    mov ax, [var_{im1_var['id']}]", f"    mov dx, [var_{im1_var['id']}+2]",
                f"    mov bx, [var_{re2_var['id']}]", f"    mov cx, [var_{re2_var['id']}+2]",
                "    call float_mul",
                f"    add ax, [var_{tmp2['id']}]", f"    adc dx, [var_{tmp2['id']}+2]",
                "    mov bx, ax", "    mov cx, dx",
                f"    mov ax, [var_{tmp1['id']}]", f"    mov dx, [var_{tmp1['id']}+2]",
            ])
            self.parent.used_functions.add('float_mul')
        elif expr.operator == '/':
            tmp1 = self.parent.data_gen.get_variable(f"__cplx_t1_{lbl}", 'float', 4)
            tmp2 = self.parent.data_gen.get_variable(f"__cplx_t2_{lbl}", 'float', 4)
            denom = self.parent.data_gen.get_variable(f"__cplx_den_{lbl}", 'float', 4)
            self.parent.asm_code.extend([
                f"    mov [var_{re1_var['id']}], ax", f"    mov [var_{re1_var['id']}+2], dx",
                f"    mov [var_{im1_var['id']}], bx", f"    mov [var_{im1_var['id']}+2], cx",
                f"    mov ax, [var_{re2_var['id']}]", f"    mov dx, [var_{re2_var['id']}+2]",
                "    mov bx, ax", "    mov cx, dx", "    call float_mul",
                f"    mov [var_{denom['id']}], ax", f"    mov [var_{denom['id']}+2], dx",
                f"    mov ax, [var_{im2_var['id']}]", f"    mov dx, [var_{im2_var['id']}+2]",
                "    mov bx, ax", "    mov cx, dx", "    call float_mul",
                f"    add [var_{denom['id']}], ax", f"    adc [var_{denom['id']}+2], dx",
                f"    mov ax, [var_{re1_var['id']}]", f"    mov dx, [var_{re1_var['id']}+2]",
                f"    mov bx, [var_{re2_var['id']}]", f"    mov cx, [var_{re2_var['id']}+2]",
                "    call float_mul",
                f"    mov [var_{tmp1['id']}], ax", f"    mov [var_{tmp1['id']}+2], dx",
                f"    mov ax, [var_{im1_var['id']}]", f"    mov dx, [var_{im1_var['id']}+2]",
                f"    mov bx, [var_{im2_var['id']}]", f"    mov cx, [var_{im2_var['id']}+2]",
                "    call float_mul",
                f"    add ax, [var_{tmp1['id']}]", f"    adc dx, [var_{tmp1['id']}+2]",
                f"    mov bx, [var_{denom['id']}]", f"    mov cx, [var_{denom['id']}+2]",
                "    call float_div",
                f"    mov [var_{tmp1['id']}], ax", f"    mov [var_{tmp1['id']}+2], dx",
                f"    mov ax, [var_{im1_var['id']}]", f"    mov dx, [var_{im1_var['id']}+2]",
                f"    mov bx, [var_{re2_var['id']}]", f"    mov cx, [var_{re2_var['id']}+2]",
                "    call float_mul",
                f"    mov [var_{tmp2['id']}], ax", f"    mov [var_{tmp2['id']}+2], dx",
                f"    mov ax, [var_{re1_var['id']}]", f"    mov dx, [var_{re1_var['id']}+2]",
                f"    mov bx, [var_{im2_var['id']}]", f"    mov cx, [var_{im2_var['id']}+2]",
                "    call float_mul",
                f"    mov bx, [var_{tmp2['id']}]", f"    mov cx, [var_{tmp2['id']}+2]",
                "    sub bx, ax", "    sbb cx, dx",
                "    mov ax, bx", "    mov dx, cx",
                f"    mov bx, [var_{denom['id']}]", f"    mov cx, [var_{denom['id']}+2]",
                "    call float_div",
                "    mov bx, ax", "    mov cx, dx",
                f"    mov ax, [var_{tmp1['id']}]", f"    mov dx, [var_{tmp1['id']}+2]",
            ])
            self.parent.used_functions.update(['float_mul', 'float_div'])

    def _finish_float_pair_load(self, is_float_val: bool, dest_pair: str, hi_reg: str, lo_reg: str):
        if is_float_val:
            if dest_pair != 'dx:ax':
                self.parent.asm_code.extend([f"    mov {hi_reg}, dx", f"    mov {lo_reg}, ax"])
        else:
            if hi_reg != 'ax':
                self.parent.asm_code.append(f"    mov {hi_reg}, ax")
            self.parent.asm_code.append(f"    xor {lo_reg}, {lo_reg}")

    def _load_float_operand(self, node, dest_pair: str = 'dx:ax'):
        hi_reg, lo_reg = dest_pair.split(':')[0].strip(), dest_pair.split(':')[1].strip()
        if isinstance(node, FloatLiteral):
            self.parent.asm_code.extend([f"    mov {lo_reg}, {node.value & 0xFFFF}", f"    mov {hi_reg}, {(node.value >> 16) & 0xFFFF}"])
        elif isinstance(node, BooleanLiteral) or (isinstance(node, bool) and not isinstance(node, int)):
            b_val = 1 if (node.value if isinstance(node, BooleanLiteral) else node) else 0
            self.parent.asm_code.extend([f"    mov {lo_reg}, 0", f"    mov {hi_reg}, {b_val}"])
        elif isinstance(node, int):
            self.parent.asm_code.extend([f"    mov {lo_reg}, 0", f"    mov {hi_reg}, {node & 0xFFFF}"])
        elif isinstance(node, Variable):
            var_info = self.parent.data_gen.get_variable(node.name)
            rt = self.parent.current_var_types.get(node.name, var_info.get('type', 'number'))
            vid = var_info['id']
            if rt == 'float' or var_info.get('type') == 'float':
                self.parent.asm_code.extend([f"    mov {lo_reg}, [var_{vid}]", f"    mov {hi_reg}, [var_{vid}+2]"])
            else:
                if var_info.get('size', 1) == 1:
                    self.parent.asm_code.extend([f"    mov al, [var_{vid}]", "    cbw"])
                    if hi_reg != 'ax':
                        self.parent.asm_code.append(f"    mov {hi_reg}, ax")
                else:
                    self.parent.asm_code.append(f"    mov {hi_reg}, [var_{vid}]")
                self.parent.asm_code.append(f"    xor {lo_reg}, {lo_reg}")
        elif isinstance(node, ArrayAccess):
            is_fl = self._get_expr_type(node) == 'float'
            self.generate_array_access(node, 'dx:ax' if is_fl else 'ax')
            self._finish_float_pair_load(is_fl, dest_pair, hi_reg, lo_reg)
        elif isinstance(node, FunctionCall):
            is_fl = self._get_expr_type(node) == 'float'
            self.generate_function_call(node, 'dx:ax' if is_fl else 'ax')
            self._finish_float_pair_load(is_fl, dest_pair, hi_reg, lo_reg)
        elif isinstance(node, Expression):
            self.generate_expression(node)
            self._finish_float_pair_load(self._get_expr_type(node) == 'float', dest_pair, hi_reg, lo_reg)
        elif isinstance(node, AttributeAccess):
            is_fl = self._get_expr_type(node) == 'float'
            self.generate_attribute_access(node, 'dx:ax' if is_fl else 'ax')
            self._finish_float_pair_load(is_fl, dest_pair, hi_reg, lo_reg)
        else:
            self._generate_value_to_reg(node, 'ax')
            self._finish_float_pair_load(False, dest_pair, hi_reg, lo_reg)

    def _emit_index_bounds_check(self, length_ref: str, prefix: str):
        neg_lbl = f".{prefix}_nonneg_{self.parent.get_new_label_id()}"
        self.parent.asm_code.extend([
            "    cmp bx, 0",
            f"    jge {neg_lbl}",
            f"    add bx, [{length_ref}]",
            f"{neg_lbl}:",
        ])
        if getattr(self.parent, 'has_exceptions', False):
            ok_lbl = f".{prefix}_ok_{self.parent.get_new_label_id()}"
            err_lbl = f".{prefix}_err_{self.parent.get_new_label_id()}"
            msg_lbl = self.parent.data_gen.add_string("list index out of range")
            self.parent.asm_code.extend([
                "    cmp bx, 0",
                f"    jl {err_lbl}",
                f"    cmp bx, [{length_ref}]",
                f"    jl {ok_lbl}",
                f"{err_lbl}:",
                f"    mov word [exc_msg], {msg_lbl}",
                "    mov word [exc_obj], 0",
                "    mov word [exc_type], 8",
                "    call raise_dispatch",
                f"{ok_lbl}:",
            ])
            self.parent.used_functions.add('raise_dispatch')

    def generate_array_access(self, access: ArrayAccess, target_reg: str = 'ax'):
        if isinstance(access.array, ArrayAccess):
            outer_name = access.array.array
            outer_info = self.parent.data_gen.get_variable(outer_name) if isinstance(outer_name, str) else {}
            tmpl = outer_info.get('inner_template') or outer_info.get('inner_dict_template') or {}
            if isinstance(access.array.index, (str, int)) and outer_info.get('nested_dicts') and access.array.index in outer_info['nested_dicts']:
                tmpl = self.parent.data_gen.get_variable(outer_info['nested_dicts'][access.array.index]) or tmpl
            self.generate_array_access(access.array, 'si')
            if outer_info.get('type') == 'dict':
                self._generate_dict_access(tmpl, access.index, target_reg, base_ptr_reg='si', resolved_val_type=self._get_expr_type(access))
                return
            elem_size = tmpl.get('element_size', 2)
            resolved_et = self._get_expr_type(access)
            self.parent.asm_code.append("    push si")
            self._generate_value_to_reg(access.index, 'bx')
            self.parent.asm_code.append("    pop si")
            self._emit_index_bounds_check('si', 'arr2d')
            if elem_size in _ELEM_SIZE_SHIFT:
                self.parent.asm_code.append(f"    shl bx, {_ELEM_SIZE_SHIFT[elem_size]}")
            self.parent.asm_code.extend(["    add si, 2", "    add si, bx"])
            if resolved_et in ('number', 'int', 'bool'):
                self.parent.asm_code.append("    mov ax, [si+60]" if elem_size == 64 else "    mov ax, [si]")
            elif resolved_et == 'float':
                off = 60 if elem_size == 64 else 0
                if target_reg == 'dx:ax':
                    self.parent.asm_code.extend([f"    mov ax, [si+{off}]", f"    mov dx, [si+{off+2}]"])
                else:
                    self.parent.asm_code.append(f"    mov ax, [si+{off+2}]")
            else:
                self.parent.asm_code.append("    mov ax, si")
            if target_reg in ('al', 'bl', 'cl', 'dl'):
                if target_reg != 'al':
                    self.parent.asm_code.append(f"    mov {target_reg}, al")
            elif target_reg not in ('ax', 'si', 'dx:ax'):
                self.parent.asm_code.append(f"    mov {target_reg}, ax")
            return

        arr_target = access.array.name if isinstance(access.array, Variable) else access.array
        is_str_lit_or_expr = (
            (isinstance(arr_target, str) and not self._is_known_var_name(arr_target))
            or (not isinstance(arr_target, str) and self._get_expr_type(access.array) in ('string', 'str_ptr', 'char'))
        )
        if not isinstance(arr_target, str) and not is_str_lit_or_expr:
            if self._get_expr_type(access.array) in ('array', 'tuple'):
                mat_info = self._materialize_temp_collection(access.array)
                for k, v in self.parent.variables.items():
                    if v is mat_info:
                        arr_target = k
                        break

        arr_info = self.parent.data_gen.get_variable(arr_target) if isinstance(arr_target, str) and not is_str_lit_or_expr else {}
        if arr_info.get('type') == 'range':
            self.parent.collection_gen.generate_range_access(arr_info, access.index, target_reg)
            return
        if is_str_lit_or_expr or arr_info.get('type') in ('string', 'str_ptr', 'number', 'unknown'):
            self.parent._used_str_index = True
            self.parent.used_functions.update(['len_string', 'raise_dispatch'])
            if is_str_lit_or_expr:
                self._load_string_arg(access.array, 'si')
            elif arr_info.get('type') == 'string':
                base_lbl = arr_info.get('label', f"var_{arr_info['id']}")
                self.parent.asm_code.append(f"    mov si, {base_lbl}")
            else:
                self.parent.asm_code.append(f"    mov si, [var_{arr_info['id']}] ; load string pointer")

            idx_simple = isinstance(access.index, int) or (
                isinstance(access.index, Variable)
                and access.index.name not in getattr(self.parent, 'deleted_vars', set())
                and access.index.name != 'None'
                and self.parent.data_gen.get_variable(access.index.name).get('type') not in ('string', 'float', 'complex')
            )
            if idx_simple:
                self._generate_value_to_reg(access.index, 'bx')
            else:
                self.parent.asm_code.append("    push si")
                self._generate_value_to_reg(access.index, 'bx')
                self.parent.asm_code.append("    pop si")

            if target_reg == 'si':
                self.parent.data_gen.require_str_buffer()
                self.parent._used_alloc_str_slot = True
                self.parent.asm_code.append("    call str_index_str")
            else:
                self.parent.asm_code.append("    call str_index_ord")
                if target_reg in ('al', 'bl', 'cl', 'dl'):
                    if target_reg != 'al':
                        self.parent.asm_code.append(f"    mov {target_reg}, al")
                elif target_reg not in ('ax', 'dx:ax'):
                    self.parent.asm_code.append(f"    mov {target_reg}, ax")
            return

        if arr_info.get('type') in ('set', 'frozenset'):
            self.parent._emit_runtime_raise(11, f"TypeError: '{arr_info['type']}' object is not subscriptable")
            return

        if arr_info.get('type') not in ('array', 'string', 'tuple', 'dict', 'str_ptr'):
            raise TypeError(f"Переменная '{access.array}' не поддерживает индексацию. Убедитесь в инициализации.")

        if arr_info['type'] == 'dict':
            self._generate_dict_access(arr_info, access.index, target_reg, resolved_val_type=self._get_expr_type(access))
            return

        resolved_et = self._get_expr_type(access)
        if arr_info['type'] == 'string':
            elem_size, elem_type, base_label, offset = 1, 'char', f"var_{arr_info['id']}", 0
        elif arr_info['type'] == 'str_ptr':
            elem_size, elem_type, base_label, offset = 1, 'char', f"[var_{arr_info['id']}]", 0
        else:
            elem_size, elem_type, base_label, offset = arr_info.get('element_size', 64), resolved_et, arr_info['label'], 2
        self._generate_value_to_reg(access.index, 'bx')
        if arr_info['type'] in ('array', 'tuple'):
            self._emit_index_bounds_check(base_label, 'arr_idx')
        if elem_size in _ELEM_SIZE_SHIFT:
            self.parent.asm_code.append(f"    shl bx, {_ELEM_SIZE_SHIFT[elem_size]}")
        self.parent.asm_code.append(f"    mov si, {base_label}")
        if offset > 0:
            self.parent.asm_code.append(f"    add si, {offset}")
        self.parent.asm_code.append("    add si, bx")
        if elem_type in ('number', 'int', 'bool'):
            if elem_size == 1:
                self.parent.asm_code.extend(["    mov al, [si]", "    xor ah, ah"])
            elif elem_size == 2:
                self.parent.asm_code.append("    mov ax, [si]")
            elif elem_size == 4:
                self.parent.asm_code.extend(["    mov ax, [si]", "    mov dx, [si+2]"])
            elif elem_size == 64:
                self.parent.asm_code.append("    mov ax, [si+60]")
        elif elem_type in ('array', 'tuple') and elem_size == 2:
            self.parent.asm_code.append("    mov ax, [si]")
            if target_reg == 'si':
                self.parent.asm_code.append("    mov si, ax")
        elif elem_type == 'float':
            off = 60 if elem_size == 64 else 0
            if target_reg == 'dx:ax':
                self.parent.asm_code.extend([f"    mov ax, [si+{off}]", f"    mov dx, [si+{off+2}]"])
            else:
                self.parent.asm_code.append(f"    mov ax, [si+{off+2}]")
        elif elem_type == 'char':
            self.parent.asm_code.extend(["    mov al, [si]", "    xor ah, ah"])
        else:
            self.parent.asm_code.append("    mov ax, si")
        if target_reg in ('al', 'bl', 'cl', 'dl'):
            if target_reg != 'al':
                self.parent.asm_code.append(f"    mov {target_reg}, al")
        elif target_reg not in ('ax', 'si', 'dx:ax'):
            self.parent.asm_code.append(f"    mov {target_reg}, ax")

    def _generate_dict_access(self, dict_info, index_val, target_reg: str = 'ax', base_ptr_reg: str = None, resolved_val_type: str = None):
        dict_id = getattr(self.parent, 'dict_counter', 0)
        self.parent.dict_counter = dict_id + 1

        label = dict_info.get('label', '')
        key_type = dict_info.get('key_type', 'string')
        key_size = dict_info.get('key_size', 64)
        value_type = resolved_val_type or dict_info.get('value_type', 'number')
        value_size = dict_info.get('value_size', 2)
        val_offset = dict_info.get('val_offset', 4 + dict_info.get('capacity', 16) * key_size)

        if base_ptr_reg:
            base_tmp = self.parent.data_gen.get_variable(f"__dict_base_{dict_id}", 'number', 2)
            self.parent.asm_code.append(f"    mov [var_{base_tmp['id']}], {base_ptr_reg}")

        self._generate_value_to_reg(index_val, 'dx')

        if base_ptr_reg:
            self.parent.asm_code.extend([
                f"    mov di, [var_{base_tmp['id']}]",
                "    mov cx, [di]",
                "    or cx, cx",
                f"    jz .dict_not_found_{dict_id}",
                "    add di, 4",
                "    xor bx, bx",
            ])
        else:
            self.parent.asm_code.extend([
                f"    mov cx, [{label}]",
                "    or cx, cx",
                f"    jz .dict_not_found_{dict_id}",
                f"    mov di, {label}",
                "    add di, 4",
                "    xor bx, bx",
            ])

        if key_type in ('number', 'int', 'bool') or key_size == 2:
            self.parent.asm_code.extend([
                f".dict_find_{dict_id}:",
                "    mov ax, [di]",
                "    cmp ax, dx",
                f"    je .dict_found_{dict_id}",
                f"    add di, {key_size}",
                "    inc bx",
                "    dec cx",
                f"    jnz .dict_find_{dict_id}",
                f"    jmp .dict_not_found_{dict_id}",
            ])
        else:
            self.parent.asm_code.extend([
                f".dict_find_{dict_id}:",
                "    push di",
                "    mov si, dx",
                f".dict_str_cmp_{dict_id}:",
                "    mov al, [si]",
                "    mov ah, [di]",
                "    cmp al, ah",
                f"    jne .dict_str_diff_{dict_id}",
                "    or al, al",
                f"    jz .dict_str_match_{dict_id}",
                "    inc si",
                "    inc di",
                f"    jmp .dict_str_cmp_{dict_id}",
                f".dict_str_diff_{dict_id}:",
                "    pop di",
                f"    add di, {key_size}",
                "    inc bx",
                "    dec cx",
                f"    jnz .dict_find_{dict_id}",
                f"    jmp .dict_not_found_{dict_id}",
                f".dict_str_match_{dict_id}:",
                "    pop di",
                f"    jmp .dict_found_{dict_id}",
            ])

        self.parent.asm_code.append(f".dict_found_{dict_id}:")
        load_base_si = f"    mov si, [var_{base_tmp['id']}]" if base_ptr_reg else f"    mov si, {label}"
        load_base_ax = f"    mov ax, [var_{base_tmp['id']}]" if base_ptr_reg else f"    mov ax, {label}"
        if value_type == 'float' and value_size == 4:
            self.parent.asm_code.extend([
                "    shl bx, 2",
                load_base_si,
                f"    add si, {val_offset}",
                "    add si, bx",
                *(["    mov ax, [si]", "    mov dx, [si+2]"] if target_reg == 'dx:ax' else ["    mov ax, [si+2]"]),
                f"    jmp .dict_end_{dict_id}",
            ])
        elif value_size == 2:
            self.parent.asm_code.extend([
                "    shl bx, 1",
                load_base_si,
                f"    add si, {val_offset}",
                "    add si, bx",
                "    mov ax, [si]",
                f"    jmp .dict_end_{dict_id}",
            ])
        elif value_size == 1:
            self.parent.asm_code.extend([
                load_base_si,
                f"    add si, {val_offset}",
                "    add si, bx",
                "    mov al, [si]",
                "    xor ah, ah",
                f"    jmp .dict_end_{dict_id}",
            ])
        else:
            if value_size in _ELEM_SIZE_SHIFT:
                self.parent.asm_code.append(f"    shl bx, {_ELEM_SIZE_SHIFT[value_size]}")
            else:
                self.parent.asm_code.extend([
                    "    mov ax, bx",
                    f"    mov cx, {value_size}",
                    "    mul cx",
                    "    mov bx, ax",
                ])
            if value_size == 64 and value_type in ('number', 'int', 'bool'):
                self.parent.asm_code.extend([
                    load_base_si, f"    add si, {val_offset}", "    add si, bx",
                    "    mov ax, [si+60]", f"    jmp .dict_end_{dict_id}",
                ])
            elif value_size == 64 and value_type == 'float':
                self.parent.asm_code.extend([
                    load_base_si, f"    add si, {val_offset}", "    add si, bx",
                    "    mov ax, [si+60]",
                    *(["    mov dx, [si+62]"] if target_reg == 'dx:ax' else ["    mov ax, [si+62]"]),
                    f"    jmp .dict_end_{dict_id}",
                ])
            else:
                self.parent.asm_code.extend([
                    load_base_ax, f"    add ax, {val_offset}", "    add ax, bx",
                    f"    jmp .dict_end_{dict_id}",
                ])

        self.parent.asm_code.append(f".dict_not_found_{dict_id}:")
        if getattr(self.parent, 'has_exceptions', False):
            msg_lbl = self.parent.data_gen.add_string("key not found")
            self.parent.asm_code.extend([
                f"    mov word [exc_msg], {msg_lbl}",
                "    mov word [exc_obj], 0",
                "    mov word [exc_type], 9",
                "    call raise_dispatch",
            ])
            self.parent.used_functions.add('raise_dispatch')
        self.parent.asm_code.extend([
            "    xor ax, ax",
            *(["    xor dx, dx"] if target_reg == 'dx:ax' else []),
            f".dict_end_{dict_id}:",
        ])
        if target_reg in ('al', 'bl', 'cl', 'dl'):
            if target_reg != 'al':
                self.parent.asm_code.append(f"    mov {target_reg}, al")
        elif target_reg not in ('ax', 'dx:ax'):
            self.parent.asm_code.append(f"    mov {target_reg}, ax")

    def _generate_color_or_value_to_reg(self, value, reg: str):
        if isinstance(value, str):
            val = get_module_constant('color', value.upper())
            if val is not None:
                self.parent.asm_code.append(f"    mov {reg}, {val}")
                return
        self._generate_value_to_reg(value, reg)

    def _generate_value_to_reg(self, value, reg: str):
        if isinstance(value, tuple) and len(value) == 2 and value[0] == '__raw_label__':
            self.parent.asm_code.append(f"    mov {reg}, {value[1]}")
            return
        if isinstance(value, ModuleAttribute):
            val = get_module_constant(value.module, value.attribute, strict=True)
            self.parent.asm_code.append(f"    mov {reg}, {val if val is not None else 0}")
            return
        if isinstance(value, str):
            self.parent.asm_code.append(f"    mov {reg}, {self.parent.data_gen.add_string(value)}")
            return
        if isinstance(value, FString):
            self.generate_fstring(value)
            if reg != 'si':
                self.parent.asm_code.append(f"    mov {reg}, si")
            return
        if isinstance(value, BooleanLiteral) or (isinstance(value, bool) and not isinstance(value, int)):
            b_val = 1 if (value.value if isinstance(value, BooleanLiteral) else value) else 0
            self.parent.asm_code.append(f"    mov {reg}, {b_val}")
            return
        if isinstance(value, FloatLiteral):
            self.parent.asm_code.append(f"    mov {reg}, {int(value.to_float()) & 0xFFFF}")
            return
        if isinstance(value, ComplexLiteral):
            self.parent.asm_code.append(f"    mov {reg}, {self.parent.data_gen.add_string(str(value))}")
            return
        if isinstance(value, int):
            self.parent.asm_code.append(f"    mov {reg}, {value & 0xFFFF}")
        elif isinstance(value, Variable):
            if value.name in getattr(self.parent, 'deleted_vars', set()):
                self.parent._emit_runtime_raise(12, f"NameError: name '{value.name}' is not defined")
                return
            if value.name == 'None':
                self.parent.asm_code.append(f"    mov {reg}, {self.parent.data_gen.add_string('None')}")
                return
            if (
                value.name in getattr(self.parent, 'user_functions', {})
                and value.name not in self.parent.variables
                and not (self.parent.current_function and f"{self.parent.current_function}_{value.name}" in self.parent.variables)
            ):
                self.parent.asm_code.append(f"    mov {reg}, user_func_{value.name}_fptr")
                return
            var_info = self.parent.data_gen.get_variable(value.name)
            warn_if_ds_clobbered_var(self.parent, value.name)
            rt = self.parent.current_var_types.get(value.name, var_info.get('type', 'number'))
            vid = var_info['id']
            if var_info.get('type') == 'string' or rt == 'string':
                self.parent.asm_code.append(f"    mov {reg}, var_{vid}")
            elif var_info.get('type') == 'float' or rt == 'float':
                self.parent.asm_code.append(f"    mov {reg}, [var_{vid}+2]")
            elif reg in ('al', 'bl', 'cl', 'dl'):
                self.parent.asm_code.append(f"    mov {reg}, [var_{vid}]")
            else:
                if var_info.get('size', 1) == 1:
                    ext_b = "    xor ah, ah" if self._is_unsigned_var_name(value.name, var_info) else "    cbw"
                    self.parent.asm_code.extend([f"    mov al, [var_{vid}]", ext_b])
                    if reg != 'ax':
                        self.parent.asm_code.append(f"    mov {reg}, ax")
                else:
                    self.parent.asm_code.append(f"    mov {reg}, [var_{vid}]")
        elif isinstance(value, (Condition, LogicalCondition)):
            if reg in ('al', 'bl', 'cl', 'dl'):
                self.parent.cond_gen.generate_condition_value(value, 'ax')
                if reg != 'al':
                    self.parent.asm_code.append(f"    mov {reg}, al")
            else:
                self.parent.cond_gen.generate_condition_value(value, reg)
        elif isinstance(value, (Expression, StringConcat)):
            self.generate_expression(value, 'ax')
            if self._get_expr_type(value) == 'float':
                if reg in ('al', 'bl', 'cl', 'dl'):
                    if reg != 'dl':
                        self.parent.asm_code.append(f"    mov {reg}, dl")
                elif reg != 'dx':
                    self.parent.asm_code.append(f"    mov {reg}, dx")
            else:
                if reg in ('al', 'bl', 'cl', 'dl'):
                    if reg != 'al':
                        self.parent.asm_code.append(f"    mov {reg}, al")
                elif reg != 'ax':
                    self.parent.asm_code.append(f"    mov {reg}, ax")
        elif isinstance(value, FunctionCall):
            if self._get_expr_type(value) == 'float' and reg != 'dx:ax':
                self.generate_function_call(value, 'dx:ax')
                if reg in ('al', 'bl', 'cl', 'dl'):
                    if reg != 'dl':
                        self.parent.asm_code.append(f"    mov {reg}, dl")
                elif reg != 'dx':
                    self.parent.asm_code.append(f"    mov {reg}, dx")
            elif reg in ('al', 'bl', 'cl', 'dl'):
                self.generate_function_call(value, 'ax')
                if reg != 'al':
                    self.parent.asm_code.append(f"    mov {reg}, al")
            else:
                self.generate_function_call(value, reg)
        elif isinstance(value, ArrayAccess):
            if reg in ('al', 'bl', 'cl', 'dl'):
                self.generate_array_access(value, 'ax')
                if reg != 'al':
                    self.parent.asm_code.append(f"    mov {reg}, al")
            else:
                self.generate_array_access(value, reg)
        elif isinstance(value, AttributeAccess):
            self.generate_attribute_access(value, reg)
        elif isinstance(value, ObjectInstantiation):
            self.generate_object_instantiation(value, reg)
        elif isinstance(value, MethodCallExpr):
            self.generate_method_call(value, reg)
        elif isinstance(value, TernaryExpr):
            lbl_id = self.parent.get_new_label_id()
            false_lbl = f".tern_val_f_{lbl_id}"
            end_lbl = f".tern_val_e_{lbl_id}"
            self.parent.cond_gen.generate_condition_check(value.condition, false_lbl)
            self._generate_value_to_reg(value.true_expr, reg)
            self.parent.asm_code.extend([f"    jmp {end_lbl}", f"{false_lbl}:"])
            self._generate_value_to_reg(value.false_expr, reg)
            self.parent.asm_code.append(f"{end_lbl}:")
        elif isinstance(value, SliceExpr):
            self._load_string_arg(value, reg)

    def generate_attribute_access(self, expr: AttributeAccess, target_reg: str = 'ax'):
        self._generate_value_to_reg(expr.object, 'bx')
        offset = self.parent.get_attr_offset(expr.attribute)
        fb_var = getattr(expr, 'fallback_cls_var', None)
        if fb_var:
            lbl_id = self.parent.get_new_label_id()
            fb_info = self.parent.data_gen.get_variable(fb_var)
            self.parent.asm_code.extend([
                f"    mov ax, [bx + {offset}]",
                "    cmp ax, 0",
                f"    jne .attr_has_inst_{lbl_id}",
            ])
            if fb_info.get('type') == 'string' or fb_info.get('ever_string'):
                self.parent.asm_code.append(f"    mov ax, var_{fb_info['id']}")
            else:
                self.parent.asm_code.append(f"    mov ax, [var_{fb_info['id']}]")
            self.parent.asm_code.append(f".attr_has_inst_{lbl_id}:")
            if target_reg not in ('ax', 'dx:ax'):
                self.parent.asm_code.append(f"    mov {target_reg}, ax")
            return

        if target_reg == 'dx:ax':
            self.parent.asm_code.extend([
                f"    mov ax, [bx + {offset}] ; read float attribute {expr.attribute} lo",
                f"    mov dx, [bx + {offset + 2}] ; read float attribute {expr.attribute} hi",
            ])
        else:
            self.parent.asm_code.append(f"    mov {target_reg}, [bx + {offset}] ; read attribute {expr.attribute}")

    def generate_object_instantiation(self, inst: ObjectInstantiation, target_reg: str = 'ax'):
        self.parent.data_gen.require_obj_pool()
        lbl_id = self.parent.get_new_label_id()
        self.parent.asm_code.extend([
            "    mov ax, [obj_pool_ptr]",
            "    cmp ax, obj_pool_end",
            f"    jb .obj_pool_ok_{lbl_id}",
            "    mov ax, obj_pool + 512",
            f".obj_pool_ok_{lbl_id}:",
            "    mov bx, ax",
            "    add bx, 128",
            "    mov [obj_pool_ptr], bx",
            "    push ax",
        ])
        init_func = getattr(inst, 'init_func', None) or f"{inst.class_name}___init__"
        if init_func in getattr(self.parent, 'user_functions', {}):
            tmp_info = self.parent.data_gen.get_variable("__obj_init_self", f"object:{inst.class_name}", 2)
            self.parent.asm_code.append(f"    mov [var_{tmp_info['id']}], ax")
            synth_call = FunctionCall(module=None, function=init_func, args=[Variable("__obj_init_self")] + inst.args)
            self.generate_function_call(synth_call, 'bx')
        self.parent.asm_code.append(f"    pop {target_reg} ; object pointer")

    def _emit_conv_to_str_reg(self, reg: str, conv_fn: str, extra_used: Tuple[str, ...] = ()):
        self.parent.data_gen.require_str_buffer()
        self.parent.asm_code.extend([
            "    mov di, str_buffer_temp",
            f"    call {conv_fn}",
            f"    mov {reg}, str_buffer_temp",
        ])
        self.parent.used_functions.update((conv_fn, *extra_used))

    def _emit_bool_to_str_reg(self, reg: str, prefix: str, load_ins: Optional[list] = None):
        lbl_id = self.parent.get_new_label_id()
        t_lbl = self.parent.data_gen.add_string("True")
        f_lbl = self.parent.data_gen.add_string("False")
        if load_ins:
            self.parent.asm_code.extend(load_ins)
        else:
            self.parent.asm_code.append("    cmp ax, 0")
        self.parent.asm_code.extend([
            f"    jne .{prefix}_t_{lbl_id}",
            f"    mov {reg}, {f_lbl}",
            f"    jmp .{prefix}_d_{lbl_id}",
            f".{prefix}_t_{lbl_id}:",
            f"    mov {reg}, {t_lbl}",
            f".{prefix}_d_{lbl_id}:",
        ])

    def _load_string_arg(self, arg, reg):
        if isinstance(arg, BooleanLiteral) or (isinstance(arg, bool) and not isinstance(arg, int)):
            b_val = arg.value if isinstance(arg, BooleanLiteral) else arg
            self.parent.asm_code.append(f"    mov {reg}, {self.parent.data_gen.add_string('True' if b_val else 'False')}")
        elif isinstance(arg, ComplexLiteral):
            self.parent.asm_code.append(f"    mov {reg}, {self.parent.data_gen.add_string(str(arg))}")
        elif isinstance(arg, str):
            self.parent.asm_code.append(f"    mov {reg}, {self.parent.data_gen.add_string(arg)}")
        elif isinstance(arg, int):
            self.parent.asm_code.append(f"    mov ax, {arg & 0xFFFF}")
            self._emit_conv_to_str_reg(reg, 'int_to_string')
        elif isinstance(arg, FloatLiteral):
            self.parent.asm_code.extend([f"    mov ax, {arg.value & 0xFFFF}", f"    mov dx, {(arg.value >> 16) & 0xFFFF}"])
            self._emit_conv_to_str_reg(reg, 'float_to_string', ('int_to_string',))
        elif isinstance(arg, FString):
            self.generate_fstring(arg)
            if reg != 'si':
                self.parent.asm_code.append(f"    mov {reg}, si")
        elif isinstance(arg, (Condition, LogicalCondition)):
            self.parent.cond_gen.generate_condition_value(arg, 'ax')
            self._emit_bool_to_str_reg(reg, 'lstr_cond')
        elif isinstance(arg, SliceExpr) and self._get_expr_type(arg) in ('string', 'str_ptr', 'char'):
            tmp_s = f"__str_slice_{self.parent.get_new_label_id() % 12}"
            self.parent.collection_gen._generate_string_slice(arg, dest_var_name=tmp_s, target_reg=reg)
        elif isinstance(arg, TernaryExpr):
            lbl_id = self.parent.get_new_label_id()
            false_lbl = f".lstr_tern_f_{lbl_id}"
            end_lbl = f".lstr_tern_e_{lbl_id}"
            self.parent.cond_gen.generate_condition_check(arg.condition, false_lbl)
            self._load_string_arg(arg.true_expr, reg)
            self.parent.asm_code.extend([f"    jmp {end_lbl}", f"{false_lbl}:"])
            self._load_string_arg(arg.false_expr, reg)
            self.parent.asm_code.append(f"{end_lbl}:")
        elif isinstance(arg, (ArrayLiteral, TupleLiteral, SetLiteral, DictLiteral, ListComp, DictComp, SliceExpr)):
            tmp_info = self._materialize_temp_collection(arg)
            self.emit_alloc_str_buffer()
            self._emit_collection_to_di(tmp_info)
            self.parent.asm_code.append("    pop si")
            if reg != 'si':
                self.parent.asm_code.append(f"    mov {reg}, si")
        elif isinstance(arg, Variable):
            if arg.name in getattr(self.parent, 'deleted_vars', set()):
                self.parent._emit_runtime_raise(12, f"NameError: name '{arg.name}' is not defined")
                return
            if arg.name == 'None':
                self.parent.asm_code.append(f"    mov {reg}, {self.parent.data_gen.add_string('None')}")
                return
            var_info = self.parent.data_gen.get_variable(arg.name)
            rt = self.parent.current_var_types.get(arg.name, var_info.get('type', 'number'))
            vtype = var_info.get('type')
            vid = var_info['id']
            if rt in ('array', 'tuple', 'set', 'frozenset', 'dict') or vtype in ('array', 'tuple', 'set', 'frozenset', 'dict'):
                self.emit_alloc_str_buffer()
                self._emit_collection_to_di(var_info)
                self.parent.asm_code.append("    pop si")
                if reg != 'si':
                    self.parent.asm_code.append(f"    mov {reg}, si")
            elif rt in ('string', 'str') or vtype == 'string':
                self.parent.asm_code.append(f"    mov {reg}, {var_info.get('label', f'var_{vid}')}")
            elif rt == 'str_ptr' or vtype == 'str_ptr':
                self.parent.asm_code.append(f"    mov {reg}, [var_{vid}]")
            elif rt == 'complex' or vtype == 'complex':
                self.parent.asm_code.extend([
                    f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]",
                    f"    mov bx, [var_{vid}+4]", f"    mov cx, [var_{vid}+6]",
                ])
                self._emit_conv_to_str_reg(reg, 'complex_to_string', ('float_to_string', 'int_to_string'))
            elif rt == 'bool' or vtype == 'bool':
                load_ins = [f"    mov al, [var_{vid}]", "    cmp al, 0"] if var_info.get('size', 2) == 1 else [f"    mov ax, [var_{vid}]", "    cmp ax, 0"]
                self._emit_bool_to_str_reg(reg, 'lstr_bool', load_ins=load_ins)
            elif rt == 'float' or vtype == 'float':
                self.parent.asm_code.extend([f"    mov ax, [var_{vid}]", f"    mov dx, [var_{vid}+2]"])
                self._emit_conv_to_str_reg(reg, 'float_to_string', ('int_to_string',))
            else:
                is_u_var = self._is_unsigned_var_name(arg.name, var_info)
                if var_info.get('size', 1) == 1 and not var_info.get('ever_string'):
                    self.parent.asm_code.extend([
                        f"    mov al, [var_{vid}]",
                        "    xor ah, ah" if is_u_var else "    cbw",
                    ])
                else:
                    self.parent.asm_code.append(f"    mov ax, [var_{vid}]")
                self._emit_conv_to_str_reg(reg, 'uint_to_string' if is_u_var else 'int_to_string')
        elif isinstance(arg, ArrayAccess):
            elem_t = self._get_expr_type(arg)
            if elem_t == 'char':
                self.generate_array_access(arg, 'ax')
                self.emit_alloc_str_buffer()
                self.parent.asm_code.extend([
                    "    pop di",
                    "    mov [di], al",
                    "    mov byte [di+1], 0",
                    f"    mov {reg}, di",
                ])
            elif elem_t in ('string', 'str_ptr'):
                self.generate_array_access(arg, reg)
            elif elem_t == 'float':
                self._load_float_operand(arg, 'dx:ax')
                self._emit_conv_to_str_reg(reg, 'float_to_string', ('int_to_string',))
            elif elem_t == 'bool':
                self.generate_array_access(arg, 'ax')
                self._emit_bool_to_str_reg(reg, 'lstr_abool')
            else:
                self.generate_array_access(arg, 'ax')
                self._emit_conv_to_str_reg(reg, 'int_to_string')
        elif isinstance(arg, (Expression, StringConcat)):
            expr_type = self._get_expr_type(arg)
            if expr_type == 'string':
                self.generate_string_concat(arg)
                if reg != 'si':
                    self.parent.asm_code.append(f"    mov {reg}, si")
            elif expr_type == 'complex':
                self.generate_complex_expression(arg)
                self._emit_conv_to_str_reg(reg, 'complex_to_string', ('float_to_string', 'int_to_string'))
            elif expr_type == 'float':
                self.generate_expression(arg)
                self._emit_conv_to_str_reg(reg, 'float_to_string', ('int_to_string',))
            else:
                self.generate_expression(arg, 'ax')
                self._emit_conv_to_str_reg(
                    reg,
                    'uint_to_string' if self._is_unsigned_expr(arg) else 'int_to_string',
                )
        elif isinstance(arg, FunctionCall):
            ret_type = self._get_expr_type(arg)
            if ret_type in ('string', 'str_ptr'):
                res_reg = self.generate_function_call(arg, reg)
                if res_reg != reg and res_reg != 'none':
                    self.parent.asm_code.append(f"    mov {reg}, {res_reg}")
            elif ret_type == 'complex':
                self.generate_function_call(arg, 'dx:ax:cx:bx')
                self._emit_conv_to_str_reg(reg, 'complex_to_string', ('float_to_string', 'int_to_string'))
            elif ret_type == 'float':
                self.generate_function_call(arg, 'dx:ax')
                self._emit_conv_to_str_reg(reg, 'float_to_string', ('int_to_string',))
            elif ret_type == 'bool':
                self.generate_function_call(arg, 'ax')
                self._emit_bool_to_str_reg(reg, 'lstr_fcbool')
            else:
                self.generate_function_call(arg, 'ax')
                self._emit_conv_to_str_reg(
                    reg,
                    'uint_to_string' if self._is_unsigned_expr(arg) else 'int_to_string',
                )
        elif isinstance(arg, ModuleAttribute):
            val = get_module_constant(arg.module, arg.attribute, strict=True)
            self.parent.asm_code.append(f"    mov ax, {val if val is not None else 0}")
            self._emit_conv_to_str_reg(reg, 'int_to_string')
        elif isinstance(arg, AttributeAccess):
            attr_t = self._get_expr_type(arg)
            if attr_t in ('string', 'str_ptr'):
                self.generate_attribute_access(arg, reg)
            elif attr_t == 'float':
                self.generate_attribute_access(arg, 'dx:ax')
                self._emit_conv_to_str_reg(reg, 'float_to_string', ('int_to_string',))
            elif attr_t == 'bool':
                self.generate_attribute_access(arg, 'ax')
                self._emit_bool_to_str_reg(reg, 'lstr_atbool')
            else:
                self.generate_attribute_access(arg, 'ax')
                self._emit_conv_to_str_reg(reg, 'int_to_string')
        elif isinstance(arg, MethodCallExpr):
            ret_t = self._get_expr_type(arg)
            if ret_t in ('string', 'str_ptr'):
                self.generate_method_call(arg, reg)
            elif ret_t == 'bool':
                self.generate_method_call(arg, 'ax')
                self._emit_bool_to_str_reg(reg, 'lstr_mcbool')
            elif ret_t in ('int', 'number'):
                self.generate_method_call(arg, 'ax')
                self._emit_conv_to_str_reg(reg, 'int_to_string')
            else:
                self._generate_value_to_reg(arg, reg)
        elif isinstance(arg, ObjectInstantiation):
            self._generate_value_to_reg(arg, reg)

    def generate_method_call(self, call: MethodCallExpr, target_reg: str = 'ax'):
        if self.parent.collection_gen.is_collection_method_call(call):
            self.parent.collection_gen.generate_collection_method_call(call, target_reg=target_reg)
            return
        if self.string_gen.is_string_method_call(call):
            self.string_gen.generate_string_method_call(call, target_reg=target_reg)
            return
        if call.method_name == 'split':
            self.parent.used_functions.add('split_string')
            self._load_string_arg(call.object, 'si')
            if call.args and isinstance(call.args[0], str) and len(call.args[0]) > 0:
                if call.args[0] in ('\\n', '\n'):
                    delim_ord = 10
                elif call.args[0] in ('\\r', '\r'):
                    delim_ord = 13
                elif call.args[0] in ('\\t', '\t'):
                    delim_ord = 9
                else:
                    try:
                        delim_ord = call.args[0][0].encode('cp866')[0]
                    except Exception:
                        delim_ord = ord(call.args[0][0]) & 0xFF
                self.parent.asm_code.append(f"    mov dl, {delim_ord} ; custom delimiter")
            elif call.args:
                self._generate_value_to_reg(call.args[0], 'dx')
            else:
                self.parent.asm_code.append("    mov dl, 32 ; default delimiter space")
            self.parent.asm_code.append("    call split_string")
            self.parent.asm_code.append(f"    mov {'si' if target_reg == 'si' else target_reg}, split_result")
        elif call.method_name in ('upper', 'lower', 'trim', 'strip'):
            func_name = 'string_trim' if call.method_name in ('trim', 'strip') else f"string_{call.method_name}"
            self.parent.used_functions.add(func_name)
            self._load_string_arg(call.object, 'si')
            self.emit_alloc_str_buffer()
            self.parent.asm_code.extend([f"    call {func_name}", "    pop si"])
            if target_reg != 'si':
                self.parent.asm_code.append(f"    mov {target_reg}, si")
        elif call.method_name in ('startswith', 'endswith'):
            func_name = f"string_{call.method_name}"
            self.parent.used_functions.add(func_name)
            if call.args:
                self._load_string_arg(call.args[0], 'di')
                self.parent.asm_code.append("    push di")
                self._load_string_arg(call.object, 'si')
                self.parent.asm_code.append("    pop di")
            else:
                self._load_string_arg(call.object, 'si')
            self.parent.asm_code.append(f"    call {func_name}")
            if target_reg != 'ax':
                self.parent.asm_code.append(f"    mov {target_reg}, ax")
        elif isinstance(call.object, Variable) and call.method_name in ('append', 'pop', 'clear') and (
            self.parent.current_var_types.get(call.object.name) == 'array'
            or self.parent.data_gen.get_variable(call.object.name).get('type') == 'array'
        ):
            arr_info = self.parent.data_gen.get_variable(call.object.name)
            label = arr_info['label']
            elem_type = arr_info.get('element_type', 'number')
            elem_size = arr_info.get('element_size', 2)
            if call.method_name == 'clear':
                self.parent.asm_code.append(f"    mov word [{label}], 0")
                if arr_info.get('element_types') is not None:
                    arr_info['element_types'] = []
            elif call.method_name == 'append' and call.args:
                val = call.args[0]
                val_t = self._get_expr_type(val)
                if arr_info.get('element_types') is not None:
                    arr_info['element_types'].append('number' if val_t == 'int' else val_t)
                if elem_type == 'string':
                    self._load_string_arg(val, 'si')
                    self.parent.asm_code.extend([
                        "    push si", f"    mov bx, [{label}]", f"    inc word [{label}]",
                        "    shl bx, 6", f"    mov di, {label}", "    add di, 2",
                        "    add di, bx", "    pop si",
                    ])
                    self.emit_strcpy(prefix="arr_append_str")
                elif elem_type == 'float':
                    self._load_float_operand(val, 'dx:ax')
                    self.parent.asm_code.extend([
                        f"    mov bx, [{label}]", f"    inc word [{label}]",
                        "    shl bx, 2", f"    mov di, {label}", "    add di, 2",
                        "    add di, bx", "    mov [di], ax", "    mov [di+2], dx",
                    ])
                else:
                    self._generate_value_to_reg(val, 'ax')
                    self.parent.asm_code.extend([
                        f"    mov bx, [{label}]", f"    inc word [{label}]",
                        "    shl bx, 1", f"    mov di, {label}", "    add di, 2",
                        "    add di, bx", "    mov [di], ax",
                    ])
            elif call.method_name == 'pop':
                if arr_info.get('element_types'):
                    arr_info['element_types'].pop()
                lbl_id = self.parent.get_new_label_id()
                self.parent.asm_code.extend([
                    f"    mov bx, [{label}]",
                    "    cmp bx, 0",
                    f"    jle .arr_pop_empty_{lbl_id}",
                    "    dec bx",
                    f"    mov [{label}], bx",
                ])
                if elem_size == 2:
                    self.parent.asm_code.extend([
                        "    shl bx, 1", f"    mov si, {label}", "    add si, 2",
                        "    add si, bx", "    mov ax, [si]", f"    jmp .arr_pop_done_{lbl_id}",
                        f".arr_pop_empty_{lbl_id}:", "    xor ax, ax", f".arr_pop_done_{lbl_id}:",
                    ])
                elif elem_size == 4:
                    self.parent.asm_code.extend([
                        "    shl bx, 2", f"    mov si, {label}", "    add si, 2",
                        "    add si, bx", "    mov ax, [si+2]", "    mov dx, [si+2]",
                        f"    jmp .arr_pop_done_{lbl_id}", f".arr_pop_empty_{lbl_id}:",
                        "    xor ax, ax", "    xor dx, dx", f".arr_pop_done_{lbl_id}:",
                    ])
                else:
                    self.parent.asm_code.extend([
                        "    shl bx, 6", f"    mov si, {label}", "    add si, 2",
                        "    add si, bx", "    mov ax, si", f"    jmp .arr_pop_done_{lbl_id}",
                        f".arr_pop_empty_{lbl_id}:", f"    mov si, {label}", "    add si, 2",
                        "    mov ax, si", f".arr_pop_done_{lbl_id}:",
                    ])
                if target_reg not in ('ax', 'si', 'dx:ax'):
                    self.parent.asm_code.append(f"    mov {target_reg}, ax")
        else:
            target_func = None
            user_funcs = getattr(self.parent, 'user_functions', {})
            cls = self._resolve_object_class(call.object)
            if cls:
                f_candidate = f"{cls}_{call.method_name}"
                if f_candidate in user_funcs:
                    target_func = f_candidate
                else:
                    for fname in user_funcs:
                        if fname == f_candidate or fname.endswith(f"_{cls}_{call.method_name}"):
                            target_func = fname
                            break
                if not target_func:
                    cls_info = getattr(self.parent, 'classes', {}).get(cls)
                    if cls_info and call.method_name in cls_info.get('methods', {}):
                        def_cls = cls_info['methods'][call.method_name][0]
                        def_cand = f"{def_cls}_{call.method_name}"
                        if def_cand in user_funcs:
                            target_func = def_cand
                        else:
                            for fname in user_funcs:
                                if fname == def_cand or fname.endswith(f"_{def_cls}_{call.method_name}"):
                                    target_func = fname
                                    break
            if not target_func:
                for fname in user_funcs:
                    if fname.endswith(f"_{call.method_name}"):
                        target_func = fname
                        break
            if not target_func:
                target_func = f"unknown_{call.method_name}"
            obj_arg = call.object
            chain_depth = getattr(self, '_chain_arg_depth', 0)
            if isinstance(call.object, (ObjectInstantiation, MethodCallExpr, FunctionCall)):
                chain_var = f"__chain_obj_{cls or 'any'}_{chain_depth}"
                chain_type = f"object:{cls}" if cls else "number"
                c_info = self.parent.data_gen.get_variable(chain_var, chain_type, 2)
                self.parent.current_var_types[chain_var] = chain_type
                self._generate_value_to_reg(call.object, 'ax')
                self.parent.asm_code.append(f"    mov [var_{c_info['id']}], ax")
                obj_arg = Variable(chain_var)
            self._chain_arg_depth = chain_depth + 1
            try:
                synth_call = FunctionCall(module=None, function=target_func, args=[obj_arg] + call.args)
                self.generate_function_call(synth_call, target_reg)
            finally:
                self._chain_arg_depth = chain_depth

    def _resolve_object_class(self, obj_node):
        if isinstance(obj_node, ObjectInstantiation):
            return obj_node.class_name
        if isinstance(obj_node, Variable):
            vt = self.parent.current_var_types.get(obj_node.name, '')
            if not str(vt).startswith('object:'):
                vt = getattr(self.parent, 'variable_types', {}).get(obj_node.name, '')
            if not str(vt).startswith('object:'):
                vi = self.parent.data_gen.get_variable(obj_node.name)
                vt = vi.get('type', '')
            if str(vt).startswith('object:'):
                return str(vt).split(':', 1)[1]
        if isinstance(obj_node, MethodCallExpr):
            return self._resolve_object_class(obj_node.object)
        if isinstance(obj_node, FunctionCall):
            if obj_node.args:
                arg0_cls = self._resolve_object_class(obj_node.args[0])
                if arg0_cls:
                    return arg0_cls
            fn = obj_node.function or ''
            for cls_name in getattr(self.parent, 'classes', {}):
                if fn.startswith(f"{cls_name}_") or f"_{cls_name}_" in fn:
                    return cls_name
        return None

    def _materialize_temp_collection(self, literal_node):
        if isinstance(literal_node, Variable):
            v_info = self.parent.collection_gen._resolve_collection_var_info(literal_node)
            if v_info:
                return v_info
        tmp_id = self.parent.get_new_label_id()
        tmp_name = f"__tmp_col_{tmp_id}"
        cg = self.parent.collection_gen
        if isinstance(literal_node, ArrayLiteral):
            cg.generate_array_literal_assignment(tmp_name, literal_node)
        elif isinstance(literal_node, TupleLiteral):
            cg.generate_tuple_literal_assignment(tmp_name, literal_node)
        elif isinstance(literal_node, SetLiteral):
            cg.generate_set_literal_assignment(tmp_name, literal_node)
        elif isinstance(literal_node, DictLiteral):
            cg.generate_dict_literal_assignment(tmp_name, literal_node)
        elif isinstance(literal_node, ListComp):
            return cg.generate_list_comp(literal_node, dest_var_name=tmp_name, target_reg='none')
        elif isinstance(literal_node, DictComp):
            return cg.generate_dict_comp(literal_node, dest_var_name=tmp_name, target_reg='none')
        elif isinstance(literal_node, SliceExpr):
            return cg.generate_slice(literal_node, dest_var_name=tmp_name, target_reg='none')
        elif isinstance(literal_node, MethodCallExpr):
            if cg.is_collection_method_call(literal_node):
                res = cg.generate_collection_method_call(literal_node, target_reg='none', dest_var_name=tmp_name)
                if isinstance(res, dict):
                    return res
            elif self.string_gen.is_string_method_call(literal_node):
                if literal_node.method_name in ('split', 'rsplit', 'splitlines'):
                    return self.string_gen.generate_split_to_var(tmp_name, literal_node)
                if literal_node.method_name in ('partition', 'rpartition'):
                    return self.string_gen.generate_partition_to_var(tmp_name, literal_node, target_reg='none')
        elif isinstance(literal_node, FunctionCall):
            if literal_node.module is not None and not registry.is_registered(literal_node.module, literal_node.function) and literal_node.function in self.string_gen.ALL_STRING_METHODS:
                mc = MethodCallExpr(object=Variable(literal_node.module), method_name=literal_node.function, args=literal_node.args)
                return self._materialize_temp_collection(mc)
            if literal_node.module is None and literal_node.function in ('list', 'tuple', 'set', 'frozenset'):
                tk = 'array' if literal_node.function == 'list' else literal_node.function
                return cg.materialize_iterable_to_sequence(
                    literal_node.args[0] if literal_node.args else None, dest_var_name=tmp_name, target_type=tk
                )
            if literal_node.module is None and literal_node.function == 'dict':
                return cg.generate_dict_from_call(literal_node.args, dest_var_name=tmp_name, target_reg='none')
            if literal_node.module is None and literal_node.function == 'sorted':
                pos_args = [a for a in literal_node.args if not isinstance(a, KeywordArgument)]
                kw_args = [a for a in literal_node.args if isinstance(a, KeywordArgument)]
                dst_info = cg.materialize_iterable_to_sequence(
                    pos_args[0] if pos_args else None, dest_var_name=tmp_name, target_type='array'
                )
                cg._emit_list_sort(dst_info, kw_args)
                return dst_info
            if literal_node.module is None and literal_node.function == 'reversed':
                pos_args = [a for a in literal_node.args if not isinstance(a, KeywordArgument)]
                dst_info = cg.materialize_iterable_to_sequence(
                    pos_args[0] if pos_args else None, dest_var_name=tmp_name, target_type='array'
                )
                cg._emit_list_reverse(dst_info)
                return dst_info
            if literal_node.module is None and literal_node.function == 'range':
                return cg.generate_range_creation(tmp_name, literal_node.args, target_reg='none')
        elif isinstance(literal_node, Expression):
            et = self._get_expr_type(literal_node)
            if literal_node.operator == '+' and et in ('array', 'tuple'):
                return cg.generate_sequence_concat(literal_node.left, literal_node.right, dest_var_name=tmp_name, target_reg='none')
            if literal_node.operator == '*' and et in ('array', 'tuple'):
                seq_op = literal_node.left if self._get_expr_type(literal_node.left) in ('array', 'tuple') else literal_node.right
                cnt_op = literal_node.right if seq_op is literal_node.left else literal_node.left
                return cg.generate_sequence_repeat(seq_op, cnt_op, dest_var_name=tmp_name, target_reg='none')
            if literal_node.operator in ('|', '&', '-', '^') and et in ('set', 'frozenset'):
                return cg.generate_set_binary_op(literal_node.left, literal_node.operator, literal_node.right, dest_var_name=tmp_name, target_reg='none')
        return self.parent.data_gen.get_variable(tmp_name)

    def _emit_sequence_to_di(self, var_info, open_char: str = '[', close_char: str = ']'):
        seq_id = self.parent.get_new_label_id()
        label = var_info['label']
        elem_type = var_info.get('element_type', 'number')
        elem_size = var_info.get('element_size', 64 if elem_type == 'string' else 2)
        elem_types_list = var_info.get('element_types') or []

        self.parent.asm_code.extend([
            "    push bx", "    push cx",
            f"    mov byte [di], '{open_char}'", "    inc di",
            f"    mov cx, [{label}]", "    cmp cx, 0",
            f"    je .seq_fstr_end_{seq_id}",
            "    xor bx, bx",
            f".seq_fstr_loop_{seq_id}:",
        ])

        if elem_type == 'string' or elem_size in (64, 128):
            shift = 7 if elem_size == 128 else 6
            tag_off = 122 if elem_size == 128 else 58
            self.parent.used_functions.add('copy_string_to_di')
            self.parent.asm_code.extend([
                "    mov ax, bx", f"    shl ax, {shift}",
                f"    mov si, {label}", "    add si, 2", "    add si, ax",
                f"    cmp byte [si+{tag_off}], 0", f"    jne .seq_fstr_noq_{seq_id}",
                "    mov byte [di], 39", "    inc di",
                "    call copy_string_to_di",
                "    mov byte [di], 39", "    inc di",
                f"    jmp .seq_fstr_sdone_{seq_id}",
                f".seq_fstr_noq_{seq_id}:", "    call copy_string_to_di",
                f".seq_fstr_sdone_{seq_id}:",
            ])
        elif elem_type == 'float':
            self.parent.data_gen.require_str_buffer()
            self.parent.used_functions.update(['float_to_string', 'int_to_string', 'copy_string_to_di'])
            self.parent.asm_code.extend([
                "    mov ax, bx", "    shl ax, 2",
                f"    mov si, {label}", "    add si, 2", "    add si, ax",
            ])
            has_mixed = bool(elem_types_list and any(t != 'float' for t in elem_types_list))
            if has_mixed:
                for idx_i, t_i in enumerate(elem_types_list):
                    if t_i != 'float':
                        self.parent.asm_code.extend([f"    cmp bx, {idx_i}", f"    je .seq_fstr_elem_{seq_id}_{idx_i}"])
                self.parent.asm_code.extend([
                    "    mov ax, [si]", "    mov dx, [si+2]",
                    "    push bx", "    push cx", "    push di",
                    "    mov di, str_buffer_temp", "    call float_to_string",
                    "    mov si, str_buffer_temp", "    pop di", "    call copy_string_to_di",
                    "    pop cx", "    pop bx", f"    jmp .seq_fstr_next_{seq_id}",
                ])
                for idx_i, t_i in enumerate(elem_types_list):
                    if t_i == 'bool':
                        t_lbl = self.parent.data_gen.add_string("True")
                        f_lbl = self.parent.data_gen.add_string("False")
                        self.parent.asm_code.extend([
                            f".seq_fstr_elem_{seq_id}_{idx_i}:",
                            "    mov ax, [si+2]", "    cmp ax, 0",
                            f"    jne .seq_fstr_bt_{seq_id}_{idx_i}",
                            f"    mov si, {f_lbl}", f"    jmp .seq_fstr_bd_{seq_id}_{idx_i}",
                            f".seq_fstr_bt_{seq_id}_{idx_i}:", f"    mov si, {t_lbl}",
                            f".seq_fstr_bd_{seq_id}_{idx_i}:",
                            "    call copy_string_to_di", f"    jmp .seq_fstr_next_{seq_id}",
                        ])
                    elif t_i != 'float':
                        self.parent.asm_code.extend([
                            f".seq_fstr_elem_{seq_id}_{idx_i}:",
                            "    mov ax, [si+2]", "    push bx", "    push cx", "    push di",
                            "    mov di, str_buffer_temp", "    call int_to_string",
                            "    mov si, str_buffer_temp", "    pop di", "    call copy_string_to_di",
                            "    pop cx", "    pop bx", f"    jmp .seq_fstr_next_{seq_id}",
                        ])
                self.parent.asm_code.append(f".seq_fstr_next_{seq_id}:")
            else:
                self.parent.asm_code.extend([
                    "    mov ax, [si]", "    mov dx, [si+2]",
                    "    push bx", "    push cx", "    push di",
                    "    mov di, str_buffer_temp", "    call float_to_string",
                    "    mov si, str_buffer_temp", "    pop di", "    call copy_string_to_di",
                    "    pop cx", "    pop bx",
                ])
        elif elem_type == 'bool':
            self.parent.used_functions.add('copy_string_to_di')
            t_lbl = self.parent.data_gen.add_string("True")
            f_lbl = self.parent.data_gen.add_string("False")
            self.parent.asm_code.extend([
                "    mov ax, bx", "    shl ax, 1",
                f"    mov si, {label}", "    add si, 2", "    add si, ax",
                "    mov ax, [si]", "    cmp ax, 0",
                f"    jne .seq_fstr_btrue_{seq_id}",
                f"    mov si, {f_lbl}", f"    jmp .seq_fstr_bdone_{seq_id}",
                f".seq_fstr_btrue_{seq_id}:", f"    mov si, {t_lbl}",
                f".seq_fstr_bdone_{seq_id}:", "    call copy_string_to_di",
            ])
        else:
            self.parent.data_gen.require_str_buffer()
            self.parent.used_functions.update(['int_to_string', 'copy_string_to_di'])
            self.parent.asm_code.extend([
                "    mov ax, bx", "    shl ax, 1",
                f"    mov si, {label}", "    add si, 2", "    add si, ax",
                "    mov ax, [si]",
            ])
            has_bool = bool(elem_types_list and any(t == 'bool' for t in elem_types_list))
            if has_bool:
                for idx_i, t_i in enumerate(elem_types_list):
                    if t_i == 'bool':
                        self.parent.asm_code.extend([f"    cmp bx, {idx_i}", f"    je .seq_fstr_nb_{seq_id}_{idx_i}"])
                self.parent.asm_code.extend([
                    "    push bx", "    push cx", "    push di",
                    "    mov di, str_buffer_temp", "    call int_to_string",
                    "    mov si, str_buffer_temp", "    pop di", "    call copy_string_to_di",
                    "    pop cx", "    pop bx", f"    jmp .seq_fstr_nnext_{seq_id}",
                ])
                t_lbl = self.parent.data_gen.add_string("True")
                f_lbl = self.parent.data_gen.add_string("False")
                for idx_i, t_i in enumerate(elem_types_list):
                    if t_i == 'bool':
                        self.parent.asm_code.extend([
                            f".seq_fstr_nb_{seq_id}_{idx_i}:",
                            "    cmp ax, 0", f"    jne .seq_fstr_nbt_{seq_id}_{idx_i}",
                            f"    mov si, {f_lbl}", f"    jmp .seq_fstr_nbd_{seq_id}_{idx_i}",
                            f".seq_fstr_nbt_{seq_id}_{idx_i}:", f"    mov si, {t_lbl}",
                            f".seq_fstr_nbd_{seq_id}_{idx_i}:",
                            "    call copy_string_to_di", f"    jmp .seq_fstr_nnext_{seq_id}",
                        ])
                self.parent.asm_code.append(f".seq_fstr_nnext_{seq_id}:")
            else:
                self.parent.asm_code.extend([
                    "    push bx", "    push cx", "    push di",
                    "    mov di, str_buffer_temp", "    call int_to_string",
                    "    mov si, str_buffer_temp", "    pop di", "    call copy_string_to_di",
                    "    pop cx", "    pop bx",
                ])

        self.parent.asm_code.extend([
            "    inc bx", "    cmp bx, cx",
            f"    jge .seq_fstr_after_loop_{seq_id}",
            "    mov byte [di], ','", "    inc di",
            "    mov byte [di], ' '", "    inc di",
            f"    jmp .seq_fstr_loop_{seq_id}",
            f".seq_fstr_after_loop_{seq_id}:",
        ])
        if open_char == '(':
            self.parent.asm_code.extend([
                "    cmp cx, 1",
                f"    jne .seq_fstr_end_{seq_id}",
                "    mov byte [di], ','",
                "    inc di",
            ])
        self.parent.asm_code.extend([
            f".seq_fstr_end_{seq_id}:",
            f"    mov byte [di], '{close_char}'", "    inc di",
            "    mov byte [di], 0",
            "    pop cx", "    pop bx",
        ])

    def _emit_dict_to_di(self, var_info):
        dict_id = self.parent.get_new_label_id()
        label = var_info['label']
        key_type = var_info.get('key_type', 'string')
        key_size = var_info.get('key_size', 64)
        value_type = var_info.get('value_type', 'number')
        value_size = var_info.get('value_size', 64 if value_type == 'string' else 2)
        val_offset = var_info.get('val_offset', 4 + var_info.get('capacity', 16) * key_size)

        self.parent.data_gen.require_str_buffer()
        self.parent.used_functions.update(['int_to_string', 'copy_string_to_di'])
        self.parent.asm_code.extend([
            "    push bx", "    push cx",
            "    mov byte [di], '{'", "    inc di",
            f"    mov cx, [{label}]", "    cmp cx, 0",
            f"    je .dict_fstr_end_{dict_id}",
            "    xor bx, bx",
            f".dict_fstr_loop_{dict_id}:",
        ])
        if key_type == 'string' or key_size in (64, 128):
            k_shift = 7 if key_size == 128 else 6
            self.parent.asm_code.extend([
                "    mov byte [di], 39", "    inc di",
                "    mov ax, bx", f"    shl ax, {k_shift}",
                f"    mov si, {label}", "    add si, 4", "    add si, ax",
                "    call copy_string_to_di",
                "    mov byte [di], 39", "    inc di",
            ])
        else:
            self.parent.asm_code.extend([
                "    mov ax, bx", "    shl ax, 1",
                f"    mov si, {label}", "    add si, 4", "    add si, ax",
                "    mov ax, [si]",
                "    push bx", "    push cx", "    push di",
                "    mov di, str_buffer_temp", "    call int_to_string",
                "    mov si, str_buffer_temp", "    pop di", "    call copy_string_to_di",
                "    pop cx", "    pop bx",
            ])
        self.parent.asm_code.extend([
            "    mov byte [di], ':'", "    inc di",
            "    mov byte [di], ' '", "    inc di",
        ])
        if value_type == 'string' or value_size in (64, 128):
            v_shift = 7 if value_size == 128 else 6
            v_tag_off = 122 if value_size == 128 else 58
            self.parent.asm_code.extend([
                "    mov ax, bx", f"    shl ax, {v_shift}",
                f"    mov si, {label}", f"    add si, {val_offset}", "    add si, ax",
                f"    cmp byte [si+{v_tag_off}], 0", f"    jne .dict_fstr_noq_{dict_id}",
                "    mov byte [di], 39", "    inc di",
                "    call copy_string_to_di",
                "    mov byte [di], 39", "    inc di",
                f"    jmp .dict_fstr_sdone_{dict_id}",
                f".dict_fstr_noq_{dict_id}:", "    call copy_string_to_di",
                f".dict_fstr_sdone_{dict_id}:",
            ])
        elif value_type == 'float':
            self.parent.used_functions.add('float_to_string')
            self.parent.asm_code.extend([
                "    mov ax, bx", "    shl ax, 2",
                f"    mov si, {label}", f"    add si, {val_offset}", "    add si, ax",
                "    mov ax, [si]", "    mov dx, [si+2]",
                "    push bx", "    push cx", "    push di",
                "    mov di, str_buffer_temp", "    call float_to_string",
                "    mov si, str_buffer_temp", "    pop di", "    call copy_string_to_di",
                "    pop cx", "    pop bx",
            ])
        else:
            self.parent.asm_code.extend([
                "    mov ax, bx", "    shl ax, 1",
                f"    mov si, {label}", f"    add si, {val_offset}", "    add si, ax",
                "    mov ax, [si]",
                "    push bx", "    push cx", "    push di",
                "    mov di, str_buffer_temp", "    call int_to_string",
                "    mov si, str_buffer_temp", "    pop di", "    call copy_string_to_di",
                "    pop cx", "    pop bx",
            ])
        self.parent.asm_code.extend([
            "    inc bx", "    cmp bx, cx",
            f"    jge .dict_fstr_end_{dict_id}",
            "    mov byte [di], ','", "    inc di",
            "    mov byte [di], ' '", "    inc di",
            f"    jmp .dict_fstr_loop_{dict_id}",
            f".dict_fstr_end_{dict_id}:",
            "    mov byte [di], '}'", "    inc di",
            "    mov byte [di], 0",
            "    pop cx", "    pop bx",
        ])


ExpressionGenerator = ExpressionEmitter
