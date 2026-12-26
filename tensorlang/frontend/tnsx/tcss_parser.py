# tensorlang/frontend/tnsx/tcss_parser.py
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from tensorlang.frontend.parser.lexer import safe_eval_int as _lexer_safe_eval_int

VGA_COLOR_MAP: Dict[str, str] = {
    "black": "BLACK",
    "blue": "BLUE",
    "green": "GREEN",
    "cyan": "CYAN",
    "red": "RED",
    "magenta": "MAGENTA",
    "brown": "BROWN",
    "light_gray": "LIGHT_GRAY",
    "lightgray": "LIGHT_GRAY",
    "light_grey": "LIGHT_GRAY",
    "lightgrey": "LIGHT_GRAY",
    "dark_gray": "DARK_GRAY",
    "darkgray": "DARK_GRAY",
    "dark_grey": "DARK_GRAY",
    "darkgrey": "DARK_GRAY",
    "light_blue": "LIGHT_BLUE",
    "lightblue": "LIGHT_BLUE",
    "light_green": "LIGHT_GREEN",
    "lightgreen": "LIGHT_GREEN",
    "light_cyan": "LIGHT_CYAN",
    "lightcyan": "LIGHT_CYAN",
    "light_red": "LIGHT_RED",
    "lightred": "LIGHT_RED",
    "light_magenta": "LIGHT_MAGENTA",
    "lightmagenta": "LIGHT_MAGENTA",
    "yellow": "YELLOW",
    "white": "WHITE",
}

NUMERIC_PIXEL_PROPS = {
    "width",
    "height",
    "min-width",
    "min-height",
    "max-width",
    "max-height",
    "x",
    "y",
    "left",
    "top",
    "right",
    "bottom",
    "gap",
    "grid-gap",
    "row-gap",
    "column-gap",
    "border-width",
    "flex-grow",
    "flex-shrink",
    "flex-basis",
    "z-index",
    "col-span",
    "row-span",
    "grid-column-span",
    "grid-row-span",
    "columns",
    "rows",
    "border-radius",
    "radius",
    "grow",
    "cols",
}

PSEUDO_STATE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "hover": ("hover",),
    "pressed": ("pressed", "active"),
    "active": ("active", "pressed"),
    "focused": ("focused", "focus"),
    "focus": ("focus", "focused"),
    "disabled": ("disabled",),
    "checked": ("checked",),
}


def normalize_color_name(val: str) -> str:
    """Нормализует имя цвета VGA к верхнему регистру (например, light-cyan -> LIGHT_CYAN)."""
    if not isinstance(val, str):
        return str(val)
    cleaned = val.strip()
    key = cleaned.lower().replace("-", "_")
    return VGA_COLOR_MAP.get(key, cleaned)


def _split_css_tokens(val: str) -> List[str]:
    """Разбивает CSS-строку по пробелам вне круглых скобок (сохраняя calc(...) единым токеном)."""
    tokens: List[str] = []
    cur: List[str] = []
    depth = 0
    for ch in val.strip():
        if ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch.isspace() and depth == 0:
            if cur:
                tokens.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        tokens.append("".join(cur))
    return tokens


def _split_top_level_args(arg_str: str, sep: str = ",") -> List[str]:
    """Splits a function argument string by `sep` at parenthesis depth 0."""
    parts: List[str] = []
    cur: List[str] = []
    depth = 0
    for ch in arg_str:
        if ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == sep and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur or arg_str.endswith(sep):
        tail = "".join(cur).strip()
        if tail:
            parts.append(tail)
    return parts


def _eval_css_math_funcs(expr: str, parent_span: int = 320) -> str:
    """Evaluates nested min(...), max(...), and clamp(...) inside a CSS expression."""
    cur = expr
    fn_pat = re.compile(r"\b(min|max|clamp)\s*\(", re.IGNORECASE)
    for _ in range(12):
        match = fn_pat.search(cur)
        if not match:
            break
        fn_name = match.group(1).lower()
        open_idx = match.end() - 1
        depth = 0
        close_idx = -1
        for i in range(open_idx, len(cur)):
            if cur[i] == "(":
                depth += 1
            elif cur[i] == ")":
                depth -= 1
                if depth == 0:
                    close_idx = i
                    break
        if close_idx == -1:
            break
        inner_args_str = cur[open_idx + 1 : close_idx]
        raw_args = _split_top_level_args(inner_args_str, ",")
        vals = [parse_css_unit(a, parent_span=parent_span) for a in raw_args if a]
        if not vals:
            rep = "0"
        elif fn_name == "min":
            rep = str(min(vals))
        elif fn_name == "max":
            rep = str(max(vals))
        elif fn_name == "clamp":
            if len(vals) >= 3:
                lo_v, mid_v, hi_v = vals[0], vals[1], vals[2]
                rep = str(max(lo_v, min(mid_v, hi_v)))
            elif len(vals) == 2:
                rep = str(max(vals[0], vals[1]))
            else:
                rep = str(vals[0])
        else:
            rep = "0"
        cur = cur[: match.start()] + rep + cur[close_idx + 1 :]
    return cur


