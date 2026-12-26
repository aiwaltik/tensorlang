from tensorlang.ast import (
    Statement, PrintStatement, AssignmentStatement, IfStatement, IfElifStatement,
    WhileStatement, ForStatement, ImportStatement, FunctionCall, Variable,
    Expression, FString, ArrayAssignment, ArrayAccess, ArrayLiteral,
    TupleLiteral, DictLiteral, SetLiteral, StarredArg, DoubleStarredArg,
    SliceExpr, CompClause, ListComp, DictComp, TernaryExpr, UnpackAssignment,
    DelStatement, KeywordArgument, StringConcat, BooleanLiteral, FloatLiteral,
    ComplexLiteral, ModuleAttribute, FunctionDefStatement, ReturnStatement,
    ClassDefStatement, ObjectInstantiation, AttributeAccess, AttributeAssignment,
    MethodCallExpr, BreakStatement, ContinueStatement, Condition, LogicalCondition,
    ExceptClause, TryStatement, RaiseStatement
)
from tensorlang.runtime import registry, get_module_constant
from tensorlang.core.compiler_warnings import warn_if_ds_clobbered_var
from tensorlang.runtime.modules.irq_pkg.isr_codegen import (
    parse_irq_handler_decorator,
    emit_isr_stub_for_function,
)
from .base_generator import BaseGenerator

try:
    from tensorlang.frontend.parser.ast_nodes import MatchStatement, MatchCase, EnumDefStatement
except ImportError:
    MatchStatement = None
    MatchCase = None
    EnumDefStatement = None

try:
    from tensorlang.runtime.modules import pmode_mod
    pmode_mod.register_module(registry)
except Exception:
    pass


