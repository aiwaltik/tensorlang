# tests/unit/test_boolean.py
import unittest
from tensorlang.frontend.parser import Parser
from tensorlang.ast import BooleanLiteral, AssignmentStatement, Variable
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
import os

class TestBoolean(unittest.TestCase):
    def setUp(self):
        self.parser = Parser()

    def test_parse_boolean_literals(self):
        prog = self.parser.parse([
            "isMarried = False",
            "isHappy = True"
        ])
        self.assertEqual(len(prog.statements), 2)
        stmt1 = prog.statements[0]
        self.assertIsInstance(stmt1, AssignmentStatement)
        self.assertEqual(stmt1.variable.name, "isMarried")
        self.assertIsInstance(stmt1.value, BooleanLiteral)
        self.assertFalse(stmt1.value.value)

        stmt2 = prog.statements[1]
        self.assertIsInstance(stmt2, AssignmentStatement)
        self.assertEqual(stmt2.variable.name, "isHappy")
        self.assertIsInstance(stmt2.value, BooleanLiteral)
        self.assertTrue(stmt2.value.value)

    def test_codegen_boolean(self):
        prog = self.parser.parse([
            "isMarried = False",
            "print(isMarried)",
            "print(True)"
        ])
        codegen = CodeGenerator()
        asm = "\n".join(codegen.generate(prog))
        self.assertIn("bool_true", asm)
        self.assertIn("call print_string", asm)
        self.assertIn("84, 114, 117, 101", asm)
        self.assertIn("70, 97, 108, 115, 101", asm)

    def test_compile_boolean_program(self):
        compiler = TensorLangCompiler(opt_level=1)
        os.makedirs("build/test_bin", exist_ok=True)
        os.makedirs("build/test_asm", exist_ok=True)
        
        test_src = "build/test_bool.tns"
        with open(test_src, "w", encoding="utf-8") as f:
            f.write("isMarried = False\nprint(isMarried)\n")
            
        asm_out = "build/test_asm/test_bool.asm"
        bin_out = "build/test_bin/test_bool.bin"
        compiler.compile(test_src, output_asm=asm_out, output_bin=bin_out, is_kernel=False)
        self.assertTrue(os.path.exists(bin_out))
        self.assertGreater(os.path.getsize(bin_out), 0)
        
        if os.path.exists(test_src): os.remove(test_src)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree("build/test_asm", ignore_errors=True)
        shutil.rmtree("build/test_bin", ignore_errors=True)

if __name__ == '__main__':
    unittest.main()
