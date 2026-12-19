"""Tkinter UI for the L4D2 mod manager."""
from __future__ import annotations

import hashlib
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Optional

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image, ImageTk
except Exception:  # noqa: BLE001
    Image = None
    ImageTk = None

from . import core, packs, steam
from .core import ModEntry, ScanResult

BG = "#f3f5f9"
CARD = "#ffffff"
TK_BG = "#f3f5f9"
TEXT = "#1f2937"
MUTED = "#6b7280"
ACCENT = "#2563eb"
ACCENT_DARK = "#1d4ed8"
HEADER_BG = "#1f2937"
HEADER_FG = "#ffffff"

FB = "Microsoft YaHei UI"
FONT = (FB, 10)
FONT_SMALL = (FB, 9)
FONT_TITLE = (FB, 13, "bold")
FONT_BOLD = (FB, 10, "bold")

TREE_COLUMNS = ("state", "name", "wid", "source", "loc", "subs", "tags", "size")
TREE_HEADINGS = {
    "state": "状态",
    "name": "名称",
    "wid": "工坊 ID",
    "source": "来源",
    "loc": "本地化",
    "subs": "订阅",
    "tags": "类型",
    "size": "大小",
}
TREE_WIDTHS = {
    "state": 76,
    "name": 300,
    "wid": 100,
    "source": 60,
    "loc": 58,
    "subs": 44,
    "tags": 120,
    "size": 80,
}

SUBS_COLUMNS = ("wid", "title", "status", "time", "account")
SUBS_HEADINGS = {
    "wid": "工坊 ID",
    "title": "名称",
    "status": "本地状态",
    "time": "订阅时间",
    "account": "账号",
}


