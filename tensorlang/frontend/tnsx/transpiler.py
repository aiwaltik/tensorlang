# tensorlang/frontend/tnsx/transpiler.py
import os
import re
from typing import List, Dict, Any, Optional
from .tcss_parser import TCSSStyleSheet
from .declarative_ui_pass import (
    DeclarativeUIPass,
    expand_variadic_add,
    get_compiled_widget_style,
    apply_tcss_to_declarative_calls,
)
from .layout import (
    LayoutEngine,
    eval_coord,
    extract_margins,
    extract_paddings,
    auto_measure_widget,
    parse_grid_tracks,
    _parse_px_int,
)
from .icons import emit_icon


class TNSXTranspiler:
    """
    TNSX (React-in-TNS) Transpiler & Compile-Time Layout Engine.
    Преобразует декларативную разметку (JSX/HTML-подобные теги) в оптимизированный TNS-код
    с автоматическим расчётом координат, отступов и выравниваний.
    """
    def __init__(self, base_dir: Optional[str] = None):
        self.base_dir = base_dir
        self.screen_width = 320
        self.screen_height = 200
        self.in_taskbar = False
        self.taskbar_y = 182
        self.taskbar_current_x = 2
        self.in_window = False
        self.window_rect = (0, 0, 0, 0)
        self.layout_engine = LayoutEngine(self.screen_width, self.screen_height)
        self.stylesheet = TCSSStyleSheet(base_dir)
        self.declarative_ui_pass = DeclarativeUIPass(self.stylesheet)
        self.event_listeners: List[tuple] = []
        self.used_ui_tags = False
        self.used_render_tag = False

    @property
    def layout_stack(self) -> List[Dict[str, Any]]:
        return self.layout_engine.stack

    @property
    def styles(self) -> Dict[str, Dict[str, str]]:
        return self.stylesheet.styles

    def _register_event(self, x, y, w, h, attrs: Dict[str, str], widget_type: str = "default", extra: Optional[Dict[str, Any]] = None):
        action = attrs.get("onChange", attrs.get("onClick", attrs.get("on_click", attrs.get("action", attrs.get("onPress", "")))))
        if action in ("1", '""'):
            action = ""
        if action in ("exit()", "close()", "quit()"):
            action = "tnsx_running = 0"
        if not action and widget_type in ("default", "button"):
            return
        if widget_type == "checkbox" and not action and (not extra or extra.get("checked_var", "") in ("0", "1", "")):
            return
        if widget_type == "slider" and not action and (not extra or extra.get("val_var", "").isdigit()):
            return
        if widget_type == "input" and not action and (not extra or not extra.get("val_var", "")):
            return

        x_val = eval_coord(x)
        y_val = eval_coord(y)
        w_val = eval_coord(w)
        h_val = eval_coord(h)
        wait_release = "onPress" not in attrs
        self.event_listeners.append((x_val, y_val, w_val, h_val, action, wait_release, widget_type, extra or {}))

    def _get_bounds_condition(self, mx: str, my: str, x, y, w, h) -> str:
        right_x = str(x + w) if isinstance(x, int) and isinstance(w, int) else f"{x} + {w}"
        bottom_y = str(y + h) if isinstance(y, int) and isinstance(h, int) else f"{y} + {h}"
        return f"{mx} >= {x} and {mx} <= {right_x} and {my} >= {y} and {my} <= {bottom_y}"

    def _parse_attrs(self, tag_content: str) -> Dict[str, str]:
        attrs: Dict[str, str] = {}
        parts = tag_content.strip().split(None, 1)
        if len(parts) < 2:
            return attrs
        attr_str = parts[1]
        if attr_str.endswith('/'):
            attr_str = attr_str[:-1].strip()

        matches = re.findall(r'([\w-]+)(?:=(?:\{([^}]*)\}|"([^"]*)"|\'([^\']*)\'|([^\s>]+)))?', attr_str)
        for key, val_brace, val_d_quote, val_s_quote, val_no_quote in matches:
            val = val_brace or val_d_quote or val_s_quote or val_no_quote
            if not val:
                val = "1"
            attrs[key] = val.strip() if val else val
            if val_brace:
                attrs[key + "_is_expr"] = "1"
            elif val_d_quote or val_s_quote:
                attrs[key + "_is_str"] = "1"
        return attrs

    def _resolve_color(self, val: str) -> str:
        if not val:
            return "color.BLACK"
        if val.startswith("color.") or val.startswith("0x") or val.isdigit() or val.islower():
            return val
        return f"color.{val.upper()}"

    def _get_indent(self, line: str) -> str:
        return line[:len(line) - len(line.lstrip())]

    def _get_layout_coords(self, attrs: Dict[str, str], default_w: int = 0, default_h: int = 0, default_x: int = 0, default_y: int = 0):
        return self.layout_engine.get_coords(attrs, default_w, default_h, default_x, default_y)

    def _advance_layout_cursor(self, w: int, h: int, mt: int = 0, mb: int = 0, ml: int = 0, mr: int = 0):
        self.layout_engine.advance_cursor(w, h, mt, mb, ml, mr)

    def load_tcss(self, file_path: str):
        self.stylesheet.load_file(file_path)

    def get_compiled_widget_style(
        self,
        widget_type: str,
        cls_name: str = "",
        id_name: str = "",
        state: str = "",
        parent_tag: str = "",
    ) -> Dict[str, Any]:
        return self.declarative_ui_pass.get_compiled_widget_style(
            widget_type=widget_type,
            cls_name=cls_name,
            id_name=id_name,
            state=state,
            parent_tag=parent_tag,
        )

    def _apply_styles(self, tag_name: str, attrs: Dict[str, str]) -> Dict[str, str]:
        return self.stylesheet.apply(tag_name, attrs)

    def _emit_button_state(
        self,
        indent: str,
        x,
        y,
        w,
        h,
        text: str,
        offset_x: int,
        is_pressed: bool,
        bg_col: str = "color.LIGHT_GRAY",
        fg_col: str = "color.BLACK",
    ) -> List[str]:
        if is_pressed:
            return [
                f"{indent}button_frame({x}, {y}, {w}, {h}, color.DARK_GRAY, color.WHITE)",
                f"{indent}fill_rect({x+1 if isinstance(x, int) else f'{x}+1'}, {y+1 if isinstance(y, int) else f'{y}+1'}, {w-2 if isinstance(w, int) else f'{w}-2'}, {h-2 if isinstance(h, int) else f'{h}-2'}, {bg_col})",
                f"{indent}vga.draw_text({x + offset_x + 1 if isinstance(x, int) else f'{x} + {offset_x} + 1'}, {y + 4 if isinstance(y, int) else f'{y} + 4'}, \"{text}\", color.WHITE)",
            ]
        return [
            f"{indent}button_frame({x}, {y}, {w}, {h}, color.WHITE, color.DARK_GRAY)",
            f"{indent}fill_rect({x+1 if isinstance(x, int) else f'{x}+1'}, {y+1 if isinstance(y, int) else f'{y}+1'}, {w-2 if isinstance(w, int) else f'{w}-2'}, {h-2 if isinstance(h, int) else f'{h}-2'}, {bg_col})",
            f"{indent}vga.draw_text({x + offset_x if isinstance(x, int) else f'{x} + {offset_x}'}, {y + 3 if isinstance(y, int) else f'{y} + 3'}, \"{text}\", {fg_col})",
        ]

    def _collect_direct_children_specs(self, source_lines: List[str], start_idx: int, container_tag: str) -> List[Dict[str, Any]]:
        """Scans ahead from start_idx to matching </container_tag> and collects direct child tag specs."""
        children: List[Dict[str, Any]] = []
        depth = 0
        container_tags = ("VStack", "HStack", "Flex", "FlexBox", "Grid", "Box", "Div", "Panel", "Container", "Window", "Taskbar")
        j = start_idx
        while j < len(source_lines):
            s = source_lines[j].strip()
            if s.startswith("</") and s.endswith(">"):
                close_name = s[2:-1].strip()
                if depth == 0 and close_name == container_tag:
                    break
                if close_name in container_tags and depth > 0:
                    depth -= 1
                j += 1
                continue
            if s.startswith("<") and (s.endswith(">") or s.endswith("/>")) and not s.startswith("</"):
                tb = s[1:-1].strip()
                tname = tb.split()[0].lstrip("/")
                is_self_closing = s.endswith("/>")
                if depth == 0 and tname not in ("StyleSheet", "Link", "Style", "TCSS", "Events", "MouseEvents"):
                    c_attrs = self._apply_styles(tname, self._parse_attrs(tb))
                    c_attrs["tag"] = tname
                    children.append({"tag": tname, "attrs": c_attrs})
                if not is_self_closing and tname in container_tags:
                    depth += 1
            j += 1
        return children

    def _populate_container_layout(self, source_lines: List[str], next_idx: int, tag_name: str, stack_type: str, attrs: Dict[str, str]) -> None:
        if not self.layout_stack or stack_type not in ("flex", "grid"):
            return
        children_specs = self._collect_direct_children_specs(source_lines, next_idx, tag_name)
        if not children_specs:
            return
        top = self.layout_stack[-1]
        cx = int(top.get("raw_x", top.get("x", 0)))
        cy = int(top.get("raw_y", top.get("y", 0)))
        cw = int(top.get("max_w", 0)) or (self.screen_width - cx)
        ch = int(top.get("max_h", 0)) or (self.screen_height - cy)
        container_rect = (cx, cy, cw, ch)
        if stack_type == "flex":
            top["precomputed_rects"] = self.layout_engine.compute_flex_layout(container_rect, attrs, children_specs)
        elif stack_type == "grid":
            top["precomputed_rects"] = self.layout_engine.compute_grid_layout(container_rect, attrs, children_specs)

    def transpile(self, source_lines: List[str]) -> List[str]:
        source_lines = self.declarative_ui_pass.expand_variadic_add(source_lines)
        output_lines: List[Any] = []
        i = 0
        while i < len(source_lines):
            line = source_lines[i]
            stripped = line.strip()
            indent = self._get_indent(line)

            # Support top-level use_tcss("file.tcss") / @use_tcss("file.tcss") / # @tcss file.tcss in pure .tns files
            m_use_tcss = re.match(r'^@?use_tcss\(\s*["\']([^"\']+)["\']\s*\)\s*$', stripped)
            if m_use_tcss:
                self.load_tcss(m_use_tcss.group(1).strip())
                i += 1
                continue
            m_comment_tcss = re.match(r'^#\s*@(?:use_)?tcss\s+["\']?([^"\'\s]+)["\']?\s*$', stripped)
            if m_comment_tcss:
                self.load_tcss(m_comment_tcss.group(1).strip())
                output_lines.append(line.rstrip('\n'))
                i += 1
                continue

            if stripped == "</Taskbar>":
                self.in_taskbar = False
                if self.layout_stack and self.layout_stack[-1].get("tag") == "Taskbar":
                    self.layout_stack.pop()
                i += 1
                continue
            elif stripped == "</Window>":
                self.in_window = False
                if self.layout_stack and self.layout_stack[-1].get("tag") == "Window":
                    self.layout_stack.pop()
                i += 1
                continue
            elif stripped in ("</VStack>", "</HStack>", "</Flex>", "</FlexBox>", "</Grid>", "</Box>", "</Div>", "</Panel>", "</Container>"):
                self.layout_engine.pop_stack_container()
                i += 1
                continue

            if stripped.startswith("<") and (stripped.endswith(">") or stripped.endswith("/>")):
                tag_body = stripped[1:-1].strip()
                tag_name = tag_body.split()[0].lstrip('/')
                self.used_ui_tags = True
                attrs = self._parse_attrs(tag_body)

                if tag_name in ("StyleSheet", "Link", "Style", "TCSS"):
                    src = attrs.get("src", attrs.get("href", ""))
                    if src:
                        self.load_tcss(src)
                    i += 1
                    continue

                attrs = self._apply_styles(tag_name, attrs)

                if tag_name in ("Render", "App", "Component"):
                    self.used_render_tag = True
                    comp = attrs.get("component", attrs.get("target", "App")).strip('"\'')
                    bg = self._resolve_color(attrs.get("bg", "CYAN"))
                    exit_bin = attrs.get("exit", "").strip('"\'')
                    w = _parse_px_int(attrs.get("width", 320), 320)
                    h = _parse_px_int(attrs.get("height", 200), 200)
                    output_lines.extend([
                        f"{indent}vga.init(0x13)",
                        f"{indent}vga.use_buffer()",
                        f"{indent}mouse.init()",
                        f"{indent}fill_rect(0, 0, {w}, {h}, {bg})",
                        f"{indent}{comp}()",
                        f"{indent}mouse.update()",
                        f"{indent}tnsx_running = 1",
                        f"{indent}while tnsx_running == 1:",
                        f"{indent}    mouse.update()",
                        ("__TNSX_EVENT_DISPATCHER__", indent + "    "),
                        f"{indent}    if tnsx_k == keyb.ESC:",
                        f"{indent}        tnsx_running = 0",
                        f"{indent}mouse.shutdown()",
                        f"{indent}vga.reset()",
                    ])
                    if exit_bin and exit_bin.upper() != "GUI.BIN":
                        output_lines.append(f'{indent}os.exec("{exit_bin}")')
                    i += 1
                    continue

                if tag_name == "Screen":
                    bg = self._resolve_color(attrs.get("bg", "CYAN"))
                    w = _parse_px_int(attrs.get("width", self.screen_width), self.screen_width)
                    h = _parse_px_int(attrs.get("height", 182), 182)
                    output_lines.append(f"{indent}vga.use_buffer()")
                    output_lines.append(f"{indent}fill_rect(0, 0, {w}, {h}, {bg})")
                    i += 1
                    continue

                elif tag_name in ("VStack", "HStack", "Flex", "FlexBox", "Grid", "Box", "Div", "Panel", "Container"):
                    if not stripped.endswith("/>"):
                        display = str(attrs.get("display", "")).strip().lower()
                        if tag_name in ("Flex", "FlexBox") or display == "flex":
                            stack_type = "flex"
                        elif tag_name == "Grid" or display == "grid":
                            stack_type = "grid"
                        elif tag_name == "HStack":
                            stack_type = "hstack"
                        else:
                            stack_type = "vstack"
                        self.layout_engine.push_stack_container(stack_type, tag_name, attrs)
                        self._populate_container_layout(source_lines, i + 1, tag_name, stack_type, attrs)
                    i += 1
                    continue

                elif tag_name == "Text":
                    text = attrs.get("text", "")
                    color_val = self._resolve_color(attrs.get("color", attrs.get("fg", "DARK_GRAY")))
                    align = attrs.get("align", "left")
                    mt, mb, ml, mr = extract_margins(attrs)

                    char_len = len(text)
                    text_px_width = char_len * 8

                    if self.layout_stack and self.layout_stack[-1].get("precomputed_rects") and "x" not in attrs and "y" not in attrs:
                        px, py, pw, ph = self._get_layout_coords(attrs, default_w=text_px_width, default_h=_parse_px_int(attrs.get("height", 10), 10))
                        x = str(px)
                        y = str(py)
                    else:
                        if "y" in attrs:
                            y = attrs["y"]
                        elif self.layout_stack:
                            y = str(self.layout_stack[-1]["cur_y"] + mt)
                        else:
                            y = "0"

                        if "x" in attrs:
                            x = attrs["x"]
                        elif align == "center":
                            if self.layout_stack and self.layout_stack[-1].get("max_w", 0) > 0:
                                cw = self.layout_stack[-1]["max_w"]
                                cx = self.layout_stack[-1]["x"]
                                x_val = cx + (cw - text_px_width) // 2
                            else:
                                x_val = (self.screen_width - text_px_width) // 2
                            x = str(max(0, x_val))
                        elif align == "right":
                            if self.layout_stack and self.layout_stack[-1].get("max_w", 0) > 0:
                                cw = self.layout_stack[-1]["max_w"]
                                cx = self.layout_stack[-1]["x"]
                                x = str(cx + cw - text_px_width - 4)
                            else:
                                x = str(self.screen_width - text_px_width - 4)
                        elif self.layout_stack:
                            x = str(self.layout_stack[-1]["cur_x"] + ml)
                        else:
                            x = "0"

                        if "x" not in attrs or "y" not in attrs:
                            self._advance_layout_cursor(text_px_width, _parse_px_int(attrs.get("height", 10), 10), mt, mb, ml, mr)

                    if attrs.get("shadow", "0") != "0" and attrs.get("shadow") != "false":
                        shadow_color = self._resolve_color(attrs.get("shadow", "DARK_GRAY"))
                        output_lines.append(f'{indent}vga.draw_text({x}-1, {y}-1, "{text}", {shadow_color})')
                    output_lines.append(f'{indent}vga.draw_text({x}, {y}, "{text}", {color_val})')
                    i += 1
                    continue

                elif tag_name == "Taskbar":
                    self.taskbar_y = _parse_px_int(attrs.get("y", 182), 182)
                    h = _parse_px_int(attrs.get("height", 18), 18)
                    bg = self._resolve_color(attrs.get("bg", "LIGHT_GRAY"))
                    self.taskbar_current_x = 2
                    if not stripped.endswith("/>"):
                        self.in_taskbar = True
                        self.layout_stack.append({
                            "type": "taskbar", "tag": "Taskbar",
                            "x": 2, "y": self.taskbar_y + 2,
                            "cur_x": 2, "cur_y": self.taskbar_y + 2,
                            "gap": 2, "max_w": 320, "max_h": h - 4
                        })
                    output_lines.append(f"{indent}button_frame(0, {self.taskbar_y}, 320, {h}, color.WHITE, color.DARK_GRAY)")
                    output_lines.append(f"{indent}fill_rect(1, {self.taskbar_y + 1}, 318, {h - 2}, {bg})")
                    i += 1
                    continue

                elif tag_name == "Button":
                    w = _parse_px_int(attrs.get("width", 60), 60)
                    h = _parse_px_int(attrs.get("height", 14), 14)
                    text = attrs.get("text", "")
                    pressed = attrs.get("pressed", "0")
                    btn_bg = self._resolve_color(attrs.get("bg", "LIGHT_GRAY"))
                    btn_fg = self._resolve_color(attrs.get("fg", attrs.get("color", "BLACK")))

                    if self.in_taskbar and "x" not in attrs and not self.layout_stack:
                        x = self.taskbar_current_x
                        y = self.taskbar_y + 2
                        self.taskbar_current_x += w
                    else:
                        x, y, w, h = self._get_layout_coords(attrs, default_w=w, default_h=h)
                        if self.in_taskbar:
                            self.taskbar_current_x = x + w

                    text_px_width = len(text) * 8
                    offset_x = max(2, (w - text_px_width) // 2)
                    self._register_event(
                        x,
                        y,
                        w,
                        h,
                        attrs,
                        widget_type="button",
                        extra={"text": text, "offset_x": offset_x, "w": w, "h": h, "bg": btn_bg, "fg": btn_fg},
                    )

                    if pressed == "1":
                        output_lines.extend(self._emit_button_state(indent, x, y, w, h, text, offset_x, True, btn_bg, btn_fg))
                    elif pressed == "0":
                        output_lines.extend(self._emit_button_state(indent, x, y, w, h, text, offset_x, False, btn_bg, btn_fg))
                    else:
                        output_lines.append(f"{indent}if {pressed} == 1:")
                        output_lines.extend(self._emit_button_state(indent + "    ", x, y, w, h, text, offset_x, True, btn_bg, btn_fg))
                        output_lines.append(f"{indent}else:")
                        output_lines.extend(self._emit_button_state(indent + "    ", x, y, w, h, text, offset_x, False, btn_bg, btn_fg))
                    i += 1
                    continue

                elif tag_name == "StatusBox":
                    w = _parse_px_int(attrs.get("width", 172), 172)
                    text = attrs.get("text", "")
                    margin = _parse_px_int(attrs.get("margin", 2), 2)
                    h = 14

                    if self.in_taskbar and "x" not in attrs and not self.layout_stack:
                        self.taskbar_current_x += margin
                        x = self.taskbar_current_x
                        y = self.taskbar_y + 2
                        self.taskbar_current_x += w
                    else:
                        if "margin-left" not in attrs and "margin" not in attrs:
                            attrs["margin-left"] = str(margin)
                        x, y, w, h = self._get_layout_coords(attrs, default_w=w, default_h=h)
                        if self.in_taskbar:
                            self.taskbar_current_x = x + w

                    self._register_event(x, y, w, h, attrs)
                    text_px_width = len(text) * 8
                    offset_x = max(2, (w - text_px_width) // 2)
                    output_lines.append(f"{indent}button_frame({x}, {y}, {w}, {h}, color.DARK_GRAY, color.WHITE)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, {w-2}, {h-2}, color.LIGHT_GRAY)")
                    output_lines.append(f'{indent}vga.draw_text({x + offset_x}, {y + 3}, "{text}", color.DARK_GRAY)')
                    i += 1
                    continue

                elif tag_name == "ClockBox":
                    x, y, w, h = self._get_layout_coords(attrs, default_w=_parse_px_int(attrs.get("width", 78), 78), default_h=14, default_x=240, default_y=184)
                    self._register_event(x, y, w, h, attrs)
                    val = attrs.get("value", attrs.get("text", '"00:00:00"'))
                    offset_x = (w - 64) // 2
                    output_lines.append(f"{indent}button_frame({x}, {y}, {w}, {h}, color.DARK_GRAY, color.WHITE)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, {w-2}, {h-2}, color.LIGHT_GRAY)")
                    output_lines.append(f"{indent}vga.draw_text({x + offset_x}, {y + 3}, {val}, color.BLUE)")
                    i += 1
                    continue

                elif tag_name == "RepaintClock":
                    x, y, w, h = self._get_layout_coords(attrs, default_w=_parse_px_int(attrs.get("width", 78), 78), default_h=14, default_x=240, default_y=184)
                    val = attrs.get("value", attrs.get("text", '"00:00:00"'))
                    offset_x = (w - 64) // 2
                    output_lines.extend([
                        f"{indent}mouse.erase(0, 0)",
                        f"{indent}fill_rect({x+1}, {y+1}, {w-2}, 12, color.LIGHT_GRAY)",
                        f"{indent}vga.draw_text({x + offset_x}, {y + 3}, {val}, color.BLUE)",
                        f"{indent}mouse.update()",
                    ])
                    i += 1
                    continue

                elif tag_name == "Window":
                    w = _parse_px_int(attrs.get("width", 176), 176)
                    h = _parse_px_int(attrs.get("height", 106), 106)
                    default_x = max(2, (self.screen_width - w) // 2)
                    default_y = max(2, (200 - h) // 2)
                    x = _parse_px_int(attrs.get("x", default_x), default_x)
                    y = _parse_px_int(attrs.get("y", default_y), default_y)
                    title = attrs.get("title", "")
                    self.window_rect = (x, y, w, h)
                    self._register_event(x, y, w, h, attrs)

                    pad = _parse_px_int(attrs.get("padding", 12), 12)
                    gap = _parse_px_int(attrs.get("gap", 6), 6)
                    start_x = x + pad
                    start_y = y + (22 if title else pad) + _parse_px_int(attrs.get("padding-top", attrs.get("padding_top", 0)), 0)
                    if not stripped.endswith("/>"):
                        self.in_window = True
                        win_display = str(attrs.get("display", "window")).strip().lower()
                        win_type = win_display if win_display in ("flex", "grid") else "window"
                        self.layout_stack.append({
                            "type": win_type, "tag": "Window",
                            "raw_x": start_x, "raw_y": start_y,
                            "x": start_x, "y": start_y,
                            "cur_x": start_x, "cur_y": start_y,
                            "gap": gap, "padding": pad,
                            "max_w": w - 2 * pad, "max_h": h - start_y + y - pad,
                            "precomputed_rects": [],
                        })
                        if win_type in ("flex", "grid"):
                            win_layout_attrs = dict(attrs)
                            win_layout_attrs["padding"] = "0"
                            self._populate_container_layout(source_lines, i + 1, "Window", win_type, win_layout_attrs)

                    win_bg = self._resolve_color(attrs.get("bg", "LIGHT_GRAY"))
                    win_acc = self._resolve_color(attrs.get("acc", attrs.get("accent-color", "BLUE")))
                    win_fg = self._resolve_color(attrs.get("fg", attrs.get("color", "WHITE")))
                    output_lines.append(f"{indent}button_frame({x}, {y}, {w}, {h}, color.WHITE, color.DARK_GRAY)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, {w-2}, {h-2}, {win_bg})")
                    if title:
                        header_h = 14
                        header_w = w - 4
                        text_w = len(title) * 8
                        header_x = x + 2
                        header_y = y + 3
                        title_offset_x = max(2, (header_w - text_w) // 2)
                        output_lines.append(f"{indent}fill_rect({header_x}, {header_y}, {header_w}, {header_h}, {win_acc})")
                        output_lines.append(f'{indent}vga.draw_text({header_x + title_offset_x}, {header_y + 3}, "{title}", {win_fg})')
                    i += 1
                    continue

                elif tag_name == "MenuItem":
                    x, y, w, h = self._get_layout_coords(attrs, default_w=int(attrs.get("width", 168)), default_h=int(attrs.get("height", 13)), default_x=6, default_y=0)
                    text = attrs.get("text", '""')
                    selected = attrs.get("selected", "0")
                    self._register_event(x, y, w, h, attrs)

                    if selected == "1":
                        output_lines.extend([
                            f"{indent}button_frame({x}, {y}, {w}, {h}, color.BLUE, color.BLUE)",
                            f"{indent}fill_rect({x}+1, {y}+1, {w}-2, {h}-2, color.BLUE)",
                            f"{indent}vga.draw_text({x} + 8, {y} + 3, {text}, color.WHITE)",
                        ])
                    elif selected == "0":
                        output_lines.extend([
                            f"{indent}button_frame({x}, {y}, {w}, {h}, color.LIGHT_GRAY, color.LIGHT_GRAY)",
                            f"{indent}fill_rect({x}+1, {y}+1, {w}-2, {h}-2, color.LIGHT_GRAY)",
                            f"{indent}vga.draw_text({x} + 8, {y} + 3, {text}, color.BLACK)",
                        ])
                    else:
                        output_lines.extend([
                            f"{indent}if {selected} == 1:",
                            f"{indent}    button_frame({x}, {y}, {w}, {h}, color.BLUE, color.BLUE)",
                            f"{indent}    fill_rect({x}+1, {y}+1, {w}-2, {h}-2, color.BLUE)",
                            f"{indent}    vga.draw_text({x} + 8, {y} + 3, {text}, color.WHITE)",
                            f"{indent}else:",
                            f"{indent}    button_frame({x}, {y}, {w}, {h}, color.LIGHT_GRAY, color.LIGHT_GRAY)",
                            f"{indent}    fill_rect({x}+1, {y}+1, {w}-2, {h}-2, color.LIGHT_GRAY)",
                            f"{indent}    vga.draw_text({x} + 8, {y} + 3, {text}, color.BLACK)",
                        ])
                    i += 1
                    continue

                elif tag_name == "Icon":
                    label = attrs.get("label", "")
                    icon_type = attrs.get("type", "shell")
                    default_h = 36 if label else 24
                    x, y, w, h = self._get_layout_coords(attrs, default_w=24, default_h=default_h, default_x=16, default_y=10)
                    self._register_event(x, y, 24, default_h, attrs)
                    output_lines.extend(emit_icon(icon_type, x, y, label, indent))
                    i += 1
                    continue

                elif tag_name == "Input":
                    x, y, w, h = self._get_layout_coords(attrs, default_w=int(attrs.get("width", 120)), default_h=int(attrs.get("height", 16)), default_x=0, default_y=0)
                    val = attrs.get("value", attrs.get("text", '""'))
                    placeholder = attrs.get("placeholder", '""')
                    focus = attrs.get("focus", "0")
                    bg = self._resolve_color(attrs.get("bg", "WHITE"))
                    is_expr = attrs.get("value_is_expr") == "1" or (attrs.get("value_is_str") != "1" and not (val.startswith('"') or val.startswith("'") or val == '""'))

                    extra_info = {
                        "val_var": val if is_expr else "",
                        "focus": focus,
                        "bg": bg,
                        "w": w,
                        "h": h
                    }
                    self._register_event(x, y, w, h, attrs, widget_type="input", extra=extra_info)

                    output_lines.append(f"{indent}button_frame({x}, {y}, {w}, {h}, color.DARK_GRAY, color.WHITE)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, {w-2}, {h-2}, {bg})")

                    text_x = x + 4
                    text_y = y + 4
                    if val and val != '""':
                        if is_expr:
                            output_lines.append(f"{indent}vga.draw_text({text_x}, {text_y}, {val}, color.BLACK)")
                            if focus in ("1", 1):
                                output_lines.append(f"{indent}fill_rect({text_x} + (len({val}) * 8) + 1, {y + 3}, 2, {h - 6}, color.BLACK)")
                        else:
                            output_lines.append(f'{indent}vga.draw_text({text_x}, {text_y}, "{val}", color.BLACK)')
                            if focus in ("1", 1):
                                cur_offset = len(val.strip('"')) * 8
                                output_lines.append(f"{indent}fill_rect({text_x + cur_offset + 1}, {y + 3}, 2, {h - 6}, color.BLACK)")
                    elif placeholder and placeholder != '""':
                        output_lines.append(f'{indent}vga.draw_text({text_x}, {text_y}, "{placeholder}", color.DARK_GRAY)')
                        if focus in ("1", 1):
                            output_lines.append(f"{indent}fill_rect({text_x}, {y + 3}, 2, {h - 6}, color.BLACK)")
                    elif focus in ("1", 1):
                        output_lines.append(f"{indent}fill_rect({text_x}, {y + 3}, 2, {h - 6}, color.BLACK)")
                    i += 1
                    continue

                elif tag_name == "Table":
                    cols = int(attrs.get("cols", 3))
                    rows = int(attrs.get("rows", 5))
                    header = attrs.get("header", "")
                    bg = self._resolve_color(attrs.get("bg", "WHITE"))
                    x, y, w, h = self._get_layout_coords(attrs, default_w=int(attrs.get("width", 200)), default_h=int(attrs.get("height", 120)), default_x=10, default_y=40)
                    self._register_event(x, y, w, h, attrs)

                    output_lines.append(f"{indent}button_frame({x}, {y}, {w}, {h}, color.DARK_GRAY, color.WHITE)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, {w-2}, {h-2}, {bg})")

                    header_h = 16
                    if header:
                        output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, {w-2}, {header_h}, color.LIGHT_GRAY)")
                        output_lines.append(f"{indent}fill_rect({x+1}, {y + header_h + 1}, {w-2}, 1, color.DARK_GRAY)")
                        col_names = [h_name.strip() for h_name in header.split(",")]
                        col_w = (w - 2) // max(1, cols)
                        for col_idx, name in enumerate(col_names[:cols]):
                            cx = x + 1 + col_idx * col_w + 4
                            output_lines.append(f'{indent}vga.draw_text({cx}, {y + 4}, "{name}", color.BLACK)')

                    col_w = (w - 2) // max(1, cols)
                    for col_idx in range(1, cols):
                        lx = x + 1 + col_idx * col_w
                        output_lines.append(f"{indent}fill_rect({lx}, {y+1}, 1, {h-2}, color.LIGHT_GRAY)")

                    row_h = (h - 2 - (header_h if header else 0)) // max(1, rows)
                    start_row_y = y + 1 + (header_h + 1 if header else 0)
                    for row_idx in range(1, rows):
                        ly = start_row_y + row_idx * row_h
                        output_lines.append(f"{indent}fill_rect({x+1}, {ly}, {w-2}, 1, color.LIGHT_GRAY)")
                    i += 1
                    continue

                elif tag_name == "ProgressBar":
                    val_str = attrs.get("value", "50")
                    color_val = self._resolve_color(attrs.get("color", "BLUE"))
                    bg = self._resolve_color(attrs.get("bg", "LIGHT_GRAY"))
                    x, y, w, h = self._get_layout_coords(attrs, default_w=int(attrs.get("width", 150)), default_h=int(attrs.get("height", 14)), default_x=50, default_y=50)
                    self._register_event(x, y, w, h, attrs)

                    output_lines.append(f"{indent}button_frame({x}, {y}, {w}, {h}, color.DARK_GRAY, color.WHITE)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, {w-2}, {h-2}, {bg})")
                    if val_str.isdigit():
                        pct = min(100, max(0, int(val_str)))
                        fill_w = ((w - 4) * pct) // 100
                        if fill_w > 0:
                            output_lines.append(f"{indent}fill_rect({x+2}, {y+2}, {fill_w}, {h-4}, {color_val})")
                    else:
                        output_lines.append(f"{indent}fill_rect({x+2}, {y+2}, ({val_str} * ({w-4})) / 100, {h-4}, {color_val})")
                    i += 1
                    continue

                elif tag_name == "Checkbox":
                    label = attrs.get("label", "")
                    checked = attrs.get("checked", "0")
                    default_w = 12 + (len(label) * 8 + 8 if label else 0)
                    x, y, w, h = self._get_layout_coords(attrs, default_w=default_w, default_h=14, default_x=20, default_y=20)
                    self._register_event(x, y, w, 14, attrs, widget_type="checkbox", extra={"checked_var": checked, "label": label})

                    output_lines.append(f"{indent}button_frame({x}, {y}, 12, 12, color.DARK_GRAY, color.WHITE)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, 10, 10, color.WHITE)")
                    if checked == "1":
                        output_lines.append(f"{indent}fill_rect({x+3}, {y+3}, 6, 6, color.BLACK)")
                    elif checked != "0":
                        output_lines.append(f"{indent}if {checked} == 1:")
                        output_lines.append(f"{indent}    fill_rect({x+3}, {y+3}, 6, 6, color.BLACK)")
                    if label:
                        output_lines.append(f'{indent}vga.draw_text({x+16}, {y+2}, "{label}", color.BLACK)')
                    i += 1
                    continue

                elif tag_name == "Slider":
                    val_str = attrs.get("value", "50")
                    x, y, w, h = self._get_layout_coords(attrs, default_w=int(attrs.get("width", 100)), default_h=16, default_x=30, default_y=30)
                    self._register_event(x, y, w, 16, attrs, widget_type="slider", extra={"val_var": val_str, "w": w, "bg": self._resolve_color(attrs.get("bg", "CYAN"))})

                    output_lines.append(f"{indent}button_frame({x}, {y+5}, {w}, 4, color.DARK_GRAY, color.WHITE)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+6}, {w-2}, 2, color.DARK_GRAY)")
                    if val_str.isdigit():
                        pct = min(100, max(0, int(val_str)))
                        hx = x + ((w - 10) * pct) // 100
                        output_lines.append(f"{indent}button_frame({hx}, {y}, 10, 14, color.WHITE, color.DARK_GRAY)")
                        output_lines.append(f"{indent}fill_rect({hx+1}, {y+1}, 8, 12, color.LIGHT_GRAY)")
                    else:
                        output_lines.append(f"{indent}button_frame({x} + (({val_str} * ({w}-10)) / 100), {y}, 10, 14, color.WHITE, color.DARK_GRAY)")
                        output_lines.append(f"{indent}fill_rect({x} + (({val_str} * ({w}-10)) / 100) + 1, {y+1}, 8, 12, color.LIGHT_GRAY)")
                    i += 1
                    continue

                elif tag_name == "Card":
                    title = attrs.get("title", "")
                    bg = self._resolve_color(attrs.get("bg", "LIGHT_GRAY"))
                    x, y, w, h = self._get_layout_coords(attrs, default_w=int(attrs.get("width", 140)), default_h=int(attrs.get("height", 80)), default_x=10, default_y=10)
                    self._register_event(x, y, w, h, attrs)

                    output_lines.append(f"{indent}button_frame({x}, {y}, {w}, {h}, color.WHITE, color.DARK_GRAY)")
                    output_lines.append(f"{indent}fill_rect({x+1}, {y+1}, {w-2}, {h-2}, {bg})")
                    if title:
                        output_lines.append(f"{indent}button_frame({x+2}, {y+2}, {w-4}, 16, color.LIGHT_GRAY, color.DARK_GRAY)")
                        output_lines.append(f"{indent}fill_rect({x+3}, {y+3}, {w-6}, 14, color.DARK_GRAY)")
                        output_lines.append(f'{indent}vga.draw_text({x+6}, {y+6}, "{title}", color.WHITE)')
                    i += 1
                    continue

            if stripped == "mouse.update()":
                output_lines.append(line.rstrip('\n'))
                output_lines.append(("__TNSX_EVENT_DISPATCHER__", indent))
                i += 1
                continue
            elif stripped in ("<Events />", "<Events>", "<MouseEvents />", "<MouseEvents>", "mouse.events()"):
                output_lines.append(("__TNSX_EVENT_DISPATCHER__", indent))
                i += 1
                continue

            output_lines.append(line.rstrip('\n'))
            i += 1

        return self._expand_event_dispatchers(output_lines)

    def _emit_wait_release(self, indent: str) -> List[str]:
        return [
            f"{indent}tnsx_hold = 1",
            f"{indent}while tnsx_hold == 1:",
            f"{indent}    if mouse.click() == 0:",
            f"{indent}        tnsx_hold = 0",
        ]

    def _emit_action_statements(self, action: str, indent: str) -> List[str]:
        res = []
        for stmt in action.split(';'):
            stmt = stmt.strip()
            if stmt and stmt not in ('""', "1"):
                res.append(f"{indent}{stmt}")
        return res

    def _expand_event_dispatchers(self, output_lines: List[Any]) -> List[str]:
        final_lines: List[str] = []
        for item in output_lines:
            if isinstance(item, tuple) and item[0] == "__TNSX_EVENT_DISPATCHER__":
                indent = item[1]
                if self.event_listeners or self.used_render_tag:
                    final_lines.append(f"{indent}tnsx_k = check_key()")
                    final_lines.append(f"{indent}tnsx_ascii = tnsx_k - ((tnsx_k / 256) * 256)")
                if self.event_listeners:
                    final_lines.append(f"{indent}if mouse.click() == 1:")
                    final_lines.append(f"{indent}    tnsx_mx = mouse.x()")
                    final_lines.append(f"{indent}    tnsx_my = mouse.y()")
                    for x, y, w, h, action, wait_release, widget_type, extra in self.event_listeners:
                        cond = self._get_bounds_condition("tnsx_mx", "tnsx_my", x, y, w, h)
                        final_lines.append(f"{indent}    if {cond}:")
                        inner_indent = indent + "        "
                        if widget_type == "button":
                            b_bg = extra.get("bg", "color.LIGHT_GRAY")
                            b_fg = extra.get("fg", "color.BLACK")
                            final_lines.extend([
                                f"{inner_indent}mouse.erase(0, 0)",
                                f"{inner_indent}button_frame({x}, {y}, {w}, {h}, color.DARK_GRAY, color.WHITE)",
                                f"{inner_indent}fill_rect({x}+1, {y}+1, {w}-2, {h}-2, {b_bg})",
                                f"{inner_indent}vga.draw_text({x} + {extra['offset_x']} + 1, {y} + 4, \"{extra['text']}\", color.WHITE)",
                                f"{inner_indent}mouse.update()",
                            ])
                            if wait_release:
                                final_lines.extend(self._emit_wait_release(inner_indent))
                            final_lines.extend([
                                f"{inner_indent}mouse.erase(0, 0)",
                                f"{inner_indent}button_frame({x}, {y}, {w}, {h}, color.WHITE, color.DARK_GRAY)",
                                f"{inner_indent}fill_rect({x}+1, {y}+1, {w}-2, {h}-2, {b_bg})",
                                f"{inner_indent}vga.draw_text({x} + {extra['offset_x']}, {y} + 3, \"{extra['text']}\", {b_fg})",
                                f"{inner_indent}mouse.update()",
                            ])
                            final_lines.extend(self._emit_action_statements(action, inner_indent))
                        elif widget_type == "checkbox":
                            var_name = extra.get("checked_var", "")
                            if var_name not in ("0", "1", ""):
                                final_lines.extend([
                                    f"{inner_indent}mouse.erase(0, 0)",
                                    f"{inner_indent}{var_name} = 1 - {var_name}",
                                    f"{inner_indent}button_frame({x}, {y}, 12, 12, color.DARK_GRAY, color.WHITE)",
                                    f"{inner_indent}fill_rect({x}+1, {y}+1, 10, 10, color.WHITE)",
                                    f"{inner_indent}if {var_name} == 1:",
                                    f"{inner_indent}    fill_rect({x}+3, {y}+3, 6, 6, color.BLACK)",
                                    f"{inner_indent}mouse.update()",
                                ])
                            if wait_release:
                                final_lines.extend(self._emit_wait_release(inner_indent))
                            final_lines.extend(self._emit_action_statements(action, inner_indent))
                        elif widget_type == "slider":
                            var_name = extra.get("val_var", "")
                            bg_color = extra.get("bg", "color.CYAN")
                            w_val = extra.get("w", 100)
                            if not var_name.isdigit() and var_name != "":
                                final_lines.extend([
                                    f"{inner_indent}tnsx_sl_prev = ({var_name} * ({w_val} - 10)) / 100",
                                    f"{inner_indent}tnsx_hold = 1",
                                    f"{inner_indent}while tnsx_hold == 1:",
                                    f"{inner_indent}    if mouse.click() == 0:",
                                    f"{inner_indent}        tnsx_hold = 0",
                                    f"{inner_indent}    else:",
                                    f"{inner_indent}        tnsx_sl_x = mouse.x() - {x}",
                                    f"{inner_indent}        if tnsx_sl_x < 0:",
                                    f"{inner_indent}            tnsx_sl_x = 0",
                                    f"{inner_indent}        if tnsx_sl_x > {w_val - 10}:",
                                    f"{inner_indent}            tnsx_sl_x = {w_val - 10}",
                                    f"{inner_indent}        if tnsx_sl_x != tnsx_sl_prev:",
                                    f"{inner_indent}            mouse.erase(0, 0)",
                                    f"{inner_indent}            fill_rect({x} + tnsx_sl_prev, {y}, 10, 14, {bg_color})",
                                    f"{inner_indent}            button_frame({x}, {y}+5, {w_val}, 4, color.DARK_GRAY, color.WHITE)",
                                    f"{inner_indent}            fill_rect({x}+1, {y}+6, {w_val}-2, 2, color.DARK_GRAY)",
                                    f"{inner_indent}            button_frame({x} + tnsx_sl_x, {y}, 10, 14, color.WHITE, color.DARK_GRAY)",
                                    f"{inner_indent}            fill_rect({x} + tnsx_sl_x + 1, {y}+1, 8, 12, color.LIGHT_GRAY)",
                                    f"{inner_indent}            mouse.update()",
                                    f"{inner_indent}            tnsx_sl_prev = tnsx_sl_x",
                                    f"{inner_indent}            {var_name} = (tnsx_sl_x * 100) / ({w_val} - 10)",
                                ])
                            final_lines.extend(self._emit_action_statements(action, inner_indent))
                        elif widget_type == "input":
                            if wait_release:
                                final_lines.extend(self._emit_wait_release(inner_indent))
                        else:
                            if wait_release:
                                final_lines.extend(self._emit_wait_release(inner_indent))
                            final_lines.extend(self._emit_action_statements(action, inner_indent))

                    input_listeners = [item for item in self.event_listeners if item[6] == "input" and item[7] and item[7].get("val_var")]
                    for ix, iy, iw, ih, iact, iwait, itype, iextra in input_listeners:
                        ivar = iextra["val_var"]
                        ibg = iextra.get("bg", "color.WHITE")
                        max_chars = max(1, int((iw - 12) / 8))
                        if ivar:
                            final_lines.extend([
                                f"{indent}if tnsx_ascii == 8 and len({ivar}) > 0:",
                                f"{indent}    pop_char({ivar})",
                                f"{indent}    mouse.erase(0, 0)",
                                f"{indent}    fill_rect({ix+1}, {iy+1}, {iw-2}, {ih-2}, {ibg})",
                                f"{indent}    vga.draw_text({ix + 4}, {iy + 4}, {ivar}, color.BLACK)",
                                f"{indent}    fill_rect({ix + 4} + (len({ivar}) * 8) + 1, {iy + 3}, 2, {ih - 6}, color.BLACK)",
                                f"{indent}    mouse.update()",
                                f"{indent}if tnsx_ascii >= 32 and tnsx_ascii <= 126 and len({ivar}) < {max_chars}:",
                                f"{indent}    {ivar} = {ivar} + chr(tnsx_ascii)",
                                f"{indent}    mouse.erase(0, 0)",
                                f"{indent}    fill_rect({ix+1}, {iy+1}, {iw-2}, {ih-2}, {ibg})",
                                f"{indent}    vga.draw_text({ix + 4}, {iy + 4}, {ivar}, color.BLACK)",
                                f"{indent}    fill_rect({ix + 4} + (len({ivar}) * 8) + 1, {iy + 3}, 2, {ih - 6}, color.BLACK)",
                                f"{indent}    mouse.update()",
                            ])
            else:
                final_lines.append(item)

        if self.used_ui_tags:
            full_code_str = "\n".join(final_lines)
            needed = []
            if "import vga" not in full_code_str:
                needed.append("import vga\n")
            if "import color" not in full_code_str:
                needed.append("import color\n")
            if "import mouse" not in full_code_str:
                needed.append("import mouse\n")
            if "import keyb" not in full_code_str:
                needed.append("import keyb\n")
            if "os." in full_code_str and "import os" not in full_code_str:
                needed.append("import os\n")
            if "from library import" not in full_code_str:
                needed.append("from library import *\n")
            if needed:
                final_lines = needed + final_lines

        if not self.stylesheet.styles and self.base_dir and os.path.isdir(self.base_dir):
            joined_preview = "\n".join(final_lines)
            if ".cls(" in joined_preview:
                tcss_files = sorted(
                    f for f in os.listdir(self.base_dir) if f.lower().endswith(".tcss")
                )
                if len(tcss_files) == 1:
                    self.load_tcss(os.path.join(self.base_dir, tcss_files[0]))

        if self.stylesheet.styles:
            final_lines = self.declarative_ui_pass.apply_tcss_to_declarative_calls(
                final_lines, self.stylesheet
            )

        return final_lines
