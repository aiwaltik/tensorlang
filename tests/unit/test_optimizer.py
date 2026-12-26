# tests/unit/test_optimizer.py
import unittest
from tensorlang.ast import (
    Expression, StringConcat, Condition, LogicalCondition, IfStatement, IfElifStatement,
    Program, ReturnStatement, BreakStatement, AssignmentStatement, Variable, FunctionCall
)
from tensorlang.optimizer import OptimizationPipeline


class TestOptimizer(unittest.TestCase):
    def setUp(self):
        self.pipe = OptimizationPipeline(opt_level=1)
        self.pipe_o2 = OptimizationPipeline(opt_level=2)

    def test_constant_folding(self):
        expr = Expression(left=10, operator='+', right=20)
        opt = self.pipe.optimize_ast(expr)
        self.assertEqual(opt, 30)

        expr_mul = Expression(left=6, operator='*', right=7)
        opt_mul = self.pipe.optimize_ast(expr_mul)
        self.assertEqual(opt_mul, 42)

        concat = StringConcat(left="Hello ", right="TensorLang")
        self.assertEqual(self.pipe.optimize_ast(concat), "Hello TensorLang")

        len_call = FunctionCall(module=None, function='len', args=["Tensor"])
        self.assertEqual(self.pipe.optimize_ast(len_call), 6)

        ord_call = FunctionCall(module=None, function='ord', args=["A"])
        self.assertEqual(self.pipe.optimize_ast(ord_call), 65)

        chr_call = FunctionCall(module=None, function='chr', args=[66])
        self.assertEqual(self.pipe.optimize_ast(chr_call), "B")

    def test_strength_reduction(self):
        # Symmetric power-of-two shift: 8 * x -> x << 3
        expr = Expression(left=8, operator='*', right=Variable("x"))
        opt = self.pipe.optimize_ast(expr)
        self.assertIsInstance(opt, Expression)
        self.assertEqual(opt.operator, '<<')
        self.assertEqual(opt.left.name, 'x')
        self.assertEqual(opt.right, 3)

        # Division by 1 and bitwise identities
        div1 = Expression(left=Variable("x"), operator='/', right=1)
        self.assertEqual(self.pipe.optimize_ast(div1).name, 'x')

        bit_or = Expression(left=0, operator='|', right=Variable("x"))
        self.assertEqual(self.pipe.optimize_ast(bit_or).name, 'x')

        bit_and = Expression(left=Variable("x"), operator='&', right=0)
        self.assertEqual(self.pipe.optimize_ast(bit_and), 0)

    def test_constant_propagation_o2(self):
        s1 = AssignmentStatement(variable=Variable("a"), value=10)
        s2 = AssignmentStatement(variable=Variable("b"), value=Expression(Variable("a"), '+', 5))
        prog = Program(statements=[s1, s2])
        opt = self.pipe_o2.optimize_ast(prog)
        self.assertEqual(opt.statements[1].value, 15)

    def test_dead_code_elimination(self):
        stmt1 = AssignmentStatement(variable=Variable("a"), value=1)
        ret = ReturnStatement(value=0)
        stmt2 = AssignmentStatement(variable=Variable("b"), value=2)
        prog = Program(statements=[stmt1, ret, stmt2])
        opt = self.pipe.optimize_ast(prog)
        self.assertEqual(len(opt.statements), 2)
        self.assertEqual(opt.statements[0], stmt1)
        self.assertEqual(opt.statements[1], ret)

        # Unreachable after break
        brk = BreakStatement()
        prog_brk = Program(statements=[stmt1, brk, stmt2])
        opt_brk = self.pipe.optimize_ast(prog_brk)
        self.assertEqual(len(opt_brk.statements), 2)
        self.assertIsInstance(opt_brk.statements[1], BreakStatement)

    def test_if_elif_constant_pruning(self):
        s1 = AssignmentStatement(variable=Variable("x"), value=1)
        s2 = AssignmentStatement(variable=Variable("x"), value=2)
        s3 = AssignmentStatement(variable=Variable("x"), value=3)
        if_elif = IfElifStatement(
            conditions=[Condition(1, '==', 2), Condition(5, '>', 3)],
            bodies=[[s1], [s2]],
            else_body=[s3]
        )
        prog = Program(statements=[if_elif])
        opt = self.pipe.optimize_ast(prog)
        self.assertEqual(len(opt.statements), 1)
        self.assertEqual(opt.statements[0], s2)

    def test_asm_peephole(self):
        asm = [
            "    mov ax, 0",
            "    push cx",
            "    pop cx",
            "    push ax",
            "    pop bx",
            "    add dx, 1",
            "    jmp .L1",
            ".L1:",
            "    mov ax, bx",
            "    mov bx, ax"
        ]
        opt = self.pipe.optimize_asm(asm)
        self.assertIn("    xor ax, ax", opt)
        self.assertNotIn("    push cx", opt)
        self.assertNotIn("    pop cx", opt)
        self.assertIn("    mov bx, ax", opt)
        self.assertIn("    inc dx", opt)
        self.assertNotIn("    jmp .L1", opt)

    def test_asm_peephole_bootloader_rules(self):
        asm = [
            # 1-arg immediate/label parameter passing
            "    mov bx, str_0",
            "    push bx",
            "    pop word [var_1]",
            # 1-arg memory parameter passing
            "    mov bx, [var_9]",
            "    push bx",
            "    pop word [var_2]",
            # 2-arg call parameter passing
            "    mov bx, str_3",
            "    push bx",
            "    mov bx, 10",
            "    push bx",
            "    pop word [var_7]",
            "    pop word [var_6]",
            # 11-instruction 32-bit sequence for var_8 = var_8 + 1
            "    push bx",
            "    push cx",
            "    mov ax, [var_8]",
            "    cwd",
            "    mov bx, 1",
            "    xor cx, cx",
            "    add ax, bx",
            "    adc dx, cx",
            "    pop cx",
            "    pop bx",
            "    mov [var_8], ax",
            # Branch-over-jump inversion
            "    jne else_2",
            "    jmp while_end_1",
            "else_2:",
        ]
        opt = self.pipe.optimize_asm(asm)
        self.assertIn("    mov word [var_1], str_0", opt)
        self.assertIn("    mov bx, [var_9]", opt)
        self.assertIn("    mov [var_2], bx", opt)
        self.assertIn("    mov word [var_6], str_3", opt)
        self.assertIn("    mov word [var_7], 10", opt)
        self.assertIn("    inc word [var_8]", opt)
        self.assertIn("    je while_end_1", opt)
        self.assertIn("else_2:", opt)
        self.assertNotIn("    push bx", opt)
        self.assertNotIn("    jmp while_end_1", opt)

    def test_if_constant_inlining_and_flattening(self):
        stmt1 = AssignmentStatement(variable=Variable("x"), value=1)
        stmt2 = AssignmentStatement(variable=Variable("y"), value=2)
        if_true = IfStatement(condition=Condition(1, '<', 2), body=[stmt1, stmt2], else_body=None)
        prog = Program(statements=[if_true])
        opt = self.pipe.optimize_ast(prog)
        self.assertEqual(len(opt.statements), 2)
        self.assertEqual(opt.statements[0], stmt1)
        self.assertEqual(opt.statements[1], stmt2)

    def test_if_false_elimination(self):
        stmt = AssignmentStatement(variable=Variable("x"), value=1)
        if_false = IfStatement(condition=Condition(2, '<', 1), body=[stmt], else_body=None)
        prog = Program(statements=[if_false])
        opt = self.pipe.optimize_ast(prog)
        self.assertEqual(len(opt.statements), 0)

    def test_if_false_else_inlining(self):
        stmt_then = AssignmentStatement(variable=Variable("x"), value=1)
        stmt_else = AssignmentStatement(variable=Variable("x"), value=2)
        if_stmt = IfStatement(condition=Condition(2, '<', 1), body=[stmt_then], else_body=[stmt_else])
        prog = Program(statements=[if_stmt])
        opt = self.pipe.optimize_ast(prog)
        self.assertEqual(len(opt.statements), 1)
        self.assertEqual(opt.statements[0], stmt_else)


if __name__ == '__main__':
    unittest.main()
