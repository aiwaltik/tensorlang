"""Backward-compatible facade for string method and formatting code generation.

Re-exports StringEmitter and StringGenerator from string_emitter, plus
temporary string ring-buffer helpers for Wave C4 data compaction.
"""

from .string_emitter import StringEmitter, StringGenerator

TEMP_STR_RING_SIZE = 12
_TEMP_STR_PREFIXES = ("__str_slice_", "__slice_tmp_", "__tmp_str_", "concat_buf_", "_tmp_part_")


def normalize_temp_str_name(name: str) -> str:
    """Map unbounded temporary string variable names onto a 12-slot ring."""
    if not isinstance(name, str):
        return name
    for prefix in _TEMP_STR_PREFIXES:
        if name.startswith(prefix):
            suffix = name[len(prefix):]
            if suffix.isdigit():
                return f"{prefix}{int(suffix) % TEMP_STR_RING_SIZE}"
    return name


__all__ = [
    "StringEmitter",
    "StringGenerator",
    "TEMP_STR_RING_SIZE",
    "normalize_temp_str_name",
]
