# tests/unit/test_unsigned_and_oop_rta.py
from types import SimpleNamespace

from tensorlang.ast import (
    ArrayLiteral,
    AssignmentStatement,
    ClassDefStatement,
    Condition,
    Expression,
    FString,
    FunctionCall,
    FunctionDefStatement,
    IfStatement,
    MethodCallExpr,
    ObjectInstantiation,
    Program,
    ReturnStatement,
    Variable,
)
from tensorlang.frontend.analysis.call_graph import ReachabilityAnalyzer
from tensorlang.frontend.parser import Parser
from tensorlang.optimizer.ast_passes.constant_folding import ConstantFoldingPass
from tensorlang.optimizer.ast_passes.dead_code import DeadCodeEliminationPass
from tensorlang.optimizer.ast_passes.strength_reduction import StrengthReductionPass
from tensorlang.semantics.analyzer import SemanticAnalyzer
from tensorlang.semantics.desugar import FunctionDesugaringPass
from tensorlang.semantics.types import (
    FAR_PTR_TYPE,
    I8_TYPE,
    I16_TYPE,
    I32_TYPE,
    INT_TYPE,
    STRING_TYPE,
    TensorType,
    TypeKind,
    U8_TYPE,
    U16_TYPE,
    U32_TYPE,
)


def parse_source(code: str):
    parser = Parser()
    prog = parser.parse(code.strip().splitlines())
    return parser, prog


class TestSizedAndUnsignedTensorTypes:
    def test_sized_unsigned_and_far_ptr_properties(self):
        assert U8_TYPE.kind == TypeKind.U8
        assert U8_TYPE.bit_width == 8
        assert U8_TYPE.byte_size == 1
        assert U8_TYPE.is_unsigned is True
        assert U8_TYPE.is_signed is False
        assert U8_TYPE.is_int is True
        assert U8_TYPE.is_numeric is True
        assert U8_TYPE.is_sized_int is True

        assert U16_TYPE.kind == TypeKind.U16
        assert U16_TYPE.bit_width == 16
        assert U16_TYPE.byte_size == 2
        assert U16_TYPE.is_unsigned is True
        assert U16_TYPE.is_int is True
        assert U16_TYPE.is_numeric is True
        assert U16_TYPE.is_sized_int is True

        assert U32_TYPE.kind == TypeKind.U32
        assert U32_TYPE.bit_width == 32
        assert U32_TYPE.byte_size == 4
        assert U32_TYPE.is_unsigned is True
        assert U32_TYPE.is_int is True
        assert U32_TYPE.is_numeric is True

        assert I8_TYPE.bit_width == 8 and I8_TYPE.is_unsigned is False and I8_TYPE.is_signed is True and I8_TYPE.is_int is True
        assert I16_TYPE.bit_width == 16 and I16_TYPE.is_unsigned is False and I16_TYPE.is_signed is True and I16_TYPE.is_int is True
        assert I32_TYPE.bit_width == 32 and I32_TYPE.is_unsigned is False and I32_TYPE.is_signed is True and I32_TYPE.is_int is True

        assert FAR_PTR_TYPE.kind == TypeKind.FAR_PTR
        assert FAR_PTR_TYPE.bit_width == 32
        assert FAR_PTR_TYPE.byte_size == 4
        assert FAR_PTR_TYPE.is_pointer is True
        assert FAR_PTR_TYPE.is_far_ptr is True
        assert FAR_PTR_TYPE.is_unsigned is True
        assert TensorType(TypeKind.FAR_PTR) == FAR_PTR_TYPE

        # Backward compatibility for plain INT_TYPE
        assert INT_TYPE.kind == TypeKind.INT
        assert INT_TYPE.is_int is True
        assert INT_TYPE.is_numeric is True
        assert INT_TYPE.is_unsigned is False
        assert INT_TYPE.is_sized_int is False
        assert INT_TYPE.to_legacy() == "number"
        assert INT_TYPE.to_legacy(prefer_number=False) == "int"

    def test_from_legacy_and_to_legacy_roundtrips(self):
        for tag, expected in [
            ("u8", U8_TYPE),
            ("uint8", U8_TYPE),
            ("byte", U8_TYPE),
            ("i8", I8_TYPE),
            ("u16", U16_TYPE),
            ("uint16", U16_TYPE),
            ("word", U16_TYPE),
            ("i16", I16_TYPE),
            ("u32", U32_TYPE),
            ("uint32", U32_TYPE),
            ("dword", U32_TYPE),
            ("i32", I32_TYPE),
            ("far_ptr", FAR_PTR_TYPE),
        ]:
            parsed = TensorType.from_legacy(tag)
            assert parsed == expected
            canonical = expected.kind.value
            assert parsed.to_legacy() == canonical
            assert parsed.to_legacy(prefer_number=False) == canonical
            assert TensorType.from_legacy(parsed.to_legacy()) == expected

        arr_u16 = TensorType.from_legacy("array:u16")
        assert arr_u16.is_collection and arr_u16.elem_type == U16_TYPE
        assert arr_u16.to_legacy() == "array:u16"

    def test_semantic_analyzer_unsigned_vars_and_bit_widths(self):
        code = """
def f(x: u16) -> u16:
    shifted = x >> 1
    return shifted

def read_vram(p: far_ptr, mask: u8) -> u32:
    wide: u32 = 0x10000
    return wide

y: u16 = 0x9000
res = f(y)
res2 = f(0x9000)
vram_ptr: far_ptr = 0xA0000000
"""
        _, prog = parse_source(code)
        sem = SemanticAnalyzer().analyze(prog)

        assert "y" in sem.unsigned_vars
        assert "x" in sem.unsigned_vars
        assert "f_x" in sem.unsigned_vars
        assert "shifted" in sem.unsigned_vars
        assert "f_shifted" in sem.unsigned_vars
        assert "res" in sem.unsigned_vars
        assert "vram_ptr" in sem.unsigned_vars
        assert "read_vram_p" in sem.unsigned_vars
        assert "read_vram_mask" in sem.unsigned_vars
        assert "read_vram_wide" in sem.unsigned_vars

        assert sem.var_bit_widths["y"] == 16
        assert sem.var_bit_widths["f_x"] == 16
        assert sem.var_bit_widths["read_vram_mask"] == 8
        assert sem.var_bit_widths["read_vram_wide"] == 32
        assert sem.var_bit_widths["vram_ptr"] == 32
        assert sem.get_param_type("f", "x") == "u16"
        assert sem.get_function_return_type("f") == "u16"
        assert sem.get_function_return_type("read_vram") == "u32"


