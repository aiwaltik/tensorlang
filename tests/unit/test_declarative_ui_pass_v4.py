# tests/unit/test_declarative_ui_pass_v4.py
import os
import tempfile

from tensorlang.frontend.tnsx.declarative_ui_pass import (
    DeclarativeUIPass,
    apply_tcss_to_declarative_calls,
    expand_variadic_add,
    get_compiled_widget_style,
    split_balanced_args,
)
from tensorlang.frontend.tnsx.layout import (
    _parse_px_int,
    _resolve_dimension,
    auto_measure_widget,
    eval_coord,
)
from tensorlang.frontend.tnsx.tcss_parser import (
    TCSSStyleSheet,
    parse_css_unit,
    safe_eval_int,
)
from tensorlang.frontend.tnsx.transpiler import TNSXTranspiler


def test_tcss_v4_min_max_clamp_functions():
    # min(120px, 50%) against parent_span=200 -> min(120, 100) = 100
    assert parse_css_unit("min(120px, 50%)", parent_span=200) == 100
    # min(120px, 50%) against default parent_span=320 -> min(120, 160) = 120
    assert parse_css_unit("min(120px, 50%)", parent_span=320) == 120

    # max(24px, 10%) against parent_span=200 -> max(24, 20) = 24
    assert parse_css_unit("max(24px, 10%)", parent_span=200) == 24
    # max(24px, 10%) against parent_span=300 -> max(24, 30) = 30
    assert parse_css_unit("max(24px, 10%)", parent_span=300) == 30

    # clamp(16px, 20%, 80px)
    assert parse_css_unit("clamp(16px, 20%, 80px)", parent_span=50) == 16
    assert parse_css_unit("clamp(16px, 20%, 80px)", parent_span=200) == 40
    assert parse_css_unit("clamp(16px, 20%, 80px)", parent_span=500) == 80

    # Nested calc(10px + min(20px, 30px)) and min(120px, calc(50% - 10px))
    assert parse_css_unit("calc(10px + min(20px, 30px))") == 30
    assert parse_css_unit("calc(max(12px, 18px) + clamp(4px, 10px, 8px))") == 26
    assert parse_css_unit("min(120px, calc(50% - 10px))", parent_span=200) == 90
    assert safe_eval_int("10 + min(20, 30)") == 30


def test_tcss_v4_min_max_clamp_in_stylesheet_and_vars():
    sheet = TCSSStyleSheet()
    sheet.parse_string(
        """
        :root {
            --btn-min: 24px;
            --card-max: 140px;
        }
        .sized {
            width: min(var(--card-max), 50%);
            height: max(var(--btn-min), 10%);
            padding: clamp(4px, 6px, 12px);
        }
        """
    )
    style = sheet.get_style("Box", cls_name="sized")
    assert style["width"] == "140"
    assert style["height"] == "32"
    assert style["padding"] == "6"


def test_tcss_v4_pseudo_states_focused_disabled_checked():
    sheet = TCSSStyleSheet()
    sheet.parse_string(
        """
        Button {
            background-color: light-gray;
            color: black;
            border-color: dark-gray;
        }
        Button:hover {
            background-color: white;
        }
        Button:pressed {
            background-color: dark-gray;
            color: white;
        }
        Button:focused {
            border-color: yellow;
        }
        Button:disabled {
            background-color: dark-gray;
            color: light-gray;
        }
        .primary:focused {
            border-color: light-cyan;
        }
        .primary:active {
            background-color: blue;
        }
        #submit_btn:disabled {
            border-color: red;
        }
        Checkbox:checked {
            accent-color: light-green;
            color: yellow;
        }
        """
    )

    base_btn = sheet.get_style("Button")
    assert base_btn["bg"] == "LIGHT_GRAY"
    assert base_btn["fg"] == "BLACK"
    assert base_btn["border-color"] == "DARK_GRAY"

    hover_btn = sheet.get_style("Button", state="hover")
    assert hover_btn["bg"] == "WHITE"

    pressed_btn = sheet.get_style("Button", state="pressed")
    assert pressed_btn["bg"] == "DARK_GRAY"
    assert pressed_btn["fg"] == "WHITE"

    focused_btn = sheet.get_style("Button", state="focused")
    assert focused_btn["border-color"] == "YELLOW"
    # Alias :focus matches :focused rules too
    focus_alias_btn = sheet.get_style("Button", state="focus")
    assert focus_alias_btn["border-color"] == "YELLOW"

    disabled_btn = sheet.get_style("Button", state="disabled")
    assert disabled_btn["bg"] == "DARK_GRAY"
    assert disabled_btn["fg"] == "LIGHT_GRAY"

    cls_focused = sheet.get_style("Button", cls_name="primary", state="focused")
    assert cls_focused["border-color"] == "LIGHT_CYAN"

    cls_pressed_alias = sheet.get_style("Button", cls_name="primary", state="pressed")
    assert cls_pressed_alias["bg"] == "BLUE"

    id_disabled = sheet.get_style("Button", elem_id="submit_btn", state="disabled")
    assert id_disabled["border-color"] == "RED"

    chk_checked = sheet.get_style("Checkbox", state="checked")
    assert chk_checked["acc"] == "LIGHT_GREEN"
    assert chk_checked["fg"] == "YELLOW"


