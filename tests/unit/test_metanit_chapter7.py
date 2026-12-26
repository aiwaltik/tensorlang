import contextlib
import io
import os
import re
import tempfile
import unittest
import warnings
from typing import List, Optional

from tensorlang.codegen import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser import Parser
from tests.unit.x86_asm_vm import X86AsmVM


def generate_asm(code: str, opt_level: int = 1) -> str:
    parser = Parser()
    ast = parser.parse(code.splitlines())
    codegen = CodeGenerator(opt_level=opt_level)
    codegen.global_attributes_map = parser.global_attributes_map
    asm_lines = codegen.generate(ast)
    meta_strings = "; STRINGS: " + " | ".join(codegen.strings)
    meta_vars = "; VARS: " + " | ".join(codegen.variables.keys())
    return "\n".join(asm_lines + [meta_strings, meta_vars])


def _inject_vm_stdin(asm: str, inputs: List[str]) -> str:
    """Replaces read_char with an in-memory CP866 stream feeder so X86AsmVM can execute read_string."""
    stream_bytes: List[int] = []
    for line in inputs:
        stream_bytes.extend(line.encode("cp866"))
        stream_bytes.append(0x0D)
    stream_bytes.append(0x0D)
    stream_bytes.append(0x00)
    db_csv = ", ".join(str(b) for b in stream_bytes)

    stub = "\n".join([
        f"__vm_stdin_buf db {db_csv}",
        "__vm_stdin_ptr dw __vm_stdin_buf",
        "read_char:",
        "    push bx",
        "    mov bx, [__vm_stdin_ptr]",
        "    mov al, [bx]",
        "    cmp al, 0",
        "    je .eof_cr",
        "    inc word [__vm_stdin_ptr]",
        "    xor ah, ah",
        "    pop bx",
        "    ret",
        ".eof_cr:",
        "    mov al, 13",
        "    xor ah, ah",
        "    pop bx",
        "    ret",
    ])
    return asm + "\n" + stub


def run_python_code(code: str, inputs: Optional[List[str]] = None) -> str:
    buf = io.StringIO()
    it = iter(inputs or [])

    def _mock_input(prompt: str = "") -> str:
        if prompt:
            print(prompt, end="", file=buf)
        val = next(it, "")
        print(val, file=buf)
        return val

    ns = {"__builtins__": __builtins__, "__name__": "__main__", "input": _mock_input}
    with warnings.catch_warnings(), contextlib.redirect_stdout(buf):
        warnings.simplefilter("ignore", SyntaxWarning)
        exec(code, ns, ns)
    return buf.getvalue()


