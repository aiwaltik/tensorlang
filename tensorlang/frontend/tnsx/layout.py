# tensorlang/frontend/tnsx/layout.py
import re
from typing import Any, Dict, List, Optional, Tuple, Union
from tensorlang.frontend.tnsx.tcss_parser import parse_css_unit, safe_eval_int


def _parse_px_int(val: Any, default: int = 0, parent_span: int = 320) -> int:
    """Safely converts an int or 'px'/calc/min/max/clamp string into an integer."""
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, float):
        return int(val)
    if val is None:
        return default
    s = str(val).strip()
    if not s or s.lower() == "auto":
        return default
    low = s.lower()
    if any(fn in low for fn in ("min(", "max(", "clamp(", "calc(", "vw", "vh", "%")):
        return parse_css_unit(s, parent_span=parent_span)
    if low.endswith("px"):
        s = s[:-2].strip()
    if not s:
        return default
    res = safe_eval_int(s, parent_span=parent_span)
    if res is not None:
        return res
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return default


def eval_coord(val: Any) -> Union[int, str]:
    """Безопасно вычисляет координату на этапе компиляции без использования eval()."""
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    s = str(val).strip()
    low = s.lower()
    if any(fn in low for fn in ("min(", "max(", "clamp(", "calc(")):
        return parse_css_unit(s)
    if low.endswith("px"):
        s_clean = s[:-2].strip()
    else:
        s_clean = s
    res = safe_eval_int(s_clean)
    return res if res is not None else str(val)


def _parse_box_shorthand(val: Any, default: int = 0) -> Tuple[int, int, int, int]:
    """
    Parses 1/2/3/4-value CSS box shorthand into (top, bottom, left, right).
    Example: '4px 8px' -> (4, 4, 8, 8).
    """
    if val is None or val == "":
        return default, default, default, default
    if isinstance(val, (int, float)):
        v = int(val)
        return v, v, v, v
    parts = [p for p in str(val).replace(",", " ").split() if p]
    if not parts:
        return default, default, default, default
    vals = [_parse_px_int(p, default) for p in parts]
    if len(vals) == 1:
        return vals[0], vals[0], vals[0], vals[0]
    if len(vals) == 2:
        # (vertical, horizontal) -> (top, bottom, left, right)
        return vals[0], vals[0], vals[1], vals[1]
    if len(vals) == 3:
        # (top, horizontal, bottom) -> (top, bottom, left, right)
        return vals[0], vals[2], vals[1], vals[1]
    # 4 values: CSS (top, right, bottom, left) -> (top, bottom, left, right)
    return vals[0], vals[2], vals[3], vals[1]


def extract_margins(attrs: Dict[str, Any]) -> Tuple[int, int, int, int]:
    """Извлекает (margin_top, margin_bottom, margin_left, margin_right) из атрибутов."""
    if not attrs:
        return 0, 0, 0, 0
    mt, mb, ml, mr = _parse_box_shorthand(attrs.get("margin", 0), 0)
    if "margin-top" in attrs or "margin_top" in attrs:
        mt = _parse_px_int(attrs.get("margin-top", attrs.get("margin_top")), mt)
    if "margin-bottom" in attrs or "margin_bottom" in attrs:
        mb = _parse_px_int(attrs.get("margin-bottom", attrs.get("margin_bottom")), mb)
    if "margin-left" in attrs or "margin_left" in attrs:
        ml = _parse_px_int(attrs.get("margin-left", attrs.get("margin_left")), ml)
    if "margin-right" in attrs or "margin_right" in attrs:
        mr = _parse_px_int(attrs.get("margin-right", attrs.get("margin_right")), mr)
    return mt, mb, ml, mr


def extract_paddings(attrs: Dict[str, Any]) -> Tuple[int, int, int, int]:
    """Извлекает (padding_top, padding_bottom, padding_left, padding_right) из атрибутов."""
    if not attrs:
        return 0, 0, 0, 0
    pt, pb, pl, pr = _parse_box_shorthand(attrs.get("padding", 0), 0)
    if "padding-top" in attrs or "padding_top" in attrs:
        pt = _parse_px_int(attrs.get("padding-top", attrs.get("padding_top")), pt)
    if "padding-bottom" in attrs or "padding_bottom" in attrs:
        pb = _parse_px_int(attrs.get("padding-bottom", attrs.get("padding_bottom")), pb)
    if "padding-left" in attrs or "padding_left" in attrs:
        pl = _parse_px_int(attrs.get("padding-left", attrs.get("padding_left")), pl)
    if "padding-right" in attrs or "padding_right" in attrs:
        pr = _parse_px_int(attrs.get("padding-right", attrs.get("padding_right")), pr)
    return pt, pb, pl, pr


