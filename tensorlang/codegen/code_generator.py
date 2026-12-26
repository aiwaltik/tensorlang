# tensorlang/codegen/code_generator.py
from typing import Dict, List, Set, Tuple
from tensorlang.ast import (
    Program, Statement, PrintStatement, AssignmentStatement,
    IfStatement, IfElifStatement, WhileStatement, ForStatement, ImportStatement, FunctionCall,
    ArrayAssignment, FunctionDefStatement, ReturnStatement, ClassDefStatement,
    AttributeAssignment, MethodCallExpr, BreakStatement, ContinueStatement,
    TryStatement, RaiseStatement, UnpackAssignment, DelStatement, Variable, FString,
    ObjectInstantiation, ArrayAccess, AttributeAccess, SliceExpr,
    StringConcat, Expression, TernaryExpr, GlobalStatement,
    BooleanLiteral, FloatLiteral, ComplexLiteral,
    ArrayLiteral, TupleLiteral, SetLiteral, DictLiteral, ListComp, DictComp
)
from tensorlang.ast.visitor import find_nodes
from tensorlang.asm_templates import ASMTemplates
from tensorlang.core.debug_info import DebugInfo
from tensorlang.optimizer import OptimizationPipeline
from tensorlang.runtime import RuntimeLinker, registry
from tensorlang.semantics import SemanticAnalyzer
from .expr_emitter import ExpressionEmitter, ExpressionGenerator
from .cond_emitter import ConditionEmitter, ConditionGenerator
from .statement_generator import StatementGenerator
from .data_generator import DataGenerator
from .print_emitter import PrintEmitter, PrintGenerator
from .collection_emitter import CollectionEmitter, CollectionGenerator
from .string_emitter import StringEmitter, StringGenerator
from .runtime_builder import RuntimeBuilder
from tensorlang.runtime.modules.irq_pkg.isr_codegen import (
    parse_irq_handler_decorator,
    build_auto_ivt_install_lines,
)
from tensorlang.frontend.analysis.call_graph import ReachabilityAnalyzer
from tensorlang.codegen.optimizer import PeepholeOptimizer, JumpThreadingOptimizer


