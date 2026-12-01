from __future__ import annotations

import base64
import json
import queue
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from datetime import datetime
from tkinter import filedialog
from tkinter import ttk
from typing import Any

from app.lcu.assets import champion_icon_path, find_champion_icons_dir
from app.lcu.client import LcuClient
from app.lcu.matches import extract_games, normalize_game
from app.lcu.ranks import rank_summaries, record as rank_record
from app.lcu.discovery import LcuDiscoveryError, find_lockfile
from app.aramkit import AramKitClient
from app.ui.aramkit import AramKitPopup


class LolDesktopApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("LoL 桌面助手")
        self.geometry("1160x740")
        self.minsize(860, 560)

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._live_results = queue.Queue()
        self._live_request_id = 0
        self._live_timeout_after = None
        self._icon_pool = ThreadPoolExecutor(max_workers=4)
        self._client: LcuClient | None = None
        self._match_images: list[tk.PhotoImage] = []
        self._detail_images: list[tk.PhotoImage] = []
        self._champion_icon_cache: dict[int, tk.PhotoImage | None] = {}
        self._champion_icon_sources: set[str] = set()
        self._current_lockfile_path: str | None = None
        self._current_puuid = ""
        self._account_puuid = ""
        self._home_summoner: dict[str, Any] | None = None
        self._home_ranked: Any = None
        self._match_rows: dict[str, dict[str, Any]] = {}
        self._detail_rows: dict[str, dict[str, Any]] = {}
        self._detail_request_id = 0
        self._history_request_id = 0
        self._player_request_id = 0
        self._live_polling = False
        self._live_signature = ""
        self._live_popup: tk.Toplevel | None = None
        self._champion_names: dict[int, str] = {}
        self._champion_aliases: dict[int, str] = {}
        self._aramkit_client = AramKitClient()
        self._aramkit_popup: AramKitPopup | None = None
        self._aramkit_key: tuple | None = None
        self._latest_live_context: dict | None = None
        self._live_poll_busy = False
        self._manual_hero_pending = False
        self._live_poll_after = None

        self._build_style()
        self._build_layout()
        self.after(100, self._drain_queue)
        self.after(100, self._drain_live_results)
        self.after(250, lambda: self.refresh_all("connect"))

    def _build_style(self) -> None:
        canvas, paper, ink = "#f2f5f5", "#ffffff", "#193634"
        accent, rail, muted = "#106e64", "#123633", "#536b69"
        font = "Microsoft YaHei UI"
        self.configure(bg=canvas)
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=(font, 10), foreground=ink)
        style.configure("TFrame", background=canvas)
        style.configure("Panel.TFrame", background=paper, relief="flat")
        style.configure("TLabel", background=canvas, foreground=ink)
        style.configure("Muted.TLabel", background=canvas, foreground=muted, font=(font, 9))
        style.configure("Title.TLabel", background=canvas, font=(font, 19, "bold"))
        style.configure("PanelTitle.TLabel", background=paper, font=(font, 11, "bold"))
        style.configure("PanelText.TLabel", background=paper, foreground=muted)
        style.configure("Metric.TLabel", background=paper, font=("Segoe UI", 19, "bold"))
        style.configure("Win.Metric.TLabel", foreground=accent)
        style.configure("Loss.Metric.TLabel", foreground="#974f48")
        style.configure("Profile.TFrame", background="#194944")
        style.configure("Profile.TLabel", background="#194944", foreground="#c0ded3", font=(font, 9))
        style.configure("Name.Profile.TLabel", foreground=paper, font=(font, 17, "bold"))
        style.configure("Section.TLabel", font=(font, 11, "bold"))
        style.configure("TButton", background=paper, bordercolor="#c6d4d2", lightcolor=paper,
                        darkcolor=paper, padding=(10, 5), relief="flat")
        style.map("TButton", background=[("active", "#e2efec")], foreground=[("disabled", "#687a78")])
        style.configure("TEntry", padding=(8, 6), fieldbackground=paper, bordercolor="#b7cac5")
        style.map("TEntry", bordercolor=[("focus", accent)])
        style.configure("TCheckbutton", background=canvas, font=(font, 9))
        style.configure("Treeview", background=paper, fieldbackground=paper, borderwidth=0,
                        rowheight=42, font=(font, 10))
        style.configure("Treeview.Heading", font=(font, 9, "bold"))
        style.configure("Accent.TButton", background=accent, foreground=paper, bordercolor=accent,
                        font=(font, 10, "bold"), padding=(14, 7))
        style.map("Accent.TButton", background=[("disabled", "#dce5e3"), ("active", "#09594e")],
                  foreground=[("disabled", muted), ("!disabled", paper)])
        style.configure("Rail.TFrame", background=rail)
        style.configure("Brand.TLabel", background=rail, foreground="#f1e1ae", font=(font, 14, "bold"))
        style.configure("Nav.TRadiobutton", background=rail, foreground="#e0ede9",
                        font=(font, 10), padding=(14, 11), anchor="w")
        style.layout("Nav.TRadiobutton", [("Radiobutton.padding", {"sticky": "nswe", "children": [
            ("Radiobutton.focus", {"sticky": "nswe", "children": [
                ("Radiobutton.label", {"sticky": "w"})]})]})])
        style.map("Nav.TRadiobutton", background=[("selected", "#22675d"), ("active", "#194a44")],
                  foreground=[("selected", "white")])
        style.layout("Pages.TNotebook.Tab", [])
        style.configure("Pages.TNotebook", tabmargins=0, borderwidth=0)
        style.configure("Treeview.Heading", padding=(5, 7), background="#e2ece9", relief="flat")
        style.map("Treeview", background=[("selected", "#165e54")], foreground=[("selected", "white")])

    def _build_layout(self) -> None:
        rail = ttk.Frame(self, style="Rail.TFrame", padding=(10, 20))
        rail.pack(side="left", fill="y")
        ttk.Label(rail, text="LoL 桌面助手", style="Brand.TLabel").pack(anchor="w", padx=10, pady=(0, 24))
        body = ttk.Frame(self, padding=(18, 16))
        body.pack(side="left", fill="both", expand=True)
        header = ttk.Frame(body)
        header.pack(fill="x", pady=(0, 12))
        self.page_title = tk.StringVar(value="账号详情")
        ttk.Label(header, textvariable=self.page_title, style="Title.TLabel").pack(side="left")
        self.connect_button = ttk.Button(header, text="连接客户端", style="Accent.TButton",
                                         command=lambda: self.refresh_all("connect"))
        self.connect_button.pack(side="right")
        self.refresh_button = ttk.Button(header, text="刷新数据", state="disabled",
                                         command=lambda: self.refresh_all("refresh"))
        self.refresh_button.pack(side="right", padx=8)
        self.status_var = tk.StringVar(value="等待连接")
        ttk.Label(body, textvariable=self.status_var, style="Muted.TLabel", wraplength=610).pack(
            side="bottom", fill="x", pady=(10, 0))
        self.notebook = ttk.Notebook(body, style="Pages.TNotebook", takefocus=False)
        self.notebook.pack(fill="both", expand=True)
        self.account_view = self._account_tab(self.notebook, "账号详情")
        self.match_view = self._matches_tab(self.notebook, "近期对局")
        self.detail_view = self._detail_tab(self.notebook, "对局详情")

        guide = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(guide, text="英雄攻略")
        self.guide_champion = tk.StringVar(value="等待选择英雄")
        self.guide_queue = tk.StringVar(value="进入选人或对局后，这里会显示当前英雄的攻略入口。")
        card = self._panel(guide, "当前英雄")
        card.pack(fill="x")
        ttk.Label(card, textvariable=self.guide_champion, style="Metric.TLabel").grid(
            row=1, column=0, sticky="w", padx=14)
        ttk.Label(card, textvariable=self.guide_queue, style="PanelText.TLabel").grid(
            row=2, column=0, sticky="w", padx=14, pady=(4, 14))
        actions = ttk.Frame(guide)
        actions.pack(fill="x", pady=14)
        self.opgg_url = ""
        self.opgg_button = ttk.Button(actions, text="打开 OP.GG 英雄攻略 ↗", state="disabled",
                                      command=lambda: webbrowser.open(self.opgg_url))
        self.opgg_button.pack(side="left")
        ttk.Button(actions, text="海克斯攻略", command=self._open_aramkit).pack(side="left", padx=8)

        settings = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(settings, text="连接与诊断")
        settings.columnconfigure(0, weight=1)
        settings.rowconfigure(2, weight=1)
        connection = self._panel(settings, "客户端连接")
        connection.grid(row=0, column=0, sticky="ew")
        self.connection_text = ttk.Label(connection, text="未连接", style="PanelText.TLabel", wraplength=590)
        self.connection_text.grid(row=1, column=0, sticky="w", padx=14)
        path = ttk.Frame(connection, padding=10)
        path.grid(row=2, column=0, sticky="ew", padx=4, pady=8)
        ttk.Label(path, text="lockfile").pack(side="left")
        self.lockfile_var = tk.StringVar()
        self.lockfile_entry = ttk.Entry(path, textvariable=self.lockfile_var)
        self.lockfile_entry.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(path, text="选择文件", command=self._choose_lockfile).pack(side="right")
        self.summary_text = ttk.Label(settings, text="未读取当前账号", style="Muted.TLabel", wraplength=580)
        self.summary_text.grid(row=1, column=0, sticky="w", pady=10)
        identity = ttk.Frame(settings)
        identity.grid(row=3, column=0, sticky="w", pady=(8, 0))
        for label, key in (("所查账号头像 ID", "profile_icon"), ("PUUID", "puuid")):
            ttk.Label(identity, text=label, style="Muted.TLabel").pack(side="left", padx=(0, 6))
            ttk.Label(identity, textvariable=self.account_metric_vars[key], style="Muted.TLabel").pack(side="left", padx=(0, 14))
        diagnostics = ttk.Notebook(settings)
        diagnostics.grid(row=2, column=0, sticky="nsew")
        self.gameflow_view = self._json_tab(diagnostics, "游戏流程")
        self.raw_view = self._json_tab(diagnostics, "原始摘要")

        self.nav_page = tk.StringVar()
        for page in (self.account_view, self.match_view, self.detail_view, guide, settings):
            ttk.Radiobutton(rail, text=self.notebook.tab(page, "text"), value=str(page),
                            variable=self.nav_page, style="Nav.TRadiobutton",
                            command=lambda page=page: self.notebook.select(page)).pack(fill="x", pady=1)
        ttk.Button(rail, text="我的账号", command=self._show_home_account).pack(side="bottom", fill="x")
        self.notebook.bind("<<NotebookTabChanged>>", self._sync_navigation)
        self.bind("<Control-f>", self._focus_player_search)
        self._sync_navigation()

    def _sync_navigation(self, _event=None) -> None:
        page = self.notebook.select()
        self.nav_page.set(page)
        self.page_title.set(self.notebook.tab(page, "text"))

    def _focus_player_search(self, _event=None) -> str:
        self.notebook.select(self.account_view)
        self.player_search_entry.focus_set()
        self.player_search_entry.selection_range(0, "end")
        return "break"

    def _panel(self, parent: ttk.Frame, title: str) -> ttk.Frame:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=title, style="PanelTitle.TLabel").grid(row=0, column=0, sticky="w", padx=14, pady=12)
        return frame

    def _json_tab(self, notebook: ttk.Notebook, title: str) -> tk.Text:
        frame = ttk.Frame(notebook, padding=0)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        text = tk.Text(
            frame,
            wrap="word",
            borderwidth=0,
            padx=14,
            pady=14,
            bg="#ffffff",
            fg="#111827",
            insertbackground="#111827",
            font=("Consolas", 10),
        )
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        text.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        notebook.add(frame, text=title)
        return text

    def _account_tab(self, notebook: ttk.Notebook, title: str) -> ttk.Frame:
        frame = ttk.Frame(notebook, padding=14)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(3, weight=1)
        overview = ttk.Frame(frame, style="Profile.TFrame", padding=(16, 12))
        overview.grid(row=0, column=0, columnspan=2, sticky="ew")
        overview.columnconfigure(1, weight=1)

        self.account_metric_vars = {
            "riot_id": tk.StringVar(value="-"),
            "level": tk.StringVar(value="-"),
            "profile_icon": tk.StringVar(value="-"),
            "puuid": tk.StringVar(value="-"),
        }
        # The level badge stays vector-sharp when Windows scales the surrounding UI.
        badge = tk.Canvas(overview, width=60, height=64, background="#194944",
                          highlightthickness=0, takefocus=False)
        badge.grid(row=0, column=0, rowspan=2, padx=(0, 14))
        badge.create_polygon(30, 2, 56, 12, 52, 44, 30, 61, 8, 44, 4, 12,
                             fill="#245850", outline="#ceb77a", width=2)
        badge.create_text(30, 21, text="等级", fill="#e4d4a5", font=("Microsoft YaHei UI", 8))
        level = self.account_metric_vars["level"]
        badge_number = badge.create_text(30, 39, text=level.get(), fill="white", font=("Segoe UI", 13, "bold"))
        level.trace_add("write", lambda *_: badge.itemconfigure(badge_number, text=level.get()))
        ttk.Label(overview, text="召唤师  /  Riot ID", style="Profile.TLabel").grid(row=0, column=1, sticky="sw")
        ttk.Label(overview, textvariable=self.account_metric_vars["riot_id"], style="Name.Profile.TLabel",
                  width=1).grid(row=1, column=1, sticky="new")
        self.account_matches_button = ttk.Button(overview, text="近期对局  →",
                                                command=self._show_account_matches, state="disabled")
        self.account_matches_button.grid(row=0, column=2, rowspan=2, sticky="e")
        search = ttk.Frame(frame, padding=(0, 12, 0, 0))
        search.grid(row=1, column=0, columnspan=2, sticky="ew")
        search.columnconfigure(1, weight=1)
        ttk.Label(search, text="玩家名#编号").grid(row=0, column=0, padx=(0, 10))
        self.player_search_var = tk.StringVar()
        self.player_search_entry = ttk.Entry(search, textvariable=self.player_search_var)
        self.player_search_entry.grid(row=0, column=1, sticky="ew")
        self.player_search_entry.bind("<Return>", self._search_player)
        ttk.Button(search, text="查询战绩", style="Accent.TButton", command=self._search_player).grid(
            row=0, column=2, padx=(8, 0))
        self.enhanced_history_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(search, text="增强战绩查询（国服）", variable=self.enhanced_history_var).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(search, text="Ctrl+F 搜索", style="Muted.TLabel").grid(row=1, column=2, sticky="e")
        ttk.Label(frame, text="排位最高记录 · 点击查看赛季明细", style="Section.TLabel").grid(row=2, column=0, sticky="w", pady=(8, 6))

        columns = ("queue", "tier", "lp", "record", "win_rate")
        self.rank_tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        self.rank_tree.bind("<ButtonRelease-1>", self._open_rank_history)
        self.rank_tree.bind("<Return>", self._open_rank_history)
        headings = {
            "queue": "队列",
            "tier": "最高段位（已知记录）",
            "lp": "记录范围",
            "record": "本赛季胜 / 负",
            "win_rate": "本赛季胜率",
        }
        widths = {
            "queue": 140,
            "tier": 180,
            "lp": 120,
            "record": 130,
            "win_rate": 100,
        }
        for column in columns:
            self.rank_tree.heading(column, text=headings[column], anchor="w")
            self.rank_tree.column(column, width=widths[column], minwidth=widths[column], anchor="w")

        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.rank_tree.yview)
        self.rank_tree.configure(yscrollcommand=scrollbar.set)
        self.rank_tree.grid(row=3, column=0, sticky="nsew")
        scrollbar.grid(row=3, column=1, sticky="ns")
        self.rank_tree.tag_configure("alternate", background="#f4f8f6")
        self.account_status_var = tk.StringVar(value="连接客户端后显示排位表现")
        account_status = ttk.Label(frame, textvariable=self.account_status_var, style="Muted.TLabel", wraplength=580)
        account_status.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        frame.bind("<Configure>", lambda event: account_status.configure(wraplength=max(240, event.width - 40)))

        notebook.add(frame, text=title)
        return frame

    def _matches_tab(self, notebook: ttk.Notebook, title: str) -> ttk.Frame:
        frame = ttk.Frame(notebook, padding=14)
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)

        metrics = ttk.Frame(frame)
        metrics.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        for column in range(5):
            metrics.columnconfigure(column, weight=1, uniform="stat")

        self.match_metric_vars = {
            "total": tk.StringVar(value="0"),
            "win_rate": tk.StringVar(value="-"),
            "wins": tk.StringVar(value="0"),
            "losses": tk.StringVar(value="0"),
            "avg_kda": tk.StringVar(value="-"),
        }
        metric_labels = [
            ("对局", "total"),
            ("胜率", "win_rate"),
            ("胜场", "wins"),
            ("负场", "losses"),
            ("平均 KDA", "avg_kda"),
        ]
        for column, (label, key) in enumerate(metric_labels):
            tile = ttk.Frame(metrics, style="Panel.TFrame", padding=(10, 8))
            tile.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 4, 0))
            ttk.Label(tile, text=label, style="PanelText.TLabel").pack(anchor="w")
            value_style = {"wins": "Win.Metric.TLabel", "losses": "Loss.Metric.TLabel"}.get(key, "Metric.TLabel")
            ttk.Label(tile, textvariable=self.match_metric_vars[key], style=value_style).pack(anchor="w")

        table_frame = ttk.Frame(frame)
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        columns = ("result", "kda", "ratio", "queue", "duration", "created", "game_id")
        self.match_tree = ttk.Treeview(table_frame, columns=columns, show=("tree", "headings"), selectmode="browse")
        self.match_tree.heading("#0", text="英雄")
        self.match_tree.column("#0", width=76, minwidth=76, anchor="center", stretch=False)
        headings = {
            "result": "结果",
            "kda": "K / D / A",
            "ratio": "KDA",
            "queue": "对战类型",
            "duration": "时长",
            "created": "时间",
            "game_id": "Game ID",
        }
        widths = {
            "result": 70,
            "kda": 110,
            "ratio": 70,
            "queue": 130,
            "duration": 80,
            "created": 150,
            "game_id": 130,
        }
        for column in columns:
            self.match_tree.heading(column, text=headings[column], anchor="w")
            self.match_tree.column(column, width=widths[column], minwidth=widths[column], anchor="w")

        self.match_tree.tag_configure("win", background="#eaf6f0", foreground="#14532d")
        self.match_tree.tag_configure("loss", background="#fcf0ed", foreground="#7f1d1d")
        self.match_tree.tag_configure("unknown", background="#ffffff", foreground="#374151")

        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.match_tree.yview)
        self.match_tree.configure(yscrollcommand=scrollbar.set)
        self.match_tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(table_frame, orient="horizontal", command=self.match_tree.xview)
        horizontal.grid(row=2, column=0, sticky="ew")
        self.match_tree.configure(xscrollcommand=horizontal.set)
        self.match_tree.bind("<ButtonRelease-1>", self._open_clicked_match)
        self.match_tree.bind("<Return>", self._on_match_selected)

        self.match_status_var = tk.StringVar(value="连接客户端后显示近期对局")
        match_status = ttk.Label(frame, textvariable=self.match_status_var, style="Muted.TLabel",
                                 wraplength=800, justify="left")
        frame.bind("<Configure>", lambda event: match_status.configure(wraplength=max(200, event.width - 40)))
        match_status.grid(
            row=2,
            column=0,
            sticky="w",
            pady=(10, 0),
        )

        notebook.add(frame, text=title)
        return frame

    def _detail_tab(self, notebook: ttk.Notebook, title: str) -> ttk.Frame:
        frame = ttk.Frame(notebook, padding=14)
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)

        self.detail_summary_var = tk.StringVar(value="选择一场对局查看详情")
        detail_header = ttk.Frame(frame, style="Panel.TFrame", padding=(12, 9))
        detail_header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        detail_header.columnconfigure(0, weight=1)
        summary = ttk.Label(detail_header, wraplength=460, textvariable=self.detail_summary_var, style="PanelTitle.TLabel")
        summary.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        summary.bind("<Configure>", lambda event: summary.configure(wraplength=max(160, event.width - 6)))

        columns = ("team", "result", "summoner", "kda", "damage", "gold", "cs")
        ttk.Button(detail_header, text="← 返回近期对局", command=lambda: self.notebook.select(self.match_view)).grid(
            row=0, column=1, sticky="e")
        self.detail_tree = ttk.Treeview(frame, columns=columns, show=("tree", "headings"), selectmode="browse")
        self.detail_tree.heading("#0", text="英雄")
        self.detail_tree.column("#0", width=82, minwidth=82, anchor="center", stretch=False)
        headings = {
            "team": "队伍",
            "result": "结果",
            "summoner": "召唤师 ID",
            "kda": "K / D / A",
            "damage": "伤害",
            "gold": "金币",
            "cs": "补刀",
        }
        widths = {
            "team": 70,
            "result": 70,
            "summoner": 220,
            "kda": 100,
            "damage": 90,
            "gold": 90,
            "cs": 70,
        }
        for column in columns:
            self.detail_tree.heading(column, text=headings[column], anchor="w")
            self.detail_tree.column(column, width=widths[column], minwidth=widths[column], anchor="w")

        self.detail_tree.tag_configure("win", background="#eaf6f0", foreground="#14532d")
        self.detail_tree.tag_configure("loss", background="#fcf0ed", foreground="#7f1d1d")

        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.detail_tree.yview)
        self.detail_tree.configure(yscrollcommand=scrollbar.set)
        self.detail_tree.grid(row=1, column=0, sticky="nsew")
        scrollbar.grid(row=1, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=self.detail_tree.xview)
        horizontal.grid(row=2, column=0, sticky="ew")
        self.detail_tree.configure(xscrollcommand=horizontal.set)
        self.detail_tree.bind("<Double-1>", self._on_detail_player_clicked)
        self.detail_tree.bind("<Return>", self._on_detail_player_clicked)

        notebook.add(frame, text=title)
        return frame

    def refresh_all(self, action: str = "connect") -> None:
        if getattr(self, "_connection_loading", False):
            return
        if getattr(self, "_reconnect_timer", None) is not None:
            self.after_cancel(self._reconnect_timer)
            self._reconnect_timer = None
        self._player_request_id += 1
        self._set_loading_state(True)
        if action == "refresh":
            self.status_var.set("正在刷新账号，战绩将在后台加载…")
        else:
            self.status_var.set("正在连接客户端，战绩将在后台加载…")
        custom_lockfile = self.lockfile_var.get().strip() or None
        thread = threading.Thread(target=self._load_lcu_data,
                                  args=(custom_lockfile, self.enhanced_history_var.get()), daemon=True)
        thread.start()

    def _choose_lockfile(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 League Client lockfile",
            filetypes=[("Lockfile", "lockfile"), ("All files", "*.*")],
        )
        if path:
            self.lockfile_var.set(path)

    def _load_lcu_data(self, custom_lockfile: str | None = None, enhanced: bool = False) -> None:
        try:
            credentials = find_lockfile(custom_lockfile)
            client = LcuClient(credentials)
            summoner = client.current_summoner()
            puuid = summoner.get("puuid") or summoner.get("puuid".upper())
            self._queue.put(("connected", {"client": client, "puuid": puuid or ""}))

            ranked = _safe_lcu_call(lambda: client.ranked_stats(puuid)) if puuid else {"error": "缺少 PUUID"}
            gameflow = _safe_lcu_call(client.gameflow_session)
            champion_summary = _safe_lcu_call(client.champion_summary)

            self._queue.put(
                (
                    "success",
                    {
                        "client": client,
                        "connection": client.connection_info(),
                        "summoner": summoner,
                        "ranked": ranked,
                        "matches": {"pending": True},
                        "enhanced": enhanced,
                        "gameflow": gameflow,
                        "champion_summary": champion_summary,
                    },
                )
            )
        except (LcuDiscoveryError, Exception) as exc:
            self._queue.put(("error", exc))

    def _drain_queue(self) -> None:
        try:
            while True:
                event, payload = self._queue.get_nowait()
                if event == "success":
                    self._render_success(payload)
                elif event == "connected":
                    self._client = payload["client"]
                    self._current_puuid = payload["puuid"]
                    self._start_live_polling()
                elif event == "live_context":
                    self._handle_live_result(payload)
                elif event == "icon":
                    self._render_loaded_icon(payload)
                elif event == "detail":
                    self._render_detail(payload)
                elif event == "privacy":
                    self._render_player_privacy(payload)
                elif event == "player":
                    self._render_player(payload)
                elif event == "live":
                    self._render_live_popup(payload)
                else:
                    self._render_error(payload)
        except queue.Empty:
            pass
        except Exception as exc:
            self.status_var.set(f"界面更新失败（{type(exc).__name__}），后续更新将继续。")
        finally:
            self.after(100, self._drain_queue)

    def _drain_live_results(self) -> None:
        try:
            while True:
                payload = self._live_results.get_nowait()
                if payload["request_id"] != self._live_request_id:
                    continue
                if self._live_timeout_after is not None:
                    self.after_cancel(self._live_timeout_after)
                    self._live_timeout_after = None
                try:
                    self._handle_live_result(payload)
                except Exception as exc:
                    self._manual_hero_pending = False
                    self._set_hero_detection_status(f"同步英雄失败（{type(exc).__name__}），请再次检测。")
                finally:
                    # A queued manual request may already have started a new worker.
                    if payload["request_id"] == self._live_request_id:
                        self._live_poll_busy = False
        except queue.Empty:
            pass
        finally:
            self.after(100, self._drain_live_results)

    def _render_success(self, data: dict[str, Any]) -> None:
        self._client = data["client"]
        summoner = data["summoner"]
        self._current_lockfile_path = str(self._client.credentials.lockfile_path)
        self._current_puuid = summoner.get("puuid", "")
        self._account_puuid = self._current_puuid
        self._home_summoner = summoner
        self._home_ranked = data["ranked"]
        self._champion_names, self._champion_aliases = _champion_maps(data.get("champion_summary"))
        self.status_var.set("已连接")
        self._set_loading_state(False)
        self.connect_button.configure(text="重新连接")
        self.refresh_button.configure(state="normal")

        display_name = summoner.get("displayName") or summoner.get("gameName") or "未知召唤师"
        tag = summoner.get("tagLine")
        level = summoner.get("summonerLevel", "未知")
        puuid = summoner.get("puuid", "")
        name_line = f"{display_name}#{tag}" if tag else display_name
        self.summary_text.configure(
            text=(
                f"召唤师：{name_line}\n"
                f"等级：{level}\n"
                f"PUUID：{_shorten(puuid, 28)}"
            )
        )

        self.connection_text.configure(text=_format_connection(data["connection"]))
        self._render_account(summoner, data["ranked"])
        self._render_matches(data["matches"], puuid)
        self._set_json(self.gameflow_view, data["gameflow"])
        self._set_json(
            self.raw_view,
            {
                "summoner": summoner,
                "connection": data["connection"],
                "ranked": data["ranked"],
                "matches": _summarize_matches(data["matches"], puuid),
            },
        )
        self._start_live_polling()
        self._begin_history_query(puuid, data.get("enhanced", False))

    def _render_error(self, exc: Exception) -> None:
        self.status_var.set("连接失败")
        self._set_loading_state(False)
        self.refresh_button.configure(state="disabled")
        self._current_lockfile_path = None
        self._current_puuid = ""
        self._account_puuid = ""
        self._home_summoner = None
        self._home_ranked = None
        self._match_rows.clear()
        self._detail_rows.clear()
        self._champion_icon_cache.clear()
        self._champion_icon_sources.clear()
        self._live_polling = False
        self._live_signature = ""
        self._latest_live_context = None
        self._update_recommendation_pages({})
        self._aramkit_key = None
        message = str(exc)
        self.summary_text.configure(text=message)
        self.connection_text.configure(text="未连接")
        self.status_var.set("连接失败：请启动并登录英雄联盟客户端")
        self._render_account({"error": message}, {"error": message})
        self._render_matches({"error": message}, "")
        self._set_json(self.gameflow_view, {"error": message})
        self._set_json(self.raw_view, {"error": message})
        if getattr(self, "_reconnect_timer", None) is not None:
            self.after_cancel(self._reconnect_timer)
        self._reconnect_timer = self.after(30000, lambda: self.refresh_all("connect"))
        self.status_var.set("连接失败：请启动并登录英雄联盟客户端；30 秒后自动重试，也可点击连接客户端。")

    def _set_json(self, text: tk.Text, value: Any) -> None:
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.insert("1.0", json.dumps(value, ensure_ascii=False, indent=2))
        text.configure(state="disabled")

    def _render_account(self, summoner: dict[str, Any], ranked: Any) -> None:
        popup = getattr(self, "_rank_history_popup", None)
        if popup is not None and popup.winfo_exists():
            popup.destroy()
        self._rank_history_rows = {}
        self._account_puuid = str(summoner.get("puuid") or "")
        self.account_matches_button.configure(state="normal" if self._account_puuid else "disabled")
        self.account_metric_vars["riot_id"].set(_summoner_riot_id(summoner))
        self.account_metric_vars["level"].set(str(summoner.get("summonerLevel", "-")))
        self.account_metric_vars["profile_icon"].set(str(summoner.get("profileIconId", "-")))
        self.account_metric_vars["puuid"].set(_shorten(str(summoner.get("puuid", "-")), 24))

        for item_id in self.rank_tree.get_children():
            self.rank_tree.delete(item_id)

        if isinstance(summoner, dict) and summoner.get("error"):
            self.account_status_var.set(str(summoner["error"]))
            self.account_matches_button.configure(state="disabled")
            return

        entries = rank_summaries(ranked)
        for index, entry in enumerate(entries):
            wins, losses, win_rate = rank_record(entry["wins"], entry["losses"])
            tier = _format_rank_tier(entry["peak"]) if entry["peak"] else "暂无段位记录"
            self._rank_history_rows[f"rank-{index}"] = entry
            self.rank_tree.insert(
                "",
                "end",
                iid=f"rank-{index}",
                tags=("alternate",) if index % 2 else (),
                values=(
                    _queue_label(entry["queue"]),
                    tier,
                    "本赛季 / 上赛季",
                    f"{wins} / {losses}",
                    win_rate,
                ),
            )

        self.account_status_var.set("点击排位行查看赛季明细。最高段位仅比较已返回记录；更早赛季及历史胜负场数未提供，不能代表完整历史最高。"
                                    + (" 本次段位读取失败。" if isinstance(ranked, dict) and ranked.get("error") else ""))

    def _open_rank_history(self, event=None) -> None:
        if event is not None and getattr(event, "keysym", "") != "Return":
            row = self.rank_tree.identify_row(event.y)
        else:
            selection = self.rank_tree.selection()
            row = selection[0] if selection else ""
        entry = getattr(self, "_rank_history_rows", {}).get(row)
        if not entry:
            return
        old = getattr(self, "_rank_history_popup", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        popup = self._rank_history_popup = tk.Toplevel(self)
        popup.title(f"{self.account_metric_vars['riot_id'].get()} · {_queue_label(entry['queue'])}赛季记录")
        popup.geometry("1000x380")
        popup.minsize(760, 300)
        popup.transient(self)
        body = ttk.Frame(popup, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="赛季段位记录", style="Section.TLabel").pack(anchor="w", pady=(0, 10))
        columns = ("season", "rank", "peak", "wins", "losses", "rate", "note")
        tree = ttk.Treeview(body, columns=columns, show="headings", height=5)
        for key, title, width in zip(columns, ("赛季", "当前 / 结算段位", "赛季最高", "胜场", "负场", "胜率", "说明"),
                                     (80, 130, 130, 70, 70, 70, 330)):
            tree.heading(key, text=title)
            tree.column(key, width=width, minwidth=60, stretch=key == "note")
        tree.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(body, orient="horizontal", command=tree.xview)
        tree.configure(xscrollcommand=scrollbar.set)
        scrollbar.pack(fill="x")
        for item in entry["rows"]:
            tree.insert("", "end", values=(item["season"],
                _format_rank_tier(item["rank"]) if item["rank"] else "未提供",
                _format_rank_tier(item["peak"]) if item["peak"] else "未提供",
                *rank_record(item["wins"], item["losses"]), item["note"]))
        ttk.Label(body, text="缺失记录不等于未参赛；不使用奖励胜场或近期对局推算赛季总战绩。"
                  + (" 云顶胜负与胜率按客户端统计口径展示，不代表吃鸡率。" if entry["queue"] == "RANKED_TFT" else ""),
                  wraplength=900).pack(anchor="w", pady=(10, 0))
        ttk.Button(body, text="关闭", command=popup.destroy).pack(anchor="e", pady=(8, 0))

    def _show_home_account(self, _event: Any = None) -> None:
        self._player_request_id += 1
        if not self._home_summoner:
            self.status_var.set("请先启动并登录英雄联盟客户端")
            return
        self._render_account(self._home_summoner, self._home_ranked)
        self.notebook.select(self.account_view)
        self.status_var.set("已切回当前账号主页")

    def _start_live_polling(self) -> None:
        if self._live_polling:
            return
        self._live_polling = True
        self.status_var.set("已连接，正在监听当前对局")
        if self._live_poll_after is not None:
            self.after_cancel(self._live_poll_after)
        self._live_poll_after = self.after(1500, self._poll_live_context)

    def _poll_live_context(self) -> None:
        self._live_poll_after = None
        if not self._live_polling or self._client is None:
            return
        self._request_live_context()
        self._live_poll_after = self.after(5000, self._poll_live_context)

    def _detect_current_hero(self) -> None:
        if self._client is None:
            self._set_hero_detection_status("尚未连接客户端，请先在主窗口连接。")
            return
        self._set_hero_detection_status("正在检测当前选取英雄…", busy=True)
        if self._live_poll_busy:
            self._manual_hero_pending = True
        else:
            self._request_live_context(manual=True)

    def _set_hero_detection_status(self, message: str, busy: bool = False) -> None:
        self.status_var.set(message)
        if self._aramkit_popup is not None and self._aramkit_popup.winfo_exists():
            self._aramkit_popup.set_detection_status(message, busy)

    def _request_live_context(self, manual: bool = False) -> None:
        if not self._live_poll_busy:
            self._live_poll_busy = True
            client, puuid = self._client, self._current_puuid
            self._live_request_id += 1
            request_id = self._live_request_id
            self._live_timeout_after = self.after(8000, lambda: self._live_request_timeout(request_id))

            def poll():
                context, failed = None, True
                connection_lost = False
                try:
                    probe = LcuClient(client.credentials, timeout=2)
                    paths = ["/lol-gameflow/v1/session", "/lol-champ-select/v1/session",
                             "/lol-champ-select/v1/current-champion", "/lol-summoner/v1/current-summoner"]
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        replies = list(pool.map(lambda path: _safe_lcu_call(lambda: probe.get(path)), paths))
                    gameflow, champ_select, direct_champion, summoner = replies
                    connection_lost = any(isinstance(reply, dict) and reply.get("connection_lost")
                                          for reply in replies)
                    identity = summoner if isinstance(summoner, dict) else {}
                    context = _live_context(gameflow, champ_select, identity.get("puuid") or puuid,
                                            identity.get("summonerId"), direct_champion)
                    failed = isinstance(gameflow, dict) and "error" in gameflow and context is None
                except Exception:
                    pass
                finally:
                    self._live_results.put({"client": client, "context": context,
                                            "connection_lost": connection_lost,
                                            "failed": failed, "manual": manual, "request_id": request_id})

            threading.Thread(target=poll, daemon=True).start()

    def _live_request_timeout(self, request_id: int) -> None:
        if request_id != self._live_request_id:
            return
        self._live_request_id += 1  # Discard any late reply from the timed-out request.
        self._live_timeout_after = None
        self._live_poll_busy = False
        self._manual_hero_pending = False
        self._set_hero_detection_status("检测超时，按钮已恢复；请确认客户端连接后重试。")

    def _handle_live_result(self, payload: dict) -> None:
        self._live_poll_busy = False
        if payload["client"] is self._client and payload.get("connection_lost"):
            self._manual_hero_pending = False
            now = time.monotonic()
            self._set_hero_detection_status("客户端连接已断开，正在尝试重新连接…")
            if not getattr(self, "_connection_loading", False) and now >= getattr(self, "_reconnect_after", 0):
                self._reconnect_after = now + 30
                self.refresh_all("connect")
            return
        if payload["client"] is self._client:
            if not payload.get("failed"):
                self._apply_live_context(payload["context"])
            if not self._manual_hero_pending:
                context = payload.get("context") or {}
                champion_id = context.get("selected_champion_id")
                if payload.get("failed"):
                    message = "检测失败，请确认客户端仍在运行；可再次点击“检测当前英雄”。"
                elif context.get("queue_id") != 2400:
                    message = "当前未检测到海克斯大乱斗；保留上次攻略，进入对局后会自动更新。"
                elif not champion_id:
                    message = "当前还没有选定英雄，请选定后再次检测。"
                else:
                    if payload.get("manual"):
                        self._open_aramkit()
                    message = f"已检测当前英雄：{_champion_label(champion_id, self._champion_names)}；已切换到对应攻略。"
                self._set_hero_detection_status(message)
        elif payload.get("manual"):
            self._set_hero_detection_status("客户端连接已变化，请再次检测当前英雄。")
        if self._manual_hero_pending:
            self._manual_hero_pending = False
            self._detect_current_hero()

    def _apply_live_context(self, context: dict | None) -> None:
        if self._latest_live_context and not context:
            self._update_recommendation_pages({})
        self._latest_live_context = context
        if context:
            if context.get("queue_id") == 2400 and context.get("selected_champion_id"):
                key = (context.get("game_id"), context["selected_champion_id"])
                old = self._aramkit_key
                if old is None or old[1] != key[1] or (old[0] and key[0] and old[0] != key[0]):
                    self._open_aramkit()
                self._aramkit_key = (key[0] or (old[0] if old else None), key[1])
            elif context.get("queue_id") != 2400:
                self._aramkit_key = None
            signature = _live_signature(context)
            if signature and signature != self._live_signature:
                self._live_signature = signature
                self._update_recommendation_pages(context)
                if context.get("queue_id") != 2400:
                    self._queue.put(("live", {"context": context, "players": [_basic_live_player(item) for item in context["participants"]]}))
                    thread = threading.Thread(target=self._load_live_popup_data, args=(context,), daemon=True)
                    thread.start()
        else:
            self._aramkit_key = None
            self._live_signature = ""

    def _open_aramkit(self) -> None:
        context = self._latest_live_context or {}
        champion_id = context.get("selected_champion_id")
        if context.get("queue_id") != 2400 or not champion_id:
            self.status_var.set("海克斯攻略：等待加入海克斯大乱斗并选定英雄")
            return
        if self._aramkit_popup is None or not self._aramkit_popup.winfo_exists():
            self._aramkit_popup = AramKitPopup(self, self._aramkit_client, champion_id,
                                             on_detect=self._detect_current_hero)
        else:
            if self._aramkit_popup.champion_id != champion_id:
                self._aramkit_popup.load(champion_id)
            self._aramkit_popup.deiconify()
            self._aramkit_popup.lift()

    def _load_live_popup_data(self, context: dict[str, Any]) -> None:
        if self._client is None:
            return
        players = []
        for participant in context.get("participants", []):
            player = self._resolve_live_player(participant)
            if player:
                players.append(player)
        self._queue.put(("live", {"context": context, "players": players}))

    def _resolve_live_player(self, participant: dict[str, Any]) -> dict[str, Any] | None:
        if self._client is None:
            return None
        puuid = str(participant.get("puuid") or "")
        summoner = None
        if not puuid and participant.get("summonerId") not in (None, 0, "0"):
            summoner = _safe_lcu_call(lambda: self._client.summoner_by_id(participant["summonerId"]))
            if isinstance(summoner, dict):
                puuid = str(summoner.get("puuid") or "")
        if not puuid:
            return None
        if summoner is None:
            summoner = _safe_lcu_call(lambda: self._client.get(f"/lol-summoner/v2/summoners/puuid/{puuid}"))
        matches = _safe_lcu_call(lambda: self._client.match_history(puuid, 0, 10))
        recent = _normalize_matches(matches, puuid)
        return {
            "team": participant.get("team", "-"),
            "champion_id": participant.get("championId") or participant.get("championPickIntent"),
            "summoner": summoner if isinstance(summoner, dict) else {},
            "recent": recent if isinstance(recent, list) else [],
        }

    def _render_live_popup(self, payload: dict[str, Any]) -> None:
        context = payload["context"]
        players = payload["players"]
        if self._live_popup is not None and self._live_popup.winfo_exists():
            self._live_popup.destroy()
        popup = tk.Toplevel(self)
        self._live_popup = popup
        popup.title("当前对局近 10 场")
        popup.geometry("900x420")
        popup.transient(self)

        header = ttk.Label(
            popup,
            text=f"{context.get('phase', '-')} | {context.get('queue_label', '-')} | {_champion_label(context.get('selected_champion_id'), self._champion_names)}",
            style="PanelTitle.TLabel",
        )
        header.pack(fill="x", padx=12, pady=(12, 8))

        columns = ("team", "summoner", "champion", "games", "win_rate", "avg_kda")
        tree = ttk.Treeview(popup, columns=columns, show="headings")
        headings = {
            "team": "队伍",
            "summoner": "召唤师",
            "champion": "选择英雄",
            "games": "近场数",
            "win_rate": "近10胜率",
            "avg_kda": "平均KDA",
        }
        for column in columns:
            tree.heading(column, text=headings[column], anchor="w")
            tree.column(column, width=130, anchor="w")
        tree.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        for index, player in enumerate(players):
            recent = player["recent"]
            wins = sum(1 for item in recent if item.get("win") is True)
            win_rate = f"{wins / len(recent):.0%}" if recent else "-"
            avg_kda = _average_kda(recent)
            tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    player.get("team", "-"),
                    _summoner_riot_id(player.get("summoner", {})),
                    _champion_label(player.get("champion_id"), self._champion_names),
                    len(recent),
                    win_rate,
                    f"{avg_kda:.2f}" if avg_kda is not None else "-",
                ),
            )

    def _update_recommendation_pages(self, context: dict[str, Any]) -> None:
        champion_id = context.get("selected_champion_id")
        champion = _champion_label(champion_id, self._champion_names) if champion_id else "等待选择英雄"
        alias = self._champion_aliases.get(_number(champion_id))
        self.guide_champion.set(champion)
        self.guide_queue.set(context.get("queue_label") or "进入选人或对局后，这里会显示当前英雄的攻略入口。")
        self.opgg_url = f"https://www.op.gg/champions/{alias.lower()}" if alias else ""
        self.opgg_button.configure(state="normal" if alias else "disabled")

    def _show_account_matches(self) -> None:
        if not self._account_puuid or self._client is None:
            return
        self.notebook.select(self.match_view)
        self.match_status_var.set("正在加载该账号近期对局...")
        self._begin_history_query(self._account_puuid, self.enhanced_history_var.get())

    def _begin_history_query(self, puuid: str, enhanced: bool) -> None:
        self._history_request_id += 1
        self._detail_request_id += 1
        self._clear_detail_rows()
        self.detail_summary_var.set("选择一场对局查看详情")
        self._render_matches({"pending": True}, puuid)
        thread = threading.Thread(target=self._load_account_matches,
                                  args=(puuid, enhanced, self._client, self._history_request_id), daemon=True)
        thread.start()

    def _load_account_matches(self, puuid: str, enhanced: bool = False, client=None, request_id=None) -> None:
        client = client or self._client
        if client is None:
            return
        matches = _safe_lcu_call(lambda: client.full_match_history(puuid, enhanced=enhanced, max_pages=10))
        self._queue.put(("player", {"kind": "matches", "puuid": puuid, "matches": matches,
                                   "client": client, "request_id": request_id}))

    def _render_matches(self, matches: Any, puuid: str) -> None:
        self._match_images.clear()
        self._champion_icon_sources.clear()
        self._match_rows.clear()
        for item_id in self.match_tree.get_children():
            self.match_tree.delete(item_id)

        if isinstance(matches, dict) and matches.get("pending"):
            self.match_status_var.set("正在读取近期对局…")
            self._set_match_metrics(total=0, wins=0, losses=0, avg_kda=None)
            return
        normalized = _normalize_matches(matches, puuid)
        if isinstance(normalized, dict) and normalized.get("error"):
            self._set_match_metrics(total=0, wins=0, losses=0, avg_kda=None)
            self.match_status_var.set(normalized["error"])
            return

        if not normalized:
            self._set_match_metrics(total=0, wins=0, losses=0, avg_kda=None)
            self.match_status_var.set("没有读取到近期对局。可能暂无记录、尚未同步或服务限制访问；不能据此判断玩家是否隐藏战绩。")
            return

        wins = sum(1 for item in normalized if item["win"] is True)
        losses = sum(1 for item in normalized if item["win"] is False)
        avg_kda = _average_kda(normalized)
        self._set_match_metrics(total=len(normalized), wins=wins, losses=losses, avg_kda=avg_kda)

        for index, item in enumerate(normalized):
            result = "胜利" if item["win"] is True else "失败" if item["win"] is False else "未知"
            tag = "win" if item["win"] is True else "loss" if item["win"] is False else "unknown"
            icon = self._champion_icon(item["champion_id"])
            image_args = {"image": icon} if icon is not None else {}
            if icon is not None:
                self._match_images.append(icon)
            row_id = str(index)
            self._match_rows[row_id] = item
            self.match_tree.insert(
                "",
                "end",
                iid=row_id,
                text="" if icon is not None else item["champion_label"],
                values=(
                    result,
                    f"{item['kills']} / {item['deaths']} / {item['assists']}",
                    item["kda_text"],
                    item["queue"],
                    item["duration"],
                    item["created_at"],
                    item["game_id"],
                ),
                tags=(tag,),
                **image_args,
            )

        icon_dir = self._champion_icons_dir_text()
        fetch_summary = _match_fetch_summary(matches)
        self.match_status_var.set(f"已展示 {len(normalized)} 场客户端可见对局，{fetch_summary}。头像素材：{icon_dir}")

    def _render_player(self, payload: dict[str, Any]) -> None:
        if payload.get("kind") == "matches":
            if payload.get("request_id") is not None and payload["request_id"] != self._history_request_id:
                return
            if payload.get("puuid") != self._account_puuid or payload.get("client", self._client) is not self._client:
                return
            self._render_matches(payload.get("matches"), str(payload.get("puuid") or ""))
            return

        if payload.get("player_request_id") is not None and payload["player_request_id"] != self._player_request_id:
            return
        if payload.get("client", self._client) is not self._client:
            return
        summoner = payload.get("summoner")
        ranked = payload.get("ranked")
        if not isinstance(summoner, dict) or summoner.get("error") or not summoner.get("puuid"):
            error = summoner.get("error") if isinstance(summoner, dict) else None
            self.account_status_var.set(f"查询失败，保留原账号：{error or '未找到该玩家'}")
            return
        if isinstance(summoner, dict):
            self._render_account(summoner, ranked)
            self.notebook.select(self.account_view)
            if payload.get("show_matches"):
                self.notebook.select(self.match_view)
                self._begin_history_query(summoner["puuid"], payload.get("enhanced", False))
        else:
            self.account_status_var.set("无法读取该玩家账号详情。")

    def _open_clicked_match(self, event) -> None:
        tree = self.match_tree
        if tree.identify_region(event.x, event.y) in ("tree", "cell"):
            row = tree.identify_row(event.y)
            if row and row in tree.selection():
                self._on_match_selected()

    def _on_match_selected(self, _event: Any = None) -> None:
        selection = self.match_tree.selection()
        if not selection:
            return

        row = self._match_rows.get(selection[0])
        if not row:
            return

        self.detail_summary_var.set(f"正在加载对局 {row.get('game_id')} ...")
        self._clear_detail_rows()
        self.notebook.select(self.detail_view)
        self._detail_request_id += 1
        thread = threading.Thread(target=self._load_match_detail,
                                  args=(row, self._client, self._detail_request_id), daemon=True)
        thread.start()

    def _load_match_detail(self, row: dict[str, Any], client=None, request_id=None) -> None:
        client = client or self._client
        game_id = row.get("game_id")
        detail = row.get("raw_game")
        error = ""
        if client is not None and game_id not in (None, "-") and not (isinstance(detail, dict) and detail.get("_sgp")):
            fetched = _safe_lcu_call(lambda: client.game_detail(game_id))
            if isinstance(fetched, dict) and fetched.get("error"):
                error = "详情接口读取失败，保留已有摘要"
            elif len(_extract_detail_participants(fetched)) >= max(1, len(_extract_detail_participants(detail))):
                detail = fetched
        self._queue.put(("detail", {"row": row, "detail": detail, "error": error,
                                   "client": client, "request_id": request_id}))
        if client is not None and request_id is not None:
            self._load_detail_privacy(_extract_detail_participants(detail), client, request_id)

    def _load_detail_privacy(self, participants, client, request_id) -> None:
        # The detail table is already queued; these bounded reads do not delay it.
        probe = LcuClient(client.credentials, timeout=2)
        def lookup(item):
            row_id, participant = item
            puuid = _participant_puuid(participant)
            player = participant.get("player") or {}
            summoner_id = participant.get("summonerId") or player.get("summonerId")
            if not puuid and not summoner_id:
                return
            profile = _safe_lcu_call(lambda: probe.summoner_by_puuid(puuid) if puuid else probe.summoner_by_id(summoner_id))
            if not isinstance(profile, dict) or profile.get("error"):
                return
            if puuid and profile.get("puuid") != puuid:
                return
            if not puuid and str(profile.get("summonerId")) != str(summoner_id):
                return
            self._queue.put(("privacy", {"client": client, "request_id": request_id,
                                        "row_id": row_id, "privacy": profile.get("privacy")}))
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lookup, [(f"detail-{i}", p) for i, p in enumerate(participants)]))

    def _render_player_privacy(self, payload: dict[str, Any]) -> None:
        if payload.get("request_id") != self._detail_request_id or payload.get("client") is not self._client:
            return
        row_id = payload["row_id"]
        participant = self._detail_rows.get(row_id)
        if participant is None or not self.detail_tree.exists(row_id):
            return
        name = _participant_name(participant)
        self.detail_tree.set(row_id, "summoner", ("🔒 " if payload.get("privacy") == "PRIVATE" else "") + name)

    def _render_detail(self, payload: dict[str, Any]) -> None:
        if payload.get("request_id") is not None and payload["request_id"] != self._detail_request_id:
            return
        if payload.get("client", self._client) is not self._client:
            return
        row = payload["row"]
        detail = payload["detail"]
        self._clear_detail_rows()
        self._detail_images.clear()
        self._detail_rows.clear()

        participants = _extract_detail_participants(detail)
        if not participants:
            self.detail_summary_var.set(f"对局 {row.get('game_id')}：{payload.get('error') or '接口尚未提供详细数据'}")
            return

        self.detail_summary_var.set(
            f"对局 {row.get('game_id')} | {row.get('queue')} | {row.get('created_at')} | {row.get('duration')}"
            + (" | 仅有单人摘要，完整详情暂不可用" if len(participants) == 1 else "")
            + (f" | {payload['error']}" if payload.get('error') else "")
            + " | 🔒 资料设为私密（后台核对，未标记不代表公开）"
        )
        for index, participant in enumerate(participants):
            stats = participant.get("stats", {}) if isinstance(participant, dict) else {}
            win = _parse_win(stats.get("win"))
            tag = "win" if win is True else "loss" if win is False else ""
            kills = _number(stats.get("kills"))
            deaths = _number(stats.get("deaths"))
            assists = _number(stats.get("assists"))
            champion_id = _champion_id(participant)
            icon = self._champion_icon(champion_id)
            image_args = {"image": icon} if icon is not None else {}
            if icon is not None:
                self._detail_images.append(icon)
            row_id = f"detail-{index}"
            self._detail_rows[row_id] = participant
            self.detail_tree.insert(
                "",
                "end",
                iid=row_id,
                text="" if icon is not None else _format_champion(participant, champion_id),
                values=(
                    _team_label(participant),
                    "胜利" if win is True else "失败" if win is False else "-",
                    _participant_name(participant),
                    f"{kills} / {deaths} / {assists}",
                    _number(stats.get("totalDamageDealtToChampions")),
                    _number(stats.get("goldEarned")),
                    _cs(stats),
                ),
                tags=(tag,),
                **image_args,
            )

    def _clear_detail_rows(self) -> None:
        self._detail_rows.clear()
        for item_id in self.detail_tree.get_children():
            self.detail_tree.delete(item_id)

    def _on_detail_player_clicked(self, _event: Any = None) -> None:
        item_id = self.detail_tree.focus()
        if not item_id:
            return
        participant = self._detail_rows.get(item_id)
        if not participant:
            return
        puuid = _participant_puuid(participant)
        if not puuid:
            self.detail_summary_var.set("该玩家没有可用 PUUID，无法进入账号详情。")
            return
        self.account_status_var.set("正在加载玩家账号详情...")
        self.notebook.select(self.account_view)
        self._player_request_id += 1
        thread = threading.Thread(target=self._load_player_account,
                                  args=(puuid, self._client, self._player_request_id), daemon=True)
        thread.start()

    def _search_player(self, _event=None) -> None:
        if self._client is None:
            self.account_status_var.set("请先连接已登录的英雄联盟客户端。")
            return
        query = self.player_search_var.get().strip()
        if not query:
            self.account_status_var.set("请输入玩家名#编号。")
            return
        self._player_request_id += 1
        self._history_request_id += 1
        self.account_status_var.set(f"正在查询 {query} …")
        threading.Thread(target=self._load_player_account,
                         args=("", self._client, self._player_request_id, query, self.enhanced_history_var.get()),
                         daemon=True).start()

    def _load_player_account(self, puuid: str, client=None, request_id=None, query=None, enhanced=False) -> None:
        client = client or self._client
        if client is None:
            return
        summoner = _safe_lcu_call(lambda: client.search_summoner(query) if query else client.summoner_by_puuid(puuid))
        resolved = summoner.get("puuid") if isinstance(summoner, dict) else None
        ranked = _safe_lcu_call(lambda: client.ranked_stats(resolved)) if resolved else None
        self._queue.put(("player", {"kind": "account", "puuid": resolved, "summoner": summoner, "ranked": ranked,
                                   "client": client, "player_request_id": request_id,
                                   "show_matches": bool(query), "enhanced": enhanced}))

    def _set_match_metrics(self, total: int, wins: int, losses: int, avg_kda: float | None) -> None:
        win_rate = f"{wins / total:.0%}" if total else "-"
        self.match_metric_vars["total"].set(str(total))
        self.match_metric_vars["win_rate"].set(win_rate)
        self.match_metric_vars["wins"].set(str(wins))
        self.match_metric_vars["losses"].set(str(losses))
        self.match_metric_vars["avg_kda"].set(f"{avg_kda:.2f}" if avg_kda is not None else "-")

    def _set_loading_state(self, is_loading: bool) -> None:
        self._connection_loading = is_loading
        if is_loading:
            self.connect_button.configure(state="disabled")
            self.refresh_button.configure(state="disabled")
        else:
            self.connect_button.configure(state="normal")

    def _champion_icon(self, champion_id: int | None) -> tk.PhotoImage | None:
        if champion_id is None or self._current_lockfile_path is None:
            return None

        if champion_id in self._champion_icon_cache:
            return self._champion_icon_cache[champion_id]

        path = champion_icon_path(self._current_lockfile_path, champion_id)
        image = self._load_icon_from_file(path) if path is not None else None
        if image is not None:
            self._champion_icon_sources.add(str(path.parent))
        else:
            image = self._load_icon_from_lcu(champion_id)
            if image is not None:
                self._champion_icon_sources.add("/lol-game-data/assets/v1/champion-icons")

        if image is None:
            self._champion_icon_cache[champion_id] = None
            return None

        image = _fit_tree_image(image)
        self._champion_icon_cache[champion_id] = image
        return image

    def _champion_icons_dir_text(self) -> str:
        if self._current_lockfile_path is None:
            return "未定位"
        path = find_champion_icons_dir(self._current_lockfile_path)
        if self._champion_icon_sources:
            return "；".join(sorted(self._champion_icon_sources))
        if path is not None:
            return str(path)
        if self._client is not None:
            return "本地文件未找到，已尝试 LCU assets 接口"
        return "未找到，将仅显示英雄名称/ID"

    def _load_icon_from_file(self, path: Any) -> tk.PhotoImage | None:
        try:
            return tk.PhotoImage(file=str(path))
        except tk.TclError:
            return None

    def _load_icon_from_lcu(self, champion_id: int) -> tk.PhotoImage | None:
        if self._client is None:
            return None
        client = self._client

        def fetch():
            try:
                raw = LcuClient(client.credentials, timeout=2).champion_icon(champion_id)
                self._queue.put(("icon", (client, champion_id, raw)))
            except Exception:
                pass
        self._icon_pool.submit(fetch)
        return None

    def _render_loaded_icon(self, payload) -> None:
        client, champion_id, raw = payload
        if client is not self._client:
            return
        try:
            image = _fit_tree_image(tk.PhotoImage(data=base64.b64encode(raw).decode("ascii")))
        except tk.TclError:
            return
        self._champion_icon_cache[champion_id] = image
        self._champion_icon_sources.add("/lol-game-data/assets/v1/champion-icons")
        for row_id, row in self._match_rows.items():
            if row.get("champion_id") == champion_id and self.match_tree.exists(row_id):
                self.match_tree.item(row_id, image=image, text="")
        for row_id, row in self._detail_rows.items():
            if _champion_id(row) == champion_id and self.detail_tree.exists(row_id):
                self.detail_tree.item(row_id, image=image, text="")


