# tests/unit/test_3d_engine_features.py
from tensorlang.ast import FunctionCall, TernaryExpr
from tensorlang.ast.visitor import find_nodes
from tensorlang.codegen import CodeGenerator
from tensorlang.frontend.parser import Parser
from tensorlang.frontend.preprocessor import ImportResolver
from tensorlang.frontend.tnsx import TNSXTranspiler
from tensorlang.semantics.desugar import FunctionDesugaringPass


def _compile_asm(code: str) -> str:
    parser = Parser()
    prog = parser.parse(code.strip().splitlines(), validate=True)
    resolver = ImportResolver(parser_factory=Parser, transpiler_factory=TNSXTranspiler)
    prog, _ = resolver.resolve(prog, base_dir=".")
    cg = CodeGenerator(opt_level=1)
    res = cg.generate(prog)
    return "\n".join(res) if isinstance(res, list) else str(res)


def test_inline_single_expr_and_clamp_chain():
    code = """
@inline
def add2(a: int, b: int) -> int:
    return a + b

@inline
def clamp(v: int, lo: int, hi: int) -> int:
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v

x = add2(10, 20)
y = clamp(x, 0, 15)
"""
    prog = Parser().parse(code.strip().splitlines(), validate=True)
    desugared = FunctionDesugaringPass().run(prog)

    # Top-level calls to add2/clamp should be expanded (no remaining FunctionCall to them)
    remaining_calls = find_nodes(
        desugared.statements,
        lambda n: isinstance(n, FunctionCall) and n.module is None and n.function in ("add2", "clamp"),
    )
    assert remaining_calls == [], f"Expected @inline calls expanded, got {remaining_calls}"

    # clamp should have produced nested TernaryExpr
    ternaries = find_nodes(desugared.statements, lambda n: isinstance(n, TernaryExpr))
    assert len(ternaries) >= 1

    # Full asm compilation succeeds cleanly
    asm = _compile_asm(code)
    assert "call user_func_add2" not in asm
    assert "call user_func_clamp" not in asm


def test_inline_recursion_guard_prevents_infinite_loop():
    code = """
@inline
def rec_fn(n: int) -> int:
    if n <= 0:
        return 0
    return rec_fn(n - 1)

z = rec_fn(3)
"""
    prog = Parser().parse(code.strip().splitlines(), validate=True)
    desugared = FunctionDesugaringPass().run(prog)
    assert desugared is not None


def test_far_segment_typed_access_and_rodata_luts():
    code = """
import mem

sin_lut = mem.rodata_i16(0, 100, 181, 236, 256)
pal_lut = mem.rodata_u8(0, 15, 31, 63)

mem.far_u8_set(0x3000, 10, 42)
b = mem.far_u8_get(0x3000, 10)

mem.far_u16_set(0x4000, 5, 0x1234)
w = mem.far_u16_get(0x4000, 5)
"""
    asm = _compile_asm(code)
    assert "rodata_i16_" in asm
    assert "dw 0, 100, 181, 236, 256" in asm
    assert "rodata_u8_" in asm
    assert "db 0, 15, 31, 63" in asm
    assert "shl bx, 1" in asm
    assert "mov [es:bx], al" in asm
    assert "mov [es:bx], ax" in asm


def test_vga_fast_raster_primitives():
    code = """
import vga

vga.fill_seg(0x8000, 1)
vga.draw_span(0x8000, 10, 5, 100, 14)
vga.draw_column(0x8000, 50, 20, 120, 12)
vga.copy_seg(0xA000, 0x8000)
"""
    asm = _compile_asm(code)
    assert "rep stosw" in asm
    assert "rep stosb" in asm
    assert "rep movsw" in asm
    assert "add di, 320" in asm


def test_vram_triangle_and_pit_profiler_compile():
    code = """
import vram
import pit

t0 = pit.prof_start()
vram.gfx_fill_seg(0x8000, 0)
vram.gfx_fill_triangle(0x8000, 100, 20, 60, 100, 140, 100, 14)
vram.gfx_draw_column(0x8000, 160, 10, 90, 12)
vram.gfx_copy_seg(0xA000, 0x8000)
dt = pit.prof_elapsed(t0)
"""
    asm = _compile_asm(code)
    assert "user_func_gfx_fill_triangle" in asm or "gfx_fill_triangle" in asm
    assert "rep stosw" in asm
    assert "rep movsw" in asm
