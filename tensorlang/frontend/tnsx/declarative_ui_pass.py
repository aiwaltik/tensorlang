# tensorlang/frontend/tnsx/declarative_ui_pass.py
import re
from typing import Any, Dict, List, Optional, Tuple, Union

from .tcss_parser import TCSSStyleSheet, normalize_color_name, parse_css_unit

DECLARATIVE_WIDGET_CONSTRUCTORS: Tuple[str, ...] = (
    "Window",
    "FlexBox",
    "FlexRow",
    "FlexCol",
    "Grid",
    "Panel",
    "Card",
    "Button",
    "IconButton",
    "Label",
    "Heading",
    "Badge",
    "StatusBar",
    "ProgressBar",
    "Box",
    "Text",
    "Checkbox",
    "Slider",
    "Input",
    "Icon",
    "DesktopIcon",
)

WIDGET_DEFAULT_DIMENSIONS: Dict[str, Tuple[int, int]] = {
    "Window": (260, 164),
    "FlexBox": (320, 182),
    "FlexRow": (248, 24),
    "FlexCol": (248, 60),
    "Grid": (320, 182),
    "Panel": (120, 40),
    "Card": (120, 64),
    "Button": (60, 14),
    "IconButton": (36, 24),
    "Label": (64, 10),
    "Heading": (80, 12),
    "Badge": (48, 12),
    "StatusBar": (248, 14),
    "ProgressBar": (140, 10),
    "DesktopIcon": (44, 38),
}

WIDGET_TAG_FALLBACKS: Dict[str, Tuple[str, ...]] = {
    "FlexRow": ("FlexRow", "Row", "Box"),
    "FlexCol": ("FlexCol", "Col", "Column", "Box"),
    "Card": ("Card", "Panel", "Box"),
    "Panel": ("Panel", "Box"),
    "Label": ("Label", "Text"),
    "ProgressBar": ("ProgressBar", "Progress"),
}


