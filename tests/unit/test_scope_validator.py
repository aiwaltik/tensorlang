# tests/unit/test_scope_validator.py
"""
Unit tests for `ScopeValidatorPass` and `ScopeValidatorMixin`
in `tensorlang.semantics.desugar_pkg.scope_validator`.
"""
import pytest
from tensorlang.ast import (
    ArrayAccess,
    AssignmentStatement,
    Condition,
    Expression,
    FunctionCall,
    LambdaExpr,
    NonlocalStatement,
    PrintStatement,
    Program,
    SliceExpr,
    Variable,
)
from tensorlang.frontend.parser import Parser
from tensorlang.semantics.desugar_pkg.scope_validator import (
    ScopeValidatorMixin,
    ScopeValidatorPass,
)
from tests.unit.test_metanit_chapter4 import TestMetanitChapter4
def parse_program(code: str) -> Program:
    parser = Parser()
    return parser.parse(code.splitlines())
def validate_code(code: str, top_level_globals=None) -> Program:
    prog = parse_program(code)
    validator = ScopeValidatorPass()
    validator.run(prog, top_level_globals=top_level_globals)
    return prog
class TestGlobalAndNonlocalScopes:
    def test_valid_global_read_write_and_creation(self):
        code = """
name = "Tom"
def say_hi_shadow():
    name = "Bob"
    print("Hello", name)
def say_hi_global():
    global name
    name = "BobGlobal"
    print("Hello", name)
def create_new_global():
    global dynamically_created
    dynamically_created = 42
say_hi_shadow()
say_hi_global()
create_new_global()
print(name, dynamically_created)
"""
        validate_code(code)
    def test_valid_forward_global_reference_in_function(self):
        code = """
def get_val():
    return later_global + 1
later_global = 10
print(get_val())
"""
        validate_code(code)
    def test_top_level_globals_argument_variants(self):
        prog = parse_program("print(injected_var)\n")
        validator = ScopeValidatorPass()
        validator.validate_all_scopes(prog.statements, top_level_Globals={"injected_var"})
        validator.validate_all_scopes(prog, top_level_globals={"injected_var"})
    def test_valid_nonlocal_single_and_multi_level(self):
        code = """
def outer(start):
    n = start
    def middle(step):
        m = step
        def inner():
            nonlocal n, m
            n = n + m
            m = m + 1
            return n
        return inner()
    return middle(5)
print(outer(10))
"""
        validate_code(code)
    def test_valid_closure_read_without_nonlocal(self):
        code = """
def multiply(n):
    def inner(m):
        return n * m
    return inner
fn = multiply(5)
print(fn(6))
"""
        validate_code(code)
    def test_valid_nonlocal_when_enclosing_shadows_global(self):
        code = """
x = 100
def outer():
    x = 10
    def inner():
        nonlocal x
        x = 20
    inner()
    return x
print(outer())
"""
        validate_code(code)
