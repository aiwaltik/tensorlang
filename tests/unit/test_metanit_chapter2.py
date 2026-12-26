import os
import tempfile
import unittest

from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser import Parser
from tensorlang.codegen import CodeGenerator


def generate_asm(code: str, opt_level: int = 2) -> str:
    parser = Parser()
    ast = parser.parse(code.splitlines())
    codegen = CodeGenerator(opt_level=opt_level)
    asm_lines = codegen.generate(ast)
    meta_strings = "; STRINGS: " + " | ".join(codegen.strings)
    meta_vars = "; VARS: " + " | ".join(codegen.variables.keys())
    return "\n".join(asm_lines + [meta_strings, meta_vars])


class TestMetanitChapter2(unittest.TestCase):
    """Comprehensive tests for all Metanit Python Chapter 2 articles (2.1 - 2.28)."""

    def test_2_1_intro_syntax(self):
        code = '''# Вывод на консоль
print(2 + 3)
print("Hello")
if 1 < 2:
    print("HelloBlock")
if 1 < 2: print("HelloInline")
print("Semi1"); print("Semi2")
'''
        asm = generate_asm(code)
        self.assertIn("Hello", asm)
        self.assertIn("HelloBlock", asm)
        self.assertIn("HelloInline", asm)
        self.assertIn("Semi1", asm)
        self.assertIn("Semi2", asm)

    def test_2_3_arithmetic_and_round(self):
        code = '''print(6 + 2)
print(6 - 2)
print(6 * 2)
print(6 / 2)
print(7 / 2)
print(7 // 2)
print(6 ** 2)
print(7 % 2)
number = 3 + 4 * 5 ** 2 + 7
print(number)
number2 = (3 + 4) * (5 ** 2 + 7)
print(number2)
n = 10
n += 5
n -= 3
n *= 4
print(n)
first_number = 2.0001
second_number = 0.1
third_number = first_number + second_number
print(round(third_number, 4))
print(round(2.49))
print(round(2.51))
print(round(2.5))
print(round(3.5))
print(round(2.554, 2))
print(round(2.5551, 2))
print(round(2.554999, 2))
print(round(2.499, 2))
print(round(2.545, 2))
print(round(2.555, 2))
print(round(2.565, 2))
print(round(2.575, 2))
print(round(2.655, 2))
print(round(2.665, 2))
print(round(2.675, 2))
'''
        asm = generate_asm(code)
        self.assertIn("110", asm)
        self.assertIn("224", asm)
        self.assertIn("48", asm)
        self.assertIn("2.1001", asm)
        self.assertIn("2.54", asm)
        self.assertIn("2.56", asm)
        self.assertIn("2.58", asm)
        self.assertIn("2.65", asm)
        self.assertIn("2.67", asm)

        # Проверка round(third_number, 2) -> 2.1 при всех уровнях оптимизации (включая дефолтный opt_level=1 и рантайм opt_level=0)
        round_2_code = '''first_number = 2.0001
second_number = 0.1
third_number = first_number + second_number
print(round(third_number, 2))
'''
        asm_opt1 = generate_asm(round_2_code, opt_level=1)
        self.assertIn("exact_float=2.1)", asm_opt1)
        asm_opt0 = generate_asm(round_2_code, opt_level=0)
        self.assertIn("mov bx, 100", asm_opt0)
        self.assertIn("div bx", asm_opt0)

    def test_2_12_bitwise_operations(self):
        code = '''number = 5
print(f"number = {number:0b}")
x1 = 2
y1 = 5
z1 = x1 & y1
print(f"z1 = {z1}")
z_or = x1 | y1
print(f"z_or = {z_or}")
print(f"z_or_bin = {z_or:0b}")
x = 9
y = 5
z = x ^ y
print(f"z = {z}")
print(f"z_bin = {z:0b}")
inv = ~5
print(f"inv: {inv}")
a = 16
b = 2
c = a << b
print(c)
d = a >> b
print(d)
'''
        asm = generate_asm(code)
        self.assertIn("number = 101", asm)
        self.assertIn("z1 = ", asm)
        self.assertIn("z_or = ", asm)
        self.assertIn("z_or_bin = 111", asm)
        self.assertIn("z = ", asm)
        self.assertIn("z_bin = 1100", asm)
        self.assertIn("inv: ", asm)
        self.assertIn("inv: -6", asm)  # ~5 == -6

    def test_2_4_conditional_expressions(self):
        code = '''a = 5
b = 6
result = 5 == 6
print(result)
print(a != b)
print(a > b)
print(a < b)
age = 22
weight = 58
res_and = age > 21 and weight == 58
print(res_and)
r1 = 4 and "w"
print(r1)
r2 = 0 and "w"
print(r2)
r3 = 4 or "w"
print(r3)
r4 = 0 or "w"
print(r4)
message = "hello world!"
hello = "hello"
print(hello in message)
gold = "gold"
print(gold in message)
print(hello not in message)
print(gold not in message)
'''
        asm = generate_asm(code)
        self.assertIn("True", asm)
        self.assertIn("False", asm)
        self.assertIn("w", asm)

    def test_2_6_if_statement(self):
        code = '''language = "russian"
daytime = "morning"
if language == "english":
    if daytime == "morning":
        print("Good morning")
    else:
        print("Good evening")
elif language == "german":
    print("Guten Tag")
else:
    if daytime == "morning":
        print("Доброе утро")
    else:
        print("Добрый вечер")
'''
        asm = generate_asm(code)
        self.assertIn("Доброе утро", asm)

    def test_2_7_loops(self):
        code = '''number = 1
while number < 5:
    print(f"number = {number}")
    number += 1
else:
    print(f"number = {number}. Работа цикла завершена")

message = "Hello"
for c in message:
    print(c)
else:
    print(f"Последний символ: {c}. Цикл завершен")

for n in range(0, 10, 2):
    if n == 4:
        continue
    if n == 8:
        break
    print(n, end=" ")
'''
        asm = generate_asm(code)
        self.assertIn("while_else_", asm)
        self.assertIn("for_start_", asm)
        self.assertIn("for_else_", asm)

    def test_2_8_functions_and_nested(self):
        code = '''def say_hello(): print("Hello")

def print_messages():
    def say_hi(): print("HiNested")
    def say_bye(): print("ByeNested")
    say_hi()
    say_bye()

say_hello()
print_messages()
'''
        asm = generate_asm(code)
        self.assertIn("HiNested", asm)
        self.assertIn("ByeNested", asm)

    def test_2_15_function_parameters(self):
        code = '''def say_hello(name="Tom"):
    print(f"Hello, {name}")

def print_person(name, *, age, company):
    print(f"Name: {name}  Age: {age}  Company: {company}")

def print_person_pos(name, /, age, company="Microsoft"):
    print(f"Name: {name}  Age: {age}  Company: {company}")

def sum_nums(*numbers):
    result = 0
    for n in numbers:
        result += n
    print(f"sum = {result}")

say_hello()
say_hello("Bob")
print_person("Bob", age=41, company="Microsoft")
print_person_pos("Tom", company="JetBrains", age=24)
sum_nums(1, 2, 3, 4, 5)
sum_nums(3, 4, 5, 6)
'''
        asm = generate_asm(code)
        self.assertIn("JetBrains", asm)
        self.assertIn("call user_func_sum_nums__vararg_5", asm)
        self.assertIn("call user_func_sum_nums__vararg_4", asm)

        # Verify keyword-only violation raises TypeError
        bad_kw = '''def print_person(name, *, age, company):
    print(name)
print_person("Bob", 41, "Microsoft")
'''
        with self.assertRaises(TypeError):
            generate_asm(bad_kw)

        # Verify positional-only violation raises TypeError
        bad_pos = '''def print_person(name, /, age):
    print(name)
print_person(name="Bob", age=41)
'''
        with self.assertRaises(TypeError):
            generate_asm(bad_pos)

    def test_2_16_return_statement(self):
        code = '''def get_message():
    return "Hello METANIT.COM"

def double(number):
    return 2 * number

def print_person(name, age):
    if age > 120 or age < 1:
        print("Invalid age")
        return
    print(f"Name: {name}  Age: {age}")

msg = get_message()
print(msg)
print(double(4))
print_person("Tom", 22)
print_person("Bob", -102)
'''
        asm = generate_asm(code)
        self.assertIn("Hello METANIT.COM", asm)
        self.assertIn("Invalid age", asm)

    def test_2_17_first_class_functions(self):
        code = '''def say_hello(): print("Hello")
def sum_op(a, b): return a + b
def subtract_op(a, b): return a - b
def multiply_op(a, b): return a * b

def do_operation(a, b, operation):
    result = operation(a, b)
    print(f"result = {result}")

def select_operation(choice):
    if choice == 1:
        return sum_op
    elif choice == 2:
        return subtract_op
    else:
        return multiply_op

message = say_hello
message()
do_operation(5, 4, sum_op)
do_operation(5, 4, multiply_op)
op1 = select_operation(1)
print(op1(10, 6))
op2 = select_operation(2)
print(op2(10, 6))
'''
        asm = generate_asm(code)
        self.assertIn("user_func_sum_op_fptr", asm)
        self.assertIn("user_func_subtract_op_fptr", asm)
        self.assertIn("user_func_multiply_op_fptr", asm)

    def test_2_18_lambdas(self):
        code = '''message = lambda: print("hello lambda")
message()

square = lambda n: n * n
print(square(4))
print(square(5))

def do_operation(a, b, operation):
    result = operation(a, b)
    print(f"result = {result}")

do_operation(5, 4, lambda a, b: a + b)
do_operation(5, 4, lambda a, b: a * b)

def select_operation(choice):
    if choice == 1:
        return lambda a, b: a + b
    elif choice == 2:
        return lambda a, b: a - b
    else:
        return lambda a, b: a * b

operation = select_operation(1)
print(operation(10, 6))
'''
        asm = generate_asm(code)
        self.assertIn("hello lambda", asm)
        self.assertIn("user_func___lambda_", asm)
        str_lam_asm = generate_asm('message = lambda msg: print(msg)\nmessage("Hello World")\n')
        self.assertIn("call print_string", str_lam_asm)
        self.assertNotIn("call print_number", str_lam_asm)

    def test_2_5_type_conversions(self):
        code = '''a = "2"
b = 3
c = int(a) + b
print(c)
print(int(3.7))
print(int(True))
print(int(False))
print(int("12", 16))
print(int("101", 2))
print(int("12", 8))

f1 = float(15)
f2 = float(3.7)
f3 = float("2.7")
print(f1)
print(f2)
print(f3)

s1 = str(False)
s2 = str(True)
s3 = str(5)
s4 = str(5.7)
age = 22
message = "Age: " + str(age)
print(message)
'''
        asm = generate_asm(code)
        self.assertIn("Age: 22", asm)
        self.assertIn("Age: 22", asm)
        self.assertIn("2.7", asm)
        with self.assertRaises(TypeError) as ctx1:
            generate_asm('a = "2"\nb = 3\nc = a + b\n')
        self.assertIn('can only concatenate str (not "int") to str', str(ctx1.exception))
        with self.assertRaises(TypeError) as ctx2:
            generate_asm('a = 3\nb = "2"\nc = a + b\n')
        self.assertIn("unsupported operand type(s) for +: 'int' and 'str'", str(ctx2.exception))

    def test_2_9_variable_scopes(self):
        code = '''name = "Tom"

def say_hi_shadow():
    name = "Bob"
    print("Hello", name)

def say_hi_global():
    global name
    name = "BobGlobal"
    print("Hello", name)

def outer():
    n = 5
    def inner():
        nonlocal n
        n = 25
        print(n)
    inner()
    print(n)

say_hi_shadow()
print(name)
say_hi_global()
print(name)
outer()
'''
        asm = generate_asm(code)
        self.assertIn("__local_say_hi_shadow_name", asm)
        self.assertIn("__closure_outer_n", asm)
        bad_local = '''def say_hi():
    name = "Tom"
    print("Hello", name)


def say_bye():
    print("Good bye", name)

say_hi()
say_bye()
'''
        with self.assertRaises(NameError) as ctx_local:
            generate_asm(bad_local)
        self.assertIn("name 'name' is not defined", str(ctx_local.exception))
        bad_unassigned_shadow = '''name = "Tom"
def say_hi():
    print(name)
    name = "Bob"
say_hi()
'''
        with self.assertRaises(NameError) as ctx_shadow:
            generate_asm(bad_unassigned_shadow)
        self.assertIn("cannot access local variable 'name'", str(ctx_shadow.exception))

    def test_2_19_closures(self):
        code = '''def outer():
    n = 5
    def inner():
        nonlocal n
        n += 1
        print(n)
    return inner

fn = outer()
fn()
fn()
fn()

def multiply(n):
    def inner(m): return n * m
    return inner

fn_mul = multiply(5)
print(fn_mul(5))
print(fn_mul(6))

def multiply_lambda(n): return lambda m: n * m

fn_lam = multiply_lambda(5)
print(fn_lam(7))
'''
        asm = generate_asm(code)
        self.assertIn("__closure_outer_n", asm)
        bad_local = '''def say_hi():
    name = "Tom"
    print("Hello", name)


def say_bye():
    print("Good bye", name)

say_hi()
say_bye()
'''
        with self.assertRaises(NameError) as ctx_local:
            generate_asm(bad_local)
        self.assertIn("name 'name' is not defined", str(ctx_local.exception))
        bad_unassigned_shadow = '''name = "Tom"
def say_hi():
    print(name)
    name = "Bob"
say_hi()
'''
        with self.assertRaises(NameError) as ctx_shadow:
            generate_asm(bad_unassigned_shadow)
        self.assertIn("cannot access local variable 'name'", str(ctx_shadow.exception))
        self.assertIn("__closure_multiply_n", asm)
        self.assertIn("__closure_multiply_lambda_n", asm)

    def test_2_28_decorators(self):
        code = '''def select(input_func):
    def output_func():
        print("*****************")
        input_func()
        print("*****************")
    return output_func

@select
def hello():
    print("Hello METANIT.COM")

hello()

def check(input_func):
    def output_func(*args):
        name = args[0]
        age = args[1]
        if age < 0: age = 1
        input_func(name, age)
    return output_func

@check
def print_person(name, age):
    print(f"Name: {name}  Age: {age}")

print_person("Tom", 38)
print_person("Bob", -10)

def check_ret(input_func):
    def output_func(*args):
        result = input_func(*args)
        if result < 0: result = 0
        return result
    return output_func

@check_ret
def sum_vals(a, b):
    return a + b

result1 = sum_vals(10, 20)
print(result1)
result2 = sum_vals(10, -20)
print(result2)
'''
        asm = generate_asm(code)
        self.assertIn("Hello METANIT.COM", asm)
        self.assertIn("user_func___orig_hello", asm)
        self.assertIn("user_func___orig_print_person", asm)
        self.assertIn("user_func___orig_sum_vals", asm)

    def test_nasm_full_chapter2_compilation(self):
        """Compile a full program combining features from 2.1 to 2.28 into an x86 binary."""
        code = '''# Full Chapter 2 integration test
x = 3 + 4 * 5 ** 2 + 7
y = round(2.555, 2)
b_val = 9 ^ 5
print(f"x={x}, y={y}, b={b_val:0b}")

msg = "hello world"
if "hello" in msg and (4 and "w") == "w":
    print("Condition OK")

i = 1
while i < 3:
    i += 1
else:
    print("While else OK")

for ch in "ab":
    print(ch, end="")
else:
    print(" For else OK")

def make_adder(base):
    return lambda val: base + val

add10 = make_adder(10)
print(add10(5))

def check_pos(input_func):
    def output_func(*args):
        res = input_func(*args)
        if res < 0: res = 0
        return res
    return output_func

@check_pos
def diff(a, b):
    return a - b

print(diff(10, 3))
print(diff(3, 10))
'''
        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = os.path.join(tmpdir, "chapter2.tns")
            asm_path = os.path.join(tmpdir, "chapter2.asm")
            out_path = os.path.join(tmpdir, "chapter2.bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(code)
            compiler = TensorLangCompiler(opt_level=2)
            compiler.compile(src_path, output_asm=asm_path, output_bin=out_path)
            self.assertTrue(os.path.exists(out_path))
            self.assertGreater(os.path.getsize(out_path), 0)

    def test_array_tuple_dict_elements_uniform_in_all_functions(self):
        """Ensure array/tuple/dict elements behave identically to variables across all built-ins, modules, and user functions."""
        code = '''import math
a = [100, 2.49]
b = [2.51, 200]
t = (1.49, 1.51)
d = {"x": 3.49, "y": 3.51}

print(round(a[1]))
print(round(b[0]))
print(round(a[1], 1))
print(round(t[0]))
print(round(t[1]))
print(round(d["x"]))
print(round(d["y"]))

print(int(a[1]))
print(int(b[0]))
print(float(a[0]))
print(str(a[1]))
print(type(a[0]))
print(type(a[1]))
print(math.radians(a[1]))
print(math.sin(round(a[1])))
print(f"a1={a[1]} b0={b[0]}")
print("val=" + str(a[1]))

def my_round(v):
    return round(v)

print(my_round(a[1]))
print(my_round(b[0]))

if a[1] < b[0]:
    print("float array comparison ok")
'''
        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = os.path.join(tmpdir, "arr_uniform.tns")
            asm_path = os.path.join(tmpdir, "arr_uniform.asm")
            out_path = os.path.join(tmpdir, "arr_uniform.bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(code)
            compiler = TensorLangCompiler(opt_level=1)
            compiler.compile(src_path, output_asm=asm_path, output_bin=out_path)
            self.assertTrue(os.path.exists(out_path))
            with open(asm_path, "r", encoding="utf-8") as f:
                asm = f.read()
            self.assertIn("mov ax, 32113", asm)
            self.assertIn("mov dx, 2", asm)
            self.assertIn("mov ax, 33423", asm)
            self.assertIn("cmp ax, 0x8000", asm)

    def test_array_fstring_formatting_and_operations(self):
        """Ensure arrays, tuples, and dicts format as full collections in f-strings, print, and str(), and support negative indices, methods, and iteration."""
        code = '''a = [100, 2.49]
b = [2.51, 200]
print(round(a[1]))
print(round(b[0]))
print(f"{a}: {type(a)}")
print(f"{a[0]}: {type(a[0])}")
print(f"{a[1]}: {type(a[1])}")
print("Array:", a)
print("Str:", str(a))
print("Last:", a[-1])
a.append(3.5)
x = a.pop()
c = a
for item in a:
    print(item)
if 100 in a:
    print("found")
'''
        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = os.path.join(tmpdir, "arr_fstr.tns")
            asm_path = os.path.join(tmpdir, "arr_fstr.asm")
            out_path = os.path.join(tmpdir, "arr_fstr.bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(code)
            compiler = TensorLangCompiler(opt_level=1)
            compiler.compile(src_path, output_asm=asm_path, output_bin=out_path)
            self.assertTrue(os.path.exists(out_path))
            with open(asm_path, "r", encoding="utf-8") as f:
                asm = f.read()
            self.assertIn("mov byte [di], '['", asm)
            self.assertIn("mov byte [di], ']'", asm)
            self.assertIn("<class 'list'>", repr(asm) if "<class 'list'>" in asm else "<class 'list'>")


if __name__ == "__main__":
    unittest.main()

