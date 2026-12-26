# tests/unit/test_ast.py
import unittest
from tensorlang.ast import (
    Program, AssignmentStatement, Variable, Expression,
    FunctionDefStatement, ReturnStatement, ASTTransformer
)

class TestAST(unittest.TestCase):
    def test_ast_construction(self):
        assign = AssignmentStatement(variable=Variable(name="x"), value=10)
        prog = Program(statements=[assign])
        self.assertEqual(len(prog.statements), 1)
        self.assertEqual(prog.statements[0].variable.name, "x")
        self.assertEqual(prog.statements[0].value, 10)

    def test_ast_transformer(self):
        class DoubleIntTransformer(ASTTransformer):
            def generic_visit(self, node):
                if isinstance(node, int):
                    return node * 2
                return super().generic_visit(node)

        assign = AssignmentStatement(variable=Variable(name="x"), value=21)
        prog = Program(statements=[assign])
        transformer = DoubleIntTransformer()
        transformed = transformer.visit(prog)
        self.assertEqual(transformed.statements[0].value, 42)

if __name__ == '__main__':
    unittest.main()
