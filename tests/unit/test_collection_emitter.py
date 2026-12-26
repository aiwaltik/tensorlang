import pytest
from tensorlang.ast import (
    ArrayAssignment, ArrayAccess, ArrayLiteral, TupleLiteral, DictLiteral, SetLiteral,
    Variable, MethodCallExpr, SliceExpr, BooleanLiteral, FloatLiteral
)
from tensorlang.codegen.code_generator import CodeGenerator
from tensorlang.codegen.collection_generator import CollectionGenerator
from tensorlang.codegen.collection_emitter import CollectionEmitter
from tensorlang.frontend.parser.base_parser import Parser


def make_codegen(has_exceptions: bool = True) -> CodeGenerator:
    cg = CodeGenerator(opt_level=0)
    cg.has_exceptions = has_exceptions
    cg.collection_gen = CollectionEmitter(cg)
    return cg


def asm_text(cg: CodeGenerator) -> str:
    return "\n".join(cg.asm_code)


# ----------------------------------------------------------------------
# 1. Core Reusable Helper Method Tests
# ----------------------------------------------------------------------

class TestCollectionEmitterHelpers:
    def test_inheritance_and_interface(self):
        cg = make_codegen()
        assert isinstance(cg.collection_gen, CollectionEmitter)
        assert isinstance(cg.collection_gen, CollectionGenerator)

    def test_emit_normalize_and_check_index_with_oob(self):
        cg = make_codegen()
        cg.collection_gen._emit_normalize_and_check_index(
            "arr_0",
            idx_reg="bx",
            raise_oob=True,
            err_msg="IndexError: list index out of range",
        )
        asm = asm_text(cg)
        assert "cmp bx, 0" in asm
        assert "add bx, [arr_0]" in asm
        assert "cmp bx, [arr_0]" in asm
        assert "call raise_dispatch" in asm
        assert "raise_dispatch" in cg.used_functions

    def test_emit_normalize_and_check_index_without_oob_and_clamp(self):
        cg = make_codegen()
        cg.collection_gen._emit_normalize_and_check_index(
            "arr_0",
            idx_reg="bx",
            raise_oob=False,
            clamp=True,
            clamp_upper=True,
        )
        asm = asm_text(cg)
        assert "add bx, [arr_0]" in asm
        assert "xor bx, bx" in asm
        assert "mov bx, [arr_0]" in asm
        assert "call raise_dispatch" not in asm

    def test_emit_slot_offset_64_and_128_wide_slots(self):
        cg64 = make_codegen()
        cg64.collection_gen._emit_slot_offset("arr_64", idx_reg="bx", elem_size=64, target_reg="di")
        asm64 = asm_text(cg64)
        assert "mov ax, bx" in asm64
        assert "shl ax, 6" in asm64
        assert "mov di, arr_64+2" in asm64
        assert "add di, ax" in asm64

        cg128 = make_codegen()
        cg128.collection_gen._emit_slot_offset("arr_128", idx_reg="bx", elem_size=128, target_reg="di")
        asm128 = asm_text(cg128)
        assert "mov ax, bx" in asm128
        assert "shl ax, 7" in asm128
        assert "shl ax, 6" not in asm128
        assert "mov di, arr_128+2" in asm128
        assert "add di, ax" in asm128

    def test_emit_slot_offset_small_sizes_and_custom_header(self):
        cg = make_codegen()
        cg.collection_gen._emit_slot_offset("dict_0", idx_reg="bx", elem_size=2, target_reg="si", header_offset=4)
        asm = asm_text(cg)
        assert "shl ax, 1" in asm
        assert "mov si, dict_0+4" in asm
        assert "add si, ax" in asm

    def test_emit_tagged_slot_copy_64_and_128(self):
        cg64 = make_codegen()
        cg64.collection_gen._emit_tagged_slot_copy("si", "di", elem_size=64)
        asm64 = asm_text(cg64)
        assert "mov cx, 64" in asm64
        assert "rep movsb" in asm64

        cg128 = make_codegen()
        cg128.collection_gen._emit_tagged_slot_copy("var_1", "di", elem_size=128, preserve_cx=True)
        asm128 = asm_text(cg128)
        assert "mov si, var_1" in asm128
        assert "push cx" in asm128
        assert "mov cx, 128" in asm128
        assert "rep movsb" in asm128
        assert "pop cx" in asm128

    def test_emit_tagged_slot_write_64_and_128(self):
        cg64 = make_codegen()
        cg64.collection_gen._emit_tagged_slot_write(["    mov di, arr_0+2"], 42, elem_size=64)
        asm64 = asm_text(cg64)
        assert "mov byte [di+58], 1" in asm64
        assert "mov word [di+60], 42" in asm64

        cg128 = make_codegen()
        cg128.collection_gen._emit_tagged_slot_write(["    mov di, arr_wide+2"], "x" * 70, elem_size=128)
        asm128 = asm_text(cg128)
        assert "mov byte [di+122], 0" in asm128
        assert "[di+58]" not in asm128


