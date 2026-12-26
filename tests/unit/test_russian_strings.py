# tests/unit/test_russian_strings.py
import unittest
import os
import time
from tensorlang.driver.compiler import TensorLangCompiler

class TestRussianStrings(unittest.TestCase):
    def setUp(self):
        self.compiler = TensorLangCompiler(opt_level=0)

    def _cleanup(self, *files):
        time.sleep(0.05)
        for f in files:
            try:
                if os.path.exists(f):
                    os.remove(f)
            except OSError:
                pass

    def test_basic_print_russian(self):
        source = 'print("Привет, мир!")\n'
        test_file = 'test_ru_tmp1.tns'
        asm_file = 'test_ru_tmp1.asm'
        bin_file = 'test_ru_tmp1.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source)
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=False)
            self.assertTrue(os.path.exists(bin_file))
            with open(asm_file, 'r', encoding='utf-8') as f:
                content = f.read()
            # Проверяем, что в asm файле сгенерированы байты CP866
            # 'П' = 143, 'р' = 224, 'и' = 168, 'в' = 162, 'е' = 165, 'т' = 226
            self.assertIn("143, 224, 168, 162, 165, 226", content)
        finally:
            self._cleanup(test_file, asm_file, bin_file)

    def test_russian_fstring_and_variables(self):
        source = '''
name = "Мир"
msg = f"Привет, {name}!"
print(msg)
'''
        test_file = 'test_ru_tmp2.tns'
        asm_file = 'test_ru_tmp2.asm'
        bin_file = 'test_ru_tmp2.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source.strip())
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=False)
            self.assertTrue(os.path.exists(bin_file))
        finally:
            self._cleanup(test_file, asm_file, bin_file)

    def test_russian_conditions(self):
        source = '''
s = "Да"
if s == "Да":
    print("Верно")
'''
        test_file = 'test_ru_tmp3.tns'
        asm_file = 'test_ru_tmp3.asm'
        bin_file = 'test_ru_tmp3.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source.strip())
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=False)
            self.assertTrue(os.path.exists(bin_file))
        finally:
            self._cleanup(test_file, asm_file, bin_file)

    def test_russian_typography(self):
        source = '''
s = "«Цитата» — номер № 123… “тест”"
print(s)
'''
        test_file = 'test_ru_tmp4.tns'
        asm_file = 'test_ru_tmp4.asm'
        bin_file = 'test_ru_tmp4.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source.strip())
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=False)
            self.assertTrue(os.path.exists(bin_file))
            with open(asm_file, 'r', encoding='utf-8') as f:
                content = f.read()
            # « and » map to ASCII '"' (34) to avoid CP866 box-drawing mojibake; 0xFC = № (252)
            self.assertIn("34", content)
            self.assertIn("252", content)
        finally:
            self._cleanup(test_file, asm_file, bin_file)

    def test_russian_split_delimiter(self):
        source = '''
s = "яблоко,груша,слива"
parts = s.split(",")
print(parts[0])
'''
        test_file = 'test_ru_tmp5.tns'
        asm_file = 'test_ru_tmp5.asm'
        bin_file = 'test_ru_tmp5.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source.strip())
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=False)
            self.assertTrue(os.path.exists(bin_file))
        finally:
            self._cleanup(test_file, asm_file, bin_file)

    def test_kernel_loads_cp866_font(self):
        source = 'print("Привет из ядра!")\n'
        test_file = 'test_ru_kernel.tns'
        asm_file = 'test_ru_kernel.asm'
        bin_file = 'test_ru_kernel.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source.strip())
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=True)
            self.assertTrue(os.path.exists(bin_file))
            with open(asm_file, 'r', encoding='utf-8') as f:
                content = f.read()
            self.assertIn("call load_cp866_font", content)
            self.assertIn("load_cp866_font:", content)
            self.assertIn("font_cp866_part1_reg:", content)
            self.assertIn("font_cp866_part1_bold:", content)
        finally:
            self._cleanup(test_file, asm_file, bin_file)

    def test_russian_upper_lower(self):
        source = '''
s = "привет"
u = s.upper()
l = u.lower()
print(u)
print(l)
'''
        test_file = 'test_ru_tmp6.tns'
        asm_file = 'test_ru_tmp6.asm'
        bin_file = 'test_ru_tmp6.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source.strip())
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=False)
            self.assertTrue(os.path.exists(bin_file))
            with open(asm_file, 'r', encoding='utf-8') as f:
                content = f.read()
            self.assertIn("call string_upper", content)
            self.assertIn("call string_lower", content)
        finally:
            self._cleanup(test_file, asm_file, bin_file)

    def test_russian_input(self):
        source = '''
name = input("Введите имя: ")
print(f"Привет, {name}!")
'''
        test_file = 'test_ru_tmp7.tns'
        asm_file = 'test_ru_tmp7.asm'
        bin_file = 'test_ru_tmp7.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source.strip())
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=False)
            self.assertTrue(os.path.exists(bin_file))
            with open(asm_file, 'r', encoding='utf-8') as f:
                content = f.read()
            self.assertIn("call read_string", content)
            self.assertIn("call read_char", content)
            self.assertIn("ru_keymap_normal:", content)
            self.assertIn("ru_keymap_shift:", content)
        finally:
            self._cleanup(test_file, asm_file, bin_file)

    def test_print_multi_args(self):
        source = '''
name = input("Введите имя: ")
print("Привет,", name)
print("A", "B", sep="-", end="")
print()
'''
        test_file = 'test_ru_tmp8.tns'
        asm_file = 'test_ru_tmp8.asm'
        bin_file = 'test_ru_tmp8.bin'
        try:
            with open(test_file, 'w', encoding='utf-8') as f:
                f.write(source.strip())
            self.compiler.compile(test_file, asm_file, bin_file, is_kernel=False)
            self.assertTrue(os.path.exists(bin_file))
            with open(asm_file, 'r', encoding='utf-8') as f:
                content = f.read()
            self.assertIn("call read_string", content)
            self.assertIn("call print_string", content)
            self.assertIn("call print_newline", content)
        finally:
            self._cleanup(test_file, asm_file, bin_file)

if __name__ == '__main__':
    unittest.main()