class TestUnboundLocalAndNameErrors:
    def test_unbound_local_error_read_before_write_shadowing_global(self):
        code = """name = "Tom"
def say_hi():
    print(name)
    name = "Bob"
say_hi()
"""
        with pytest.raises(UnboundLocalError) as exc_info:
            validate_code(code)
        err = exc_info.value
        assert isinstance(err, NameError)
        assert "cannot access local variable 'name' where it is not associated with a value" in str(err)
        assert err.scope_name == "say_hi"
        assert err.line_num == 3
        assert "print(name)" in err.source_line
    def test_unbound_local_error_pure_local_read_before_write(self):
        code = """def compute():
    y = x + 1
    x = 10
    return y
"""
        with pytest.raises(UnboundLocalError) as exc_info:
            validate_code(code)
        err = exc_info.value
        assert "cannot access local variable 'x' where it is not associated with a value" in str(err)
        assert err.scope_name == "compute"
        assert err.line_num == 2
    def test_unbound_local_error_augmented_assign_without_nonlocal(self):
        code = """def outer():
    count = 0
    def inner():
        count += 1
    inner()
"""
        with pytest.raises(UnboundLocalError) as exc_info:
            validate_code(code)
        assert "cannot access local variable 'count'" in str(exc_info.value)
        assert exc_info.value.scope_name == "inner"
    def test_unbound_local_error_in_nested_lambda(self):
        code = """def fn():
    f = lambda y: x + y
    x = 5
    return f(1)
"""
        with pytest.raises(UnboundLocalError) as exc_info:
            validate_code(code)
        assert "cannot access local variable 'x'" in str(exc_info.value)
        assert exc_info.value.scope_name == "fn"
    def test_unbound_local_error_array_and_slice_access(self):
        validator = ScopeValidatorPass()
        stmt_arr = AssignmentStatement(Variable("v"), ArrayAccess(array="arr", index=0))
        stmt_arr.line_num = 4
        stmt_arr.source_line = "    v = arr[0]"
        stmt_init = AssignmentStatement(Variable("arr"), [1, 2])
        with pytest.raises(UnboundLocalError) as exc_info:
            validator._validate_scope_statements(
                [stmt_arr, stmt_init],
                defined_so_far=set(),
                outer_visible=set(),
                local_shadowed={"arr", "v"},
                scope_name="arr_fn",
            )
        assert exc_info.value.line_num == 4
        assert exc_info.value.scope_name == "arr_fn"
        stmt_slice = AssignmentStatement(Variable("s"), SliceExpr(object="seq", start=0, stop=1))
        stmt_slice.line_num = 7
        stmt_slice.source_line = "    s = seq[0:1]"
        with pytest.raises(UnboundLocalError) as exc_info2:
            validator._validate_scope_statements(
                [stmt_slice],
                defined_so_far=set(),
                outer_visible=set(),
                local_shadowed={"seq", "s"},
                scope_name="slice_fn",
            )
        assert exc_info2.value.line_num == 7
        assert exc_info2.value.scope_name == "slice_fn"
    def test_name_error_undefined_at_module_and_function_scope(self):
        with pytest.raises(NameError) as exc_mod:
            validate_code("print(not_defined_var)\n")
        assert type(exc_mod.value) is NameError
        assert "name 'not_defined_var' is not defined" in str(exc_mod.value)
        assert exc_mod.value.scope_name == "<module>"
        code_fn = """def say_bye():
    print("Good bye", unknown_person)
"""
        with pytest.raises(NameError) as exc_fn:
            validate_code(code_fn)
        assert type(exc_fn.value) is NameError
        assert "name 'unknown_person' is not defined" in str(exc_fn.value)
        assert exc_fn.value.scope_name == "say_bye"
        assert exc_fn.value.line_num == 2
    def test_comprehensions_and_lambda_scoping_in_validate_expr_vars(self):
        code_ok = """
nums = [1, 2, 3, 4]
squares = [x * x for x in nums if x > 1]
lookup = {k: k + 10 for k in nums if k < 4}
rec_fact = lambda n: 1 if n <= 1 else n * rec_fact(n - 1)
print(squares, lookup, rec_fact(5))
"""
        validate_code(code_ok)
        code_bad_comp = """
nums = [1, 2, 3]
bad = [x + missing_offset for x in nums]
"""
        with pytest.raises(NameError) as exc_info:
            validate_code(code_bad_comp)
        assert "name 'missing_offset' is not defined" in str(exc_info.value)
