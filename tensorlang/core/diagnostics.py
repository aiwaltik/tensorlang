# tensorlang/core/diagnostics.py
import re
import sys
from typing import List, Optional
from .source_loc import SourceLocation


class Diagnostics:
    """Helper for formatted error messages and Python-style tracebacks."""

    @staticmethod
    def build_python_caret_line(code_line: str, exc_type: str, msg: str) -> str:
        """Build a Python 3.11+ style caret line (e.g. '    ~^^^') for a stripped source line."""
        clean = code_line.strip()
        if not clean:
            return ""

        # 1. Subscript item assignment: a[i] = ... -> ~^^^
        if "does not support item assignment" in msg or "неизменяем" in msg:
            m = re.match(r"^([a-zA-Z_]\w*)(\[[^\]]+\])\s*[+\-*/%&|^]?=", clean)
            if m:
                return "    " + ("~" * len(m.group(1))) + ("^" * len(m.group(2)))

        # 2. Function call errors: chr(...), ord(...), range(...), etc.
        for fn in ("chr", "ord", "len", "int", "float", "str", "range"):
            if f"{fn}(" in clean and (fn in msg or "integer" in msg):
                m = re.search(rf"\b({fn}\s*\([^)]*\))", clean)
                if m:
                    return "    " + (" " * m.start(1)) + ("^" * len(m.group(1)))

        # 3. NameError / undefined variable
        m_name = re.search(r"'([a-zA-Z_]\w*)'", msg)
        if m_name:
            ident = m_name.group(1)
            m_pos = re.search(rf"\b({re.escape(ident)})\b", clean)
            if m_pos:
                return "    " + (" " * m_pos.start(1)) + ("^" * len(ident))

        return "    " + ("^" * len(clean))

    @staticmethod
    def format_python_traceback(
        exc: Exception,
        source_file: str,
        source_lines: Optional[List[str]] = None,
        line_num: Optional[int] = None,
        source_line: Optional[str] = None,
        scope_name: str = "<module>",
    ) -> str:
        exc_type = type(exc).__name__
        raw_msg = str(exc)

        # Extract line number if embedded in exception message (e.g. "test.tns:4: ..." or "line 4" or "строке 4")
        if not line_num:
            m_loc = re.match(r"^.+?:(\d+):\s*(.+)$", raw_msg)
            if m_loc:
                line_num = int(m_loc.group(1))
                raw_msg = m_loc.group(2)
            else:
                m_ln = re.search(r"(?:line|строк[аеи])\s+(\d+)", raw_msg, re.IGNORECASE)
                if m_ln:
                    line_num = int(m_ln.group(1))

        if not line_num or line_num < 1:
            line_num = 1

        if not source_line and source_lines and 1 <= line_num <= len(source_lines):
            source_line = source_lines[line_num - 1].rstrip("\r\n")

        lines_out = [
            "Traceback (most recent call last):",
            f'  File "{source_file}", line {line_num}, in {scope_name}',
        ]
        if source_line and source_line.strip():
            clean_src = source_line.strip()
            lines_out.append(f"    {clean_src}")
            caret = Diagnostics.build_python_caret_line(clean_src, exc_type, raw_msg)
            if caret:
                lines_out.append(caret)

        lines_out.append(f"{exc_type}: {raw_msg}")
        return "\n".join(lines_out)

    @staticmethod
    def error(message: str, location: Optional[SourceLocation] = None, source_line: Optional[str] = None):
        loc_prefix = f"{location}: " if location else ""
        print(f"\033[91m[-] Error: {loc_prefix}{message}\033[0m", file=sys.stderr)
        if source_line:
            print(f"    | {source_line.strip()}", file=sys.stderr)
            if location and location.column > 0:
                print(f"    | {' ' * (location.column - 1)}^", file=sys.stderr)

    @staticmethod
    def warning(message: str, location: Optional[SourceLocation] = None):
        loc_prefix = f"{location}: " if location else ""
        print(f"\033[93m[*] Warning: {loc_prefix}{message}\033[0m", file=sys.stderr)

    @staticmethod
    def info(message: str):
        print(f"[*] {message}")

    @staticmethod
    def success(message: str):
        print(f"\033[92m[+] {message}\033[0m")