class StatementGenerator(BaseGenerator):
    """Generates x86 real-mode assembly for statements and control flow."""
    MAX_SPLIT_ITEMS = 64

    def generate_function_call_statement(self, stmt: FunctionCall):
        self.expr_gen.generate_function_call(stmt, 'ax', is_statement=True)

    def generate_method_call_statement(self, stmt: MethodCallExpr):
        self.expr_gen.generate_method_call(stmt, 'ax')

    def generate_function_def(self, stmt: FunctionDefStatement):
        self.parent.current_function = stmt.name
        saved_var_types = dict(self.parent.current_var_types)
        fn_prefix = f"{stmt.name}_"
        for k_name, v_info in self.parent.variables.items():
            if k_name.startswith(fn_prefix) and (v_info.get('type') == 'string' or v_info.get('ever_string')):
                local_short = k_name[len(fn_prefix):]
                if local_short not in stmt.params:
                    self.parent.current_var_types[local_short] = 'string'

        param_infos = []
        for param in stmt.params:
            sem = getattr(self.parent, 'semantic_analyzer', None)
            p_type = sem.get_param_type(stmt.name, param) if sem else 'number'
            p_size = 8 if p_type == 'complex' else (4 if p_type == 'float' else 2)
            p_info = self.data_gen.get_variable(param, p_type, p_size)
            self.parent.current_var_types[param] = p_info.get('type', 'number')
            param_infos.append(p_info)

        vec_num = parse_irq_handler_decorator(getattr(stmt, 'decorators', None))
        if vec_num is not None or stmt.name in getattr(self.parent, 'isr_installed_funcs', set()):
            emit_isr_stub_for_function(self, stmt, param_infos, vec_num)

        self.emit("")
        self.emit(f"user_func_{stmt.name}_fptr:")
        if stmt.name in getattr(self.parent, 'address_taken_funcs', set()):
            for i, p_info in enumerate(param_infos):
                arg_info = self.data_gen.get_variable(f"__fptr_arg_{i}", 'number', 2)
                self.emit_lines([
                    f"    mov ax, [var_{arg_info['id']}]",
                    f"    mov [var_{p_info['id']}], ax"
                ])
        self.emit(f"user_func_{stmt.name}:")

        for body_stmt in stmt.body:
            self.parent._generate_statement(body_stmt)

        self.emit_lines([
            f"user_func_{stmt.name}_exit:",
            "    ret"
        ])
        self.parent.current_var_types = saved_var_types
        self.parent.current_function = None

    def generate_class_def(self, stmt: ClassDefStatement):
        for method in stmt.methods:
            self.generate_function_def(method)

    def generate_attribute_assignment(self, stmt: AttributeAssignment):
        offset = self.parent.get_attr_offset(stmt.target.attribute)
        val_t = self.expr_gen._get_expr_type(stmt.value)
        if val_t == 'float':
            self.expr_gen._load_float_operand(stmt.value, 'dx:ax')
            self.emit_lines(["    push dx", "    push ax"])
            self.expr_gen._generate_value_to_reg(stmt.target.object, 'bx')
            self.emit_lines([
                "    pop ax",
                "    pop dx",
                f"    mov [bx + {offset}], ax ; float attribute {stmt.target.attribute} lo",
                f"    mov [bx + {offset + 2}], dx ; float attribute {stmt.target.attribute} hi"
            ])
        elif val_t in ('string', 'str_ptr'):
            self.expr_gen._load_string_arg(stmt.value, 'si')
            self.emit("    push si")
            self.expr_gen._generate_value_to_reg(stmt.target.object, 'bx')
            self.emit_lines([
                "    pop ax",
                f"    mov [bx + {offset}], ax ; str attribute {stmt.target.attribute} assignment"
            ])
        else:
            self.expr_gen._generate_value_to_reg(stmt.value, 'ax')
            self.emit("    push ax")
            self.expr_gen._generate_value_to_reg(stmt.target.object, 'bx')
            self.emit_lines([
                "    pop ax",
                f"    mov [bx + {offset}], ax ; attribute {stmt.target.attribute} assignment"
            ])

    def generate_return(self, stmt: ReturnStatement):
        if stmt.value is not None:
            if isinstance(stmt.value, BooleanLiteral) or (isinstance(stmt.value, bool) and not isinstance(stmt.value, int)):
                b_val = 1 if (stmt.value.value if isinstance(stmt.value, BooleanLiteral) else stmt.value) else 0
                self.emit_lines([f"    mov ax, {b_val}", "    mov si, ax"])
            elif isinstance(stmt.value, ComplexLiteral):
                self.expr_gen._load_complex_operand(stmt.value)
            elif isinstance(stmt.value, FloatLiteral):
                self.emit_lines([
                    f"    mov ax, {stmt.value.value & 0xFFFF}",
                    f"    mov dx, {(stmt.value.value >> 16) & 0xFFFF}"
                ])
            elif isinstance(stmt.value, int):
                self.emit(f"    mov ax, {stmt.value}")
            elif isinstance(stmt.value, str):
                self.emit_lines([f"    mov si, {self.data_gen.add_string(stmt.value)}", "    mov ax, si"])
            elif isinstance(stmt.value, Variable):
                if stmt.value.name == 'None':
                    self.emit_lines([f"    mov si, {self.data_gen.add_string('None')}", "    mov ax, si"])
                elif (
                    stmt.value.name in self.parent.user_functions
                    and stmt.value.name not in self.parent.variables
                    and not (self.parent.current_function and f"{self.parent.current_function}_{stmt.value.name}" in self.parent.variables)
                ):
                    self.emit_lines([f"    mov ax, user_func_{stmt.value.name}_fptr", "    mov si, ax"])
                else:
                    var_info = self.data_gen.get_variable(stmt.value.name)
                    rt = self.parent.current_var_types.get(stmt.value.name, var_info.get('type', 'number'))
                    if var_info['type'] == 'string' or var_info.get('ever_string') or rt == 'string':
                        self.emit_lines([f"    mov si, var_{var_info['id']}", "    mov ax, si"])
                    elif var_info['type'] == 'complex' or rt == 'complex':
                        self.emit_lines([
                            f"    mov ax, [var_{var_info['id']}]",
                            f"    mov dx, [var_{var_info['id']}+2]",
                            f"    mov bx, [var_{var_info['id']}+4]",
                            f"    mov cx, [var_{var_info['id']}+6]"
                        ])
                    elif var_info['type'] == 'float' or rt == 'float':
                        self.emit_lines([
                            f"    mov ax, [var_{var_info['id']}]",
                            f"    mov dx, [var_{var_info['id']}+2]"
                        ])
                    else:
                        self.emit_lines([f"    mov ax, [var_{var_info['id']}]", "    mov si, ax"])
            elif isinstance(stmt.value, StringConcat):
                self.expr_gen.generate_string_concat(stmt.value)
                self.emit("    mov ax, si")
            elif isinstance(stmt.value, Expression):
                expr_t = self.expr_gen._get_expr_type(stmt.value)
                if expr_t == 'string':
                    if stmt.value.operator == '*':
                        self.parent.string_gen.generate_string_repeat(stmt.value, 'si')
                    elif stmt.value.operator == '%':
                        self.parent.string_gen.generate_percent_format(stmt.value, 'si')
                    else:
                        self.expr_gen.generate_string_concat(stmt.value)
                    self.emit("    mov ax, si")
                elif expr_t == 'complex':
                    self.expr_gen.generate_complex_expression(stmt.value)
                elif expr_t == 'float':
                    self.expr_gen.generate_expression(stmt.value)
                else:
                    self.expr_gen.generate_expression(stmt.value, 'ax')
                    self.emit("    mov si, ax")
            elif isinstance(stmt.value, FunctionCall):
                if stmt.value.module is None and stmt.value.function == 'round' and len(stmt.value.args) >= 2:
                    ret_t = 'float'
                elif stmt.value.module is None and (stmt.value.function in self.parent.user_functions or stmt.value.function in getattr(self.parent, 'user_function_types', {})):
                    ret_t = getattr(self.parent, 'user_function_types', {}).get(stmt.value.function, 'number')
                else:
                    ret_t = registry.get_return_type(stmt.value.module, stmt.value.function)
                if ret_t == 'complex':
                    self.expr_gen.generate_function_call(stmt.value, 'dx:ax:cx:bx')
                elif ret_t == 'float':
                    self.expr_gen.generate_function_call(stmt.value, 'dx:ax')
                else:
                    self.expr_gen.generate_function_call(stmt.value, 'ax')
                    self.emit("    mov si, ax")
            elif isinstance(stmt.value, ArrayAccess):
                elem_t = self.expr_gen._get_expr_type(stmt.value)
                if elem_t == 'float':
                    self.expr_gen.generate_array_access(stmt.value, 'dx:ax')
                elif elem_t in ('string', 'str_ptr', 'char'):
                    self.expr_gen.generate_array_access(stmt.value, 'si')
                    self.emit("    mov ax, si")
                else:
                    self.expr_gen.generate_array_access(stmt.value, 'ax')
                    self.emit("    mov si, ax")
            elif isinstance(stmt.value, AttributeAccess):
                attr_t = self.expr_gen._get_expr_type(stmt.value)
                if attr_t == 'float':
                    self.expr_gen.generate_attribute_access(stmt.value, 'dx:ax')
                elif attr_t in ('string', 'str_ptr'):
                    self.expr_gen.generate_attribute_access(stmt.value, 'si')
                    self.emit("    mov ax, si")
                else:
                    self.expr_gen.generate_attribute_access(stmt.value, 'ax')
                    self.emit("    mov si, ax")
            elif isinstance(stmt.value, (TupleLiteral, ArrayLiteral, DictLiteral, SetLiteral)):
                self.emit("    xor ax, ax")
            else:
                self.expr_gen._generate_value_to_reg(stmt.value, 'ax')
                self.emit("    mov si, ax")

        for entry in reversed(getattr(self.parent, 'try_stack', [])):
            if entry.get('func') == self.parent.current_function:
                if entry.get('active_frame'):
                    self.emit("    dec word [exc_depth]")
                if entry.get('finally_body') and entry.get('phase') != 'finally':
                    self.emit_lines(["    push ax", "    push dx", "    push si"])
                    for f_stmt in entry['finally_body']:
                        self.parent._generate_statement(f_stmt)
                    self.emit_lines(["    pop si", "    pop dx", "    pop ax"])

        if self.parent.current_function:
            self.emit(f"    jmp user_func_{self.parent.current_function}_exit")
        else:
            self.emit("    ret")

    def generate_array_assignment(self, stmt: ArrayAssignment):
        self.parent.collection_gen.generate_array_assignment(stmt)

    def _generate_dict_assignment(self, dict_info, key_val, value):
        self.parent.collection_gen._generate_dict_assignment(dict_info, key_val, value)

    def _generate_print_array(self, var_info, use_color: bool = False):
        self.parent.print_gen._generate_print_array(var_info, use_color=use_color)

    def _generate_print_tuple(self, var_info, use_color: bool = False):
        self.parent.print_gen._generate_print_tuple(var_info, use_color=use_color)

    def _generate_print_dict(self, var_info, use_color: bool = False):
        self.parent.print_gen._generate_print_dict(var_info, use_color=use_color)

    def _generate_single_print_value(self, value):
        self.parent.print_gen._generate_single_print_value(value)

    def generate_print(self, stmt: PrintStatement):
        self.parent.print_gen.generate_print(stmt)

    def generate_assignment(self, stmt: AssignmentStatement):
        var_name, value = stmt.variable.name, stmt.value
        warn_if_ds_clobbered_var(self.parent, var_name)
        if hasattr(self.parent, 'deleted_vars'):
            self.parent.deleted_vars.discard(var_name)

        if isinstance(value, TernaryExpr):
            self._generate_ternary_assignment(var_name, value)
            return

        if isinstance(value, BooleanLiteral) or (isinstance(value, bool) and not isinstance(value, int)):
            self.parent.current_var_types[var_name] = 'bool'
            var_info = self.data_gen.get_variable(var_name, var_type='bool', size=2)
            bool_int = 1 if (value.value if isinstance(value, BooleanLiteral) else value) else 0
            self.emit(f"    mov word [var_{var_info['id']}], {bool_int}")

        elif isinstance(value, (Condition, LogicalCondition)):
            self.parent.current_var_types[var_name] = 'bool'
            var_info = self.data_gen.get_variable(var_name, var_type='bool', size=2)
            self.cond_gen.generate_condition_value(value, 'ax')
            self.emit(f"    mov word [var_{var_info['id']}], ax")

        elif isinstance(value, int):
            self.parent.current_var_types[var_name] = 'number'
            var_info = self.data_gen.get_variable(var_name, var_type='number', size=2)
            self.emit(f"    mov word [var_{var_info['id']}], {value & 0xFFFF}")

        elif isinstance(value, FloatLiteral):
            self.parent.current_var_types[var_name] = 'float'
            var_info = self.data_gen.get_variable(var_name, var_type='float', size=4)
            self.emit_lines([
                f"    mov word [var_{var_info['id']}], {value.value & 0xFFFF} ; float: {value}",
                f"    mov word [var_{var_info['id']}+2], {(value.value >> 16) & 0xFFFF}"
            ])

        elif isinstance(value, ComplexLiteral):
            self.parent.current_var_types[var_name] = 'complex'
            var_info = self.data_gen.get_variable(var_name, var_type='complex', size=8)
            self.data_gen.add_string(str(value))
            re_val = FloatLiteral.from_float(value.real).value
            im_val = FloatLiteral.from_float(value.imag).value
            self.emit_lines([
                f"    mov word [var_{var_info['id']}], {re_val & 0xFFFF} ; complex: {value}",
                f"    mov word [var_{var_info['id']}+2], {(re_val >> 16) & 0xFFFF}",
                f"    mov word [var_{var_info['id']}+4], {im_val & 0xFFFF}",
                f"    mov word [var_{var_info['id']}+6], {(im_val >> 16) & 0xFFFF}"
            ])

        elif isinstance(value, str):
            self.parent.current_var_types[var_name] = 'string'
            var_info = self.data_gen.get_variable(var_name, var_type='string')
            var_info['const_str_val'] = value
            self.emit_strcpy(
                src_si=self.data_gen.add_string(value),
                dst_di=f"var_{var_info['id']}",
                prefix="copy_loop"
            )

        elif isinstance(value, Variable):
            if value.name in getattr(self.parent, 'deleted_vars', set()):
                self.parent._emit_runtime_raise(12, f"NameError: name '{value.name}' is not defined")
                return
            if value.name == 'None':
                self.parent.current_var_types[var_name] = 'string'
                var_info = self.data_gen.get_variable(var_name, var_type='string')
                self.emit_strcpy(
                    src_si=self.data_gen.add_string('None'),
                    dst_di=f"var_{var_info['id']}",
                    prefix="copy_none"
                )
                return
            if (
                value.name in self.parent.user_functions
                and value.name not in self.parent.variables
                and not (self.parent.current_function and f"{self.parent.current_function}_{value.name}" in self.parent.variables)
            ):
                self.parent.current_var_types[var_name] = 'number'
                dest_info = self.data_gen.get_variable(var_name, var_type='number', size=2)
                self.emit(f"    mov word [var_{dest_info['id']}], user_func_{value.name}_fptr")
                return

            src_type = self.parent.current_var_types.get(value.name, 'number')
            source_info = self.data_gen.get_variable(value.name)
            actual_dest = self.data_gen._resolve_collection_var_name(var_name)
            if source_info.get('type') in ('array', 'tuple', 'set', 'frozenset'):
                seq_type = source_info['type']
                self.parent.current_var_types[var_name] = seq_type
                if actual_dest not in self.parent.variables:
                    # Reference semantics (aliasing) when assigning to a new variable
                    self.parent.variables[actual_dest] = source_info
                    if seq_type == 'tuple':
                        self.parent.tuples[var_name] = source_info
                    elif seq_type == 'set':
                        self.parent.sets[var_name] = source_info
                    elif seq_type == 'frozenset':
                        self.parent.frozensets[var_name] = source_info
                    if value.name in self.parent.mixed_element_types:
                        self.parent.mixed_element_types[var_name] = list(self.parent.mixed_element_types[value.name])
                    if value.name in self.parent.nested_arrays:
                        self.parent.nested_arrays[var_name] = self.parent.nested_arrays[value.name]
                    return
                self.parent.collection_gen.emit_copy_sequence_var(var_name, source_info)
                return
            elif source_info.get('type') == 'dict':
                self.parent.current_var_types[var_name] = 'dict'
                if actual_dest not in self.parent.variables:
                    self.parent.variables[actual_dest] = source_info
                    if value.name in self.parent.nested_dicts:
                        self.parent.nested_dicts[var_name] = self.parent.nested_dicts[value.name]
                    if value.name in self.parent.dict_key_types:
                        self.parent.dict_key_types[var_name] = self.parent.dict_key_types[value.name]
                    return
                self.parent.collection_gen.emit_copy_dict_var(var_name, source_info)
                return
            elif source_info.get('type') == 'range':
                self.parent.current_var_types[var_name] = 'range'
                self.parent.variables[actual_dest] = source_info
                self.parent.ranges[var_name] = source_info
                return

            dest_info = self.data_gen.get_variable(var_name, var_type=source_info['type'], size=source_info.get('size', 1))
            if dest_info.get('type') == 'string' or dest_info.get('ever_string'):
                self.parent.current_var_types[var_name] = 'string'
                if src_type == 'string' or source_info.get('type') == 'string' or source_info.get('ever_string'):
                    self.emit_strcpy(
                        src_si=f"var_{source_info['id']}",
                        dst_di=f"var_{dest_info['id']}",
                        prefix="copy_loop_var"
                    )
                else:
                    self.emit(f"    mov si, [var_{source_info['id']}]")
                    self.emit_strcpy(
                        dst_di=f"var_{dest_info['id']}",
                        prefix="copy_ptr_to_str"
                    )
                return

            self.parent.current_var_types[var_name] = src_type

            if src_type == 'bool' or source_info.get('type') == 'bool':
                if source_info.get('size', 2) == 1:
                    self.emit_lines([f"    mov al, [var_{source_info['id']}]", "    xor ah, ah", f"    mov [var_{dest_info['id']}], ax"])
                else:
                    self.emit_lines([f"    mov ax, [var_{source_info['id']}]", f"    mov [var_{dest_info['id']}], ax"])
            elif src_type == 'complex' or source_info.get('type') == 'complex':
                self.parent.current_var_types[var_name] = 'complex'
                dest_info = self.data_gen.get_variable(var_name, var_type='complex', size=8)
                self.emit_lines([
                    f"    mov ax, [var_{source_info['id']}]",
                    f"    mov dx, [var_{source_info['id']}+2]",
                    f"    mov [var_{dest_info['id']}], ax",
                    f"    mov [var_{dest_info['id']}+2], dx",
                    f"    mov ax, [var_{source_info['id']}+4]",
                    f"    mov dx, [var_{source_info['id']}+6]",
                    f"    mov [var_{dest_info['id']}+4], ax",
                    f"    mov [var_{dest_info['id']}+6], dx"
                ])
            elif src_type == 'number':
                if source_info.get('size', 1) == 1:
                    self.emit_lines([f"    mov al, [var_{source_info['id']}]", "    xor ah, ah", f"    mov [var_{dest_info['id']}], ax"])
                else:
                    self.emit_lines([f"    mov ax, [var_{source_info['id']}]", f"    mov [var_{dest_info['id']}], ax"])
            elif src_type == 'string':
                self.emit_strcpy(
                    src_si=f"var_{source_info['id']}",
                    dst_di=f"var_{dest_info['id']}",
                    prefix="copy_loop_var"
                )
            elif src_type == 'float':
                self.emit_lines([
                    f"    mov ax, [var_{source_info['id']}]",
                    f"    mov dx, [var_{source_info['id']}+2]",
                    f"    mov [var_{dest_info['id']}], ax",
                    f"    mov [var_{dest_info['id']}+2], dx"
                ])
            else:
                self.emit_lines([f"    mov ax, [var_{source_info['id']}]", f"    mov [var_{dest_info['id']}], ax"])

        elif isinstance(value, StringConcat):
            self.parent.current_var_types[var_name] = 'string'
            var_info = self.data_gen.get_variable(var_name, var_type='string')
            self.expr_gen.generate_string_concat(value)
            self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_concat")

        elif isinstance(value, FString):
            self.parent.current_var_types[var_name] = 'string'
            var_info = self.data_gen.get_variable(var_name, var_type='string')
            self.expr_gen.generate_fstring(value)
            self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_fstr")

        elif isinstance(value, Expression):
            expr_type = self.expr_gen._get_expr_type(value)
            if value.operator == '+' and expr_type in ('array', 'tuple'):
                self.parent.collection_gen.generate_sequence_concat(value.left, value.right, dest_var_name=var_name, target_reg='none')
            elif value.operator == '*' and expr_type in ('array', 'tuple'):
                seq_op = value.left if self.expr_gen._get_expr_type(value.left) in ('array', 'tuple') else value.right
                cnt_op = value.right if seq_op is value.left else value.left
                self.parent.collection_gen.generate_sequence_repeat(seq_op, cnt_op, dest_var_name=var_name, target_reg='none')
            elif value.operator in ('|', '&', '-', '^') and expr_type in ('set', 'frozenset'):
                self.parent.collection_gen.generate_set_binary_op(value.left, value.operator, value.right, dest_var_name=var_name, target_reg='none')
            elif expr_type == 'string':
                self.parent.current_var_types[var_name] = 'string'
                var_info = self.data_gen.get_variable(var_name, var_type='string')
                if value.operator == '*':
                    self.parent.string_gen.generate_string_repeat(value, 'si')
                elif value.operator == '%':
                    self.parent.string_gen.generate_percent_format(value, 'si')
                else:
                    self.expr_gen.generate_string_concat(value)
                self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_concat")
            elif expr_type == 'complex':
                self.expr_gen.generate_complex_expression(value)
                self.parent.current_var_types[var_name] = 'complex'
                var_info = self.data_gen.get_variable(var_name, var_type='complex', size=8)
                self.emit_lines([
                    f"    mov [var_{var_info['id']}], ax",
                    f"    mov [var_{var_info['id']}+2], dx",
                    f"    mov [var_{var_info['id']}+4], bx",
                    f"    mov [var_{var_info['id']}+6], cx"
                ])
            elif expr_type == 'float':
                self.expr_gen.generate_expression(value)
                self.parent.current_var_types[var_name] = 'float'
                var_info = self.data_gen.get_variable(var_name, var_type='float', size=4)
                self.emit_lines([f"    mov [var_{var_info['id']}], ax", f"    mov [var_{var_info['id']}+2], dx"])
            else:
                self.parent.current_var_types[var_name] = 'number'
                var_info = self.data_gen.get_variable(var_name, var_type='number', size=2)
                self.expr_gen.generate_expression(value, 'ax')
                self.emit(f"    mov [var_{var_info['id']}], ax")

        elif isinstance(value, ModuleAttribute):
            self.parent.current_var_types[var_name] = 'number'
            var_info = self.data_gen.get_variable(var_name, var_type='number', size=2)
            val = get_module_constant(value.module, value.attribute, strict=True)
            self.emit(f"    mov word [var_{var_info['id']}], {val if val is not None else 0}")

        elif isinstance(value, ObjectInstantiation):
            self.parent.current_var_types[var_name] = f"object:{value.class_name}"
            var_info = self.data_gen.get_variable(var_name, var_type=f"object:{value.class_name}", size=2)
            self.expr_gen.generate_object_instantiation(value, 'ax')
            self.emit(f"    mov word [var_{var_info['id']}], ax")

        elif isinstance(value, AttributeAccess):
            attr_t = self.expr_gen._get_expr_type(value)
            if attr_t in ('string', 'str_ptr'):
                var_info = self.data_gen.get_variable(var_name, var_type='str_ptr', size=2)
                self.expr_gen.generate_attribute_access(value, 'si')
                if var_info.get('type') == 'string' or var_info.get('ever_string'):
                    self.parent.current_var_types[var_name] = 'string'
                    self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_attr_str")
                else:
                    self.parent.current_var_types[var_name] = 'str_ptr'
                    self.emit(f"    mov word [var_{var_info['id']}], si")
            elif attr_t == 'float':
                self.parent.current_var_types[var_name] = 'float'
                var_info = self.data_gen.get_variable(var_name, var_type='float', size=4)
                self.expr_gen.generate_attribute_access(value, 'dx:ax')
                self.emit_lines([f"    mov [var_{var_info['id']}], ax", f"    mov [var_{var_info['id']}+2], dx"])
            elif attr_t == 'bool':
                self.parent.current_var_types[var_name] = 'bool'
                var_info = self.data_gen.get_variable(var_name, var_type='bool', size=2)
                self.expr_gen.generate_attribute_access(value, 'ax')
                self.emit(f"    mov word [var_{var_info['id']}], ax")
            else:
                v_t = attr_t if str(attr_t).startswith('object:') else 'number'
                self.parent.current_var_types[var_name] = v_t
                var_info = self.data_gen.get_variable(var_name, var_type=v_t, size=2)
                self.expr_gen.generate_attribute_access(value, 'ax')
                self.emit(f"    mov word [var_{var_info['id']}], ax")

        elif isinstance(value, ArrayAccess):
            arr_info = self.data_gen.get_variable(value.array) if isinstance(value.array, str) else {}
            if arr_info.get('type') in ('string', 'str_ptr') or self.expr_gen._get_expr_type(value) == 'char':
                self.parent.current_var_types[var_name] = 'string'
                var_info = self.data_gen.get_variable(var_name, var_type='string')
                self.expr_gen.generate_array_access(value, 'ax')
                self.emit_lines([
                    f"    mov di, var_{var_info['id']}",
                    "    mov [di], al",
                    "    mov byte [di+1], 0"
                ])
            else:
                elem_type = self.expr_gen._get_expr_type(value)
                self.parent.current_var_types[var_name] = elem_type
                if elem_type in ('array', 'tuple') and arr_info.get('inner_template'):
                    tmpl = arr_info['inner_template']
                    inner_et = tmpl.get('element_type', 'number')
                    inner_es = tmpl.get('element_size', 2)
                    inner_len = tmpl.get('length', 0)
                    inner_cap = max(16, tmpl.get('capacity', inner_len))
                    if elem_type == 'array':
                        dest_info = self.data_gen.add_array(var_name, inner_len, element_type=inner_et, element_size=inner_es)
                    else:
                        dest_info = self.data_gen.add_tuple(var_name, inner_len, element_type=inner_et, element_size=inner_es)
                    if tmpl.get('element_types'):
                        dest_info['element_types'] = list(tmpl['element_types'])
                        self.parent.mixed_element_types[var_name] = list(tmpl['element_types'])
                    self.expr_gen.generate_array_access(value, 'si')
                    copy_bytes = 2 + inner_cap * inner_es
                    self.emit_lines([
                        "    cld",
                        f"    mov di, {dest_info['label']}",
                        f"    mov cx, {copy_bytes}",
                        "    rep movsb"
                    ])
                elif elem_type == 'dict' and arr_info.get('inner_template'):
                    tmpl = arr_info['inner_template']
                    k_type = tmpl.get('key_type', 'string')
                    k_size = tmpl.get('key_size', 64)
                    v_type = tmpl.get('value_type', 'string')
                    v_size = tmpl.get('value_size', 64)
                    inner_cap = tmpl.get('capacity', 16)
                    dest_info = self.data_gen.add_dict(
                        var_name, count=tmpl.get('count', 0), capacity=inner_cap,
                        key_type=k_type, key_size=k_size, value_type=v_type, value_size=v_size
                    )
                    if tmpl.get('val_types_map'):
                        dest_info['val_types_map'] = dict(tmpl['val_types_map'])
                    self.expr_gen.generate_array_access(value, 'si')
                    copy_bytes = 4 + inner_cap * (k_size + v_size)
                    self.emit_lines([
                        "    cld",
                        f"    mov di, {dest_info['label']}",
                        f"    mov cx, {copy_bytes}",
                        "    rep movsb"
                    ])
                elif elem_type == 'string':
                    var_info = self.data_gen.get_variable(var_name, var_type='string')
                    self.expr_gen.generate_array_access(value, 'si')
                    self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_arr_to_var")
                elif elem_type == 'float':
                    var_info = self.data_gen.get_variable(var_name, var_type='float', size=4)
                    self.expr_gen.generate_array_access(value, 'dx:ax')
                    self.emit_lines([
                        f"    mov [var_{var_info['id']}], ax",
                        f"    mov [var_{var_info['id']}+2], dx"
                    ])
                elif elem_type == 'bool':
                    var_info = self.data_gen.get_variable(var_name, var_type='bool', size=2)
                    self.expr_gen.generate_array_access(value, 'ax')
                    self.emit(f"    mov [var_{var_info['id']}], ax")
                else:
                    var_info = self.data_gen.get_variable(var_name, var_type='number', size=2)
                    self.expr_gen.generate_array_access(value, 'ax')
                    self.emit(f"    mov [var_{var_info['id']}], ax")

        elif isinstance(value, ArrayLiteral):
            self.parent.collection_gen.generate_array_literal_assignment(var_name, value)

        elif isinstance(value, TupleLiteral):
            self.parent.collection_gen.generate_tuple_literal_assignment(var_name, value)

        elif isinstance(value, SetLiteral):
            self.parent.collection_gen.generate_set_literal_assignment(var_name, value)

        elif isinstance(value, DictLiteral):
            self.parent.collection_gen.generate_dict_literal_assignment(var_name, value)

        elif isinstance(value, ListComp):
            self.parent.collection_gen.generate_list_comp(value, dest_var_name=var_name, target_reg='none')

        elif isinstance(value, DictComp):
            self.parent.collection_gen.generate_dict_comp(value, dest_var_name=var_name, target_reg='none')

        elif isinstance(value, SliceExpr):
            self.parent.collection_gen.generate_slice(value, dest_var_name=var_name, target_reg='none')

        elif isinstance(value, FunctionCall):
            if value.module is not None and not registry.is_registered(value.module, value.function) and value.function in self.parent.string_gen.ALL_STRING_METHODS:
                mc = MethodCallExpr(object=Variable(value.module), method_name=value.function, args=value.args)
                self.generate_assignment(AssignmentStatement(variable=stmt.variable, value=mc))
                return
            if value.module is None and value.function == 'range':
                self.parent.collection_gen.generate_range_creation(var_name, value.args, target_reg='none')
                return
            if value.module is None and value.function in ('list', 'tuple', 'set', 'frozenset'):
                target_kind = 'array' if value.function == 'list' else value.function
                self.parent.collection_gen.materialize_iterable_to_sequence(
                    value.args[0] if value.args else None, dest_var_name=var_name, target_type=target_kind
                )
                return
            if value.module is None and value.function == 'dict':
                self.parent.collection_gen.generate_dict_from_call(value.args, dest_var_name=var_name, target_reg='none')
                return
            if value.module is None and value.function == 'sorted':
                pos_args = [a for a in value.args if not isinstance(a, KeywordArgument)]
                kw_args = [a for a in value.args if isinstance(a, KeywordArgument)]
                dst_info = self.parent.collection_gen.materialize_iterable_to_sequence(
                    pos_args[0] if pos_args else None, dest_var_name=var_name, target_type='array'
                )
                self.parent.collection_gen._emit_list_sort(dst_info, kw_args)
                return
            if value.module is None and value.function == 'reversed':
                pos_args = [a for a in value.args if not isinstance(a, KeywordArgument)]
                dst_info = self.parent.collection_gen.materialize_iterable_to_sequence(
                    pos_args[0] if pos_args else None, dest_var_name=var_name, target_type='array'
                )
                self.parent.collection_gen._emit_list_reverse(dst_info)
                return

            is_user_func = value.module is None and (value.function in self.parent.user_functions or value.function in getattr(self.parent, 'user_function_types', {}))
            if is_user_func:
                ret_type = getattr(self.parent, 'user_function_types', {}).get(value.function, 'number')
                if ret_type == 'number' and hasattr(self.expr_gen, '_resolve_object_class'):
                    fluent_suffixes = (
                        '_padding', '_padding_vh', '_padding_trbl', '_margin', '_margin_vh', '_margin_trbl',
                        '_size', '_width', '_height', '_pos', '_bg', '_fg', '_border', '_align', '_cls', '_id',
                        '_grow', '_span', '_bounds', '_gap', '_justify', '_align_items'
                    )
                    if (value.function or '').endswith(fluent_suffixes):
                        cls = self.expr_gen._resolve_object_class(value)
                        if cls:
                            ret_type = f"object:{cls}"
                self.parent.current_var_types[var_name] = ret_type
                if ret_type == 'str_ptr':
                    var_info = self.data_gen.get_variable(var_name, var_type='str_ptr', size=2)
                    self.expr_gen.generate_function_call(value, 'si')
                    if var_info.get('type') == 'string' or var_info.get('ever_string'):
                        self.parent.current_var_types[var_name] = 'string'
                        self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_ufunc_ptr_res")
                    else:
                        self.emit(f"    mov [var_{var_info['id']}], si")
                elif ret_type == 'string':
                    var_info = self.data_gen.get_variable(var_name, var_type='string')
                    self.expr_gen.generate_function_call(value, 'si')
                    self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_ufunc_res")
                elif ret_type == 'complex':
                    self.expr_gen.generate_function_call(value, 'dx:ax:cx:bx')
                    var_info = self.data_gen.get_variable(var_name, var_type='complex', size=8)
                    self.emit_lines([
                        f"    mov [var_{var_info['id']}], ax",
                        f"    mov [var_{var_info['id']}+2], dx",
                        f"    mov [var_{var_info['id']}+4], bx",
                        f"    mov [var_{var_info['id']}+6], cx"
                    ])
                elif ret_type == 'float':
                    self.expr_gen.generate_function_call(value, 'dx:ax')
                    var_info = self.data_gen.get_variable(var_name, var_type='float', size=4)
                    self.emit_lines([f"    mov [var_{var_info['id']}], ax", f"    mov [var_{var_info['id']}+2], dx"])
                elif ret_type == 'bool':
                    self.expr_gen.generate_function_call(value, 'ax')
                    var_info = self.data_gen.get_variable(var_name, var_type='bool', size=2)
                    self.emit(f"    mov [var_{var_info['id']}], ax")
                else:
                    self.expr_gen.generate_function_call(value, 'ax')
                    var_info = self.data_gen.get_variable(var_name, var_type=ret_type if str(ret_type).startswith('object:') else 'number', size=2)
                    self.emit(f"    mov [var_{var_info['id']}], ax")
            else:
                if value.module is None and value.function == 'round' and len(value.args) >= 2:
                    ret_type = 'float'
                elif value.module is None and value.function in ('min', 'max', 'sum', 'any', 'all', 'abs'):
                    ret_type = self.expr_gen._get_expr_type(value)
                elif registry.is_registered(value.module, value.function):
                    ret_type = registry.get_return_type(value.module, value.function)
                else:
                    ret_type = 'number'
                self.parent.current_var_types[var_name] = ret_type

                if ret_type == 'str_ptr':
                    var_info = self.data_gen.get_variable(var_name, var_type='str_ptr', size=2)
                    self.expr_gen.generate_function_call(value, 'si')
                    if var_info.get('type') == 'string' or var_info.get('ever_string'):
                        self.parent.current_var_types[var_name] = 'string'
                        self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_func_ptr_res")
                    else:
                        self.emit(f"    mov [var_{var_info['id']}], si")
                elif ret_type == 'string':
                    var_info = self.data_gen.get_variable(var_name, var_type='string')
                    self.expr_gen.generate_function_call(value, 'si')
                    self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_func_res")
                elif ret_type == 'complex':
                    self.expr_gen.generate_function_call(value, 'dx:ax:cx:bx')
                    var_info = self.data_gen.get_variable(var_name, var_type='complex', size=8)
                    self.emit_lines([
                        f"    mov [var_{var_info['id']}], ax",
                        f"    mov [var_{var_info['id']}+2], dx",
                        f"    mov [var_{var_info['id']}+4], bx",
                        f"    mov [var_{var_info['id']}+6], cx"
                    ])
                elif ret_type == 'float':
                    self.expr_gen.generate_function_call(value, 'dx:ax')
                    var_info = self.data_gen.get_variable(var_name, var_type='float', size=4)
                    self.emit_lines([f"    mov [var_{var_info['id']}], ax", f"    mov [var_{var_info['id']}+2], dx"])
                elif ret_type == 'bool':
                    self.expr_gen.generate_function_call(value, 'ax')
                    var_info = self.data_gen.get_variable(var_name, var_type='bool', size=2)
                    self.emit(f"    mov [var_{var_info['id']}], ax")
                elif ret_type in ('number', 'int'):
                    res_reg = self.expr_gen.generate_function_call(value, 'ax')
                    if res_reg == 'dx:ax':
                        var_info = self.data_gen.get_variable(var_name, var_type='number', size=4)
                        var_info['is_int32'] = True
                        self.emit_lines([f"    mov [var_{var_info['id']}], ax", f"    mov [var_{var_info['id']}+2], dx"])
                    else:
                        var_info = self.data_gen.get_variable(var_name, var_type='number', size=2)
                        var_info['is_int32'] = False
                        self.emit(f"    mov [var_{var_info['id']}], ax")
                elif ret_type == 'array':
                    self.expr_gen.generate_function_call(value, 'si')
                    self.parent.collection_gen.emit_copy_string_array_result(var_name, src_ptr_expr='si')

        elif isinstance(value, MethodCallExpr):
            if self.parent.collection_gen.is_collection_method_call(value):
                if value.method_name in ('copy', 'keys', 'values', 'items', 'union', 'intersection', 'difference', 'symmetric_difference'):
                    self.parent.collection_gen.generate_collection_method_call(value, dest_var_name=var_name)
                    return
                ret_type = self.expr_gen._get_expr_type(value)
                self.parent.current_var_types[var_name] = ret_type
                if ret_type in ('string', 'str_ptr'):
                    var_info = self.data_gen.get_variable(
                        var_name,
                        var_type='string' if ret_type == 'string' else 'str_ptr',
                        size=1 if ret_type == 'string' else 2,
                    )
                    self.parent.collection_gen.generate_collection_method_call(value, target_reg='si')
                    if ret_type == 'string' or var_info.get('type') == 'string' or var_info.get('ever_string'):
                        self.parent.current_var_types[var_name] = 'string'
                        self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_coll_m")
                    else:
                        self.emit(f"    mov [var_{var_info['id']}], si")
                elif ret_type == 'float':
                    var_info = self.data_gen.get_variable(var_name, var_type='float', size=4)
                    self.parent.collection_gen.generate_collection_method_call(value, target_reg='dx:ax')
                    self.emit_lines([f"    mov [var_{var_info['id']}], ax", f"    mov [var_{var_info['id']}+2], dx"])
                elif ret_type == 'bool':
                    var_info = self.data_gen.get_variable(var_name, var_type='bool', size=2)
                    self.parent.collection_gen.generate_collection_method_call(value, target_reg='ax')
                    self.emit(f"    mov [var_{var_info['id']}], ax")
                else:
                    var_info = self.data_gen.get_variable(var_name, var_type='number', size=2)
                    self.parent.collection_gen.generate_collection_method_call(value, target_reg='ax')
                    self.emit(f"    mov [var_{var_info['id']}], ax")
                return
            if self.parent.string_gen.is_string_method_call(value):
                ret_t = self.parent.string_gen.get_method_return_type(value)
                if ret_t == 'array':
                    self.parent.string_gen.generate_split_to_var(var_name, value)
                elif ret_t == 'tuple':
                    self.parent.string_gen.generate_partition_to_var(var_name, value, target_reg='none')
                elif ret_t == 'string':
                    self.parent.current_var_types[var_name] = 'string'
                    var_info = self.data_gen.get_variable(var_name, var_type='string')
                    self.parent.string_gen.generate_string_method_call(value, 'si')
                    self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_case")
                elif ret_t == 'bool':
                    self.parent.current_var_types[var_name] = 'bool'
                    var_info = self.data_gen.get_variable(var_name, var_type='bool', size=2)
                    self.parent.string_gen.generate_string_method_call(value, 'ax')
                    self.emit(f"    mov word [var_{var_info['id']}], ax")
                else:
                    self.parent.current_var_types[var_name] = 'number'
                    var_info = self.data_gen.get_variable(var_name, var_type='number', size=2)
                    self.parent.string_gen.generate_string_method_call(value, 'ax')
                    self.emit(f"    mov word [var_{var_info['id']}], ax")
                return

            t_reg = 'si' if value.method_name in ('split', 'upper', 'lower', 'trim', 'strip') else 'ax'
            self.expr_gen.generate_method_call(value, t_reg)
            if value.method_name == 'split':
                self.parent.collection_gen.emit_copy_string_array_result(var_name, src_ptr_expr='split_result')
            elif value.method_name in ('upper', 'lower', 'trim', 'strip'):
                self.parent.current_var_types[var_name] = 'string'
                var_info = self.data_gen.get_variable(var_name, var_type='string')
                self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix="copy_case")
            else:
                cls = self.expr_gen._resolve_object_class(value.object) if hasattr(self.expr_gen, '_resolve_object_class') else None
                fluent_methods = (
                    'padding', 'padding_vh', 'padding_trbl', 'margin', 'margin_vh', 'margin_trbl',
                    'size', 'width', 'height', 'pos', 'bg', 'fg', 'border', 'align', 'cls', 'id',
                    'grow', 'span', 'bounds', 'gap', 'justify', 'align_items'
                )
                v_type = f"object:{cls}" if (cls and value.method_name in fluent_methods) else 'number'
                self.parent.current_var_types[var_name] = v_type
                var_info = self.data_gen.get_variable(var_name, var_type=v_type, size=2)
                self.emit(f"    mov word [var_{var_info['id']}], ax")

    def generate_if(self, stmt: IfStatement):
        self.parent.if_counter += 1
        current_if = self.parent.if_counter
        self.parent._enter_scope('if')
        self.cond_gen.generate_condition_check(stmt.condition, f"else_{current_if}")
        for body_stmt in stmt.body:
            self.parent._generate_statement(body_stmt, parent_id=f"if_{current_if}")
        if stmt.else_body:
            self.emit_lines([f"    jmp endif_{current_if}", f"else_{current_if}:"])
            for body_stmt in stmt.else_body:
                self.parent._generate_statement(body_stmt, parent_id=f"if_{current_if}_else")
            self.emit(f"endif_{current_if}:\n")
        else:
            self.emit_lines([f"else_{current_if}:", f"endif_{current_if}:", ""])
        self.parent._exit_scope()

    def generate_if_elif(self, stmt: IfElifStatement):
        if (MatchStatement is not None and isinstance(stmt, MatchStatement)) or getattr(stmt, 'is_match', False):
            return self.generate_match(stmt)
        self.parent.if_counter += 1
        current_if = self.parent.if_counter
        self.parent._enter_scope('if_elif')
        for i, (condition, body) in enumerate(zip(stmt.conditions, stmt.bodies)):
            false_label = (
                f"endif_{current_if}"
                if (i == len(stmt.conditions) - 1 and not stmt.else_body)
                else f"elif_{current_if}_{i+1}"
            )
            self.cond_gen.generate_condition_check(condition, false_label)
            for body_stmt in body:
                self.parent._generate_statement(body_stmt, parent_id=f"if_{current_if}_branch_{i}")
            self.emit(f"    jmp endif_{current_if}")
            if i < len(stmt.conditions) - 1 or stmt.else_body:
                self.emit(f"elif_{current_if}_{i+1}:")
        if stmt.else_body:
            for body_stmt in stmt.else_body:
                self.parent._generate_statement(body_stmt, parent_id=f"if_{current_if}_else")
        self.emit(f"endif_{current_if}:\n")
        self.parent._exit_scope()

    def generate_match(self, stmt):
        self.parent.if_counter += 1
        current_match = self.parent.if_counter
        self.parent._enter_scope('match')
        self.emit(f"    ; --- MATCH #{current_match} ---")
        for i, (condition, body) in enumerate(zip(stmt.conditions, stmt.bodies)):
            false_label = (
                f"match_end_{current_match}"
                if (i == len(stmt.conditions) - 1 and not stmt.else_body)
                else f"match_case_{current_match}_{i+1}"
            )
            self.cond_gen.generate_condition_check(condition, false_label)
            for body_stmt in body:
                self.parent._generate_statement(body_stmt, parent_id=f"match_{current_match}_case_{i}")
            self.emit(f"    jmp match_end_{current_match}")
            if i < len(stmt.conditions) - 1 or stmt.else_body:
                self.emit(f"match_case_{current_match}_{i+1}:")
        if stmt.else_body:
            for body_stmt in stmt.else_body:
                self.parent._generate_statement(body_stmt, parent_id=f"match_{current_match}_default")
        self.emit(f"match_end_{current_match}:\n")
        self.parent._exit_scope()

    def _promote_loop_float_vars(self, stmts):
        if not stmts:
            return
        assigns = []

        def _collect(nodes):
            for s in nodes or []:
                if isinstance(s, list):
                    _collect(s)
                elif isinstance(s, AssignmentStatement) and isinstance(s.variable, Variable):
                    assigns.append((s.variable.name, s.value))
                elif isinstance(s, (IfStatement, WhileStatement, ForStatement)):
                    _collect(getattr(s, 'body', None))
                    _collect(getattr(s, 'else_body', None))
                elif isinstance(s, IfElifStatement):
                    for b in s.bodies:
                        _collect(b)
                    _collect(s.else_body)
                elif isinstance(s, TryStatement):
                    _collect(s.body)
                    for c in s.except_clauses:
                        _collect(c.body)
                    _collect(s.else_body)
                    _collect(s.finally_body)

        _collect(stmts)
        if not assigns:
            return

        orig_types = {}
        for var_name, _ in assigns:
            if var_name not in orig_types:
                orig_types[var_name] = self.parent.current_var_types.get(var_name)

        promoted = []
        for _ in range(3):
            changed = False
            for var_name, val in assigns:
                cur_t = self.parent.current_var_types.get(var_name)
                val_t = self.expr_gen._get_expr_type(val)
                if cur_t in ('number', 'int') and val_t == 'float':
                    self.parent.current_var_types[var_name] = 'float'
                    if var_name not in promoted:
                        promoted.append(var_name)
                    changed = True
                elif cur_t in ('number', 'int', 'float') and val_t == 'complex':
                    self.parent.current_var_types[var_name] = 'complex'
                    if var_name not in promoted:
                        promoted.append(var_name)
                    changed = True
            if not changed:
                break

        for var_name in promoted:
            orig_t = orig_types.get(var_name)
            new_t = self.parent.current_var_types.get(var_name)
            if new_t == 'float' and orig_t in ('number', 'int'):
                var_info = self.data_gen.get_variable(var_name, var_type='float', size=4)
                self.emit_lines([
                    f"    mov ax, [var_{var_info['id']}]",
                    f"    mov [var_{var_info['id']}+2], ax",
                    f"    mov word [var_{var_info['id']}], 0"
                ])
            elif new_t == 'complex' and orig_t in ('number', 'int'):
                var_info = self.data_gen.get_variable(var_name, var_type='complex', size=8)
                self.emit_lines([
                    f"    mov ax, [var_{var_info['id']}]",
                    f"    mov [var_{var_info['id']}+2], ax",
                    f"    mov word [var_{var_info['id']}], 0",
                    f"    mov word [var_{var_info['id']}+4], 0",
                    f"    mov word [var_{var_info['id']}+6], 0"
                ])
            elif new_t == 'complex' and orig_t == 'float':
                var_info = self.data_gen.get_variable(var_name, var_type='complex', size=8)
                self.emit_lines([
                    f"    mov word [var_{var_info['id']}+4], 0",
                    f"    mov word [var_{var_info['id']}+6], 0"
                ])

    def generate_while(self, stmt: WhileStatement):
        self.parent.while_counter += 1
        current_while = self.parent.while_counter
        self.parent._enter_scope('while')
        start_label = f"while_start_{current_while}"
        else_label = f"while_else_{current_while}"
        end_label = f"while_end_{current_while}"
        has_else = bool(getattr(stmt, 'else_body', None))
        cond_false_target = else_label if has_else else end_label
        self._promote_loop_float_vars(stmt.body)
        self.parent.loop_stack.append((start_label, end_label))
        try:
            self.emit(f"{start_label}:")
            if not self.parent.is_kernel:
                self.emit("    call check_ctrl_c")
                self.used_functions.add('check_ctrl_c')
            self.cond_gen.generate_condition_check(stmt.condition, cond_false_target)
            for body_stmt in stmt.body:
                self.parent._generate_statement(body_stmt, parent_id=f"while_{current_while}")
            self.emit(f"    jmp {start_label}")
        finally:
            self.parent.loop_stack.pop()
            if has_else:
                self.emit(f"{else_label}:")
                for else_stmt in stmt.else_body:
                    self.parent._generate_statement(else_stmt, parent_id=f"while_{current_while}_else")
            self.emit_lines([f"{end_label}:", ""])
            self.parent._exit_scope()

    def _generate_ternary_assignment(self, var_name: str, expr: TernaryExpr):
        lbl_id = self.parent.get_new_label_id()
        false_lbl = f"tern_false_{lbl_id}"
        end_lbl = f"tern_end_{lbl_id}"
        self.cond_gen.generate_condition_check(expr.condition, false_lbl)
        self.generate_assignment(AssignmentStatement(Variable(var_name), expr.true_expr))
        self.emit_lines([
            f"    jmp {end_lbl}",
            f"{false_lbl}:"
        ])
        self.generate_assignment(AssignmentStatement(Variable(var_name), expr.false_expr))
        self.emit(f"{end_lbl}:")

    def generate_unpack_assignment(self, stmt: UnpackAssignment):
        targets = getattr(stmt, 'targets', [])
        value = stmt.value
        if isinstance(value, Variable) and value.name in self.parent.variables:
            src_name = value.name
            src_info = self.data_gen.get_variable(src_name)
        else:
            src_info = self.expr_gen._materialize_temp_collection(value)
            if src_info is None:
                return
            src_name = None
            for k, v in self.parent.variables.items():
                if v is src_info:
                    src_name = k
                    break
            if src_name is None:
                src_name = f"__unpack_src_{self.parent.get_new_label_id()}"
                self.parent.variables[src_name] = src_info

        src_lbl = src_info['label']
        star_idx = getattr(stmt, 'star_index', None)
        norm_targets = []
        for idx, t in enumerate(targets):
            if isinstance(t, StarredArg):
                star_idx = idx
                inner = t.value
                t_name = inner.name if isinstance(inner, Variable) else str(inner)
                norm_targets.append(t_name)
            elif isinstance(t, Variable):
                if getattr(t, 'is_starred', False):
                    star_idx = idx
                norm_targets.append(t.name)
            else:
                norm_targets.append(str(t))

        uid = self.parent.get_new_label_id()
        n_total = len(norm_targets)
        if star_idx is None:
            ok_lbl = f"unpack_ok_{uid}"
            self.emit_lines([
                f"    cmp word [{src_lbl}], {n_total}",
                f"    je {ok_lbl}"
            ])
            self.parent._emit_runtime_raise(10, "ValueError: not enough values to unpack")
            self.emit(f"{ok_lbl}:")
            for i, t_name in enumerate(norm_targets):
                self.generate_assignment(AssignmentStatement(Variable(t_name), ArrayAccess(src_name, i)))
        else:
            n_before = star_idx
            n_after = n_total - star_idx - 1
            min_len = n_before + n_after
            ok_lbl = f"unpack_ok_{uid}"
            self.emit_lines([
                f"    cmp word [{src_lbl}], {min_len}",
                f"    jge {ok_lbl}"
            ])
            self.parent._emit_runtime_raise(10, "ValueError: not enough values to unpack")
            self.emit(f"{ok_lbl}:")
            for i in range(n_before):
                self.generate_assignment(AssignmentStatement(Variable(norm_targets[i]), ArrayAccess(src_name, i)))
            star_name = norm_targets[star_idx]
            if n_after == 0:
                stop_expr = None
            else:
                stop_expr = Expression(FunctionCall(None, 'len', [Variable(src_name)]), '-', n_after)
            slice_node = SliceExpr(Variable(src_name), n_before, stop_expr, 1)
            self.parent.collection_gen.generate_slice(slice_node, dest_var_name=star_name, target_reg='none')
            for j in range(n_after):
                t_name = norm_targets[star_idx + 1 + j]
                neg_idx = -(n_after - j)
                self.generate_assignment(AssignmentStatement(Variable(t_name), ArrayAccess(src_name, neg_idx)))

    def generate_del(self, stmt: DelStatement):
        targets = getattr(stmt, 'targets', None)
        if not targets:
            t_single = getattr(stmt, 'target', None)
            targets = [t_single] if t_single is not None else []
        for t in targets:
            if isinstance(t, (ArrayAccess, SliceExpr)):
                self.parent.collection_gen.generate_del_item(t)
            elif isinstance(t, Variable):
                self.parent.deleted_vars.add(t.name)
            elif isinstance(t, str):
                self.parent.deleted_vars.add(t)

    def _emit_for_loop_with_callback(self, target, iterable, body_callback):
        """Helper used by comprehensions to iterate over any iterable and invoke body_callback()."""
        for_stmt = ForStatement(variable=target, start=0, end=0, body=[], step=1, iterable=iterable)
        self.generate_for(for_stmt, body_callback=body_callback)

    def generate_for(self, stmt: ForStatement, body_callback=None):
        self.parent.for_counter += 1
        current_for = self.parent.for_counter
        self.parent._enter_scope('for')
        has_else = bool(getattr(stmt, 'else_body', None))
        start_label = f"for_start_{current_for}"
        step_label = f"for_step_{current_for}"
        else_label = f"for_else_{current_for}"
        end_label = f"for_end_{current_for}"
        normal_exit_label = else_label if has_else else end_label

        def _emit_body():
            if body_callback is not None:
                body_callback()
            else:
                for body_stmt in stmt.body:
                    self.parent._generate_statement(body_stmt)

        self._promote_loop_float_vars(stmt.body)

        # Итерация по строке или коллекции: `for c in message:` / `for x in arr:`
        if getattr(stmt, 'iterable', None) is not None:
            iter_node = stmt.iterable
            if isinstance(iter_node, FunctionCall) and iter_node.module is None and iter_node.function == 'range':
                rng_tmp = f"__for_rng_{current_for}"
                self.parent.collection_gen.generate_range_creation(rng_tmp, iter_node.args, target_reg='none')
                iter_node = Variable(rng_tmp)

            if isinstance(iter_node, Variable):
                cand_info = self.data_gen.get_variable(iter_node.name)
                if cand_info.get('type') == 'range':
                    r_lbl = cand_info['label']
                    self.parent.current_var_types[stmt.variable.name] = 'number'
                    var_info = self.data_gen.get_variable(stmt.variable.name, var_type='number', size=2)
                    self.emit_lines([
                        f"    mov ax, [{r_lbl}]",
                        f"    mov [var_{var_info['id']}], ax"
                    ])
                    self.parent.loop_stack.append((step_label, end_label))
                    try:
                        self.emit_lines([
                            f"{start_label}:",
                            f"    mov ax, [var_{var_info['id']}]",
                            f"    cmp word [{r_lbl}+4], 0",
                            f"    jl .for_rng_neg_{current_for}",
                            f"    cmp ax, [{r_lbl}+2]",
                            f"    jge {normal_exit_label}",
                            f"    jmp .for_rng_body_{current_for}",
                            f".for_rng_neg_{current_for}:",
                            f"    cmp ax, [{r_lbl}+2]",
                            f"    jle {normal_exit_label}",
                            f".for_rng_body_{current_for}:"
                        ])
                        _emit_body()
                        self.emit_lines([
                            f"{step_label}:",
                            f"    mov ax, [var_{var_info['id']}]",
                            f"    add ax, [{r_lbl}+4]",
                            f"    mov [var_{var_info['id']}], ax",
                            f"    jmp {start_label}"
                        ])
                    finally:
                        self.parent.loop_stack.pop()
                        if has_else:
                            self.emit(f"{else_label}:")
                            for else_stmt in stmt.else_body:
                                self.parent._generate_statement(else_stmt)
                        self.emit_lines([f"{end_label}:", ""])
                        self.parent._exit_scope()
                    return

                if cand_info.get('type') == 'dict':
                    d_lbl = cand_info['label']
                    k_type = cand_info.get('key_type', 'string')
                    k_size = cand_info.get('key_size', 64)
                    if k_size == 64:
                        self.parent.current_var_types[stmt.variable.name] = 'string'
                        var_info = self.data_gen.get_variable(stmt.variable.name, var_type='string')
                    else:
                        self.parent.current_var_types[stmt.variable.name] = 'number'
                        var_info = self.data_gen.get_variable(stmt.variable.name, var_type='number', size=2)
                    idx_info = self.data_gen.get_variable(f"__for_idx_{current_for}", var_type='number', size=2)
                    self.emit(f"    mov word [var_{idx_info['id']}], 0")
                    self.parent.loop_stack.append((step_label, end_label))
                    try:
                        self.emit_lines([
                            f"{start_label}:",
                            f"    mov bx, [var_{idx_info['id']}]",
                            f"    cmp bx, [{d_lbl}]",
                            f"    jge {normal_exit_label}"
                        ])
                        if k_size == 64:
                            self.emit_lines([
                                "    shl bx, 6",
                                f"    mov si, {d_lbl}",
                                "    add si, 4",
                                "    add si, bx"
                            ])
                            self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix=f"for_dict_k_{current_for}")
                        else:
                            self.emit_lines([
                                "    shl bx, 1",
                                f"    mov si, {d_lbl}",
                                "    add si, 4",
                                "    add si, bx",
                                "    mov ax, [si]",
                                f"    mov [var_{var_info['id']}], ax"
                            ])
                        _emit_body()
                        self.emit_lines([
                            f"{step_label}:",
                            f"    inc word [var_{idx_info['id']}]",
                            f"    jmp {start_label}"
                        ])
                    finally:
                        self.parent.loop_stack.pop()
                        if has_else:
                            self.emit(f"{else_label}:")
                            for else_stmt in stmt.else_body:
                                self.parent._generate_statement(else_stmt)
                        self.emit_lines([f"{end_label}:", ""])
                        self.parent._exit_scope()
                    return

            seq_info = None
            if isinstance(iter_node, (ArrayLiteral, TupleLiteral, SetLiteral, SliceExpr, ListComp, MethodCallExpr, FunctionCall, Expression)):
                if self.expr_gen._get_expr_type(iter_node) in ('array', 'tuple', 'set', 'frozenset', 'dict', 'range'):
                    seq_info = self.expr_gen._materialize_temp_collection(iter_node)
            elif isinstance(iter_node, Variable):
                cand_info = self.data_gen.get_variable(iter_node.name)
                if cand_info.get('type') in ('array', 'tuple', 'set', 'frozenset'):
                    seq_info = cand_info

            if seq_info is not None:
                elem_type = seq_info.get('element_type', 'number')
                elem_size = seq_info.get('element_size', 2)
                seq_label = seq_info['label']

                if elem_type in ('array', 'tuple') and seq_info.get('inner_template'):
                    tmpl = seq_info['inner_template']
                    inner_et = tmpl.get('element_type', 'number')
                    inner_es = tmpl.get('element_size', 2)
                    inner_len = tmpl.get('length', 0)
                    inner_cap = max(16, tmpl.get('capacity', inner_len))
                    is_multi_target = isinstance(stmt.variable, (list, tuple, TupleLiteral, ArrayLiteral))
                    target_var_name = stmt.variable.name if isinstance(stmt.variable, Variable) else f"__for_inner_{current_for}"
                    self.parent.current_var_types[target_var_name] = elem_type
                    if elem_type == 'array':
                        dest_info = self.data_gen.add_array(target_var_name, inner_len, element_type=inner_et, element_size=inner_es)
                    else:
                        dest_info = self.data_gen.add_tuple(target_var_name, inner_len, element_type=inner_et, element_size=inner_es)
                    if tmpl.get('element_types'):
                        dest_info['element_types'] = list(tmpl['element_types'])
                        self.parent.mixed_element_types[target_var_name] = list(tmpl['element_types'])
                    idx_info = self.data_gen.get_variable(f"__for_idx_{current_for}", var_type='number', size=2)
                    self.emit(f"    mov word [var_{idx_info['id']}], 0")
                    copy_bytes = 2 + inner_cap * inner_es
                    self.parent.loop_stack.append((step_label, end_label))
                    try:
                        self.emit_lines([
                            f"{start_label}:",
                            f"    mov bx, [var_{idx_info['id']}]",
                            f"    cmp bx, [{seq_label}]",
                            f"    jge {normal_exit_label}",
                            "    shl bx, 1",
                            f"    mov si, {seq_label}",
                            "    add si, 2",
                            "    add si, bx",
                            "    mov si, [si]",
                            "    cld",
                            f"    mov di, {dest_info['label']}",
                            f"    mov cx, {copy_bytes}",
                            "    rep movsb"
                        ])
                        if is_multi_target:
                            t_elems = list(stmt.variable.elements) if hasattr(stmt.variable, 'elements') else list(stmt.variable)
                            self.generate_unpack_assignment(UnpackAssignment(t_elems, Variable(target_var_name)))
                        _emit_body()
                        self.emit_lines([
                            f"{step_label}:",
                            f"    inc word [var_{idx_info['id']}]",
                            f"    jmp {start_label}"
                        ])
                    finally:
                        self.parent.loop_stack.pop()
                        if has_else:
                            self.emit(f"{else_label}:")
                            for else_stmt in stmt.else_body:
                                self.parent._generate_statement(else_stmt)
                        self.emit_lines([f"{end_label}:", ""])
                        self.parent._exit_scope()
                    return

                if elem_type == 'string':
                    self.parent.current_var_types[stmt.variable.name] = 'string'
                    var_info = self.data_gen.get_variable(stmt.variable.name, var_type='string')
                elif elem_type == 'float':
                    self.parent.current_var_types[stmt.variable.name] = 'float'
                    var_info = self.data_gen.get_variable(stmt.variable.name, var_type='float', size=4)
                elif elem_type == 'bool':
                    self.parent.current_var_types[stmt.variable.name] = 'bool'
                    var_info = self.data_gen.get_variable(stmt.variable.name, var_type='bool', size=2)
                else:
                    v_type = 'number'
                    sem = getattr(self.parent, 'semantic_analyzer', None)
                    if sem:
                        fn_name = getattr(self.parent, 'current_function', None)
                        sc = sem.function_scopes.get(fn_name) if fn_name else getattr(sem, 'global_scope', None)
                        if sc:
                            sym = sc.lookup(stmt.variable.name)
                            if sym and str(sym.type_name).startswith('object:'):
                                v_type = sym.type_name
                    self.parent.current_var_types[stmt.variable.name] = v_type
                    var_info = self.data_gen.get_variable(stmt.variable.name, var_type=v_type, size=2)

                idx_info = self.data_gen.get_variable(f"__for_idx_{current_for}", var_type='number', size=2)
                self.emit(f"    mov word [var_{idx_info['id']}], 0")

                self.parent.loop_stack.append((step_label, end_label))
                try:
                    self.emit_lines([
                        f"{start_label}:",
                        f"    mov bx, [var_{idx_info['id']}]",
                        f"    cmp bx, [{seq_label}]",
                        f"    jge {normal_exit_label}"
                    ])
                    if elem_size == 64:
                        self.emit_lines([
                            "    shl bx, 6",
                            f"    mov si, {seq_label}",
                            "    add si, 2",
                            "    add si, bx"
                        ])
                        if elem_type == 'string':
                            self.emit_strcpy(dst_di=f"var_{var_info['id']}", prefix=f"for_seq_str_{current_for}")
                        elif elem_type == 'float':
                            self.emit_lines([
                                "    mov ax, [si+60]",
                                "    mov dx, [si+62]",
                                f"    mov [var_{var_info['id']}], ax",
                                f"    mov [var_{var_info['id']}+2], dx"
                            ])
                        else:
                            self.emit_lines([
                                "    mov ax, [si+60]",
                                f"    mov [var_{var_info['id']}], ax"
                            ])
                    elif elem_size == 4:
                        self.emit_lines([
                            "    shl bx, 2",
                            f"    mov si, {seq_label}",
                            "    add si, 2",
                            "    add si, bx",
                            "    mov ax, [si]",
                            "    mov dx, [si+2]",
                            f"    mov [var_{var_info['id']}], ax",
                            f"    mov [var_{var_info['id']}+2], dx"
                        ])
                    else:
                        self.emit_lines([
                            "    shl bx, 1",
                            f"    mov si, {seq_label}",
                            "    add si, 2",
                            "    add si, bx",
                            "    mov ax, [si]",
                            f"    mov [var_{var_info['id']}], ax"
                        ])

                    _emit_body()
                    self.emit_lines([
                        f"{step_label}:",
                        f"    inc word [var_{idx_info['id']}]",
                        f"    jmp {start_label}"
                    ])
                finally:
                    self.parent.loop_stack.pop()
                    if has_else:
                        self.emit(f"{else_label}:")
                        for else_stmt in stmt.else_body:
                            self.parent._generate_statement(else_stmt)
                    self.emit_lines([f"{end_label}:", ""])
                    self.parent._exit_scope()
                return

            self.parent.current_var_types[stmt.variable.name] = 'string'
            var_info = self.data_gen.get_variable(stmt.variable.name, var_type='string')
            idx_info = self.data_gen.get_variable(f"__for_idx_{current_for}", var_type='number', size=2)
            self.emit(f"    mov word [var_{idx_info['id']}], 0")

            iter_str_target = stmt.iterable
            if not isinstance(stmt.iterable, (str, Variable)):
                tmp_str_name = f"__for_str_{current_for}"
                self.parent.current_var_types[tmp_str_name] = 'str_ptr'
                tmp_str_info = self.data_gen.get_variable(tmp_str_name, var_type='str_ptr', size=2)
                self.expr_gen._load_string_arg(stmt.iterable, 'si')
                self.emit(f"    mov [var_{tmp_str_info['id']}], si")
                iter_str_target = Variable(tmp_str_name)

            self.parent.loop_stack.append((step_label, end_label))
            try:
                self.emit(f"{start_label}:")
                self.expr_gen._load_string_arg(iter_str_target, 'si')
                self.emit_lines([
                    f"    add si, [var_{idx_info['id']}]",
                    "    mov al, [si]",
                    "    cmp al, 0",
                    f"    je {normal_exit_label}",
                    f"    mov [var_{var_info['id']}], al",
                    f"    mov byte [var_{var_info['id']}+1], 0"
                ])
                _emit_body()
                self.emit_lines([
                    f"{step_label}:",
                    f"    inc word [var_{idx_info['id']}]",
                    f"    jmp {start_label}"
                ])
            finally:
                self.parent.loop_stack.pop()
                if has_else:
                    self.emit(f"{else_label}:")
                    for else_stmt in stmt.else_body:
                        self.parent._generate_statement(else_stmt)
                self.emit_lines([f"{end_label}:", ""])
                self.parent._exit_scope()
            return

        self.parent.current_var_types[stmt.variable.name] = 'number'
        var_info = self.data_gen.get_variable(stmt.variable.name, var_type='number', size=2)

        self.expr_gen._generate_value_to_reg(stmt.start, 'ax')
        self.emit(f"    mov [var_{var_info['id']}], ax")

        if isinstance(stmt.end, int):
            end_operand = str(stmt.end)
        else:
            end_info = self.data_gen.get_variable(f"__for_end_{current_for}", var_type='number', size=2)
            self.expr_gen._generate_value_to_reg(stmt.end, 'ax')
            self.emit(f"    mov [var_{end_info['id']}], ax")
            end_operand = f"[var_{end_info['id']}]"

        step_val = getattr(stmt, 'step', 1)
        if step_val is None:
            step_val = 1

        step_info = None
        if not isinstance(step_val, int):
            step_info = self.data_gen.get_variable(f"__for_step_{current_for}", var_type='number', size=2)
            self.expr_gen._generate_value_to_reg(step_val, 'ax')
            self.emit(f"    mov [var_{step_info['id']}], ax")

        self.parent.loop_stack.append((step_label, end_label))
        try:
            self.emit(f"{start_label}:")
            if not self.parent.is_kernel:
                self.parent.used_functions.add('check_ctrl_c')
                self.emit("    call check_ctrl_c")
            self.emit(f"    mov ax, [var_{var_info['id']}]")
            if isinstance(step_val, int):
                jmp_cond = "jge" if step_val >= 0 else "jle"
                self.emit_lines([
                    f"    cmp ax, {end_operand}",
                    f"    {jmp_cond} {normal_exit_label}"
                ])
            else:
                self.emit_lines([
                    f"    cmp word [var_{step_info['id']}], 0",
                    f"    jl .for_neg_{current_for}",
                    f"    cmp ax, {end_operand}",
                    f"    jge {normal_exit_label}",
                    f"    jmp .for_body_{current_for}",
                    f".for_neg_{current_for}:",
                    f"    cmp ax, {end_operand}",
                    f"    jle {normal_exit_label}",
                    f".for_body_{current_for}:"
                ])

            _emit_body()

            self.emit(f"{step_label}:")
            self.emit(f"    mov ax, [var_{var_info['id']}]")
            if isinstance(step_val, int):
                if step_val == 1:
                    self.emit("    inc ax")
                elif step_val == -1:
                    self.emit("    dec ax")
                elif step_val >= 0:
                    self.emit(f"    add ax, {step_val}")
                else:
                    self.emit(f"    sub ax, {-step_val}")
            else:
                self.emit(f"    add ax, [var_{step_info['id']}]")

            self.emit_lines([
                f"    mov [var_{var_info['id']}], ax",
                f"    jmp {start_label}"
            ])
        finally:
            self.parent.loop_stack.pop()
            if has_else:
                self.emit(f"{else_label}:")
                for else_stmt in stmt.else_body:
                    self.parent._generate_statement(else_stmt)
            self.emit_lines([f"{end_label}:", ""])
            self.parent._exit_scope()

    def _unwind_try_for_loop(self):
        curr_loop_depth = len(self.parent.loop_stack)
        for entry in reversed(getattr(self.parent, 'try_stack', [])):
            if entry.get('func') == self.parent.current_function and entry.get('loop_depth') == curr_loop_depth:
                if entry.get('active_frame'):
                    self.emit("    dec word [exc_depth]")
                if entry.get('finally_body') and entry.get('phase') != 'finally':
                    for f_stmt in entry['finally_body']:
                        self.parent._generate_statement(f_stmt)

    def generate_break(self, stmt: BreakStatement):
        if not self.parent.loop_stack:
            raise SyntaxError(f"Строка {stmt.line_num}: 'break' вне цикла")
        self._unwind_try_for_loop()
        _, break_label = self.parent.loop_stack[-1]
        self.emit(f"    jmp {break_label}")

    def generate_continue(self, stmt: ContinueStatement):
        if not self.parent.loop_stack:
            raise SyntaxError(f"Строка {stmt.line_num}: 'continue' вне цикла")
        self._unwind_try_for_loop()
        continue_label, _ = self.parent.loop_stack[-1]
        self.emit(f"    jmp {continue_label}")

    def generate_import(self, stmt: ImportStatement):
        self.parent.imported_modules.add(stmt.module_name)

    def generate_raise(self, stmt: RaiseStatement):
        self.used_functions.add('raise_dispatch')
        if stmt.exception is None:
            self.emit("    call raise_dispatch")
            return
        if getattr(stmt, 'str_func', None):
            self.expr_gen._generate_value_to_reg(stmt.exception, 'ax')
            self.emit("    mov [exc_obj], ax")
            tmp_self = self.data_gen.get_variable("__exc_self_tmp", f"object:{stmt.exc_class_name}", 2)
            self.emit(f"    mov [var_{tmp_self['id']}], ax")
            str_call = FunctionCall(module=None, function=stmt.str_func, args=[Variable("__exc_self_tmp")])
            self.expr_gen.generate_function_call(str_call, 'ax')
            self.emit_lines([
                "    mov [exc_msg], ax",
                f"    mov word [exc_type], {stmt.exc_type_id}",
                "    call raise_dispatch"
            ])
            return
        exc_id = getattr(stmt, 'exc_type_id', None) or 2
        if isinstance(stmt.exception, str):
            msg_str = stmt.exception
            if getattr(self.parent, 'try_stack', None):
                for exc_name, eid in self.parent.EXC_TYPE_MAP.items():
                    prefix = f"{exc_name}: "
                    if msg_str.startswith(prefix):
                        msg_str = msg_str[len(prefix):]
                        if exc_id == 2:
                            exc_id = eid
                        break
            msg_lbl = self.data_gen.add_string(msg_str)
            self.emit(f"    mov word [exc_msg], {msg_lbl}")
        else:
            self.expr_gen._load_string_arg(stmt.exception, 'si')
            self.emit("    mov [exc_msg], si")
        self.emit_lines([
            "    mov word [exc_obj], 0",
            f"    mov word [exc_type], {exc_id}",
            "    call raise_dispatch"
        ])

    def generate_try(self, stmt: TryStatement):
        self.used_functions.add('raise_dispatch')
        try_id = self.parent.get_new_label_id()
        handler_lbl = f"try_handler_{try_id}"
        else_lbl = f"try_else_{try_id}"
        finally_lbl = f"try_finally_{try_id}"
        finally_unwind_lbl = f"try_finally_unwind_{try_id}"
        end_lbl = f"try_end_{try_id}"
        has_finally = bool(stmt.finally_body)

        self.emit_lines([
            f"    ; --- TRY #{try_id} ---",
            "    mov bx, [exc_depth]",
            "    shl bx, 1",
            "    mov [exc_sp_stack + bx], sp",
            f"    mov word [exc_handler_stack + bx], {handler_lbl}",
            "    inc word [exc_depth]"
        ])

        try_entry = {
            'phase': 'try',
            'active_frame': True,
            'finally_body': stmt.finally_body,
            'func': self.parent.current_function,
            'loop_depth': len(self.parent.loop_stack)
        }
        self.parent.try_stack.append(try_entry)
        for b_stmt in stmt.body:
            self.parent._generate_statement(b_stmt)

        self.emit_lines([
            "    dec word [exc_depth]",
            f"    jmp {else_lbl}"
        ])

        # --- EXCEPT HANDLER ---
        self.emit(f"{handler_lbl}:")
        if has_finally:
            self.emit_lines([
                "    mov bx, [exc_depth]",
                "    shl bx, 1",
                "    mov [exc_sp_stack + bx], sp",
                f"    mov word [exc_handler_stack + bx], {finally_unwind_lbl}",
                "    inc word [exc_depth]"
            ])
            try_entry['active_frame'] = True
        else:
            try_entry['active_frame'] = False
        try_entry['phase'] = 'except'

        for idx, clause in enumerate(stmt.except_clauses):
            next_clause_lbl = f"try_clause_{try_id}_{idx + 1}"
            body_clause_lbl = f"try_clause_body_{try_id}_{idx}"
            if not getattr(clause, 'match_all', False):
                match_ids = list(getattr(clause, 'match_ids', []) or [])
                if not match_ids and getattr(clause, 'exc_types', None):
                    h_map = getattr(self.parent, 'EXC_HIERARCHY_MAP', {})
                    t_map = getattr(self.parent, 'EXC_TYPE_MAP', {})
                    for et in clause.exc_types:
                        if et in h_map:
                            for mid in h_map[et]:
                                if mid not in match_ids:
                                    match_ids.append(mid)
                        elif et in t_map:
                            if t_map[et] not in match_ids:
                                match_ids.append(t_map[et])
                if not match_ids:
                    self.emit(f"    jmp {next_clause_lbl}")
                else:
                    self.emit("    mov ax, [exc_type]")
                    for m_id in match_ids[:-1]:
                        self.emit_lines([
                            f"    cmp ax, {m_id}",
                            f"    je {body_clause_lbl}"
                        ])
                    self.emit_lines([
                        f"    cmp ax, {match_ids[-1]}",
                        f"    jne {next_clause_lbl}"
                    ])
            self.emit(f"{body_clause_lbl}:")
            if clause.target:
                if getattr(clause, 'target_is_obj', False):
                    u_cls = clause.exc_types[0]
                    self.parent.current_var_types[clause.target] = f"object:{u_cls}"
                    v_info = self.data_gen.get_variable(clause.target, var_type=f"object:{u_cls}", size=2)
                    self.emit_lines([
                        "    mov ax, [exc_obj]",
                        f"    mov [var_{v_info['id']}], ax"
                    ])
                else:
                    v_info = self.data_gen.get_variable(clause.target, var_type='str_ptr', size=2)
                    if v_info.get('type') == 'string' or v_info.get('ever_string'):
                        self.parent.current_var_types[clause.target] = 'string'
                        self.emit("    mov si, [exc_msg]")
                        self.emit_strcpy(dst_di=f"var_{v_info['id']}", prefix="copy_exc_str")
                    else:
                        self.parent.current_var_types[clause.target] = 'str_ptr'
                        self.emit_lines([
                            "    mov ax, [exc_msg]",
                            f"    mov [var_{v_info['id']}], ax"
                        ])
            for c_stmt in clause.body:
                self.parent._generate_statement(c_stmt)
            if has_finally:
                self.emit("    dec word [exc_depth]")
            self.emit(f"    jmp {finally_lbl}")
            self.emit(f"{next_clause_lbl}:")

        # Unmatched exception in handler:
        self.emit("    call raise_dispatch")

        # --- ELSE BLOCK ---
        self.emit(f"{else_lbl}:")
        try_entry['phase'] = 'else'
        if stmt.else_body:
            if has_finally:
                self.emit_lines([
                    "    mov bx, [exc_depth]",
                    "    shl bx, 1",
                    "    mov [exc_sp_stack + bx], sp",
                    f"    mov word [exc_handler_stack + bx], {finally_unwind_lbl}",
                    "    inc word [exc_depth]"
                ])
                try_entry['active_frame'] = True
            else:
                try_entry['active_frame'] = False
            for e_stmt in stmt.else_body:
                self.parent._generate_statement(e_stmt)
            if has_finally:
                self.emit("    dec word [exc_depth]")

        # --- FINALLY BLOCK ---
        self.emit(f"{finally_lbl}:")
        try_entry['phase'] = 'finally'
        try_entry['active_frame'] = False
        if has_finally:
            for f_stmt in stmt.finally_body:
                self.parent._generate_statement(f_stmt)
            self.emit(f"    jmp {end_lbl}")
            self.emit_lines([
                f"{finally_unwind_lbl}:",
                "    push word [exc_type]",
                "    push word [exc_msg]",
                "    push word [exc_obj]"
            ])
            for f_stmt in stmt.finally_body:
                self.parent._generate_statement(f_stmt)
            self.emit_lines([
                "    pop word [exc_obj]",
                "    pop word [exc_msg]",
                "    pop word [exc_type]",
                "    call raise_dispatch"
            ])
        self.parent.try_stack.pop()
        self.emit_lines([f"{end_lbl}:", ""])