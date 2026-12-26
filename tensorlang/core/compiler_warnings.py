# tensorlang/core/compiler_warnings.py
"""Structured compiler warnings for 16-bit Real-Mode hazards, truncation, and register/segment safety."""

from typing import Any, Optional
from .diagnostics import Diagnostics
from .source_loc import SourceLocation


def emit_compiler_warning(
    codegen: Any,
    message: str,
    *,
    category: str = "general",
    line_num: Optional[int] = None,
) -> None:
    """Record and emit a deduplicated warning through Diagnostics."""
    if codegen is None:
        return
    ln = line_num if line_num is not None else (getattr(codegen, "current_line_num", 0) or 0)
    seen = getattr(codegen, "_emitted_warnings", None)
    if seen is None:
        seen = set()
        codegen._emitted_warnings = seen
    key = (ln, category, message)
    if key in seen:
        return
    seen.add(key)

    warnings_list = getattr(codegen, "warnings", None)
    if warnings_list is None:
        warnings_list = []
        codegen.warnings = warnings_list
    warnings_list.append({"line": ln, "category": category, "message": message})

    src_file = getattr(codegen, "current_source_file", None)
    loc = SourceLocation(file_path=src_file, line=ln, column=1) if ln > 0 else None
    Diagnostics.warning(message, location=loc)


def warn_if_16bit_cmp_overflow(
    codegen: Any,
    op: str,
    right: Any,
    is_unsigned: bool,
) -> None:
    """Warn when a 16-bit comparison compares against an out-of-range or signed-wrapped integer literal."""
    if not isinstance(right, int) or isinstance(right, bool):
        return
    if right > 65535 or right < -32768:
        emit_compiler_warning(
            codegen,
            f"16-bit comparison '{op} {right}' wraps literal modulo 65536 ({right & 0xFFFF}).",
            category="int16_overflow",
        )
        return
    if not is_unsigned and op in ("<", "<=", ">", ">=") and 32768 <= right <= 65535:
        signed_val = right - 65536
        emit_compiler_warning(
            codegen,
            f"Signed 16-bit comparison '{op} {right}' treats {right} as negative ({signed_val}); "
            f"use ': u16' or cpu.ult/ugt/ule/uge.",
            category="signed_cmp_wrap",
        )


def warn_if_byte_truncation(codegen: Any, fn_name: str, val: Any) -> None:
    """Warn when an 8-bit I/O or memory write receives a constant literal outside 0..255."""
    if isinstance(val, int) and not isinstance(val, bool) and (val < 0 or val > 255):
        emit_compiler_warning(
            codegen,
            f"{fn_name}(..., {val}) truncates value to 8 bits ({val & 0xFF}).",
            category="byte_truncation",
        )


def warn_if_port_range(codegen: Any, fn_name: str, port: Any) -> None:
    """Warn when an I/O port constant exceeds the 16-bit x86 I/O address space."""
    if isinstance(port, int) and not isinstance(port, bool) and (port < 0 or port > 65535):
        emit_compiler_warning(
            codegen,
            f"{fn_name}({port}, ...) port is outside 16-bit I/O range (0..65535).",
            category="port_range",
        )


def warn_if_ds_clobbered_var(codegen: Any, var_name: str) -> None:
    """Warn when accessing a memory-backed variable after cpu.set_ds(...) changed DS."""
    if codegen is not None and getattr(codegen, "_manual_ds_changed", False):
        emit_compiler_warning(
            codegen,
            f"Variable '{var_name}' accessed after cpu.set_ds(...) reads from the modified DS segment.",
            category="ds_segment_hazard",
        )