class TestIdempotentFunctionDesugaring:
    def test_desugar_run_is_strictly_idempotent(self):
        code = """
def double_result(fn):
    def wrapper(v):
        return fn(v) * 2
    return wrapper

@double_result
def inc(a: u16) -> u16:
    local_step = 1
    return a + local_step

class Counter:
    def __init__(self, start):
        self.val = start

    def bump(self):
        self.val = self.val + 1
        return self.val

c = Counter(10)
out = inc(c.bump())
"""
        _, prog = parse_source(code)
        desugar = FunctionDesugaringPass()

        first = desugar.run(prog)
        snapshot_stmts = repr(first.statements)
        snapshot_len = len(first.statements)
        assert getattr(first, "_already_desugared", False) is True

        second = desugar.run(first)
        third = FunctionDesugaringPass().run(second)

        assert second is first
        assert third is first
        assert len(second.statements) == snapshot_len
        assert repr(second.statements) == snapshot_stmts
        assert repr(third.statements) == snapshot_stmts


class TestPerClassOOPAttributeOffsets:
    def test_ten_unrelated_classes_eighty_distinct_attrs_stay_under_40_bytes(self):
        lines = []
        for ci in range(10):
            cls_name = f"Widget{ci}"
            lines.append(f"class {cls_name}:")
            lines.append("    def __init__(self):")
            for ai in range(8):
                lines.append(f"        self.w{ci}_attr{ai} = {ci * 10 + ai}")
            lines.append("")
        for ci in range(10):
            lines.append(f"inst_{ci} = Widget{ci}()")

        parser, prog = parse_source("\n".join(lines))

        total_distinct_attrs = set()
        for ci in range(10):
            cls_name = f"Widget{ci}"
            assert cls_name in parser.class_attribute_maps
            cmap = parser.class_attribute_maps[cls_name]
            assert len(cmap) == 8
            total_distinct_attrs.update(cmap.keys())
            for attr_name, offset in cmap.items():
                assert 2 <= offset < 40, f"{cls_name}.{attr_name} overflowed compact slot at {offset}"
            assert sorted(cmap.values()) == [2, 6, 10, 14, 18, 22, 26, 30]
            assert parser.class_slot_sizes[cls_name] == 128

        assert len(total_distinct_attrs) == 80
        # Global fallback also agrees on all 80 distinct attribute names and stays < 40!
        assert len(parser.global_attributes_map) == 80
        assert max(parser.global_attributes_map.values()) < 40

        desugar = FunctionDesugaringPass()
        desugared = desugar.run(prog)
        for ci in range(10):
            cls_name = f"Widget{ci}"
            assert max(desugar.class_attribute_maps[cls_name].values()) < 40
            assert max(desugared.class_attribute_maps[cls_name].values()) < 40

    def test_inheritance_preserves_parent_offsets_and_large_class_grows_slot_size(self):
        lines = [
            "class BaseEntity:",
            "    def __init__(self):",
            "        self.id = 1",
            "        self.flags = 2",
            "",
            "class PlayerEntity(BaseEntity):",
            "    def __init__(self):",
            "        self.id = 1",
            "        self.flags = 2",
            "        self.hp = 100",
            "        self.mp = 50",
            "",
            "class HugeRecord:",
            "    def __init__(self):",
        ]
        for idx in range(35):
            lines.append(f"        self.f_{idx} = {idx}")
        lines.append("")
        lines.append("p = PlayerEntity()")
        lines.append("h = HugeRecord()")

        parser, prog = parse_source("\n".join(lines))
        base_map = parser.class_attribute_maps["BaseEntity"]
        child_map = parser.class_attribute_maps["PlayerEntity"]
        assert base_map == {"id": 2, "flags": 6}
        assert child_map["id"] == base_map["id"] == 2
        assert child_map["flags"] == base_map["flags"] == 6
        assert child_map["hp"] == 10
        assert child_map["mp"] == 14

        huge_map = parser.class_attribute_maps["HugeRecord"]
        assert len(huge_map) == 35
        max_huge_offset = max(huge_map.values())
        assert parser.class_slot_sizes["HugeRecord"] > 128
        assert parser.class_slot_sizes["HugeRecord"] >= max_huge_offset + 4
        assert parser.max_object_slot_size == parser.class_slot_sizes["HugeRecord"]

        desugared = FunctionDesugaringPass().run(prog)
        inst_nodes = [
            s.value for s in desugared.statements
            if isinstance(s, AssignmentStatement) and isinstance(s.value, ObjectInstantiation)
        ]
        huge_insts = [i for i in inst_nodes if i.class_name == "HugeRecord"]
        assert len(huge_insts) == 1
        assert huge_insts[0].slot_size == parser.class_slot_sizes["HugeRecord"]


