# tensorlang/frontend/parser/indentation.py
from typing import List
from .lexer import strip_inline_comment as _clean_comment, count_bracket_delta as _count_bracket_delta

def validate_indentation(lines: List[str], filename: str = "<string>") -> None:
    """
    Validates Python-like indentation rules across source lines.
    Raises IndentationError on unexpected indent, unindent mismatch,
    or missing indented block after ':'.
    """
    indent_stack = [0]
    expect_block_indent = False
    open_brackets = 0
    last_block_line_num = 0
    last_block_stmt = ""
    in_multiline = None
    in_line_continuation = False

    for line_idx, raw_line in enumerate(lines):
        line_num = line_idx + 1
        line = raw_line.rstrip('\r\n')
        stripped = line.strip()

        if in_multiline:
            if in_multiline in line:
                in_multiline = None
            continue

        if not stripped or stripped.startswith('#'):
            continue

        if in_line_continuation:
            clean_cont = _clean_comment(line)
            open_brackets += _count_bracket_delta(clean_cont)
            in_line_continuation = clean_cont.rstrip().endswith('\\')
            if not in_line_continuation and clean_cont.strip().endswith(':'):
                expect_block_indent = True
                last_block_line_num = line_num
                last_block_stmt = clean_cont.strip()
            continue

        # Handle multiline string/docstring opener
        if stripped.startswith("'''") or stripped.startswith('"""'):
            quote = stripped[:3]
            expanded = line.expandtabs(4)
            indent = len(expanded) - len(expanded.lstrip(' '))

            if expect_block_indent:
                if indent <= indent_stack[-1]:
                    raise IndentationError(
                        f"{filename}:{line_num}: expected an indented block after '{last_block_stmt}' on line {last_block_line_num}"
                    )
                indent_stack.append(indent)
                expect_block_indent = False
            else:
                if indent > indent_stack[-1]:
                    raise IndentationError(
                        f"{filename}:{line_num}: unexpected indent"
                    )
                elif indent < indent_stack[-1]:
                    while indent_stack and indent_stack[-1] > indent:
                        indent_stack.pop()
                    if not indent_stack or indent_stack[-1] != indent:
                        raise IndentationError(
                            f"{filename}:{line_num}: unindent does not match any outer indentation level"
                        )

            if quote not in stripped[3:]:
                in_multiline = quote
            continue

        clean_line = _clean_comment(line)
        if not clean_line.strip():
            continue

        if open_brackets > 0:
            open_brackets += _count_bracket_delta(clean_line)
            if open_brackets <= 0:
                open_brackets = 0
                if clean_line.strip().endswith(':'):
                    expect_block_indent = True
            continue

        # Handle TNSX tags if present
        if stripped.startswith('<'):
            expanded = line.expandtabs(4)
            indent = len(expanded) - len(expanded.lstrip(' '))
            if expect_block_indent:
                if indent > indent_stack[-1]:
                    indent_stack.append(indent)
                    expect_block_indent = False
            continue

        expanded = line.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip(' '))

        if expect_block_indent:
            if indent <= indent_stack[-1]:
                raise IndentationError(
                    f"{filename}:{line_num}: expected an indented block after '{last_block_stmt}' on line {last_block_line_num}"
                )
            indent_stack.append(indent)
            expect_block_indent = False
        else:
            if indent > indent_stack[-1]:
                raise IndentationError(
                    f"{filename}:{line_num}: unexpected indent"
                )
            elif indent < indent_stack[-1]:
                while indent_stack and indent_stack[-1] > indent:
                    indent_stack.pop()
                if not indent_stack or indent_stack[-1] != indent:
                    raise IndentationError(
                        f"{filename}:{line_num}: unindent does not match any outer indentation level"
                    )

        clean_stripped = clean_line.strip()
        if clean_stripped.endswith(':') and any(
            clean_stripped.startswith(kw) for kw in (
                'def ', 'class ', 'if ', 'if(', 'elif ', 'elif(', 'else:', 'while ', 'while(', 'for ',
                'try:', 'except:', 'except ', 'except(', 'finally:',
                'match ', 'match(', 'case ', 'case(', 'default:'
            )
        ):
            expect_block_indent = True
            last_block_line_num = line_num
            last_block_stmt = clean_stripped

        open_brackets += _count_bracket_delta(clean_line)
        in_line_continuation = clean_stripped.endswith('\\')

        for q in ("'''", '"""'):
            if q in clean_line:
                q_pos = clean_line.find(q)
                if q not in clean_line[q_pos + 3:]:
                    in_multiline = q
                    break

    if expect_block_indent:
        raise IndentationError(
            f"{filename}:{last_block_line_num}: expected an indented block after '{last_block_stmt}'"
        )
