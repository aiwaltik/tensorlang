import contextlib
import io
import os
import re
import tempfile
import unittest

from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser import Parser
from tensorlang.codegen import CodeGenerator
from tests.unit.x86_asm_vm import X86AsmVM


def generate_asm(code: str, opt_level: int = 1) -> str:
    parser = Parser()
    ast = parser.parse(code.splitlines())
    codegen = CodeGenerator(opt_level=opt_level)
    asm_lines = codegen.generate(ast)
    meta_strings = "; STRINGS: " + " | ".join(codegen.strings)
    meta_vars = "; VARS: " + " | ".join(codegen.variables.keys())
    return "\n".join(asm_lines + [meta_strings, meta_vars])


def _norm_iter_addrs(s: str) -> str:
    return re.sub(
        r'<(zip|filter|map|enumerate) object at 0x[0-9a-fA-F]+>',
        r'<\1 object at 0xADDR>',
        s,
    )


def run_python_code(code: str) -> str:
    buf = io.StringIO()
    ns = {'__builtins__': __builtins__}
    with contextlib.redirect_stdout(buf):
        exec(code, ns, ns)
    return buf.getvalue()


class TestMetanitChapter5(unittest.TestCase):
    """Comprehensive tests for Metanit Python Chapter 5: Lists, Tuples, Ranges, Dicts, Sets, Comprehensions, Packing/Unpacking, *args/**kwargs, and zip (5.1 - 5.9)."""

    def _verify_vm(self, code: str) -> str:
        asm = generate_asm(code)
        vm_out = X86AsmVM(asm).run()
        py_out = run_python_code(code)
        self.assertEqual(_norm_iter_addrs(vm_out), _norm_iter_addrs(py_out))
        return asm

    def test_5_1_lists(self):
        # 1. List creation, indexing, negative indexing, mutation, repetition, list("Hello"), IndexError in try...except
        code1 = '''numbers = [1, 2, 3, 4, 5]
people = ["Tom", "Sam", "Bob"]
letters = list("Hello")
six_fives = [5] * 6
print(numbers[0])
print(people[-1])
people[1] = "Mike"
print(people[1])
print(len(letters))
print(len(six_fives))

try:
    bad = people[10]
except IndexError:
    print("IndexError caught")
'''
        asm1 = self._verify_vm(code1)
        self.assertIn("Mike", asm1)
        self.assertIn("IndexError caught", asm1)
        # Verify string array item assignment (people[1] = "Mike") writes to var_1 + 2 + bx without swapped stack registers
        self.assertIn("    mov di, var_1\n    add di, 2\n    add di, bx\n    mov si, str_", asm1)

        # 2. Unpacking, iteration (for & while), equality == / !=, slicing
        code2 = '''people = ["Tom", "Bob", "Sam"]
tom, bob, sam = people
print(tom, bob, sam)

for person in people:
    print(person)

i = 0
while i < len(people):
    print(people[i])
    i += 1

nums1 = [1, 2, 3]
nums2 = [1, 2, 3]
nums3 = [1, 2, 4]
print(nums1 == nums2)
print(nums1 != nums3)

slice_people = ["Tom", "Bob", "Alice", "Sam", "Tim", "Bill"]
print(slice_people[:3])
print(slice_people[1:3])
print(slice_people[1:6:2])
print(slice_people[:-1])
'''
        asm2 = self._verify_vm(code2)
        self.assertIn("Tom", asm2)
        self.assertIn("Alice", asm2)

        # 3. List methods: append, insert, extend, remove (+ ValueError when missing), clear, index, pop, count, sort (reverse=True, key=str.lower), reverse, copy
        code3 = '''people = ["Tom", "Bob"]
people.append("Alice")
people.insert(1, "Bill")
people.extend(["Mike", "Sam"])
idx = people.index("Tom")
print(idx)
popped = people.pop(1)
last = people.pop()
print(popped, last)
cnt = people.count("Tom")
print(cnt)
people.remove("Bob")

try:
    people.remove("NonExistent")
except ValueError:
    print("ValueError on remove caught")

people.reverse()
people_copy = people.copy()
people.sort()
people.sort(reverse=True)
mixed = ["Tom", "bob", "alice", "Sam"]
mixed.sort(key=str.lower)
print(mixed)
people.clear()
print(len(people), len(people_copy))
'''
        asm3 = self._verify_vm(code3)
        self.assertIn("ValueError on remove caught", asm3)

        # 4. Builtins: len, min, max, sum, sorted, in / not in, del people[1], del people[:3], del people[1:], slice assignment nums[1:4] = [11, 22], + concatenation, nested lists
        code4 = '''numbers = [9, 21, 12, 1, 3, 15, 18]
print(len(numbers))
print(min(numbers))
print(max(numbers))
print(sum(numbers))
sorted_nums = sorted(numbers)
print(sorted_nums)

people = ["Tom", "Bob", "Alice", "Sam", "Bill", "Kate", "Mike"]
if "Alice" in people:
    print("Alice is in people")
if "Max" not in people:
    print("Max is not in people")

del people[1]
print(people)
del people[:3]
print(people)
del people[1:]
print(people)

nums = [10, 20, 30, 40, 50]
nums[1:4] = [11, 22]
print(nums)

combined = ["Tom", "Bob"] + ["Alice", "Sam"]
print(combined)

matrix = [["Tom", 29], ["Alice", 33], ["Bob", 27]]
print(matrix[0][0], matrix[0][1])
matrix[0][1] = 30
print(matrix[0][1])
'''
        asm4 = self._verify_vm(code4)
        self.assertIn("Alice is in people", asm4)
        self.assertIn("Max is not in people", asm4)

    def test_5_2_tuples(self):
        code = '''tom = ("Tom", 23)
bob = "Bob", 37
single = ("Alice",)
from_list = tuple([1, 2, 3, 2])
print(len(tom))
print(tom[0], tom[-1])
print(from_list[1:3])

name, age = bob
print(name, age)
print("Tom" in tom)
print("Sam" not in tom)
print(from_list.index(2))
print(from_list.count(2))

def get_user():
    r_name = "Tom"
    r_age = 22
    r_company = "Google"
    return r_name, r_age, r_company

u_name, u_age, u_comp = get_user()
print(u_name, u_age, u_comp)

def print_person(p_name, p_age):
    print(p_name, p_age)

print_person(*tom)

try:
    tom[0] = "Sam"
except TypeError:
    print("Tuple TypeError caught")
'''
        asm = self._verify_vm(code)
        self.assertIn("Google", asm)
        self.assertIn("Tuple TypeError caught", asm)

    def test_5_3_ranges(self):
        code = '''r1 = list(range(5))
r2 = list(range(1, 5))
r3 = list(range(1, 10, 2))
r4 = tuple(range(5, 0, -1))
print(r1)
print(r2)
print(r3)
print(r4)

r = range(1, 10, 2)
print(len(r))
print(3 in r)
print(4 not in r)
print(r[0], r[-1])
print(range(5) == range(0, 5, 1))
'''
        asm = self._verify_vm(code)
        self.assertIn("r1", asm)
        self.assertIn("r4", asm)

    def test_5_4_dicts(self):
        code = '''users_int = {1: "Tom", 2: "Bob", 3: "Bill"}
user = {"name": "Tom", "age": 37}
users_kw = dict(tom="Tom", bob="Bob")
users_pairs = dict([("a", 1), ("b", 2)])

print(users_int[1])
users_int[1] = "Alice"
users_int[4] = "Sam"
print(users_int[1], users_int[4])

try:
    missing = user["company"]
except KeyError:
    print("Dict KeyError caught")

print("name" in user)
print("company" not in user)
print(user.get("name"))
print(user.get("company", "Undefined"))

del users_int[2]
popped_val = users_int.pop(3)
default_pop = users_int.pop(99, "NoUser")
print(popped_val, default_pop)

u_copy = users_kw.copy()
u_copy.update({"sam": "Sam"})
users_pairs.clear()
print(len(users_pairs), len(u_copy))

for k in u_copy:
    print(k, u_copy[k])

for k in u_copy.keys():
    print(k)

for v in u_copy.values():
    print(v)

for k, v in u_copy.items():
    print(k, v)

complex_users = {
    "tom": {"phone": "+12345", "email": "tom@gmail.com"},
    "bob": {"phone": "+67890", "email": "bob@gmail.com"}
}
print(complex_users["tom"]["email"])
complex_users["tom"]["email"] = "tom_new@gmail.com"
print(complex_users["tom"]["email"])
'''
        asm = self._verify_vm(code)
        self.assertIn("Dict KeyError caught", asm)
        self.assertIn("Undefined", asm)
        self.assertIn("tom_new@gmail.com", asm)

    def test_5_5_sets(self):
        code = '''users = {"Tom", "Bob", "Alice", "Tom"}
empty_set = set()
num_set = set([1, 2, 2, 3])
print(len(users), len(empty_set), len(num_set))

users.add("Sam")
users.discard("UndefinedUser")
users.remove("Bob")

try:
    users.remove("NonExistentUser")
except KeyError:
    print("Set KeyError caught")

users_copy = users.copy()
empty_set.clear()
print("Tom" in users)
print("Bob" not in users)

s1 = {"Tom", "Bob", "Alice"}
s2 = {"Sam", "Kate", "Bob"}
u1 = s1.union(s2)
u2 = s1 | s2
i1 = s1.intersection(s2)
i2 = s1 & s2
d1 = s1.difference(s2)
d2 = s1 - s2
sym1 = s1.symmetric_difference(s2)
sym2 = s1 ^ s2
print(len(u1), len(u2), len(i1), len(i2), len(d1), len(d2), len(sym1), len(sym2))

s_mut1 = {"Tom", "Bob", "Alice"}
s_mut1.intersection_update(s2)
print(len(s_mut1))

s_mut2 = {"Tom", "Bob", "Alice"}
s_mut2.difference_update(s2)
print(len(s_mut2))

sub = {"Tom", "Bob"}
sup = {"Tom", "Bob", "Alice"}
print(sub.issubset(sup), sub <= sup, sub < sup)
print(sup.issuperset(sub), sup >= sub, sup > sub)

frozen = frozenset({"Tom", "Bob", "Alice"})
print(len(frozen), "Tom" in frozen)
'''
        asm = self._verify_vm(code)
        self.assertIn("Set KeyError caught", asm)

    def test_5_6_list_comprehensions(self):
        code = '''numbers = [-3, -2, -1, 0, 1, 2, 3]
squares = [n * n for n in numbers]
evens = [n for n in range(10) if n % 2 == 0]
cond_list = [n * 2 if n > 0 else n for n in numbers]
d = {"a": 1, "b": 2, "c": 3}
keys_list = [k for k in d]
pairs = [n * m for n in range(1, 4) for m in range(1, 4)]
print(squares)
print(evens)
print(cond_list)
print(keys_list)
print(pairs)
'''
        asm = self._verify_vm(code)
        self.assertIn("squares", asm)
        self.assertIn("evens", asm)
        self.assertIn("pairs", asm)

    def test_5_7_packing_and_unpacking(self):
        code = '''packed = "Tom", 22, "Google"
x, y, z = packed
print(x, y, z)

r_a, r_b, r_c = range(1, 4)
print(r_a, r_b, r_c)

d = {"k1": 10, "k2": 20}
dk1, dk2 = d
print(dk1, dk2)

people = [("Tom", 38), ("Bob", 31), ("Sam", 42)]
for name, age in people:
    print(name, age)

names = ["Tom", "Bob", "Alice"]
for idx, val in enumerate(names):
    print(idx, val)

first_v, _, third_v = (10, 20, 30)
print(first_v, third_v)

head, *tail = [1, 2, 3, 4, 5]
*init_part, last_el = [1, 2, 3, 4, 5]
first_el, *middle_part, end_el = [1, 2, 3, 4, 5]
print(head, tail)
print(init_part, last_el)
print(first_el, middle_part, end_el)

nums1 = [1, 2, 3]
nums2 = [4, 5, 6]
combined_list = [*nums1, *nums2]
t1 = (1, 2)
t2 = (3, 4)
combined_tuple = (*t1, *t2)
d1 = {"a": 1, "b": 2}
d2 = {"c": 3, "d": 4}
combined_dict = {**d1, **d2}
print(combined_list, combined_tuple, len(combined_dict))
'''
        asm = self._verify_vm(code)
        self.assertIn("Google", asm)
        self.assertIn("combined_list", asm)

    def test_5_8_args_and_kwargs(self):
        code = '''def sum_all(*params):
    res = 0
    for n in params:
        res += n
    return res

print(sum_all(1, 2, 3, 4))
nums = [10, 20, 30]
print(sum_all(*nums))

def print_info(**kwargs):
    for k, v in kwargs.items():
        print(k, v)

print_info(name="Tom", age=38)
user_data = {"name": "Bob", "company": "Microsoft"}
print_info(**user_data)

def full_func(first, *args, **kwargs):
    print(first, len(args), len(kwargs))

full_func(100, 1, 2, 3, a=10, b=20)
'''
        asm = self._verify_vm(code)
        self.assertIn("Microsoft", asm)

    def test_5_9_zip(self):
        code = '''names = ["Tom", "Bob", "Alice"]
ages = [38, 31, 25]

users = zip(names, ages)
print(users)
for user in users:
    print(user)

for n, a in zip(names, ages):
    print(n, a)

zipped_list = list(zip(names, ages))
zipped_dict = dict(zip(names, ages))
print(len(zipped_list), len(zipped_dict))

pairs = [("Tom", 38), ("Bob", 31), ("Alice", 25)]
unz_names, unz_ages = zip(*pairs)
print(unz_names, unz_ages)
'''
        asm = self._verify_vm(code)
        self.assertIn("<zip object at ", asm)
        self.assertIn(".hex_addr_loop_", asm)
        self.assertNotIn("0x7c2307627c40", asm)
        self.assertIn("zipped_list", asm)
        self.assertIn("unz_names", asm)

    def test_5_1_filter_and_map_functions(self):
        """5.1: filter() and map() with named functions, lambdas, and objects."""
        code = '''numbers = [-5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5]

def condition(number): return number > 1

result = filter(condition, numbers)
for n in result: print(n, end=" ")
print()

result2 = filter(lambda n: n > 1, numbers)
for n in result2: print(n, end=" ")
print()

nums = [1, 2, 3, 4, 5]
def square(number): return number * number
for n in map(square, nums): print(n, end=" ")
print()

for n in map(lambda n: n * n, nums): print(n, end=" ")
print()
'''
        self._verify_vm(code)

    def test_5_1_filter_and_map_with_objects(self):
        """5.1: filter() and map() over a list of class instances."""
        code = '''class Person:
    def __init__(self, name, age):
        self.name = name
        self.age = age

people = [Person("Tom", 38), Person("Kate", 31), Person("Bob", 42),
          Person("Alice", 34), Person("Sam", 25)]

view = filter(lambda p: p.age > 33, people)
for person in view:
    print(f"Name: {person.name} Age: {person.age}")

names_view = map(lambda p: p.name, people)
for person in names_view:
    print(person)
'''
        self._verify_vm(code)

    def test_5_1_nested_list_mutations_and_lambda_fact(self):
        """5.1: Dynamic list() creation, nested append/pop, and recursive lambda factorial."""
        code = '''people = [
    ["Tom", 29],
    ["Alice", 33],
    ["Bob", 27]
]

person = list()
person.append("Bill")
person.append(41)
people.append(person)
print(people[-1])

people[-1].append("+79876543210")
print(people[-1])

people[-1].pop()
print(people[-1])

people.pop(-1)
print(people)

people[0] = ["Sam", 18]
print(people)

fact = lambda n: [1, 0][n > 1] or fact(n - 1) * n
print(fact(4))

super_fact = lambda n: [1, 0][n > 1] or super_fact(n - 1) * n
print(super_fact(5))
'''
        self._verify_vm(code)

    def test_5_3_5_4_5_6_5_9_additional_snippets(self):
        """5.3, 5.4, 5.6, 5.9: f-string dict lookup, nested dict.get, empty set(), zip with range."""
        code = '''users = {
    "+11111111": "Tom",
    "+33333333": "Bob",
    "+55555555": "Alice"
}
for key in users:
    print(f"Phone: {key}  User: {users[key]} ")

nested_users = {
    "Tom": {
        "phone": "+971478745",
        "email": "tom12@gmail.com"
    },
    "Bob": {
        "phone": "+876390444",
        "email": "bob@gmail.com",
        "skype": "bob123"
    }
}
tom_skype = nested_users["Tom"].get("skype", "Undefined")
print(tom_skype)

s_users = set()
s_users.add("Sam")
print(s_users)

dictionary = {"red": "красный", "blue": "синий", "green": "зеленый"}
words = [f"{key}: {dictionary[key]}" for key in dictionary if len(key) > 3]
print(words)

numbers = range(1, 4)
letters = ["a", "b", "c"]
result = list(zip(numbers, letters))
print(result)
'''
        self._verify_vm(code)

    def test_end_to_end_nasm_compilation_chapter5(self):
        """Compile a comprehensive Chapter 5 program end-to-end into an x86 binary with NASM."""
        code = '''people = ["Tom", "Bob", "Alice"]
people.append("Sam")
people.insert(1, "Bill")
people.remove("Bob")
print(people[:3])
print(len(people), "Alice" in people)

numbers = [9, 21, 12, 1, 3, 15, 18]
print(min(numbers), max(numbers), sum(numbers))
print(sorted(numbers))

tom = ("Tom", 23)
name, age = tom
print(name, age)

r = range(1, 10, 2)
print(list(r), len(r), 3 in r)

users = {"tom": "Tom", "bob": "Bob"}
users["alice"] = "Alice"
print(users.get("tom"), users.get("missing", "Default"))
for k, v in users.items():
    print(k, v)

s1 = {"Tom", "Bob", "Alice"}
s2 = {"Sam", "Bob"}
print(len(s1 | s2), len(s1 & s2), len(s1 - s2), len(s1 ^ s2))

squares = [n * n for n in range(6) if n % 2 == 0]
print(squares)

head, *tail = [1, 2, 3, 4, 5]
print(head, tail)

def calc_sum(*args):
    return sum(args)

print(calc_sum(1, 2, 3, 4))

names = ["Tom", "Bob"]
ages = [38, 31]
for n, a in zip(names, ages):
    print(n, a)
'''
        self._verify_vm(code)
        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = os.path.join(tmpdir, "chapter5.tns")
            asm_path = os.path.join(tmpdir, "chapter5.asm")
            out_path = os.path.join(tmpdir, "chapter5.bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(code)
            compiler = TensorLangCompiler(opt_level=1)
            compiler.compile(src_path, output_asm=asm_path, output_bin=out_path)
            self.assertTrue(os.path.exists(out_path))
            self.assertGreater(os.path.getsize(out_path), 0)


if __name__ == "__main__":
    unittest.main()