# ----------------------------------------------------------------------
# 2. List Code Generation Tests
# ----------------------------------------------------------------------

class TestListEmission:
    def test_list_literal_and_negative_indexing(self):
        cg = make_codegen(has_exceptions=True)
        cg.collection_gen.generate_array_literal_assignment("nums", ArrayLiteral([10, 20, 30]))
        info = cg.data_gen.get_variable("nums")
        assert info["type"] == "array"
        assert info["element_size"] == 2

        cg.asm_code.clear()
        cg.collection_gen.generate_array_access(ArrayAccess(array="nums", index=-1), target_reg="ax")
        asm = asm_text(cg)
        assert f"add bx, [{info['label']}]" in asm
        assert "shl ax, 1" in asm
        assert "call raise_dispatch" in asm

        cg.asm_code.clear()
        cg.collection_gen.generate_array_assignment(
            ArrayAssignment(target=ArrayAccess(array="nums", index=-2), value=99)
        )
        asm_asgn = asm_text(cg)
        assert f"add bx, [{info['label']}]" in asm_asgn
        assert "mov [si], ax" in asm_asgn

    def test_list_slicing_and_slice_assignment(self):
        cg = make_codegen()
        cg.collection_gen.generate_array_literal_assignment("items", ArrayLiteral([1, 2, 3, 4, 5]))
        cg.asm_code.clear()
        sl_info = cg.collection_gen.generate_slice(
            SliceExpr(object=Variable("items"), start=1, stop=-1, step=2),
            dest_var_name="sliced",
        )
        assert sl_info["type"] == "array"
        asm = asm_text(cg)
        assert "shl ax, 1" in asm

        cg.asm_code.clear()
        cg.collection_gen.generate_array_assignment(
            ArrayAssignment(
                target=SliceExpr(object=Variable("items"), start=1, stop=3, step=1),
                value=ArrayLiteral([88, 99]),
            )
        )
        assert f"mov word [{cg.data_gen.get_variable('items')['label']}], 0" in asm_text(cg)

    def test_list_append_insert_pop_remove_reverse_sort(self):
        cg = make_codegen()
        cg.collection_gen.generate_array_literal_assignment("lst", ArrayLiteral(["a", "b"]))
        info = cg.data_gen.get_variable("lst")
        assert info["element_size"] == 64

        # append
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("lst"), method_name="append", args=["c"])
        )
        asm_app = asm_text(cg)
        assert f"inc word [{info['label']}]" in asm_app
        assert "shl ax, 6" in asm_app
        assert "mov byte [di+58], 0" in asm_app

        # pop with negative index
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("lst"), method_name="pop", args=[-1]),
            target_reg="ax",
        )
        asm_pop = asm_text(cg)
        assert f"add bx, [{info['label']}]" in asm_pop
        assert "mov cx, 64" in asm_pop
        assert f"dec word [{info['label']}]" in asm_pop

        # reverse & sort
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("lst"), method_name="reverse", args=[])
        )
        assert "mov cx, 64" in asm_text(cg)

        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("lst"), method_name="sort", args=[])
        )
        assert "call strcmp_lex" in asm_text(cg)

    def test_128_byte_wide_slot_list_operations(self):
        cg = make_codegen()
        wide_str = "W" * 70
        cg.collection_gen.generate_array_literal_assignment("wide_lst", ArrayLiteral([wide_str, "short"]))
        info = cg.data_gen.get_variable("wide_lst")
        assert info["element_size"] == 128
        assert "mov byte [di+122], 0" in asm_text(cg)

        # Item assignment into 128-byte wide list emits shl ax, 7 and [di+122] directly
        cg.asm_code.clear()
        cg.collection_gen.generate_array_assignment(
            ArrayAssignment(target=ArrayAccess(array="wide_lst", index=-1), value="Z" * 65)
        )
        asm_asgn = asm_text(cg)
        assert "shl ax, 7" in asm_asgn
        assert "shl ax, 6" not in asm_asgn
        assert "mov byte [di+122], 0" in asm_asgn

        # Append into 128-byte wide list
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("wide_lst"), method_name="append", args=["Y" * 60])
        )
        asm_app = asm_text(cg)
        assert "shl ax, 7" in asm_app
        assert "mov byte [di+122], 0" in asm_app

        # Pop from 128-byte wide list
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("wide_lst"), method_name="pop", args=[]),
            target_reg="ax",
        )
        asm_pop = asm_text(cg)
        assert "shl ax, 7" in asm_pop
        assert "mov cx, 128" in asm_pop

        # Slice on 128-byte wide list
        cg.asm_code.clear()
        sl_info = cg.collection_gen.generate_slice(
            SliceExpr(object=Variable("wide_lst"), start=0, stop=1, step=1),
            dest_var_name="wide_sl",
        )
        assert sl_info["element_size"] == 128
        assert "shl ax, 7" in asm_text(cg)
        assert "mov cx, 128" in asm_text(cg)