def _format_connection(connection: dict[str, Any]) -> str:
    return (
        f"地址：{connection.get('base_url')}\n"
        f"进程：{connection.get('process_name')} ({connection.get('pid')})\n"
        f"lockfile：{connection.get('lockfile_path')}"
    )


def _safe_lcu_call(callable_object: Any) -> Any:
    try:
        return callable_object()
    except Exception as exc:
        if getattr(exc, "connection_lost", False):
            return {"error": str(exc), "connection_lost": True}
        return {"error": str(exc)}


def _match_fetch_summary(matches: Any) -> str:
    if not isinstance(matches, dict):
        return "查询状态未知"

    games = matches.get("games")
    if not isinstance(games, dict):
        return "查询状态未知"

    stop_reason = games.get("stopReason")
    pages_fetched = games.get("pagesFetched")
    if stop_reason in {"empty_page", "short_page", "duplicate_page"}:
        return f"{_match_source_text(games)} 已拉取到当前接口可查询尽头，共 {pages_fetched} 页"
    if stop_reason == "request_error":
        return f"{_match_source_text(games)} 后续分页请求失败，已保留前 {pages_fetched} 页"
    if stop_reason == "max_pages":
        return f"{_match_source_text(games)} 达到安全页数上限，共 {pages_fetched} 页"
    return f"{_match_source_text(games)} 已完成查询"


