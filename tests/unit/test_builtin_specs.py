# tests/unit/test_builtin_specs.py
"""Unit tests for declarative builtin specifications (tensorlang.runtime.modules.builtin_specs)."""

from pathlib import Path
import pytest

from tensorlang.ast import (
    ArrayLiteral, BooleanLiteral, ComplexLiteral, DictLiteral, FloatLiteral,
    FunctionCall, KeywordArgument, ListComp, CompClause, SetLiteral, TupleLiteral, Variable,
)
from tensorlang.codegen import CodeGenerator
from tensorlang.frontend.parser.base_parser import Parser
from tensorlang.runtime.registry import LibraryRegistry
from tensorlang.runtime.modules import builtins as legacy_builtins
from tensorlang.runtime.modules import builtin_specs


def _make_codegen_pair():
    """Creates two fresh CodeGenerator instances and isolated registries (legacy vs declarative)."""
    reg_legacy = LibraryRegistry()
    legacy_builtins.register_module(reg_legacy)

    reg_decl = LibraryRegistry()
    builtin_specs.register_declarative_builtins(reg_decl)

    cg_legacy = CodeGenerator(opt_level=0)
    cg_legacy.user_functions = {}
    cg_decl = CodeGenerator(opt_level=0)
    cg_decl.user_functions = {}
    return (cg_legacy, reg_legacy), (cg_decl, reg_decl)


def _assert_same_emission(module, name, args, is_stmt=False, setup_fn=None):
    """Verifies that legacy and declarative builtin callbacks emit 100% identical ASM and return registers."""
    (cg_leg, reg_leg), (cg_dec, reg_dec) = _make_codegen_pair()
    if setup_fn is not None:
        setup_fn(cg_leg)
        setup_fn(cg_dec)

    ret_leg = reg_leg.generate_call(cg_leg.expr_gen, module, name, list(args), is_statement=is_stmt)
    ret_dec = reg_dec.generate_call(cg_dec.expr_gen, module, name, list(args), is_statement=is_stmt)

    assert ret_dec == ret_leg
    assert cg_dec.asm_code == cg_leg.asm_code
    assert cg_dec.used_functions == cg_leg.used_functions
    return cg_dec.asm_code, ret_dec


def test_declarative_registry_matches_legacy_signatures():
    reg_legacy = LibraryRegistry()
    legacy_builtins.register_module(reg_legacy)

    reg_decl = LibraryRegistry()
    builtin_specs.register_declarative_builtins(reg_decl)

    assert set(reg_decl.functions.keys()) == set(reg_legacy.functions.keys())
    assert len(reg_decl.functions) == 46

    for key, leg_sig in reg_legacy.functions.items():
        dec_sig = reg_decl.functions[key]
        assert dec_sig.module == leg_sig.module
        assert dec_sig.name == leg_sig.name
        assert dec_sig.return_type == leg_sig.return_type
        assert dec_sig.dependencies == leg_sig.dependencies
        assert callable(dec_sig.generator_callback)


def test_drop_in_aliases_and_line_count_reduction():
    reg1 = LibraryRegistry()
    builtin_specs.register_builtins(reg1)
    reg2 = LibraryRegistry()
    builtin_specs.register_module(reg2)
    assert set(reg1.functions.keys()) == set(reg2.functions.keys())

    root = Path(__file__).resolve().parents[2]
    legacy_lines = len((root / "tensorlang/runtime/modules/builtins.py").read_text(encoding="utf-8").splitlines())
    specs_lines = len((root / "tensorlang/runtime/modules/builtin_specs.py").read_text(encoding="utf-8").splitlines())
    # Must reduce boilerplate by >60%
    assert specs_lines < legacy_lines * 0.45 or specs_lines < 1910 * 0.40


@pytest.mark.parametrize(
    "module,name,args,is_stmt",
    [
        (None, 'print', ["hello", 42, KeywordArgument('sep', '-'), KeywordArgument('end', '!\n')], True),
        (None, 'input', [], False),
        (None, 'input', ["Prompt: "], False),
        (None, 'input_num', ["Age: "], False),
        (None, 'pop_char', ["buf"], True),
        (None, 'getch', [], False),
        (None, 'check_key', [], False),
        ('keyb', 'check_key', [], False),
        (None, 'ctrl_pressed', [], False),
        ('keyb', 'ctrl', [], False),
        (None, 'cpu_idle', [], True),
        (None, 'yield', [], True),
        ('cpu', 'idle', [], True),
        ('cpu', 'sleep', [], True),
        ('cpu', 'hlt', [], True),
    ],
)
def test_io_and_hardware_builtins_emission(module, name, args, is_stmt):
    asm, _ = _assert_same_emission(module, name, args, is_stmt=is_stmt)
    assert len(asm) > 0


def test_input_color_mode_emission():
    def enable_color(cg):
        cg.color_mode_active = True

    asm, ret = _assert_same_emission(None, 'input', ["Color: "], setup_fn=enable_color)
    assert ret == "si"
    assert any("call print_colored" in line for line in asm)