def _resolve_dimension(raw_val: Any, default_px: int, parent_px: int) -> int:
    """Resolves explicit width/height value ('auto', '50%', '40px', '1fr', 'min(...)', int) to pixels."""
    if raw_val is None:
        return default_px
    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        return int(raw_val)
    s = str(raw_val).strip().lower()
    if not s or s == "auto" or s.endswith("fr"):
        return default_px
    if any(fn in s for fn in ("min(", "max(", "clamp(", "calc(")):
        return parse_css_unit(s, parent_span=parent_px)
    if s.endswith("%"):
        try:
            pct = float(s[:-1].strip())
            return int((parent_px * pct) / 100.0)
        except ValueError:
            return default_px
    return _parse_px_int(s, default_px, parent_span=parent_px)


def auto_measure_widget(
    tag_or_type: str,
    attrs: Optional[Dict[str, Any]] = None,
    parent_w: int = 320,
    parent_h: int = 200,
) -> Tuple[int, int]:
    """Computes default (w, h) when width/height are not explicitly set or set to 'auto'."""
    attrs = attrs or {}
    pt, pb, pl, pr = extract_paddings(attrs)
    text_str = str(attrs.get("text", attrs.get("label", "")))
    if len(text_str) >= 2 and text_str[0] in ('"', "'") and text_str[-1] == text_str[0]:
        text_str = text_str[1:-1]
    text_len = len(text_str)

    kind = str(tag_or_type or attrs.get("tag", attrs.get("type", "box"))).strip().lower()
    if kind == "button":
        w = max(24, text_len * 8 + (pl or 6) + (pr or 6))
        h = 8 + (pt or 3) + (pb or 3)
    elif kind in ("label", "text"):
        w = text_len * 8 + pl + pr
        h = 8 + pt + pb
    elif kind in ("progressbar", "progress"):
        w = 120
        h = 10
    elif kind == "checkbox":
        w = 12 + text_len * 8
        h = 10
    elif kind in ("icon", "desktopicon"):
        w = 44
        h = 38
    elif kind == "window":
        w = 240
        h = 160
    elif kind in ("input", "textbox"):
        w = 120
        h = 16
    elif kind == "slider":
        w = 100
        h = 14
    else:
        w = max(24, text_len * 8 + pl + pr)
        h = max(12, 8 + pt + pb)

    raw_w = attrs.get("width", attrs.get("w"))
    raw_h = attrs.get("height", attrs.get("h"))
    if raw_w is not None:
        w = _resolve_dimension(raw_w, w, parent_w)
    if raw_h is not None:
        h = _resolve_dimension(raw_h, h, parent_h)

    if "min-width" in attrs or "min_width" in attrs:
        w = max(w, _parse_px_int(attrs.get("min-width", attrs.get("min_width")), 0))
    if "max-width" in attrs or "max_width" in attrs:
        w = min(w, _parse_px_int(attrs.get("max-width", attrs.get("max_width")), w))
    if "min-height" in attrs or "min_height" in attrs:
        h = max(h, _parse_px_int(attrs.get("min-height", attrs.get("min_height")), 0))
    if "max-height" in attrs or "max_height" in attrs:
        h = min(h, _parse_px_int(attrs.get("max-height", attrs.get("max_height")), h))

    return int(w), int(h)