def safe_eval_int(expr: Any, parent_span: int = 320) -> Optional[int]:
    """Evaluates integer arithmetic expressions including CSS min/max/clamp."""
    if isinstance(expr, int) and not isinstance(expr, bool):
        return expr
    s = str(expr).strip()
    if not s:
        return None
    if any(fn in s.lower() for fn in ("min(", "max(", "clamp(")):
        s = _eval_css_math_funcs(s, parent_span=parent_span)
    return _lexer_safe_eval_int(s)


def _eval_css_units_in_expr(expr: str, parent_span: int = 320) -> str:
    """Replaces %, vw, vh, px units and single-slash division in an arithmetic string."""
    inner = expr
    if any(fn in inner.lower() for fn in ("min(", "max(", "clamp(")):
        inner = _eval_css_math_funcs(inner, parent_span=parent_span)
    inner = re.sub(
        r"(-?\d+(?:\.\d+)?)\s*%",
        lambda m: str(int((parent_span * float(m.group(1))) // 100)),
        inner,
    )
    inner = re.sub(
        r"(-?\d+(?:\.\d+)?)\s*vw\b",
        lambda m: str(int((320 * float(m.group(1))) // 100)),
        inner,
        flags=re.IGNORECASE,
    )
    inner = re.sub(
        r"(-?\d+(?:\.\d+)?)\s*vh\b",
        lambda m: str(int((200 * float(m.group(1))) // 100)),
        inner,
        flags=re.IGNORECASE,
    )
    inner = re.sub(
        r"(-?\d+(?:\.\d+)?)\s*px\b",
        lambda m: str(int(float(m.group(1)))),
        inner,
        flags=re.IGNORECASE,
    )
    inner = re.sub(r"(?<!/)/(?!/)", "//", inner)
    return inner


def parse_css_unit(val: Any, parent_span: int = 320) -> int:
    """
    Вычисляет значение CSS-единицы (px, %, vw, vh, calc(...), min(...), max(...), clamp(...), auto)
    в целочисленные пиксели.
    """
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, float):
        return int(val)
    if val is None:
        return 0

    s = str(val).strip()
    if not s or s.lower() in ("auto", "none"):
        return 0

    low = s.lower()
    if low.startswith(("min(", "max(", "clamp(")) and s.endswith(")"):
        resolved = _eval_css_math_funcs(s, parent_span=parent_span)
        if resolved != s:
            return parse_css_unit(resolved, parent_span=parent_span)

    if low.startswith("calc(") and s.endswith(")"):
        inner = _eval_css_units_in_expr(s[5:-1].strip(), parent_span=parent_span)
        res = safe_eval_int(inner, parent_span=parent_span)
        if res is not None:
            return int(res)
        return 0

    if any(fn in low for fn in ("min(", "max(", "clamp(")):
        resolved = _eval_css_math_funcs(s, parent_span=parent_span)
        if resolved != s:
            return parse_css_unit(resolved, parent_span=parent_span)

    if low.endswith("px") and not any(op in s[:-2] for op in ("+", "*", "/", "%")):
        num_str = s[:-2].strip()
        res = safe_eval_int(num_str, parent_span=parent_span)
        if res is not None:
            return int(res)
        try:
            return int(float(num_str))
        except ValueError:
            pass

    if low.endswith("%") and not any(op in s[:-1] for op in ("+", "-", "*", "/")):
        num_str = s[:-1].strip()
        try:
            return int((parent_span * float(num_str)) // 100)
        except ValueError:
            return 0

    if low.endswith("vw") and not any(op in s[:-2] for op in ("+", "-", "*", "/")):
        num_str = s[:-2].strip()
        try:
            return int((320 * float(num_str)) // 100)
        except ValueError:
            return 0

    if low.endswith("vh") and not any(op in s[:-2] for op in ("+", "-", "*", "/")):
        num_str = s[:-2].strip()
        try:
            return int((200 * float(num_str)) // 100)
        except ValueError:
            return 0

    expr_clean = _eval_css_units_in_expr(s, parent_span=parent_span)
    res = safe_eval_int(expr_clean, parent_span=parent_span)
    if res is not None:
        return int(res)
    try:
        return int(float(s))
    except ValueError:
        return 0


def _normalize_numeric_value(val: str) -> str:
    """Нормализует числовое CSS-свойство, убирая 'px' и вычисляя vw/vh/calc/min/max/clamp."""
    s = val.strip()
    if not s or s.lower() in ("auto", "none"):
        return s
    low = s.lower()
    if "%" in s and not any(fn in low for fn in ("calc(", "min(", "max(", "clamp(")):
        return s
    if (
        low.endswith("px")
        or low.endswith("vw")
        or low.endswith("vh")
        or low.startswith(("calc(", "min(", "max(", "clamp("))
    ):
        return str(parse_css_unit(s))
    return s


class TCSSStyleSheet:
    """Загрузчик и резолвер стилей .tcss (TensorLang CSS v3.0)."""

    def __init__(self, base_dir: Optional[str] = None):
        self.base_dir = base_dir
        self.styles: Dict[str, Dict[str, str]] = {}
        self.variables: Dict[str, str] = {}
        self._raw_blocks: List[Tuple[List[str], List[Tuple[str, str]]]] = []

    def eval_unit(self, val: Any, parent_span: int = 320) -> int:
        if isinstance(val, str) and "var(" in val:
            val = self.resolve_vars(val)
        return parse_css_unit(val, parent_span=parent_span)

    def resolve_vars(self, val: str) -> str:
        """Рекурсивно разрешает выражения var(--name) и var(--name, fallback) до глубины 8."""
        if not isinstance(val, str) or "var(" not in val:
            return val

        cur = val
        for _ in range(8):
            idx = cur.find("var(")
            if idx == -1:
                break
            # Ищем самую внутреннюю конструкцию var(...) или разбираем сбалансированные скобки
            changed = False
            pos = 0
            out: List[str] = []
            while pos < len(cur):
                v_idx = cur.find("var(", pos)
                if v_idx == -1:
                    out.append(cur[pos:])
                    break
                out.append(cur[pos:v_idx])
                depth = 0
                end_idx = -1
                comma_idx = -1
                for i in range(v_idx + 4, len(cur)):
                    ch = cur[i]
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        if depth == 0:
                            end_idx = i
                            break
                        depth -= 1
                    elif ch == "," and depth == 0 and comma_idx == -1:
                        comma_idx = i
                if end_idx == -1:
                    out.append(cur[v_idx:])
                    break
                if comma_idx != -1:
                    var_name = cur[v_idx + 4 : comma_idx].strip()
                    fallback = cur[comma_idx + 1 : end_idx].strip()
                else:
                    var_name = cur[v_idx + 4 : end_idx].strip()
                    fallback = ""

                resolved = self.variables.get(var_name)
                if resolved is None and not var_name.startswith("--"):
                    resolved = self.variables.get(f"--{var_name}")
                if resolved is not None and resolved != "":
                    out.append(resolved)
                else:
                    out.append(fallback)
                pos = end_idx + 1
                changed = True
            cur = "".join(out)
            if not changed:
                break
        return cur

    def load_file(self, file_path: str) -> None:
        candidate_paths = [
            file_path,
            os.path.join(self.base_dir if self.base_dir else ".", file_path),
            os.path.join("programs", file_path),
            os.path.join("styles", file_path),
        ]
        actual_path = None
        for path in candidate_paths:
            if os.path.exists(path):
                actual_path = path
                break

        if not actual_path:
            print(f"[!] Warning: TCSS style file not found: {file_path}")
            return

        if os.environ.get("TENSORLANG_DEBUG"):
            print(f"[+] Загружены TCSS стили из: {actual_path}")
        with open(actual_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.parse_string(content)

    def _apply_declaration(self, target: Dict[str, str], key: str, raw_val: str) -> None:
        val = self.resolve_vars(raw_val).strip()
        if val.startswith(('"', "'")) and val.endswith(('"', "'")) and len(val) >= 2:
            val = val[1:-1]

        if key in ("padding", "margin"):
            tokens = _split_css_tokens(val)
            if not tokens:
                tokens = ["0"]
            if len(tokens) == 1:
                t, r, b, l = tokens[0], tokens[0], tokens[0], tokens[0]
            elif len(tokens) == 2:
                t, r, b, l = tokens[0], tokens[1], tokens[0], tokens[1]
            elif len(tokens) == 3:
                t, r, b, l = tokens[0], tokens[1], tokens[2], tokens[1]
            else:
                t, r, b, l = tokens[0], tokens[1], tokens[2], tokens[3]

            if key == "margin" and any(tok.strip().lower() == "auto" for tok in (t, r, b, l)):
                target["margin-auto"] = "1"

            target[key] = "0" if t.strip().lower() == "auto" else str(parse_css_unit(t))
            for side_name, side_tok in (("top", t), ("right", r), ("bottom", b), ("left", l)):
                if side_tok.strip().lower() == "auto":
                    target[f"{key}-{side_name}"] = "0"
                    if key == "margin":
                        target["margin-auto"] = "1"
                else:
                    target[f"{key}-{side_name}"] = str(parse_css_unit(side_tok))
            return

        if key in (
            "padding-top",
            "padding-right",
            "padding-bottom",
            "padding-left",
            "margin-top",
            "margin-right",
            "margin-bottom",
            "margin-left",
        ):
            if val.lower() == "auto":
                target[key] = "0"
                if key.startswith("margin"):
                    target["margin-auto"] = "1"
            else:
                target[key] = str(parse_css_unit(val))
            return

        if key in ("background-color", "background"):
            c = normalize_color_name(val)
            target[key] = c
            target["bg"] = c
            return

        if key == "bg":
            target["bg"] = normalize_color_name(val)
            return

        if key in ("color", "text-color"):
            c = normalize_color_name(val)
            target[key] = c
            target["fg"] = c
            target["color"] = c
            return

        if key == "fg":
            c = normalize_color_name(val)
            target["fg"] = c
            if "color" not in target:
                target["color"] = c
            return

        if key == "accent-color":
            c = normalize_color_name(val)
            target["accent-color"] = c
            target["acc"] = c
            return

        if key == "acc":
            target["acc"] = normalize_color_name(val)
            return

        if key == "border-color":
            target["border-color"] = normalize_color_name(val)
            return

        if key in ("border-radius", "radius"):
            norm_v = _normalize_numeric_value(val)
            target["border-radius"] = norm_v
            target["radius"] = norm_v
            return

        if key == "box-shadow":
            target["box-shadow"] = val
            if val.strip().lower() in ("none", "0", "false", ""):
                target["shadow"] = "0"
            else:
                target["shadow"] = "1"
            return

        if key == "shadow":
            low_v = val.strip().lower()
            if low_v in ("none", "0", "false", ""):
                target["shadow"] = "0"
            elif low_v in ("1", "true", "yes"):
                target["shadow"] = "1"
            else:
                c = normalize_color_name(val)
                target["shadow"] = c if c in VGA_COLOR_MAP.values() else "1"
            return

        if key == "text-align":
            align_v = val.strip().lower()
            if align_v not in ("left", "center", "right"):
                align_v = "left"
            target["text-align"] = align_v
            target["align"] = align_v
            return

        if key == "align-self":
            target["align-self"] = val.strip().lower()
            return

        if key == "flex-row":
            target["flex-row"] = val
            if val.strip().lower() not in ("0", "false", "none"):
                target["display"] = "flex"
                target["flex-direction"] = "row"
            return

        if key in ("flex-col", "flex-column"):
            target["flex-col"] = val
            if val.strip().lower() not in ("0", "false", "none"):
                target["display"] = "flex"
                target["flex-direction"] = "column"
            return

        if key in ("flex-grow", "grow"):
            norm_v = _normalize_numeric_value(val)
            target["flex-grow"] = norm_v
            target["grow"] = norm_v
            return

        if key in ("columns", "cols"):
            norm_v = _normalize_numeric_value(val)
            target["columns"] = norm_v
            target["cols"] = norm_v
            return

        if key == "grid-gap":
            norm_v = _normalize_numeric_value(val)
            target["grid-gap"] = norm_v
            target["gap"] = norm_v
            return

        if key == "grid-column-span":
            norm_v = _normalize_numeric_value(val)
            target["grid-column-span"] = norm_v
            target["col-span"] = norm_v
            return

        if key == "grid-row-span":
            norm_v = _normalize_numeric_value(val)
            target["grid-row-span"] = norm_v
            target["row-span"] = norm_v
            return

        if key in NUMERIC_PIXEL_PROPS:
            target[key] = _normalize_numeric_value(val)
            return

        target[key] = val

    def parse_string(self, content: str) -> None:
        content = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
        new_blocks: List[Tuple[List[str], List[Tuple[str, str]]]] = []

        for match in re.finditer(r"([^{]+)\s*\{([^}]*)\}", content):
            selectors_str = match.group(1).strip()
            rules_str = match.group(2).strip()
            selectors = [s.strip() for s in selectors_str.split(",") if s.strip()]

            decls: List[Tuple[str, str]] = []
            for line in rules_str.split(";"):
                line = line.strip()
                if ":" in line:
                    key, val = line.split(":", 1)
                    key = key.strip()
                    val = val.strip()
                    if val.startswith(('"', "'")) and val.endswith(('"', "'")) and len(val) >= 2:
                        val = val[1:-1]
                    if key.startswith("--"):
                        self.variables[key] = val
                    else:
                        decls.append((key, val))

            new_blocks.append((selectors, decls))

        self._raw_blocks.extend(new_blocks)

        # Разрешаем цепочки CSS-переменных (например, --btn-bg: var(--primary))
        for _ in range(8):
            changed = False
            for k, v in list(self.variables.items()):
                if "var(" in v:
                    resolved = self.resolve_vars(v)
                    if resolved != v:
                        self.variables[k] = resolved
                        changed = True
            if not changed:
                break

        # Применяем все блоки и пересчитываем все существующие правила с учётом новых переменных
        for selectors, decls in self._raw_blocks:
            for sel in selectors:
                if sel == ":root":
                    continue
                if sel not in self.styles:
                    self.styles[sel] = {}
                for key, raw_val in decls:
                    self._apply_declaration(self.styles[sel], key, raw_val)

    def get_style(
        self,
        tag_name: str,
        cls_name: str = "",
        elem_id: str = "",
        state: str = "",
        parent_tag: str = "",
    ) -> Dict[str, str]:
        """
        Вычисляет итоговый словарь атрибутов по каскаду специфичности TCSS v4.0:
        1. Универсальный селектор (*) и селектор тега (Tag / tag)
        2. Вложенные селекторы потомков (Parent Child / .parent Child)
        3. Классовые селекторы (.class, Tag.class, Parent .class)
        4. ID-селекторы (#id, Tag#id)
        5. Псевдо-состояния (:state, Tag:state, .class:state, #id:state)
           Поддерживаются :hover, :pressed, :active, :focused/:focus, :disabled, :checked.
        """
        result: Dict[str, str] = {}
        tag_low = tag_name.strip().lower()
        parent_clean = parent_tag.strip()
        parent_low = parent_clean.lower()
        classes = [c.strip().lstrip(".") for c in cls_name.split() if c.strip().lstrip(".")]
        clean_id = elem_id.strip().lstrip("#")
        raw_states = [
            s.strip().lstrip(":").lower()
            for s in re.split(r"[\s:]+", state.strip())
            if s.strip().lstrip(":")
        ]

        # 1. Universal (*) and Tag selector
        if "*" in self.styles:
            result.update(self.styles["*"])
        if tag_name in self.styles:
            result.update(self.styles[tag_name])
        for sel, rules in self.styles.items():
            if (
                " " not in sel
                and "." not in sel
                and "#" not in sel
                and ":" not in sel
                and sel.lower() == tag_low
            ):
                result.update(rules)

        # 2. Descendant tag selectors (Parent Child)
        if parent_low:
            for sel, rules in self.styles.items():
                if " " in sel and ":" not in sel:
                    parts = sel.split()
                    if len(parts) == 2:
                        p_sel, c_sel = parts[0].lower(), parts[1]
                        if p_sel in (parent_low, f".{parent_low.lstrip('.')}"):
                            if "." not in c_sel and "#" not in c_sel and c_sel.lower() == tag_low:
                                result.update(rules)

        # 3. Class selectors (.cls, Tag.cls, Parent .cls)
        for c in classes:
            dot_c = f".{c}"
            if dot_c in self.styles:
                result.update(self.styles[dot_c])
            for sel, rules in self.styles.items():
                if ":" in sel or "#" in sel:
                    continue
                if " " not in sel and "." in sel:
                    t_part, c_part = sel.split(".", 1)
                    if t_part and t_part.lower() == tag_low and c_part == c:
                        result.update(rules)
                elif parent_low and " " in sel and "." in sel:
                    parts = sel.split()
                    if len(parts) == 2:
                        p_sel, c_sel = parts[0].lower(), parts[1]
                        if p_sel in (parent_low, f".{parent_low.lstrip('.')}"):
                            if c_sel == dot_c:
                                result.update(rules)
                            elif "." in c_sel:
                                ct_part, cc_part = c_sel.split(".", 1)
                                if ct_part and ct_part.lower() == tag_low and cc_part == c:
                                    result.update(rules)

        # 4. ID selectors (#id, Tag#id)
        if clean_id:
            hash_id = f"#{clean_id}"
            if hash_id in self.styles:
                result.update(self.styles[hash_id])
            for sel, rules in self.styles.items():
                if "#" in sel and " " not in sel and ":" not in sel:
                    t_part, i_part = sel.split("#", 1)
                    if t_part and t_part.lower() == tag_low and i_part == clean_id:
                        result.update(rules)

        # 5. Pseudo-state selectors (:state, Tag:state, .cls:state, #id:state)
        for st in raw_states:
            state_aliases = PSEUDO_STATE_ALIASES.get(st, (st,))
            for clean_state in state_aliases:
                colon_state = f":{clean_state}"
                if colon_state in self.styles:
                    result.update(self.styles[colon_state])
                for sel, rules in self.styles.items():
                    if ":" not in sel:
                        continue
                    if " " in sel and parent_low:
                        parts = sel.split()
                        if len(parts) == 2 and parts[0].lower() in (
                            parent_low,
                            f".{parent_low.lstrip('.')}",
                        ):
                            base_part, s_part = parts[1].rsplit(":", 1)
                            if s_part.lower() == clean_state and base_part.lower() == tag_low:
                                result.update(rules)
                        continue
                    if " " in sel:
                        continue
                    base_part, s_part = sel.rsplit(":", 1)
                    if s_part.lower() != clean_state or not base_part:
                        continue
                    if "." not in base_part and "#" not in base_part and base_part.lower() == tag_low:
                        result.update(rules)

                for c in classes:
                    cls_state = f".{c}:{clean_state}"
                    if cls_state in self.styles:
                        result.update(self.styles[cls_state])
                    for sel, rules in self.styles.items():
                        if ":" not in sel or "." not in sel or " " in sel:
                            continue
                        base_part, s_part = sel.rsplit(":", 1)
                        if s_part.lower() != clean_state:
                            continue
                        if base_part == f".{c}":
                            result.update(rules)
                        elif "." in base_part:
                            t_part, c_part = base_part.split(".", 1)
                            if t_part and t_part.lower() == tag_low and c_part == c:
                                result.update(rules)

                if clean_id:
                    id_state = f"#{clean_id}:{clean_state}"
                    if id_state in self.styles:
                        result.update(self.styles[id_state])
                    for sel, rules in self.styles.items():
                        if ":" not in sel or "#" not in sel or " " in sel:
                            continue
                        base_part, s_part = sel.rsplit(":", 1)
                        if s_part.lower() != clean_state:
                            continue
                        if base_part == f"#{clean_id}":
                            result.update(rules)
                        elif "#" in base_part:
                            t_part, i_part = base_part.split("#", 1)
                            if t_part and t_part.lower() == tag_low and i_part == clean_id:
                                result.update(rules)

        return result

    def apply(
        self,
        tag_name: str,
        attrs: Dict[str, str],
        parent_tag: str = "",
        state: str = "",
    ) -> Dict[str, str]:
        cls_attr = attrs.get("class", attrs.get("className", attrs.get("cls", "")))
        id_attr = attrs.get("id", "")
        eff_state = state or attrs.get("state", "")
        if not eff_state:
            inferred_states: List[str] = []
            for st_key in ("hover", "pressed", "active", "focused", "focus", "disabled", "checked"):
                v = str(attrs.get(st_key, "")).strip().lower()
                if v in ("1", "true", "yes", st_key):
                    inferred_states.append(st_key)
            if inferred_states:
                eff_state = " ".join(inferred_states)
        eff_parent = parent_tag or attrs.get("parent_tag", "")
        final_attrs = self.get_style(
            tag_name,
            cls_name=cls_attr,
            elem_id=id_attr,
            state=eff_state,
            parent_tag=eff_parent,
        )
        final_attrs.update(attrs)
        return final_attrs