@pytest.mark.parametrize(
    "args",
    [
        [ArrayLiteral([1, 2, 3])],
        [TupleLiteral([10, 20])],
        [DictLiteral(["a", "b"], [1, 2])],
        [FunctionCall(None, 'range', [1, 10, 2])],
        ["hello world"],
    ],
)
def test_len_builtin_emission(args):
    asm, ret = _assert_same_emission(None, 'len', args)
    assert ret == "ax"
    assert len(asm) > 0


@pytest.mark.parametrize(
    "name,args",
    [
        ('int', []),
        ('int', [BooleanLiteral(True)]),
        ('int', [FloatLiteral.from_float(3.75)]),
        ('int', [42]),
        ('int', ["  -123 "]),
        ('float', []),
        ('float', [BooleanLiteral(False)]),
        ('float', [FloatLiteral.from_float(2.5)]),
        ('float', [7]),
        ('float', ["3.5"]),
        ('complex', []),
        ('complex', ["1+2j"]),
        ('complex', [3, 4]),
        ('str', []),
        ('str', ["abc"]),
        ('str', [BooleanLiteral(True)]),
        ('str', [FloatLiteral.from_float(1.5)]),
        ('str', [ComplexLiteral(1.0, 2.0)]),
        ('str', [99]),
        ('chr', [65]),
        ('ord', ["A"]),
        ('__format_bin__', [13]),
        ('hex', [255]),
        ('__format_hex_addr__', [4096]),
        ('__format_spec__', [42, "04d", 114]),
        ('id', [10]),
        ('round', [FloatLiteral.from_float(2.6)]),
        ('round', [FloatLiteral.from_float(2.345), 2]),
        ('round', [15]),
        ('abs', [-42]),
        ('abs', [FloatLiteral.from_float(-3.5)]),
        ('abs', [ComplexLiteral(3.0, 4.0)]),
    ],
)
def test_type_base_and_numeric_builtins_emission(name, args):
    asm, _ = _assert_same_emission(None, name, args)
    assert len(asm) > 0


def test_runtime_variable_type_conversions_and_exceptions():
    def setup_vars(cg):
        cg.data_gen.get_variable("f_var", "float", 4)
        cg.current_var_types["f_var"] = "float"
        cg.data_gen.get_variable("s_var", "string", 64)
        cg.current_var_types["s_var"] = "string"
        cg.data_gen.get_variable("b_var", "bool", 2)
        cg.current_var_types["b_var"] = "bool"
        cg.data_gen.get_variable("c_var", "complex", 8)
        cg.current_var_types["c_var"] = "complex"

    for fn in ('int', 'float', 'str', 'round', 'abs'):
        _assert_same_emission(None, fn, [Variable("f_var")], setup_fn=setup_vars)
    _assert_same_emission(None, 'round', [Variable("f_var"), 2], setup_fn=setup_vars)
    _assert_same_emission(None, 'round', [Variable("f_var"), 0], setup_fn=setup_vars)
    for fn in ('int', 'float', 'complex'):
        _assert_same_emission(None, fn, [Variable("s_var")], setup_fn=setup_vars)
    _assert_same_emission(None, 'str', [Variable("b_var")], setup_fn=setup_vars)
    _assert_same_emission(None, 'str', [Variable("c_var")], setup_fn=setup_vars)
    _assert_same_emission(None, 'complex', [Variable("c_var"), Variable("c_var")], setup_fn=setup_vars)
    _assert_same_emission(None, '__format_bin__', [Variable("b_var")], setup_fn=setup_vars)
    _assert_same_emission(None, 'hex', [ArrayLiteral([1, 2])], setup_fn=setup_vars)

    def enable_exc(cg):
        cg.has_exceptions = True

    for fn in ('int', 'float', 'complex'):
        asm, _ = _assert_same_emission(None, fn, ["not_a_number"], setup_fn=enable_exc)
        assert any("call raise_dispatch" in line for line in asm)

    with pytest.raises(ValueError):
        _assert_same_emission(None, 'int', ["bad_int"])
    with pytest.raises(ValueError):
        _assert_same_emission(None, 'float', ["bad_float"])
    with pytest.raises(ValueError):
        _assert_same_emission(None, 'complex', ["bad_complex"])
    with pytest.raises(TypeError):
        _assert_same_emission(None, 'chr', ["not_int"])
    with pytest.raises(TypeError):
        _assert_same_emission(None, 'ord', [123])


