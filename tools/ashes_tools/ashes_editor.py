#!/usr/bin/env python3
"""Ashes of Sector 7 Studio — GUI viewer & editor for .spr, .map, .dlg, .dat, .sav.

Supports:
  .spr: SPR1 (32x32 sprites + 112-color VGA palette) & ICO1 (12x10 item icons)
  .map: MAP1 (tile grid painter + NPC / Object / Trigger editors)
  .dlg: DLG1 (branching dialogue node & option editor, CP866)
  .dat: ITM1 (item database), FNT1 (bitmap font glyph editor), INT1 (16-color RLE slides)
  .sav: ASV3 / ASV2 (player stats, inventory, flags, qstat, auto-checksum)
"""

from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
DEFAULT_ASHES_DIR = REPO_ROOT / "lama_os" / "disk_root" / "ASHES"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from ashes_formats import (  # noqa: E402
    Dlg1File,
    DlgNode,
    DlgOption,
    Fnt1File,
    Ico1File,
    Int1File,
    ItemRec,
    Itm1File,
    Map1File,
    SavFile,
    Spr1File,
    detect_format,
    load_asset_palette_fallback,
    rgb8_to_vga6,
    vga6_to_hex,
    vga6_to_rgb8,
)

# Dark CRT / Wasteland Theme
BG = "#121614"
PANEL = "#1a201c"
PANEL_DK = "#0b0e0c"
BORDER = "#334038"
FG = "#d8e6dc"
PHOS = "#4ef066"
AMBER = "#f2a82e"
RED = "#e0524c"
SEL_BG = "#233d29"

TILE_INFO = [
    (0, "Песок", "#9e7e4c"),
    (1, "Бетон", "#636a60"),
    (2, "Стена", "#3e464d"),
    (3, "Дверь (закр.)", "#b55d2c"),
    (4, "Радиация", "#45cf34"),
    (5, "Асфальт", "#38383d"),
    (6, "Терминал", "#288f9e"),
    (7, "Ящик", "#8c6131"),
    (8, "Выход", "#d9c23f"),
    (9, "Дверь (откр.)", "#785842"),
]

PULSE_NAMES = ["STR (Сила)", "PER (Воспр)", "END (Вынос)", "CHA (Хариз)", "INT (Интел)", "AGI (Ловк)", "LCK (Удача)", "Резерв"]


class AshesEditorApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Пепел-7 Studio — Редактор .SPR / .MAP / .DLG / .DAT / .SAV")
        self.geometry("1220x760")
        self.minsize(1000, 640)
        self.configure(bg=BG)

        self.current_dir: Path = DEFAULT_ASHES_DIR if DEFAULT_ASHES_DIR.is_dir() else REPO_ROOT
        self.current_path: Optional[Path] = None
        self.current_fmt: str = ""
        self.current_obj = None

        self._configure_styles()
        self._build_chrome()
        self._refresh_file_list()

        # Auto-open CORE.SPR if present
        core = self.current_dir / "CORE.SPR"
        if core.is_file():
            self.open_file(core)

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background=PANEL, foreground=FG, fieldbackground=PANEL_DK, bordercolor=BORDER)
        style.configure("TFrame", background=PANEL)
        style.configure("Dark.TFrame", background=BG)
        style.configure("TLabel", background=PANEL, foreground=FG)
        style.configure("Title.TLabel", background=PANEL, foreground=AMBER, font=("Consolas", 10, "bold"))
        style.configure("Phos.TLabel", background=PANEL, foreground=PHOS, font=("Consolas", 9))
        style.configure("TButton", background="#242e28", foreground=FG, padding=5, borderwidth=1)
        style.map("TButton", background=[("active", SEL_BG)], foreground=[("active", AMBER)])
        style.configure("Accent.TButton", background="#1f4226", foreground=PHOS, padding=5)
        style.map("Accent.TButton", background=[("active", "#2a5c34")], foreground=[("active", AMBER)])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=FG, padding=(10, 4))
        style.map("TNotebook.Tab", background=[("selected", SEL_BG)], foreground=[("selected", AMBER)])
        style.configure("Treeview", background=PANEL_DK, foreground=FG, fieldbackground=PANEL_DK, rowheight=22)
        style.map("Treeview", background=[("selected", SEL_BG)], foreground=[("selected", AMBER)])
        style.configure("Treeview.Heading", background="#242e28", foreground=AMBER)

    def _build_chrome(self) -> None:
        # Top toolbar
        bar = tk.Frame(self, bg=PANEL, bd=1, relief=tk.RAISED)
        bar.pack(side=tk.TOP, fill=tk.X)

        ttk.Button(bar, text="Открыть файл...", command=self._cmd_open_file).pack(side=tk.LEFT, padx=4, pady=4)
        ttk.Button(bar, text="Папка ASHES...", command=self._cmd_open_dir).pack(side=tk.LEFT, padx=2, pady=4)
        ttk.Button(bar, text="Сохранить (Ctrl+S)", style="Accent.TButton", command=self._cmd_save).pack(side=tk.LEFT, padx=6, pady=4)
        ttk.Button(bar, text="Сохранить как...", command=self._cmd_save_as).pack(side=tk.LEFT, padx=2, pady=4)
        ttk.Button(bar, text="Новый .SAV", command=self._cmd_new_sav).pack(side=tk.LEFT, padx=8, pady=4)

        self.lbl_header = tk.Label(bar, text="ПЕПЕЛ-7 STUDIO", bg=PANEL, fg=AMBER, font=("Consolas", 11, "bold"))
        self.lbl_header.pack(side=tk.RIGHT, padx=12)

        self.bind("<Control-s>", lambda _e: self._cmd_save())
        self.bind("<Control-S>", lambda _e: self._cmd_save())

        # Main split: sidebar + workspace
        main = tk.PanedWindow(self, orient=tk.HORIZONTAL, bg=BG, sashwidth=4, bd=0)
        main.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        side = tk.Frame(main, bg=PANEL, width=210)
        main.add(side, minsize=180)
        tk.Label(side, text="ФАЙЛЫ (.SPR/.MAP/.DLG/.DAT/.SAV)", bg=PANEL, fg=AMBER, font=("Consolas", 8, "bold"), anchor="w").pack(fill=tk.X, padx=6, pady=(6, 2))
        self.lbl_dir = tk.Label(side, text=str(self.current_dir), bg=PANEL, fg="#7a9483", font=("Consolas", 7), anchor="w", wraplength=195, justify="left")
        self.lbl_dir.pack(fill=tk.X, padx=6, pady=(0, 4))

        self.file_list = tk.Listbox(side, bg=PANEL_DK, fg=PHOS, selectbackground=SEL_BG, selectforeground=AMBER, font=("Consolas", 10), bd=0, highlightthickness=1, highlightbackground=BORDER)
        self.file_list.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        self.file_list.bind("<<ListboxSelect>>", self._on_file_select)

        ttk.Button(side, text="Обновить список", command=self._refresh_file_list).pack(fill=tk.X, padx=6, pady=(0, 6))

        self.workspace = tk.Frame(main, bg=BG)
        main.add(self.workspace, minsize=720)

        # Status bar
        status = tk.Frame(self, bg=PANEL_DK, bd=1, relief=tk.SUNKEN)
        status.pack(side=tk.BOTTOM, fill=tk.X)
        self.status_var = tk.StringVar(value="Готово.")
        tk.Label(status, textvariable=self.status_var, bg=PANEL_DK, fg=PHOS, font=("Consolas", 9), anchor="w").pack(side=tk.LEFT, padx=8, pady=2)
        self.fmt_var = tk.StringVar(value="—")
        tk.Label(status, textvariable=self.fmt_var, bg=PANEL_DK, fg=AMBER, font=("Consolas", 9, "bold"), anchor="e").pack(side=tk.RIGHT, padx=8, pady=2)

    def _set_status(self, msg: str) -> None:
        self.status_var.set(msg)

    def _clear_workspace(self) -> None:
        for w in self.workspace.winfo_children():
            w.destroy()

    def _refresh_file_list(self) -> None:
        self.lbl_dir.config(text=str(self.current_dir))
        self.file_list.delete(0, tk.END)
        exts = {".spr", ".dlg", ".dat", ".map", ".sav"}
        if not self.current_dir.is_dir():
            return
        files = sorted(
            [p for p in self.current_dir.iterdir() if p.is_file() and p.suffix.lower() in exts],
            key=lambda p: (p.suffix.lower(), p.name.lower()),
        )
        for p in files:
            self.file_list.insert(tk.END, p.name)

    def _on_file_select(self, _event=None) -> None:
        sel = self.file_list.curselection()
        if not sel:
            return
        name = self.file_list.get(sel[0])
        self.open_file(self.current_dir / name)

    def _cmd_open_file(self) -> None:
        path = filedialog.askopenfilename(
            initialdir=str(self.current_dir),
            filetypes=[
                ("Ashes assets", "*.spr *.SPR *.dlg *.DLG *.dat *.DAT *.map *.MAP *.sav *.SAV"),
                ("All files", "*.*"),
            ],
        )
        if path:
            p = Path(path)
            self.current_dir = p.parent
            self._refresh_file_list()
            self.open_file(p)

    def _cmd_open_dir(self) -> None:
        d = filedialog.askdirectory(initialdir=str(self.current_dir))
        if d:
            self.current_dir = Path(d)
            self._refresh_file_list()

    def _cmd_new_sav(self) -> None:
        self.current_path = self.current_dir / "SAVE1.SAV"
        self.current_fmt = "ASV3"
        self.current_obj = SavFile()
        self.fmt_var.set("ASV3 (новый)")
        self._set_status(f"Создано новое сохранение: {self.current_path.name}")
        self._build_sav_editor(self.current_obj)

    def open_file(self, path: Path) -> None:
        try:
            raw = path.read_bytes()
        except Exception as exc:
            messagebox.showerror("Ошибка чтения", str(exc))
            return
        fmt = detect_format(raw)
        if fmt == "UNKNOWN":
            messagebox.showwarning("Неизвестный формат", f"{path.name}: заголовок {raw[:4]!r} не поддерживается.")
            return
        try:
            if fmt == "SPR1":
                obj = Spr1File.from_bytes(raw)
            elif fmt == "ICO1":
                obj = Ico1File.from_bytes(raw)
            elif fmt == "MAP1":
                obj = Map1File.from_bytes(raw)
            elif fmt == "DLG1":
                obj = Dlg1File.from_bytes(raw)
            elif fmt == "ITM1":
                obj = Itm1File.from_bytes(raw)
            elif fmt == "FNT1":
                obj = Fnt1File.from_bytes(raw)
            elif fmt == "INT1":
                obj = Int1File.from_bytes(raw)
            elif fmt in ("ASV2", "ASV3"):
                obj = SavFile.from_bytes(raw)
            else:
                raise ValueError(f"Unsupported format: {fmt}")
        except Exception as exc:
            messagebox.showerror("Ошибка разбора", f"{path.name} ({fmt}): {exc}")
            return

        self.current_path = path
        self.current_fmt = fmt
        self.current_obj = obj
        self.fmt_var.set(f"{fmt} | {len(raw)} B")
        self._set_status(f"Открыт: {path}")

        if fmt in ("SPR1", "ICO1"):
            self._build_spr_editor(obj, fmt)
        elif fmt == "MAP1":
            self._build_map_editor(obj)
        elif fmt == "DLG1":
            self._build_dlg_editor(obj)
        elif fmt == "ITM1":
            self._build_itm_editor(obj)
        elif fmt == "FNT1":
            self._build_fnt_editor(obj)
        elif fmt == "INT1":
            self._build_int_editor(obj)
        elif fmt in ("ASV2", "ASV3"):
            self._build_sav_editor(obj)

    def _serialize_current(self) -> bytes:
        if hasattr(self, "_before_save_hook") and callable(self._before_save_hook):
            self._before_save_hook()
        obj = self.current_obj
        if isinstance(obj, (Spr1File, Ico1File, Map1File, Dlg1File, Itm1File, Fnt1File, Int1File)):
            return obj.to_bytes()
        if isinstance(obj, SavFile):
            return obj.to_bytes(force_v3=True)
        raise ValueError("Нечего сохранять.")

    def _cmd_save(self) -> None:
        if self.current_obj is None:
            return
        if self.current_path is None:
            self._cmd_save_as()
            return
        try:
            data = self._serialize_current()
            self.current_path.write_bytes(data)
            self.fmt_var.set(f"{self.current_fmt} | {len(data)} B")
            self._set_status(f"Сохранено: {self.current_path} ({len(data)} B)")
            self._refresh_file_list()
        except Exception as exc:
            messagebox.showerror("Ошибка сохранения", str(exc))

    def _cmd_save_as(self) -> None:
        if self.current_obj is None:
            return
        init_name = self.current_path.name if self.current_path else "asset.bin"
        path = filedialog.asksaveasfilename(initialdir=str(self.current_dir), initialfile=init_name)
        if not path:
            return
        self.current_path = Path(path)
        self.current_dir = self.current_path.parent
        self._cmd_save()

    # ==========================================================================
    # 1. SPR1 / ICO1 Pixel Sprite Editor
    # ==========================================================================

    def _build_spr_editor(self, obj, fmt: str) -> None:
        self._clear_workspace()
        self._before_save_hook = None
        is_spr1 = fmt == "SPR1"
        palette = obj.palette if is_spr1 else load_asset_palette_fallback(self.current_dir)
        items = obj.sprites if is_spr1 else obj.icons
        w, h = obj.w, obj.h
        scale = 12 if is_spr1 else 26

        cur_idx = tk.IntVar(value=0)
        cur_col = tk.IntVar(value=5)
        grid_on = tk.BooleanVar(value=True)

        root = tk.Frame(self.workspace, bg=BG)
        root.pack(fill=tk.BOTH, expand=True)

        # Left: sprite index list
        left = tk.Frame(root, bg=PANEL, width=165)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 4))
        tk.Label(left, text=f"{'СПРАЙТЫ' if is_spr1 else 'ИКОНКИ'} ({len(items)})", bg=PANEL, fg=AMBER, font=("Consolas", 9, "bold")).pack(pady=4)
        lb = tk.Listbox(left, bg=PANEL_DK, fg=FG, selectbackground=SEL_BG, selectforeground=AMBER, font=("Consolas", 9), width=18)
        lb.pack(fill=tk.BOTH, expand=True, padx=4, pady=2)

        def ref_list():
            pos = cur_idx.get()
            lb.delete(0, tk.END)
            for i in range(len(items)):
                lb.insert(tk.END, f"#{i:02d}  ({w}x{h})")
            if items:
                pos = max(0, min(pos, len(items) - 1))
                cur_idx.set(pos)
                lb.selection_set(pos)

        btns = tk.Frame(left, bg=PANEL)
        btns.pack(fill=tk.X, padx=4, pady=4)
        ttk.Button(btns, text="+ Копия", command=lambda: (items.append(bytearray(items[cur_idx.get()])) if items else items.append(bytearray(w * h)), ref_list(), draw_canvas())).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=1)
        ttk.Button(btns, text="Очистить", command=lambda: (items[cur_idx.get()].__setitem__(slice(None), b"\x00" * (w * h)), draw_canvas())).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=1)

        # Center: pixel canvas
        mid = tk.Frame(root, bg=PANEL)
        mid.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=2)
        top_m = tk.Frame(mid, bg=PANEL)
        top_m.pack(fill=tk.X, padx=6, pady=4)
        lbl_info = tk.Label(top_m, text="ЛКМ: рисовать | ПКМ: стереть (0) | Shift+клик: пипетка", bg=PANEL, fg=PHOS, font=("Consolas", 9))
        lbl_info.pack(side=tk.LEFT)
        tk.Checkbutton(top_m, text="Сетка", variable=grid_on, bg=PANEL, fg=FG, selectcolor=PANEL_DK, command=lambda: draw_canvas()).pack(side=tk.RIGHT)

        canvas = tk.Canvas(mid, width=w * scale, height=h * scale, bg="#000000", highlightthickness=1, highlightbackground=BORDER)
        canvas.pack(padx=8, pady=8)

        # Right: 112-color VGA palette
        right = tk.Frame(root, bg=PANEL, width=250)
        right.pack(side=tk.RIGHT, fill=tk.Y, padx=(4, 0))
        lbl_col = tk.Label(right, text="Цвет: #5", bg=PANEL, fg=AMBER, font=("Consolas", 9, "bold"))
        lbl_col.pack(pady=4)
        swatch = tk.Canvas(right, width=210, height=22, bg=vga6_to_hex(palette[5]) if len(palette) > 5 else "#000000", highlightthickness=1, highlightbackground=BORDER)
        swatch.pack(padx=6, pady=2)

        pal_canvas = tk.Canvas(right, width=8 * 26, height=14 * 20, bg=PANEL_DK, highlightthickness=1, highlightbackground=BORDER)
        pal_canvas.pack(padx=6, pady=4)

        def update_col_preview():
            ci = cur_col.get()
            c6 = palette[ci] if ci < len(palette) else (0, 0, 0)
            swatch.configure(bg=vga6_to_hex(c6))
            lbl_col.config(text=f"Цвет: {ci}  VGA6{c6}")

        def draw_palette():
            pal_canvas.delete("all")
            for i, c6 in enumerate(palette):
                gx = i % 8
                gy = i // 8
                x0, y0 = gx * 26, gy * 20
                pal_canvas.create_rectangle(x0 + 1, y0 + 1, x0 + 25, y0 + 19, fill=vga6_to_hex(c6), outline=AMBER if i == cur_col.get() else "#222")
                if i == 0:
                    pal_canvas.create_text(x0 + 13, y0 + 10, text="T", fill=RED, font=("Consolas", 8, "bold"))

        def on_pal_click(e):
            idx = (e.y // 20) * 8 + (e.x // 26)
            if 0 <= idx < len(palette):
                cur_col.set(idx)
                update_col_preview()
                draw_palette()

        def on_pal_dbl(e):
            if not is_spr1:
                return
            idx = (e.y // 20) * 8 + (e.x // 26)
            if 0 <= idx < len(palette):
                r, g, b = vga6_to_rgb8(palette[idx])
                picked = colorchooser.askcolor(color=f"#{r:02x}{g:02x}{b:02x}", title=f"Цвет палитры #{idx}")
                if picked and picked[0]:
                    nr, ng, nb = int(picked[0][0]), int(picked[0][1]), int(picked[0][2])
                    palette[idx] = rgb8_to_vga6(nr, ng, nb)
                    cur_col.set(idx)
                    update_col_preview()
                    draw_palette()
                    draw_canvas()

        pal_canvas.bind("<Button-1>", on_pal_click)
        pal_canvas.bind("<Double-Button-1>", on_pal_dbl)
        if is_spr1:
            tk.Label(right, text="Двойной клик: изменить RGB", bg=PANEL, fg="#7a9483", font=("Consolas", 8)).pack()
        else:
            tk.Label(right, text="Палитра из CORE.SPR", bg=PANEL, fg="#7a9483", font=("Consolas", 8)).pack()

        def draw_canvas():
            canvas.delete("all")
            if not items:
                return
            spr = items[cur_idx.get()]
            g_outline = "#232a26" if grid_on.get() else ""
            for py in range(h):
                for px in range(w):
                    c = spr[py * w + px]
                    fill = vga6_to_hex(palette[c]) if c < len(palette) and c != 0 else ("#0d110f" if ((px + py) & 1) == 0 else "#151c18")
                    canvas.create_rectangle(px * scale, py * scale, (px + 1) * scale, (py + 1) * scale, fill=fill, outline=g_outline)

        def paint_at(e, col_val: int):
            if not items:
                return
            px, py = e.x // scale, e.y // scale
            if 0 <= px < w and 0 <= py < h:
                spr = items[cur_idx.get()]
                if e.state & 0x0001:  # Shift eyedropper
                    cur_col.set(spr[py * w + px])
                    update_col_preview()
                    draw_palette()
                    return
                spr[py * w + px] = col_val
                fill = vga6_to_hex(palette[col_val]) if col_val < len(palette) and col_val != 0 else ("#0d110f" if ((px + py) & 1) == 0 else "#151c18")
                g_outline = "#232a26" if grid_on.get() else ""
                canvas.create_rectangle(px * scale, py * scale, (px + 1) * scale, (py + 1) * scale, fill=fill, outline=g_outline)

        canvas.bind("<Button-1>", lambda e: paint_at(e, cur_col.get()))
        canvas.bind("<B1-Motion>", lambda e: paint_at(e, cur_col.get()))
        canvas.bind("<Button-3>", lambda e: paint_at(e, 0))
        canvas.bind("<B3-Motion>", lambda e: paint_at(e, 0))
        lb.bind("<<ListboxSelect>>", lambda _e: (cur_idx.set(lb.curselection()[0]) if lb.curselection() else None, draw_canvas()))

        ref_list()
        update_col_preview()
        draw_palette()
        draw_canvas()

    # ==========================================================================
    # 2. MAP1 Editor
    # ==========================================================================

    def _build_map_editor(self, obj: Map1File) -> None:
        self._clear_workspace()
        self._before_save_hook = None
        tile_colors = {tid: col for tid, _nm, col in TILE_INFO}
        brush = tk.IntVar(value=2)
        cell = 26

        root = tk.Frame(self.workspace, bg=BG)
        root.pack(fill=tk.BOTH, expand=True)

        # Left palette of tiles
        pal = tk.Frame(root, bg=PANEL, width=165)
        pal.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 4))
        tk.Label(pal, text=f"КАРТА {obj.w}x{obj.h}", bg=PANEL, fg=AMBER, font=("Consolas", 10, "bold")).pack(pady=4)
        for tid, name, col in TILE_INFO:
            f = tk.Frame(pal, bg=PANEL)
            f.pack(fill=tk.X, padx=6, pady=1)
            tk.Label(f, bg=col, width=2).pack(side=tk.LEFT, padx=(0, 4))
            tk.Radiobutton(f, text=f"{tid}: {name}", variable=brush, value=tid, bg=PANEL, fg=FG, selectcolor=PANEL_DK, anchor="w").pack(side=tk.LEFT, fill=tk.X)

        amb_row = tk.Frame(pal, bg=PANEL)
        amb_row.pack(fill=tk.X, padx=6, pady=8)
        tk.Label(amb_row, text="Ambient:", bg=PANEL, fg=FG).pack(side=tk.LEFT)
        amb_var = tk.IntVar(value=obj.ambient)
        sp_amb = tk.Spinbox(amb_row, from_=0, to=255, width=5, textvariable=amb_var, bg=PANEL_DK, fg=AMBER, command=lambda: setattr(obj, "ambient", amb_var.get()))
        sp_amb.pack(side=tk.RIGHT)

        # Center map canvas
        mid = tk.Frame(root, bg=PANEL)
        mid.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=2)
        lbl_pos = tk.Label(mid, text="Клик/перетаскивание: рисовать тайл | Маркеры: N=NPC, O=Объект, T=Триггер", bg=PANEL, fg=PHOS, font=("Consolas", 9))
        lbl_pos.pack(pady=4)
        canvas = tk.Canvas(mid, width=obj.w * cell, height=obj.h * cell, bg="#000000", highlightthickness=1, highlightbackground=BORDER)
        canvas.pack(padx=6, pady=6)

        def draw_map():
            canvas.delete("all")
            for y in range(obj.h):
                for x in range(obj.w):
                    t = obj.tiles[y * obj.w + x]
                    col = tile_colors.get(t, "#ff00ff")
                    canvas.create_rectangle(x * cell, y * cell, (x + 1) * cell, (y + 1) * cell, fill=col, outline="#181e1b")
            for n in obj.npcs:
                nx, ny, hostile = n[1], n[2], n[8] & 1
                cx, cy = nx * cell + cell // 2, ny * cell + cell // 2
                canvas.create_oval(cx - 8, cy - 8, cx + 8, cy + 8, fill=RED if hostile else PHOS, outline="#000000")
                canvas.create_text(cx, cy, text="R" if hostile else "N", fill="#000000", font=("Consolas", 8, "bold"))
            for o in obj.objects:
                ox, oy = o[0], o[1]
                cx, cy = ox * cell + cell // 2, oy * cell + cell // 2
                canvas.create_rectangle(cx - 6, cy - 6, cx + 6, cy + 6, outline=AMBER, width=2)
            for tr in obj.triggers:
                tx, ty = tr[0], tr[1]
                canvas.create_text(tx * cell + cell // 2, ty * cell + cell // 2, text="T", fill="#000000", font=("Consolas", 9, "bold"))

        def paint_tile(e):
            x, y = e.x // cell, e.y // cell
            if 0 <= x < obj.w and 0 <= y < obj.h:
                obj.tiles[y * obj.w + x] = brush.get()
                lbl_pos.config(text=f"Клетка ({x}, {y}) = тайл {brush.get()}")
                draw_map()

        canvas.bind("<Button-1>", paint_tile)
        canvas.bind("<B1-Motion>", paint_tile)
        canvas.bind("<Motion>", lambda e: lbl_pos.config(text=f"Курсор: ({e.x // cell}, {e.y // cell})") if 0 <= e.x // cell < obj.w and 0 <= e.y // cell < obj.h else None)

        # Right: tabbed NPCs / Objects / Triggers
        right = tk.Frame(root, bg=PANEL, width=270)
        right.pack(side=tk.RIGHT, fill=tk.Y, padx=(4, 0))
        nb = ttk.Notebook(right)
        nb.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        def make_list_tab(title: str, rows: List[List[int]], cols: List[str], default_row: List[int]):
            tab = tk.Frame(nb, bg=PANEL)
            nb.add(tab, text=title)
            lb = tk.Listbox(tab, bg=PANEL_DK, fg=FG, selectbackground=SEL_BG, selectforeground=AMBER, font=("Consolas", 8), height=8)
            lb.pack(fill=tk.X, padx=4, pady=4)
            form = tk.Frame(tab, bg=PANEL)
            form.pack(fill=tk.X, padx=4)
            vars_: List[tk.IntVar] = []
            for r_i, cname in enumerate(cols):
                tk.Label(form, text=cname, bg=PANEL, fg=FG, font=("Consolas", 8), anchor="w").grid(row=r_i, column=0, sticky="w", pady=1)
                v = tk.IntVar(value=0)
                tk.Entry(form, textvariable=v, bg=PANEL_DK, fg=AMBER, width=10, font=("Consolas", 9)).grid(row=r_i, column=1, sticky="ew", pady=1, padx=4)
                vars_.append(v)

            def reload():
                lb.delete(0, tk.END)
                for i, r in enumerate(rows):
                    lb.insert(tk.END, f"#{i}: {r}")

            def on_sel(_e=None):
                s = lb.curselection()
                if not s:
                    return
                r = rows[s[0]]
                for i, v in enumerate(vars_):
                    v.set(r[i])

            def apply_row():
                s = lb.curselection()
                if not s:
                    return
                rows[s[0]] = [v.get() for v in vars_]
                reload()
                lb.selection_set(s[0])
                draw_map()

            def add_row():
                rows.append(list(default_row))
                reload()
                lb.selection_set(len(rows) - 1)
                on_sel()
                draw_map()

            def del_row():
                s = lb.curselection()
                if not s:
                    return
                rows.pop(s[0])
                reload()
                draw_map()

            lb.bind("<<ListboxSelect>>", on_sel)
            bf = tk.Frame(tab, bg=PANEL)
            bf.pack(fill=tk.X, padx=4, pady=6)
            ttk.Button(bf, text="Применить", command=apply_row).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=1)
            ttk.Button(bf, text="+", width=3, command=add_row).pack(side=tk.LEFT, padx=1)
            ttk.Button(bf, text="-", width=3, command=del_row).pack(side=tk.LEFT, padx=1)
            reload()

        make_list_tab("NPC", obj.npcs, ["id", "x", "y", "faction", "ai", "hp", "weapon", "dlg_id", "flags"], [1, 4, 4, 1, 0, 20, 1, 0, 0])
        make_list_tab("Объекты", obj.objects, ["x", "y", "kind", "lock", "loot", "state"], [5, 5, 2, 0, 5, 0])
        make_list_tab("Триггеры", obj.triggers, ["x", "y", "kind", "dst_loc", "dst_x", "dst_y", "gvar"], [1, 8, 1, 0, 4, 8, 0])
        draw_map()

    # ==========================================================================
    # 3. DLG1 Dialogue Editor
    # ==========================================================================

    def _build_dlg_editor(self, obj: Dlg1File) -> None:
        self._clear_workspace()
        self._before_save_hook = None
        cur_node = tk.IntVar(value=0)

        root = tk.Frame(self.workspace, bg=BG)
        root.pack(fill=tk.BOTH, expand=True)

        left = tk.Frame(root, bg=PANEL, width=210)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 4))
        tk.Label(left, text="УЗЛЫ ДИАЛОГА (DLG1)", bg=PANEL, fg=AMBER, font=("Consolas", 9, "bold")).pack(pady=4)
        node_lb = tk.Listbox(left, bg=PANEL_DK, fg=PHOS, selectbackground=SEL_BG, selectforeground=AMBER, font=("Consolas", 9))
        node_lb.pack(fill=tk.BOTH, expand=True, padx=4, pady=2)

        right = tk.Frame(root, bg=PANEL)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        top_f = tk.Frame(right, bg=PANEL)
        top_f.pack(fill=tk.X, padx=8, pady=6)
        tk.Label(top_f, text="Node ID:", bg=PANEL, fg=FG).grid(row=0, column=0, sticky="w")
        nid_var = tk.IntVar(value=0)
        tk.Entry(top_f, textvariable=nid_var, bg=PANEL_DK, fg=AMBER, width=8).grid(row=0, column=1, sticky="w", padx=4)
        tk.Label(top_f, text="Говорящий:", bg=PANEL, fg=FG).grid(row=0, column=2, sticky="w", padx=(12, 0))
        spk_var = tk.StringVar(value="")
        tk.Entry(top_f, textvariable=spk_var, bg=PANEL_DK, fg=PHOS, width=28).grid(row=0, column=3, sticky="ew", padx=4)
        tk.Label(top_f, text="Текст:", bg=PANEL, fg=FG).grid(row=1, column=0, sticky="nw", pady=4)
        txt_box = tk.Text(top_f, height=3, bg=PANEL_DK, fg=PHOS, font=("Consolas", 10), insertbackground=AMBER)
        txt_box.grid(row=1, column=1, columnspan=3, sticky="ew", pady=4, padx=4)
        top_f.columnconfigure(3, weight=1)

        tk.Label(right, text="Варианты ответа (двойной клик для редактирования):", bg=PANEL, fg=AMBER, font=("Consolas", 9, "bold")).pack(anchor="w", padx=8)
        cols = ("text", "cond", "act", "next")
        tree = ttk.Treeview(right, columns=cols, show="headings", height=10)
        tree.heading("text", text="Текст ответа")
        tree.heading("cond", text="Усл (t,a,v)")
        tree.heading("act", text="Действ (t,a,v)")
        tree.heading("next", text="Next ID")
        tree.column("text", width=360)
        tree.column("cond", width=110)
        tree.column("act", width=110)
        tree.column("next", width=80)
        tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        def save_node_fields():
            if not obj.nodes:
                return
            n = obj.nodes[cur_node.get()]
            n.node_id = nid_var.get()
            n.speaker = spk_var.get()
            n.text = txt_box.get("1.0", tk.END).strip()

        def reload_nodes():
            pos = cur_node.get()
            node_lb.delete(0, tk.END)
            for n in obj.nodes:
                node_lb.insert(tk.END, f"[{n.node_id}] {n.speaker}")
            if obj.nodes:
                pos = max(0, min(pos, len(obj.nodes) - 1))
                cur_node.set(pos)
                node_lb.selection_set(pos)
                load_node(pos)

        def load_node(idx: int):
            if not obj.nodes:
                return
            n = obj.nodes[idx]
            nid_var.set(n.node_id)
            spk_var.set(n.speaker)
            txt_box.delete("1.0", tk.END)
            txt_box.insert("1.0", n.text)
            for item in tree.get_children():
                tree.delete(item)
            for oi, o in enumerate(n.options):
                nxt_s = "END" if o.nxt == 0xFFFF else str(o.nxt)
                tree.insert("", tk.END, iid=str(oi), values=(o.text, f"{o.ct},{o.ca},{o.cv}", f"{o.at},{o.aa},{o.av}", nxt_s))

        def on_node_sel(_e=None):
            s = node_lb.curselection()
            if not s:
                return
            save_node_fields()
            cur_node.set(s[0])
            load_node(s[0])

        def edit_opt_dialog(opt_idx: int):
            if not obj.nodes:
                return
            n = obj.nodes[cur_node.get()]
            opt = n.options[opt_idx]
            win = tk.Toplevel(self)
            win.title("Редактировать вариант ответа")
            win.configure(bg=PANEL)
            tv = tk.StringVar(value=opt.text)
            ctv, cav, cvv = tk.IntVar(value=opt.ct), tk.IntVar(value=opt.ca), tk.IntVar(value=opt.cv)
            atv, aav, avv = tk.IntVar(value=opt.at), tk.IntVar(value=opt.aa), tk.IntVar(value=opt.av)
            nv = tk.IntVar(value=opt.nxt)

            fields = [
                ("Текст ответа", tv, 44),
                ("cond_type (0/3=speech)", ctv, 10),
                ("cond_arg", cav, 10),
                ("cond_val", cvv, 10),
                ("act_type (1/2/5/6/7)", atv, 10),
                ("act_arg", aav, 10),
                ("act_val", avv, 10),
                ("next node (65535=конец)", nv, 10),
            ]
            for r_i, (lbl, var, w) in enumerate(fields):
                tk.Label(win, text=lbl, bg=PANEL, fg=FG).grid(row=r_i, column=0, sticky="w", padx=8, pady=3)
                tk.Entry(win, textvariable=var, width=w, bg=PANEL_DK, fg=AMBER).grid(row=r_i, column=1, sticky="w", padx=8, pady=3)

            def commit():
                opt.text = tv.get()
                opt.ct, opt.ca, opt.cv = ctv.get(), cav.get(), cvv.get()
                opt.at, opt.aa, opt.av = atv.get(), aav.get(), avv.get()
                opt.nxt = nv.get()
                win.destroy()
                load_node(cur_node.get())

            ttk.Button(win, text="OK", style="Accent.TButton", command=commit).grid(row=len(fields), column=0, columnspan=2, pady=8)

        node_lb.bind("<<ListboxSelect>>", on_node_sel)
        tree.bind("<Double-1>", lambda _e: edit_opt_dialog(int(tree.selection()[0])) if tree.selection() else None)

        nbtns = tk.Frame(left, bg=PANEL)
        nbtns.pack(fill=tk.X, padx=4, pady=4)
        ttk.Button(nbtns, text="+ Узел", command=lambda: (save_node_fields(), obj.nodes.append(DlgNode(node_id=(max([x.node_id for x in obj.nodes]) + 1 if obj.nodes else 0), speaker="NPC", text="...", options=[DlgOption(text="Пока.")])), cur_node.set(len(obj.nodes) - 1), reload_nodes())).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=1)
        ttk.Button(nbtns, text="- Узел", command=lambda: (obj.nodes.pop(cur_node.get()) if obj.nodes else None, reload_nodes())).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=1)

        obtns = tk.Frame(right, bg=PANEL)
        obtns.pack(fill=tk.X, padx=8, pady=6)
        ttk.Button(obtns, text="Применить узел", style="Accent.TButton", command=lambda: (save_node_fields(), reload_nodes())).pack(side=tk.LEFT, padx=2)
        ttk.Button(obtns, text="+ Ответ", command=lambda: (obj.nodes[cur_node.get()].options.append(DlgOption(text="Новый ответ")), load_node(cur_node.get())) if obj.nodes else None).pack(side=tk.LEFT, padx=2)
        ttk.Button(obtns, text="- Ответ", command=lambda: (obj.nodes[cur_node.get()].options.pop(int(tree.selection()[0])), load_node(cur_node.get())) if (obj.nodes and tree.selection()) else None).pack(side=tk.LEFT, padx=2)

        self._before_save_hook = save_node_fields
        reload_nodes()

    # ==========================================================================
    # 4. ITM1 Item Database Editor
    # ==========================================================================

    def _build_itm_editor(self, obj: Itm1File) -> None:
        self._clear_workspace()
        self._before_save_hook = None
        root = tk.Frame(self.workspace, bg=PANEL)
        root.pack(fill=tk.BOTH, expand=True)

        tk.Label(root, text="БАЗА ПРЕДМЕТОВ (ITM1) — двойной клик по строке для редактирования", bg=PANEL, fg=AMBER, font=("Consolas", 10, "bold")).pack(anchor="w", padx=8, pady=6)
        cols = ("iid", "name", "kind", "spr", "weight", "value", "p1", "p2", "p3", "ap", "flags")
        tree = ttk.Treeview(root, columns=cols, show="headings")
        for c, w in [("iid", 40), ("name", 180), ("kind", 50), ("spr", 45), ("weight", 55), ("value", 65), ("p1", 45), ("p2", 45), ("p3", 45), ("ap", 45), ("flags", 55)]:
            tree.heading(c, text=c.upper())
            tree.column(c, width=w, anchor="center" if c != "name" else "w")
        tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        def reload():
            for x in tree.get_children():
                tree.delete(x)
            for i, it in enumerate(obj.items):
                tree.insert("", tk.END, iid=str(i), values=(it.iid, it.name, it.kind, it.spr, it.weight, it.value, it.p1, it.p2, it.p3, it.ap, it.flags))

        def edit_item(idx: int):
            it = obj.items[idx]
            win = tk.Toplevel(self)
            win.title(f"Предмет #{it.iid}: {it.name}")
            win.configure(bg=PANEL)
            vars_map = [
                ("ID", tk.IntVar(value=it.iid), "iid"),
                ("Название (CP866)", tk.StringVar(value=it.name), "name"),
                ("Тип (1=оруж,2=брон,3=мед,4=патр,5=квест)", tk.IntVar(value=it.kind), "kind"),
                ("Спрайт", tk.IntVar(value=it.spr), "spr"),
                ("Вес", tk.IntVar(value=it.weight), "weight"),
                ("Цена", tk.IntVar(value=it.value), "value"),
                ("p1 (min dmg / ac / heal)", tk.IntVar(value=it.p1), "p1"),
                ("p2 (max dmg / rad)", tk.IntVar(value=it.p2), "p2"),
                ("p3 (range / qty)", tk.IntVar(value=it.p3), "p3"),
                ("AP cost", tk.IntVar(value=it.ap), "ap"),
                ("Flags (1=melee, 2=quest)", tk.IntVar(value=it.flags), "flags"),
            ]
            for r_i, (lbl, var, _attr) in enumerate(vars_map):
                tk.Label(win, text=lbl, bg=PANEL, fg=FG).grid(row=r_i, column=0, sticky="w", padx=8, pady=2)
                tk.Entry(win, textvariable=var, width=28, bg=PANEL_DK, fg=AMBER).grid(row=r_i, column=1, padx=8, pady=2)

            def commit():
                for _lbl, var, attr in vars_map:
                    setattr(it, attr, var.get())
                win.destroy()
                reload()

            ttk.Button(win, text="OK", style="Accent.TButton", command=commit).grid(row=len(vars_map), column=0, columnspan=2, pady=8)

        tree.bind("<Double-1>", lambda _e: edit_item(int(tree.selection()[0])) if tree.selection() else None)
        bf = tk.Frame(root, bg=PANEL)
        bf.pack(fill=tk.X, padx=8, pady=6)
        ttk.Button(bf, text="+ Добавить предмет", command=lambda: (obj.items.append(ItemRec(iid=len(obj.items) + 1, kind=6, spr=10, weight=1, value=10, p1=0, p2=0, p3=0, ap=0, flags=0, name="Новый предмет")), reload())).pack(side=tk.LEFT, padx=2)
        ttk.Button(bf, text="Удалить", command=lambda: (obj.items.pop(int(tree.selection()[0])), reload()) if tree.selection() else None).pack(side=tk.LEFT, padx=2)
        reload()

    # ==========================================================================
    # 5. FNT1 Bitmap Font Editor
    # ==========================================================================

    def _build_fnt_editor(self, obj: Fnt1File) -> None:
        self._clear_workspace()
        self._before_save_hook = None
        cur_g = tk.IntVar(value=ord("A") - 32)
        scale = 34
        root = tk.Frame(self.workspace, bg=BG)
        root.pack(fill=tk.BOTH, expand=True)

        left = tk.Frame(root, bg=PANEL, width=180)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 4))
        tk.Label(left, text=f"ШРИФТ {obj.gw}x{obj.gh} ({len(obj.glyphs)})", bg=PANEL, fg=AMBER, font=("Consolas", 9, "bold")).pack(pady=4)
        lb = tk.Listbox(left, bg=PANEL_DK, fg=PHOS, selectbackground=SEL_BG, selectforeground=AMBER, font=("Consolas", 9))
        lb.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        for i in range(len(obj.glyphs)):
            lb.insert(tk.END, f"{i:03d}: {Fnt1File.glyph_label(i)}")

        mid = tk.Frame(root, bg=PANEL)
        mid.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(mid, width=obj.gw * scale, height=obj.gh * scale, bg=PANEL_DK, highlightthickness=1, highlightbackground=BORDER)
        canvas.pack(pady=16)

        tk.Label(mid, text="Живое превью:", bg=PANEL, fg=AMBER, font=("Consolas", 9, "bold")).pack()
        prev_var = tk.StringVar(value="ПЕПЕЛ-7 // СЕКТОР-7")
        tk.Entry(mid, textvariable=prev_var, bg=PANEL_DK, fg=PHOS, width=40, font=("Consolas", 10)).pack(pady=4)
        prev_canvas = tk.Canvas(mid, width=540, height=56, bg="#000000", highlightthickness=1, highlightbackground=BORDER)
        prev_canvas.pack(pady=6)

        def draw_preview(*_a):
            prev_canvas.delete("all")
            text = prev_var.get().upper()
            cx = 10
            ps = 4
            for ch in text:
                gi = 0
                raw_b = ch.encode("cp866", errors="replace")[0]
                if 32 <= raw_b < 128:
                    gi = raw_b - 32
                elif 0x80 <= raw_b < 0xA0:
                    gi = 96 + (raw_b - 0x80)
                elif 0xA0 <= raw_b < 0xB0:
                    gi = 128 + (raw_b - 0xA0)
                elif 0xE0 <= raw_b < 0xF0:
                    gi = 144 + (raw_b - 0xE0)
                elif raw_b in (0xF0, 0xF1):
                    gi = 160
                if gi < len(obj.glyphs):
                    g = obj.glyphs[gi]
                    for ry in range(obj.gh):
                        for rx in range(obj.gw):
                            if (g[ry] >> (obj.gw - 1 - rx)) & 1:
                                prev_canvas.create_rectangle(cx + rx * ps, 12 + ry * ps, cx + (rx + 1) * ps, 12 + (ry + 1) * ps, fill=PHOS, outline="")
                cx += (obj.gw + 1) * ps

        def draw_glyph():
            canvas.delete("all")
            g = obj.glyphs[cur_g.get()]
            for ry in range(obj.gh):
                for rx in range(obj.gw):
                    on = (g[ry] >> (obj.gw - 1 - rx)) & 1
                    canvas.create_rectangle(rx * scale, ry * scale, (rx + 1) * scale, (ry + 1) * scale, fill=PHOS if on else "#0e1310", outline=BORDER)
            draw_preview()

        def toggle_px(e):
            rx, ry = e.x // scale, e.y // scale
            if 0 <= rx < obj.gw and 0 <= ry < obj.gh:
                g = obj.glyphs[cur_g.get()]
                mask = 1 << (obj.gw - 1 - rx)
                g[ry] ^= mask
                draw_glyph()

        canvas.bind("<Button-1>", toggle_px)
        prev_var.trace_add("write", draw_preview)
        lb.bind("<<ListboxSelect>>", lambda _e: (cur_g.set(lb.curselection()[0]) if lb.curselection() else None, draw_glyph()))
        lb.selection_set(cur_g.get())
        draw_glyph()

    # ==========================================================================
    # 6. INT1 Intro Slideshow Viewer & Editor
    # ==========================================================================

    def _build_int_editor(self, obj: Int1File) -> None:
        self._clear_workspace()
        self._before_save_hook = None
        cur_s = tk.IntVar(value=0)
        cur_c = tk.IntVar(value=7)
        scale = 4

        root = tk.Frame(self.workspace, bg=PANEL)
        root.pack(fill=tk.BOTH, expand=True)

        top = tk.Frame(root, bg=PANEL)
        top.pack(fill=tk.X, padx=8, pady=6)
        lbl_s = tk.Label(top, text="", bg=PANEL, fg=AMBER, font=("Consolas", 10, "bold"))
        lbl_s.pack(side=tk.LEFT, padx=6)
        ttk.Button(top, text="< Пред.", command=lambda: (cur_s.set((cur_s.get() - 1) % len(obj.slides)), draw_slide())).pack(side=tk.LEFT, padx=2)
        ttk.Button(top, text="След. >", command=lambda: (cur_s.set((cur_s.get() + 1) % len(obj.slides)), draw_slide())).pack(side=tk.LEFT, padx=2)

        canvas = tk.Canvas(root, width=obj.w * scale, height=obj.h * scale, bg="#000000", highlightthickness=1, highlightbackground=BORDER)
        canvas.pack(pady=8)

        pal_f = tk.Frame(root, bg=PANEL)
        pal_f.pack(pady=4)

        def draw_pal():
            for w in pal_f.winfo_children():
                w.destroy()
            for i, c6 in enumerate(obj.palette):
                b = tk.Button(pal_f, text=str(i), bg=vga6_to_hex(c6), fg="#000000" if i in (5, 7, 8, 11, 12) else "#ffffff", width=3, relief=tk.SUNKEN if i == cur_c.get() else tk.RAISED, command=lambda idx=i: (cur_c.set(idx), draw_pal()))
                b.pack(side=tk.LEFT, padx=1)

        img_holder = {"photo": None}

        def draw_slide():
            idx = cur_s.get()
            lbl_s.config(text=f"Слайд {idx + 1} / {len(obj.slides)} ({obj.w}x{obj.h}, 16 цветов)")
            px = obj.slides[idx]
            photo = tk.PhotoImage(width=obj.w, height=obj.h)
            hex_pal = [vga6_to_hex(c) for c in obj.palette]
            rows = []
            for y in range(obj.h):
                base = y * obj.w
                rows.append("{" + " ".join(hex_pal[px[base + x] & 0x0F] for x in range(obj.w)) + "}")
            photo.put(" ".join(rows))
            photo = photo.zoom(scale, scale)
            img_holder["photo"] = photo
            canvas.delete("all")
            canvas.create_image(0, 0, anchor=tk.NW, image=photo)

        def paint_px(e):
            x, y = e.x // scale, e.y // scale
            if 0 <= x < obj.w and 0 <= y < obj.h:
                obj.slides[cur_s.get()][y * obj.w + x] = cur_c.get()
                canvas.create_rectangle(x * scale, y * scale, (x + 1) * scale, (y + 1) * scale, fill=vga6_to_hex(obj.palette[cur_c.get()]), outline="")

        canvas.bind("<Button-1>", paint_px)
        canvas.bind("<B1-Motion>", paint_px)
        draw_pal()
        draw_slide()

    # ==========================================================================
    # 7. ASV3 / ASV2 Savegame Editor
    # ==========================================================================

    def _build_sav_editor(self, obj: SavFile) -> None:
        self._clear_workspace()
        root = tk.Frame(self.workspace, bg=PANEL)
        root.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)

        cs_color = PHOS if obj.checksum_ok else RED
        tk.Label(root, text=f"СОХРАНЕНИЕ {obj.version}  |  Контрольная сумма: {'OK' if obj.checksum_ok else 'ОШИБКА'} (0x{obj.stored_cs:04X} / calc 0x{obj.calc_cs:04X}) — пересчитается при сохранении", bg=PANEL, fg=cs_color, font=("Consolas", 9, "bold")).pack(anchor="w", pady=(0, 8))

        cols_f = tk.Frame(root, bg=PANEL)
        cols_f.pack(fill=tk.BOTH, expand=True)

        # Basic fields
        f1 = tk.LabelFrame(cols_f, text=" Состояние игрока ", bg=PANEL, fg=AMBER)
        f1.pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=4)
        scalars = [
            ("Локация (0-2)", "loc"), ("Позиция X", "px"), ("Позиция Y", "py"),
            ("ОЗ (HP)", "hp"), ("Радиация", "rad"), ("День", "day"),
            ("Опыт (XP)", "xp"), ("Уровень", "lvl"), ("Жетоны", "caps"),
            ("Оружие ID", "eq_weap"), ("Броня ID", "eq_arm"),
        ]
        scalar_vars = {}
        for r_i, (lbl, attr) in enumerate(scalars):
            tk.Label(f1, text=lbl, bg=PANEL, fg=FG).grid(row=r_i, column=0, sticky="w", padx=6, pady=2)
            v = tk.IntVar(value=getattr(obj, attr))
            tk.Entry(f1, textvariable=v, width=10, bg=PANEL_DK, fg=PHOS).grid(row=r_i, column=1, padx=6, pady=2)
            scalar_vars[attr] = v

        # P.U.L.S.E. stats
        f2 = tk.LabelFrame(cols_f, text=" P.U.L.S.E. ", bg=PANEL, fg=AMBER)
        f2.pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=4)
        stat_vars = []
        for i in range(7):
            tk.Label(f2, text=PULSE_NAMES[i], bg=PANEL, fg=FG).grid(row=i, column=0, sticky="w", padx=6, pady=2)
            v = tk.IntVar(value=obj.stats[i])
            tk.Entry(f2, textvariable=v, width=6, bg=PANEL_DK, fg=AMBER).grid(row=i, column=1, padx=6, pady=2)
            stat_vars.append(v)

        # Inventory 8 slots
        f3 = tk.LabelFrame(cols_f, text=" Инвентарь (8 слотов: ID / Кол-во) ", bg=PANEL, fg=AMBER)
        f3.pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=4)
        inv_id_vars, inv_qty_vars = [], []
        for i in range(8):
            tk.Label(f3, text=f"Слот {i + 1}:", bg=PANEL, fg=FG).grid(row=i, column=0, sticky="w", padx=6, pady=2)
            vi = tk.IntVar(value=obj.inv_id[i])
            vq = tk.IntVar(value=obj.inv_qty[i])
            tk.Entry(f3, textvariable=vi, width=5, bg=PANEL_DK, fg=PHOS).grid(row=i, column=1, padx=2, pady=2)
            tk.Entry(f3, textvariable=vq, width=5, bg=PANEL_DK, fg=AMBER).grid(row=i, column=2, padx=4, pady=2)
            inv_id_vars.append(vi)
            inv_qty_vars.append(vq)

        # Flags summary (gvars + qstat)
        f4 = tk.LabelFrame(cols_f, text=" Квесты / Флаги (через запятую) ", bg=PANEL, fg=AMBER)
        f4.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=4)
        tk.Label(f4, text="qstat[16]:", bg=PANEL, fg=FG).pack(anchor="w", padx=6, pady=(4, 0))
        qstat_var = tk.StringVar(value=",".join(str(x) for x in obj.qstat))
        tk.Entry(f4, textvariable=qstat_var, bg=PANEL_DK, fg=PHOS, font=("Consolas", 8)).pack(fill=tk.X, padx=6, pady=2)
        tk.Label(f4, text="gvars[48]:", bg=PANEL, fg=FG).pack(anchor="w", padx=6, pady=(6, 0))
        gvars_box = tk.Text(f4, height=4, bg=PANEL_DK, fg=PHOS, font=("Consolas", 8))
        gvars_box.insert("1.0", ",".join(str(x) for x in obj.gvars))
        gvars_box.pack(fill=tk.X, padx=6, pady=2)
        tk.Label(f4, text="crate_used[48]:", bg=PANEL, fg=FG).pack(anchor="w", padx=6, pady=(6, 0))
        crate_box = tk.Text(f4, height=3, bg=PANEL_DK, fg=FG, font=("Consolas", 8))
        crate_box.insert("1.0", ",".join(str(x) for x in obj.crate_used))
        crate_box.pack(fill=tk.X, padx=6, pady=2)
        tk.Label(f4, text="npc_dead[48]:", bg=PANEL, fg=FG).pack(anchor="w", padx=6, pady=(6, 0))
        dead_box = tk.Text(f4, height=3, bg=PANEL_DK, fg=RED, font=("Consolas", 8))
        dead_box.insert("1.0", ",".join(str(x) for x in obj.npc_dead))
        dead_box.pack(fill=tk.X, padx=6, pady=2)

        def _parse_bytes(text: str, length: int) -> bytearray:
            parts = [p.strip() for p in text.replace("\n", ",").split(",") if p.strip()]
            vals = [max(0, min(255, int(p))) for p in parts[:length]]
            return bytearray(vals + [0] * (length - len(vals)))

        def sync_sav():
            for attr, v in scalar_vars.items():
                setattr(obj, attr, v.get())
            for i in range(7):
                obj.stats[i] = stat_vars[i].get()
            for i in range(8):
                obj.inv_id[i] = inv_id_vars[i].get()
                obj.inv_qty[i] = inv_qty_vars[i].get()
            obj.qstat = _parse_bytes(qstat_var.get(), 16)
            obj.gvars = _parse_bytes(gvars_box.get("1.0", tk.END), 48)
            obj.crate_used = _parse_bytes(crate_box.get("1.0", tk.END), 48)
            obj.npc_dead = _parse_bytes(dead_box.get("1.0", tk.END), 48)

        self._before_save_hook = sync_sav


def main() -> int:
    app = AshesEditorApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
