import os
import tempfile
import unittest
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser import Parser
from tensorlang.codegen import CodeGenerator


def generate_asm(code: str, opt_level: int = 1) -> str:
    parser = Parser()
    ast = parser.parse(code.splitlines())
    codegen = CodeGenerator(opt_level=opt_level)
    asm_lines = codegen.generate(ast)
    meta_strings = "; STRINGS: " + " | ".join(codegen.strings)
    meta_vars = "; VARS: " + " | ".join(codegen.variables.keys())
    return "\n".join(asm_lines + [meta_strings, meta_vars])


class TestMetanitChapter4(unittest.TestCase):
    """Comprehensive tests for all Metanit Python Chapter 4 Exception Handling articles (4.1 - 4.3)."""

    def test_4_1_try_except_finally_else(self):
        # 1. Bare try...except with int("hello")
        code1 = '''try:
    number = int("hello")
    print("Введенное число:", number)
except:
    print("Преобразование прошло неудачно")
print("Завершение программы")
'''
        asm1 = generate_asm(code1)
        self.assertIn("Преобразование прошло неудачно", asm1)
        self.assertIn("Завершение программы", asm1)
        self.assertIn("raise_dispatch", asm1)

        # 2. try...except...finally
        code2 = '''try:
    number = int("42")
    print("Введенное число:", number)
except:
    print("Преобразование прошло неудачно")
finally:
    print("Блок try завершил выполнение")
print("Завершение программы")
'''
        asm2 = generate_asm(code2)
        self.assertIn("Блок try завершил выполнение", asm2)

        # 3. try...except...else...finally
        code3 = '''try:
    number = int("100")
except:
    print("Ошибка")
else:
    print("Исключений не возникло:", number)
finally:
    print("Finally выполнен")
'''
        asm3 = generate_asm(code3)
        self.assertIn("Исключений не возникло:", asm3)
        self.assertIn("Finally выполнен", asm3)

        # 4. try...finally without except
        code4 = '''try:
    print("Работа в блоке try")
finally:
    print("Очистка ресурсов в finally")
'''
        asm4 = generate_asm(code4)
        self.assertIn("Очистка ресурсов в finally", asm4)

    def test_4_2_except_types_tuples_and_as_e(self):
        # 1. Multiple except blocks: ValueError, ZeroDivisionError, Exception
        code1 = '''try:
    number1 = int("2")
    number2 = int("0")
    print("Результат деления:", number1 / number2)
except ValueError:
    print("Преобразование прошло неудачно")
except ZeroDivisionError:
    print("Попытка деления числа на ноль")
except BaseException:
    print("Общее исключение")
print("Завершение программы")
'''
        asm1 = generate_asm(code1)
        self.assertIn("Преобразование прошло неудачно", asm1)
        self.assertIn("Попытка деления числа на ноль", asm1)
        self.assertIn("Общее исключение", asm1)

        # 2. Catching a tuple of exception types: except (ValueError, ZeroDivisionError)
        code2 = '''try:
    number1 = int("abc")
    number2 = int("0")
    print("Результат деления:", number1 / number2)
except (ValueError, ZeroDivisionError):
    print("Попытка деления числа на ноль или некорректный ввод")
print("Завершение программы")
'''
        asm2 = generate_asm(code2)
        self.assertIn("Попытка деления числа на ноль или некорректный ввод", asm2)

        # 3. Getting exception info via `as e`: except ValueError as e:
        code3 = '''try:
    number = int("hello")
    print("Введенное число:", number)
except ValueError as e:
    print("Сведения об исключении:", e)
print("Завершение программы")
'''
        asm3 = generate_asm(code3)
        self.assertIn("Сведения об исключении:", asm3)
        self.assertIn("invalid literal for int() with base 10", asm3)

        # 4. Hierarchy catching: ArithmeticError catches ZeroDivisionError, LookupError catches IndexError/KeyError
        code4 = '''try:
    arr = [10, 20, 30]
    x = arr[5]
except LookupError as e:
    print("LookupError:", e)

try:
    z = 10 // 0
except ArithmeticError as e:
    print("ArithmeticError:", e)
'''
        asm4 = generate_asm(code4)
        self.assertIn("LookupError:", asm4)
        self.assertIn("ArithmeticError:", asm4)

    def test_4_3_raise_and_custom_exceptions(self):
        # 1. Raising built-in Exception inside try...except
        code1 = '''try:
    age = -10
    if age < 1 or age > 110:
        raise Exception("Некорректный возраст")
    print("Возраст:", age)
except Exception as e:
    print(e)
print("Завершение программы")
'''
        asm1 = generate_asm(code1)
        self.assertIn("Некорректный возраст", asm1)

        # 2. Custom exception class with super().__init__ (Metanit 4.3 PersonAgeException v1)
        code2 = '''class PersonAgeException(Exception):
    def __init__(self, age, minage, maxage):
        self.age = age
        self.minage = minage
        self.maxage = maxage

    def __str__(self):
        return f"Недопустимое значение: {self.age}. " \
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
'''
        asm2 = generate_asm(code2)
        self.assertIn("Недопустимое значение:", asm2)
        self.assertIn("Недопустимый возраст:", asm2)
        self.assertIn("user_func_PersonAgeException___str__", asm2)

        # 3. Custom exception class calling super().__init__ without custom __str__
        code3 = '''class CustomError(Exception):
    def __init__(self, msg):
        super().__init__(msg)

try:
    raise CustomError("Ошибка в модуле")
except CustomError as e:
    print("Перехвачено:", e)
'''
        asm3 = generate_asm(code3)
        self.assertIn("Ошибка в модуле", asm3)
        self.assertIn("Перехвачено:", asm3)

        # 4. Re-raising with bare `raise`
        code4 = '''try:
    try:
        raise ValueError("Внутренняя ошибка")
    except ValueError as e:
        print("Логирование:", e)
        raise
except ValueError as e2:
    print("Внешний перехват:", e2)
'''
        asm4 = generate_asm(code4)
        self.assertIn("Внутренняя ошибка", asm4)
        self.assertIn("Внешний перехват:", asm4)

    def test_end_to_end_nasm_compilation_chapter4(self):
        code = '''class PersonAgeException(Exception):
    def __init__(self, age, minage, maxage):
        self.age = age
        self.minage = minage
        self.maxage = maxage

    def __str__(self):
        return f"Недопустимое значение: {self.age}. " \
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
    s = "hello"
    n = int(s)
except ValueError as e:
    print("ValueError:", e)
finally:
    print("Finally 1")

try:
    a = 10
    b = 0
    print(a / b)
except (ValueError, ZeroDivisionError) as e:
    print("Math/Value error:", e)

try:
    tom = Person("Tom", 37)
    tom.display_info()
    bob = Person("Bob", -23)
    bob.display_info()
except PersonAgeException as e:
    print(e)
    print(e.age, e.minage, e.maxage)
finally:
    print("Программа завершена")
'''
        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = os.path.join(tmpdir, "chapter4.tns")
            asm_path = os.path.join(tmpdir, "chapter4.asm")
            out_path = os.path.join(tmpdir, "chapter4.bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(code)
            compiler = TensorLangCompiler(opt_level=1)
            compiler.compile(src_path, output_asm=asm_path, output_bin=out_path)
            self.assertTrue(os.path.exists(out_path))
            self.assertGreater(os.path.getsize(out_path), 0)

    def test_uncaught_int_input_raises_value_error(self):
        code = '''string = input("Введите число: ")
number = int(string)
print(number)
'''
        asm = generate_asm(code)
        self.assertIn("call string_to_int", asm)
        self.assertIn("call raise_dispatch", asm)
        self.assertIn("ValueError: ", asm)
        self.assertIn("invalid literal for int() with base 10", asm)
        self.assertIn("mov [exc_initial_sp], sp", asm)


if __name__ == "__main__":
    unittest.main()