def _match_source_text(games: dict[str, Any]) -> str:
    source = games.get("source")
    source_results = games.get("sourceResults")
    if not isinstance(source_results, list):
        return f"来源：{source}" if source else "来源未知"

    parts = []
    for item in source_results:
        if not isinstance(item, dict):
            continue
        if item.get("error"):
            parts.append(f"{item.get('source', 'unknown')}：{item['error']}")
        else:
            parts.append(f"{item.get('source', 'unknown')}={item.get('gameCount', 0)}")
    if not parts:
        return f"来源：{source}" if source else "来源未知"
    return f"采用：{source}；各来源：{', '.join(parts)}"


def _summoner_riot_id(summoner: dict[str, Any]) -> str:
    game_name = summoner.get("gameName") or summoner.get("displayName") or summoner.get("summonerName")
    tag_line = summoner.get("tagLine")
    if game_name and tag_line:
        return f"{game_name}#{tag_line}"
    return str(game_name or "-")


def _live_context(gameflow: Any, champ_select: Any, current_puuid: str,
                  summoner_id: Any = None, direct_champion: Any = None) -> dict[str, Any] | None:
    phase = gameflow.get("phase") if isinstance(gameflow, dict) else None
    valid_select = isinstance(champ_select, dict) and isinstance(champ_select.get("myTeam"), list)
    if phase and phase not in {"ChampSelect", "InProgress", "GameStart", "ReadyCheck", "Reconnect"}:
        return None
    if not phase and not valid_select:
        return None

    # Once the game starts, champ-select can still return the previous selection.
    # Only use that endpoint while actually selecting, never in an active game.
    use_select = valid_select and phase in {None, "ChampSelect", "ReadyCheck"}
    participants = _live_participants_from_champ_select(champ_select) if use_select else []
    queue_id = _queue_id(champ_select.get("gameData", {}).get("queue", {}).get("id")) if use_select else None
    selected_champion_id = _selected_champion_id(champ_select, current_puuid, summoner_id) if use_select else None
    if use_select and isinstance(direct_champion, (int, float, str)):
        selected_champion_id = _number(direct_champion) or selected_champion_id
    game_data = (gameflow.get("gameData") or {}) if isinstance(gameflow, dict) else {}
    queue_id = queue_id or _queue_id((game_data.get("queue") or {}).get("id")) or _queue_id(game_data.get("queueId"))

    if not participants and isinstance(gameflow, dict):
        participants = _live_participants_from_gameflow(gameflow)
    if selected_champion_id is None and isinstance(gameflow, dict):
        selected_champion_id = _selected_champion_from_participants(
            _live_participants_from_gameflow(gameflow), current_puuid, summoner_id)

    if not participants:
        return None

    return {
        "phase": phase or "ChampSelect",
        "queue_id": queue_id,
        "queue_label": _BATTLE_TYPE_NAMES.get(queue_id, f"Queue {queue_id}" if queue_id else "-"),
        "selected_champion_id": selected_champion_id,
        "game_id": game_data.get("gameId"),
        "participants": participants,
    }