class TestScopeSyntaxErrors:
    def test_syntax_error_nonlocal_at_module_level(self):
        with pytest.raises(SyntaxError) as exc_info:
            validate_code("nonlocal x\n")
        assert "nonlocal declaration not allowed at module level" in str(exc_info.value)
        assert exc_info.value.scope_name == "<module>"
        code_in_if = """if True:
    nonlocal y
"""
        with pytest.raises(SyntaxError) as exc_if:
            validate_code(code_in_if)
        assert "nonlocal declaration not allowed at module level" in str(exc_if.value)
    def test_syntax_error_parameter_and_global(self):
        code = """def bad_func(x, y):
    global x
    x = 10
"""
        with pytest.raises(SyntaxError) as exc_info:
            validate_code(code)
        assert "name 'x' is parameter and global" in str(exc_info.value)
        assert exc_info.value.scope_name == "bad_func"
    def test_syntax_error_parameter_and_nonlocal(self):
        code = """def outer():
    x = 1
    def inner(x):
        nonlocal x
        x = 2
"""
        with pytest.raises(SyntaxError) as exc_info:
            validate_code(code)
        assert "name 'x' is parameter and nonlocal" in str(exc_info.value)
        assert exc_info.value.scope_name == "inner"
    def test_syntax_error_assigned_before_global_declaration(self):
        code = """def bad_global_order():
    x = 10
    global x
"""
        with pytest.raises(SyntaxError) as exc_info:
            validate_code(code)
        assert "name 'x' is assigned to before global declaration" in str(exc_info.value)
        assert exc_info.value.scope_name == "bad_global_order"
    def test_syntax_error_assigned_before_nonlocal_declaration(self):
        code = """def outer():
    x = 1
    def inner():
        x = 2
        nonlocal x
"""
        with pytest.raises(SyntaxError) as exc_info:
            validate_code(code)
        assert "name 'x' is assigned to before nonlocal declaration" in str(exc_info.value)
        assert exc_info.value.scope_name == "inner"
    def test_syntax_error_both_nonlocal_and_global(self):
        code = """def outer():
    x = 1
    def inner():
        nonlocal x
        global x
"""
        with pytest.raises(SyntaxError) as exc_info:
            validate_code(code)
        assert "name 'x' is nonlocal and global" in str(exc_info.value)
    def test_syntax_error_missing_nonlocal_binding_in_top_and_nested_functions(self):
        code_top = """def top_fn():
    nonlocal missing_var
    missing_var = 1
"""
        with pytest.raises(SyntaxError) as exc_top:
            validate_code(code_top)
        assert "no binding for nonlocal 'missing_var' found" in str(exc_top.value)
        assert exc_top.value.scope_name == "top_fn"
        code_global_only = """g_var = 100
def outer():
    def inner():
        nonlocal g_var
        g_var = 200
"""
        with pytest.raises(SyntaxError) as exc_glob:
            validate_code(code_global_only)
        assert "no binding for nonlocal 'g_var' found" in str(exc_glob.value)
        assert exc_glob.value.scope_name == "inner"
        code_outer_global = """g_var = 100
def outer():
    global g_var
    g_var = 200
    def inner():
        nonlocal g_var
        g_var = 300
"""
        with pytest.raises(SyntaxError) as exc_outer_glob:
            validate_code(code_outer_global)
        assert "no binding for nonlocal 'g_var' found" in str(exc_outer_glob.value)
    def test_nonlocal_missing_inside_nested_lambda(self):
        validator = ScopeValidatorPass()
        nested_lam = LambdaExpr(
            params=["a"],
            body=LambdaExpr(params=["b"], body=Expression(Variable("a"), "+", Variable("missing_nl"))),
        )
        stmt = AssignmentStatement(Variable("f"), nested_lam)
        stmt.line_num = 12
        stmt.source_line = "    f = lambda a: lambda b: a + missing_nl"
        with pytest.raises(SyntaxError) as exc_info:
            validator._validate_expr_vars(
                nested_lam,
                defined_so_far=set(),
                outer_visible=set(),
                local_shadowed=set(),
                stmt=stmt,
                scope_name="inner_fn",
                nonlocal_missing={"missing_nl"},
            )
        assert "no binding for nonlocal 'missing_nl' found" in str(exc_info.value)
        assert exc_info.value.line_num == 12
        assert exc_info.value.scope_name == "inner_fn"
        # If a nested lambda shadows the variable in its params, no error is raised
        shadowing_lam = LambdaExpr(
            params=["a"],
            body=LambdaExpr(params=["missing_nl"], body=Expression(Variable("a"), "+", Variable("missing_nl"))),
        )
        validator._validate_expr_vars(
            shadowing_lam,
            defined_so_far=set(),
            outer_visible=set(),
            local_shadowed=set(),
            stmt=stmt,
            scope_name="inner_fn",
            nonlocal_missing={"missing_nl"},
        )
