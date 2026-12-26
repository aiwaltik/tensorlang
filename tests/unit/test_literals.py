# tests/unit/test_literals.py
import unittest
from tensorlang.frontend.parser.expression_parser import ExpressionParser
from tensorlang.frontend.parser.statement_parser import StatementParser
from tensorlang.ast import ComplexLiteral, FloatLiteral, BooleanLiteral
from tensorlang.codegen.data_generator import DataGenerator

class DummyParent:
    def __init__(self):
        self.imported_modules = set()
        self.variable_types = {}
        self.classes = set()
        self.line_num = 1
    def get_line_num(self):
        return self.line_num
    def register_attribute(self, attr):
        pass

class TestLiterals(unittest.TestCase):
    def setUp(self):
        self.parent = DummyParent()
        self.expr_parser = ExpressionParser(self.parent)
        self.stmt_parser = StatementParser(self.parent)
        self.parent.statement_parser = self.stmt_parser

    def test_binary_literals(self):
        self.assertEqual(self.expr_parser.parse_simple_value("0b11"), 3)
        self.assertEqual(self.expr_parser.parse_simple_value("0b1011"), 11)
        self.assertEqual(self.expr_parser.parse_simple_value("0b100001"), 33)
        self.assertEqual(self.expr_parser.parse_simple_value("0B10"), 2)

    def test_octal_literals(self):
        self.assertEqual(self.expr_parser.parse_simple_value("0o7"), 7)
        self.assertEqual(self.expr_parser.parse_simple_value("0o11"), 9)
        self.assertEqual(self.expr_parser.parse_simple_value("0o17"), 15)
        self.assertEqual(self.expr_parser.parse_simple_value("0O10"), 8)

    def test_hex_literals(self):
        self.assertEqual(self.expr_parser.parse_simple_value("0x0A"), 10)
        self.assertEqual(self.expr_parser.parse_simple_value("0xFF"), 255)
        self.assertEqual(self.expr_parser.parse_simple_value("0xA1"), 161)
        self.assertEqual(self.expr_parser.parse_simple_value("0X10"), 16)

    def test_float_literals(self):
        f1 = self.expr_parser.parse_simple_value("1.68")
        self.assertIsInstance(f1, FloatLiteral)
        self.assertAlmostEqual(f1.to_float(), 1.68, places=3)

        f2 = self.expr_parser.parse_simple_value("3.14")
        self.assertIsInstance(f2, FloatLiteral)
        self.assertAlmostEqual(f2.to_float(), 3.14, places=3)

        f3 = self.expr_parser.parse_simple_value("68.")
        self.assertIsInstance(f3, FloatLiteral)
        self.assertAlmostEqual(f3.to_float(), 68.0, places=3)

        f4 = self.expr_parser.parse_simple_value("3.9e3")
        self.assertIsInstance(f4, FloatLiteral)
        self.assertAlmostEqual(f4.to_float(), 3900.0, places=1)

        f5 = self.expr_parser.parse_simple_value("3.9e-3")
        self.assertIsInstance(f5, FloatLiteral)
        self.assertAlmostEqual(f5.to_float(), 0.0039, places=4)

    def test_complex_literals(self):
        c1 = self.expr_parser.parse_simple_value("1+2j")
        self.assertIsInstance(c1, ComplexLiteral)
        self.assertEqual(c1.real, 1.0)
        self.assertEqual(c1.imag, 2.0)
        self.assertEqual(str(c1), "(1+2j)")

        c2 = self.expr_parser.parse_simple_value("2j")
        self.assertIsInstance(c2, ComplexLiteral)
        self.assertEqual(c2.real, 0.0)
        self.assertEqual(c2.imag, 2.0)
        self.assertEqual(str(c2), "2j")

        c3 = self.expr_parser.parse_simple_value("1-2j")
        self.assertIsInstance(c3, ComplexLiteral)
        self.assertEqual(str(c3), "(1-2j)")

    def test_string_escapes(self):
        # \"
        s_quote = self.expr_parser.parse_simple_value(r'"Hello \"World\""')
        self.assertEqual(s_quote, r'Hello \"World\"')
        bytes_quote = DataGenerator.process_escapes(s_quote)
        self.assertEqual(bytes(bytes_quote), b'Hello "World"')

        # \'
        s_squote = self.expr_parser.parse_simple_value(r"'It\'s great'")
        self.assertEqual(s_squote, r"It\'s great")
        bytes_squote = DataGenerator.process_escapes(s_squote)
        self.assertEqual(bytes(bytes_squote), b"It's great")

        # \\
        s_slash = self.expr_parser.parse_simple_value(r'"Path\\file"')
        self.assertEqual(s_slash, r"Path\\file")
        bytes_slash = DataGenerator.process_escapes(s_slash)
        self.assertEqual(bytes(bytes_slash), b"Path\\file")

        # \n
        s_nl = self.expr_parser.parse_simple_value(r'"Line1\nLine2"')
        bytes_nl = DataGenerator.process_escapes(s_nl)
        self.assertIn(0x0D, bytes_nl)
        self.assertIn(0x0A, bytes_nl)

        # \t (4 spaces)
        s_tab = self.expr_parser.parse_simple_value(r'"Col1\tCol2"')
        bytes_tab = DataGenerator.process_escapes(s_tab)
        self.assertEqual(bytes(bytes_tab), b"Col1    Col2")

    def test_assignment_statements(self):
        stmt_bin = self.stmt_parser.parse_single_statement("a = 0b11")
        self.assertEqual(stmt_bin.variable.name, "a")
        self.assertEqual(stmt_bin.value, 3)

        stmt_oct = self.stmt_parser.parse_single_statement("b = 0o11")
        self.assertEqual(stmt_oct.variable.name, "b")
        self.assertEqual(stmt_oct.value, 9)

        stmt_hex = self.stmt_parser.parse_single_statement("c = 0xFF")
        self.assertEqual(stmt_hex.variable.name, "c")
        self.assertEqual(stmt_hex.value, 255)

        stmt_flt = self.stmt_parser.parse_single_statement("weight = 68.")
        self.assertIsInstance(stmt_flt.value, FloatLiteral)

        stmt_cplx = self.stmt_parser.parse_single_statement("complexNumber = 1+2j")
        self.assertIsInstance(stmt_cplx.value, ComplexLiteral)
        self.assertEqual(str(stmt_cplx.value), "(1+2j)")

if __name__ == '__main__':
    unittest.main()
