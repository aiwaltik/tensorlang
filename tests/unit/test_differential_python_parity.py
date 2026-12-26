# tests/unit/test_differential_python_parity.py
"""
End-to-end differential test suite verifying exact stdout parity between
host Python (`exec`) and the TensorLang compiler + x86 16-bit VM (`X86AsmVM`).
"""

import contextlib
import io
import textwrap
import pytest

from tensorlang.codegen import CodeGenerator
from tensorlang.frontend.parser import Parser
from tests.unit.x86_asm_vm import X86AsmVM


def run_cpython(source: str) -> str:
    code = textwrap.dedent(source).strip()
    buf = io.StringIO()
    ns = {"__builtins__": __builtins__, "__name__": "__main__"}
    with contextlib.redirect_stdout(buf):
        exec(code, ns, ns)
    return buf.getvalue()


def run_tensorlang(source: str, opt_level: int = 1) -> str:
    code = textwrap.dedent(source).strip()
    parser = Parser()
    ast = parser.parse(code.splitlines())
    codegen = CodeGenerator(opt_level=opt_level)
    codegen.global_attributes_map = parser.global_attributes_map
    asm_lines = codegen.generate(ast)
    return X86AsmVM("\n".join(asm_lines)).run()


def assert_differential_parity(source: str, opt_level: int = 1) -> None:
    cpython_output = run_cpython(source)
    tensorlang_output = run_tensorlang(source, opt_level=opt_level)
    assert tensorlang_output == cpython_output


