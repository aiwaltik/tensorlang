# tests/unit/test_metanit_2_14.py
import unittest
import os
import shutil
from tensorlang.frontend.parser import Parser
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.ast import (
    AssignmentStatement, FunctionCall, KeywordArgument, FString, Variable
)


class TestMetanit214(unittest.TestCase):
    """
    Тестирование функционала из статьи Metanit Python 2.14:
    'Консольный ввод и вывод'
    (https://metanit.com/python/tutorial/2.14.php)
    """

    def setUp(self):
        self.parser = Parser()

    def test_print_single_argument(self):
        # Вывод на консоль одиночной строки: print("Hello METANIT.COM")
        code = [
            'print("Hello METANIT.COM")'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 1)
        stmt = prog.statements[0]
        self.assertIsInstance(stmt, FunctionCall)
        self.assertEqual(stmt.function, "print")
        self.assertEqual(stmt.args, ["Hello METANIT.COM"])

        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("call print_string", asm)
        self.assertIn("call print_newline", asm)

    def test_print_sequential_default_newlines(self):
        # Несколько последовательных вызовов print() с переносом на новую строку по умолчанию
        code = [
            'print("Hello World")',
            'print("Hello METANIT.COM")',
            'print("Hello Python")'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 3)
        for stmt in prog.statements:
            self.assertIsInstance(stmt, FunctionCall)
            self.assertEqual(stmt.function, "print")

        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertEqual(asm.count("call print_newline"), 3)

    def test_print_end_single_space(self):
        # Параметр end=" " (одиночный пробел)
        code = [
            'print("Hello World", end=" ")',
            'print("Hello METANIT.COM", end=" ")',
            'print("Hello Python")'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(prog.statements[0].args[1], KeywordArgument(name="end", value=" "))
        self.assertEqual(prog.statements[1].args[1], KeywordArgument(name="end", value=" "))

        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        # Первые два вызова print не делают перенос строки, только третий делает call print_newline
        self.assertEqual(asm.count("call print_newline"), 1)
        # Строка " " (db 32, 0) выводится через print_string
        self.assertIn("db 32, 0", asm)

    def test_print_end_multi_character_string(self):
        # Параметр end=" and " (несколько символов)
        code = [
            'print("Hello World", end=" and ")',
            'print("Hello METANIT.COM", end=" and ")',
            'print("Hello Python")'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(prog.statements[0].args[1], KeywordArgument(name="end", value=" and "))
        self.assertEqual(prog.statements[1].args[1], KeywordArgument(name="end", value=" and "))

        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        # " and " -> db 32, 97, 110, 100, 32, 0
        self.assertIn("db 32, 97, 110, 100, 32, 0", asm)
        self.assertEqual(asm.count("call print_newline"), 1)

    def test_print_end_with_spaces_and_variable(self):
        # Синтаксис print(значение, end = конечные_символы) с пробелами вокруг '=' и переменной в end
        code = [
            'end_chars = " and "',
            'print("Hello World", end = end_chars)',
            'print("Hello METANIT.COM", end = " | ")',
            'print("Hello Python", end = "")'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 4)
        self.assertEqual(prog.statements[1].args[1], KeywordArgument(name="end", value=Variable("end_chars")))
        self.assertEqual(prog.statements[2].args[1], KeywordArgument(name="end", value=" | "))
        self.assertEqual(prog.statements[3].args[1], KeywordArgument(name="end", value=""))

        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("mov si, var_0", asm)
        # Ни один из вызовов не должен делать перенос строки
        self.assertEqual(asm.count("call print_newline"), 0)

    def test_console_input_single(self):
        # Консольный ввод: name = input("Введите свое имя: ") + print(f"Ваше имя: {name}")
        code = [
            'name = input("Введите свое имя: ")',
            'print(f"Ваше имя: {name}")'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 2)
        self.assertIsInstance(prog.statements[0], AssignmentStatement)
        self.assertIsInstance(prog.statements[0].value, FunctionCall)
        self.assertEqual(prog.statements[0].value.function, "input")
        self.assertEqual(self.parser.variable_types.get("name"), "string")

        stmt2 = prog.statements[1]
        self.assertIsInstance(stmt2, FunctionCall)
        self.assertEqual(stmt2.function, "print")
        self.assertIsInstance(stmt2.args[0], FString)

        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("call read_string", asm)
        self.assertIn("mov si, var_0", asm)

    def test_console_input_multiple_and_fstring(self):
        # Ввод нескольких значений и вывод через f-строку:
        # name = input("Your name: ")
        # age = input("Your age: ")
        # print(f"Name: {name}  Age: {age}")
        code = [
            'name = input("Your name: ")',
            'age = input("Your age: ")',
            'print(f"Name: {name}  Age: {age}")'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 3)
        self.assertEqual(self.parser.variable_types.get("name"), "string")
        self.assertEqual(self.parser.variable_types.get("age"), "string")

        fstr = prog.statements[2].args[0]
        self.assertIsInstance(fstr, FString)
        self.assertEqual(len(fstr.parts), 4)
        self.assertEqual(fstr.parts[0], "Name: ")
        self.assertEqual(fstr.parts[1], Variable("name"))
        self.assertEqual(fstr.parts[2], "  Age: ")
        self.assertEqual(fstr.parts[3], Variable("age"))

        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertEqual(asm.count("call read_string"), 2)
        self.assertIn("mov si, var_0", asm)
        self.assertIn("mov si, var_1", asm)

    def test_input_return_type_is_str(self):
        # Все введенные через input() значения рассматриваются как значения типа str (<class 'str'>)
        code = [
            'name = input("Your name: ")',
            'age = input("Your age: ")',
            'print(type(name))',
            'print(type(age))',
            'print(type(input("Enter number: ")))'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        # "<class 'str'>" -> db 60, 99, 108, 97, 115, 115, 32, 39, 115, 116, 114, 39, 62, 0
        expected_bytes = ", ".join(str(ord(c)) for c in "<class 'str'>") + ", 0"
        self.assertIn(expected_bytes, asm)
        self.assertEqual(asm.count("call read_string"), 3)

    def test_input_edge_cases_and_fstring_assignment(self):
        # Дополнительные сценарии: input() без аргументов, input(var), присваивание f-строки переменной,
        # вызов input() внутри f-строки и конкатенация f-строк
        code = [
            'prompt = "Your name: "',
            'name = input(prompt)',
            'age = input()',
            'msg = f"Name: {name}  Age: {age}"',
            'print(msg)',
            'print(f"Direct: {input(\'City: \')}")',
            'combined = f"A: {name}" + f" B: {age}"',
            'print(combined)'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(self.parser.variable_types.get("msg"), "string")
        self.assertEqual(self.parser.variable_types.get("combined"), "string")
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertEqual(asm.count("call read_string"), 3)

    def test_full_metanit_2_14_pipeline_compilation(self):
        # Полный интеграционный тест всех примеров из статьи Metanit 2.14 через TensorLangCompiler (включая NASM)
        source = '''
# 1. Вывод на консоль
print("Hello METANIT.COM")

print("Hello World")
print("Hello METANIT.COM")
print("Hello Python")

# 2. Параметр end=" "
print("Hello World", end=" ")
print("Hello METANIT.COM", end=" ")
print("Hello Python")

# 3. Параметр end=" and "
print("Hello World", end=" and ")
print("Hello METANIT.COM", end=" and ")
print("Hello Python")

# 4. Консольный ввод input()
name = input("Введите свое имя: ")
print(f"Ваше имя: {name}")

# 5. Ввод нескольких значений и f-строка
name = input("Your name: ")
age = input("Your age: ")
print(f"Name: {name}  Age: {age}")
print(type(name))
print(type(age))
'''
        test_file = "tests/unit/_tmp_metanit_2_14.tns"
        out_bin = "tests/unit/_tmp_metanit_2_14.bin"
        out_asm = "tests/unit/_tmp_metanit_2_14.asm"
        try:
            with open(test_file, "w", encoding="utf-8") as f:
                f.write(source)
            compiler = TensorLangCompiler(opt_level=2)
            has_nasm = shutil.which("nasm") is not None
            compiler.compile(
                source_file=test_file,
                output_asm=out_asm,
                output_bin=out_bin if has_nasm else None,
                debug=False
            )
            self.assertTrue(os.path.exists(out_asm))
            if has_nasm:
                self.assertTrue(os.path.exists(out_bin))
                self.assertGreater(os.path.getsize(out_bin), 0)
        finally:
            for p in (test_file, out_bin, out_asm):
                if os.path.exists(p):
                    os.remove(p)


if __name__ == '__main__':
    unittest.main()