class TestExprMentionsVarAndReadBeforeWrite:
    def test_expr_mentions_var_and_lambda_shadowing(self):
        validator = ScopeValidatorPass()
        expr1 = Expression(Variable("x"), "+", Variable("y"))
        assert validator._expr_mentions_var(expr1, "x") is True
        assert validator._expr_mentions_var(expr1, "y") is True
        assert validator._expr_mentions_var(expr1, "z") is False
        # Shadowed in lambda params -> False
        lam_shadow = LambdaExpr(params=["x"], body=Expression(Variable("x"), "+", Variable("y")))
        assert validator._expr_mentions_var(lam_shadow, "x") is False
        assert validator._expr_mentions_var(lam_shadow, "y") is True
        # Referenced in lambda default value even though param is named x -> True
        lam_default = LambdaExpr(
            params=["x"],
            body=Variable("x"),
            defaults={"x": Variable("x")},
        )
        assert validator._expr_mentions_var(lam_default, "x") is True
    def test_is_read_before_write_cases_and_argument_orders(self):
        validator = ScopeValidatorPass()
        # 1. Written before read -> False
        stmts_write_first = parse_program("x = 10\nprint(x)\n").statements
        assert validator.is_read_before_write(stmts_write_first, "x") is False
        assert validator._is_read_before_write("x", stmts_write_first) is False
        # 2. Read before write -> True
        stmts_read_first = parse_program("print(x)\nx = 10\n").statements
        assert validator.is_read_before_write(stmts_read_first, "x") is True
        assert validator._is_read_before_write("x", stmts_read_first) is True
        # 3. Read in RHS of own assignment (x = x + 1) -> True
        stmts_self_ref = parse_program("x = x + 1\n").statements
        assert validator.is_read_before_write(stmts_self_ref, "x") is True
        # 4. Unpack assignment
        stmts_unpack_ok = parse_program("a, b = 1, 2\nprint(a, b)\n").statements
        assert validator.is_read_before_write(stmts_unpack_ok, "a") is False
        stmts_unpack_rbw = parse_program("a, b = b, 1\n").statements
        assert validator.is_read_before_write(stmts_unpack_rbw, "b") is True
        # 5. Read inside if/while before write -> True
        stmts_if = parse_program("if flag:\n    print(x)\nx = 1\n").statements
        assert validator.is_read_before_write(stmts_if, "x") is True
        assert validator.is_read_before_write(stmts_if, "flag") is True
    def test_mixin_inheritance_interface(self):
        class DummyPass(ScopeValidatorMixin):
            pass
        dummy = DummyPass()
        for method_name in (
            "_validate_all_scopes",
            "_validate_scope_statements",
            "_collect_scope_decls_and_assigns",
            "_validate_expr_vars",
            "_expr_mentions_var",
            "_is_read_before_write",
        ):
            assert hasattr(dummy, method_name), f"Missing {method_name} on ScopeValidatorMixin"
            assert callable(getattr(dummy, method_name))
class TestChapter4ScopeParity:
    def test_chapter4_programs_validate_cleanly_via_scope_validator_pass(self):
        chapter4_programs = [
            # 4.1 try...except...else...finally
            """try:
    number = int("100")
except:
    print("Ошибка")
else:
    print("Исключений не возникло:", number)
finally:
    print("Finally выполнен")
""",
            # 4.2 except ValueError as e and tuples
            """try:
    number = int("hello")
    print("Введенное число:", number)
except (ValueError, ZeroDivisionError) as e:
    print("Сведения об исключении:", e)
print("Завершение программы")
""",
            # 4.3 custom exception classes and raise
            """class PersonAgeException(Exception):
    def __init__(self, age, minage, maxage):
        self.age = age
        self.minage = minage
        self.maxage = maxage
    def __str__(self):
        return f"Недопустимое значение: {self.age}. " \\
               f"Возраст должен быть в диапазоне от {self.minage} до {self.maxage}"
class Person:
    def __init__(self, name, age):
        self.__name = name
        minage, maxage = 1, 110
        if minage < age < maxage:
            self.__age = age
        else:
            raise PersonAgeException(age, minage, maxage)
    def display_info(self):
        print(f"Имя: {self.__name}  Возраст: {self.__age}")
try:
    tom = Person("Tom", 37)
    tom.display_info()
    bob = Person("Bob", -23)
    bob.display_info()
except PersonAgeException as e:
    print(e)
    print("Недопустимый возраст:", e.age)
    print("Диапазон:", e.minage, "-", e.maxage)
""",
        ]
        for code in chapter4_programs:
            validate_code(code)
    def test_metanit_chapter4_suite_passes(self):
        suite = TestMetanitChapter4()
        suite.test_4_1_try_except_finally_else()
        suite.test_4_2_except_types_tuples_and_as_e()
        suite.test_4_3_raise_and_custom_exceptions()
        suite.test_uncaught_int_input_raises_value_error()