class TestDifferentialPythonParity:
    def test_01_chained_comparisons(self) -> None:
        """1. Chained comparisons (`1 < x < 10`, `a == b < c`, four-way chains)."""
        assert_differential_parity(
            """
            for x in [0, 1, 5, 9, 10, 15]:
                if 1 < x < 10:
                    print("in", x)
                else:
                    print("out", x)

            a = 7
            b = 7
            c = 12
            d = 5
            if a == b < c:
                print("eq_lt_ok")
            if a == b < d:
                print("eq_lt_bad")
            else:
                print("eq_lt_ rejected")

            low = 10
            mid = 25
            high = 50
            if 0 <= low < mid and mid < high <= 100:
                print("four_way_ok")
            """
        )

    def test_02_diamond_inheritance_c3_mro(self) -> None:
        """2. Diamond inheritance C3 MRO (`class D(B, C)` where `B(A)` and `C(A)`)."""
        assert_differential_parity(
            """
            class A:
                def __init__(self, x):
                    self.x = x

                def who(self):
                    return 10

                def compute(self):
                    return self.x + 2

            class B(A):
                def compute(self):
                    return super().compute() * 3

            class C(A):
                def who(self):
                    return 30

                def compute(self):
                    return super().compute() + 100

            class D(B, C):
                def summary(self):
                    return self.who() + self.compute()

            obj = D(5)
            print(obj.who())
            print(obj.compute())
            print(obj.summary())
            """
        )

    def test_03_custom_len_and_call_dunders(self) -> None:
        """3. Custom `__len__` and `__call__` dunder methods on classes."""
        assert_differential_parity(
            """
            class LinearTransform:
                def __init__(self, scale, bias, count):
                    self.scale = scale
                    self.bias = bias
                    self.count = count

                def __len__(self):
                    return self.count

                def __call__(self, x, extra):
                    return self.scale * x + self.bias + extra

            fn_obj = LinearTransform(4, 10, 6)
            sz = len(fn_obj)
            r1 = fn_obj(3, 2)
            r2 = fn_obj(7, 5)
            print(sz, r1, r2)
            """
        )

    def test_04_stacked_decorators(self) -> None:
        """4. Stacked `@decorator` functions (`@d1` + `@d2`)."""
        assert_differential_parity(
            """
            def d1(fn):
                def wrapper(*args):
                    return fn(*args) * 10
                return wrapper

            def d2(fn):
                def wrapper(*args):
                    return fn(args[0]) + 5
                return wrapper

            @d1
            @d2
            def calc(n):
                return n * 3

            print(calc(2))
            print(calc(6))
            """
        )

    def test_05_runtime_reversed_loop(self) -> None:
        """5. Runtime `for x in reversed(arr):` loop."""
        assert_differential_parity(
            """
            nums = [11, 22, 33, 44, 55]
            acc = 0
            for x in reversed(nums):
                acc = acc * 2 + x
                print(x)
            print("acc:", acc)

            words = ["first", "second", "third"]
            for w in reversed(words):
                print(w)
            """
        )

    def test_06_nested_closures_nonlocal_and_lambda(self) -> None:
        """6. Nested closures with `nonlocal` state + `lambda`."""
        assert_differential_parity(
            """
            def make_accumulator(start, step):
                total = start
                def add_next(mult):
                    nonlocal total
                    total = total + step * mult
                    return total
                return add_next

            acc_fn = make_accumulator(100, 5)
            print(acc_fn(1))
            print(acc_fn(3))
            print(acc_fn(2))

            scale = lambda val, factor: val * factor + 1
            print(scale(4, 3))
            print(scale(4, 10))
            """
        )

    def test_07_varargs_and_kwargs_specialization(self) -> None:
        """7. `*args` and `**kwargs` specialization & loop unrolling."""
        assert_differential_parity(
            """
            def combine_scores(base, *scores):
                total = base
                for s in scores:
                    total += s
                return total

            print(combine_scores(100, 10, 20, 30))
            arr = [5, 15, 25]
            print(combine_scores(50, *arr))

            def show_config(title, *items, **options):
                print(title, len(items), len(options))
                for k, v in options.items():
                    print(k, v)

            show_config("run1", 1, 2, mode="fast", retries=3)
            cfg = {"host": "localhost", "port": "8080"}
            show_config("run2", **cfg)
            """
        )

    def test_08_multi_clause_comprehensions(self) -> None:
        """8. Multi-clause list, set, and dict comprehensions."""
        assert_differential_parity(
            """
            grid_products = [
                x * 10 + y
                for x in range(1, 4) if x != 2
                for y in range(1, 4) if (x + y) % 2 == 0
            ]
            print(grid_products)

            uniq_mods = set()
            uniq_mods = {n * n % 5 for n in range(1, 8) if n != 3}
            print(len(uniq_mods), 1 in uniq_mods, 4 in uniq_mods, 2 in uniq_mods)

            sq_map = {n: n * n for n in range(1, 6) if n % 2 == 1}
            for k in sq_map:
                print(k, sq_map[k])
            """
        )

    def test_09_starred_unpacking(self) -> None:
        """9. Starred unpacking `a, *b, c = ...`."""
        assert_differential_parity(
            """
            data = [10, 20, 30, 40, 50, 60]
            a, *b, c = data
            print(a, b, c)

            head, *rest = [7, 8, 9]
            *prefix, tail = [7, 8, 9]
            print(head, rest)
            print(prefix, tail)

            left = [1, 2]
            right = [3, 4]
            merged = [*left, 99, *right]
            print(merged)
            """
        )

    def test_10_dataclass_order_and_repr(self) -> None:
        """10. `@dataclass(order=True)` comparisons and `__repr__`."""
        assert_differential_parity(
            """
            from dataclasses import dataclass

            @dataclass(order=True)
            class Item:
                priority: int
                name: str = "task"

            i1 = Item(1, "alpha")
            i2 = Item(2, "beta")
            i3 = Item(1, "alpha")
            i4 = Item(3)

            print(i1)
            print(i4)
            print(i1 == i3)
            print(i1 == i2)
            print(i1 < i2)
            print(i2 > i1)
            """
        )

    def test_11_property_getter_setter_validation(self) -> None:
        """11. `@property` getter/setter validation."""
        assert_differential_parity(
            """
            class Account:
                def __init__(self, owner, balance):
                    self.__owner = owner
                    self.__balance = balance

                @property
                def owner(self):
                    return self.__owner

                @property
                def balance(self):
                    return self.__balance

                @balance.setter
                def balance(self, amount):
                    if 0 <= amount <= 10000:
                        self.__balance = amount
                    else:
                        print("Rejected:", amount)

            acc = Account("Alice", 500)
            print(acc.owner, acc.balance)
            acc.balance = 1200
            print(acc.balance)
            acc.balance = -50
            print(acc.balance)
            acc.balance = 25000
            print(acc.balance)
            """
        )

    def test_12_custom_exception_hierarchy_try_except_else_finally(self) -> None:
        """12. Custom exception hierarchy `try / except / else / finally`."""
        assert_differential_parity(
            """
            class BoundsError(Exception):
                def __init__(self, val, low, high):
                    self.val = val
                    self.low = low
                    self.high = high

                def __str__(self):
                    return f"Value {self.val} outside [{self.low}, {self.high}]"

            def check_val(v):
                try:
                    if 10 <= v <= 50:
                        pass
                    else:
                        raise BoundsError(v, 10, 50)
                except BoundsError as e:
                    print("Caught:", e)
                    print("Bounds:", e.low, e.high)
                else:
                    print("Valid:", v)
                finally:
                    print("Checked:", v)

            check_val(25)
            check_val(99)
            """
        )

    def test_13_decimal_exact_arithmetic_and_quantize(self) -> None:
        """13. `Decimal` exact arithmetic and `quantize`."""
        assert_differential_parity(
            """
            from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_DOWN, ROUND_CEILING, ROUND_FLOOR

            d1 = Decimal("0.1") + Decimal("0.1") + Decimal("0.1")
            d2 = Decimal("2.50") * 3
            print(d1)
            print(d2)

            v = Decimal("10.025")
            print(v.quantize(Decimal("1.00"), ROUND_HALF_EVEN))
            print(v.quantize(Decimal("1.00"), ROUND_HALF_DOWN))
            print(v.quantize(Decimal("1.00"), ROUND_CEILING))
            print(v.quantize(Decimal("1.00"), ROUND_FLOOR))
            """
        )

    def test_14_math_functions_and_numeric_builtins(self) -> None:
        """14. `math` functions (`hypot`, `copysign`, `gcd`, `lcm`, `factorial`) and `divmod`, `bin`, `hex`, `oct`."""
        assert_differential_parity(
            """
            import math

            print(int(math.hypot(3, 4)))
            print(int(math.hypot(5, 12)))
            print(int(math.copysign(15, -3)))
            print(int(math.copysign(-22, 8)))
            print(math.gcd(48, 18))
            print(math.lcm(12, 18))
            print(math.factorial(6))

            q, r = divmod(47, 8)
            print(q, r)
            print(bin(42), bin(-7))
            print(hex(255), hex(-32))
            print(oct(64), oct(-9))
            """
        )

    def test_15_string_methods_and_fstring_formatting(self) -> None:
        """15. String methods & f-string formatting."""
        assert_differential_parity(
            """
            raw = "  Hello, TensorLang World!  "
            clean = raw.strip()
            print(clean)
            print(clean.upper())
            print(clean.lower())
            print(clean.startswith("Hello"), clean.endswith("World!"))
            print(clean.find("TensorLang"), clean.count("l"))
            print(clean.replace("World", "VM"))

            parts = "alpha,beta,gamma".split(",")
            print(parts)
            joined = "-".join(parts)
            print(joined)

            user = "Alice"
            score = 98
            bonus = 7
            print(f"User={user} | Score={score} | Total={score + bonus}")
            """
        )

    def test_16_collections_dict_and_list_mutations_parity(self) -> None:
        """16. Dict assignment + `.get()` + list assignment/mutations differential parity."""
        assert_differential_parity(
            """
            people = ["Tom", "Sam", "Bob"]
            people[1] = "Mike"
            people.append("Alice")
            people.insert(1, "Kate")
            removed = people.pop(2)
            print(people, removed)

            scores = {"tom": 10, "bob": 20}
            print(scores.get("tom", 0), scores.get("missing", -1))
            scores["alice"] = 30
            scores["tom"] = 40
            print(scores.get("alice", 0), scores.get("tom", 0))
            """
        )