class TestRTAReachabilityAnalyzer:
    def test_rta_prunes_unused_classes_class_vars_and_uncalled_sibling_draw(self):
        code = """
def leaked_unused_init():
    return 999

def circle_area_helper():
    return 314

class UnusedPanel:
    leaked = leaked_unused_init()
    def draw(self):
        return 111

class Circle:
    def area(self):
        return circle_area_helper()
    def draw(self):
        return 222

class Square:
    def render(self):
        return self.draw()
    def draw(self):
        return 333

class RoundedSquare(Square):
    def draw(self):
        return 444

c = Circle()
a = c.area()
s = Square()
d = s.render()
"""
        _, prog = parse_source(code)
        sem = SemanticAnalyzer().analyze(prog)

        func_stmts = [s for s in prog.statements if isinstance(s, (FunctionDefStatement, ClassDefStatement))]
        main_stmts = [s for s in prog.statements if not isinstance(s, (FunctionDefStatement, ClassDefStatement))]

        mock_codegen = SimpleNamespace(
            user_functions=dict(sem.user_functions),
            semantic_analyzer=sem,
            variable_types={},
            isr_installed_funcs=set(),
        )

        rta = ReachabilityAnalyzer()
        live = rta.analyze_call_graph(mock_codegen, main_stmts, func_stmts)

        # Used methods & helpers are live
        assert "Circle_area" in live
        assert "circle_area_helper" in live
        assert "Square_render" in live
        assert "Square_draw" in live

        # Unused class, its class_vars initializer, uninstantiated subclass, AND instantiated sibling's uncalled .draw() are ALL pruned!
        assert "leaked_unused_init" not in live
        assert "UnusedPanel_draw" not in live
        assert "Circle_draw" not in live
        assert "RoundedSquare_draw" not in live

    def test_rta_retains_instantiated_subclass_override_for_base_typed_receiver(self):
        code = """
class Shape:
    def draw(self):
        return 1

class Box(Shape):
    def draw(self):
        return 2

class UnrelatedSprite:
    def draw(self):
        return 3

def render_shape(sh: Shape):
    return sh.draw()

b = Box()
sp = UnrelatedSprite()
out = render_shape(b)
"""
        _, prog = parse_source(code)
        sem = SemanticAnalyzer().analyze(prog)

        func_stmts = [s for s in prog.statements if isinstance(s, (FunctionDefStatement, ClassDefStatement))]
        main_stmts = [s for s in prog.statements if not isinstance(s, (FunctionDefStatement, ClassDefStatement))]

        mock_codegen = SimpleNamespace(
            user_functions=dict(sem.user_functions),
            semantic_analyzer=sem,
            variable_types={},
            isr_installed_funcs=set(),
        )

        live = ReachabilityAnalyzer().analyze_call_graph(mock_codegen, main_stmts, func_stmts)
        assert "render_shape" in live
        assert "Box_draw" in live
        assert "UnrelatedSprite_draw" not in live