def _resource_path(*parts) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        p = Path(base).joinpath(*parts)
        if p.exists():
            return p
    return Path(__file__).resolve().parents[1].joinpath(*parts)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{core.APP_NAME} {core.APP_VERSION}")
        try:
            ico = _resource_path("assets", "icon.ico")
            if ico.exists():
                self.iconbitmap(str(ico))
        except Exception:  # noqa: BLE001
            pass
        # DPI scaling: Tk font sizes are points (auto-scaled by tk scaling),
        # but pixel values (geometry, column widths, frames) need our own factor.
        dpi = self.winfo_fpixels("1i")
        try:
            self.tk.call("tk", "scaling", dpi / 72.0)
        except tk.TclError:
            pass
        self._s = max(1.0, dpi / 96.0)
        s = self._s

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        ls, lt = sw / s, sh / s
        w_log = min(1320, max(1100, ls - 40))
        h_log = min(850, max(620, lt - 120))
        width, height = int(w_log * s), int(h_log * s)
        x = max(0, int((sw - width) / 2))
        y = int(16 * s)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(int(min(1120, w_log) * s), int(min(620, h_log - 20) * s))
        self.configure(bg=BG)

        self.cfg = core.Config()
        self.cache = steam.WorkshopCache(core.app_data_dir() / "workshop_cache.json")
        self.cache_dir = core.cache_dir()
        self.pack_store = packs.PackStore()
        # packs ticked for multi-pack overlay, in tick order (= precedence)
        self._overlay_sel: list[str] = (
            list(self.pack_store.active_packs)
            if self.pack_store.active_mode == packs.MODE_OVERLAY else []
        )
        self.steam_dirs: list[Path] = steam.find_steam_dirs()

        self.addons_dir: Optional[Path] = None
        self.game_install: Optional[steam.GameInstall] = None
        self.entries: list[ModEntry] = []
        self._iid_to_entry: dict[str, ModEntry] = {}
        self._filtered: list[ModEntry] = []
        self.unmanaged: list[tuple[str, int]] = []
        self.sub_accounts: list[steam.AccountSubs] = []
        self.sub_ids: set[str] = set()
        self._id_accounts: dict[str, list[str]] = {}
        self.undo_stack: list[list[tuple[Path, Path]]] = []
        self._pending_select_stems: set[str] = set()
        self._fetching = False
        self._cover_token = 0
        self._cover_image = None
        self.sort_col = "name"
        self.sort_desc = False
        self._search_after_id = None

        self._q: "queue.Queue" = queue.Queue()

        self._make_vars()
        self._build_style()
        self._build_ui()
        self.after(60, self._poll_queue)
        self.after(150, self._init_game)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------ variables
    def _make_vars(self):
        self.path_var = tk.StringVar(value="未检测到游戏目录")
        self.search_var = tk.StringVar()
        self.state_var = tk.StringVar(value="全部状态")
        self.source_var = tk.StringVar(value="全部来源")
        self.subs_filter_var = tk.StringVar(value="订阅：全部")
        self.status_var = tk.StringVar(value="")
        self.count_var = tk.StringVar(value="")
        self.account_var = tk.StringVar(value="全部账号")
        self.subs_hint_var = tk.StringVar(value="")
        self.pack_sel_var = tk.StringVar(value="")
        self.pack_status_var = tk.StringVar(value="当前：未激活整合包")
        self.pack_title_var = tk.StringVar(value="")
        self.loc_filter_var = tk.StringVar(value="本地化：全部")
        self.pack_guide_var = tk.StringVar(value="")

        self.search_var.trace_add("write", lambda *_: self._schedule_filter())

    # --------------------------------------------------------------- styling
    def _build_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        s = self._s
        style.configure(".", background=BG, foreground=TEXT, font=FONT)
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT, font=FONT)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=FONT_SMALL)
        style.configure("TButton", font=FONT, padding=(int(10 * s), int(5 * s)))
        style.configure("Accent.TButton", font=FONT, padding=(int(12 * s), int(5 * s)),
                        background=ACCENT, foreground="#ffffff")
        style.map("Accent.TButton", background=[("active", ACCENT_DARK)])
        style.configure("Treeview", rowheight=int(28 * s), font=FONT,
                        background=CARD, fieldbackground=CARD, foreground=TEXT)
        style.configure("Treeview.Heading", font=FONT_BOLD, padding=(int(6 * s), int(6 * s)))
        style.map("Treeview", background=[("selected", ACCENT)],
                  foreground=[("selected", "#ffffff")])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", font=FONT, padding=(int(14 * s), int(6 * s)))
        style.configure("TCombobox", font=FONT)
        style.configure("TEntry", font=FONT)
        style.configure("Vertical.TScrollbar", background="#cbd5e1")

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self._build_header()
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=14, pady=(10, 0))
        self.mod_tab = ttk.Frame(self.notebook)
        self.packs_tab = ttk.Frame(self.notebook)
        self.subs_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.mod_tab, text=" 模组管理 ")
        self.notebook.add(self.packs_tab, text=" 整合包 ")
        self.notebook.add(self.subs_tab, text=" Steam 订阅 ")
        self._build_mod_tab()
        self._build_packs_tab()
        self._build_subs_tab()
        self._build_statusbar()
        self._refresh_pack_views()

    def _build_header(self):
        hdr = tk.Frame(self, bg=HEADER_BG)
        hdr.pack(fill="x")
        outer = tk.Frame(hdr, bg=HEADER_BG)
        outer.pack(fill="x", padx=16, pady=10)

        row1 = tk.Frame(outer, bg=HEADER_BG)
        row1.pack(fill="x")
        tk.Label(row1, text="L4D2 模组管理器", bg=HEADER_BG, fg=HEADER_FG,
                 font=(FB, 15, "bold")).pack(side="left")
        tk.Label(row1, text=f"v{core.APP_VERSION}", bg=HEADER_BG, fg="#93c5fd",
                 font=FONT_SMALL).pack(side="left", padx=(6, 0))

        def hbtn(text, cmd, bg="#374151"):
            return tk.Button(
                row1, text=text, command=cmd, bg=bg, fg="#ffffff",
                activebackground="#4b5563", activeforeground="#ffffff",
                relief="flat", bd=0, padx=12, pady=5, cursor="hand2",
                font=FONT,
            )

        hbtn("启动游戏", self._launch_game, bg="#166534").pack(side="right", padx=(6, 0))
        hbtn("打开 addons", self._open_addons).pack(side="right", padx=(6, 0))

        row2 = tk.Frame(outer, bg=HEADER_BG)
        row2.pack(fill="x", pady=(9, 0))
        tk.Label(row2, text="游戏目录", bg=HEADER_BG, fg="#94a3b8",
                 font=FONT_SMALL).pack(side="left", padx=(0, 8))
        # path entry
        self.path_entry = tk.Entry(
            row2, textvariable=self.path_var, state="readonly",
            readonlybackground="#111827", fg="#e5e7eb", relief="flat",
            font=FONT_SMALL, bd=0,
        )
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=6)
        for text, cmd in (("更换路径", self._choose_folder), ("自动检测", self._auto_detect)):
            b = tk.Button(
                row2, text=text, command=cmd, bg="#374151", fg="#ffffff",
                activebackground="#4b5563", activeforeground="#ffffff",
                relief="flat", bd=0, padx=10, pady=3, cursor="hand2", font=FONT_SMALL,
            )
            b.pack(side="right", padx=(6, 0))

    def _build_mod_tab(self):
        top = ttk.Frame(self.mod_tab)
        top.pack(fill="x", padx=2, pady=(10, 8))

        ttk.Label(top, text="搜索").pack(side="left")
        self.search_entry = ttk.Entry(top, textvariable=self.search_var, width=18)
        self.search_entry.pack(side="left", padx=(6, 10))

        for var, values, width in (
            (self.state_var, ("全部状态", "已启用", "已禁用"), 8),
            (self.source_var, ("全部来源", "Steam 工坊", "本地模组"), 9),
            (self.loc_filter_var, ("本地化：全部", "已本地化", "未本地化"), 10),
            (self.subs_filter_var, ("订阅：全部", "已订阅", "未订阅"), 9),
        ):
            cb = ttk.Combobox(top, textvariable=var, values=values,
                              state="readonly", width=width)
            cb.pack(side="left", padx=(0, 8))
            cb.bind("<<ComboboxSelected>>", lambda _e: self._apply_filters())

        ttk.Frame(top).pack(side="left", fill="x", expand=True)

        ttk.Button(top, text="启用", command=lambda: self._toggle_command(True)).pack(side="left", padx=2)
        ttk.Button(top, text="禁用", command=lambda: self._toggle_command(False)).pack(side="left", padx=2)
        ttk.Button(top, text="切换", command=lambda: self._toggle_command(None)).pack(side="left", padx=2)
        ttk.Button(top, text="撤销", command=self._undo).pack(side="left", padx=(2, 10))
        ttk.Button(top, text="刷新", command=self.reload).pack(side="left", padx=2)
        ttk.Button(top, text="更新 Steam 信息",
                   command=lambda: self._start_fetch(True)).pack(side="left", padx=2)

        pack_row = ttk.Frame(self.mod_tab)
        pack_row.pack(fill="x", padx=2, pady=(0, 8))
        ttk.Label(pack_row, text="整合包").pack(side="left")
        self.quick_pack_combo = ttk.Combobox(
            pack_row, textvariable=self.pack_sel_var, state="readonly",
            width=28, values=(),
        )
        self.quick_pack_combo.pack(side="left", padx=(6, 8))
        self.quick_pack_combo.bind("<<ComboboxSelected>>",
                                   lambda _e: self._on_pack_selected())
        ttk.Button(pack_row, text="切换",
                   command=self._switch_selected_pack).pack(side="left", padx=2)
        ttk.Label(pack_row, textvariable=self.pack_status_var,
                  style="Muted.TLabel").pack(side="left", padx=(10, 0))

        body = ttk.Frame(self.mod_tab)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew")
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(left, columns=TREE_COLUMNS, show="headings",
                                 selectmode="extended")
        for col in TREE_COLUMNS:
            self.tree.heading(col, text=TREE_HEADINGS[col],
                              command=lambda c=col: self._sort_by(c))
            self.tree.column(
                col, width=int(TREE_WIDTHS[col] * self._s),
                anchor="w" if col in ("name", "tags") else "center",
                stretch=(col == "name"),
            )
        ysb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        self.tree.tag_configure("disabled", foreground="#9ca3af")
        self.tree.tag_configure("error", foreground="#b91c1c")
        self.tree.tag_configure("workshop", foreground="#b45309")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<Control-a>", self._select_all)
        self.tree.bind("<Control-A>", self._select_all)
        self.tree.bind("<space>", self._on_space)

        self._build_detail(body)

    def _build_detail(self, parent):
        s = self._s
        panel = tk.Frame(parent, bg=CARD, highlightbackground="#e5e7eb",
                         highlightthickness=1, width=int(372 * s))
        panel.grid(row=0, column=1, sticky="ns", padx=(12, 0))

        footer = tk.Frame(panel, bg=CARD)
        footer.pack(side="bottom", fill="x", padx=12, pady=(6, 10))
        self.btn_workshop = ttk.Button(footer, text="工坊页面", command=self._open_workshop_selected)
        self.btn_workshop.pack(side="left")
        self.btn_toggle = ttk.Button(footer, text="禁用", command=self._toggle_selected_single)
        self.btn_toggle.pack(side="left", padx=6)
        self.btn_location = ttk.Button(footer, text="文件位置", command=self._open_location_selected)
        self.btn_location.pack(side="left")

        self.detail_canvas = tk.Canvas(panel, bg=CARD, highlightthickness=0,
                                       width=int(368 * s), bd=0)
        dscroll = ttk.Scrollbar(panel, orient="vertical",
                                command=self.detail_canvas.yview)
        self.detail_canvas.configure(yscrollcommand=dscroll.set)
        dscroll.pack(side="right", fill="y")
        self.detail_canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(self.detail_canvas, bg=CARD)
        self._detail_inner = inner
        self._detail_win = self.detail_canvas.create_window(
            (0, 0), window=inner, anchor="nw", width=int(340 * s)
        )

        def _on_inner_conf(_e=None):
            self.detail_canvas.configure(scrollregion=self.detail_canvas.bbox("all"))

        def _on_canvas_conf(event):
            self.detail_canvas.itemconfigure(self._detail_win, width=max(200, event.width - 8))

        inner.bind("<Configure>", _on_inner_conf)
        self.detail_canvas.bind("<Configure>", _on_canvas_conf)
        self.detail_canvas.bind_all("<MouseWheel>", self._on_detail_wheel)

        cover_frame = tk.Frame(inner, bg="#eef2f7", width=int(340 * s), height=int(184 * s))
        cover_frame.pack(fill="x", padx=12, pady=(12, 0))
        cover_frame.pack_propagate(False)
        self.cover_label = tk.Label(
            cover_frame, text="未选择模组", bg="#eef2f7", fg="#94a3b8",
            font=FONT_SMALL, anchor="center",
        )
        self.cover_label.pack(fill="both", expand=True)
        inner = tk.Frame(inner, bg=CARD)
        inner.pack(fill="both", expand=True, padx=14, pady=(6, 12))

        wrap = int(330 * s)
        self.d_name = tk.Label(
            inner, text="", bg=CARD, fg=TEXT, font=FONT_TITLE, anchor="w",
            justify="left", wraplength=wrap,
        )
        self.d_name.pack(fill="x", pady=(10, 2))
        self.d_kind = tk.Label(
            inner, text="", bg=CARD, fg=ACCENT, font=FONT_SMALL, anchor="w",
            justify="left", wraplength=wrap,
        )
        self.d_kind.pack(fill="x")
        self.d_meta = tk.Label(
            inner, text="", bg=CARD, fg="#4b5563", font=FONT_SMALL, anchor="w",
            justify="left", wraplength=wrap,
        )
        self.d_meta.pack(fill="x", pady=(6, 0))
        self.d_tags = tk.Label(
            inner, text="", bg=CARD, fg="#4b5563", font=FONT_SMALL, anchor="w",
            justify="left", wraplength=wrap,
        )
        self.d_tags.pack(fill="x", pady=(4, 0))

        tk.Label(inner, text="简介", bg=CARD, fg=MUTED,
                 font=FONT_SMALL, anchor="w").pack(fill="x", pady=(8, 2))
        desc_frame = tk.Frame(inner, bg=CARD)
        desc_frame.pack(fill="both", expand=True)
        self.d_desc = tk.Text(
            desc_frame, height=10, wrap="word", font=FONT_SMALL, bg="#f8fafc",
            fg="#374151", relief="flat", state="disabled", padx=8, pady=6,
            highlightthickness=0,
        )
        dscroll = ttk.Scrollbar(desc_frame, orient="vertical", command=self.d_desc.yview)
        self.d_desc.configure(yscrollcommand=dscroll.set)
        self.d_desc.pack(side="left", fill="both", expand=True)
        dscroll.pack(side="right", fill="y")

        self._detail_entry: Optional[ModEntry] = None

    def _build_packs_tab(self):
        s = self._s
        top = ttk.Frame(self.packs_tab)
        top.pack(fill="x", padx=2, pady=(10, 6))
        ttk.Label(top, text="整合包").pack(side="left")
        self.pack_combo = ttk.Combobox(
            top, textvariable=self.pack_sel_var, state="readonly",
            width=26, values=(),
        )
        self.pack_combo.pack(side="left", padx=(6, 8))
        self.pack_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_pack_selected())
        ttk.Button(top, text="切换", command=self._switch_selected_pack).pack(side="left", padx=2)
        ttk.Button(top, text="叠加启用", command=self._overlay_apply).pack(side="left", padx=2)
        ttk.Button(top, text="新建", command=self._pack_new).pack(side="left", padx=2)
        ttk.Button(top, text="编辑", command=self._pack_edit).pack(side="left", padx=2)
        ttk.Button(top, text="删除", command=self._pack_delete).pack(side="left", padx=2)

        row2 = ttk.Frame(self.packs_tab)
        row2.pack(fill="x", padx=2, pady=(0, 6))
        ttk.Button(row2, text="从当前启用新建", command=self._pack_from_enabled).pack(side="left", padx=2)
        ttk.Button(row2, text="从主列表选中新建", command=self._pack_from_selection).pack(side="left", padx=2)
        ttk.Button(row2, text="归档到文件夹", command=self._pack_archive).pack(side="left", padx=2)
        ttk.Button(row2, text="从文件夹载入", command=self._pack_from_folder).pack(side="left", padx=2)
        ttk.Button(row2, text="导入 JSON", command=self._pack_import).pack(side="left", padx=2)
        ttk.Button(row2, text="导出 JSON", command=self._pack_export).pack(side="left", padx=2)

        info = tk.Frame(self.packs_tab, bg=BG)
        info.pack(fill="x", padx=4, pady=(2, 0))
        tk.Label(info, textvariable=self.pack_title_var, bg=BG, fg=TEXT,
                 font=FONT_BOLD, anchor="w").pack(fill="x")
        self.pack_desc_text = tk.Text(
            info, height=2, wrap="word", font=FONT_SMALL, bg=BG, fg="#4b5563",
            relief="flat", state="disabled", highlightthickness=0,
        )
        self.pack_desc_text.pack(fill="x")

        ttk.Label(self.packs_tab, textvariable=self.pack_status_var,
                  style="Muted.TLabel").pack(fill="x", padx=4)
        tk.Label(self.packs_tab, textvariable=self.pack_guide_var, bg=BG,
                 fg="#1d4ed8", font=FONT_SMALL, justify="left", anchor="w",
                 wraplength=int(1000 * s)).pack(fill="x", padx=4, pady=(2, 0))

        frame = ttk.Frame(self.packs_tab)
        frame.pack(fill="both", expand=True, pady=(6, 0))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)

        plist_wrap = ttk.Frame(frame)
        plist_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        plist_wrap.rowconfigure(0, weight=1)
        plist_wrap.columnconfigure(0, weight=1)
        self.pack_list = ttk.Treeview(
            plist_wrap, columns=("check", "name", "count"), show="headings",
            selectmode="browse", height=12,
        )
        for c, head, w in (("check", "叠", 34), ("name", "整合包", 150),
                           ("count", "模组", 44)):
            self.pack_list.heading(c, text=head)
            self.pack_list.column(
                c, width=int(w * s),
                anchor="w" if c == "name" else "center",
                stretch=(c == "name"),
            )
        plsb = ttk.Scrollbar(plist_wrap, orient="vertical", command=self.pack_list.yview)
        self.pack_list.configure(yscrollcommand=plsb.set)
        self.pack_list.grid(row=0, column=0, sticky="nsew")
        plsb.grid(row=0, column=1, sticky="ns")
        self.pack_list.tag_configure("active", foreground=ACCENT_DARK)
        self.pack_list.bind("<Button-1>", self._on_pack_list_click)

        member_wrap = ttk.Frame(frame)
        member_wrap.grid(row=0, column=1, sticky="nsew")
        member_wrap.rowconfigure(0, weight=1)
        member_wrap.columnconfigure(0, weight=1)
        cols = ("state", "name", "filename", "source", "wid")
        self.pack_tree = ttk.Treeview(member_wrap, columns=cols, show="headings",
                                      selectmode="browse")
        heads = {"state": "状态", "name": "名称", "filename": "文件名",
                 "source": "来源", "wid": "工坊 ID"}
        widths = {"state": 70, "name": 260, "filename": 280,
                  "source": 56, "wid": 96}
        for c in cols:
            self.pack_tree.heading(c, text=heads[c])
            self.pack_tree.column(
                c, width=int(widths[c] * s),
                anchor="w" if c in ("name", "filename") else "center",
                stretch=(c in ("name", "filename")),
            )
        psb = ttk.Scrollbar(member_wrap, orient="vertical", command=self.pack_tree.yview)
        self.pack_tree.configure(yscrollcommand=psb.set)
        self.pack_tree.grid(row=0, column=0, sticky="nsew")
        psb.grid(row=0, column=1, sticky="ns")
        self.pack_tree.tag_configure("missing", foreground="#b91c1c")
        self.pack_tree.tag_configure("disabled", foreground="#9ca3af")
        self.pack_tree.tag_configure("workshop", foreground="#b45309")

    def _build_subs_tab(self):
        top = ttk.Frame(self.subs_tab)
        top.pack(fill="x", padx=2, pady=(10, 8))
        ttk.Label(top, text="Steam 账号").pack(side="left")
        self.account_combo = ttk.Combobox(
            top, textvariable=self.account_var, values=("全部账号",),
            state="readonly", width=26,
        )
        self.account_combo.pack(side="left", padx=(6, 10))
        self.account_combo.bind("<<ComboboxSelected>>", lambda _e: self._rebuild_subs_tree())
        ttk.Button(top, text="更新 Steam 信息",
                   command=lambda: self._start_fetch(True)).pack(side="left", padx=2)
        ttk.Button(top, text="打开工坊页面",
                   command=self._open_workshop_from_subs).pack(side="left", padx=6)

        hint = ttk.Label(self.subs_tab, textvariable=self.subs_hint_var, style="Muted.TLabel")
        hint.pack(fill="x", padx=4)

        frame = ttk.Frame(self.subs_tab)
        frame.pack(fill="both", expand=True, pady=(6, 0))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.subs_tree = ttk.Treeview(frame, columns=SUBS_COLUMNS, show="headings",
                                      selectmode="browse")
        for col in SUBS_COLUMNS:
            self.subs_tree.heading(col, text=SUBS_HEADINGS[col])
            width = {"wid": 100, "title": 420, "status": 90, "time": 100, "account": 160}[col]
            self.subs_tree.column(col, width=width, anchor="w" if col in ("title", "account") else "center",
                                  stretch=(col == "title"))
        ssb = ttk.Scrollbar(frame, orient="vertical", command=self.subs_tree.yview)
        self.subs_tree.configure(yscrollcommand=ssb.set)
        self.subs_tree.grid(row=0, column=0, sticky="nsew")
        ssb.grid(row=0, column=1, sticky="ns")
        self.subs_tree.bind("<Double-1>", lambda _e: self._open_workshop_from_subs())

        tk.Label(
            self.subs_tab,
            text="订阅数据来自本机 Steam userdata\\<账号>\\ugc\\550_subscriptions.vdf（以及 appworkshop_550.acf）；"
                 "标题与封面通过 Steam 创意工坊 API 获取。",
            bg=BG, fg=MUTED, font=FONT_SMALL, anchor="w",
        ).pack(fill="x", padx=4, pady=(6, 4))

    def _on_detail_wheel(self, event):
        if isinstance(event.widget, tk.Text):
            return
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
            if widget is None:
                return
            if not str(widget).startswith(str(self.detail_canvas)):
                return
            self.detail_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except tk.TclError:
            pass

    def _build_statusbar(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=14, pady=(6, 8))
        ttk.Label(bar, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        ttk.Label(bar, textvariable=self.count_var, style="Muted.TLabel").pack(side="right")

    # ------------------------------------------------------------- queue/poll
    def _post(self, fn):
        self._q.put(fn)

    def _poll_queue(self):
        try:
            for _ in range(100):
                fn = self._q.get_nowait()
                try:
                    fn()
                except Exception as exc:  # noqa: BLE001
                    self._set_status(f"UI 回调失败：{exc}")
        except queue.Empty:
            pass
        self.after(60, self._poll_queue)

    # ---------------------------------------------------------- game path
    def _init_game(self):
        inst = None
        if self.cfg.l4d2_root:
            inst = steam.normalize_game_path(self.cfg.l4d2_root)
        if inst is None:
            cands = steam.detect_l4d2(self.steam_dirs)
            if cands:
                def vpk_count(i: steam.GameInstall) -> int:
                    try:
                        return sum(1 for x in i.addons.iterdir() if x.suffix.lower() == ".vpk")
                    except OSError:
                        return 0
                inst = max(cands, key=vpk_count)
        if inst is not None:
            self._set_game(inst, save=True)
        else:
            self._set_status("未检测到 Left 4 Dead 2 目录，请点右上角“更换路径”手动选择")

    def _set_game(self, inst: steam.GameInstall, save: bool = True):
        self.game_install = inst
        self.addons_dir = inst.addons
        try:
            self.addons_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.path_var.set(str(inst.addons))
        if save:
            self.cfg.set_l4d2_root(str(inst.root))
        self._load_subscriptions()
        self.reload()

    def _auto_detect(self):
        cands = steam.detect_l4d2(self.steam_dirs)
        if not cands:
            self._set_status("没有从 Steam libraryfolders.vdf 里检测到 L4D2，请手动选目录")
            return
        best = cands[0]
        for c in cands:
            try:
                n1 = sum(1 for x in c.addons.iterdir() if x.suffix.lower() == ".vpk")
                n2 = sum(1 for x in best.addons.iterdir() if x.suffix.lower() == ".vpk")
                if n1 > n2:
                    best = c
            except OSError:
                continue
        self._set_game(best)
        self._set_status(f"已检测到游戏目录：{best.root}")

    def _choose_folder(self):
        initial = str(self.game_install.root) if self.game_install else str(Path.home())
        path = filedialog.askdirectory(
            title="选择 Left 4 Dead 2 游戏目录（含 left4dead2 子目录）",
            initialdir=initial,
        )
        if not path:
            return
        inst = steam.normalize_game_path(path)
        if inst is None:
            messagebox.showwarning(
                "路径无效",
                "这个目录里没找到 left4dead2\\addons。\n请选择游戏根目录（比如 ...\\common\\Left 4 Dead 2）。",
            )
            return
        self._set_game(inst)

    def _launch_game(self):
        try:
            os.startfile("steam://rungameid/550")  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            messagebox.showwarning("启动失败", str(exc))

    def _open_addons(self):
        if self.addons_dir and self.addons_dir.is_dir():
            os.startfile(str(self.addons_dir))  # type: ignore[attr-defined]
        else:
            self._set_status("还没有检测到 addons 目录")

    # ------------------------------------------------------- subscriptions
    def _load_subscriptions(self):
        try:
            self.sub_accounts = steam.load_subscriptions(self.steam_dirs)
        except Exception as exc:  # noqa: BLE001
            self.sub_accounts = []
            self._set_status(f"读取本机订阅失败：{exc}")
        self._update_sub_ids()
        self._rebuild_account_combo()
        self._rebuild_subs_tree()

    def _update_sub_ids(self):
        self.sub_ids = set()
        self._id_accounts = {}
        for acc in self.sub_accounts:
            for pid in acc.items:
                self.sub_ids.add(pid)
                self._id_accounts.setdefault(pid, []).append(acc.label)

    def _account_labels(self) -> list[str]:
        return ["全部账号"] + [f"{a.label}（{len(a.items)}）" for a in self.sub_accounts]

    def _rebuild_account_combo(self):
        labels = self._account_labels()
        self.account_combo["values"] = labels
        if self.account_var.get() not in labels:
            self.account_var.set(labels[0])

    def _rebuild_subs_tree(self):
        if not hasattr(self, "subs_tree"):
            return
        tree = self.subs_tree
        tree.delete(*tree.get_children())
        chosen = self.account_var.get()
        accounts = self.sub_accounts
        if chosen != "全部账号":
            accounts = [a for a in self.sub_accounts if f"{a.label}（{len(a.items)}）" == chosen]
        rows: dict[str, dict] = {}
        for acc in accounts:
            for pid, meta in acc.items.items():
                rec = rows.setdefault(pid, {"time": 0, "accounts": []})
                try:
                    t = int(meta.get("time_subscribed") or 0)
                except (TypeError, ValueError):
                    t = 0
                if t > rec["time"]:
                    rec["time"] = t
                rec["accounts"].append(acc.label)
        by_wid: dict[str, list[ModEntry]] = {}
        for e in self.entries:
            if e.workshop_id:
                by_wid.setdefault(e.workshop_id, []).append(e)

        for idx, (pid, rec) in enumerate(
            sorted(rows.items(), key=lambda kv: (-kv[1]["time"], kv[0]))
        ):
            es = by_wid.get(pid, [])
            loc_es = [e for e in es if e.localized]
            status = "未安装"
            if any(e.enabled for e in loc_es):
                status = "已启用"
            elif loc_es:
                status = "已禁用"
            elif es:
                status = "未本地化"
            title = es[0].display_name if es else ""
            if not title:
                d = self.cache.get(pid) or {}
                title = str(d.get("title") or "") or "（无标题）"
            tstr = time.strftime("%Y-%m-%d", time.localtime(rec["time"])) if rec["time"] else "—"
            accs = "、".join(dict.fromkeys(rec["accounts"]))
            tree.insert("", "end", iid=str(idx),
                        values=(pid, title, status, tstr, accs))

        if not self.sub_accounts:
            self.subs_hint_var.set("没有找到 Steam 订阅文件（userdata\\*\\ugc\\550_subscriptions.vdf）")
        else:
            self.subs_hint_var.set(
                f"当前列出 {len(rows)} 项订阅 · 本机账号 {len(self.sub_accounts)} 个："
                + "、".join(f"{a.label}({len(a.items)})" for a in self.sub_accounts)
            )

    def _open_workshop_from_subs(self):
        sel = self.subs_tree.selection()
        if not sel:
            return
        vals = self.subs_tree.item(sel[0], "values")
        if vals:
            webbrowser.open(steam.WORKSHOP_ITEM_URL.format(vals[0]))

    # ------------------------------------------------------------- scanning
    def reload(self, fetch: bool = True, keep_status: bool = False):
        if not self.addons_dir:
            return
        if not keep_status:
            self._set_status("正在扫描模组…")
        addons = self.addons_dir

        def work():
            try:
                result = core.scan_addons(addons)
                self._post(lambda: self._scan_done(result, fetch, keep_status))
            except Exception as exc:  # noqa: BLE001
                self._post(lambda: self._set_status(f"扫描失败：{exc}"))

        threading.Thread(target=work, daemon=True).start()

    def _scan_done(self, result: ScanResult, fetch: bool, keep_status: bool = False):
        self.entries = result.entries
        self.unmanaged = result.unmanaged_dirs
        self._attach_api()
        self._update_sub_ids()
        self._apply_filters()
        self._update_counts()
        self._rebuild_subs_tree()
        self._refresh_pack_views()
        if fetch and self._has_stale_ids():
            self._start_fetch(force=False)
        elif not keep_status:
            self._set_status(f"已载入 {len(self.entries)} 个模组（Steam 信息来自本地缓存）")

    def _attach_api(self):
        for e in self.entries:
            e.api = self.cache.get(e.workshop_id) if e.workshop_id else None

    def _has_stale_ids(self) -> bool:
        ids = set(self.sub_ids) | {e.workshop_id for e in self.entries if e.workshop_id}
        return any(self.cache.is_stale(i) for i in ids)

    # ------------------------------------------------------------- filtering
    def _schedule_filter(self):
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except tk.TclError:
                pass
        self._search_after_id = self.after(180, self._apply_filters)

    def _match(self, e: ModEntry) -> bool:
        q = self.search_var.get().strip().lower()
        if q:
            hay = " ".join((
                e.display_name, e.filename, e.workshop_id or "",
                e.display_author, e.display_tags, e.addon_title,
                str(e.addon.get("addondescription") or "")[:400],
            )).lower()
            if q not in hay:
                return False
        sv = self.state_var.get()
        if sv == "已启用" and not e.enabled:
            return False
        if sv == "已禁用" and not (e.localized and not e.enabled):
            return False
        src = self.source_var.get()
        if src == "Steam 工坊" and not e.workshop_id:
            return False
        if src == "本地模组" and e.workshop_id:
            return False
        lf = self.loc_filter_var.get()
        if lf == "已本地化" and not e.localized:
            return False
        if lf == "未本地化" and e.localized:
            return False
        sf = self.subs_filter_var.get()
        is_sub = bool(e.workshop_id and e.workshop_id in self.sub_ids)
        if sf == "已订阅" and not is_sub:
            return False
        if sf == "未订阅" and is_sub:
            return False
        return True

    def _sort_key(self, e: ModEntry):
        col = self.sort_col
        if col == "state":
            return (e.enabled, e.display_name.casefold())
        if col == "wid":
            return (e.workshop_id is None, e.workshop_id or "", e.display_name.casefold())
        if col == "source":
            return (e.workshop_id is None, e.display_name.casefold())
        if col == "loc":
            return (not e.localized, e.display_name.casefold())
        if col == "subs":
            return (not (e.workshop_id and e.workshop_id in self.sub_ids), e.display_name.casefold())
        if col == "tags":
            return (e.display_tags, e.display_name.casefold())
        if col == "size":
            return e.size
        return e.display_name.casefold()

    def _sort_by(self, col: str):
        if self.sort_col == col:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_col = col
            self.sort_desc = False
        self._update_headings()
        self._apply_filters()

    def _update_headings(self):
        for col in TREE_COLUMNS:
            text = TREE_HEADINGS[col]
            if col == self.sort_col:
                text += " ▼" if self.sort_desc else " ▲"
            self.tree.heading(col, text=text)

    def _state_text(self, e: ModEntry) -> str:
        if not e.localized:
            return "· 未本地化"
        return "● 启用" if e.enabled else "○ 禁用"

    def _apply_filters(self):
        if not hasattr(self, "tree"):
            return
        selected_paths = set()
        for iid in self.tree.selection():
            e = self._iid_to_entry.get(iid)
            if e is not None:
                selected_paths.add(str(e.path))

        filtered = [e for e in self.entries if self._match(e)]
        filtered.sort(key=self._sort_key, reverse=self.sort_desc)
        self._filtered = filtered

        self.tree.delete(*self.tree.get_children())
        self._iid_to_entry = {}
        self._filtered = filtered
        for e in filtered:
            iid = hashlib.sha1(str(e.path).encode("utf-8")).hexdigest()[:16]
            tags = []
            if not e.localized:
                tags.append("workshop")
            elif not e.enabled:
                tags.append("disabled")
            if e.error:
                tags.append("error")
            self.tree.insert(
                "", "end", iid=iid, tags=tuple(tags),
                values=(
                    self._state_text(e),
                    e.display_name,
                    e.workshop_id or "—",
                    "工坊" if e.workshop_id else "本地",
                    "是" if e.localized else "否",
                    "✓" if (e.workshop_id and e.workshop_id in self.sub_ids) else "",
                    e.display_tags,
                    core.human_size(e.size),
                ),
            )
            self._iid_to_entry[iid] = e

        # restore selection
        to_select = []
        for iid, e in self._iid_to_entry.items():
            if str(e.path) in selected_paths or e.stem.lower() in self._pending_select_stems:
                to_select.append(iid)
        if to_select:
            self.tree.selection_set(to_select)
            self.tree.see(to_select[0])
        self._pending_select_stems = set()
        self._update_counts()
        if self.tree.selection():
            self._on_select(None)
        else:
            self._show_detail(None)

    def _update_counts(self):
        total = len(self.entries)
        en = sum(1 for e in self.entries if e.enabled)
        dis = sum(1 for e in self.entries if e.localized and not e.enabled)
        unl = sum(1 for e in self.entries if not e.localized)
        ws = sum(1 for e in self.entries if e.workshop_id)
        parts = [f"共 {total} 个模组", f"已启用 {en}", f"已禁用 {dis}"]
        if unl:
            parts.append(f"未本地化 {unl}")
        parts.append(f"工坊 {ws}")
        if self.sub_ids:
            parts.append(f"本机订阅 {len(self.sub_ids)}")
        if self.unmanaged:
            parts.append("未管理子目录：" +
                         "、".join(f"{n}({c})" for n, c in self.unmanaged[:3]))
        self.count_var.set(" · ".join(parts))

    def _set_status(self, text: str):
        self.status_var.set(text)

    # ------------------------------------------------------------- selection
    def _on_select(self, _event):
        sel = self.tree.selection()
        entry = None
        if sel:
            entry = self._iid_to_entry.get(sel[0])
        self._show_detail(entry)

    def _select_all(self, _event=None):
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def _on_space(self, _event=None):
        self._toggle_command(None)
        return "break"

    def _on_double_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        iid = self.tree.identify_row(event.y)
        entry = self._iid_to_entry.get(iid)
        if entry is None:
            return
        if not entry.localized:
            self._localize_entries([entry])
        else:
            self._perform_moves([(entry, not entry.enabled)])

    def _on_right_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        entry = self._iid_to_entry.get(iid)
        if entry is None:
            return
        menu = tk.Menu(self, tearoff=0)
        if entry.localized:
            menu.add_command(label="禁用" if entry.enabled else "启用",
                             command=lambda: self._perform_moves([(entry, not entry.enabled)]))
        else:
            menu.add_command(label="本地化此模组…",
                             command=lambda: self._localize_entries([entry]))
        if entry.workshop_id:
            menu.add_command(label="打开工坊页面", command=self._open_workshop_selected)
            menu.add_command(label="复制工坊 ID", command=lambda: self._copy_wid(entry))
        menu.add_command(label="打开文件位置", command=self._open_location_selected)
        menu.add_separator()
        menu.add_command(label="保存选中为整合包…", command=self._pack_from_selection)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _copy_wid(self, entry: ModEntry):
        if not entry.workshop_id:
            return
        self.clipboard_clear()
        self.clipboard_append(entry.workshop_id)
        self._set_status(f"已复制工坊 ID：{entry.workshop_id}")

    def _show_detail(self, entry: Optional[ModEntry]):
        self._cover_token += 1
        token = self._cover_token
        self._detail_entry = entry
        if entry is None:
            self.d_name.config(text="选择一个模组查看详情")
            self.d_kind.config(text="")
            self.d_meta.config(text="")
            self.d_tags.config(text="")
            self._set_desc("")
            self._set_cover_text("未选择模组")
            self.btn_workshop.state(["disabled"])
            self.btn_toggle.state(["disabled"])
            self.btn_location.state(["disabled"])
            return

        self.d_name.config(text=entry.display_name)
        if entry.workshop_id:
            kind = f"Steam 创意工坊 · {entry.workshop_id}"
            kind += " · 已订阅" if entry.workshop_id in self.sub_ids else " · 未订阅"
        else:
            kind = "本地模组"
        self.d_kind.config(text=kind)

        lines: list[str] = []
        author = entry.display_author
        if author:
            lines.append(f"作者：{author}")
        if entry.addon_title and entry.addon_title != entry.display_name:
            lines.append(f"VPK 内标题：{entry.addon_title}")
        if entry.version:
            lines.append(f"版本：{entry.version}")
        lines.append(f"大小：{core.human_size(entry.size)} · {entry.entries_count} 个文件条目")
        if not entry.localized:
            state = "未本地化（在 addons\\workshop\\ 里，还没搬进 addons）"
        else:
            state = "已启用" if entry.enabled else "已禁用"
            if entry.addonlist_state is not None:
                state += f" · addonlist.txt 记录 = {entry.addonlist_state}"
        lines.append(f"状态：{state}")
        lines.append(f"路径：{entry.path}")
        if entry.error:
            lines.append(f"VPK 解析：{entry.error}")
        self.d_meta.config(text="\n".join(lines))

        tags = entry.content_tags
        self.d_tags.config(text="类型：" + (" / ".join(tags) if tags else "未标注"))

        self._set_desc(entry.description or "（无简介）")

        self.btn_workshop.state(["!disabled"] if entry.workshop_id else ["disabled"])
        self.btn_toggle.state(["!disabled"])
        if not entry.localized:
            self.btn_toggle.config(text="本地化…")
        else:
            self.btn_toggle.config(text="禁用" if entry.enabled else "启用")
        self.btn_location.state(["!disabled"])

        self._load_cover_async(entry, token)

    def _set_desc(self, text: str):
        self.d_desc.configure(state="normal")
        self.d_desc.delete("1.0", "end")
        self.d_desc.insert("1.0", text)
        self.d_desc.configure(state="disabled")

    def _set_cover_text(self, text: str):
        self._cover_image = None
        self.cover_label.configure(image="", text=text)

    def _load_cover_async(self, entry: ModEntry, token: int):
        def work():
            path: Optional[Path] = None
            try:
                for f in entry.cover_files:
                    if f.is_file():
                        path = f
                        break
                if path is None and entry.has_cover_in_vpk:
                    path = core.ensure_embedded_cover(entry, self.cache_dir)
                if path is None and entry.workshop_id:
                    url = str((entry.api or {}).get("preview_url") or "")
                    if url:
                        path = core.download_thumbnail(url, entry.workshop_id, self.cache_dir)
            except Exception:  # noqa: BLE001
                path = None
            img = None
            if path is not None and Image is not None:
                try:
                    with Image.open(path) as im:
                        im.load()
                        if im.mode not in ("RGB", "RGBA"):
                            im = im.convert("RGB")
                        else:
                            im = im.copy()
                        im.thumbnail((int(344 * self._s), int(200 * self._s)), Image.LANCZOS)
                        img = im
                except Exception:  # noqa: BLE001
                    img = None
            self._post(lambda: self._apply_cover(token, img))

        threading.Thread(target=work, daemon=True).start()

    def _apply_cover(self, token: int, img):
        if token != self._cover_token:
            return
        if img is None or ImageTk is None:
            self.cover_label.configure(image="", text="无封面")
            self._cover_image = None
            return
        try:
            photo = ImageTk.PhotoImage(img)
        except Exception:  # noqa: BLE001
            self.cover_label.configure(image="", text="封面加载失败")
            return
        self._cover_image = photo
        self.cover_label.configure(image=photo, text="")

    # ------------------------------------------------------------- actions
    def _selected_entries(self) -> list[ModEntry]:
        out = []
        for iid in self.tree.selection():
            e = self._iid_to_entry.get(iid)
            if e is not None:
                out.append(e)
        return out

    def _toggle_command(self, force: Optional[bool]):
        selected = self._selected_entries()
        if not selected:
            self._set_status("先在列表里选中模组")
            return
        entries = [e for e in selected if e.localized]
        unloc = [e for e in selected if not e.localized]
        if not entries:
            if unloc:
                self._set_status("未本地化的模组要先本地化：右键「本地化此模组…」或双击它")
            return
        if force is None:
            plans = [(e, not e.enabled) for e in entries]
        else:
            plans = [(e, force) for e in entries if e.enabled != force]
        if not plans:
            self._set_status("所选模组已经是" + ("启用" if force else "禁用") + "状态")
            return
        self._perform_moves(plans)

    def _toggle_selected_single(self):
        entry = self._detail_entry
        if entry is None:
            return
        if not entry.localized:
            self._localize_entries([entry])
            return
        self._perform_moves([(entry, not entry.enabled)])

    def _perform_moves(self, plans: list[tuple[ModEntry, bool]]):
        if not self.addons_dir:
            return
        self._set_status("正在移动文件…")
        results, undo = core.move_entries(plans, self.addons_dir)
        if undo:
            self.undo_stack.append({"moves": undo, "copies": []})
        ok_results = [r for r in results if r.ok]
        fails = [r for r in results if not r.ok]
        self._pending_select_stems = {r.entry.stem.lower() for r in ok_results}
        if fails:
            detail = "；".join(f"{r.entry.display_name}: {r.message}" for r in fails[:3])
            self._set_status(f"完成 {len(ok_results)} 个，失败 {len(fails)} 个：{detail}")
        else:
            verb = ""
            if len(plans) == 1:
                verb = "已启用" if plans[0][1] else "已禁用"
            else:
                verb = "已更新"
            self._set_status(f"{verb} {len(ok_results)} 个模组")
        self.reload(fetch=False, keep_status=True)

    def _undo(self):
        if not self.undo_stack:
            self._set_status("没有可撤销的操作")
            return
        op = self.undo_stack.pop()
        moves = op.get("moves") or []
        copies = op.get("copies") or []
        errors = core.undo_moves(moves)
        for p in reversed(copies):
            try:
                if p.exists():
                    p.unlink()
            except OSError as exc:
                errors.append(f"{p.name}: {exc}")
        stems = {old.stem.lower() for old, _new in moves}
        for p in copies:
            stems.add(p.stem.lower())
        self._pending_select_stems = stems
        if errors:
            self._set_status(f"撤销完成，但有 {len(errors)} 个问题：{errors[0]}")
        else:
            self._set_status(f"已撤销上次操作（{len(moves) + len(copies)} 个文件）")
        self.reload(fetch=False, keep_status=True)

    def _open_workshop_selected(self):
        entry = self._detail_entry
        if entry and entry.workshop_id:
            webbrowser.open(steam.WORKSHOP_ITEM_URL.format(entry.workshop_id))

    def _open_location_selected(self):
        entry = self._detail_entry
        if entry and entry.path.exists():
            try:
                subprocess.Popen(["explorer", "/select,", str(entry.path)])
            except Exception as exc:  # noqa: BLE001
                self._set_status(f"打开位置失败：{exc}")

    # -------------------------------------------------------- Steam fetch
    def _start_fetch(self, force: bool):
        if self._fetching:
            self._set_status("Steam 信息正在获取中…")
            return
        ids = set(self.sub_ids)
        ids |= {e.workshop_id for e in self.entries if e.workshop_id}
        if not ids:
            self._set_status("没有可查询的工坊 ID")
            return
        to_fetch = sorted(i for i in ids if force or self.cache.is_stale(i))
        if not to_fetch:
            self._set_status("Steam 信息已是最新（使用本地缓存）")
            return
        self._fetching = True
        total = len(to_fetch)
        self._set_status(f"正在获取 Steam 信息（0/{total}）…")

        def work():
            fetched: dict[str, dict] = {}
            errors: list[str] = []
            done = 0
            for start in range(0, len(to_fetch), 50):
                chunk = to_fetch[start:start + 50]
                data, errs = steam.fetch_workshop_details(chunk)
                fetched.update(data)
                errors.extend(errs)
                done += len(chunk)
                self._post(lambda d=done, t=total: self._set_status(f"正在获取 Steam 信息（{d}/{t}）…"))
            self._post(lambda: self._fetch_done(fetched, errors))

        threading.Thread(target=work, daemon=True).start()

    def _fetch_done(self, fetched: dict, errors: list[str]):
        self._fetching = False
        if fetched:
            self.cache.update(fetched)
            self._attach_api()
            self._apply_filters()
            self._rebuild_subs_tree()
            msg = f"Steam 信息已更新：{len(fetched)} 条"
        else:
            msg = "Steam 信息获取失败（继续使用本地 addoninfo 数据）"
        if errors:
            msg += f" · {errors[0]}"
        self._set_status(msg)

    # ------------------------------------------------------------- packs
    def _refresh_pack_views(self, select: Optional[str] = None):
        names = self.pack_store.names()
        self.quick_pack_combo["values"] = names
        self.pack_combo["values"] = names
        self._overlay_sel = [n for n in self._overlay_sel if self.pack_store.get(n)]
        cur = select if select else self.pack_sel_var.get()
        if cur not in names:
            cur = self.pack_store.active_pack if self.pack_store.active_pack in names else (names[0] if names else "")
        self.pack_sel_var.set(cur)
        self._fill_pack_list()
        self._on_pack_selected()

    def _fill_pack_list(self):
        tree = self.pack_list
        tree.delete(*tree.get_children())
        active = set(self.pack_store.active_packs)
        cur = self.pack_sel_var.get()
        for pack in self.pack_store.packs:
            checked = pack.name in self._overlay_sel
            tags = ("active",) if pack.name in active else ()
            tree.insert("", "end", iid=pack.name, tags=tags, values=(
                "●" if checked else "○",
                pack.name,
                len(pack.members),
            ))
        if cur and cur in self.pack_store.names():
            try:
                tree.selection_set(cur)
            except tk.TclError:
                pass

    def _on_pack_list_click(self, event):
        iid = self.pack_list.identify_row(event.y)
        if not iid:
            return
        if self.pack_list.identify_column(event.x) == "#1":
            self._toggle_overlay_pack(iid)
            return "break"
        if self.pack_sel_var.get() != iid:
            self.pack_sel_var.set(iid)
            self._on_pack_selected()
            self._fill_pack_list()
        return None

    def _toggle_overlay_pack(self, name: str):
        if name in self._overlay_sel:
            self._overlay_sel.remove(name)
        else:
            self._overlay_sel.append(name)
        self._fill_pack_list()
        order = " → ".join(self._overlay_sel) or "（未勾选）"
        self._set_status(f"叠加勾选顺序：{order}")

    def _on_pack_selected(self):
        pack = self.pack_store.get(self.pack_sel_var.get())
        tree = self.pack_tree
        tree.delete(*tree.get_children())
        if pack is None:
            self.pack_title_var.set("还没有整合包 · 点「新建」或在主列表选中模组后保存为整合包")
            self._set_pack_desc("")
            self._update_pack_status()
            return
        self.pack_title_var.set(f"{pack.name} · {len(pack.members)} 个模组")
        self._set_pack_desc(pack.description or "（无描述）")
        by_name: dict[str, list[ModEntry]] = {}
        unloc_names: set[str] = set()
        for e in self.entries:
            if e.localized:
                by_name.setdefault(e.filename.lower(), []).append(e)
            else:
                unloc_names.add(e.filename.lower())
        folder: dict[str, Path] = {}
        if self.addons_dir:
            folder = packs.folder_files(
                packs.pack_folder_path(self.addons_dir, pack.name)
            )
        for m in pack.members:
            k = m.lower()
            es = by_name.get(k, [])
            if es:
                e = es[0]
                tree.insert(
                    "", "end",
                    values=("已启用" if e.enabled else "已禁用", e.display_name, e.filename,
                            "工坊" if e.workshop_id else "本地", e.workshop_id or "—"),
                    tags=() if e.enabled else ("disabled",),
                )
            elif k in folder:
                tree.insert("", "end",
                            values=("包文件夹", "（切换时从包文件夹复制）", m, "—", "—"),
                            tags=("workshop",))
            elif k in unloc_names:
                tree.insert("", "end",
                            values=("未本地化", "（在 addons\\workshop\\ 里）", m, "—", "—"),
                            tags=("workshop",))
            else:
                tree.insert("", "end",
                            values=("缺失", "（找不到这个 VPK）", m, "—", "—"),
                            tags=("missing",))
        self._update_pack_status()

    def _set_pack_desc(self, text: str):
        t = self.pack_desc_text
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("1.0", text)
        t.configure(state="disabled")

    def _update_pack_guide(self):
        n = len(self.sub_ids)
        sub_txt = f"（本机现在检测到 {n} 个 Steam 订阅）" if n else "（本机订阅数：0）"
        self.pack_guide_var.set(
            "① 本地化：addons 根 / addons\\disabled 里的是本地化；addons\\workshop\\*.vpk 是订阅下载的未本地化。\n"
            "② 建议用「本地化」的模组创建整合包（模组按 VPK 文件名匹配）；包里含未本地化模组时，保存会提示本地化方式，切换时会跳过它们。\n"
            f"③ 建好包后建议先在 Steam 取消全部订阅{sub_txt}（本工具不替你取消），再用「切换」或「叠加启用」。\n"
            "④ 叠加启用：在左侧列表的「叠」列勾选多个包（勾选顺序 = 生效顺序，同名模组先勾的生效），点「叠加启用」合并启用；"
            "取消勾选的包，其模组会被禁用（仍被其他勾选包覆盖的除外）。"
        )

    def _update_pack_status(self):
        self._update_pack_guide()
        names = [n for n in self.pack_store.active_packs if self.pack_store.get(n)]
        if not names:
            self.pack_status_var.set("当前：未激活整合包")
            return
        mode = self.pack_store.active_mode or packs.MODE_EXCLUSIVE
        plist = [self.pack_store.get(n) for n in names]
        info = packs.drift_info_multi(plist, mode, self.entries,
                                      addons_dir=self.addons_dir)
        label = " + ".join(names)
        mode_txt = "独占" if mode == packs.MODE_EXCLUSIVE else "叠加"
        if info.ok:
            self.pack_status_var.set(f"当前：{label}（{mode_txt}）· 状态一致")
        else:
            extra = (" · " + info.summary()) if info.summary() else ""
            self.pack_status_var.set(f"当前：{label}（{mode_txt}）· 已偏离{extra}")

    def _open_pack_editor(self, pack: Optional[packs.Pack] = None,
                          prefill: Optional[list[str]] = None, name: str = ""):
        dlg = PackEditor(self, pack, prefill, name)
        self.wait_window(dlg)
        if dlg.result is None:
            return
        old_name = pack.name if pack is not None else None
        if not self.pack_store.upsert(dlg.result, renamed_from=old_name):
            messagebox.showwarning("整合包", f"已存在同名整合包「{dlg.result.name}」")
            return
        if old_name and old_name in self._overlay_sel:
            self._overlay_sel = [dlg.result.name if n == old_name else n
                                 for n in self._overlay_sel]
        self._refresh_pack_views(select=dlg.result.name)
        self._set_status(f"已保存整合包「{dlg.result.name}」（{len(dlg.result.members)} 个模组）")
        member_keys = {m.lower() for m in dlg.result.members}
        unloc = [e for e in self.entries
                 if not e.localized and e.filename.lower() in member_keys]
        if unloc:
            self._localize_entries(unloc, pack_name=dlg.result.name)

    def _pack_new(self):
        self._open_pack_editor(None)

    def _pack_edit(self):
        pack = self.pack_store.get(self.pack_sel_var.get())
        if pack is None:
            self._set_status("先在整合包下拉里选择一个整合包")
            return
        self._open_pack_editor(pack)

    def _pack_from_enabled(self):
        prefill = [e.filename for e in self.entries if e.enabled]
        self._open_pack_editor(None, prefill=prefill)

    def _pack_from_selection(self):
        sel = self._selected_entries()
        if not sel:
            messagebox.showinfo("整合包", "先在「模组管理」列表里选中要放进整合包的模组")
            return
        prefill = [e.filename for e in sel]
        self._open_pack_editor(None, prefill=prefill)

    def _pack_delete(self):
        pack = self.pack_store.get(self.pack_sel_var.get())
        if pack is None:
            self._set_status("先在整合包下拉里选择一个整合包")
            return
        if not messagebox.askyesno(
            "删除整合包",
            f"删除整合包「{pack.name}」？\n只删清单定义，不会删除任何 VPK 文件。",
        ):
            return
        self.pack_store.remove(pack.name)
        self._refresh_pack_views()
        self._set_status(f"已删除整合包「{pack.name}」")

    def _pack_export(self):
        pack = self.pack_store.get(self.pack_sel_var.get())
        if pack is None:
            self._set_status("先在整合包下拉里选择一个整合包")
            return
        path = filedialog.asksaveasfilename(
            title="导出整合包定义",
            defaultextension=".l4d2pack.json",
            initialfile=f"{packs.safe_dir_name(pack.name)}.l4d2pack.json",
            filetypes=[("整合包定义 JSON", "*.json"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            packs.export_pack(pack, Path(path))
            self._set_status(f"已导出整合包：{path}")
        except OSError as exc:
            messagebox.showwarning("导出失败", str(exc))

    def _pack_import(self):
        path = filedialog.askopenfilename(
            title="导入整合包定义",
            filetypes=[("整合包定义 JSON", "*.json"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            pack = packs.import_pack(Path(path))
        except Exception as exc:  # noqa: BLE001
            messagebox.showwarning("导入失败", str(exc))
            return
        if self.pack_store.get(pack.name) is not None:
            if not messagebox.askyesno(
                "同名整合包",
                f"已存在名为「{pack.name}」的整合包。\n"
                "是 = 覆盖它；否 = 用新名字导入（自动加序号）",
            ):
                pack.name = self.pack_store.unique_name(pack.name)
        self.pack_store.upsert(pack)
        self._refresh_pack_views(select=pack.name)
        self._set_status(f"已导入整合包「{pack.name}」（{len(pack.members)} 个模组）")

    def _pack_archive(self):
        pack = self.pack_store.get(self.pack_sel_var.get())
        if pack is None:
            self._set_status("先在整合包下拉里选择一个整合包")
            return
        if not self.addons_dir:
            return
        dest = self.addons_dir / packs.ARCHIVE_SUBDIR / packs.archive_dir_name(pack.name)
        overwrite = True
        if dest.exists():
            overwrite = messagebox.askyesno(
                "归档到文件夹",
                f"目标文件夹已存在：\n{dest}\n\n"
                "是 = 覆盖同名文件；否 = 跳过已存在的文件",
            )
        result = packs.archive_pack(pack, self.entries, dest, overwrite=overwrite)
        if result.get("aborted"):
            miss = "、".join(result["missing"][:6])
            if len(result["missing"]) > 6:
                miss += f" 等 {len(result['missing'])} 个"
            self._set_status(
                f"归档取消：{len(result['missing'])} 个模组还不在本地（{miss}），先本地化再归档"
            )
            messagebox.showwarning(
                "归档未完成",
                f"有 {len(result['missing'])} 个模组不在本地（未本地化或已删除）：\n{miss}\n\n"
                "为了不把整合包拆成半包，这次没有写入任何文件。请先把这些模组本地化。",
            )
            return
        self._set_status(
            f"已归档到 {dest}：复制 {result['copied']} 个文件，"
            f"跳过 {len(result['skipped'])}，缺失 {len(result['missing'])}"
        )
        self.reload(fetch=False, keep_status=True)

    def _rescan_sync(self):
        if not self.addons_dir:
            return
        try:
            result = core.scan_addons(self.addons_dir)
            self._scan_done(result, False)
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"扫描失败：{exc}")

    def _pack_from_folder(self):
        if not self.addons_dir:
            return
        folder = filedialog.askdirectory(
            title="选择整合包文件夹（里面的 *.vpk 会拷进 addons\\disabled）",
        )
        if not folder:
            return
        src = Path(folder)
        try:
            vpks = sorted(
                p for p in src.iterdir()
                if p.is_file() and p.suffix.lower() == ".vpk"
            )
        except OSError as exc:
            messagebox.showwarning("载入失败", str(exc))
            return
        if not vpks:
            messagebox.showinfo("整合包", "这个文件夹里没有 .vpk 文件")
            return
        disabled = self.addons_dir / core.DISABLED_DIR_NAME
        try:
            disabled.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showwarning("载入失败", str(exc))
            return
        copied = 0
        skipped = 0
        names: list[str] = []
        try:
            images = [p for p in src.iterdir()
                      if p.is_file() and p.suffix.lower() in core.IMAGE_EXTS]
        except OSError:
            images = []
        for vpk in vpks:
            names.append(vpk.name)
            files = [vpk] + [img for img in images if img.stem.lower() == vpk.stem.lower()]
            for f in files:
                if (disabled / f.name).exists() or (self.addons_dir / f.name).exists():
                    skipped += 1
                    continue
                try:
                    shutil.copy2(str(f), str(disabled / f.name))
                    copied += 1
                except OSError:
                    skipped += 1
        self._rescan_sync()
        self._open_pack_editor(None, prefill=names, name=src.name)
        self._set_status(
            f"从文件夹载入：复制 {copied} 个文件，跳过 {skipped} 个同名文件"
        )

    def _localize_entries(self, entries: list[ModEntry], pack_name: Optional[str] = None):
        if not self.addons_dir:
            return
        targets = [e for e in entries if not e.localized]
        if not targets:
            return
        pn = pack_name if (pack_name and self.pack_store.get(pack_name)) else None
        if pn is None:
            cur = self.pack_sel_var.get()
            if cur and self.pack_store.get(cur):
                pn = cur
        if not pn:
            self._set_status("先选择一个整合包，才能本地化（复制到整合包文件夹）")
            return
        mode = self._ask_localize_dialog(targets, pn)
        if mode is None:
            return
        try:
            dest, copy = packs.localize_target(self.addons_dir, mode, pn)
        except ValueError as exc:
            self._set_status(str(exc))
            return
        results, undo_moves, undo_copies = core.localize_entries(
            targets, self.addons_dir, dest, copy=copy
        )
        if undo_moves or undo_copies:
            self.undo_stack.append({"moves": undo_moves, "copies": undo_copies})
        ok_results = [r for r in results if r.ok]
        fails = [r for r in results if not r.ok]
        self._pending_select_stems = {r.entry.stem.lower() for r in ok_results}
        mode_txt = {
            "move_root": "移动到 addons 根",
            "move_disabled": "移动到 addons\\disabled",
            "copy_root": "复制到 addons 根",
            "copy_pack": "复制到包文件夹",
        }.get(mode, mode)
        if fails:
            detail = "；".join(f"{r.entry.display_name}: {r.message}" for r in fails[:3])
            self._set_status(
                f"已本地化 {len(ok_results)} 个（{mode_txt}），失败 {len(fails)} 个：{detail}"
            )
        else:
            self._set_status(f"已本地化 {len(ok_results)} 个模组（{mode_txt}）")
        self.reload(fetch=False, keep_status=True)

    def _ask_localize_dialog(self, entries: list[ModEntry],
                             pack_name: Optional[str] = None) -> Optional[str]:
        top = tk.Toplevel(self)
        top.title("本地化模组")
        top.transient(self)
        top.grab_set()
        top.configure(bg=BG)
        top.resizable(False, False)
        s = self._s
        top.geometry(f"{int(560 * s)}x{int(420 * s)}")
        top.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - top.winfo_width()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - top.winfo_height()) // 2
        top.geometry(f"+{max(0, x)}+{max(0, y)}")
        wrap = int(510 * s)

        tk.Label(top, text=f"本地化 {len(entries)} 个模组", bg=BG, fg=TEXT,
                 font=FONT_TITLE, anchor="w").pack(fill="x", padx=16, pady=(14, 4))
        names = "、".join(e.filename for e in entries[:4])
        if len(entries) > 4:
            names += f" 等 {len(entries)} 个"
        tk.Label(top, text=f"来源：addons\\workshop\\（未本地化）\n{names}",
                 bg=BG, fg=TEXT, font=FONT_SMALL, justify="left", anchor="w",
                 wraplength=wrap).pack(fill="x", padx=16)
        tk.Label(top, text="建议：用本地化的模组创建整合包；取消全部 Steam 订阅后，本地副本仍然可用。",
                 bg=BG, fg=ACCENT_DARK, font=FONT_SMALL, justify="left", anchor="w",
                 wraplength=wrap).pack(fill="x", padx=16, pady=(4, 6))

        body = tk.Frame(top, bg=BG)
        body.pack(fill="both", expand=True, padx=16)
        # 本地化只有一种方式：复制到整合包文件夹（原文件保留在 addons\workshop）
        mode_var = tk.StringVar(value="copy_pack")
        if pack_name:
            label = (f"复制到整合包文件夹 addons\\packs\\"
                     f"{packs.archive_dir_name(pack_name)}\\（保留 workshop 原文件）")
        else:
            label = "复制到整合包文件夹（先在整合包页选择一个整合包）"
        rb = tk.Radiobutton(
            body, text=label, variable=mode_var, value="copy_pack", bg=BG, fg=TEXT,
            font=FONT_SMALL, activebackground=BG, selectcolor=CARD,
            anchor="w", justify="left", wraplength=wrap,
            state="normal" if pack_name else "disabled",
        )
        rb.pack(fill="x", pady=2)

        result: dict = {"mode": None}

        def ok():
            mode = mode_var.get()
            if mode == "copy_pack" and not pack_name:
                return
            result["mode"] = mode
            top.destroy()

        def cancel():
            top.destroy()

        btns = tk.Frame(top, bg=BG)
        btns.pack(fill="x", padx=16, pady=(6, 12))
        ttk.Button(btns, text="本地化", command=ok).pack(side="right")
        ttk.Button(btns, text="取消", command=cancel).pack(side="right", padx=(0, 6))
        top.bind("<Escape>", lambda _e: cancel())
        top.protocol("WM_DELETE_WINDOW", cancel)
        self.wait_window(top)
        return result["mode"]

    def _switch_selected_pack(self):
        name = self.pack_sel_var.get()
        if not name or self.pack_store.get(name) is None:
            self._set_status("先选择或新建一个整合包")
            return
        self._switch_to_pack(name)

    def _ask_switch_dialog(self, pack: packs.Pack) -> Optional[str]:
        folder = (packs.pack_folder_path(self.addons_dir, pack.name)
                  if self.addons_dir else None)
        excl = packs.plan_switch(pack, packs.MODE_EXCLUSIVE, self.entries,
                                 folder_dir=folder)
        over = packs.plan_overlay([pack], self.entries, self.addons_dir,
                                  previous=self._active_overlay_packs())
        top = tk.Toplevel(self)
        top.title("切换整合包")
        top.transient(self)
        top.grab_set()
        top.configure(bg=BG)
        top.resizable(False, False)
        s = self._s
        top.geometry(f"{int(540 * s)}x{int(430 * s)}")
        top.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - top.winfo_width()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - top.winfo_height()) // 2
        top.geometry(f"+{max(0, x)}+{max(0, y)}")

        wrap = int(490 * s)
        tk.Label(top, text=f"切换到整合包：{pack.name}", bg=BG, fg=TEXT,
                 font=FONT_TITLE, anchor="w").pack(fill="x", padx=16, pady=(14, 6))
        body = tk.Frame(top, bg=BG)
        body.pack(fill="both", expand=True, padx=16)

        summary = (f"包内模组 {len(pack.members)} 个：\n"
                   f"独占模式：将启用 {excl.enable_count} 个，禁用 {excl.disable_count} 个\n"
                   f"叠加模式：将启用 {over.enable_count} 个"
                   + (f"，禁用 {over.disable_count} 个（之前叠加、这次没勾的包模组）"
                      if over.disable_count else "，不禁用任何模组"))
        if excl.folder_copies:
            summary += f"\n其中 {len(excl.folder_copies)} 个模组会从包文件夹复制到 addons 根并启用"
        tk.Label(body, text=summary, bg=BG, fg=TEXT, font=FONT,
                 justify="left", anchor="w", wraplength=wrap).pack(fill="x", pady=(0, 8))

        parts: list[str] = []
        if excl.unlocalized:
            unloc = "、".join(excl.unlocalized[:6]) + ("…" if len(excl.unlocalized) > 6 else "")
            parts.append(f"未本地化 {len(excl.unlocalized)} 个模组（切换时跳过，先本地化再切）：{unloc}")
        if excl.missing:
            miss = "、".join(excl.missing[:6]) + ("…" if len(excl.missing) > 6 else "")
            parts.append(f"缺失 {len(excl.missing)} 个模组（切换时跳过）：{miss}")
        if excl.conflicts:
            conf = "、".join(excl.conflicts[:6]) + ("…" if len(excl.conflicts) > 6 else "")
            parts.append(f"重名冲突 {len(excl.conflicts)} 个（disabled 已有同名文件，未禁用）：{conf}")
        if parts:
            tk.Label(body, text="\n".join(parts), bg=BG, fg="#b91c1c", font=FONT_SMALL,
                     justify="left", anchor="w", wraplength=wrap).pack(fill="x", pady=(0, 4))

        if self.sub_ids:
            tk.Label(body,
                     text=f"提示：本机还检测到 {len(self.sub_ids)} 个 Steam 订阅，"
                          "建议先到 Steam 取消全部订阅后再切换（本工具不会替你取消）。",
                     bg=BG, fg="#b45309", font=FONT_SMALL, justify="left",
                     anchor="w", wraplength=wrap).pack(fill="x", pady=(0, 4))

        mode_var = tk.StringVar(value=packs.MODE_EXCLUSIVE)
        tk.Radiobutton(
            body, text="独占：只启用包内，其余全部禁用", variable=mode_var,
            value=packs.MODE_EXCLUSIVE, bg=BG, fg=TEXT, font=FONT,
            activebackground=BG, selectcolor=CARD, anchor="w", justify="left",
        ).pack(fill="x", pady=(4, 2))
        tk.Radiobutton(
            body, text="叠加：启用包内模组，其余保持原状（替换之前叠加的包）",
            variable=mode_var, value=packs.MODE_OVERLAY, bg=BG, fg=TEXT, font=FONT,
            activebackground=BG, selectcolor=CARD, anchor="w", justify="left",
            wraplength=wrap,
        ).pack(fill="x", pady=(0, 6))
        tk.Label(body, text="切换会移动/复制 vpk 和封面文件；整次切换记为一步，可在主界面用「撤销」还原。",
                 bg=BG, fg=MUTED, font=FONT_SMALL, justify="left", anchor="w",
                 wraplength=wrap).pack(fill="x")

        result: dict = {"mode": None}

        def ok():
            result["mode"] = mode_var.get()
            top.destroy()

        def cancel():
            top.destroy()

        btns = tk.Frame(top, bg=BG)
        btns.pack(fill="x", padx=16, pady=(6, 12))
        ttk.Button(btns, text="切换", command=ok).pack(side="right")
        ttk.Button(btns, text="取消", command=cancel).pack(side="right", padx=(0, 6))
        top.bind("<Escape>", lambda _e: cancel())
        top.protocol("WM_DELETE_WINDOW", cancel)
        self.wait_window(top)
        return result["mode"]

    def _active_overlay_packs(self) -> list[packs.Pack]:
        if self.pack_store.active_mode != packs.MODE_OVERLAY:
            return []
        out: list[packs.Pack] = []
        for n in self.pack_store.active_packs:
            p = self.pack_store.get(n)
            if p is not None:
                out.append(p)
        return out

    def _copy_files_to_root(self, files: list[Path]) -> tuple[list[Path], int]:
        copied: list[Path] = []
        failed = 0
        for f in files:
            if not f.is_file():
                failed += 1
                continue
            target = self.addons_dir / f.name
            if target.exists():
                continue
            try:
                shutil.copy2(str(f), str(target))
                copied.append(target)
            except OSError:
                failed += 1
        return copied, failed

    def _apply_move_plan(self, plan):
        """Copy pack-folder files to addons root, then run the moves; one undo step."""
        copied: list[Path] = []
        copy_fail = 0
        for src in plan.folder_copies:
            files = [src]
            try:
                for img in src.parent.iterdir():
                    if (img.is_file() and img.suffix.lower() in core.IMAGE_EXTS
                            and img.stem.lower() == src.stem.lower()):
                        files.append(img)
            except OSError:
                pass
            got, bad = self._copy_files_to_root(files)
            copied.extend(got)
            copy_fail += bad
        results, undo = core.move_entries(plan.plans, self.addons_dir)
        if undo or copied:
            self.undo_stack.append({"moves": undo, "copies": copied})
        return results, copy_fail

    def _switch_to_pack(self, name: str):
        pack = self.pack_store.get(name)
        if pack is None:
            self._set_status(f"整合包不存在：{name}")
            return
        if not self.addons_dir:
            return
        mode = self._ask_switch_dialog(pack)
        if mode is None:
            return
        if mode == packs.MODE_OVERLAY:
            plan = packs.plan_overlay([pack], self.entries, self.addons_dir,
                                      previous=self._active_overlay_packs())
            self._finish_overlay(plan, [pack.name])
            return
        folder = packs.pack_folder_path(self.addons_dir, pack.name)
        plan = packs.plan_switch(pack, mode, self.entries, folder_dir=folder)
        results, copy_fail = self._apply_move_plan(plan)
        fails = [r for r in results if not r.ok]
        self.pack_store.set_active(pack.name, mode)
        self._overlay_sel = []
        self._fill_pack_list()
        msg = (f"已切换到「{pack.name}」（独占）："
               f"启用 {plan.enable_count}、禁用 {plan.disable_count}")
        if plan.unlocalized:
            msg += f"、未本地化跳过 {len(plan.unlocalized)}"
        if plan.missing:
            msg += f"、缺失 {len(plan.missing)}"
        if plan.conflicts:
            msg += f"、重名冲突 {len(plan.conflicts)}"
        if fails:
            msg += f"、移动失败 {len(fails)}"
        if copy_fail:
            msg += f"、复制失败 {copy_fail}"
        self._set_status(msg)
        self.reload(fetch=False, keep_status=True)

    def _overlay_apply(self):
        names = [n for n in self._overlay_sel if self.pack_store.get(n)]
        if not names:
            self._set_status("先在左侧整合包列表的「叠」列勾选要叠加的包（可多选，勾选顺序 = 生效顺序）")
            return
        if not self.addons_dir:
            return
        sel = [self.pack_store.get(n) for n in names]
        plan = packs.plan_overlay(sel, self.entries, self.addons_dir,
                                  previous=self._active_overlay_packs())
        if not self._ask_overlay_dialog(plan):
            return
        self._finish_overlay(plan, names)

    def _finish_overlay(self, plan: packs.OverlayPlan, names: list[str]) -> None:
        results, copy_fail = self._apply_move_plan(plan)
        fails = [r for r in results if not r.ok]
        self.pack_store.set_active_many(names, packs.MODE_OVERLAY)
        self._overlay_sel = list(names)
        self._fill_pack_list()
        msg = (f"已叠加 {len(names)} 个整合包：{' + '.join(names)}"
               f"（启用 {plan.enable_count}、禁用 {plan.disable_count}）")
        if plan.duplicates:
            msg += f"、同名模组 {len(plan.duplicates)} 个（先勾的生效）"
        if plan.unlocalized:
            msg += f"、未本地化跳过 {len(plan.unlocalized)}"
        if plan.missing:
            msg += f"、缺失 {len(plan.missing)}"
        if plan.conflicts:
            msg += f"、重名冲突 {len(plan.conflicts)}"
        if fails:
            msg += f"、移动失败 {len(fails)}"
        if copy_fail:
            msg += f"、复制失败 {copy_fail}"
        self._set_status(msg)
        self._update_pack_status()
        self.reload(fetch=False, keep_status=True)

    def _ask_overlay_dialog(self, plan: packs.OverlayPlan) -> bool:
        top = tk.Toplevel(self)
        top.title("叠加启用")
        top.transient(self)
        top.grab_set()
        top.configure(bg=BG)
        top.resizable(False, False)
        s = self._s
        top.geometry(f"{int(580 * s)}x{int(340 * s)}")
        top.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - top.winfo_width()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - top.winfo_height()) // 2
        top.geometry(f"+{max(0, x)}+{max(0, y)}")
        wrap = int(530 * s)

        tk.Label(top, text=f"叠加 {len(plan.packs)} 个整合包：{' + '.join(plan.packs)}",
                 bg=BG, fg=TEXT, font=FONT_TITLE, anchor="w",
                 wraplength=wrap, justify="left").pack(fill="x", padx=16, pady=(14, 6))
        summary = (f"将启用 {plan.enable_count} 个模组"
                   + (f"（含包文件夹复制 {len(plan.folder_copies)} 个）"
                      if plan.folder_copies else "")
                   + f"\n将禁用 {plan.disable_count} 个模组（之前叠加、这次没勾的包模组）"
                   + "\n不在任何勾选包里的模组保持原状")
        tk.Label(top, text=summary, bg=BG, fg=TEXT, font=FONT, justify="left",
                 anchor="w", wraplength=wrap).pack(fill="x", padx=16)

        parts: list[str] = []
        if plan.duplicates:
            dup = "、".join(plan.duplicates[:6]) + ("…" if len(plan.duplicates) > 6 else "")
            parts.append(f"同名模组 {len(plan.duplicates)} 个（先勾的包生效，后勾的跳过）：{dup}")
        if plan.unlocalized:
            unloc = "、".join(plan.unlocalized[:6]) + ("…" if len(plan.unlocalized) > 6 else "")
            parts.append(f"未本地化 {len(plan.unlocalized)} 个（跳过，先本地化）：{unloc}")
        if plan.missing:
            miss = "、".join(plan.missing[:6]) + ("…" if len(plan.missing) > 6 else "")
            parts.append(f"缺失 {len(plan.missing)} 个（跳过）：{miss}")
        if plan.conflicts:
            conf = "、".join(plan.conflicts[:6]) + ("…" if len(plan.conflicts) > 6 else "")
            parts.append(f"重名冲突 {len(plan.conflicts)} 个（disabled 已有同名文件，未禁用）：{conf}")
        if parts:
            tk.Label(top, text="\n".join(parts), bg=BG, fg="#b91c1c", font=FONT_SMALL,
                     justify="left", anchor="w", wraplength=wrap).pack(fill="x", padx=16, pady=(6, 0))

        result = {"ok": False}

        def ok():
            result["ok"] = True
            top.destroy()

        def cancel():
            top.destroy()

        btns = tk.Frame(top, bg=BG)
        btns.pack(side="bottom", fill="x", padx=16, pady=(8, 12))
        ttk.Button(btns, text="叠加启用", command=ok).pack(side="right")
        ttk.Button(btns, text="取消", command=cancel).pack(side="right", padx=(0, 6))
        top.bind("<Escape>", lambda _e: cancel())
        top.protocol("WM_DELETE_WINDOW", cancel)
        self.wait_window(top)
        return result["ok"]

    # ------------------------------------------------------------- closing
    def _on_close(self):
        try:
            self.destroy()
        except tk.TclError:
            pass


class PackEditor(tk.Toplevel):
    """Modal editor for a pack's name, description and members."""

    def __init__(self, app: App, pack: Optional[packs.Pack] = None,
                 prefill: Optional[list[str]] = None, default_name: str = ""):
        super().__init__(app)
        self.app = app
        self.pack = pack
        self.result: Optional[packs.Pack] = None
        s = app._s
        self.title("编辑整合包" if pack else "新建整合包")
        self.transient(app)
        self.configure(bg=BG)
        self.geometry(f"{int(900 * s)}x{int(620 * s)}")
        self.minsize(int(760 * s), int(500 * s))

        top = ttk.Frame(self)
        top.pack(fill="x", padx=14, pady=(12, 6))
        ttk.Label(top, text="名称").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar(value=(pack.name if pack else default_name))
        name_entry = ttk.Entry(top, textvariable=self.name_var)
        name_entry.grid(row=0, column=1, sticky="ew", padx=(8, 12))
        ttk.Label(top, text="描述").grid(row=0, column=2, sticky="w")
        self.desc_var = tk.StringVar(value=(pack.description if pack else ""))
        desc_entry = ttk.Entry(top, textvariable=self.desc_var)
        desc_entry.grid(row=0, column=3, sticky="ew", padx=(8, 0))
        top.columnconfigure(1, weight=1)
        top.columnconfigure(3, weight=2)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=14, pady=(0, 4))
        ttk.Label(bar, text="搜索").pack(side="left")
        self.search_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.search_var, width=28).pack(side="left", padx=(6, 10))
        self.search_var.trace_add("write", lambda *_: self._fill())
        ttk.Button(bar, text="全选", command=self._check_all).pack(side="left", padx=2)
        ttk.Button(bar, text="清空", command=self._clear_all).pack(side="left", padx=2)
        self.count_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.count_var, style="Muted.TLabel").pack(side="right")
        ttk.Label(self,
                  text="建议用「本地化」模组建包；"
                       "保存时会把所有未本地化模组统一用本地化方式窗处理。点「选」列或按空格切换模组资格。",
                  style="Muted.TLabel").pack(fill="x", padx=14)

        btns = ttk.Frame(self)
        btns.pack(side="bottom", fill="x", padx=14, pady=(6, 12))
        ttk.Button(btns, text="保存", command=self._save).pack(side="right")
        ttk.Button(btns, text="取消", command=self._cancel).pack(side="right", padx=(0, 6))

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=14, pady=(4, 8))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        cols = ("check", "state", "name", "filename", "source")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse")
        heads = {"check": "选", "state": "状态", "name": "名称",
                 "filename": "文件名", "source": "来源"}
        widths = {"check": 36, "state": 62, "name": 300, "filename": 300, "source": 54}
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=int(widths[c] * s),
                             anchor="center" if c in ("check", "state", "source") else "w",
                             stretch=(c in ("name", "filename")))
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.tag_configure("disabled", foreground="#9ca3af")
        self.tree.tag_configure("missing", foreground="#b91c1c")
        self.tree.tag_configure("workshop", foreground="#b45309")
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<space>", self._on_space)
        self.tree.bind("<Double-1>", self._on_double)

        # one row per filename; prefer the localized entry over a workshop copy
        unique: dict[str, ModEntry] = {}
        for e in app.entries:
            key = e.filename.lower()
            old = unique.get(key)
            if old is None or (e.localized and not old.localized):
                unique[key] = e
        self._entries = list(unique.values())
        self._by_key = {e.filename.lower(): e for e in self._entries}
        initial = prefill if prefill is not None else (pack.members if pack else [])
        self.checked: set[str] = set()
        self._missing_map: dict[str, str] = {}
        for m in initial:
            k = str(m).strip().lower()
            if not k:
                continue
            self.checked.add(k)
            if k not in self._by_key and k not in self._missing_map:
                self._missing_map[k] = str(m).strip()
        if pack is not None:
            for m in pack.members:
                k = m.lower()
                if k not in self._by_key and k not in self._missing_map:
                    self._missing_map[k] = m
                if k not in self.checked:
                    self.checked.add(k)
        self._fill()
        self.update_idletasks()
        x = app.winfo_rootx() + (app.winfo_width() - self.winfo_width()) // 2
        y = app.winfo_rooty() + (app.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        name_entry.focus_set()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.grab_set()

    def _fill(self):
        q = self.search_var.get().strip().lower()
        tree = self.tree
        tree.delete(*tree.get_children())
        for e in self._entries:
            k = e.filename.lower()
            hay = f"{e.display_name} {e.filename} {e.workshop_id or ''} {e.display_author}".lower()
            if q and q not in hay:
                continue
            if not e.localized:
                state, row_tag = "未本地化", ("workshop",)
            elif e.enabled:
                state, row_tag = "已启用", ()
            else:
                state, row_tag = "已禁用", ("disabled",)
            tree.insert("", "end", iid="e:" + k, values=(
                "●" if k in self.checked else "○",
                state,
                e.display_name, e.filename,
                "工坊" if e.workshop_id else "本地",
            ), tags=row_tag)
        for k, m in self._missing_map.items():
            if q and q not in m.lower():
                continue
            tree.insert("", "end", iid="m:" + k, values=(
                "●" if k in self.checked else "○", "缺失",
                "（找不到这个 VPK）", m, "—",
            ), tags=("missing",))
        self.count_var.set(f"已选 {len(self.checked)} 个模组")

    def _toggle(self, iid: str):
        k = iid.split(":", 1)[1] if ":" in iid else iid
        if k in self.checked:
            self.checked.discard(k)
        else:
            self.checked.add(k)
        try:
            vals = list(self.tree.item(iid, "values"))
            if vals:
                vals[0] = "●" if k in self.checked else "○"
                self.tree.item(iid, values=vals)
        except tk.TclError:
            pass
        self.count_var.set(f"已选 {len(self.checked)} 个模组")

    def _on_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if col == "#1":
            self._toggle(iid)
            return "break"

    def _on_double(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            self._toggle(iid)
        return "break"

    def _on_space(self, _event=None):
        sel = self.tree.selection()
        if sel:
            self._toggle(sel[0])
        return "break"

    def _check_all(self):
        self.checked = set(self._by_key) | set(self._missing_map)
        self._fill()

    def _clear_all(self):
        self.checked = set()
        self._fill()

    def _save(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("整合包", "整合包名称不能为空", parent=self)
            return
        existing = self.app.pack_store.get(name)
        if existing is not None and (self.pack is None or existing is not self.pack):
            messagebox.showwarning("整合包", f"已存在同名整合包「{name}」", parent=self)
            return
        members: list[str] = []
        for k in sorted(self.checked):
            if k in self._by_key:
                members.append(self._by_key[k].filename)
            elif k in self._missing_map:
                members.append(self._missing_map[k])
        self.result = packs.Pack(
            name=name,
            description=self.desc_var.get().strip(),
            members=packs.dedupe_members(members),
        )
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:  # noqa: BLE001
                pass
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