class CodeGenerator:
    EXC_TYPE_MAP = {
        'BaseException': 1,
        'Exception': 2,
        'ArithmeticError': 3,
        'ZeroDivisionError': 4,
        'OverflowError': 5,
        'FloatingPointError': 6,
        'LookupError': 7,
        'IndexError': 8,
        'KeyError': 9,
        'ValueError': 10,
        'TypeError': 11,
        'NameError': 12,
        'AttributeError': 13,
        'RuntimeError': 14,
        'OSError': 15,
        'FileNotFoundError': 16,
    }
    EXC_HIERARCHY_MAP = {
        'BaseException': list(range(1, 17)),
        'Exception': list(range(2, 17)),
        'ArithmeticError': [3, 4, 5, 6],
        'LookupError': [7, 8, 9],
        'OSError': [15, 16],
    }

    _UNSIGNED_TYPE_ANNOTATIONS = frozenset({
        'u8', 'u16', 'u32', 'uint8', 'uint16', 'uint32', 'uint', 'word', 'byte',
    })

    def __init__(self, opt_level: int = 1):
        self.opt_level = opt_level
        self.optimizer = OptimizationPipeline(opt_level=opt_level)
        for asm_pass in getattr(self.optimizer, 'asm_passes', []):
            if getattr(asm_pass, 'name', '') == 'asm_peephole':
                asm_pass.skip_when_chained = True
        self.reachability_analyzer = ReachabilityAnalyzer()
        self.peephole_optimizer = PeepholeOptimizer()
        self.jump_threading_optimizer = JumpThreadingOptimizer()
        self.linker = RuntimeLinker()
        self.semantic_analyzer = SemanticAnalyzer()
        self.asm_code = []
        self.strings: List[str] = []
        self.string_counter = 0
        self.variables: Dict[str, Dict] = {}
        self.var_counter = 0
        self.if_counter = 0
        self.while_counter = 0
        self.for_counter = 0
        self.array_print_counter = 0
        self.array_init_counter = 0
        self.used_functions: Set[str] = set()
        self.imported_modules: Set[str] = set()
        self.debug = DebugInfo()
        self.current_scope = "global"
        self.scope_stack = ["global"]
        self.loop_stack: List[Tuple[str, str]] = []
        self.try_stack: List[Dict] = []
        self.has_exceptions = False
        self.current_parent_node = None
        self.copy_loop_counter = 0
        self.string_concat_counter = 0
        self.extra_data_lines = []
        self.color_mode_active = False
        self.label_counter = 0
        self.current_var_types = {}
        self.global_attributes_map: Dict[str, int] = {}
        self.current_line_num = 0
        self.current_source_line = ""
        self.tuples: Set[str] = set()
        self.sets: Set[str] = set()
        self.frozensets: Set[str] = set()
        self.ranges: Dict[str, Tuple] = {}
        self.mixed_element_types: Dict[str, List[str]] = {}
        self.nested_arrays: Dict[str, List[str]] = {}
        self.nested_dicts: Dict[str, Dict] = {}
        self.dict_key_types: Dict[str, Dict] = {}
        self.deleted_vars: Set[str] = set()
        self.unsigned_vars: Set[str] = set()
        self.unsigned_var_types: Dict[str, str] = {}
        self.unsigned_funcs: Set[str] = set()
        self.auto_irq_vectors: List[Tuple[int, str]] = []
        self.isr_installed_funcs: Set[str] = set()
        self.explicit_kernel_entry = False
        self.ram_vars_base = None
        self.warnings: List[Dict] = []
        self._emitted_warnings: Set[Tuple] = set()
        self._manual_ds_changed: bool = False
        self.current_source_file: Optional[str] = None

        self._register_collection_asm_helpers()

        self.expr_gen = ExpressionEmitter(self)
        self.cond_gen = ConditionEmitter(self)
        self.print_gen = PrintEmitter(self)
        self.collection_gen = CollectionEmitter(self)
        self.string_gen = StringEmitter(self)
        self.stmt_gen = StatementGenerator(self)
        self.data_gen = DataGenerator(self)
        self.runtime_builder = RuntimeBuilder(self)

    def _register_collection_asm_helpers(self):
        ASMTemplates.add_function('strcmp_lex', [
            "strcmp_lex:",
            "    push si",
            "    push di",
            "    push bx",
            ".loop:",
            "    mov al, [si]",
            "    mov bl, [di]",
            "    cmp al, bl",
            "    jne .diff",
            "    test al, al",
            "    jz .equal",
            "    inc si",
            "    inc di",
            "    jmp .loop",
            ".diff:",
            "    xor ah, ah",
            "    xor bh, bh",
            "    sub ax, bx",
            "    jmp .done",
            ".equal:",
            "    xor ax, ax",
            ".done:",
            "    pop bx",
            "    pop di",
            "    pop si",
            "    cmp ax, 0",
            "    ret"
        ])
        ASMTemplates.add_function('strcmp_ci_lex', [
            "strcmp_ci_lex:",
            "    push si",
            "    push di",
            "    push bx",
            ".loop:",
            "    mov al, [si]",
            "    call .to_lower",
            "    mov bh, al",
            "    mov al, [di]",
            "    call .to_lower",
            "    mov bl, al",
            "    mov al, bh",
            "    cmp al, bl",
            "    jne .diff",
            "    test al, al",
            "    jz .equal",
            "    inc si",
            "    inc di",
            "    jmp .loop",
            ".diff:",
            "    xor ah, ah",
            "    xor bh, bh",
            "    sub ax, bx",
            "    jmp .done",
            ".equal:",
            "    xor ax, ax",
            ".done:",
            "    pop bx",
            "    pop di",
            "    pop si",
            "    cmp ax, 0",
            "    ret",
            ".to_lower:",
            "    cmp al, 'A'",
            "    jb .done_low",
            "    cmp al, 'Z'",
            "    jbe .add32",
            "    cmp al, 0x80",
            "    jb .done_low",
            "    cmp al, 0x8F",
            "    jbe .add32",
            "    cmp al, 0x9F",
            "    jbe .add80",
            "    cmp al, 0xF0",
            "    jne .done_low",
            "    mov al, 0xF1",
            "    ret",
            ".add32:",
            "    add al, 32",
            "    ret",
            ".add80:",
            "    add al, 80",
            ".done_low:",
            "    ret"
        ])

    def _emit_runtime_raise(self, exc_type_id, message: str):
        if isinstance(exc_type_id, str):
            exc_type_id = self.EXC_TYPE_MAP.get(exc_type_id, 2)
        if isinstance(message, str) and getattr(self, 'try_stack', None):
            for exc_name, eid in self.EXC_TYPE_MAP.items():
                prefix = f"{exc_name}: "
                if message.startswith(prefix):
                    message = message[len(prefix):]
                    if exc_type_id == 2:
                        exc_type_id = eid
                    break
        msg_lbl = self.data_gen.add_string(message)
        self.asm_code.extend([
            f"    mov word [exc_msg], {msg_lbl}",
            "    mov word [exc_obj], 0",
            f"    mov word [exc_type], {exc_type_id}",
            "    call raise_dispatch"
        ])
        self.used_functions.add('raise_dispatch')

    def get_new_label_id(self):
        self.label_counter += 1
        return self.label_counter

    def get_attr_offset(self, attr_name: str) -> int:
        if attr_name not in self.global_attributes_map:
            self.global_attributes_map[attr_name] = 2 + len(self.global_attributes_map) * 4
        return self.global_attributes_map[attr_name]

    def add_extra_data(self, line: str):
        self.extra_data_lines.append(line)

    def _detect_exceptions(self, stmts) -> bool:
        for s in stmts or []:
            if isinstance(s, list):
                if self._detect_exceptions(s):
                    return True
            elif isinstance(s, (TryStatement, RaiseStatement)):
                return True
            elif isinstance(s, FunctionDefStatement):
                if self._detect_exceptions(s.body):
                    return True
            elif isinstance(s, ClassDefStatement):
                for m in s.methods:
                    if self._detect_exceptions(m.body):
                        return True
            elif isinstance(s, IfStatement):
                if self._detect_exceptions(s.body) or self._detect_exceptions(s.else_body):
                    return True
            elif isinstance(s, IfElifStatement):
                for b in s.bodies:
                    if self._detect_exceptions(b):
                        return True
                if self._detect_exceptions(s.else_body):
                    return True
            elif isinstance(s, (WhileStatement, ForStatement)):
                if self._detect_exceptions(s.body) or self._detect_exceptions(getattr(s, 'else_body', None)):
                    return True
        return False

    def _analyze_call_graph(self, main_stmts: List[Statement], func_stmts: List[Statement]) -> Set[str]:
        return self.reachability_analyzer.analyze_call_graph(self, main_stmts, func_stmts)

    def can_reenter(self, caller: str, callee: str) -> bool:
        if not caller:
            return False
        if caller == callee:
            return True
        reachable = getattr(self, '_reachable_from', None)
        if reachable is None:
            return True
        callee_reach = reachable.get(callee, set())
        if caller in callee_reach:
            return True
        indirect = getattr(self, 'func_has_indirect_call', set())
        addr_taken = getattr(self, 'address_taken_funcs', set())
        if caller in addr_taken and (callee in indirect or bool(callee_reach & indirect)):
            return True
        return False

    def _collect_unsigned_annotations(self, stmts, func_scope: str = None, hold_ints: bool = False):
        for s in stmts or []:
            if isinstance(s, list):
                self._collect_unsigned_annotations(s, func_scope=func_scope, hold_ints=hold_ints)
            elif isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                ann = str(getattr(s, 'type_annotation', '') or '').strip().lower()
                if ann in self._UNSIGNED_TYPE_ANNOTATIONS:
                    key = f"{func_scope}_{s.variable.name}" if func_scope else s.variable.name
                    self.unsigned_vars.add(key)
                    self.unsigned_var_types[key] = ann
                    if hold_ints and type(s.value) is int:
                        s.value = FunctionCall(module='__uint_hold__', function='id', args=[s.value])
            elif isinstance(s, FunctionDefStatement):
                for pname, ptype in (getattr(s, 'param_types', None) or {}).items():
                    ann = str(ptype or '').strip().lower()
                    if ann in self._UNSIGNED_TYPE_ANNOTATIONS:
                        key = f"{s.name}_{pname}"
                        self.unsigned_vars.add(key)
                        self.unsigned_var_types[key] = ann
                ret_ann = str(getattr(s, 'return_type', '') or '').strip().lower()
                if ret_ann in self._UNSIGNED_TYPE_ANNOTATIONS:
                    self.unsigned_funcs.add(s.name)
                self._collect_unsigned_annotations(s.body, func_scope=s.name, hold_ints=hold_ints)
            elif isinstance(s, ClassDefStatement):
                self._collect_unsigned_annotations(getattr(s, 'class_vars', None), func_scope=func_scope, hold_ints=hold_ints)
                for m in s.methods or []:
                    self._collect_unsigned_annotations([m], func_scope=m.name, hold_ints=hold_ints)
            elif isinstance(s, IfStatement):
                self._collect_unsigned_annotations(s.body, func_scope=func_scope, hold_ints=hold_ints)
                self._collect_unsigned_annotations(s.else_body, func_scope=func_scope, hold_ints=hold_ints)
            elif isinstance(s, IfElifStatement):
                for b in s.bodies or []:
                    self._collect_unsigned_annotations(b, func_scope=func_scope, hold_ints=hold_ints)
                self._collect_unsigned_annotations(s.else_body, func_scope=func_scope, hold_ints=hold_ints)
            elif isinstance(s, (WhileStatement, ForStatement)):
                self._collect_unsigned_annotations(s.body, func_scope=func_scope, hold_ints=hold_ints)
                self._collect_unsigned_annotations(getattr(s, 'else_body', None), func_scope=func_scope, hold_ints=hold_ints)
            elif isinstance(s, TryStatement):
                self._collect_unsigned_annotations(s.body, func_scope=func_scope, hold_ints=hold_ints)
                for c in s.except_clauses or []:
                    self._collect_unsigned_annotations(c.body, func_scope=func_scope, hold_ints=hold_ints)
                self._collect_unsigned_annotations(s.else_body, func_scope=func_scope, hold_ints=hold_ints)
                self._collect_unsigned_annotations(s.finally_body, func_scope=func_scope, hold_ints=hold_ints)

    @staticmethod
    def _restore_held_unsigned_ints(stmts):
        for s in find_nodes(stmts, lambda x: isinstance(x, AssignmentStatement)):
            val = getattr(s, 'value', None)
            if (
                isinstance(val, FunctionCall)
                and val.module == '__uint_hold__'
                and val.function == 'id'
                and val.args
            ):
                s.value = val.args[0]

    def _premark_mutable_string_vars(self, main_stmts: List[Statement], live_func_stmts: List[Statement]) -> None:
        """Pre-register non-parameter variables that ever hold a 128-byte 'string' buffer.

        Prevents mid-function / mid-scope promotion from 'str_ptr' (2-byte pointer) to
        'string' (128-byte inline buffer), e.g. `out = s; while ...: out = " " + out`.
        Formal function parameters are never promoted so their caller pointer ABI stays intact.
        """
        sem = getattr(self, 'semantic_analyzer', None)

        def _collect_scope_stmts(stmts, assigns_map, str_targets, ptr_targets, globals_decl):
            for s in stmts or []:
                if isinstance(s, GlobalStatement):
                    globals_decl.update(getattr(s, 'names', None) or [])
                elif isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                    assigns_map.setdefault(s.variable.name, []).append(s.value)
                elif isinstance(s, UnpackAssignment):
                    val_et = getattr(s.value, 'eval_type', None)
                    is_str_unpack = False
                    if isinstance(s.value, MethodCallExpr) and s.value.method_name in ('partition', 'rpartition'):
                        is_str_unpack = True
                    elif val_et is not None and getattr(val_et, 'elem_type', None) is not None and val_et.elem_type.is_string:
                        is_str_unpack = True
                    for t in getattr(s, 'targets', None) or []:
                        t_name = t.name if isinstance(t, Variable) else (
                            t.value.name if hasattr(t, 'value') and isinstance(t.value, Variable) else None
                        )
                        if t_name:
                            if is_str_unpack and not hasattr(t, 'value'):
                                str_targets.add(t_name)
                            else:
                                assigns_map.setdefault(t_name, []).append(0)
                elif isinstance(s, ForStatement):
                    v_name = s.variable.name if isinstance(s.variable, Variable) else (
                        s.variable if isinstance(s.variable, str) else None
                    )
                    it = getattr(s, 'iterable', None) or getattr(s, 'start', None)
                    if v_name and getattr(s, 'end', None) is None:
                        it_et = getattr(it, 'eval_type', None)
                        if isinstance(it, (str, StringConcat, FString)):
                            str_targets.add(v_name)
                        elif it_et is not None and (
                            it_et.is_string
                            or it_et.is_char
                            or (getattr(it_et, 'elem_type', None) is not None and it_et.elem_type.is_string)
                        ):
                            str_targets.add(v_name)
                        else:
                            assigns_map.setdefault(v_name, []).append(0)
                    elif v_name:
                        assigns_map.setdefault(v_name, []).append(0)
                    _collect_scope_stmts(s.body, assigns_map, str_targets, ptr_targets, globals_decl)
                    _collect_scope_stmts(getattr(s, 'else_body', None), assigns_map, str_targets, ptr_targets, globals_decl)
                elif isinstance(s, (IfStatement, WhileStatement)):
                    _collect_scope_stmts(s.body, assigns_map, str_targets, ptr_targets, globals_decl)
                    _collect_scope_stmts(getattr(s, 'else_body', None), assigns_map, str_targets, ptr_targets, globals_decl)
                elif isinstance(s, IfElifStatement):
                    for b in s.bodies or []:
                        _collect_scope_stmts(b, assigns_map, str_targets, ptr_targets, globals_decl)
                    _collect_scope_stmts(s.else_body, assigns_map, str_targets, ptr_targets, globals_decl)
                elif isinstance(s, TryStatement):
                    _collect_scope_stmts(s.body, assigns_map, str_targets, ptr_targets, globals_decl)
                    for c in s.except_clauses or []:
                        if getattr(c, 'target', None):
                            if getattr(c, 'target_is_obj', False):
                                assigns_map.setdefault(c.target, []).append(0)
                            else:
                                ptr_targets.add(c.target)
                        _collect_scope_stmts(c.body, assigns_map, str_targets, ptr_targets, globals_decl)
                    _collect_scope_stmts(s.else_body, assigns_map, str_targets, ptr_targets, globals_decl)
                    _collect_scope_stmts(s.finally_body, assigns_map, str_targets, ptr_targets, globals_decl)

        def _classify_rhs(node, str_vars, ptr_vars, non_str_vars):
            if node is None:
                return 'unknown'
            if isinstance(node, str):
                return 'string'
            if isinstance(node, (StringConcat, FString)):
                return 'string'
            if (
                isinstance(node, (
                    BooleanLiteral, FloatLiteral, ComplexLiteral,
                    ArrayLiteral, TupleLiteral, SetLiteral, DictLiteral,
                    ListComp, DictComp, ObjectInstantiation
                ))
                or isinstance(node, (int, float, bool))
            ):
                return 'non_string'
            if isinstance(node, Variable):
                if node.name == 'None':
                    return 'string'
                if node.name in non_str_vars:
                    return 'non_string'
                if node.name in str_vars:
                    return 'string'
                if node.name in ptr_vars:
                    return 'str_ptr'
                et = getattr(node, 'eval_type', None)
                if et is not None:
                    if et.is_string or et.is_char:
                        return 'str_ptr'
                    if not et.is_unknown and not et.is_none:
                        return 'non_string'
                return 'unknown'
            if isinstance(node, Expression):
                lk = _classify_rhs(node.left, str_vars, ptr_vars, non_str_vars)
                rk = _classify_rhs(node.right, str_vars, ptr_vars, non_str_vars)
                if node.operator in ('+', '*') and (lk in ('string', 'str_ptr') or rk in ('string', 'str_ptr')):
                    return 'string'
                if node.operator == '%' and lk in ('string', 'str_ptr'):
                    return 'string'
                et = getattr(node, 'eval_type', None)
                if et is not None and et.is_string and node.operator in ('+', '*', '%'):
                    return 'string'
                return 'non_string'
            if isinstance(node, SliceExpr):
                tgt = getattr(node, 'object', None)
                if tgt is None:
                    raw_t = getattr(node, 'target', None)
                    tgt = Variable(raw_t) if isinstance(raw_t, str) else raw_t
                if _classify_rhs(tgt, str_vars, ptr_vars, non_str_vars) in ('string', 'str_ptr'):
                    return 'string'
                et = getattr(node, 'eval_type', None)
                if et is not None and et.is_string:
                    return 'string'
                return 'non_string'
            if isinstance(node, ArrayAccess):
                arr_node = Variable(node.array) if isinstance(node.array, str) else node.array
                if _classify_rhs(arr_node, str_vars, ptr_vars, non_str_vars) in ('string', 'str_ptr'):
                    return 'string'
                et = getattr(node, 'eval_type', None)
                if et is not None:
                    if et.is_string or et.is_char:
                        return 'string'
                    if not et.is_unknown:
                        return 'non_string'
                return 'unknown'
            if isinstance(node, MethodCallExpr):
                if self.string_gen.is_string_method_call(node):
                    return 'string' if self.string_gen.get_method_return_type(node) == 'string' else 'non_string'
                if node.method_name in (
                    'upper', 'lower', 'trim', 'strip', 'lstrip', 'rstrip', 'replace',
                    'pad', 'format', 'join', 'zfill', 'center', 'ljust', 'rjust',
                    'capitalize', 'title', 'swapcase', 'removeprefix', 'removesuffix', 'expandtabs'
                ):
                    return 'string'
                et = getattr(node, 'eval_type', None)
                if et is not None and et.is_string:
                    return 'string'
                return 'non_string'
            if isinstance(node, FunctionCall):
                if (
                    node.module is not None
                    and not registry.is_registered(node.module, node.function)
                    and node.function in self.string_gen.ALL_STRING_METHODS
                ):
                    mc = MethodCallExpr(object=Variable(node.module), method_name=node.function, args=node.args)
                    return _classify_rhs(mc, str_vars, ptr_vars, non_str_vars)
                if node.module is None and node.function in (
                    'range', 'list', 'tuple', 'set', 'frozenset', 'dict', 'sorted', 'reversed'
                ):
                    return 'non_string'
                if node.module is None and (node.function in self.user_functions or node.function in self.user_function_types):
                    rt = self.user_function_types.get(node.function, 'number')
                    return 'string' if rt == 'string' else ('str_ptr' if rt == 'str_ptr' else 'non_string')
                if registry.is_registered(node.module, node.function):
                    if node.module is None and node.function in ('min', 'max'):
                        et = getattr(node, 'eval_type', None)
                        return 'string' if (et is not None and et.is_string) else 'non_string'
                    rt = registry.get_return_type(node.module, node.function)
                    return 'string' if rt == 'string' else ('str_ptr' if rt == 'str_ptr' else 'non_string')
                et = getattr(node, 'eval_type', None)
                if et is not None and et.is_string:
                    return 'string'
                return 'non_string'
            if isinstance(node, AttributeAccess):
                et = getattr(node, 'eval_type', None)
                if et is not None and et.is_string:
                    return 'str_ptr'
                return 'non_string'
            if isinstance(node, TernaryExpr):
                tk = _classify_rhs(node.true_expr, str_vars, ptr_vars, non_str_vars)
                fk = _classify_rhs(node.false_expr, str_vars, ptr_vars, non_str_vars)
                if 'non_string' in (tk, fk):
                    return 'non_string'
                if 'string' in (tk, fk):
                    return 'string'
                if 'str_ptr' in (tk, fk):
                    return 'str_ptr'
                return 'unknown'
            return 'non_string'

        def _solve_scope(assigns_map, init_str, init_ptr, init_non_str, excluded_vars):
            str_vars = set(init_str) - excluded_vars
            ptr_vars = set(init_ptr)
            non_str_vars = set(init_non_str)
            for _ in range(6):
                changed = False
                for v_name, rhs_list in assigns_map.items():
                    if v_name in excluded_vars:
                        continue
                    kinds = [_classify_rhs(r, str_vars, ptr_vars, non_str_vars) for r in rhs_list]
                    if 'non_string' in kinds:
                        if v_name not in non_str_vars:
                            non_str_vars.add(v_name)
                            str_vars.discard(v_name)
                            ptr_vars.discard(v_name)
                            changed = True
                    elif 'string' in kinds:
                        if v_name not in str_vars:
                            str_vars.add(v_name)
                            ptr_vars.discard(v_name)
                            changed = True
                    elif 'str_ptr' in kinds and v_name not in str_vars and v_name not in ptr_vars:
                        ptr_vars.add(v_name)
                        changed = True
                if not changed:
                    break
            return str_vars, ptr_vars, non_str_vars

        def _needs_premark(v_name: str, assigns_map, str_targets, ptr_targets, str_vars, ptr_vars, non_str_vars) -> bool:
            if v_name not in str_vars or v_name in non_str_vars:
                return False
            rhs_list = assigns_map.get(v_name, [])
            total_defs = len(rhs_list) + (1 if v_name in str_targets else 0) + (1 if v_name in ptr_targets else 0)
            if total_defs > 1 or v_name in ptr_targets:
                return True
            # Single assignment: check if RHS itself references `v_name` (e.g. inside a loop `v = " " + v`)
            if rhs_list:
                for ref in find_nodes(rhs_list[0], lambda x: isinstance(x, Variable)):
                    if ref.name == v_name:
                        return True
            return False

        top_stmts = list(main_stmts or []) + [
            s for s in (live_func_stmts or []) if not isinstance(s, FunctionDefStatement)
        ]
        g_assigns: Dict[str, list] = {}
        g_str_targets: Set[str] = set()
        g_ptr_targets: Set[str] = set()
        g_unused_decl: Set[str] = set()
        _collect_scope_stmts(top_stmts, g_assigns, g_str_targets, g_ptr_targets, g_unused_decl)
        top_level_names = set(g_assigns.keys()) | g_str_targets | g_ptr_targets

        g_str_vars, g_ptr_vars, g_non_str_vars = _solve_scope(
            g_assigns, g_str_targets, g_ptr_targets, set(), set()
        )
        prev_fn = self.current_function
        self.current_function = None
        for gv in sorted(g_str_vars):
            if _needs_premark(gv, g_assigns, g_str_targets, g_ptr_targets, g_str_vars, g_ptr_vars, g_non_str_vars):
                self.data_gen.get_variable(gv, var_type='string')
                self.current_var_types[gv] = 'string'

        for s in live_func_stmts or []:
            if not isinstance(s, FunctionDefStatement):
                continue
            params = set(s.params or [])
            p_ptr: Set[str] = set()
            p_non_str: Set[str] = set()
            for p in params:
                pt = sem.get_param_type(s.name, p) if sem else 'number'
                if pt in ('str_ptr', 'string'):
                    p_ptr.add(p)
                else:
                    p_non_str.add(p)

            f_assigns: Dict[str, list] = {}
            f_str_targets: Set[str] = set()
            f_ptr_targets: Set[str] = set()
            f_globals: Set[str] = set()
            _collect_scope_stmts(s.body, f_assigns, f_str_targets, f_ptr_targets, f_globals)

            init_str = set(f_str_targets) | ((g_str_vars - params) & (f_globals | top_level_names))
            init_ptr = set(f_ptr_targets) | p_ptr | ((g_ptr_vars - params) & (f_globals | top_level_names))
            init_non_str = set(p_non_str) | ((g_non_str_vars - params) & (f_globals | top_level_names))

            f_str_vars, f_ptr_vars, f_non_str_vars = _solve_scope(
                f_assigns, init_str, init_ptr, init_non_str, params
            )
            for fv in sorted(f_str_vars):
                if fv in params or fv in f_non_str_vars:
                    continue
                is_shared_global = fv in f_globals or fv in top_level_names or fv.startswith(('__closure_', '__fptr_arg_', '__clsattr_'))
                if is_shared_global:
                    combined_defs = len(f_assigns.get(fv, [])) + len(g_assigns.get(fv, []))
                    if combined_defs > 1 or _needs_premark(fv, f_assigns, f_str_targets, f_ptr_targets, f_str_vars, f_ptr_vars, f_non_str_vars):
                        self.current_function = None
                        self.data_gen.get_variable(fv, var_type='string')
                        self.current_var_types[fv] = 'string'
                elif _needs_premark(fv, f_assigns, f_str_targets, f_ptr_targets, f_str_vars, f_ptr_vars, f_non_str_vars):
                    self.current_function = s.name
                    self.data_gen.get_variable(fv, var_type='string')

        self.current_function = prev_fn

    def generate(self, ast: Program, is_kernel: bool = True) -> List[str]:
        self.is_kernel = is_kernel
        self.explicit_kernel_entry = False
        self._emit_raise = False
        self.unsigned_vars = set()
        self.unsigned_var_types = {}
        self.unsigned_funcs = set()
        has_kernel_entry = any(
            isinstance(n, FunctionCall) and n.module == 'cpu' and n.function == 'kernel_entry'
            for n in find_nodes(ast.statements, lambda _: True)
        )
        if has_kernel_entry:
            is_kernel = True
            self.is_kernel = True
            self.explicit_kernel_entry = True
        orig_runtime_assigns = {}
        for idx, s in enumerate(getattr(ast, 'statements', []) or []):
            if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                if isinstance(s.value, MethodCallExpr) and s.value.method_name in ('upper', 'lower') and isinstance(s.value.object, Variable) and not s.value.args:
                    orig_runtime_assigns[(idx, s.variable.name)] = s.value
                elif isinstance(s.value, FString):
                    if all(isinstance(p, (str, Variable, int)) for p in s.value.parts):
                        orig_runtime_assigns[(idx, s.variable.name)] = s.value
        from tensorlang.semantics import FunctionDesugaringPass
        ast = FunctionDesugaringPass().run(ast)
        self._collect_unsigned_annotations(ast.statements, hold_ints=(self.opt_level > 0))
        if self.opt_level > 0:
            ast = self.optimizer.optimize_ast(ast)
            self._restore_held_unsigned_ints(ast.statements)
        if orig_runtime_assigns:
            for idx, s in enumerate(getattr(ast, 'statements', []) or []):
                if isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable) and (idx, s.variable.name) in orig_runtime_assigns:
                    if isinstance(s.value, str):
                        s.value = orig_runtime_assigns[(idx, s.variable.name)]

        # AST-driven semantic analysis (replaces hardcoded parameter/function name heuristics)
        self.semantic_analyzer = SemanticAnalyzer()
        self.semantic_analyzer.analyze(ast)
        self._collect_unsigned_annotations(ast.statements, hold_ints=False)
        self.unsigned_vars.update(getattr(self.semantic_analyzer, 'unsigned_vars', set()))
        self.unsigned_funcs.update(getattr(self.semantic_analyzer, 'unsigned_funcs', set()))

        self.debug.stats['total_statements'] = len(ast.statements)
        self.current_function = None
        self.loop_stack = []
        self.try_stack = []
        self.user_functions = dict(self.semantic_analyzer.user_functions)
        self.user_function_types = dict(self.semantic_analyzer.user_function_types)
        self.auto_irq_vectors = []
        self.isr_installed_funcs = set()
        self.custom_org = None
        self.tail_asm_lines = []
        self.ram_vars_base = None
        self.warnings = []
        self._emitted_warnings = set()
        self._manual_ds_changed = False

        func_stmts = [s for s in ast.statements if isinstance(s, (FunctionDefStatement, ClassDefStatement))]
        main_stmts = [s for s in ast.statements if not isinstance(s, (FunctionDefStatement, ClassDefStatement))]
        live_funcs = self._analyze_call_graph(main_stmts, func_stmts)
        self.user_functions = {k: v for k, v in self.user_functions.items() if k in live_funcs}

        live_func_stmts = []
        for s in func_stmts:
            if isinstance(s, FunctionDefStatement) and s.name in live_funcs:
                live_func_stmts.append(s)
            elif isinstance(s, ClassDefStatement):
                if getattr(s, 'class_vars', None):
                    live_func_stmts.extend(s.class_vars)
                for m in s.methods:
                    if m.name in live_funcs:
                        live_func_stmts.append(m)
        self.has_exceptions = self._detect_exceptions([main_stmts, live_func_stmts])
        read_vars = set()
        for root in (main_stmts, live_func_stmts):
            for s in root:
                scan_target = s.value if (isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable)) else s
                for vn in find_nodes(scan_target, lambda x: isinstance(x, Variable)):
                    read_vars.add(vn.name)
                for aa in find_nodes(scan_target, lambda x: isinstance(x, ArrayAccess)):
                    if isinstance(aa.array, str):
                        read_vars.add(aa.array)
                for sl in find_nodes(scan_target, lambda x: isinstance(x, SliceExpr)):
                    if isinstance(getattr(sl, 'target', None), str):
                        read_vars.add(sl.target)
                for attr in find_nodes(scan_target, lambda x: isinstance(x, AttributeAccess)):
                    fb = getattr(attr, 'fallback_cls_var', None)
                    if isinstance(fb, str):
                        read_vars.add(fb)
        main_stmts = [
            s for s in main_stmts
            if not (
                isinstance(s, AssignmentStatement)
                and isinstance(s.variable, Variable)
                and (type(s.value) is int or isinstance(s.value, str))
                and not s.variable.name.startswith('__clsattr_')
                and s.variable.name not in read_vars
            )
        ]

        self._premark_mutable_string_vars(main_stmts, live_func_stmts)

        body_code = []
        self.asm_code = body_code
        for stmt in main_stmts:
            self._generate_statement(stmt)

        func_code = []
        if func_stmts:
            self.asm_code = func_code
            self.asm_code.extend(["", "; --- ПОЛЬЗОВАТЕЛЬСКИЕ ФУНКЦИИ ---"])
            for stmt in func_stmts:
                if isinstance(stmt, FunctionDefStatement):
                    if stmt.name not in live_funcs:
                        continue
                    self._generate_statement(stmt)
                elif isinstance(stmt, ClassDefStatement):
                    stmt.methods = [m for m in stmt.methods if m.name in live_funcs]
                    if stmt.methods:
                        self._generate_statement(stmt)

        init_disk_code = []
        if 'init_disk_params' in self.used_functions:
            init_disk_code = [
                "    call init_disk_params",
                "    call compute_root_params",
                ""
            ]
            self.used_functions.update(['init_disk_params', 'compute_root_params'])

        if 'mouse' in self.used_functions:
            self.used_functions.add('vga_flip')

        emit_raise = self.has_exceptions or ('raise_dispatch' in self.used_functions)
        self._emit_raise = emit_raise
        if emit_raise:
            self._val_err_pfx_lbl = self.data_gen.add_string("ValueError: ")

        if self.is_kernel:
            is_kernel = True
        single_section_mode = bool(self.tail_asm_lines)
        if self.custom_org is not None:
            header = ["[BITS 16]", f"[ORG {hex(self.custom_org)}]"]
        else:
            header = ASMTemplates.KERNEL_HEADER.copy() if is_kernel else ASMTemplates.PROGRAM_HEADER.copy()
        self.asm_code = list(header)
        if single_section_mode:
            self.asm_code.extend(["", "main:"])
        else:
            self.asm_code.extend(["", "section .text", "", "main:"])
        if not is_kernel and self.custom_org is None and 'check_ctrl_c' in self.used_functions:
            self.asm_code.extend([
                "    mov [cs:ctrlc_initial_sp], sp",
                "    push ax",
                "    push es",
                "    xor ax, ax",
                "    mov es, ax",
                "    mov ax, [es:0x04F0]",
                "    mov [cs:ctrlc_saved_color], ax",
                "    mov byte [es:0x04E5], 0",
                "    pop es",
                "    pop ax",
            ])
        if emit_raise:
            self.asm_code.append("    mov [exc_initial_sp], sp")
        self.asm_code.extend(init_disk_code)
        if self.auto_irq_vectors:
            self.asm_code.extend(build_auto_ivt_install_lines(self.auto_irq_vectors))
        self.asm_code.extend(body_code)

        if is_kernel or self.custom_org is not None:
            self.asm_code.extend(["    jmp $ ; Вечный цикл ядра"])
        else:
            if 'check_ctrl_c' in self.used_functions:
                self.asm_code.extend([
                    "    push ax",
                    "    push es",
                    "    mov ax, cs",
                    "    cmp ax, 0x3000",
                    "    jb .skip_ctrlc_disarm",
                    "    xor ax, ax",
                    "    mov es, ax",
                    "    mov byte [es:0x04E4], 0",
                    "    mov byte [es:0x04E5], 0",
                    ".skip_ctrlc_disarm:",
                    "    pop es",
                    "    pop ax",
                ])
            self.asm_code.extend(["    retf ; Возврат в ядро"])

        if func_code:
            self.asm_code.extend(func_code)

        if self.opt_level > 0:
            self.asm_code = self.optimizer.optimize_asm(self.asm_code)
            self.asm_code = self.peephole_optimizer.optimize(self.asm_code)
            self.asm_code = self.jump_threading_optimizer.optimize(self.asm_code)

        runtime_text_lines, runtime_bss_lines = self.runtime_builder.build_runtime_asm_sections(
            self.asm_code,
            split_bss=not single_section_mode,
        )
        if runtime_text_lines:
            self.asm_code.extend(runtime_text_lines)

        _, emitted_bss = self.data_gen.generate_data_and_bss_sections(
            single_section=single_section_mode,
            extra_data_lines=self.extra_data_lines,
            extra_bss_lines=runtime_bss_lines,
        )

        if self.custom_org is not None and not single_section_mode and emitted_bss:
            bss_zero_stub = [
                "    cld",
                "    mov di, _bss_start",
                "    mov cx, _bss_end",
                "    sub cx, di",
                "    jz .bss_zero_done",
                "    xor al, al",
                "    rep stosb",
                ".bss_zero_done:",
            ]
            for idx_line, ln in enumerate(self.asm_code):
                if ln.strip() == "main:":
                    self.asm_code[idx_line + 1:idx_line + 1] = bss_zero_stub
                    break

        if self.tail_asm_lines:
            self.asm_code.extend(["", "; --- ВЫРАВНИВАНИЕ И СИГНАТУРА ОБРАЗА ---"] + self.tail_asm_lines)

        return self.asm_code

    def _add_debug_comments(self):
        debug_comments = ["; ========== ОТЛАДОЧНАЯ ИНФОРМАЦИЯ ==========", f"; Переменные: {len(self.variables)}"]
        for var_name, var_info in self.variables.items():
            size = var_info.get('size', 1)
            size_str = {1: 'db', 2: 'dw', 4: 'dd'}.get(size, 'db')
            debug_comments.append(f";   {var_name}: {var_info['type']} (id: {var_info['id']}, size: {size} ({size_str}))")
        debug_comments.extend([
            f"; Используемые функции: {len(self.used_functions)}",
            f"; Импортированные модули: {', '.join(self.imported_modules) if self.imported_modules else 'нет'}",
            "; ======================================\n"
        ])
        self.asm_code = debug_comments + self.asm_code

    def _generate_statement(self, stmt: Statement, parent_id: str = None):
        if stmt is None:
            return
        if isinstance(stmt, list):
            for s in stmt:
                self._generate_statement(s, parent_id)
            return

        if getattr(stmt, 'line_num', None):
            self.current_line_num = stmt.line_num
        if getattr(stmt, 'source_line', None):
            self.current_source_line = stmt.source_line

        if isinstance(stmt, PrintStatement):
            self.stmt_gen.generate_print(stmt)
        elif isinstance(stmt, AssignmentStatement):
            self.stmt_gen.generate_assignment(stmt)
        elif isinstance(stmt, IfStatement):
            self.stmt_gen.generate_if(stmt)
        elif isinstance(stmt, IfElifStatement):
            self.stmt_gen.generate_if_elif(stmt)
        elif isinstance(stmt, WhileStatement):
            self.stmt_gen.generate_while(stmt)
        elif isinstance(stmt, ForStatement):
            self.stmt_gen.generate_for(stmt)
        elif isinstance(stmt, BreakStatement):
            self.stmt_gen.generate_break(stmt)
        elif isinstance(stmt, ContinueStatement):
            self.stmt_gen.generate_continue(stmt)
        elif isinstance(stmt, ImportStatement):
            self.stmt_gen.generate_import(stmt)
        elif isinstance(stmt, FunctionCall):
            self.stmt_gen.generate_function_call_statement(stmt)
        elif isinstance(stmt, ArrayAssignment):
            self.stmt_gen.generate_array_assignment(stmt)
        elif isinstance(stmt, FunctionDefStatement):
            self.stmt_gen.generate_function_def(stmt)
        elif isinstance(stmt, ClassDefStatement):
            self.stmt_gen.generate_class_def(stmt)
        elif isinstance(stmt, AttributeAssignment):
            self.stmt_gen.generate_attribute_assignment(stmt)
        elif isinstance(stmt, MethodCallExpr):
            self.stmt_gen.generate_method_call_statement(stmt)
        elif isinstance(stmt, ReturnStatement):
            self.stmt_gen.generate_return(stmt)
        elif isinstance(stmt, TryStatement):
            self.stmt_gen.generate_try(stmt)
        elif isinstance(stmt, RaiseStatement):
            self.stmt_gen.generate_raise(stmt)
        elif isinstance(stmt, UnpackAssignment):
            self.stmt_gen.generate_unpack_assignment(stmt)
        elif isinstance(stmt, DelStatement):
            self.stmt_gen.generate_del(stmt)

    def _generate_functions(self):
        return self.runtime_builder.build_runtime_asm()

    def get_debug_info(self) -> DebugInfo:
        return self.debug

    def _enter_scope(self, scope_type: str):
        self.scope_stack.append(f"{scope_type}_{self._get_counter(scope_type)}")
        self.current_scope = "/".join(self.scope_stack)

    def _exit_scope(self):
        self.scope_stack.pop()
        self.current_scope = self.scope_stack[-1] if self.scope_stack else "global"

    def _get_counter(self, scope_type: str) -> int:
        if scope_type in ('if', 'if_elif'):
            return self.if_counter
        elif scope_type == 'while':
            return self.while_counter
        elif scope_type == 'for':
            return self.for_counter
        return 0