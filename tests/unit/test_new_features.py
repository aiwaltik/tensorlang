# tests/unit/test_new_features.py
import unittest
from tensorlang.frontend.parser import Parser
from tensorlang.codegen import CodeGenerator
from tensorlang.semantics import SemanticAnalyzer
from tensorlang.ast import (
    BreakStatement, ContinueStatement, ForStatement, AssignmentStatement,
    Expression, StringConcat
)


class TestNewLanguageFeatures(unittest.TestCase):
    def setUp(self):
        self.parser = Parser()

    def test_compound_assignments(self):
        code = [
            "x = 10",
            "x += 5",
            "x -= 3",
            "x *= 2",
            "x /= 4",
            's = "hello"',
            's += " world"'
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 7)
        self.assertIsInstance(prog.statements[1], AssignmentStatement)
        self.assertIsInstance(prog.statements[1].value, Expression)
        self.assertEqual(prog.statements[1].value.operator, '+')
        self.assertIsInstance(prog.statements[6].value, StringConcat)

        codegen = CodeGenerator(opt_level=1)
        asm = "\n".join(codegen.generate(prog, is_kernel=False))
        self.assertIn("retf", asm)

    def test_extended_range_variants(self):
        code = [
            "for i in range(5):",
            "    print(i)",
            "for j in range(2, 8):",
            "    print(j)",
            "for k in range(10, 0, -2):",
            "    print(k)"
        ]
        prog = self.parser.parse(code)
        self.assertEqual(len(prog.statements), 3)

        f1: ForStatement = prog.statements[0]
        self.assertEqual(f1.start, 0)
        self.assertEqual(f1.end, 5)
        self.assertEqual(f1.step, 1)

        f2: ForStatement = prog.statements[1]
        self.assertEqual(f2.start, 2)
        self.assertEqual(f2.end, 8)
        self.assertEqual(f2.step, 1)

        f3: ForStatement = prog.statements[2]
        self.assertEqual(f3.start, 10)
        self.assertEqual(f3.end, 0)
        self.assertEqual(f3.step, -2)

        codegen = CodeGenerator(opt_level=1)
        asm = "\n".join(codegen.generate(prog, is_kernel=False))
        self.assertIn("sub ax, 2", asm)
        self.assertIn("jle for_end_3", asm)

    def test_break_and_continue_in_loops(self):
        code = [
            "for i in range(0, 10):",
            "    if i == 3:",
            "        continue",
            "    if i == 7:",
            "        break",
            "    print(i)"
        ]
        prog = self.parser.parse(code)
        for_stmt: ForStatement = prog.statements[0]
        self.assertIsInstance(for_stmt.body[0].body[0], ContinueStatement)
        self.assertIsInstance(for_stmt.body[1].body[0], BreakStatement)

        codegen = CodeGenerator(opt_level=1)
        asm = "\n".join(codegen.generate(prog, is_kernel=False))
        main_code = asm.split("retf")[0]
        self.assertIn("jmp for_step_1", main_code)
        self.assertIn("jmp for_end_1", main_code)
        # Ensure loop bound does not push/pop bx across the loop body
        self.assertNotIn("push bx", main_code)

    def test_semantic_type_inference_without_naming_heuristics(self):
        # Parameter 'item' (not in old hardcoded name list) used as string,
        # and function 'make_greeting' (not starting with str_/to_str/etc.) returning string.
        code = [
            "def make_greeting(item):",
            '    return "Hello, " + item',
            "",
            'msg = make_greeting("World")',
            "print(msg)"
        ]
        prog = self.parser.parse(code)
        analyzer = SemanticAnalyzer()
        analyzer.analyze(prog)

        self.assertEqual(analyzer.get_param_type("make_greeting", "item"), "str_ptr")
        self.assertEqual(analyzer.get_function_return_type("make_greeting"), "string")

        codegen = CodeGenerator(opt_level=1)
        asm = "\n".join(codegen.generate(prog, is_kernel=False))
        self.assertIn("call user_func_make_greeting", asm)
        self.assertIn("call strcpy_si_di", asm)

    def test_function_arg_order_and_recursion(self):
        code = [
            "def sub_vals(a, b):",
            "    return a - b",
            "",
            "def fact(n):",
            "    if n <= 1:",
            "        return 1",
            "    return n * fact(n - 1)",
            "",
            "x = 10",
            "y = 25",
            "z = sub_vals(y, x)",
            "f = fact(5)",
            "print(z, f)"
        ]
        prog = self.parser.parse(code)
        codegen = CodeGenerator(opt_level=1)
        asm = "\n".join(codegen.generate(prog, is_kernel=False))
        self.assertIn("call user_func_sub_vals", asm)
        self.assertIn("call user_func_fact", asm)


if __name__ == '__main__':
    unittest.main()
