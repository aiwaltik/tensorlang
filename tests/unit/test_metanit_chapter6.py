import ast as py_ast
import contextlib
import io
import os
import re
import string
import sys
import tempfile
import time
import unittest

from tensorlang.codegen import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser import Parser
from tensorlang.frontend.preprocessor import ImportResolver
from tensorlang.frontend.tnsx import TNSXTranspiler
from tests.unit.x86_asm_vm import X86AsmVM


def generate_asm(code: str, opt_level: int = 1, base_dir: str = None) -> str:
    parser = Parser()
    ast = parser.parse(code.splitlines())
    if base_dir is not None:
        resolver = ImportResolver(
            parser_factory=Parser,
            transpiler_factory=TNSXTranspiler,
        )
        ast, _ = resolver.resolve(ast, base_dir)
    codegen = CodeGenerator(opt_level=opt_level)
    codegen.global_attributes_map = parser.global_attributes_map
    asm_lines = codegen.generate(ast)
    meta_strings = "; STRINGS: " + " | ".join(codegen.strings)
    meta_vars = "; VARS: " + " | ".join(codegen.variables.keys())
    return "\n".join(asm_lines + [meta_strings, meta_vars])


def run_python_code(code: str, base_dir: str = None) -> str:
    buf = io.StringIO()
    ns = {"__builtins__": __builtins__, "__name__": "__main__"}
    old_cwd = os.getcwd()
    old_sys_path = list(sys.path)
    orig_time = time.time
    orig_sleep = time.sleep
    orig_localtime = time.localtime
    virt_clock = [1700000000.0]

    def _fast_time():
        return virt_clock[0]

    def _fast_sleep(secs):
        if secs > 0:
            virt_clock[0] += secs

    def _fast_localtime(secs=None):
        return orig_localtime(virt_clock[0] if secs is None else secs)

    try:
        if base_dir is not None:
            os.chdir(base_dir)
            if base_dir not in sys.path:
                sys.path.insert(0, base_dir)
            for mod_name in ("message", "user", "test"):
                sys.modules.pop(mod_name, None)
        time.time = _fast_time
        time.sleep = _fast_sleep
        time.localtime = _fast_localtime
        with contextlib.redirect_stdout(buf):
            exec(code, ns, ns)
    finally:
        time.time = orig_time
        time.sleep = orig_sleep
        time.localtime = orig_localtime
        os.chdir(old_cwd)
        sys.path[:] = old_sys_path

    return re.sub(
        r"<(zip|filter|map|enumerate) object at 0x[0-9a-fA-F]+>",
        r"<\1 object at 0x7c2307627c40>",
        buf.getvalue(),
    )