class TestMetanitChapter7(unittest.TestCase):
    """Comprehensive unit & VM tests for Metanit Python Chapter 7: Strings (5.1.php, 5.2.php, 5.3.php)."""

    def _verify_vm(
        self,
        code: str,
        opt_level: int = 1,
        inputs: Optional[List[str]] = None,
    ) -> str:
        asm = generate_asm(code, opt_level=opt_level)
        vm_asm = _inject_vm_stdin(asm, inputs) if inputs is not None else asm
        vm_out = X86AsmVM(vm_asm).run()
        py_out = run_python_code(code, inputs=inputs)
        self.assertEqual(vm_out.replace("\t", "    "), py_out.replace("\t", "    "))
        return asm

    # =========================================================================
    # 7.1. Работа со строками (5.1.php)
    # =========================================================================

    def test_7_1_quotes_and_multiline_strings(self):
        """7.1: Single/double quotes, parenthesized implicit concatenation, and triple-quoted multiline strings."""
        code = '''message = "Hello World!"
print(message)

name = 'Tom'
print(name)

text = ("Laudate omnes gentes laudate "
        "Magnificat in secula ")
print(text)

''' + "'''\nЭто комментарий\n'''\n" + '''text = \'\'\'Laudate omnes gentes laudate
Magnificat in secula
Et anima mea laudate
Magnificat in secula 
\'\'\'
print(text)

text2 = """First line
Second line"""
print(text2)
'''
        self._verify_vm(code)

    def test_7_1_escape_sequences_raw_strings_and_fstrings(self):
        """7.1: Escape sequences (\\n, \\t, \\", \\', \\\\), raw strings r"...", and basic f-strings."""
        code = r'''text = "Message:\n\"Hello World\""
print(text)

escaped_single = 'It\'s\ta\\test'
print(escaped_single)

path = "C:\python\name.txt"
print(path)

path = r"C:\python\name.txt"
print(path)

userName = "Tom"
userAge = 37
user = f"name: {userName}  age: {userAge}"
print(user)
'''
        self._verify_vm(code)

    def test_7_1_indexing_negative_indexing_and_errors(self):
        """7.1: String indexing, negative indexing, IndexError out of range, and TypeError on item assignment."""
        code = '''string = "hello world"
c0 = string[0]
print(c0)
c6 = string[6]
print(c6)

c1 = string[-1]
print(c1)
c5 = string[-5]
print(c5)

try:
    c11 = string[11]
    print(c11)
except IndexError as e:
    print("IndexError:", e)

try:
    c_neg = string[-12]
    print(c_neg)
except IndexError as e:
    print("IndexError neg:", e)
'''
        self._verify_vm(code)

        # Dynamic index out of bounds at runtime
        dyn_idx_code = '''s = "hello"
i = 0
while i < 5:
    print(s[i], end="")
    i += 1
print()
try:
    bad = s[i]
    print(bad)
except IndexError as e:
    print("Caught dynamic IndexError:", e)
'''
        self._verify_vm(dyn_idx_code, opt_level=0)

        # Immutable string item assignment raises TypeError: 'str' object does not support item assignment
        assign_code = '''string = "hello world"
try:
    string[1] = "R"
except TypeError as e:
    print("TypeError:", e)
'''
        try:
            asm_assign = generate_asm(assign_code)
            vm_out = X86AsmVM(asm_assign).run().strip()
            self.assertIn("'str' object does not support item assignment", vm_out)
        except TypeError as exc:
            self.assertIn("'str' object does not support item assignment", str(exc))

    def test_7_1_iteration_and_slicing(self):
        """7.1: Iterating over characters with for-loop and slicing string[:5], string[2:5], string[2:9:2], string[::-1]."""
        code = '''string = "hello world"
for char in string:
    print(char)

sub_string1 = string[:5]
print(sub_string1)

sub_string2 = string[2:5]
print(sub_string2)

sub_string3 = string[2:9:2]
print(sub_string3)

sub_rev = string[::-1]
print(sub_rev)

sub_tail = string[-5:]
print(sub_tail)
'''
        self._verify_vm(code)
        self._verify_vm(code, opt_level=0)

    def test_7_1_concatenation_repetition_and_str_conversion(self):
        """7.1: String concatenation (+), str(age), repetition ("a" * 3, "he" * 4, 3 * "a", dynamic s * n)."""
        code = '''name = "Tom"
surname = "Smith"
fullname = name + " " + surname
print(fullname)

name = "Tom"
age = 33
info = "Name: " + name + " Age: " + str(age)
print(info)

print("a" * 3)
print("he" * 4)
print(3 * "a")

s = "ab"
for n in range(1, 5):
    print(s * n, n * s)
'''
        self._verify_vm(code)
        self._verify_vm(code, opt_level=0)

    def test_7_1_lexicographical_comparison_ord_len_and_in(self):
        """7.1: Lexicographical comparison, case-insensitive comparison, ord(), len(), and in / not in (static & input)."""
        code = '''str1 = "1a"
str2 = "aa"
str3 = "Aa"
print(str1 > str2)
print(str2 > str3)
print("1a" < "2a")
print("aa" < "ba")
print("ba" < "ca")

str1 = "Tom"
str2 = "tom"
print(str1 == str2)
print(str1.lower() == str2.lower())
print(str1.upper() == str2.upper())

print(ord("A"))
string = "hello world"
length = len(string)
print(length)

text = "hello world"
exist = "hello" in text
print(exist)
exist = "sword" in text
print(exist)

print("hello" not in text)
print("sword" not in text)
'''
        self._verify_vm(code)
        self._verify_vm(code, opt_level=0)

        # Substring search with dynamic input()
        input_search_code = '''text = input("Enter text: ")
sub1 = input("Sub 1: ")
sub2 = input("Sub 2: ")
print(sub1 in text)
print(sub2 in text)
print(sub1 not in text)
print(sub2 not in text)
'''
        self._verify_vm(input_search_code, inputs=["hello world", "hello", "sword"])

    # =========================================================================
    # 7.2. Основные методы строк (5.2.php)
    # =========================================================================

    def test_7_2_character_predicates_and_input_isnumeric(self):
        """7.2: isalpha, islower, isupper, isdigit, isnumeric, isalnum, isspace on literals and dynamic input()."""
        code = '''print("abc".isalpha(), "abc1".isalpha(), "".isalpha())
print("abc".islower(), "Abc".islower(), "123a".islower(), "123".islower())
print("ABC".isupper(), "Abc".isupper(), "123A".isupper(), "123".isupper())
print("123".isdigit(), "12a".isdigit(), "".isdigit())
print("12345".isnumeric(), "12.3".isnumeric(), "abc".isnumeric())
print("abc123".isalnum(), "abc!".isalnum(), "".isalnum())
print("   ".isspace(), " \\t\\n".isspace(), " a ".isspace(), "".isspace())

samples = ["Hello", "hello", "HELLO", "12345", "hello123", "   ", "hello world"]
for s in samples:
    print(s.isalpha(), s.islower(), s.isupper(), s.isdigit(), s.isnumeric(), s.isalnum(), s.isspace())
'''
        self._verify_vm(code)
        self._verify_vm(code, opt_level=0)

        # Metanit 5.2.php exact input() + isnumeric() example
        metanit_input_code = '''string = input("Введите число: ")
if string.isnumeric():
    number = int(string)
    print(number)
else:
    print("Не число")
'''
        self._verify_vm(metanit_input_code, inputs=["425"])
        self._verify_vm(metanit_input_code, inputs=["abc"])

    def test_7_2_startswith_endswith_case_and_strip(self):
        """7.2: startswith, endswith, lower, upper, title, capitalize, swapcase, lstrip, rstrip, strip."""
        code = '''file_name = "hello.py"
starts_with_hello = file_name.startswith("hello")
ends_with_exe = file_name.endswith("exe")
print(starts_with_hello)
print(ends_with_exe)
print(file_name.endswith(".py"))

s = "hello world"
print(s.upper())
print("HELLO WORLD".lower())
print(s.title())
print(s.capitalize())
print("Hello World".swapcase())

string = "   hello  world!  "
print(string.lstrip())
print(string.rstrip())
string = string.strip()
print(string)
'''
        self._verify_vm(code)

        # Dynamic runtime variables
        dyn_code = '''words = ["  alpha beta  ", "  GAMMA delta  "]
for w in words:
    clean = w.strip()
    print(clean.startswith("alpha"), clean.endswith("delta"))
    print(clean.lower(), "|", clean.upper(), "|", clean.title(), "|", clean.capitalize(), "|", clean.swapcase())
    print(w.lstrip(), "|", w.rstrip())
'''
        self._verify_vm(dyn_code, opt_level=0)

    def test_7_2_padding_find_and_replace(self):
        """7.2: ljust, rjust, center, zfill, find (1/2/3 args), rfind, index, count, and replace (2/3 args)."""
        code = '''print("iPhone 7:", "52000".rjust(10))
print("Huawei P10:", "36000".rjust(10))
print("iPhone 7:".ljust(12) + "52000")
print("hello".center(11))
print("hello".center(10))
print("42".zfill(5))
print("-42".zfill(5))

welcome = "Hello world! Goodbye world!"
index = welcome.find("wor")
print(index)

index = welcome.find("wor", 10)
print(index)

index = welcome.find("wor", 10, 15)
print(index)

print(welcome.rfind("wor"))
print(welcome.index("wor"))
print(welcome.count("wor"))
print(welcome.count("o"))

phone = "+1-234-567-89-10"
edited_phone = phone.replace("-", " ")
print(edited_phone)

edited_phone = phone.replace("-", "")
print(edited_phone)

edited_phone = phone.replace("-", "", 1)
print(edited_phone)
'''
        self._verify_vm(code)
        self._verify_vm(code, opt_level=0)

    def test_7_2_split_partition_and_join(self):
        """7.2: split(), split(delim), split(delim, maxsplit), partition(delim), and join(list / str)."""
        code = '''text = "Это был огромный, в два обхвата дуб, с обломанными ветвями и с обломанной корой"
splitted_text = text.split()
print(splitted_text)
print(splitted_text[6])

splitted_text = text.split(",")
print(splitted_text)
print(splitted_text[1])

splitted_text = text.split(" ", 5)
print(splitted_text)
print(splitted_text[5])

text_parts = text.partition("дуб")
print(text_parts)

text_parts2 = text.partition("огромный")
print(text_parts2)

text_parts_missing = text.partition("береза")
print(text_parts_missing)

words = ["Let", "me", "speak", "from", "my", "heart", "in", "English"]
sentence = " ".join(words)
print(sentence)

sentence = " | ".join(words)
print(sentence)

word = "hello"
joined_word = "|".join(word)
print(joined_word)
'''
        self._verify_vm(code)

        # Dynamic runtime join and split
        dyn_join_code = '''items = []
items.append("one")
items.append("two")
items.append("three")
sep = " - "
res = sep.join(items)
print(res)
parts = res.split(" - ")
print(parts)
w = "abc"
w += "de"
print(":".join(w))
'''
        self._verify_vm(dyn_join_code, opt_level=0)

    # =========================================================================
    # 7.3. Форматирование (5.3.php)
    # =========================================================================

    def test_7_3_format_named_positional_and_placeholders(self):
        """7.3: .format() with keyword args, positional args, and {:s}, {:d}, {:,d}, {:.2f}, {:10.2f}, {:8d}."""
        code = '''first_name = "Tom"
text = f"Hello, {first_name}."
print(text)

name = "Bob"
age = 23
info = f"Name: {name}\t Age: {age}"
print(info)

text = "Hello, {first_name}.".format(first_name="Tom")
print(text)

info = "Name: {name}\t Age: {age}".format(name="Bob", age=23)
print(info)

info = "Name: {0}\t Age: {1}".format("Bob", 23)
print(info)

text = "Hello, {0} {0} {0}.".format("Tom")
print(text)

welcome = "Hello {:s}"
name = "Tom"
formatted_welcome = welcome.format(name)
print(formatted_welcome)

source = "{:d} символов"
number = 5
target = source.format(number)
print(target)

source = "{:,d} символов"
print(source.format(5000))

n = 5000
source = f"{n:,d} символов"
print(source)

number = 23.8589578
print("{:.2f}".format(number))
print("{:.3f}".format(number))
print("{:.4f}".format(number))
print("{:,.2f}".format(10001.23554))

print("{:10.2f}".format(23.8589578))
print("{:8d}".format(25))

n1 = 23.8589578
print(f"{n1:10.2f}")
n2 = 25
print(f"{n2:8d}")
'''
        self._verify_vm(code)

    def test_7_3_percent_scientific_printf_and_alignment(self):
        """7.3: Percentages (.12345, :%, :.0%, :.1%), scientific (:e, :.0e, :.1e), % operator, and string alignment/truncation."""
        code = '''number = .12345
print("{:%}".format(number))
print("{:.0%}".format(number))
print("{:.1%}".format(number))

print(f"{number:%}")
print(f"{number:.0%}")
print(f"{number:.1%}")

number = 12345.6789
print("{:e}".format(number))
print("{:.0e}".format(number))
print("{:.1e}".format(number))

print(f"{number:e}")
print(f"{number:.0e}")
print(f"{number:.1e}")

info = "Имя: %s \t Возраст: %d" % ("Tom", 35)
print(info)

number = 23.8589578
print("%0.2f  - %e" % (number, number))

str = "Hello World"
print(f"{str:>16}!")
print(f"{str:<16}!")
print(f"{str:^16}!")
print(f"{str:.16}!")
print(f"{str:.5}!")
'''
        self._verify_vm(code)

    def test_7_3_dynamic_runtime_formatting(self):
        """7.3: Dynamic runtime formatting with variables modified in loops and read from input()."""
        code = '''s = input("Введите слово: ")
print(f"{s:>10}!")
print(f"{s:<10}!")
print(f"{s:^10}!")
print(f"{s:.4}!")

total = 1000
for i in range(1, 4):
    total += i * 1500
    val = total + 0.5
    print(f"step={i} total={total:,d} padded={total:8d} flt={val:.2f}")
'''
        self._verify_vm(code, opt_level=0, inputs=["Python"])

    def test_end_to_end_nasm_compilation_chapter7(self):
        """Compile a full Chapter 7 program end-to-end into an x86 binary with NASM."""
        code = r'''text = ("Laudate omnes gentes laudate "
        "Magnificat in secula ")
print(text)

raw_path = r"C:\python\name.txt"
print(raw_path)

s = "hello world"
print(s[0], s[6], s[-1], s[-5])
print(s[:5], s[2:5], s[2:9:2], s[::-1])
print("a" * 3, "he" * 4)
print(ord("A"), len(s))
print("hello" in s, "sword" not in s)

phone = "+1-234-567-89-10"
print(phone.replace("-", " "))
print(phone.replace("-", "", 1))

words = ["Let", "me", "speak", "from", "my", "heart", "in", "English"]
print(" ".join(words))
print("|".join("hello"))

n1 = 23.8589578
n2 = 25
print(f"{n1:10.2f}")
print(f"{n2:8d}")

label = "Hello World"
print(f"{label:>16}!")
print(f"{label:<16}!")
print(f"{label:^16}!")
print(f"{label:.5}!")
'''
        self._verify_vm(code)
        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = os.path.join(tmpdir, "chapter7.tns")
            asm_path = os.path.join(tmpdir, "chapter7.asm")
            out_path = os.path.join(tmpdir, "chapter7.bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(code)
            compiler = TensorLangCompiler(opt_level=1)
            compiler.compile(src_path, output_asm=asm_path, output_bin=out_path, use_spinner=False)
            self.assertTrue(os.path.exists(out_path))
            self.assertGreater(os.path.getsize(out_path), 0)

    def test_ide_string_methods_docs_and_diagnostics(self):
        """Verify all 34 Chapter 7 string methods are documented in Web IDE and VS Code extension."""
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        web_preview_path = os.path.join(root_dir, "tensorlang", "web_preview.py")
        ext_js_path = os.path.join(root_dir, "tensorlang-support", "extension.js")

        with open(web_preview_path, "r", encoding="utf-8") as f:
            web_content = f.read()
        with open(ext_js_path, "r", encoding="utf-8") as f:
            ext_content = f.read()

        methods = [
            "isalpha", "islower", "isupper", "isdigit", "isnumeric", "isalnum", "isspace",
            "startswith", "endswith", "lower", "upper", "title", "capitalize", "swapcase",
            "lstrip", "rstrip", "strip", "ljust", "rjust", "center", "zfill",
            "find", "rfind", "index", "rindex", "count", "replace",
            "split", "rsplit", "splitlines", "partition", "rpartition", "join", "format",
        ]
        for m in methods:
            self.assertIn(f'"{m}":', web_content, f"Missing {m} in web_preview.py STATIC_DOCS")
            self.assertIn(f'"str.{m}":', web_content, f"Missing str.{m} in web_preview.py STATIC_DOCS")
            self.assertIn(f'"{m}":', ext_content, f"Missing {m} in extension.js STATIC_DOCS")
            self.assertIn(f'"str.{m}":', ext_content, f"Missing str.{m} in extension.js STATIC_DOCS")
            self.assertIn(f"name: '{m}'", web_content, f"Missing {m} in web_preview.py STRING_AND_OBJECT_METHODS")
            self.assertIn(f"name: '{m}'", ext_content, f"Missing {m} in extension.js STRING_AND_OBJECT_METHODS")


if __name__ == "__main__":
    unittest.main()