# ----------------------------------------------------------------------
# 3. Tuple Code Generation Tests
# ----------------------------------------------------------------------

class TestTupleEmission:
    def test_tuple_creation_indexing_slicing_and_immutability(self):
        cg = make_codegen()
        cg.collection_gen.generate_tuple_literal_assignment("tup", TupleLiteral([10, 20, 30]))
        info = cg.data_gen.get_variable("tup")
        assert info["type"] == "tuple"

        # Negative indexing
        cg.asm_code.clear()
        cg.collection_gen.generate_array_access(ArrayAccess(array="tup", index=-1), target_reg="ax")
        assert f"add bx, [{info['label']}]" in asm_text(cg)

        # Slicing preserves tuple type
        cg.asm_code.clear()
        sl = cg.collection_gen.generate_slice(
            SliceExpr(object=Variable("tup"), start=0, stop=2, step=1),
            dest_var_name="tup_sl",
        )
        assert sl["type"] == "tuple"

        # Item assignment raises TypeError
        cg.asm_code.clear()
        cg.collection_gen.generate_array_assignment(
            ArrayAssignment(target=ArrayAccess(array="tup", index=0), value=99)
        )
        assert "call raise_dispatch" in asm_text(cg)

        # Mutating method raises AttributeError
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("tup"), method_name="append", args=[40])
        )
        assert "call raise_dispatch" in asm_text(cg)


# ----------------------------------------------------------------------
# 4. Set Code Generation Tests
# ----------------------------------------------------------------------

class TestSetEmission:
    def test_set_deduplication_add_remove_pop_and_binary_ops(self):
        cg = make_codegen()
        cg.collection_gen.generate_set_literal_assignment("s1", SetLiteral([1, 2, 2, 3]))
        s1_info = cg.data_gen.get_variable("s1")
        assert s1_info["type"] == "set"
        assert f"mov word [{s1_info['label']}], 3" in asm_text(cg)

        cg.collection_gen.generate_set_literal_assignment("s2", SetLiteral([2, 3, 4]))

        # add & remove
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("s1"), method_name="add", args=[5])
        )
        assert f"inc word [{s1_info['label']}]" in asm_text(cg)

        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("s1"), method_name="remove", args=[1])
        )
        assert "call raise_dispatch" in asm_text(cg)

        # Binary ops: intersection, difference, symmetric_difference
        for op in ("&", "-", "^", "|"):
            cg.asm_code.clear()
            res = cg.collection_gen.generate_set_binary_op(Variable("s1"), op, Variable("s2"))
            assert res["type"] == "set"
            assert "mov word" in asm_text(cg)


# ----------------------------------------------------------------------
# 5. Dict Code Generation Tests
# ----------------------------------------------------------------------