def parse_grid_tracks(
    track_spec: Any,
    available_px: int,
    gap: int = 0,
    default_count: int = 1,
) -> List[int]:
    """
    Parses CSS Grid track specifications such as:
      - 'repeat(4, 1fr)'
      - 'repeat(2, 46px)'
      - '60px 1fr 80px'
      - '4' or 4 (meaning 4 equal 1fr tracks)
    Returns a list of pixel sizes for each column/row track.
    """
    avail = max(0, int(available_px))
    gap_px = max(0, _parse_px_int(gap, 0))

    if track_spec is None or str(track_spec).strip() == "":
        count = max(1, int(default_count))
        tokens = ["1fr"] * count
    elif isinstance(track_spec, int) or str(track_spec).strip().isdigit():
        count = max(1, int(str(track_spec).strip()))
        tokens = ["1fr"] * count
    else:
        spec_str = str(track_spec).strip()

        def _expand_repeat(match: re.Match) -> str:
            rep_count = max(1, int(match.group(1)))
            pattern = match.group(2).strip()
            return " ".join([pattern] * rep_count)

        expanded = re.sub(r"repeat\(\s*(\d+)\s*,\s*([^)]+)\)", _expand_repeat, spec_str, flags=re.IGNORECASE)
        tokens = [t.strip() for t in expanded.split() if t.strip()]
        if not tokens:
            tokens = ["1fr"] * max(1, int(default_count))

    num_tracks = len(tokens)
    total_gaps = gap_px * max(0, num_tracks - 1)
    net_avail = max(0, avail - total_gaps)

    parsed: List[Tuple[str, float]] = []
    fixed_total = 0
    fr_total = 0.0

    for tok in tokens:
        tl = tok.lower()
        if tl.endswith("fr"):
            num_str = tl[:-2].strip()
            fr_val = float(num_str) if num_str else 1.0
            fr_val = max(0.0, fr_val)
            parsed.append(("fr", fr_val))
            fr_total += fr_val
        elif tl == "auto":
            parsed.append(("fr", 1.0))
            fr_total += 1.0
        elif tl.endswith("%"):
            try:
                pct = float(tl[:-1].strip())
                px = int((avail * pct) / 100.0)
            except ValueError:
                px = 0
            parsed.append(("fixed", float(px)))
            fixed_total += px
        else:
            px = _parse_px_int(tl, 0)
            parsed.append(("fixed", float(px)))
            fixed_total += px

    rem_px = max(0, net_avail - fixed_total)
    tracks: List[int] = []
    for kind, val in parsed:
        if kind == "fixed":
            tracks.append(int(val))
        else:
            if fr_total > 0:
                tracks.append(int((rem_px * val) // fr_total))
            else:
                tracks.append(0)

    return tracks


def _normalize_child_spec(child: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """Extracts (tag_or_type, merged_attrs) from a child dict."""
    if not isinstance(child, dict):
        return "box", {}
    nested = child.get("attrs")
    if isinstance(nested, dict):
        merged = dict(nested)
        for k, v in child.items():
            if k != "attrs" and k not in merged:
                merged[k] = v
    else:
        merged = dict(child)
    tag = str(merged.get("tag", merged.get("type", "box")))
    return tag, merged


def _parse_flex_grow(attrs: Dict[str, Any], main_dim_raw: Any) -> Tuple[float, bool]:
    """Returns (flex_grow_weight, is_fr_unit) from child attributes."""
    if main_dim_raw is not None:
        s = str(main_dim_raw).strip().lower()
        if s.endswith("fr"):
            num_s = s[:-2].strip()
            try:
                return max(0.0, float(num_s) if num_s else 1.0), True
            except ValueError:
                return 1.0, True

    raw_grow = attrs.get("flex-grow", attrs.get("flex_grow"))
    if raw_grow is not None:
        try:
            return max(0.0, float(str(raw_grow).strip())), False
        except ValueError:
            pass

    raw_flex = attrs.get("flex")
    if raw_flex is not None:
        first_tok = str(raw_flex).strip().split()[0] if str(raw_flex).strip() else "0"
        if first_tok.endswith("fr"):
            first_tok = first_tok[:-2] or "1"
        try:
            return max(0.0, float(first_tok)), False
        except ValueError:
            pass

    return 0.0, False


def _parse_span_or_index(val: Any, default: Optional[int] = None) -> Optional[int]:
    if val is None or val == "":
        return default
    s = str(val).strip().lower()
    if s.startswith("span"):
        rest = s[4:].strip()
        return max(1, _parse_px_int(rest, 1))
    return _parse_px_int(s, default if default is not None else 0)


class LayoutEngine:
    """Compile-time движок позиционирования контейнеров (VStack, HStack, Flex, Grid, Window, Taskbar)."""

    auto_measure_widget = staticmethod(auto_measure_widget)
    parse_grid_tracks = staticmethod(parse_grid_tracks)

    def __init__(self, screen_width: int = 320, screen_height: int = 200):
        self.screen_width = screen_width
        self.screen_height = screen_height
        self.stack: List[Dict[str, Any]] = []

    def compute_flex_layout(
        self,
        container_rect: Tuple[int, int, int, int],
        container_attrs: Dict[str, Any],
        children: List[Dict[str, Any]],
    ) -> List[Tuple[int, int, int, int]]:
        """
        Compile-time Flexbox ('display: flex') layout solver.
        Returns [(x, y, w, h), ...] for each child in `children`.
        """
        if not children:
            return []

        cx, cy, cw, ch = [int(v) for v in container_rect]
        container_attrs = container_attrs or {}
        pt, pb, pl, pr = extract_paddings(container_attrs)
        inner_x = cx + pl
        inner_y = cy + pt
        inner_w = max(0, cw - pl - pr)
        inner_h = max(0, ch - pt - pb)

        gap = _parse_px_int(container_attrs.get("gap", 4), 4)
        direction = str(
            container_attrs.get(
                "flex-direction",
                container_attrs.get("flex_direction", container_attrs.get("direction", "row")),
            )
        ).strip().lower()
        if direction == "col":
            direction = "column"
        elif direction == "col-reverse":
            direction = "column-reverse"

        justify = str(
            container_attrs.get(
                "justify-content",
                container_attrs.get("justify_content", container_attrs.get("justify", "flex-start")),
            )
        ).strip().lower()
        align = str(
            container_attrs.get(
                "align-items",
                container_attrs.get("align_items", container_attrs.get("align", "flex-start")),
            )
        ).strip().lower()

        is_row = direction in ("row", "row-reverse")
        is_reverse = direction in ("row-reverse", "column-reverse")
        avail_main = inner_w if is_row else inner_h
        avail_cross = inner_h if is_row else inner_w

        items: List[Dict[str, Any]] = []
        for idx, child in enumerate(children):
            c_tag, c_attrs = _normalize_child_spec(child)
            bw, bh = auto_measure_widget(c_tag, c_attrs, parent_w=inner_w, parent_h=inner_h)
            mt, mb, ml, mr = extract_margins(c_attrs)

            main_dim_raw = c_attrs.get("width", c_attrs.get("w")) if is_row else c_attrs.get("height", c_attrs.get("h"))
            grow, is_fr = _parse_flex_grow(c_attrs, main_dim_raw)

            basis_raw = c_attrs.get("flex-basis", c_attrs.get("flex_basis"))
            if basis_raw is not None and str(basis_raw).strip().lower() != "auto":
                base_main = _resolve_dimension(basis_raw, 0, avail_main)
            elif is_fr:
                base_main = 0
            else:
                base_main = bw if is_row else bh

            base_cross = bh if is_row else bw
            items.append({
                "idx": idx,
                "attrs": c_attrs,
                "main_size": max(0, int(base_main)),
                "cross_size": max(0, int(base_cross)),
                "mt": mt,
                "mb": mb,
                "ml": ml,
                "mr": mr,
                "main_margin": (ml + mr) if is_row else (mt + mb),
                "cross_margin": (mt + mb) if is_row else (ml + mr),
                "grow": grow,
            })

        n = len(items)
        total_gaps = gap * max(0, n - 1)
        used_main = sum(it["main_size"] + it["main_margin"] for it in items) + total_gaps
        rem_main = max(0, avail_main - used_main)
        total_grow = sum(it["grow"] for it in items)

        if total_grow > 0 and rem_main > 0:
            distributed = 0
            grow_items = [it for it in items if it["grow"] > 0]
            for g_idx, it in enumerate(grow_items):
                if g_idx == len(grow_items) - 1:
                    extra = rem_main - distributed
                else:
                    extra = int((rem_main * it["grow"]) // total_grow)
                    distributed += extra
                it["main_size"] += max(0, extra)

        ordered_items = list(reversed(items)) if is_reverse else items
        total_items_main = sum(it["main_size"] + it["main_margin"] for it in ordered_items)
        free_space = max(0, avail_main - total_items_main - total_gaps)

        if justify in ("center",):
            main_cursor = free_space // 2
            step_gap = gap
        elif justify in ("flex-end", "end"):
            main_cursor = free_space
            step_gap = gap
        elif justify == "space-between":
            main_cursor = 0
            step_gap = (gap + (free_space // (n - 1))) if n > 1 else 0
        elif justify == "space-around":
            total_free = max(0, avail_main - total_items_main)
            unit = total_free // max(1, n)
            main_cursor = unit // 2
            step_gap = unit
        elif justify == "space-evenly":
            total_free = max(0, avail_main - total_items_main)
            unit = total_free // (n + 1)
            main_cursor = unit
            step_gap = unit
        else:
            # flex-start / start
            main_cursor = 0
            step_gap = gap

        results: List[Optional[Tuple[int, int, int, int]]] = [None] * n
        for it in ordered_items:
            c_attrs = it["attrs"]
            c_align = str(c_attrs.get("align-self", c_attrs.get("align_self", align))).strip().lower()
            mt, mb, ml, mr = it["mt"], it["mb"], it["ml"], it["mr"]
            main_lead_margin = ml if is_row else mt
            main_trail_margin = mr if is_row else mb
            cross_lead_margin = mt if is_row else ml
            cross_trail_margin = mb if is_row else mr

            main_pos = (inner_x if is_row else inner_y) + main_cursor + main_lead_margin
            main_sz = it["main_size"]

            cross_sz = it["cross_size"]
            has_explicit_cross = (
                ("height" in c_attrs or "h" in c_attrs)
                if is_row
                else ("width" in c_attrs or "w" in c_attrs)
            )
            if c_align == "stretch" and not has_explicit_cross:
                cross_sz = max(0, avail_cross - cross_lead_margin - cross_trail_margin)
                cross_pos = (inner_y if is_row else inner_x) + cross_lead_margin
            elif c_align == "center":
                cross_pos = (
                    (inner_y if is_row else inner_x)
                    + cross_lead_margin
                    + max(0, (avail_cross - (cross_sz + cross_lead_margin + cross_trail_margin)) // 2)
                )
            elif c_align in ("flex-end", "end"):
                cross_pos = (inner_y if is_row else inner_x) + avail_cross - cross_trail_margin - cross_sz
            else:
                cross_pos = (inner_y if is_row else inner_x) + cross_lead_margin

            if is_row:
                rect = (int(main_pos), int(cross_pos), int(main_sz), int(cross_sz))
            else:
                rect = (int(cross_pos), int(main_pos), int(cross_sz), int(main_sz))

            results[it["idx"]] = rect
            main_cursor += main_lead_margin + main_sz + main_trail_margin + step_gap

        return [r if r is not None else (inner_x, inner_y, 0, 0) for r in results]

    def compute_grid_layout(
        self,
        container_rect: Tuple[int, int, int, int],
        container_attrs: Dict[str, Any],
        children: List[Dict[str, Any]],
    ) -> List[Tuple[int, int, int, int]]:
        """
        Compile-time CSS Grid ('display: grid') layout solver.
        Returns [(x, y, w, h), ...] for each child in `children`.
        """
        if not children:
            return []

        cx, cy, cw, ch = [int(v) for v in container_rect]
        container_attrs = container_attrs or {}
        pt, pb, pl, pr = extract_paddings(container_attrs)
        inner_x = cx + pl
        inner_y = cy + pt
        inner_w = max(0, cw - pl - pr)
        inner_h = max(0, ch - pt - pb)

        base_gap = _parse_px_int(container_attrs.get("gap", container_attrs.get("grid-gap", 4)), 4)
        col_gap = _parse_px_int(
            container_attrs.get("column-gap", container_attrs.get("column_gap", container_attrs.get("col-gap", base_gap))),
            base_gap,
        )
        row_gap = _parse_px_int(
            container_attrs.get("row-gap", container_attrs.get("row_gap", base_gap)),
            base_gap,
        )

        col_spec = container_attrs.get(
            "grid-template-columns",
            container_attrs.get("grid_template_columns", container_attrs.get("columns", container_attrs.get("cols", ""))),
        )
        default_cols = _parse_px_int(container_attrs.get("cols", container_attrs.get("columns", 2)), 2)
        col_tracks = parse_grid_tracks(col_spec, inner_w, col_gap, default_count=max(1, default_cols))
        num_cols = max(1, len(col_tracks))

        occupied = set()
        placements: List[Tuple[int, int, int, int, Dict[str, Any], str]] = []
        auto_cursor = 0

        for child in children:
            c_tag, c_attrs = _normalize_child_spec(child)
            c_span = _parse_span_or_index(
                c_attrs.get(
                    "col-span",
                    c_attrs.get("col_span", c_attrs.get("grid-column-span", c_attrs.get("grid_column_span", c_attrs.get("colspan", 1)))),
                ),
                1,
            ) or 1
            r_span = _parse_span_or_index(
                c_attrs.get(
                    "row-span",
                    c_attrs.get("row_span", c_attrs.get("grid-row-span", c_attrs.get("grid_row_span", c_attrs.get("rowspan", 1)))),
                ),
                1,
            ) or 1
            c_span = max(1, min(c_span, num_cols))
            r_span = max(1, r_span)

            exp_col = _parse_span_or_index(c_attrs.get("col", c_attrs.get("column", c_attrs.get("grid-column"))), None)
            exp_row = _parse_span_or_index(c_attrs.get("row", c_attrs.get("grid-row")), None)

            if exp_col is not None and exp_row is not None:
                c_col = max(0, min(exp_col, num_cols - 1))
                c_row = max(0, exp_row)
            elif exp_col is not None:
                c_col = max(0, min(exp_col, num_cols - 1))
                c_row = auto_cursor // num_cols
                while any((c_col + dc, c_row + dr) in occupied for dc in range(c_span) for dr in range(r_span)):
                    c_row += 1
            elif exp_row is not None:
                c_row = max(0, exp_row)
                c_col = 0
                while c_col + c_span <= num_cols and any(
                    (c_col + dc, c_row + dr) in occupied for dc in range(c_span) for dr in range(r_span)
                ):
                    c_col += 1
                if c_col + c_span > num_cols:
                    c_col = 0
            else:
                while True:
                    cand_col = auto_cursor % num_cols
                    cand_row = auto_cursor // num_cols
                    if cand_col + c_span > num_cols:
                        auto_cursor = (cand_row + 1) * num_cols
                        continue
                    if any((cand_col + dc, cand_row + dr) in occupied for dc in range(c_span) for dr in range(r_span)):
                        auto_cursor += 1
                        continue
                    c_col, c_row = cand_col, cand_row
                    break

            for dc in range(c_span):
                for dr in range(r_span):
                    occupied.add((c_col + dc, c_row + dr))

            placements.append((c_col, c_row, c_span, r_span, c_attrs, c_tag))

        max_rows = max((r + rs for _, r, _, rs, _, _ in placements), default=1)
        explicit_rows = _parse_px_int(container_attrs.get("rows", 0), 0)
        total_rows = max(max_rows, explicit_rows, 1)

        row_spec = container_attrs.get(
            "grid-template-rows",
            container_attrs.get("grid_template_rows", container_attrs.get("rows", "")),
        )
        row_tracks = parse_grid_tracks(row_spec, inner_h, row_gap, default_count=total_rows)
        if len(row_tracks) < total_rows:
            fallback_h = row_tracks[-1] if row_tracks else max(14, inner_h // total_rows)
            row_tracks.extend([fallback_h] * (total_rows - len(row_tracks)))

        col_offsets: List[int] = []
        acc_x = inner_x
        for w_tr in col_tracks:
            col_offsets.append(acc_x)
            acc_x += w_tr + col_gap

        row_offsets: List[int] = []
        acc_y = inner_y
        for h_tr in row_tracks:
            row_offsets.append(acc_y)
            acc_y += h_tr + row_gap

        rects: List[Tuple[int, int, int, int]] = []
        for c_col, c_row, c_span, r_span, c_attrs, _ in placements:
            c_col = max(0, min(c_col, num_cols - 1))
            c_span_eff = max(1, min(c_span, num_cols - c_col))
            r_span_eff = max(1, min(r_span, len(row_tracks) - c_row))

            cell_x = col_offsets[c_col]
            cell_y = row_offsets[c_row]
            cell_w = sum(col_tracks[c_col:c_col + c_span_eff]) + col_gap * (c_span_eff - 1)
            cell_h = sum(row_tracks[c_row:c_row + r_span_eff]) + row_gap * (r_span_eff - 1)

            mt, mb, ml, mr = extract_margins(c_attrs)
            x = cell_x + ml
            y = cell_y + mt
            w = max(0, cell_w - ml - mr)
            h = max(0, cell_h - mt - mb)

            if "width" in c_attrs and str(c_attrs["width"]).strip().lower() not in ("auto", "100%") and not str(c_attrs["width"]).strip().lower().endswith("fr"):
                w = _resolve_dimension(c_attrs["width"], w, cell_w)
            if "height" in c_attrs and str(c_attrs["height"]).strip().lower() not in ("auto", "100%") and not str(c_attrs["height"]).strip().lower().endswith("fr"):
                h = _resolve_dimension(c_attrs["height"], h, cell_h)

            rects.append((int(x), int(y), int(w), int(h)))

        return rects

    def push_stack_container(self, stack_type: str, tag_name: str, attrs: Dict[str, Any]) -> None:
        mt, mb, ml, mr = extract_margins(attrs)
        pt, pb, pl, pr = extract_paddings(attrs)
        gap = _parse_px_int(attrs.get("gap", 4), 4)
        pad = _parse_px_int(attrs.get("padding", 0), 0)

        display = str(attrs.get("display", "")).strip().lower()
        norm_type = stack_type.strip().lower()
        if display == "flex" or norm_type in ("flex", "flexbox"):
            norm_type = "flex"
        elif display == "grid" or norm_type == "grid":
            norm_type = "grid"

        if "x" in attrs:
            raw_x = _parse_px_int(attrs["x"], 0)
            start_x = raw_x + (pl if pl else pad)
        elif self.stack:
            raw_x = int(self.stack[-1]["cur_x"] + ml)
            start_x = raw_x + (pl if pl else pad)
        else:
            raw_x = ml
            start_x = ml + (pl if pl else pad)

        if "y" in attrs:
            raw_y = _parse_px_int(attrs["y"], 0)
            start_y = raw_y + (pt if pt else pad)
        elif self.stack:
            raw_y = int(self.stack[-1]["cur_y"] + mt)
            start_y = raw_y + (pt if pt else pad)
        else:
            raw_y = mt
            start_y = mt + (pt if pt else pad)

        max_w = _parse_px_int(attrs.get("width", 0), 0)
        max_h = _parse_px_int(attrs.get("height", 0), 0)
        direction = str(
            attrs.get("flex-direction", attrs.get("flex_direction", attrs.get("direction", "row")))
        ).strip().lower()

        frame: Dict[str, Any] = {
            "type": norm_type,
            "tag": tag_name,
            "raw_x": raw_x,
            "raw_y": raw_y,
            "x": start_x,
            "y": start_y,
            "cur_x": start_x,
            "cur_y": start_y,
            "gap": gap,
            "padding": pad,
            "pt": pt,
            "pb": pb,
            "pl": pl,
            "pr": pr,
            "max_w": max_w,
            "max_h": max_h,
            "mt": mt,
            "mb": mb,
            "ml": ml,
            "mr": mr,
            "direction": direction,
            "attrs": dict(attrs),
            "precomputed_rects": [],
        }

        if norm_type == "grid":
            avail_w = max(0, (max_w or self.screen_width) - pl - pr)
            avail_h = max(0, (max_h or self.screen_height) - pt - pb)
            col_gap = _parse_px_int(attrs.get("column-gap", attrs.get("col-gap", gap)), gap)
            row_gap = _parse_px_int(attrs.get("row-gap", gap), gap)
            col_spec = attrs.get("grid-template-columns", attrs.get("columns", attrs.get("cols", "")))
            row_spec = attrs.get("grid-template-rows", attrs.get("rows", ""))
            default_cols = _parse_px_int(attrs.get("cols", attrs.get("columns", 2)), 2)
            default_rows = _parse_px_int(attrs.get("rows", 2), 2)
            frame["col_tracks"] = parse_grid_tracks(col_spec, avail_w, col_gap, default_count=max(1, default_cols))
            frame["row_tracks"] = parse_grid_tracks(row_spec, avail_h, row_gap, default_count=max(1, default_rows))
            frame["col_gap"] = col_gap
            frame["row_gap"] = row_gap
            frame["grid_idx"] = 0

        self.stack.append(frame)

    def pop_stack_container(self) -> None:
        if not self.stack:
            return
        popped = self.stack.pop()
        total_w = popped.get("max_w") or int(popped["cur_x"] - popped["x"])
        if popped["type"] in ("vstack", "grid") or (
            popped["type"] == "flex" and popped.get("direction") in ("column", "col", "column-reverse", "col-reverse")
        ):
            total_h = popped.get("max_h") or int(popped["cur_y"] - popped["y"])
        else:
            total_h = popped.get("max_h", 14) or 14
        self.advance_cursor(
            total_w,
            total_h,
            mt=popped.get("mt", 0),
            mb=popped.get("mb", 0),
            ml=popped.get("ml", 0),
            mr=popped.get("mr", 0),
        )

    def get_coords(
        self,
        attrs: Dict[str, Any],
        default_w: int = 0,
        default_h: int = 0,
        default_x: int = 0,
        default_y: int = 0,
    ) -> Tuple[Union[int, str], Union[int, str], int, int]:
        if self.stack and self.stack[-1].get("precomputed_rects") and "x" not in attrs and "y" not in attrs:
            px, py, pw, ph = self.stack[-1]["precomputed_rects"].pop(0)
            mt, mb, ml, mr = extract_margins(attrs)
            self.advance_cursor(pw, ph, mt, mb, ml, mr)
            return px, py, pw, ph

        if default_w == 0 and default_h == 0 and ("tag" in attrs or "type" in attrs):
            default_w, default_h = auto_measure_widget(attrs.get("tag", attrs.get("type", "box")), attrs)

        w = _parse_px_int(attrs.get("width", default_w), default_w)
        h = _parse_px_int(attrs.get("height", default_h), default_h)
        mt, mb, ml, mr = extract_margins(attrs)

        if self.stack and self.stack[-1]["type"] == "grid" and "x" not in attrs and "y" not in attrs:
            top = self.stack[-1]
            col_tracks = top.get("col_tracks") or [w or 60]
            row_tracks = top.get("row_tracks") or [h or 20]
            num_cols = max(1, len(col_tracks))
            idx = top.get("grid_idx", 0)
            c_col = _parse_span_or_index(attrs.get("col", attrs.get("column")), idx % num_cols) or 0
            c_row = _parse_span_or_index(attrs.get("row"), idx // num_cols) or 0
            c_span = _parse_span_or_index(attrs.get("col-span", attrs.get("col_span", attrs.get("grid-column-span", 1))), 1) or 1
            r_span = _parse_span_or_index(attrs.get("row-span", attrs.get("row_span", attrs.get("grid-row-span", 1))), 1) or 1
            c_col = max(0, min(c_col, num_cols - 1))
            c_span = max(1, min(c_span, num_cols - c_col))
            col_gap = top.get("col_gap", top.get("gap", 4))
            row_gap = top.get("row_gap", top.get("gap", 4))

            while len(row_tracks) < c_row + r_span:
                row_tracks.append(row_tracks[-1] if row_tracks else (h or 20))

            gx = top["x"] + sum(col_tracks[:c_col]) + col_gap * c_col + ml
            gy = top["y"] + sum(row_tracks[:c_row]) + row_gap * c_row + mt
            gw = sum(col_tracks[c_col:c_col + c_span]) + col_gap * (c_span - 1) - ml - mr
            gh = sum(row_tracks[c_row:c_row + r_span]) + row_gap * (r_span - 1) - mt - mb
            if "width" not in attrs or str(attrs.get("width")).strip().lower() in ("auto", "100%"):
                w = max(0, gw)
            if "height" not in attrs or str(attrs.get("height")).strip().lower() in ("auto", "100%"):
                h = max(0, gh)
            top["grid_idx"] = idx + c_span
            top["cur_y"] = max(top["cur_y"], gy + h + mb)
            return int(gx), int(gy), int(w), int(h)

        if "x" in attrs:
            x = eval_coord(attrs["x"])
        elif self.stack:
            x = int(self.stack[-1]["cur_x"] + ml)
        else:
            x = int(default_x + ml)

        if "y" in attrs:
            y = eval_coord(attrs["y"])
        elif self.stack:
            y = int(self.stack[-1]["cur_y"] + mt)
        else:
            y = int(default_y + mt)

        if "x" not in attrs or "y" not in attrs:
            self.advance_cursor(w, h, mt, mb, ml, mr)

        return x, y, w, h

    def advance_cursor(self, w: int, h: int, mt: int = 0, mb: int = 0, ml: int = 0, mr: int = 0) -> None:
        if not self.stack:
            return
        curr = self.stack[-1]
        total_w = w + ml + mr
        total_h = h + mt + mb
        ctype = curr["type"]
        if ctype in ("vstack", "window") or (
            ctype == "flex" and curr.get("direction") in ("column", "col", "column-reverse", "col-reverse")
        ):
            curr["cur_y"] += total_h + curr.get("gap", 0)
            curr["max_w"] = max(curr.get("max_w", 0), total_w)
        elif ctype in ("hstack", "taskbar", "flex"):
            curr["cur_x"] += total_w + curr.get("gap", 0)
            curr["max_h"] = max(curr.get("max_h", 0), total_h)
        elif ctype == "grid":
            curr["max_w"] = max(curr.get("max_w", 0), total_w)
            curr["max_h"] = max(curr.get("max_h", 0), total_h)
