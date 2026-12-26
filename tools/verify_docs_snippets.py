#!/usr/bin/env python3
"""Verify TensorLang code snippets in docs/ markdown files (AG-228).

Checks:
1. Zero invalid `let ` variable declarations inside TensorLang blocks.
2. Zero phantom/non-existent runtime intrinsics from older drafts.
3. Valid indentation and TensorLang AST parsing via Lexer + IndentationProcessor + Parser.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tensorlang.frontend.parser.base_parser import Parser
from tensorlang.frontend.parser.indentation import validate_indentation
from tensorlang.frontend.tnsx import TNSXTranspiler

FENCE_RE = re.compile(
    r"```(?P<lang>python|tensorlang|tns)\s*\r?\n(?P<code>.*?)```",
    re.DOTALL | re.IGNORECASE,
)

LET_DECL_RE = re.compile(r"^\s*let\s+[A-Za-z_][A-Za-z0-9_]*\s*[:=]", re.MULTILINE)

BANNED_CALLS: Tuple[Tuple[str, str], ...] = (
    ("vga.print_at(", "Use vram.text_puts(...) or vga.draw_text(...)"),
    ("vga.put_char(", "Use vram.text_putc(...) or bios.teletype(...)"),
    ("bios.read_sectors(", "Use bios.read_lba144(...)"),
    ("bios.write_sectors(", "Use bios.write_lba144(...)"),
    ("pci.read_word(", "Use pci.read16(...) or pci.read32(...)"),
    ("pci.write_word(", "Use pci.write16(...) or pci.write32(...)"),
)

IMPLICIT_DOC_MODULES: Tuple[str, ...] = (
    "cpu", "mem", "irq", "vga", "vram", "bios", "pci", "cmos",
    "serial", "speaker", "mouse", "color", "os", "pmode", "net",
    "time", "math", "random", "sync", "alloc",
)


def is_host_python_snippet(code: str) -> bool:
    """Detect host-side Python build/tooling scripts embedded in docs."""
    host_markers = (
        "import subprocess",
        "import pathlib",
        "from pathlib import",
        "import pytest",
        "def test_",
        " FAT12Image(",
        "QemuHarness(",
        "#!/usr/bin/env python",
    )
    return any(m in code for m in host_markers)


def normalize_fragment_for_parse(code: str) -> str:
    """Prepare documentation snippet for TensorLang parser (strip blockquote/common indent)."""
    raw_lines = code.splitlines()
    # Strip markdown blockquote prefix (`> ` or `>`) when fence is inside a callout
    if any(ln.lstrip().startswith(">") for ln in raw_lines if ln.strip()):
        stripped_bq: List[str] = []
        for ln in raw_lines:
            s = ln.lstrip()
            if s.startswith("> "):
                stripped_bq.append(s[2:])
            elif s.startswith(">"):
                stripped_bq.append(s[1:])
            else:
                stripped_bq.append(ln)
        raw_lines = stripped_bq

    non_empty = [ln for ln in raw_lines if ln.strip() and not ln.lstrip().startswith("#")]
    if not non_empty:
        return ""
    min_indent = min(len(ln) - len(ln.lstrip(" ")) for ln in non_empty)
    lines = [ln[min_indent:] if len(ln) >= min_indent else ln for ln in raw_lines] if min_indent > 0 else raw_lines

    cleaned: List[str] = []
    for ln in lines:
        if ln.strip() == "...":
            indent = ln[: len(ln) - len(ln.lstrip(" "))]
            cleaned.append(f"{indent}pass")
        else:
            cleaned.append(ln)

    first_code = next((ln.strip() for ln in cleaned if ln.strip() and not ln.lstrip().startswith("#")), "")
    if first_code.startswith(("elif ", "else:")):
        cleaned = ["if 0:", "    pass"] + cleaned

    body = "\n".join(cleaned)
    prelude: List[str] = []
    for mod in IMPLICIT_DOC_MODULES:
        if re.search(rf"\b{mod}\.", body) and not re.search(
            rf"^\s*(?:import\s+.*\b{mod}\b|from\s+{mod}\b)", body, re.MULTILINE
        ):
            prelude.append(f"import {mod}")

    return ("\n".join(prelude + cleaned)) + "\n"


def check_markdown_file(md_path: Path) -> Tuple[int, List[str]]:
    text = md_path.read_text(encoding="utf-8")
    errors: List[str] = []
    checked = 0

    for idx, match in enumerate(FENCE_RE.finditer(text), start=1):
        raw_code = match.group("code")
        start_line = text.count("\n", 0, match.start()) + 1

        if "# snippet: ignore" in raw_code or is_host_python_snippet(raw_code):
            continue

        checked += 1

        if LET_DECL_RE.search(raw_code):
            errors.append(f"{md_path}:{start_line} [block #{idx}]: invalid `let` declaration found")

        for needle, hint in BANNED_CALLS:
            if needle in raw_code:
                errors.append(
                    f"{md_path}:{start_line} [block #{idx}]: banned phantom call `{needle}` ({hint})"
                )

        normalized = normalize_fragment_for_parse(raw_code)
        if not normalized.strip():
            continue

        try:
            src_lines = normalized.splitlines(keepends=True)
            validate_indentation(src_lines, f"{md_path.name}:{start_line}")
            src_lines = TNSXTranspiler(base_dir=str(md_path.parent)).transpile(src_lines)
            Parser().parse(src_lines, validate=False)
        except Exception as exc:
            errors.append(
                f"{md_path}:{start_line} [block #{idx}]: parse failure: {type(exc).__name__}: {exc}"
            )

    return checked, errors


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify TensorLang snippets in markdown docs.")
    ap.add_argument(
        "paths",
        nargs="*",
        default=["docs"],
        help="Markdown files or directories to scan (default: docs)",
    )
    args = ap.parse_args(argv)

    md_files: List[Path] = []
    for raw in args.paths:
        p = (REPO_ROOT / raw).resolve() if not Path(raw).is_absolute() else Path(raw)
        if p.is_file() and p.suffix.lower() == ".md":
            md_files.append(p)
        elif p.is_dir():
            md_files.extend(sorted(p.rglob("*.md")))

    total_snippets = 0
    all_errors: List[str] = []
    for md in md_files:
        cnt, errs = check_markdown_file(md)
        total_snippets += cnt
        all_errors.extend(errs)

    print(
        f"[verify_docs_snippets] Checked {total_snippets} TensorLang snippets across "
        f"{len(md_files)} markdown files — {len(all_errors)} error(s)."
    )
    for err in all_errors:
        print(f"  ERROR: {err}")

    return 1 if all_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
