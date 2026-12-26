# tests/unit/test_indentation.py
import unittest
from tensorlang.frontend.parser.indentation import validate_indentation
from tensorlang.frontend.parser.base_parser import Parser

class TestIndentation(unittest.TestCase):
    def test_unexpected_indent_top_level(self):
        lines = [
            'print(2 + 3)\n',
            '    print("Hello")\n'
        ]
        with self.assertRaises(IndentationError) as ctx:
            validate_indentation(lines, 'test.tns')
        self.assertIn('unexpected indent', str(ctx.exception))
        self.assertIn('2', str(ctx.exception))

    def test_unexpected_indent_tab(self):
        lines = [
            'print(2 + 3)\n',
            '\tprint("Hello")\n'
        ]
        with self.assertRaises(IndentationError) as ctx:
            validate_indentation(lines, 'test.tns')
        self.assertIn('unexpected indent', str(ctx.exception))
        self.assertIn('2', str(ctx.exception))

    def test_unexpected_indent_inside_function(self):
        lines = [
            'def foo():\n',
            '    x = 1\n',
            '        y = 2\n'
        ]
        with self.assertRaises(IndentationError) as ctx:
            validate_indentation(lines, 'test.tns')
        self.assertIn('unexpected indent', str(ctx.exception))
        self.assertIn('3', str(ctx.exception))

    def test_expected_indented_block_after_colon(self):
        lines = [
            'if x == 1:\n',
            'print("Done")\n'
        ]
        with self.assertRaises(IndentationError) as ctx:
            validate_indentation(lines, 'test.tns')
        self.assertIn('expected an indented block', str(ctx.exception))

    def test_expected_indented_block_at_eof(self):
        lines = [
            'def foo():\n'
        ]
        with self.assertRaises(IndentationError) as ctx:
            validate_indentation(lines, 'test.tns')
        self.assertIn('expected an indented block', str(ctx.exception))

    def test_unindent_mismatch(self):
        lines = [
            'def foo():\n',
            '    if x == 1:\n',
            '        y = 1\n',
            '      z = 2\n'
        ]
        with self.assertRaises(IndentationError) as ctx:
            validate_indentation(lines, 'test.tns')
        self.assertIn('unindent does not match any outer indentation level', str(ctx.exception))

    def test_multiline_brackets_allowed(self):
        lines = [
            'arr = [\n',
            '    1,\n',
            '      2,\n',
            '  3\n',
            ']\n',
            'x = 10\n'
        ]
        # Should not raise
        validate_indentation(lines, 'test.tns')

    def test_valid_program(self):
        lines = [
            'def calc(a, b):\n',
            '    if a > b:\n',
            '        return a - b\n',
            '    elif a < b:\n',
            '        return b - a\n',
            '    else:\n',
            '        return 0\n',
            'print(calc(10, 5))\n'
        ]
        # Should not raise
        validate_indentation(lines, 'test.tns')

    def test_parser_parse_raises_indentation_error(self):
        parser = Parser()
        lines = [
            'print(2 + 3)\n',
            '    print("Hello")\n'
        ]
        with self.assertRaises(IndentationError) as ctx:
            parser.parse(lines)
        self.assertIn('unexpected indent', str(ctx.exception))

    def test_multiline_docstring_comment(self):
        lines = [
            "'''\n",
            "\tВывод на консоль\n",
            "\tсообщения Hello World\n",
            "'''\n",
            'print("Hello World")\n'
        ]
        # Should not raise IndentationError
        validate_indentation(lines, 'test.tns')
        parser = Parser()
        prog = parser.parse(lines)
        self.assertEqual(len(prog.statements), 1)

    def test_multiline_docstring_double_quotes(self):
        lines = [
            '"""\n',
            '    Function documentation\n',
            '"""\n',
            'def foo():\n',
            '    """Inner docstring"""\n',
            '    return 42\n'
        ]
        validate_indentation(lines, 'test.tns')
        parser = Parser()
        prog = parser.parse(lines)
        self.assertEqual(len(prog.statements), 1)

if __name__ == '__main__':
    unittest.main()
