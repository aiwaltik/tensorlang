"""Backward-compatible facade for TensorLang builtin functions.

Re-exports register_builtins, register_module, and all gen_* handlers from builtin_specs.
"""

from .builtin_specs import (
    BUILTIN_SPECS, BuiltinSpec,
    gen_abs, gen_all, gen_any, gen_check_key, gen_chr, gen_complex,
    gen_cpu_idle, gen_dict, gen_enumerate, gen_filter, gen_float,
    gen_format_bin, gen_format_hex_addr, gen_format_spec, gen_frozenset,
    gen_getch, gen_id, gen_input, gen_input_num, gen_int, gen_keyb_ctrl,
    gen_len, gen_list, gen_map, gen_max, gen_min, gen_ord, gen_pop_char,
    gen_print, gen_range, gen_reversed, gen_round, gen_set, gen_sorted,
    gen_str, gen_sum, gen_tuple, gen_type, gen_zip,
    register_builtins, register_declarative_builtins, register_module,
)

__all__ = [
    "BUILTIN_SPECS", "BuiltinSpec",
    "register_builtins", "register_declarative_builtins", "register_module",
]