def test_tcss_v4_apply_infers_pseudo_state_from_attrs():
    sheet = TCSSStyleSheet()
    sheet.parse_string(
        """
        Input:focused { border-color: yellow; }
        Button:disabled { color: dark-gray; }
        Checkbox:checked { accent-color: green; }
        """
    )
    in_attrs = sheet.apply("Input", {"focused": "1"})
    assert in_attrs["border-color"] == "YELLOW"

    btn_attrs = sheet.apply("Button", {"disabled": "true"})
    assert btn_attrs["fg"] == "DARK_GRAY"

    chk_attrs = sheet.apply("Checkbox", {"checked": "1"})
    assert chk_attrs["acc"] == "GREEN"


def test_tcss_v4_new_properties_radius_shadow_align_flex_shorthands():
    sheet = TCSSStyleSheet()
    sheet.parse_string(
        """
        .card {
            background: light-gray;
            border-radius: 4px;
            box-shadow: 2px 2px 0 black;
            text-align: center;
            align-self: stretch;
        }
        .flat {
            border-radius: 0px;
            box-shadow: none;
            text-align: right;
        }
        .toolbar {
            flex-row: 1;
            gap: 4px;
            grow: 2;
        }
        .sidebar {
            flex-col: 1;
            cols: 3;
        }
        """
    )

    card = sheet.get_style("Panel", cls_name="card")
    assert card["bg"] == "LIGHT_GRAY"
    assert card["border-radius"] == "4"
    assert card["radius"] == "4"
    assert card["shadow"] == "1"
    assert card["text-align"] == "center"
    assert card["align"] == "center"
    assert card["align-self"] == "stretch"

    flat = sheet.get_style("Panel", cls_name="flat")
    assert flat["radius"] == "0"
    assert flat["shadow"] == "0"
    assert flat["text-align"] == "right"

    toolbar = sheet.get_style("Box", cls_name="toolbar")
    assert toolbar["display"] == "flex"
    assert toolbar["flex-direction"] == "row"
    assert toolbar["gap"] == "4"
    assert toolbar["grow"] == "2"
    assert toolbar["flex-grow"] == "2"

    sidebar = sheet.get_style("Box", cls_name="sidebar")
    assert sidebar["display"] == "flex"
    assert sidebar["flex-direction"] == "column"
    assert sidebar["cols"] == "3"
    assert sidebar["columns"] == "3"


def test_layout_v4_resolves_min_max_clamp_dimensions():
    assert _parse_px_int("min(100px, 80px)") == 80
    assert _resolve_dimension("min(120px, 50%)", 40, 200) == 100
    assert _resolve_dimension("max(24px, 10%)", 40, 200) == 24
    assert _resolve_dimension("clamp(16px, 20%, 80px)", 40, 200) == 40
    assert eval_coord("calc(10px + min(20px, 30px))") == 30

    w, h = auto_measure_widget(
        "Button",
        {"text": "OK", "width": "min(120px, 50%)", "height": "clamp(16px, 10%, 30px)"},
        parent_w=200,
        parent_h=200,
    )
    assert w == 100
    assert h == 20


def test_declarative_ui_pass_variadic_add_single_line():
    src = "row.add(b1, b2, b3)"
    assert expand_variadic_add(src) == "row.add(b1).add(b2).add(b3)"

    lines = ["    panel.add(lbl1, lbl2, btn_ok)"]
    assert expand_variadic_add(lines) == ["    panel.add(lbl1).add(lbl2).add(btn_ok)"]