def _live_participants_from_champ_select(session: dict[str, Any]) -> list[dict[str, Any]]:
    participants = []
    for team_key, team_label in (("myTeam", "我方"), ("theirTeam", "敌方")):
        team = session.get(team_key)
        if not isinstance(team, list):
            continue
        for player in team:
            if not isinstance(player, dict):
                continue
            participants.append(
                {
                    "team": team_label,
                    "puuid": player.get("puuid"),
                    "summonerId": player.get("summonerId"),
                    "championId": player.get("championId"),
                    "championPickIntent": player.get("championPickIntent"),
                    "cellId": player.get("cellId"),
                }
            )
    return _dedupe_live_participants(participants)


def _dedupe_live_participants(participants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    seen: dict[str, dict] = {}
    for participant in participants:
        key = str(participant.get("puuid") or participant.get("summonerId") or len(result))
        if key in seen:
            # Gameflow team entries may omit champions; selections fill these in.
            existing = seen[key]
            for field, value in participant.items():
                if not existing.get(field) and value:
                    existing[field] = value
            continue
        merged = dict(participant)
        seen[key] = merged
        result.append(merged)
    return result


def _live_participants_from_gameflow(session: dict[str, Any]) -> list[dict[str, Any]]:
    game_data = session.get("gameData", {})
    if not isinstance(game_data, dict):
        return []
    participants = []
    for key, team_label in (("teamOne", "蓝方"), ("teamTwo", "红方")):
        team = game_data.get(key)
        if not isinstance(team, list):
            continue
        for player in team:
            if isinstance(player, dict):
                merged = dict(player)
                merged["team"] = team_label
                participants.append(merged)
    selections = game_data.get("playerChampionSelections")
    if isinstance(selections, list):
        for player in selections:
            if not isinstance(player, dict):
                continue
            # The final selection takes precedence over an older team roster.
            if (player.get("puuid") or player.get("summonerId")) and player.get("championId"):
                for participant in participants:
                    if ((player.get("puuid") and participant.get("puuid") == player["puuid"]) or
                        (player.get("summonerId") and str(participant.get("summonerId")) == str(player["summonerId"]))):
                        participant["championId"] = player["championId"]
            participants.append(
                {
                    "team": "对局",
                    "puuid": player.get("puuid"),
                    "summonerId": player.get("summonerId"),
                    "championId": player.get("championId"),
                    "spell1Id": player.get("spell1Id"),
                    "spell2Id": player.get("spell2Id"),
                }
            )
    return _dedupe_live_participants(participants)


def _basic_live_player(participant: dict[str, Any]) -> dict[str, Any]:
    puuid = str(participant.get("puuid") or "")
    return {
        "team": participant.get("team", "-"),
        "champion_id": participant.get("championId") or participant.get("championPickIntent"),
        "summoner": {"displayName": _shorten(puuid, 12)} if puuid else {},
        "recent": [],
    }


def _selected_champion_id(session: dict[str, Any], current_puuid: str, summoner_id: Any = None) -> int | None:
    local_cell_id = session.get("localPlayerCellId")
    for player in session.get("myTeam", []) if isinstance(session.get("myTeam"), list) else []:
        if not isinstance(player, dict):
            continue
        if (local_cell_id is not None and player.get("cellId") == local_cell_id) or (current_puuid and player.get("puuid") == current_puuid) or (summoner_id and str(player.get("summonerId")) == str(summoner_id)):
            return _number(player.get("championId")) or _number(player.get("championPickIntent")) or None
    return None


def _selected_champion_from_participants(participants: list[dict[str, Any]], current_puuid: str, summoner_id: Any = None) -> int | None:
    if not current_puuid and not summoner_id:
        return None
    for player in participants:
        if (current_puuid and str(player.get("puuid") or "") == current_puuid) or (summoner_id and str(player.get("summonerId")) == str(summoner_id)):
            champion_id = _number(player.get("championId") or player.get("championPickIntent"))
            return champion_id or None
    return None


def _live_signature(context: dict[str, Any]) -> str:
    puuids = ",".join(sorted(str(player.get("puuid") or player.get("summonerId") or "") for player in context["participants"]))
    return f"{context.get('phase')}|{context.get('queue_id')}|{context.get('selected_champion_id')}|{puuids}"


def _champion_maps(summary: Any) -> tuple[dict[int, str], dict[int, str]]:
    items = summary if isinstance(summary, list) else summary.get("champions", []) if isinstance(summary, dict) else []
    names = {}
    aliases = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        champion_id = _number(item.get("id"))
        name = item.get("name") or item.get("alias")
        if champion_id and name:
            names[champion_id] = str(name)
        alias = item.get("alias")
        if champion_id and alias:
            aliases[champion_id] = str(alias).lower()
    return names, aliases


def _champion_label(champion_id: Any, names: dict[int, str]) -> str:
    parsed_id = _number(champion_id)
    if not parsed_id:
        return "-"
    return names.get(parsed_id, f"#{parsed_id}")


def _rank_entries(ranked: Any) -> list[dict[str, Any]]:
    if not isinstance(ranked, dict) or ranked.get("error"):
        return []

    entries: list[dict[str, Any]] = []
    queue_map = ranked.get("queueMap")
    if isinstance(queue_map, dict):
        for queue_type, entry in queue_map.items():
            if isinstance(entry, dict):
                merged = dict(entry)
                merged.setdefault("queueType", queue_type)
                entries.append(merged)

    for key in ("queues", "rankedQueues", "entries"):
        value = ranked.get(key)
        if isinstance(value, list):
            for entry in value:
                if isinstance(entry, dict):
                    entries.append(entry)

    filtered = []
    seen: set[str] = set()
    for entry in entries:
        queue_type = str(entry.get("queueType") or entry.get("queue") or len(filtered))
        if queue_type in seen:
            continue
        seen.add(queue_type)
        filtered.append(entry)

    return filtered


def _format_rank_tier(entry: dict[str, Any]) -> str:
    tier = entry.get("tier") or entry.get("rankedTier") or entry.get("highestTier") or "UNRANKED"
    division = entry.get("division") or entry.get("rankedDivision") or entry.get("rank")
    if str(tier).upper() in {"", "NONE", "UNRANKED", "NA"}:
        return "未定级"
    if division and str(division).upper() not in {"NA", "NONE"}:
        return f"{_RANK_TIER_NAMES.get(str(tier).upper(), str(tier))} {division}"
    return _RANK_TIER_NAMES.get(str(tier).upper(), str(tier))


def _queue_label(queue_type: Any) -> str:
    if queue_type is None:
        return "-"
    normalized = str(queue_type)
    return _RANK_QUEUE_NAMES.get(normalized, normalized)


def _normalize_matches(matches: Any, puuid: str) -> list[dict[str, Any]] | dict[str, str]:
    try:
        game_list = extract_games(matches)
    except ValueError as exc:
        return {"error": str(exc)}

    normalized = []
    for game in game_list:
        participant = _find_current_participant(game, puuid)
        stats = (participant.get("stats") or {}) if isinstance(participant, dict) else {}
        kills = _number(stats.get("kills"))
        deaths = _number(stats.get("deaths"))
        assists = _number(stats.get("assists"))
        champion_id = _champion_id(participant)
        normalized.append(
            {
                "game_id": game.get("gameId", "-"),
                "created_at": _format_game_time(game.get("gameCreation")),
                "duration": _format_duration(game.get("gameDuration")),
                "queue": _format_queue(game),
                "queue_id": _queue_id(game.get("queueId")),
                "game_mode": game.get("gameMode"),
                "champion_id": champion_id,
                "champion_label": _format_champion(participant, champion_id),
                "raw_game": game,
                "win": _parse_win(stats.get("win")),
                "kills": kills if "kills" in stats else "—",
                "deaths": deaths if "deaths" in stats else "—",
                "assists": assists if "assists" in stats else "—",
                "kda": _kda(kills, deaths, assists) if all(k in stats for k in ("kills", "deaths", "assists")) else None,
                "kda_text": _format_kda(kills, deaths, assists) if all(k in stats for k in ("kills", "deaths", "assists")) else "—",
            }
        )

    return normalized


def _summarize_matches(matches: Any, puuid: str = "") -> Any:
    if not isinstance(matches, dict):
        return matches

    normalized = _normalize_matches(matches, puuid)
    if isinstance(normalized, dict):
        return matches

    return {
        "count": len(normalized),
        "matches": [_public_match_summary(match) for match in normalized],
    }


def _public_match_summary(match: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in match.items() if key != "raw_game"}


def _find_current_participant(game: dict[str, Any], puuid: str) -> dict[str, Any]:
    participants = game.get("participants")
    if not isinstance(participants, list) or not participants:
        return {}

    participant_id = _find_participant_id(game, puuid)
    if participant_id is not None:
        for participant in participants:
            if isinstance(participant, dict) and str(participant.get("participantId")) == str(participant_id):
                return participant

    for participant in participants:
        if not isinstance(participant, dict):
            continue
        player_puuid = participant.get("puuid") or (participant.get("player") or {}).get("puuid")
        if puuid and player_puuid == puuid:
            return participant

    # Legacy scoped LCU summaries may contain one anonymous participant.
    # Never substitute another player's stats in a full match or an explicit mismatch.
    if len(participants) == 1 and isinstance(participants[0], dict):
        only = participants[0]
        declared = only.get("puuid") or (only.get("player") or {}).get("puuid")
        identities = game.get("participantIdentities") or []
        has_identity = any(isinstance(i, dict) and (i.get("player") or {}).get("puuid") for i in identities)
        if not declared and not has_identity:
            return only
    return {}


def _find_participant_id(game: dict[str, Any], puuid: str) -> int | None:
    identities = game.get("participantIdentities")
    if not isinstance(identities, list):
        return None

    for identity in identities:
        if not isinstance(identity, dict):
            continue
        player = identity.get("player", {})
        if isinstance(player, dict) and player.get("puuid") == puuid:
            participant_id = identity.get("participantId")
            return _number(participant_id) or None
    return None


def _extract_detail_participants(detail: Any) -> list[dict[str, Any]]:
    if not isinstance(detail, dict):
        return []

    participants = _participants_from_game(normalize_game(detail))
    if participants:
        return participants

    game = detail.get("game")
    if isinstance(game, dict):
        participants = _participants_from_game(normalize_game(game))
        if participants:
            return participants

    games = detail.get("games")
    if isinstance(games, dict):
        nested_games = games.get("games")
        if isinstance(nested_games, list) and nested_games:
            first_game = nested_games[0]
            if isinstance(first_game, dict):
                participants = _participants_from_game(normalize_game(first_game))
                if participants:
                    return participants

    return []


def _participants_from_game(game: dict[str, Any]) -> list[dict[str, Any]]:
    participants = game.get("participants")
    if isinstance(participants, list):
        identity_map = _participant_identity_map(game)
        merged = []
        for participant in participants:
            if not isinstance(participant, dict):
                continue
            merged_participant = dict(participant)
            identity_player = identity_map.get(str(participant.get("participantId")))
            if identity_player:
                merged_participant["identityPlayer"] = identity_player
            merged.append(merged_participant)
        return merged

    return []


def _participant_identity_map(game: dict[str, Any]) -> dict[Any, dict[str, Any]]:
    identities = game.get("participantIdentities")
    if not isinstance(identities, list):
        return {}

    result: dict[Any, dict[str, Any]] = {}
    for identity in identities:
        if not isinstance(identity, dict):
            continue
        player = identity.get("player")
        if isinstance(player, dict):
            result[str(identity.get("participantId"))] = player
    return result


def _participant_name(participant: dict[str, Any]) -> str:
    identity_player = participant.get("identityPlayer")
    if isinstance(identity_player, dict):
        name = _player_riot_id(identity_player)
        if name:
            return name

    for key in ("summonerName", "riotIdGameName", "gameName", "displayName"):
        value = participant.get(key)
        if value:
            tag_line = participant.get("riotIdTagline") or participant.get("tagLine")
            return f"{value}#{tag_line}" if tag_line else str(value)

    player = participant.get("player")
    if isinstance(player, dict):
        name = _player_riot_id(player)
        if name:
            return name
        for key in ("summonerId", "puuid", "accountId"):
            value = player.get(key)
            if value:
                return f"{key}: {value}"

    for key in ("summonerId", "puuid", "accountId", "participantId"):
        value = participant.get(key)
        if value is not None:
            return f"{key}: {value}"

    return "-"


def _participant_puuid(participant: dict[str, Any]) -> str:
    for container in (participant, participant.get("identityPlayer"), participant.get("player")):
        if not isinstance(container, dict):
            continue
        value = container.get("puuid")
        if value:
            return str(value)
    return ""


def _player_riot_id(player: dict[str, Any]) -> str | None:
    game_name = (
        player.get("gameName")
        or player.get("riotIdGameName")
        or player.get("summonerName")
        or player.get("displayName")
    )
    tag_line = player.get("tagLine") or player.get("riotIdTagline") or player.get("tagline")
    if game_name and tag_line:
        return f"{game_name}#{tag_line}"
    if game_name:
        return str(game_name)
    return None


def _team_label(participant: dict[str, Any]) -> str:
    team_id = participant.get("teamId")
    if team_id in (100, "100"):
        return "蓝方"
    if team_id in (200, "200"):
        return "红方"
    if team_id is not None:
        return str(team_id)
    return "-"


def _cs(stats: dict[str, Any]) -> int:
    return _number(stats.get("totalMinionsKilled")) + _number(stats.get("neutralMinionsKilled"))


def _parse_win(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.lower()
        if lowered in {"win", "won", "true"}:
            return True
        if lowered in {"fail", "failed", "loss", "lost", "false"}:
            return False
    return None


def _number(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return 0


def _kda(kills: int, deaths: int, assists: int) -> float:
    if deaths <= 0:
        return float(kills + assists)
    return (kills + assists) / deaths


def _format_kda(kills: int, deaths: int, assists: int) -> str:
    if deaths <= 0:
        return "Perfect" if kills or assists else "0.00"
    return f"{_kda(kills, deaths, assists):.2f}"


def _average_kda(matches: list[dict[str, Any]]) -> float | None:
    values = [float(item["kda"]) for item in matches if item.get("kda") is not None]
    if not values:
        return None
    return sum(values) / len(values)


def _champion_id(participant: dict[str, Any]) -> int | None:
    value = participant.get("championId")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _format_champion(participant: dict[str, Any], champion_id: int | None) -> str:
    champion_name = participant.get("championName")
    if champion_name:
        return str(champion_name)
    return f"#{champion_id}" if champion_id is not None else "-"


def _format_queue(game: dict[str, Any]) -> str:
    queue_id = _queue_id(game.get("queueId"))
    mode = game.get("gameMode")
    battle_type = _BATTLE_TYPE_NAMES.get(queue_id)
    if battle_type:
        return battle_type
    if mode:
        normalized_mode = str(mode).upper()
        return _GAME_MODE_NAMES.get(normalized_mode, "未知模式")
    return f"Queue {queue_id}" if queue_id is not None else "-"


def _queue_id(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _format_duration(value: Any) -> str:
    seconds = _number(value)
    if seconds <= 0:
        return "-"
    minutes, remaining_seconds = divmod(seconds, 60)
    return f"{minutes}:{remaining_seconds:02d}"


def _format_game_time(value: Any) -> str:
    timestamp = _number(value)
    if timestamp <= 0:
        return "-"
    if timestamp > 10_000_000_000:
        timestamp = timestamp // 1000
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OverflowError, OSError):
        return "-"


def _shorten(value: str, max_len: int) -> str:
    if len(value) <= max_len:
        return value
    return value[: max_len - 3] + "..."


def _fit_tree_image(image: tk.PhotoImage) -> tk.PhotoImage:
    max_size = 34
    factor = max(
        1,
        (image.width() + max_size - 1) // max_size,
        (image.height() + max_size - 1) // max_size,
    )
    if factor <= 1:
        return image
    return image.subsample(factor, factor)


_BATTLE_TYPE_NAMES = {
    400: "匹配",
    420: "排位",
    430: "匹配",
    440: "排位",
    450: "海克斯大乱斗",
    480: "匹配",
    490: "匹配",
    700: "冠军杯",
    720: "冠军杯",
    830: "人机",
    840: "人机",
    850: "人机",
    900: "无限火力",
    920: "魄罗王",
    1020: "克隆大作战",
    1300: "极限闪击",
    1400: "终极魔典",
    1700: "斗魂竞技场",
    1710: "斗魂竞技场",
    1900: "无限火力",
    2300: "大乱斗",
    2400: "海克斯大乱斗",
}


_GAME_MODE_NAMES = {
    "CLASSIC": "经典模式",
    "ARAM": "海克斯大乱斗",
    "KIWI": "匹配",
    "URF": "无限火力",
    "ONEFORALL": "克隆大作战",
    "NEXUSBLITZ": "极限闪击",
    "ULTBOOK": "终极魔典",
    "CHERRY": "斗魂竞技场",
    "PRACTICETOOL": "训练模式",
    "TUTORIAL": "新手教程",
}


_RANK_QUEUE_NAMES = {
    "RANKED_SOLO_5x5": "单双排",
    "RANKED_FLEX_SR": "灵活排位",
    "RANKED_TFT": "云顶之弈",
    "RANKED_TFT_DOUBLE_UP": "云顶双人",
    "CHERRY": "斗魂竞技场",
}


_RANK_TIER_NAMES = {
    "IRON": "坚韧黑铁",
    "BRONZE": "英勇黄铜",
    "SILVER": "不屈白银",
    "GOLD": "荣耀黄金",
    "PLATINUM": "华贵铂金",
    "EMERALD": "流光翡翠",
    "DIAMOND": "璀璨钻石",
    "MASTER": "超凡大师",
    "GRANDMASTER": "傲世宗师",
    "CHALLENGER": "最强王者",
}


def main() -> None:
    app = LolDesktopApp()
    app.mainloop()