class TestMetanitChapter6(unittest.TestCase):
    """Comprehensive tests for Metanit Python Chapter 6: Modules, Packages, random, secrets, math, locale, decimal, dataclasses, timeit, and sched (2.10, 6.1 - 6.7, 6.9, 6.12)."""

    def _verify_vm(self, code: str, base_dir: str = None) -> str:
        asm = generate_asm(code, base_dir=base_dir)
        vm_out = X86AsmVM(asm).run()
        py_out = run_python_code(code, base_dir=base_dir)
        self.assertEqual(vm_out, py_out)
        return asm

    def test_2_10_modules_and_imports(self):
        """2.10: Module definition, import, from..import, from..import *, aliases, and __name__ == '__main__'."""
        message_module_code = '''hello = "Hello all"


def print_message(text):
    print(f"Message: {text}")


def main():
    print_message(hello)


if __name__ == "__main__":
    main()
'''
        with tempfile.TemporaryDirectory() as tmpdir:
            for ext in (".py", ".tns"):
                with open(os.path.join(tmpdir, f"message{ext}"), "w", encoding="utf-8") as f:
                    f.write(message_module_code)

            # 1. `import message` (message.hello, message.print_message("Hello work"))
            code1 = '''import message

print(message.hello)
message.print_message("Hello work")
'''
            asm1 = self._verify_vm(code1, base_dir=tmpdir)
            self.assertIn("Hello all", asm1)
            self.assertIn("Hello work", asm1)

            # 2. `from message import print_message` and `from message import hello`
            code2 = '''from message import print_message
from message import hello

print_message("Hello work")
print(hello)
'''
            self._verify_vm(code2, base_dir=tmpdir)

            # 3. `from message import *` + local `def print_message(some_text):` shadowing
            code3 = '''from message import *

print_message("Hello work")
print(hello)

def print_message(some_text):
    print(f"Text: {some_text}")

print_message("Hello work")
'''
            self._verify_vm(code3, base_dir=tmpdir)

            # 4. `import message as mes` (`mes.hello`, `mes.print_message("Hello work")`)
            code4 = '''import message as mes

print(mes.hello)
mes.print_message("Hello work")
'''
            self._verify_vm(code4, base_dir=tmpdir)

            # 5. `from message import print_message as display` and `from message import hello as welcome`
            #    plus local `def print_message` without conflict
            code5 = '''from message import print_message as display
from message import hello as welcome

def print_message(some_text):
    print(f"Text: {some_text}")

print(welcome)
display("Hello work")
print_message("Hello work")
'''
            self._verify_vm(code5, base_dir=tmpdir)

            # 6. `if __name__ == "__main__":` guard in `message.py` NOT executing when imported,
            #    while `if __name__ == "__main__":` in the main script DOES execute
            code6 = '''import message


def main():
    message.print_message("Hello work")


if __name__ == "__main__":
    main()
'''
            self._verify_vm(code6, base_dir=tmpdir)

            # Running message module directly as __main__ executes its own main()
            self._verify_vm(message_module_code, base_dir=tmpdir)

    def test_6_6_user_module_and_py_compile(self):
        """6.6: Custom `user` module and `py_compile.compile("user.py")`."""
        user_module_code = '''def printUser(username, userage):
    print(f"Name: {username}  Age:{userage}")
'''
        with tempfile.TemporaryDirectory() as tmpdir:
            for ext in (".py", ".tns"):
                with open(os.path.join(tmpdir, f"user{ext}"), "w", encoding="utf-8") as f:
                    f.write(user_module_code)

            code1 = '''import user
username = "Tom"
userage = 39

user.printUser(username, userage)
'''
            asm1 = self._verify_vm(code1, base_dir=tmpdir)
            self.assertIn("Tom", asm1)

            code2 = '''import py_compile

py_compile.compile("user.py")
print("py_compile ok")
'''
            asm2 = self._verify_vm(code2, base_dir=tmpdir)
            self.assertIn("py_compile ok", asm2)

    def test_6_1_random(self):
        """6.1: random.random, randint, randrange (1/2/3 args), shuffle, and choice."""
        code = '''import random

number = random.random()
print(number)
number = random.random() * 100
print(number)

number = random.randint(20, 35)
print(number)

number = random.randrange(10)
print(number)
number = random.randrange(2, 10)
print(number)
number = random.randrange(2, 10, 2)
print(number)

numbers = [1, 2, 3, 4, 5, 6, 7, 8]
random.shuffle(numbers)
print(numbers)
random_number = random.choice(numbers)
print(random_number)
'''
        asm = generate_asm(code)
        vm_out = X86AsmVM(asm).run().strip().splitlines()
        self.assertEqual(len(vm_out), 8)

        r_unit = float(vm_out[0])
        self.assertGreaterEqual(r_unit, 0.0)
        self.assertLessEqual(r_unit, 1.0)

        r_scaled = float(vm_out[1])
        self.assertGreaterEqual(r_scaled, 0.0)
        self.assertLessEqual(r_scaled, 100.0)

        r_int = int(vm_out[2])
        self.assertGreaterEqual(r_int, 20)
        self.assertLessEqual(r_int, 35)

        rr1 = int(vm_out[3])
        self.assertIn(rr1, range(10))

        rr2 = int(vm_out[4])
        self.assertIn(rr2, range(2, 10))

        rr3 = int(vm_out[5])
        self.assertIn(rr3, range(2, 10, 2))

        shuffled = py_ast.literal_eval(vm_out[6])
        self.assertEqual(sorted(shuffled), [1, 2, 3, 4, 5, 6, 7, 8])

        chosen = int(vm_out[7])
        self.assertIn(chosen, [1, 2, 3, 4, 5, 6, 7, 8])

        # Verify runtime randomness: multiple runs of the same compiled ASM produce varying outputs
        runs = [tuple(X86AsmVM(asm).run().strip().splitlines()) for _ in range(5)]
        self.assertGreater(len(set(runs)), 1, "Expected different random outputs across VM runs")

        # Verify multiple calls within the same program produce different values
        multi_code = '''import random
a = random.random()
b = random.random()
c = random.random()
print(a)
print(b)
print(c)
'''
        multi_asm = generate_asm(multi_code)
        multi_vals = [float(x) for x in X86AsmVM(multi_asm).run().strip().splitlines()]
        self.assertEqual(len(set(multi_vals)), 3, "Expected consecutive random.random() calls to produce distinct values")

    def test_6_9_secrets(self):
        """6.9: secrets.choice, randbelow, randbits, token_bytes, token_hex, token_urlsafe, and string constants."""
        # 1. Verify string module constants deterministically against Python
        const_code = '''import string

print(string.ascii_letters)
print(string.digits)
print(string.punctuation)
'''
        self._verify_vm(const_code)

        # 2. Password generation and token generation from 6.9.php
        code = '''import secrets
import string

characters = string.ascii_letters + string.digits
password1 = "".join(secrets.choice(characters) for i in range(8))
print(password1)

def generate_password_punct(length=8):
    chars = string.ascii_letters + string.digits + string.punctuation
    while True:
        pwd = "".join(secrets.choice(chars) for _ in range(length))
        if (any(c.islower() for c in pwd)
                and any(c.isupper() for c in pwd)
                and any(c.isdigit() for c in pwd)
                and any(c in string.punctuation for c in pwd)):
            return pwd

print(generate_password_punct())

def generate_password_digits(length=8):
    chars = string.ascii_letters + string.digits
    while True:
        pwd = "".join(secrets.choice(chars) for _ in range(length))
        if (any(c.islower() for c in pwd)
                and any(c.isupper() for c in pwd)
                and sum(c.isdigit() for c in pwd) >= 3):
            return pwd

print(generate_password_digits())

secure_number = secrets.randbelow(100)
print(secure_number)

bits_number = secrets.randbits(7)
print(bits_number)

token_default = secrets.token_bytes()
print(token_default)

token_10 = secrets.token_bytes(10)
print(token_10)

token_hex = secrets.token_hex(16)
print(token_hex)

url_token = secrets.token_urlsafe(16)
print(url_token)
'''
        asm = generate_asm(code)
        vm_out = X86AsmVM(asm).run().strip().splitlines()
        self.assertEqual(len(vm_out), 9)

        pwd1, pwd2, pwd3 = vm_out[0], vm_out[1], vm_out[2]
        alnum = set(string.ascii_letters + string.digits)
        all_chars = set(string.ascii_letters + string.digits + string.punctuation)

        self.assertEqual(len(pwd1), 8)
        self.assertTrue(all(c in alnum for c in pwd1))

        self.assertEqual(len(pwd2), 8)
        self.assertTrue(all(c in all_chars for c in pwd2))
        self.assertTrue(any(c.islower() for c in pwd2))
        self.assertTrue(any(c.isupper() for c in pwd2))
        self.assertTrue(any(c.isdigit() for c in pwd2))
        self.assertTrue(any(c in string.punctuation for c in pwd2))

        self.assertEqual(len(pwd3), 8)
        self.assertTrue(any(c.islower() for c in pwd3))
        self.assertTrue(any(c.isupper() for c in pwd3))
        self.assertGreaterEqual(sum(c.isdigit() for c in pwd3), 3)

        randbelow_val = int(vm_out[3])
        self.assertGreaterEqual(randbelow_val, 0)
        self.assertLess(randbelow_val, 100)

        randbits_val = int(vm_out[4])
        self.assertGreaterEqual(randbits_val, 0)
        self.assertLess(randbits_val, 128)

        self.assertTrue(vm_out[5].startswith("b'") or vm_out[5].startswith('b"'))
        self.assertTrue(vm_out[6].startswith("b'") or vm_out[6].startswith('b"'))

        hex_token = vm_out[7]
        self.assertEqual(len(hex_token), 32)
        self.assertTrue(all(c in "0123456789abcdefABCDEF" for c in hex_token))

        url_token = vm_out[8]
        self.assertGreaterEqual(len(url_token), 16)

        # Verify runtime randomness: multiple runs of the same compiled ASM produce different passwords and tokens
        runs_pwd1 = {X86AsmVM(asm).run().strip().splitlines()[0] for _ in range(5)}
        self.assertGreater(len(runs_pwd1), 1, "Expected different random passwords across VM runs")

        # Verify consecutive password generations in the same program produce distinct passwords
        multi_pwd_code = '''import secrets
import string

characters = string.ascii_letters + string.digits
p1 = "".join(secrets.choice(characters) for i in range(8))
p2 = "".join(secrets.choice(characters) for i in range(8))
c1 = secrets.choice(characters)
c2 = secrets.choice(characters)
c3 = secrets.choice(characters)
print(p1)
print(p2)
print(c1 + c2 + c3)
'''
        multi_pwd_asm = generate_asm(multi_pwd_code)
        multi_pwd_out = X86AsmVM(multi_pwd_asm).run().strip().splitlines()
        self.assertEqual(len(multi_pwd_out), 3)
        self.assertNotEqual(multi_pwd_out[0], multi_pwd_out[1])
        self.assertEqual(len(multi_pwd_out[2]), 3)
        self.assertTrue(all(ch in alnum for ch in multi_pwd_out[2]))

    def test_6_2_math(self):
        """6.2: math module functions, constants (pi, e), and builtins abs, min, max."""
        code = '''import math

n1 = math.pow(2, 3)
print(n1)

n2 = 2**3
print(n2)

print(math.sqrt(9))
print(math.ceil(4.56))
print(math.floor(4.56))
print(math.degrees(3.14159))
print(math.radians(180))
print(math.cos(math.radians(60)))
print(math.sin(math.radians(90)))
print(math.tan(math.radians(0)))
print(math.log(8, 2))
print(math.log10(100))

radius = 30
area = math.pi * math.pow(radius, 2)
print(area)

number = math.log(10, math.e)
print(number)

num1 = 3
num2 = 8
diff = abs(num1 - num2)
print(diff)

numbers = [54, 23, 1, 4, 657, 2, -3, 56, 24]
min_number = min(numbers)
max_number = max(numbers)
print("min:", min_number)
print("max:", max_number)
'''
        asm = self._verify_vm(code)
        self.assertIn("min:", asm)
        self.assertIn("max:", asm)

    def test_6_3_locale(self):
        """6.3: locale.setlocale, format_string (%f, %.2f, %d, %e), currency, and getlocale."""
        code = '''import locale

locale.setlocale(locale.LC_ALL, "de")

number = 12345.6789
formatted = locale.format_string("%f", number)
print(formatted)

formatted = locale.format_string("%.2f", number)
print(formatted)

formatted = locale.format_string("%d", number)
print(formatted)

formatted = locale.format_string("%e", number)
print(formatted)

money = 234.678
formatted = locale.currency(money)
print(formatted)

loc = locale.getlocale()
print(loc is not None)
'''
        asm = generate_asm(code)
        vm_out = X86AsmVM(asm).run().strip().splitlines()
        self.assertEqual(vm_out[0], "12345,678900")
        self.assertEqual(vm_out[1], "12345,68")
        self.assertEqual(vm_out[2], "12345")
        self.assertIn(vm_out[3], ("1,234568e+04", "1,234568e+004"))
        self.assertEqual(vm_out[4], "234,68 €")
        self.assertEqual(vm_out[5], "True")

    def test_6_4_decimal(self):
        """6.4: Decimal arithmetic, TypeError with float, and quantize rounding modes."""
        code = '''from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_DOWN, ROUND_05UP, ROUND_CEILING, ROUND_FLOOR

flt_number = 0.1 + 0.1 + 0.1
print(flt_number)

number = Decimal("0.1")
number = number + number + number
print(number)

number2 = Decimal("0.1")
number2 = number2 + 2
print(number2)

number3 = Decimal("0.10")
number3 = 3 * number3
print(number3)

try:
    bad = Decimal("0.1") + 0.1
except TypeError:
    print("Decimal float TypeError caught")

q1 = Decimal("0.444")
q1 = q1.quantize(Decimal("1.00"))
print(q1)

q2 = Decimal("0.555678")
print(q2.quantize(Decimal("1.00")))

q3 = Decimal("0.999")
print(q3.quantize(Decimal("1.00")))

n_even1 = Decimal("10.025")
print(n_even1.quantize(Decimal("1.00"), ROUND_HALF_EVEN))
n_even2 = Decimal("10.035")
print(n_even2.quantize(Decimal("1.00"), ROUND_HALF_EVEN))

n_down1 = Decimal("10.026")
print(n_down1.quantize(Decimal("1.00"), ROUND_HALF_DOWN))
n_down2 = Decimal("10.025")
print(n_down2.quantize(Decimal("1.00"), ROUND_HALF_DOWN))

n_05up1 = Decimal("10.005")
print(n_05up1.quantize(Decimal("1.00"), ROUND_05UP))
n_05up2 = Decimal("10.025")
print(n_05up2.quantize(Decimal("1.00"), ROUND_05UP))

n_ceil1 = Decimal("10.021")
print(n_ceil1.quantize(Decimal("1.00"), ROUND_CEILING))
n_ceil2 = Decimal("10.025")
print(n_ceil2.quantize(Decimal("1.00"), ROUND_CEILING))

n_floor1 = Decimal("10.021")
print(n_floor1.quantize(Decimal("1.00"), ROUND_FLOOR))
n_floor2 = Decimal("10.025")
print(n_floor2.quantize(Decimal("1.00"), ROUND_FLOOR))
'''
        asm = self._verify_vm(code)
        self.assertIn("Decimal float TypeError caught", asm)

    def test_6_5_dataclasses(self):
        """6.5: @dataclass generation of __init__, __repr__, __eq__, order, unsafe_hash, defaults, and methods."""
        # 1. Basic @dataclass (__init__, __repr__, __eq__)
        code1 = '''from dataclasses import dataclass

@dataclass
class Person:
    name: str
    age: int


tom = Person("Tom", 38)
print(f"Name: {tom.name}  Age: {tom.age}")

bob = Person("Bob", 42)
tomas = Person("Tom", 38)
print(tom == tomas)
print(tom == bob)
print(tom)
'''
        self._verify_vm(code1)

        # 2. @dataclass(unsafe_hash=True, order=True) with custom __repr__
        code2 = '''from dataclasses import dataclass

@dataclass(unsafe_hash=True, order=True)
class Person:
    name: str
    age: int
    def __repr__(self):
        return f"Person. Name: {self.name}  Age: {self.age}"


tom = Person("Tom", 38)
tomas = Person("Tom", 38)
bob = Person("Bob", 42)
print(tom.__hash__() == tomas.__hash__())
print(bob < tom)
print(tom)
'''
        self._verify_vm(code2)

        # Also verify direct `print(tom.__hash__())` outputs a valid integer in VM
        hash_code = '''from dataclasses import dataclass

@dataclass(unsafe_hash=True, order=True)
class Person:
    name: str
    age: int
    def __repr__(self):
        return f"Person. Name: {self.name}  Age: {self.age}"


tom = Person("Tom", 38)
print(tom.__hash__())
print(tom)
'''
        hash_out = X86AsmVM(generate_asm(hash_code)).run().strip().splitlines()
        self.assertEqual(len(hash_out), 2)
        self.assertIsInstance(int(hash_out[0]), int)
        self.assertEqual(hash_out[1], "Person. Name: Tom  Age: 38")

        # 3. Default field values and custom methods inside @dataclass
        code3 = '''from dataclasses import dataclass

@dataclass
class Person:
    name: str
    age: int = 18

    def say_hello(self):
        print(f"{self.name} says hello")


tom = Person("Tom", 38)
print(tom)

bob = Person("Bob")
print(bob)

tom.say_hello()
'''
        self._verify_vm(code3)

    def test_6_7_timeit(self):
        """6.7: timeit.timeit with lambda, statements, setup, and timeit.default_timer()."""
        code = '''import timeit

def sum_fn():
    result = 0
    for i in range(10000):
        result += i
    return result

execution_time = timeit.timeit(lambda: sum_fn(), number=100)
print("Время выполнения функции sum:", execution_time)

action1 = "10+12"
print(timeit.timeit(action1, number=1000))

action2 = "a=10; b=12; a+b"
print(timeit.timeit(action2, number=1000))

action3 = """
def sum_local():
    result = 0
    for n in range(100):
        result += n
    return result
"""
print(timeit.timeit(action3, number=1000))

my_action = "x + y"
my_setup = "x = 10; y = 20"
print(timeit.timeit(my_action, setup=my_setup, number=1000))

my_action2 = "sum_test()"
my_setup2 = "from test import sum_test"
print(timeit.timeit(my_action2, setup=my_setup2))

start = timeit.default_timer()
print("Start time:", start)
sum_fn()
print("Execution time:", timeit.default_timer() - start)
'''
        asm = generate_asm(code)
        vm_out = X86AsmVM(asm).run().strip().splitlines()
        self.assertEqual(len(vm_out), 8)
        self.assertTrue(vm_out[0].startswith("Время выполнения функции sum:"))
        self.assertGreaterEqual(float(vm_out[0].split(":")[-1].strip()), 0.0)
        self.assertGreaterEqual(float(vm_out[1]), 0.0)
        self.assertGreaterEqual(float(vm_out[2]), 0.0)
        self.assertGreaterEqual(float(vm_out[3]), 0.0)
        self.assertGreaterEqual(float(vm_out[4]), 0.0)
        self.assertGreaterEqual(float(vm_out[5]), 0.0)
        self.assertTrue(vm_out[6].startswith("Start time:"))
        self.assertTrue(vm_out[7].startswith("Execution time:"))
        self.assertGreaterEqual(float(vm_out[7].split(":")[-1].strip()), 0.0)

    def test_6_12_sched(self):
        """6.12: sched.scheduler with enter, priority ordering, repeating loop, and cancel."""
        # 1. Basic scheduler enter & run
        code1 = '''import sched
import time

def print_message():
    print("Hello METANIT.COM!")

s = sched.scheduler(time.time, time.sleep)
print("Начало планирования...")
s.enter(3, 1, print_message)
s.run()
print("Планирование завершено.")
'''
        self._verify_vm(code1)

        # 2. Priority ordering + time.strftime("%H:%M:%S", time.localtime()): (3, 1), then (5, 1) before (5, 2)
        code2 = '''import sched
import time

s = sched.scheduler(time.time, time.sleep)

def print_message(message):
    print(f"[{time.strftime("%H:%M:%S", time.localtime())}] - {message}")

print("Начало планирования...")
s.enter(3, 1, print_message, ("Первое сообщение (через 3 секунды)",))
s.enter(5, 1, print_message, ("Второе сообщение (через 5 секунд)",))
s.enter(5, 2, print_message, ("Третье сообщение (через 5 секунд, но с более низким приоритетом)",))
s.run()
print("Планирование завершено.")
'''
        self._verify_vm(code2)

        # 3. `while count:` loop executing 5 times
        code3 = '''import sched
import time

s = sched.scheduler(time.time, time.sleep)

def repeat_task():
    print("Hello METANIT.COM")

print("Начало повторяющейся задачи...")
count = 5
while count:
    s.enter(3, 1, repeat_task)
    s.run()
    count -= 1
'''
        self._verify_vm(code3)

        # 4. Canceling a scheduled event with `s.cancel(event_to_cancel)`
        code4 = '''import sched
import time

s = sched.scheduler(time.time, time.sleep)

def my_task():
    print("Эта задача будет отменена.")

def cancel_task(event):
    s.cancel(event)
    print("Задача успешно отменена.")

event_to_cancel = s.enter(5, 1, my_task)
s.enter(2, 1, cancel_task, (event_to_cancel,))
s.run()
'''
        asm4 = self._verify_vm(code4)
        self.assertIn("Задача успешно отменена.", asm4)

        # 5. time.localtime(), time.localtime(0), time.gmtime(0), struct_time attributes/indexing, time.strftime, time.asctime, time.ctime
        code5 = '''import time

print(time.localtime())
t = time.localtime()
print(t)
print(t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec, t.tm_wday, t.tm_yday, t.tm_isdst)
print(t[0], t[1], t[2], t[3], t[4], t[5])
print(time.localtime().tm_year, time.localtime()[1])
print(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()))
print(time.asctime(time.localtime()))

print(time.localtime(0))
print(time.gmtime(0))
t0 = time.localtime(0)
print(t0)
print(t0.tm_year, t0.tm_mon, t0.tm_mday, t0.tm_hour, t0.tm_min, t0.tm_sec, t0.tm_wday, t0.tm_yday, t0.tm_isdst)
print(t0[0], t0[1], t0[2], t0[3], t0[4], t0[5], t0[6], t0[7], t0[8])
print(time.localtime(0).tm_year, time.localtime(0).tm_hour, time.localtime(0)[3])
print(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(0)))
print(time.strftime("%Y-%m-%d %H:%M:%S", t0))
print(time.asctime(t0))
print(time.ctime(0))
print(time.localtime(1700000000))
'''
        self._verify_vm(code5)

        # 6. Runtime secs in a function (testing rtc_localtime_secs / rtc_gmtime_secs in x86 assembly)
        code6 = '''import time

def show_epoch(s):
    print(time.localtime(s))
    print(time.gmtime(s))

show_epoch(0)
show_epoch(3661)
'''
        self._verify_vm(code6)

        # 7. time.time() returns full Unix timestamp (e.g. 1700000000.xxxx) while time.time() - t returns elapsed diff
        code7 = '''import time

t = time.time()
print(t)
print(time.time())
print(f"TS={t}")
print(time.localtime(t))
print(time.ctime(t))
print(time.time() - t)
'''
        out7 = X86AsmVM(generate_asm(code7)).run().strip().splitlines()
        self.assertEqual(len(out7), 6)
        self.assertGreaterEqual(float(out7[0]), 1700000000.0)
        self.assertLess(float(out7[0]), 1700000010.0)
        self.assertGreaterEqual(float(out7[1]), float(out7[0]))
        self.assertTrue(out7[2].startswith("TS=1700000000."))
        self.assertIn("tm_year=2023", out7[3])
        self.assertEqual(out7[4], "Wed Nov 15 01:13:20 2023")
        self.assertGreater(float(out7[5]), 0.0)
        self.assertLess(float(out7[5]), 1.0)

        # 8. time.localtime(time.time() + 10800), gmtime, ctime, strftime, asctime, mktime with offsets
        code8 = '''import time

print(time.localtime(time.time() + 10800))
print(time.gmtime(time.time() + 10800))
print(time.ctime(time.time() + 10800))
print(time.localtime(time.time() + 86400))
t_shift = time.localtime(time.time() + 10800)
print(t_shift.tm_year, t_shift.tm_mon, t_shift.tm_mday, t_shift.tm_hour, t_shift.tm_min, t_shift.tm_sec)
print(t_shift[0], t_shift[3])
print(time.strftime("%Y-%m-%d %H:%M:%S", t_shift))
print(time.asctime(t_shift))
ts_plus = time.time() + 10800
print(ts_plus)
print(time.localtime(ts_plus))
'''
        out8 = X86AsmVM(generate_asm(code8)).run().strip().splitlines()
        self.assertEqual(len(out8), 10)
        self.assertEqual(
            out8[0],
            "time.struct_time(tm_year=2023, tm_mon=11, tm_mday=15, tm_hour=4, tm_min=13, tm_sec=20, tm_wday=2, tm_yday=319, tm_isdst=0)",
        )
        self.assertEqual(
            out8[1],
            "time.struct_time(tm_year=2023, tm_mon=11, tm_mday=15, tm_hour=1, tm_min=13, tm_sec=20, tm_wday=2, tm_yday=319, tm_isdst=0)",
        )
        self.assertEqual(out8[2], "Wed Nov 15 04:13:20 2023")
        self.assertEqual(
            out8[3],
            "time.struct_time(tm_year=2023, tm_mon=11, tm_mday=16, tm_hour=1, tm_min=13, tm_sec=20, tm_wday=3, tm_yday=320, tm_isdst=0)",
        )
        self.assertEqual(out8[4], "2023 11 15 4 13 20")
        self.assertEqual(out8[5], "2023 4")
        self.assertEqual(out8[6], "2023-11-15 04:13:20")
        self.assertEqual(out8[7], "Wed Nov 15 04:13:20 2023")
        self.assertGreaterEqual(float(out8[8]), 1700010800.0)
        self.assertLess(float(out8[8]), 1700010810.0)
        self.assertEqual(
            out8[9],
            "time.struct_time(tm_year=2023, tm_mon=11, tm_mday=15, tm_hour=4, tm_min=13, tm_sec=20, tm_wday=2, tm_yday=319, tm_isdst=0)",
        )

        # 9. int(time.time()), time.gmtime(), time.strptime, struct_time slicing, time.mktime, time.timezone
        code9 = '''import time

t_int = int(time.time())
print(t_int)
print(time.gmtime())
print(time.strptime("2026-11-05 15:40:00", "%Y-%m-%d %H:%M:%S"))
print(t_shift[:6])
print(time.mktime(time.localtime(0)))
print(time.timezone)
'''
        out9 = X86AsmVM(generate_asm(code8 + "\n" + code9)).run().strip().splitlines()[10:]
        self.assertEqual(len(out9), 6)
        self.assertEqual(out9[0], "1700000000")
        self.assertEqual(
            out9[1],
            "time.struct_time(tm_year=2023, tm_mon=11, tm_mday=14, tm_hour=22, tm_min=13, tm_sec=20, tm_wday=1, tm_yday=318, tm_isdst=0)",
        )
        self.assertEqual(
            out9[2],
            "time.struct_time(tm_year=2026, tm_mon=11, tm_mday=5, tm_hour=15, tm_min=40, tm_sec=0, tm_wday=3, tm_yday=309, tm_isdst=-1)",
        )
        self.assertEqual(out9[3], "(2023, 11, 15, 4, 13, 20)")
        self.assertEqual(out9[4], "0.0")
        self.assertEqual(out9[5], "-10800")

        code_shift = '''import time

print(time.strftime("%H:%M:%S", time.localtime(0) + 10800))
print(time.strftime("%H:%M:%S", time.gmtime(0) + 10800))
print(time.asctime(time.localtime(0) + 10800))
print(f"[{time.strftime("%H:%M:%S", time.localtime() + 10800)}] - Hello METANIT.COM")
'''
        asm_shift = generate_asm(code_shift)
        self.assertIn("call rtc_localtime_ts", asm_shift)
        self.assertIn("call rtc_strftime_fields", asm_shift)
        out_shift = X86AsmVM(asm_shift).run().strip().splitlines()
        self.assertEqual(out_shift[0], "06:00:00")
        self.assertEqual(out_shift[1], "03:00:00")
        self.assertEqual(out_shift[2], "Thu Jan  1 06:00:00 1970")
        self.assertTrue(out_shift[3].endswith("] - Hello METANIT.COM"))

    def test_end_to_end_nasm_compilation_chapter6(self):
        """Compile a full Chapter 6 program end-to-end into an x86 binary with NASM."""
        message_mod = '''hello = "Hello all"

def print_message(text):
    print(f"Message: {text}")

if __name__ == "__main__":
    print_message(hello)
'''
        main_code = '''import message
import math
from decimal import Decimal, ROUND_HALF_EVEN
from dataclasses import dataclass
import sched
import time

print(message.hello)
message.print_message("Hello work")

print(math.pow(2, 3), math.sqrt(9), math.ceil(4.56), math.floor(4.56))
print(abs(3 - 8), min([54, 23, -3, 56]), max([54, 23, -3, 56]))

d = Decimal("0.1") + Decimal("0.1") + Decimal("0.1")
print(d)
print(Decimal("10.025").quantize(Decimal("1.00"), ROUND_HALF_EVEN))

@dataclass
class Person:
    name: str
    age: int = 18

    def say_hello(self):
        print(f"{self.name} says hello")

tom = Person("Tom", 38)
bob = Person("Bob")
print(tom)
print(bob)
print(tom == Person("Tom", 38))
tom.say_hello()

s = sched.scheduler(time.time, time.sleep)
def task(msg):
    print(msg)

ev_cancel = s.enter(5, 1, task, ("Cancelled",))
s.enter(1, 1, lambda: s.cancel(ev_cancel))
s.enter(2, 1, task, ("Scheduled OK",))
s.run()
'''
        with tempfile.TemporaryDirectory() as tmpdir:
            for ext in (".py", ".tns"):
                with open(os.path.join(tmpdir, f"message{ext}"), "w", encoding="utf-8") as f:
                    f.write(message_mod)

            self._verify_vm(main_code, base_dir=tmpdir)

            src_path = os.path.join(tmpdir, "chapter6.tns")
            asm_path = os.path.join(tmpdir, "chapter6.asm")
            out_path = os.path.join(tmpdir, "chapter6.bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(main_code)
            compiler = TensorLangCompiler(opt_level=1)
            compiler.compile(src_path, output_asm=asm_path, output_bin=out_path, use_spinner=False)
            self.assertTrue(os.path.exists(out_path))
            self.assertGreater(os.path.getsize(out_path), 0)


if __name__ == "__main__":
    unittest.main()