class TestDictEmission:
    def test_dict_literal_lookup_assignment_get_pop_update(self):
        cg = make_codegen()
        cg.collection_gen.generate_dict_literal_assignment(
            "scores",
            DictLiteral(keys=["alice", "bob"], values=[95, 80]),
        )
        d_info = cg.data_gen.get_variable("scores")
        assert d_info["type"] == "dict"
        assert d_info["key_size"] == 64
        assert d_info["value_size"] == 2

        # Dict assignment (update existing or insert new)
        cg.asm_code.clear()
        cg.collection_gen.generate_array_assignment(
            ArrayAssignment(target=ArrayAccess(array="scores", index="charlie"), value=100)
        )
        asm_asgn = asm_text(cg)
        assert "call strcmp_lex" in asm_asgn
        assert f"inc word [{d_info['label']}]" in asm_asgn

        # Dict lookup via generate_array_access / _generate_dict_access
        cg.asm_code.clear()
        cg.collection_gen.generate_array_access(ArrayAccess(array="scores", index="alice"), target_reg="ax")
        asm_lookup = asm_text(cg)
        assert "call strcmp_lex" in asm_lookup
        assert "mov ax, [si]" in asm_lookup

        # Dict .get()
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("scores"), method_name="get", args=["missing", 0]),
            target_reg="ax",
        )
        assert "call strcmp_lex" in asm_text(cg)

        # Dict .pop()
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("scores"), method_name="pop", args=["bob"]),
            target_reg="ax",
        )
        asm_pop = asm_text(cg)
        assert f"dec word [{d_info['label']}]" in asm_pop
        assert "mov cx, 64" in asm_pop

        # Dict .keys() and .values()
        cg.asm_code.clear()
        k_info = cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("scores"), method_name="keys", args=[]),
            dest_var_name="k_arr",
        )
        assert k_info["type"] == "array"
        assert "rep movsb" in asm_text(cg)

    def test_empty_dict_with_128_byte_wide_string_values(self):
        cg = make_codegen()
        cg.collection_gen.generate_dict_literal_assignment("d_wide", DictLiteral(keys=[], values=[]))
        d_info = cg.data_gen.get_variable("d_wide")
        assert d_info.get("is_empty_init") is True

        cg.asm_code.clear()
        cg.collection_gen.generate_array_assignment(
            ArrayAssignment(target=ArrayAccess(array="d_wide", index="k1"), value="V" * 65)
        )
        assert d_info["value_size"] == 128
        asm = asm_text(cg)
        assert "shl ax, 7" in asm
        assert "mov byte [di+122], 0" in asm

    def test_dict_assignment_and_get_unique_dfk_labels(self):
        cg = make_codegen(has_exceptions=False)
        cg.collection_gen.generate_dict_literal_assignment(
            "d",
            DictLiteral(keys=["a"], values=[1]),
        )
        cg.asm_code.clear()
        cg.collection_gen.generate_collection_method_call(
            MethodCallExpr(object=Variable("d"), method_name="get", args=["a", 0]),
            target_reg="ax",
        )
        cg.collection_gen.generate_array_assignment(
            ArrayAssignment(target=ArrayAccess(array="d", index="b"), value=2)
        )
        cg.collection_gen.generate_array_assignment(
            ArrayAssignment(target=ArrayAccess(array="d", index="c"), value=3)
        )
        dfk_labels = [line.strip() for line in cg.asm_code if line.strip().startswith("_L_dfk_lp_")]
        assert len(dfk_labels) == 3
        assert len(set(dfk_labels)) == 3


# ----------------------------------------------------------------------
# 6. Full Pipeline Integration Test with CodeGenerator
# ----------------------------------------------------------------------

def test_full_pipeline_with_collection_emitter():
    src = """
items = ["alpha", "beta", "gamma"]
items.append("delta")
last = items[-1]
sub = items[1:3]
popped = items.pop(0)
d = {"x": 10, "y": 20}
d["z"] = 30
val = d.get("x", 0)
s = {1, 2, 2, 3}
s.add(4)
print(last, popped, val)
"""
    ast = Parser().parse(src.strip().splitlines(), validate=False)
    cg = CodeGenerator(opt_level=1)
    cg.collection_gen = CollectionEmitter(cg)
    asm_lines = cg.generate(ast)
    asm = "\n".join(asm_lines)
    assert "main:" in asm
    assert "strcmp_lex" in asm