def test_declarative_ui_pass_variadic_add_preserves_single_and_empty_add():
    assert expand_variadic_add("row.add(b1)") == "row.add(b1)"
    assert expand_variadic_add("row.add()") == "row.add()"
    # Method names starting with .add_ should not be touched
    assert expand_variadic_add("obj.add_item(a, b)") == "obj.add_item(a, b)"


def test_declarative_ui_pass_variadic_add_multiline_and_nested():
    src = """win.add(
    FlexRow(4, 0, 1).add(
        Button("A, B", 1, 1),
        Button("C, D", 2, 1),
    ),
    Grid(4, 2, 0).add(c1, c2, c3, c4),
    Panel(6, 7)
)"""
    expanded = expand_variadic_add(src)
    expected = (
        'win.add(FlexRow(4, 0, 1).add(Button("A, B", 1, 1)).add(Button("C, D", 2, 1)))'
        ".add(Grid(4, 2, 0).add(c1).add(c2).add(c3).add(c4))"
        ".add(Panel(6, 7))"
    )
    assert expanded == expected


def test_declarative_ui_pass_split_balanced_args_ignores_commas_in_strings_and_calls():
    raw = 'Button("Hello, World", 1, 1), Panel(4, 8), [1, 2, 3], Label(\'X, Y\')'
    parts = split_balanced_args(raw)
    assert parts == [
        'Button("Hello, World", 1, 1)',
        "Panel(4, 8)",
        "[1, 2, 3]",
        "Label('X, Y')",
    ]


def test_declarative_ui_pass_ignores_comments_and_strings_containing_dot_add():
    src = '''# comment with row.add(a, b, c)
msg = "do not expand row.add(x, y, z) inside string"
row.add(
    Button("One", 1, 0), # first button, with comma in comment
    Button("Two", 2, 0)
)'''
    expanded_lines = expand_variadic_add(src.splitlines())
    assert expanded_lines[0] == "# comment with row.add(a, b, c)"
    assert expanded_lines[1] == 'msg = "do not expand row.add(x, y, z) inside string"'
    assert expanded_lines[2] == 'row.add(Button("One", 1, 0)).add(Button("Two", 2, 0))'


def test_declarative_ui_pass_compile_time_style_binding():
    sheet = TCSSStyleSheet()
    sheet.parse_string(
        """
        Window {
            padding: 8px;
            gap: 6px;
            background: light-gray;
        }
        .toolbar {
            gap: 4px;
            padding: 4px;
            flex-row: 1;
        }
        Button {
            padding: 4px;
            text-align: center;
            grow: 1;
        }
        .card {
            background: light-gray;
            border-radius: 3px;
            box-shadow: 1;
            margin: 2px;
        }
        Grid {
            cols: 4;
            gap: 3px;
        }
        ProgressBar {
            accent-color: light-green;
        }
        """
    )

    ui_pass = DeclarativeUIPass(sheet)

    win_style = ui_pass.get_compiled_widget_style("Window")
    assert win_style["padding"] == 8
    assert win_style["gap"] == 6
    assert win_style["bg"] == "LIGHT_GRAY"

    tb_style = ui_pass.get_compiled_widget_style("FlexRow", cls_name="toolbar")
    assert tb_style["gap"] == 4
    assert tb_style["padding"] == 4
    assert tb_style["flex-direction"] == "row"

    btn_style = ui_pass.get_compiled_widget_style("Button")
    assert btn_style["padding"] == 4
    assert btn_style["text-align"] == "center"
    assert btn_style["grow"] == 1

    card_style = get_compiled_widget_style(sheet, "Card")
    assert card_style["bg"] == "LIGHT_GRAY"
    assert card_style["radius"] == 3
    assert card_style["shadow"] == 1
    assert card_style["margin"] == 2

    grid_style = ui_pass.get_compiled_widget_style("Grid")
    assert grid_style["cols"] == 4
    assert grid_style["gap"] == 3

    pb_style = ui_pass.get_compiled_widget_style("ProgressBar")
    assert pb_style["acc"] == "LIGHT_GREEN"