class TestWidthSafeASTOptimizations:
    def test_constant_folding_preserves_runtime_upper_and_fstring_and_folds_unsigned_shift(self):
        cf = ConstantFoldingPass()

        # Non-constant .upper() and FString must NOT be corrupted
        dyn_upper = MethodCallExpr(object=Variable("name"), method_name="upper", args=[])
        folded_dyn = cf.run(dyn_upper)
        assert isinstance(folded_dyn, MethodCallExpr)
        assert folded_dyn.object == Variable("name")

        fstr = FString(parts=["Hello, ", MethodCallExpr(object=Variable("name"), method_name="upper", args=[]), "!"])
        folded_fstr = cf.run(fstr)
        assert isinstance(folded_fstr, FString)
        assert len(folded_fstr.parts) == 3
        assert isinstance(folded_fstr.parts[1], MethodCallExpr)

        # Constant literal .upper() folds cleanly
        lit_upper = MethodCallExpr(object="hello", method_name="upper", args=[])
        assert cf.run(lit_upper) == "HELLO"

        # Unsigned right-shift on negative two's complement u16 (-32768 == 0x8000 -> 0x4000 == 16384)
        ushr = Expression(left=-32768, operator=">>", right=1)
        ushr.eval_type = U16_TYPE
        assert cf.run(ushr) == 0x4000

        # Unsigned comparison (-1 as u16 == 0xFFFF > 1)
        ucond = Condition(left=-1, operator=">", right=1)
        ucond.eval_type = U16_TYPE
        res_cond = cf.run(ucond)
        assert res_cond.value is True

    def test_strength_reduction_and_dead_code_safety(self):
        sr = StrengthReductionPass()
        dce = DeadCodeEliminationPass()

        # Integer power-of-two multiply -> left shift
        int_mul = Expression(left=Variable("x"), operator="*", right=16)
        int_mul.eval_type = U16_TYPE
        red_mul = sr.run(int_mul)
        assert isinstance(red_mul, Expression) and red_mul.operator == "<<" and red_mul.right == 4

        # Unsigned floor-div and modulo by power of two -> logical right shift & bitmask
        u_var = Variable("ux")
        u_var.eval_type = U16_TYPE
        u_div = Expression(left=u_var, operator="//", right=8)
        u_div.eval_type = U16_TYPE
        red_div = sr.run(u_div)
        assert isinstance(red_div, Expression) and red_div.operator == ">>" and red_div.right == 3

        u_mod = Expression(left=u_var, operator="%", right=8)
        u_mod.eval_type = U16_TYPE
        red_mod = sr.run(u_mod)
        assert isinstance(red_mod, Expression) and red_mod.operator == "&" and red_mod.right == 7

        # String and array repetition MUST NOT be converted to `<<`!
        s_var = Variable("s")
        s_var.eval_type = STRING_TYPE
        str_rep = Expression(left=s_var, operator="*", right=4)
        str_rep.eval_type = STRING_TYPE
        red_str = sr.run(str_rep)
        assert isinstance(red_str, Expression) and red_str.operator == "*" and red_str.right == 4

        arr_rep = Expression(left=ArrayLiteral(elements=[0]), operator="*", right=8)
        red_arr = sr.run(arr_rep)
        assert isinstance(red_arr, Expression) and red_arr.operator == "*" and red_arr.right == 8

        # DeadCodeEliminationPass prunes constant collection/string truthiness branches
        live_stmt = AssignmentStatement(variable=Variable("ok"), value=1)
        dead_stmt = AssignmentStatement(variable=Variable("bad"), value=2)
        prog = Program(statements=[
            IfStatement(condition="", body=[dead_stmt], else_body=[live_stmt]),
        ])
        cleaned = dce.run(prog)
        assert cleaned.statements == [live_stmt]