def _strip_comments_preserving_strings(text: str) -> str:
    """Removes # line comments outside of string literals while keeping newlines."""
    out: List[str] = []
    in_quote: Optional[str] = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                out.append(text[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _collapse_multiline_expr(expr: str) -> str:
    """Collapses newlines and extra whitespace outside of string literals into single spaces."""
    cleaned = _strip_comments_preserving_strings(expr).strip()
    out: List[str] = []
    in_quote: Optional[str] = None
    prev_space = False
    i = 0
    n = len(cleaned)
    while i < n:
        ch = cleaned[i]
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                out.append(cleaned[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            prev_space = False
            out.append(ch)
            i += 1
            continue
        if ch in (" ", "\t", "\r", "\n"):
            if not prev_space and out and out[-1] not in ("(", "["):
                out.append(" ")
            prev_space = True
            i += 1
            continue
        if ch in (")", "]", ",") and out and out[-1] == " ":
            out.pop()
        prev_space = False
        out.append(ch)
        i += 1
    return "".join(out).strip()


def split_balanced_args(arg_str: str) -> List[str]:
    """
    Splits a comma-separated argument string at top-level depth 0,
    respecting balanced (), [], {}, and string literals ("...", '...').
    """
    cleaned = _strip_comments_preserving_strings(arg_str)
    args: List[str] = []
    cur: List[str] = []
    paren_depth = 0
    bracket_depth = 0
    brace_depth = 0
    in_quote: Optional[str] = None

    i = 0
    n = len(cleaned)
    while i < n:
        ch = cleaned[i]
        if in_quote:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                cur.append(cleaned[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            in_quote = ch
            cur.append(ch)
            i += 1
            continue

        if ch == "(":
            paren_depth += 1
            cur.append(ch)
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
            cur.append(ch)
        elif ch == "[":
            bracket_depth += 1
            cur.append(ch)
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            cur.append(ch)
        elif ch == "{":
            brace_depth += 1
            cur.append(ch)
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
            cur.append(ch)
        elif ch == "," and paren_depth == 0 and bracket_depth == 0 and brace_depth == 0:
            piece = _collapse_multiline_expr("".join(cur))
            if piece:
                args.append(piece)
            cur = []
        else:
            cur.append(ch)
        i += 1

    tail = _collapse_multiline_expr("".join(cur))
    if tail:
        args.append(tail)
    return args


def _find_matching_paren(text: str, open_pos: int) -> int:
    """Finds the matching ')' for '(' at open_pos, respecting strings and # comments."""
    depth = 0
    in_quote: Optional[str] = None
    i = open_pos
    n = len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _expand_variadic_add_in_text(text: str) -> str:
    """
    Transforms all `.add(a, b, c, ...)` calls (including nested and multi-line calls)
    into chained single-argument `.add(a).add(b).add(c)` calls.
    """
    out: List[str] = []
    in_quote: Optional[str] = None
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                out.append(text[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue

        if ch == "#":
            while i < n and text[i] != "\n":
                out.append(text[i])
                i += 1
            continue

        # Check for `.add(` with optional whitespace between `add` and `(`
        if ch == "." and text.startswith(".add", i):
            after_add = i + 4
            if after_add < n and (text[after_add].isalnum() or text[after_add] == "_"):
                out.append(ch)
                i += 1
                continue
            ws_idx = after_add
            while ws_idx < n and text[ws_idx] in (" ", "\t"):
                ws_idx += 1
            if ws_idx < n and text[ws_idx] == "(":
                close_idx = _find_matching_paren(text, ws_idx)
                if close_idx != -1:
                    inner_raw = text[ws_idx + 1 : close_idx]
                    # Recursively expand any nested `.add(...)` inside arguments first
                    inner_expanded = _expand_variadic_add_in_text(inner_raw)
                    args = split_balanced_args(inner_expanded)
                    if len(args) >= 2:
                        chained = "".join(f".add({arg})" for arg in args)
                        out.append(chained)
                        i = close_idx + 1
                        continue
                    elif len(args) == 1:
                        out.append(f".add({args[0]})")
                        i = close_idx + 1
                        continue
                    else:
                        out.append(".add()")
                        i = close_idx + 1
                        continue

        out.append(ch)
        i += 1

    return "".join(out)


def expand_variadic_add(source: Union[str, List[str]]) -> Union[str, List[str]]:
    """
    Expands variadic `.add(a, b, c)` calls into `.add(a).add(b).add(c)`.
    Accepts either a source string or a list of source lines and returns the same type.
    """
    if isinstance(source, list):
        joined = "\n".join(source)
        expanded = _expand_variadic_add_in_text(joined)
        return expanded.splitlines()
    if isinstance(source, str):
        return _expand_variadic_add_in_text(source)
    return source


def get_compiled_widget_style(
    stylesheet: Optional[TCSSStyleSheet],
    widget_type: str,
    cls_name: str = "",
    id_name: str = "",
    state: str = "",
    parent_tag: str = "",
) -> Dict[str, Any]:
    """
    Queries a TCSSStyleSheet for a declarative widget constructor (e.g. 'Window', 'FlexRow',
    'Button', 'Card') and returns a normalized dictionary of compiled TCSS v4.0 widget properties:
      padding, margin, gap, bg, fg, acc, grow, cols, radius, shadow, text-align, align-self,
      width, height, plus all raw resolved CSS declarations.
    """
    raw: Dict[str, str] = {}
    if stylesheet is not None:
        candidate_tags = WIDGET_TAG_FALLBACKS.get(widget_type, (widget_type,))
        for tag in reversed(candidate_tags):
            tag_rules = stylesheet.get_style(
                tag,
                cls_name="",
                elem_id="",
                state=state,
                parent_tag=parent_tag,
            )
            raw.update(tag_rules)
        if widget_type == "Card" and not cls_name:
            card_cls_rules = stylesheet.get_style(
                widget_type,
                cls_name="card",
                elem_id=id_name,
                state=state,
                parent_tag=parent_tag,
            )
            raw.update(card_cls_rules)
        specific = stylesheet.get_style(
            widget_type,
            cls_name=cls_name,
            elem_id=id_name,
            state=state,
            parent_tag=parent_tag,
        )
        raw.update(specific)

    def _to_int(key_names: Tuple[str, ...], default: int = 0) -> int:
        for k in key_names:
            if k in raw and raw[k] != "":
                return parse_css_unit(raw[k])
        return default

    def _to_color(key_names: Tuple[str, ...], default: str = "") -> str:
        for k in key_names:
            if k in raw and raw[k] != "":
                return normalize_color_name(raw[k])
        return default

    padding_val = _to_int(("padding", "padding-top", "padding-left"), 0)
    margin_val = _to_int(("margin", "margin-top", "margin-left"), 0)
    gap_val = _to_int(("gap", "grid-gap", "row-gap", "column-gap"), 0)
    grow_val = _to_int(("grow", "flex-grow"), 0)
    cols_val = _to_int(("cols", "columns"), 0)
    radius_val = _to_int(("radius", "border-radius"), 0)

    shadow_raw = str(raw.get("shadow", raw.get("box-shadow", "0"))).strip().lower()
    shadow_val = 0 if shadow_raw in ("0", "none", "false", "") else 1

    text_align_val = str(raw.get("text-align", raw.get("align", "left"))).strip().lower()
    if text_align_val not in ("left", "center", "right"):
        text_align_val = "left"

    align_self_val = str(raw.get("align-self", "auto")).strip().lower()

    compiled: Dict[str, Any] = dict(raw)
    compiled.update(
        {
            "widget_type": widget_type,
            "padding": padding_val,
            "margin": margin_val,
            "gap": gap_val,
            "bg": _to_color(("bg", "background-color", "background"), ""),
            "fg": _to_color(("fg", "color", "text-color"), ""),
            "acc": _to_color(("acc", "accent-color", "border-color"), ""),
            "grow": grow_val,
            "cols": cols_val,
            "radius": radius_val,
            "border-radius": radius_val,
            "shadow": shadow_val,
            "box-shadow": shadow_val,
            "text-align": text_align_val,
            "align": text_align_val,
            "align-self": align_self_val,
            "width": _to_int(("width",), 0),
            "height": _to_int(("height",), 0),
        }
    )
    return compiled


def _collect_raw_widget_rules(
    stylesheet: TCSSStyleSheet,
    widget_type: str,
    cls_name: str = "",
    id_name: str = "",
) -> Dict[str, str]:
    """Returns only the explicitly declared TCSS properties matching widget_type + cls_name."""
    raw: Dict[str, str] = {}
    if widget_type:
        candidate_tags = WIDGET_TAG_FALLBACKS.get(widget_type, (widget_type,))
        for tag in reversed(candidate_tags):
            raw.update(stylesheet.get_style(tag, cls_name="", elem_id=""))
        if widget_type == "Card" and not cls_name:
            raw.update(stylesheet.get_style(widget_type, cls_name="card", elem_id=id_name))
        raw.update(stylesheet.get_style(widget_type, cls_name=cls_name, elem_id=id_name))
    else:
        raw.update(stylesheet.get_style("", cls_name=cls_name, elem_id=id_name))
    return raw


def _find_matching_open_paren(text: str, close_pos: int) -> int:
    """Finds the matching '(' for ')' at close_pos, scanning backwards."""
    depth = 0
    in_quote: Optional[str] = None
    i = close_pos
    while i >= 0:
        ch = text[i]
        if in_quote:
            if ch == in_quote and (i == 0 or text[i - 1] != "\\"):
                in_quote = None
            i -= 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i -= 1
            continue
        if ch == ")":
            depth += 1
        elif ch == "(":
            depth -= 1
            if depth == 0:
                return i
        i -= 1
    return -1


def _infer_receiver_widget(
    text: str,
    dot_pos: int,
    var_widget_types: Dict[str, str],
) -> Tuple[str, List[str]]:
    """Walks backwards across chained calls before `.cls(...)` to infer widget type and ctor args."""
    pos = dot_pos - 1
    while pos >= 0 and text[pos] in (" ", "\t"):
        pos -= 1

    while pos >= 0 and text[pos] == ")":
        open_p = _find_matching_open_paren(text, pos)
        if open_p == -1:
            break
        ident_end = open_p
        k = open_p - 1
        while k >= 0 and text[k] in (" ", "\t"):
            k -= 1
        ident_end = k + 1
        while k >= 0 and (text[k].isalnum() or text[k] == "_"):
            k -= 1
        ident_start = k + 1
        ident = text[ident_start:ident_end]
        prev = ident_start - 1
        while prev >= 0 and text[prev] in (" ", "\t"):
            prev -= 1
        if prev >= 0 and text[prev] == ".":
            pos = prev - 1
            while pos >= 0 and text[pos] in (" ", "\t"):
                pos -= 1
            continue
        if ident in DECLARATIVE_WIDGET_CONSTRUCTORS:
            args = split_balanced_args(text[open_p + 1 : pos])
            return ident, args
        return "", []

    ident_end = pos + 1
    k = pos
    while k >= 0 and (text[k].isalnum() or text[k] == "_"):
        k -= 1
    ident = text[k + 1 : ident_end]
    if ident in var_widget_types:
        return var_widget_types[ident], []
    return "", []


def _format_tcss_color_expr(val: str) -> str:
    s = val.strip()
    if s.startswith(("color.", "0x")) or s.isdigit():
        return s
    return f"color.{s.upper()}"


def _bind_cls_modifiers_in_text(text: str, stylesheet: TCSSStyleSheet) -> str:
    """Rewrites `.cls("class-name")` chains with compile-time TCSS property method calls."""
    if ".cls" not in text:
        return text

    cleaned = _strip_comments_preserving_strings(text)
    var_widget_types: Dict[str, str] = {}
    assign_pat = re.compile(
        r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*("
        + "|".join(DECLARATIVE_WIDGET_CONSTRUCTORS)
        + r")\s*\(",
        flags=re.MULTILINE,
    )
    for m in assign_pat.finditer(cleaned):
        var_widget_types[m.group(1)] = m.group(2)

    out: List[str] = []
    in_quote: Optional[str] = None
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                out.append(text[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue

        if ch == "#":
            while i < n and text[i] != "\n":
                out.append(text[i])
                i += 1
            continue

        if ch == "." and text.startswith(".cls", i):
            after_cls = i + 4
            if after_cls < n and (text[after_cls].isalnum() or text[after_cls] == "_"):
                out.append(ch)
                i += 1
                continue
            ws_idx = after_cls
            while ws_idx < n and text[ws_idx] in (" ", "\t"):
                ws_idx += 1
            if ws_idx < n and text[ws_idx] == "(":
                close_idx = _find_matching_paren(text, ws_idx)
                if close_idx != -1:
                    cls_arg = text[ws_idx + 1 : close_idx].strip()
                    if (
                        len(cls_arg) >= 2
                        and cls_arg[0] in ('"', "'")
                        and cls_arg[-1] == cls_arg[0]
                    ):
                        cls_name = cls_arg[1:-1].strip()
                        if cls_name:
                            w_type, ctor_args = _infer_receiver_widget(text, i, var_widget_types)
                            raw_defined = _collect_raw_widget_rules(stylesheet, w_type, cls_name=cls_name)
                            style = get_compiled_widget_style(stylesheet, w_type, cls_name=cls_name)
                            mods: List[str] = []

                            if any(k in raw_defined for k in ("padding", "padding-top", "padding-left")):
                                mods.append(f".padding({style['padding']})")
                            if any(k in raw_defined for k in ("margin", "margin-top", "margin-left")):
                                mods.append(f".margin({style['margin']})")
                            if (
                                any(k in raw_defined for k in ("gap", "grid-gap", "row-gap", "column-gap"))
                                and w_type in ("Window", "FlexBox", "FlexRow", "FlexCol", "Grid", "Panel", "Card", "StatusBar")
                            ):
                                mods.append(f".gap({style['gap']})")
                            if any(k in raw_defined for k in ("grow", "flex-grow")):
                                mods.append(f".grow({style['grow']})")
                            if any(k in raw_defined for k in ("col-span", "grid-column-span")):
                                span_v = parse_css_unit(
                                    raw_defined.get("col-span", raw_defined.get("grid-column-span", "1"))
                                )
                                mods.append(f".span({span_v})")

                            if "width" in raw_defined or "height" in raw_defined:
                                def_w, def_h = WIDGET_DEFAULT_DIMENSIONS.get(w_type, (80, 16))
                                if (
                                    w_type == "Button"
                                    and ctor_args
                                    and len(ctor_args[0]) >= 2
                                    and ctor_args[0][0] in ('"', "'")
                                    and ctor_args[0][-1] == ctor_args[0][0]
                                ):
                                    def_w = len(ctor_args[0][1:-1]) * 8 + 12
                                elif (
                                    w_type in ("Label", "Heading")
                                    and ctor_args
                                    and len(ctor_args[0]) >= 2
                                    and ctor_args[0][0] in ('"', "'")
                                    and ctor_args[0][-1] == ctor_args[0][0]
                                ):
                                    def_w = max(8, len(ctor_args[0][1:-1]) * 8)
                                w_val = style["width"] if ("width" in raw_defined and style["width"] > 0) else def_w
                                h_val = style["height"] if ("height" in raw_defined and style["height"] > 0) else def_h
                                mods.append(f".size({w_val}, {h_val})")

                            if any(k in raw_defined for k in ("x", "left", "y", "top")):
                                x_val = parse_css_unit(raw_defined.get("x", raw_defined.get("left", "0")))
                                y_val = parse_css_unit(raw_defined.get("y", raw_defined.get("top", "0")))
                                mods.append(f".pos({x_val}, {y_val})")

                            if style.get("bg") and w_type not in ("FlexBox", "FlexRow", "FlexCol", "Grid"):
                                mods.append(f".bg({_format_tcss_color_expr(style['bg'])})")
                            if style.get("fg") and w_type not in ("Window", "FlexBox", "FlexRow", "FlexCol", "Grid"):
                                mods.append(f".fg({_format_tcss_color_expr(style['fg'])})")
                            if style.get("acc") and w_type == "Window":
                                mods.append(f".accent({_format_tcss_color_expr(style['acc'])})")

                            line_end = text.find("\n", close_idx + 1)
                            if line_end == -1:
                                line_end = n
                            line_tail = text[close_idx + 1 : line_end]
                            filtered_mods = [m_call for m_call in mods if m_call not in line_tail]

                            out.append(text[i : close_idx + 1])
                            if filtered_mods:
                                out.append("".join(filtered_mods))
                            i = close_idx + 1
                            continue

        out.append(ch)
        i += 1

    return "".join(out)


def apply_tcss_to_declarative_calls(
    source: Union[str, List[str]],
    stylesheet: Optional[TCSSStyleSheet] = None,
) -> Union[str, List[str]]:
    """
    Expands variadic `.add(...)` calls and binds compile-time TCSS v4.0/v5.0 rules
    to declarative widget constructors when a stylesheet is provided.
    """
    expanded = expand_variadic_add(source)
    if stylesheet is None:
        return expanded

    is_list = isinstance(expanded, list)
    text = "\n".join(expanded) if is_list else str(expanded)

    # Support inline `tcss("prop", "Widget", ".cls")` or zero-arg style defaults if used
    tcss_call_pat = re.compile(
        r'\btcss_prop\(\s*["\']([^"\']+)["\']\s*,\s*["\']([^"\']+)["\'](?:\s*,\s*["\']([^"\']*)["\'])?\s*\)'
    )

    def _replace_tcss_prop(match: re.Match) -> str:
        prop_name = match.group(1).strip()
        w_type = match.group(2).strip()
        c_name = (match.group(3) or "").strip()
        style_map = get_compiled_widget_style(stylesheet, w_type, cls_name=c_name)
        val = style_map.get(prop_name, 0)
        if isinstance(val, int):
            return str(val)
        if isinstance(val, str) and val.isdigit():
            return val
        return f'"{val}"'

    text = tcss_call_pat.sub(_replace_tcss_prop, text)
    if stylesheet.styles:
        text = _bind_cls_modifiers_in_text(text, stylesheet)
    return text.splitlines() if is_list else text


class DeclarativeUIPass:
    """
    Compiler frontend pass for LamaOS v4.0 Declarative UI (`ui_declarative.tns`)
    and TCSS v4.0 compile-time style binding.
    """

    def __init__(self, stylesheet: Optional[TCSSStyleSheet] = None):
        self.stylesheet = stylesheet
        self.discovered_widgets: List[Dict[str, Any]] = []

    def set_stylesheet(self, stylesheet: Optional[TCSSStyleSheet]) -> None:
        self.stylesheet = stylesheet

    def expand_variadic_add(self, source: Union[str, List[str]]) -> Union[str, List[str]]:
        return expand_variadic_add(source)

    def get_compiled_widget_style(
        self,
        widget_type: str,
        cls_name: str = "",
        id_name: str = "",
        state: str = "",
        parent_tag: str = "",
    ) -> Dict[str, Any]:
        return get_compiled_widget_style(
            self.stylesheet,
            widget_type=widget_type,
            cls_name=cls_name,
            id_name=id_name,
            state=state,
            parent_tag=parent_tag,
        )

    def inspect_widget_constructors(self, source: Union[str, List[str]]) -> List[Dict[str, Any]]:
        """Scans source for declarative widget constructor calls and resolves their TCSS styles."""
        text = "\n".join(source) if isinstance(source, list) else str(source)
        cleaned = _strip_comments_preserving_strings(text)
        found: List[Dict[str, Any]] = []
        pattern = re.compile(
            r"\b(" + "|".join(DECLARATIVE_WIDGET_CONSTRUCTORS) + r")\s*\("
        )
        for match in pattern.finditer(cleaned):
            w_type = match.group(1)
            open_idx = match.end() - 1
            close_idx = _find_matching_paren(cleaned, open_idx)
            args_str = cleaned[open_idx + 1 : close_idx] if close_idx != -1 else ""
            args = split_balanced_args(args_str)
            cls_name = ""
            id_name = ""
            for a in args:
                if a.startswith(("cls=", "class=")):
                    cls_name = a.split("=", 1)[1].strip().strip("\"'")
                elif a.startswith("id="):
                    id_name = a.split("=", 1)[1].strip().strip("\"'")
            # Also detect chained `.cls("...")` / `.id("...")` following the constructor
            if close_idx != -1:
                tail_pos = close_idx + 1
                while tail_pos < len(cleaned):
                    while tail_pos < len(cleaned) and cleaned[tail_pos] in (" ", "\t"):
                        tail_pos += 1
                    if tail_pos >= len(cleaned) or cleaned[tail_pos] != ".":
                        break
                    m_chain = re.match(r"\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", cleaned[tail_pos:])
                    if not m_chain:
                        break
                    m_name = m_chain.group(1)
                    c_open = tail_pos + m_chain.end() - 1
                    c_close = _find_matching_paren(cleaned, c_open)
                    if c_close == -1:
                        break
                    c_arg = cleaned[c_open + 1 : c_close].strip().strip("\"'")
                    if m_name == "cls" and c_arg and not cls_name:
                        cls_name = c_arg
                    elif m_name == "id" and c_arg and not id_name:
                        id_name = c_arg
                    tail_pos = c_close + 1
            style = self.get_compiled_widget_style(w_type, cls_name=cls_name, id_name=id_name)
            entry = {
                "widget": w_type,
                "args": args,
                "class": cls_name,
                "id": id_name,
                "style": style,
            }
            found.append(entry)
        self.discovered_widgets = found
        return found

    def apply_tcss_to_declarative_calls(
        self,
        source: Union[str, List[str]],
        stylesheet: Optional[TCSSStyleSheet] = None,
    ) -> Union[str, List[str]]:
        eff_sheet = stylesheet if stylesheet is not None else self.stylesheet
        expanded = apply_tcss_to_declarative_calls(source, stylesheet=eff_sheet)
        if eff_sheet is not None:
            self.inspect_widget_constructors(expanded)
        return expanded

    def run(
        self,
        source: Union[str, List[str]],
        stylesheet: Optional[TCSSStyleSheet] = None,
    ) -> Union[str, List[str]]:
        return self.apply_tcss_to_declarative_calls(source, stylesheet=stylesheet)

    def transform(
        self,
        source: Union[str, List[str]],
        stylesheet: Optional[TCSSStyleSheet] = None,
    ) -> Union[str, List[str]]:
        return self.apply_tcss_to_declarative_calls(source, stylesheet=stylesheet)