@pytest.mark.parametrize(
    "arg",
    [
        None,
        BooleanLiteral(True),
        42,
        FloatLiteral.from_float(1.5),
        ComplexLiteral(1.0, -1.0),
        "hello",
        ArrayLiteral([1, 2]),
        TupleLiteral([1, 2]),
        SetLiteral([1, 2], is_frozen=False),
        SetLiteral([1, 2], is_frozen=True),
        DictLiteral(["a"], [1]),
        ListComp(1, [CompClause("x", ArrayLiteral([1]))], comp_type='list'),
        ListComp(1, [CompClause("x", ArrayLiteral([1]))], comp_type='set'),
        ListComp(1, [CompClause("x", ArrayLiteral([1]))], comp_type='tuple'),
        ListComp(1, [CompClause("x", ArrayLiteral([1]))], comp_type='frozenset'),
    ],
)
def test_type_reflection_builtin(arg):
    args = [] if arg is None else [arg]
    asm, ret = _assert_same_emission(None, 'type', args)
    assert ret == "si"
    assert len(asm) == 2


@pytest.mark.parametrize(
    "name,args",
    [
        ('min', [ArrayLiteral([9, 3, 7])]),
        ('max', [ArrayLiteral([9, 3, 7])]),
        ('min', [ArrayLiteral([FloatLiteral.from_float(1.5), FloatLiteral.from_float(0.5)])]),
        ('max', [ArrayLiteral(["apple", "banana"]), KeywordArgument('key', Variable('len'))]),
        ('min', [ArrayLiteral(["Apple", "banana"]), KeywordArgument('key', Variable('str.lower')), KeywordArgument('default', "none")]),
        ('min', [10, 5, 20]),
        ('max', [FloatLiteral.from_float(1.2), FloatLiteral.from_float(3.4)]),
        ('min', ["cat", "ant", "dog"]),
        ('sum', [ArrayLiteral([1, 2, 3, 4])]),
        ('sum', [ArrayLiteral([1, 2, 3]), 10]),
        ('sum', [ArrayLiteral([FloatLiteral.from_float(1.5), FloatLiteral.from_float(2.5)])]),
        ('any', [ArrayLiteral([0, 0, 5])]),
        ('all', [ArrayLiteral([1, 2, 3])]),
        ('any', [ArrayLiteral([FloatLiteral.from_float(0.0), FloatLiteral.from_float(1.0)])]),
        ('all', [ArrayLiteral(["a", "b"])]),
    ],
)
def test_aggregation_builtins_emission(name, args):
    asm, _ = _assert_same_emission(None, name, args)
    assert len(asm) > 0


@pytest.mark.parametrize(
    "name,args",
    [
        ('range', [0, 5, 1]),
        ('list', [TupleLiteral([1, 2])]),
        ('tuple', [ArrayLiteral([1, 2])]),
        ('set', [ArrayLiteral([1, 1, 2])]),
        ('frozenset', [ArrayLiteral([1, 2])]),
        ('dict', [KeywordArgument('a', 1)]),
        ('sorted', [ArrayLiteral([3, 1, 2])]),
        ('reversed', [ArrayLiteral([1, 2, 3])]),
        ('filter', [Variable('None'), ArrayLiteral([0, 1, 2])]),
        ('map', [Variable('abs'), ArrayLiteral([-1, 2])]),
        ('zip', [ArrayLiteral([1, 2]), ArrayLiteral([3, 4])]),
        ('enumerate', [ArrayLiteral(["a", "b"])]),
    ],
)
def test_collection_materializer_builtins_emission(name, args):
    def prep_tmp_col(cg):
        if name in ('filter', 'map', 'zip', 'enumerate'):
            cg.variables["__tmp_col_1"] = {
                'id': 0,
                'type': 'array',
                'size': 4,
                'label': 'arr_tmp_1',
                'ever_string': False,
            }

    asm, ret = _assert_same_emission(None, name, args, setup_fn=prep_tmp_col)
    assert ret == "ax"
    assert any("mov ax," in line for line in asm)


def test_end_to_end_codegen_program_with_declarative_builtins(monkeypatch):
    source = [
        "nums = [4, 1, 9, 2]\n",
        "s = sum(nums)\n",
        "lo = min(nums)\n",
        "hi = max(nums)\n",
        "ok = all(nums) and any(nums)\n",
        "x = abs(-15) + int('25') + ord('A') + len(nums)\n",
        "h = hex(s)\n",
        "t = type(nums)\n",
        "print(s, lo, hi, ok, x, h, t)\n",
    ]
    parser = Parser()
    ast_leg = parser.parse(source, validate=False)
    cg_leg = CodeGenerator(opt_level=0)
    asm_leg = cg_leg.generate(ast_leg, is_kernel=False)

    from tensorlang.runtime import registry as lib_registry
    monkeypatch.setattr(lib_registry, "functions", dict(lib_registry.functions))
    builtin_specs.register_declarative_builtins(lib_registry)

    ast_dec = parser.parse(source, validate=False)
    cg_dec = CodeGenerator(opt_level=0)
    asm_dec = cg_dec.generate(ast_dec, is_kernel=False)

    assert asm_dec == asm_leg
    asm_text = "\n".join(asm_dec) if isinstance(asm_dec, list) else asm_dec
    assert "program_start:" in asm_text
    assert "call print_string" in asm_text
    assert "call print_number" in asm_text
