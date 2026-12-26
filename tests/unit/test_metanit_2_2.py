# tests/unit/test_metanit_2_2.py
import unittest
import os
import shutil
from tensorlang.frontend.parser import Parser
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.ast import Variable, AssignmentStatement, BooleanLiteral, FloatLiteral, ComplexLiteral, FString

class TestMetanit22(unittest.TestCase):
    """
    Тестирование функционала из статьи Metanit Python 2.2:
    'Переменные и типы данных'
    (https://metanit.com/python/tutorial/2.2.php)
    """

    def setUp(self):
        self.parser = Parser()

    def test_variables_naming_and_reassignment(self):
        # Определение переменных: camelCase, underscore notation, регистрозависимость
        code = [
            'name = "Tom"',
            'userName = "Tom"',
            'user_name = "Tom"',
            'Name = "Bob"',
            'print(name)',
            'name = "Bob"',
            'print(name)'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 7)
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("call print_string", asm)

    def test_booleans(self):
        # Логические значения: True, False
        code = [
            'isMarried = False',
            'print(isMarried)',
            'isAlive = True',
            'print(isAlive)'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("bool_true", asm)
        self.assertIn("call print_string", asm)

    def test_integers(self):
        # Десятичные, двоичные, восьмеричные, шестнадцатеричные
        code = [
            'age = 21',
            'print("Возраст:", age)',
            'count = 15',
            'print("Количество:", count)',
            'a = 0b11',
            'b = 0b1011',
            'c = 0b100001',
            'print(a)',
            'print(b)',
            'print(c)',
            'oct1 = 0o7',
            'oct2 = 0o11',
            'oct3 = 0o17',
            'hex1 = 0x0A',
            'hex2 = 0xFF',
            'hex3 = 0xA1'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("call print_number", asm)

    def test_floats(self):
        # Дробные числа: с точкой и в экспоненциальной записи
        code = [
            'height = 1.68',
            'pi = 3.14',
            'weight = 68.',
            'print(height)',
            'print(pi)',
            'print(weight)',
            'x1 = 3.9e3',
            'print(x1)',
            'x2 = 3.9e-3',
            'print(x2)'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("call float_print", asm)

    def test_complex_numbers(self):
        # Комплексные числа: 1+2j
        code = [
            'complexNumber = 1+2j',
            'print(complexNumber)'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        codegen.generate(prog)
        self.assertIn("(1+2j)", codegen.data_gen.string_pool)

    def test_complex_mandelbrot_iteration(self):
        from tests.unit.x86_asm_vm import X86AsmVM
        code = [
            'z = 0',
            'c = 0.5 + 0.5j',
            'for i in range(20):',
            '    z = z**2 + c',
            '    print(z)',
            '    if abs(z) > 2:',
            '        print("Escaped", i)',
            '        break'
        ]
        prog = self.parser.parse(code)
        asm = "\n".join(CodeGenerator().generate(prog))
        vm = X86AsmVM(asm)
        out = vm.run().strip().splitlines()
        self.assertEqual(out[:4], [
            "(0.5+0.5j)",
            "(0.5+1j)",
            "(-0.25+1.5j)",
            "(-1.6875-0.25j)"
        ])
        self.assertEqual(out[-1], "Escaped 4")

        fn_code = [
            'def is_mandelbrot(c):',
            '    z = 0',
            '    for i in range(20):',
            '        z = z ** 2 + c',
            '        if abs(z) > 2:',
            '            return False',
            '    return True',
            '',
            'print(is_mandelbrot(0.5))',
            'print(is_mandelbrot(-0.5 + 0.5j))'
        ]
        prog2 = self.parser.parse(fn_code)
        asm2 = "\n".join(CodeGenerator().generate(prog2))
        vm2 = X86AsmVM(asm2)
        out2 = vm2.run().strip().splitlines()
        self.assertEqual(out2, ["False", "True"])

    def test_complex_builtin(self):
        from tests.unit.x86_asm_vm import X86AsmVM
        code = [
            'print(complex())',
            'print(complex(3))',
            'print(complex(-0.5, 0.5))',
            'print(complex("1+2j"))',
            'a = 3',
            'b = 4',
            'z = complex(a, b)',
            'print(z, abs(z), type(z), str(z))',
            'z2 = complex(z, complex(1, 2))',
            'print(z2)'
        ]
        prog = self.parser.parse(code)
        asm = "\n".join(CodeGenerator().generate(prog))
        vm = X86AsmVM(asm)
        out = vm.run().strip().splitlines()
        self.assertEqual(out, [
            "0j",
            "(3+0j)",
            "(-0.5+0.5j)",
            "(1+2j)",
            "(3+4j) 5.0 <class 'complex'> (3+4j)",
            "(1+5j)"
        ])

    def test_strings_single_and_double_quotes(self):
        # Одинарные и двойные кавычки
        code = [
            'message = "Hello World!"',
            'print(message)',
            "name = 'Tom'",
            'print(name)'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("call print_string", asm)

    def test_parenthesized_string_concatenation(self):
        # Разбиение строки на части в круглых скобках
        code = [
            'text = ("Laudate omnes gentes laudate "',
            '        "Magnificat in secula ")',
            'print(text)'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 2)
        codegen = CodeGenerator()
        codegen.generate(prog)
        found = any(b"Laudate omnes gentes laudate Magnificat in secula " in bytes(b_list)
                    for _, (_, b_list) in codegen.data_gen.string_pool.items())
        self.assertTrue(found)

    def test_triple_quotes_multiline_strings_and_comments(self):
        # Тройные кавычки: комментарии и многострочные строки
        code = [
            "'''",
            "Это комментарий",
            "'''",
            "text = '''Laudate omnes gentes laudate",
            "Magnificat in secula",
            "Et anima mea laudate",
            "Magnificat in secula",
            "'''",
            "print(text)"
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 2)
        codegen = CodeGenerator()
        codegen.generate(prog)
        found = any(b"Laudate omnes gentes laudate" in bytes(b_list) and b"Magnificat in secula" in bytes(b_list)
                    for _, (_, b_list) in codegen.data_gen.string_pool.items())
        self.assertTrue(found)

    def test_string_escapes_and_raw_strings(self):
        # Escape-последовательности и сырые строки r"..."
        code = [
            r'text = "Message:\n\"Hello World\""',
            'print(text)',
            r'path = r"C:\python\name.txt"',
            'print(path)'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        codegen.generate(prog)
        found_raw = False
        for _, (_, b_list) in codegen.data_gen.string_pool.items():
            b = bytes(b_list)
            if b"C:\\python\\name.txt" in b:
                found_raw = True
                self.assertNotIn(0x0A, b)
        self.assertTrue(found_raw, "Сырая строка r'...' должна сохранять обратные слеши и не превращать \\n в перенос строки")

    def test_f_strings(self):
        # Вставка значений в строку (f-строки)
        code = [
            'userName = "Tom"',
            'userAge = 37',
            'user = f"name: {userName}  age: {userAge}"',
            'print(user)'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("copy_string_to_di", asm)
        self.assertIn("call print_string", asm)

    def test_dynamic_typing_reassignment(self):
        # Динамическая типизация: изменение типа переменной во время выполнения
        code = [
            'userId = "abc"',
            'print(userId)',
            'userId = 234',
            'print(userId)'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("call print_string", asm)
        self.assertIn("call print_number", asm)

    def test_type_function(self):
        # Встроенная функция type()
        code = [
            'userId = "abc"',
            'print(type(userId))',
            'userId = 234',
            'print(type(userId))',
            'flag = True',
            'print(type(flag))',
            'flt = 3.14',
            'print(type(flt))',
            'cplx = 1+2j',
            'print(type(cplx))'
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator()
        codegen.generate(prog)
        pool_bytes = [bytes(b_list) for _, (_, b_list) in codegen.data_gen.string_pool.items()]
        self.assertTrue(any(b"<class 'str'>" in b for b in pool_bytes))
        self.assertTrue(any(b"<class 'int'>" in b for b in pool_bytes))
        self.assertTrue(any(b"<class 'bool'>" in b for b in pool_bytes))
        self.assertTrue(any(b"<class 'float'>" in b for b in pool_bytes))
        self.assertTrue(any(b"<class 'complex'>" in b for b in pool_bytes))

    def test_full_compiler_pipeline(self):
        # Полная компиляция программы со всеми возможностями статьи 2.2 в бинарный файл
        compiler = TensorLangCompiler(opt_level=1)
        os.makedirs("build/test_bin", exist_ok=True)
        os.makedirs("build/test_asm", exist_ok=True)

        test_src = "build/test_metanit_2_2.tns"
        with open(test_src, "w", encoding="utf-8") as f:
            f.write(
                'userName = "Tom"\n'
                'userAge = 21\n'
                'isAlive = True\n'
                'height = 1.68\n'
                'num_bin = 0b1011\n'
                'path = r"C:\\python\\name.txt"\n'
                'print("User:", userName)\n'
                'print(type(userName))\n'
                'print("Age:", userAge)\n'
                'print(type(userAge))\n'
                'print("Alive:", isAlive)\n'
                'print(type(isAlive))\n'
                'print("Height:", height)\n'
                'print(type(height))\n'
                'print("Bin:", num_bin)\n'
                'print("Path:", path)\n'
            )

        asm_out = "build/test_asm/test_metanit_2_2.asm"
        bin_out = "build/test_bin/test_metanit_2_2.bin"
        compiler.compile(test_src, output_asm=asm_out, output_bin=bin_out, is_kernel=False)

        self.assertTrue(os.path.exists(bin_out))
        self.assertGreater(os.path.getsize(bin_out), 0)

        if os.path.exists(test_src):
            os.remove(test_src)

    def test_variable_j_and_string_dot_concat_regression(self):
        # Регрессионный тест: переменная j не должна распознаваться как комплексное число 1j
        from tensorlang.ast import Variable, Expression
        code = [
            'j = 0',
            'while j < 5:',
            '    j = j + 1'
        ]
        prog = self.parser.parse(code)
        self.assertIsInstance(prog.statements[0].variable, Variable)
        self.assertEqual(prog.statements[0].variable.name, 'j')
        self.assertEqual(prog.statements[1].condition.left.name, 'j')

        # Регрессионный тест: конкатенация со строкой с точкой не должна быть AttributeAccess
        code2 = [
            'cmd_upper = "TEST"',
            'cmd_exec = cmd_upper + ".BIN"'
        ]
        prog2 = self.parser.parse(code2)
        assign_val = prog2.statements[1].value
        self.assertIsInstance(assign_val, Expression)
        self.assertEqual(assign_val.operator, '+')
        self.assertEqual(assign_val.left.name, 'cmd_upper')
        self.assertEqual(assign_val.right, '.BIN')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree("build/test_asm", ignore_errors=True)
        shutil.rmtree("build/test_bin", ignore_errors=True)

if __name__ == '__main__':
    unittest.main()
