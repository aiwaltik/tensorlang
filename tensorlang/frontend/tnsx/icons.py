# tensorlang/frontend/tnsx/icons.py
from typing import Dict, List, Tuple, Union

# Описания векторных примитивов иконок:
# ('frame', dx, dy, w, h, c1, c2) или ('rect', dx, dy, w, h, color)
ICON_SHAPES: Dict[str, List[Tuple]] = {
    "shell": [
        ("frame", 0, 0, 24, 20, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 1, 1, 22, 18, "color.BLACK"),
        ("rect", 1, 1, 22, 4, "color.BLUE"),
        ("rect", 4, 8, 4, 6, "color.LIGHT_GREEN"),
        ("rect", 10, 12, 6, 2, "color.WHITE"),
    ],
    "editor": [
        ("frame", 2, 0, 20, 24, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 3, 1, 18, 22, "color.WHITE"),
        ("rect", 3, 1, 18, 4, "color.BLUE"),
        ("rect", 6, 8, 12, 2, "color.DARK_GRAY"),
        ("rect", 6, 13, 10, 2, "color.DARK_GRAY"),
        ("rect", 6, 18, 8, 2, "color.DARK_GRAY"),
    ],
    "mines": [
        ("frame", 0, 0, 24, 24, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 1, 1, 22, 22, "color.LIGHT_GRAY"),
        ("frame", 4, 4, 16, 16, "color.DARK_GRAY", "color.WHITE"),
        ("rect", 5, 5, 14, 14, "color.LIGHT_GRAY"),
        ("rect", 12, 7, 2, 10, "color.BLACK"),
        ("rect", 7, 7, 6, 5, "color.RED"),
    ],
    "calc": [
        ("frame", 2, 0, 20, 24, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 3, 1, 18, 22, "color.LIGHT_GRAY"),
        ("rect", 5, 3, 14, 6, "color.WHITE"),
        ("rect", 5, 12, 4, 3, "color.BLUE"),
        ("rect", 11, 12, 4, 3, "color.BLUE"),
        ("rect", 5, 17, 4, 3, "color.DARK_GRAY"),
        ("rect", 11, 17, 4, 3, "color.RED"),
    ],
    "fetch": [
        ("frame", 0, 0, 24, 18, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 1, 1, 22, 16, "color.LIGHT_GRAY"),
        ("rect", 3, 3, 18, 12, "color.BLUE"),
        ("rect", 6, 6, 12, 2, "color.WHITE"),
        ("rect", 8, 18, 8, 3, "color.DARK_GRAY"),
        ("rect", 5, 21, 14, 2, "color.LIGHT_GRAY"),
    ],
    "paint": [
        ("frame", 0, 0, 24, 22, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 1, 1, 22, 20, "color.LIGHT_GRAY"),
        ("rect", 3, 3, 6, 6, "color.RED"),
        ("rect", 13, 3, 6, 6, "color.YELLOW"),
        ("rect", 3, 11, 6, 6, "color.BLUE"),
        ("rect", 13, 11, 6, 6, "color.LIGHT_GREEN"),
    ],
    "pc": [
        ("frame", 3, 1, 18, 14, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 4, 2, 16, 12, "color.LIGHT_GRAY"),
        ("rect", 5, 3, 14, 10, "color.BLUE"),
        ("rect", 7, 6, 4, 4, "color.WHITE"),
        ("rect", 10, 15, 4, 3, "color.DARK_GRAY"),
        ("rect", 6, 18, 12, 3, "color.LIGHT_GRAY"),
        ("frame", 5, 18, 14, 3, "color.WHITE", "color.DARK_GRAY"),
    ],
    "settings": [
        ("frame", 0, 1, 24, 22, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 1, 2, 22, 20, "color.LIGHT_GRAY"),
        ("rect", 4, 7, 16, 2, "color.DARK_GRAY"),
        ("rect", 8, 5, 4, 6, "color.BLUE"),
        ("rect", 4, 14, 16, 2, "color.DARK_GRAY"),
        ("rect", 14, 12, 4, 6, "color.RED"),
    ],
    "ide": [
        ("frame", 1, 1, 22, 22, "color.WHITE", "color.DARK_GRAY"),
        ("rect", 2, 2, 20, 4, "color.CYAN"),
        ("rect", 2, 6, 20, 16, "color.BLACK"),
        ("rect", 4, 9, 10, 2, "color.LIGHT_GREEN"),
        ("rect", 4, 13, 14, 2, "color.YELLOW"),
        ("rect", 4, 17, 8, 2, "color.WHITE"),
        ("rect", 17, 16, 3, 4, "color.RED"),
    ],
}


def _add_offset(base: Union[int, str], delta: int) -> Union[int, str]:
    if isinstance(base, int):
        return base + delta
    return base if delta == 0 else f"{base} + {delta}"


def emit_icon(icon_type: str, x: Union[int, str], y: Union[int, str], label: str, indent: str) -> List[str]:
    lines: List[str] = []
    shapes = ICON_SHAPES.get(icon_type, [])
    for prim in shapes:
        kind = prim[0]
        dx, dy, w, h = prim[1], prim[2], prim[3], prim[4]
        px = _add_offset(x, dx)
        py = _add_offset(y, dy)
        if kind == "frame":
            c1, c2 = prim[5], prim[6]
            lines.append(f"{indent}button_frame({px}, {py}, {w}, {h}, {c1}, {c2})")
        elif kind == "rect":
            col = prim[5]
            lines.append(f"{indent}fill_rect({px}, {py}, {w}, {h}, {col})")

    if label:
        label_px = len(label) * 8
        icon_w = 24
        offset_x = (icon_w - label_px) // 2
        if isinstance(x, int):
            text_x = max(0, x + offset_x)
            shadow_x = text_x - 1
        else:
            text_x = f"{x} + {offset_x}"
            shadow_x = f"{x} + {offset_x - 1}"
        text_y = _add_offset(y, 26)
        lines.append(f'{indent}vga.draw_text({shadow_x}, {text_y}, "{label}", color.DARK_GRAY)')
        lines.append(f'{indent}vga.draw_text({text_x}, {text_y}, "{label}", color.WHITE)')
    return lines