def test_declarative_ui_pass_inspect_and_apply_tcss_calls():
    sheet = TCSSStyleSheet()
    sheet.parse_string(
        """
        Window { padding: 8px; gap: 6px; }
        .toolbar { gap: 4px; padding: 4px; }
        Button { padding: 4px; }
        """
    )
    ui_pass = DeclarativeUIPass(sheet)
    code = [
        'win = Window("Calc", 10, 10, 200, 150)',
        'win.add(FlexRow(tcss_prop("gap", "FlexRow", "toolbar"), 0, 0).add(Button("1", 1, 1), Button("2", 2, 1)))',
    ]
    transformed = ui_pass.apply_tcss_to_declarative_calls(code)
    assert transformed[1] == (
        'win.add(FlexRow(4, 0, 0).add(Button("1", 1, 1)).add(Button("2", 2, 1)))'
    )
    widget_names = [w["widget"] for w in ui_pass.discovered_widgets]
    assert "Window" in widget_names
    assert "FlexRow" in widget_names
    assert "Button" in widget_names


def test_tnsx_transpiler_integrates_declarative_ui_pass():
    with tempfile.TemporaryDirectory() as tmpdir:
        tcss_path = os.path.join(tmpdir, "app.tcss")
        with open(tcss_path, "w", encoding="utf-8") as f:
            f.write(
                """
                Window { padding: 8px; gap: 6px; }
                .card { background: light-gray; border-radius: 3px; box-shadow: 1; }
                Button:focused { border-color: yellow; }
                """
            )

        transpiler = TNSXTranspiler(base_dir=tmpdir)
        source_lines = [
            'use_tcss("app.tcss")',
            'win = Window("App", 20, 20, 240, 160)',
            "win.add(",
            '    FlexRow(4, 0, 1).add(Button("A, B", 1, 1), Button("C", 2, 1)),',
            '    Card(6, 7).add(Label("Status"), ProgressBar(75))',
            ")",
        ]
        out_lines = transpiler.transpile(source_lines)
        assert out_lines == [
            'win = Window("App", 20, 20, 240, 160)',
            'win.add(FlexRow(4, 0, 1).add(Button("A, B", 1, 1)).add(Button("C", 2, 1))).add(Card(6, 7).add(Label("Status")).add(ProgressBar(75)))',
        ]
        card_style = transpiler.get_compiled_widget_style("Card", cls_name="card")
        assert card_style["radius"] == 3
        assert card_style["shadow"] == 1
        btn_focus = transpiler.get_compiled_widget_style("Button", state="focused")
        assert btn_focus["border-color"] == "YELLOW"


def test_declarative_ui_pass_deeply_nested_grid_and_flex_tree():
    code = """
    root.add(
        FlexCol(6, 4, 1).add(
            FlexRow(4, 2, 0).add(Label("CPU"), ProgressBar(40), Label("40%")),
            Grid(3, 4, 2).add(
                Button("1", 1, 1), Button("2", 2, 1), Button("3", 3, 1),
                Button("4", 4, 1), Button("5", 5, 1), Button("6", 6, 1)
            )
        )
    )
    """
    out = apply_tcss_to_declarative_calls(code.strip())
    assert ".add(Label(\"CPU\")).add(ProgressBar(40)).add(Label(\"40%\"))" in out
    assert (
        '.add(Button("1", 1, 1)).add(Button("2", 2, 1)).add(Button("3", 3, 1))'
        '.add(Button("4", 4, 1)).add(Button("5", 5, 1)).add(Button("6", 6, 1))'
    ) in out


def test_tcss_v4_descendant_and_multi_state_cascade():
    sheet = TCSSStyleSheet()
    sheet.parse_string(
        """
        .toolbar Button:focused {
            border-color: light-cyan;
            background: blue;
        }
        Checkbox:focused {
            border-color: yellow;
        }
        Checkbox:checked {
            accent-color: light-green;
        }
        """
    )
    tb_btn = sheet.get_style("Button", state="focused", parent_tag=".toolbar")
    assert tb_btn["border-color"] == "LIGHT_CYAN"
    assert tb_btn["bg"] == "BLUE"

    chk_both = sheet.get_style("Checkbox", state="focused checked")
    assert chk_both["border-color"] == "YELLOW"
    assert chk_both["acc"] == "LIGHT_GREEN"


def test_declarative_ui_pass_trailing_comma_and_whitespace_normalization():
    src = """panel.add(
        Button("Save", 1, 1),
        Button("Cancel", 2, 1),
    )"""
    assert expand_variadic_add(src) == 'panel.add(Button("Save", 1, 1)).add(Button("Cancel", 2, 1))'

