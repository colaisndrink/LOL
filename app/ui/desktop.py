from __future__ import annotations

import base64
import json
import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog
from tkinter import ttk
from typing import Any

from app.lcu.assets import champion_icon_path, find_champion_icons_dir
from app.lcu.client import LcuClient
from app.lcu.discovery import LcuDiscoveryError, find_lockfile


class LolDesktopApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("LoL LCU Desktop MVP")
        self.geometry("1060x720")
        self.minsize(860, 560)

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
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
        self._live_polling = False
        self._live_signature = ""
        self._live_popup: tk.Toplevel | None = None
        self._champion_names: dict[int, str] = {}
        self._champion_aliases: dict[int, str] = {}

        self._build_style()
        self._build_layout()
        self.after(100, self._drain_queue)
        self.after(250, lambda: self.refresh_all("connect"))

    def _build_style(self) -> None:
        self.configure(bg="#f5f7fb")
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background="#f5f7fb")
        style.configure("Panel.TFrame", background="#ffffff", relief="solid", borderwidth=1)
        style.configure("TLabel", background="#f5f7fb", foreground="#1f2937", font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background="#f5f7fb", foreground="#6b7280", font=("Segoe UI", 9))
        style.configure("Title.TLabel", background="#f5f7fb", foreground="#111827", font=("Segoe UI", 18, "bold"))
        style.configure("PanelTitle.TLabel", background="#ffffff", foreground="#111827", font=("Segoe UI", 11, "bold"))
        style.configure("PanelText.TLabel", background="#ffffff", foreground="#374151", font=("Segoe UI", 10))
        style.configure("Metric.TLabel", background="#ffffff", foreground="#111827", font=("Segoe UI", 16, "bold"))
        style.configure("Treeview", rowheight=42, font=("Segoe UI", 10))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))

    def _build_layout(self) -> None:
        root = ttk.Frame(self, padding=18)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)

        header = ttk.Frame(root)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)

        ttk.Label(header, text="LoL LCU Desktop MVP", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="仅读取本机客户端授权下可见的数据，所有 LCU 请求发往 127.0.0.1。",
            style="Muted.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        toolbar = ttk.Frame(root)
        toolbar.grid(row=1, column=0, sticky="ew", pady=(18, 12))
        toolbar.columnconfigure(4, weight=1)

        self.connect_button = ttk.Button(
            toolbar,
            text="连接客户端",
            style="Accent.TButton",
            command=lambda: self.refresh_all("connect"),
        )
        self.connect_button.grid(row=0, column=0, sticky="w")

        self.refresh_button = ttk.Button(
            toolbar,
            text="刷新数据",
            command=lambda: self.refresh_all("refresh"),
            state="disabled",
        )
        self.refresh_button.grid(row=0, column=1, sticky="w", padx=(8, 0))

        self.status_var = tk.StringVar(value="等待连接")
        ttk.Label(toolbar, textvariable=self.status_var, style="Muted.TLabel").grid(row=0, column=2, sticky="w", padx=12)

        self.lockfile_var = tk.StringVar()
        lockfile_row = ttk.Frame(root)
        lockfile_row.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        lockfile_row.columnconfigure(1, weight=1)

        ttk.Label(lockfile_row, text="lockfile", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.lockfile_entry = ttk.Entry(lockfile_row, textvariable=self.lockfile_var)
        self.lockfile_entry.grid(row=0, column=1, sticky="ew", padx=10)
        ttk.Button(lockfile_row, text="选择", command=self._choose_lockfile).grid(row=0, column=2, sticky="e")

        content = ttk.Frame(root)
        content.grid(row=3, column=0, sticky="nsew")
        content.columnconfigure(0, weight=0, minsize=330)
        content.columnconfigure(1, weight=1)
        content.rowconfigure(0, weight=1)

        left = ttk.Frame(content)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.columnconfigure(0, weight=1)

        self.summary_panel = self._panel(left, "当前账号")
        self.summary_panel.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self.summary_panel.configure(cursor="hand2")
        self.summary_text = ttk.Label(
            self.summary_panel,
            text="未连接",
            style="PanelText.TLabel",
            justify="left",
            wraplength=280,
            cursor="hand2",
        )
        self.summary_text.grid(row=1, column=0, sticky="w", padx=14, pady=(0, 14))
        self.summary_panel.bind("<Button-1>", self._show_home_account)
        self.summary_text.bind("<Button-1>", self._show_home_account)

        self.connection_panel = self._panel(left, "连接信息")
        self.connection_panel.grid(row=1, column=0, sticky="ew")
        self.connection_text = ttk.Label(
            self.connection_panel,
            text="未读取 lockfile",
            style="PanelText.TLabel",
            justify="left",
            wraplength=280,
        )
        self.connection_text.grid(row=1, column=0, sticky="w", padx=14, pady=(0, 14))

        right = ttk.Frame(content)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)

        self.notebook = ttk.Notebook(right)
        self.notebook.grid(row=0, column=0, sticky="nsew")

        self.account_view = self._account_tab(self.notebook, "账号详情")
        self.match_view = self._matches_tab(self.notebook, "近期对局")
        self.detail_view = self._detail_tab(self.notebook, "对局详情")
        self.opgg_view = self._json_tab(self.notebook, "OP.GG推荐")
        self.aram_view = self._json_tab(self.notebook, "大乱斗玩法")
        self.gameflow_view = self._json_tab(self.notebook, "游戏流程")
        self.raw_view = self._json_tab(self.notebook, "原始摘要")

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
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)

        overview = ttk.Frame(frame, style="Panel.TFrame", padding=12)
        overview.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        for column in range(5):
            overview.columnconfigure(column, weight=1)

        self.account_metric_vars = {
            "riot_id": tk.StringVar(value="-"),
            "level": tk.StringVar(value="-"),
            "profile_icon": tk.StringVar(value="-"),
            "puuid": tk.StringVar(value="-"),
        }
        account_metrics = [
            ("Riot ID", "riot_id"),
            ("等级", "level"),
            ("头像 ID", "profile_icon"),
            ("PUUID", "puuid"),
        ]
        for column, (label, key) in enumerate(account_metrics):
            ttk.Label(overview, textvariable=self.account_metric_vars[key], style="Metric.TLabel").grid(
                row=0,
                column=column,
                sticky="w",
            )
            ttk.Label(overview, text=label, style="PanelText.TLabel").grid(row=1, column=column, sticky="w")

        self.account_matches_button = ttk.Button(
            overview,
            text="查看近期对局",
            command=self._show_account_matches,
            state="disabled",
        )
        self.account_matches_button.grid(row=0, column=4, rowspan=2, sticky="e")

        columns = ("queue", "tier", "lp", "record", "win_rate")
        self.rank_tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="none")
        headings = {
            "queue": "队列",
            "tier": "段位",
            "lp": "胜点",
            "record": "胜 / 负",
            "win_rate": "胜率",
        }
        widths = {
            "queue": 140,
            "tier": 160,
            "lp": 80,
            "record": 100,
            "win_rate": 80,
        }
        for column in columns:
            self.rank_tree.heading(column, text=headings[column])
            self.rank_tree.column(column, width=widths[column], minwidth=widths[column], anchor="w")

        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.rank_tree.yview)
        self.rank_tree.configure(yscrollcommand=scrollbar.set)
        self.rank_tree.grid(row=1, column=0, sticky="nsew")
        scrollbar.grid(row=1, column=1, sticky="ns")

        self.account_status_var = tk.StringVar(value="连接客户端后显示账号详情")
        ttk.Label(frame, textvariable=self.account_status_var, style="Muted.TLabel").grid(
            row=2,
            column=0,
            sticky="w",
            pady=(10, 0),
        )

        notebook.add(frame, text=title)
        return frame

    def _matches_tab(self, notebook: ttk.Notebook, title: str) -> ttk.Frame:
        frame = ttk.Frame(notebook, padding=14)
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)

        metrics = ttk.Frame(frame, style="Panel.TFrame", padding=12)
        metrics.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        for column in range(5):
            metrics.columnconfigure(column, weight=1)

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
            ttk.Label(metrics, textvariable=self.match_metric_vars[key], style="Metric.TLabel").grid(
                row=0,
                column=column,
                sticky="w",
            )
            ttk.Label(metrics, text=label, style="PanelText.TLabel").grid(row=1, column=column, sticky="w")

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
            self.match_tree.heading(column, text=headings[column])
            self.match_tree.column(column, width=widths[column], minwidth=widths[column], anchor="w")

        self.match_tree.tag_configure("win", background="#e8f7ee", foreground="#14532d")
        self.match_tree.tag_configure("loss", background="#fdecec", foreground="#7f1d1d")
        self.match_tree.tag_configure("unknown", background="#ffffff", foreground="#374151")

        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.match_tree.yview)
        self.match_tree.configure(yscrollcommand=scrollbar.set)
        self.match_tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.match_tree.bind("<<TreeviewSelect>>", self._on_match_selected)

        self.match_status_var = tk.StringVar(value="连接客户端后显示近期对局")
        ttk.Label(frame, textvariable=self.match_status_var, style="Muted.TLabel").grid(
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
        ttk.Label(frame, textvariable=self.detail_summary_var, style="PanelTitle.TLabel").grid(
            row=0,
            column=0,
            sticky="ew",
            pady=(0, 12),
        )

        columns = ("team", "result", "summoner", "kda", "damage", "gold", "cs")
        self.detail_tree = ttk.Treeview(frame, columns=columns, show=("tree", "headings"), selectmode="none")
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
            self.detail_tree.heading(column, text=headings[column])
            self.detail_tree.column(column, width=widths[column], minwidth=widths[column], anchor="w")

        self.detail_tree.tag_configure("win", background="#e8f7ee", foreground="#14532d")
        self.detail_tree.tag_configure("loss", background="#fdecec", foreground="#7f1d1d")

        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.detail_tree.yview)
        self.detail_tree.configure(yscrollcommand=scrollbar.set)
        self.detail_tree.grid(row=1, column=0, sticky="nsew")
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.detail_tree.bind("<Double-1>", self._on_detail_player_clicked)
        self.detail_tree.bind("<Return>", self._on_detail_player_clicked)

        notebook.add(frame, text=title)
        return frame

    def refresh_all(self, action: str = "connect") -> None:
        self._set_loading_state(True)
        if action == "refresh":
            self.status_var.set("正在刷新数据，拉取可查询范围内的全部近期对局...")
        else:
            self.status_var.set("正在连接客户端，拉取可查询范围内的全部近期对局...")
        thread = threading.Thread(target=self._load_lcu_data, daemon=True)
        thread.start()

    def _choose_lockfile(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 League Client lockfile",
            filetypes=[("Lockfile", "lockfile"), ("All files", "*.*")],
        )
        if path:
            self.lockfile_var.set(path)

    def _load_lcu_data(self) -> None:
        try:
            custom_lockfile = self.lockfile_var.get().strip() or None
            credentials = find_lockfile(custom_lockfile)
            client = LcuClient(credentials)
            summoner = client.current_summoner()
            puuid = summoner.get("puuid") or summoner.get("puuid".upper())

            ranked = _safe_lcu_call(lambda: client.ranked_stats(puuid)) if puuid else {"error": "缺少 PUUID"}
            matches = _safe_lcu_call(lambda: client.full_match_history(puuid)) if puuid else {"error": "缺少 PUUID"}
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
                        "matches": matches,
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
                elif event == "detail":
                    self._render_detail(payload)
                elif event == "player":
                    self._render_player(payload)
                elif event == "live":
                    self._render_live_popup(payload)
                else:
                    self._render_error(payload)
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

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
        message = str(exc)
        self.summary_text.configure(text=message)
        self.connection_text.configure(text="未连接")
        self.status_var.set("连接失败：请启动并登录英雄联盟客户端")
        self._render_account({"error": message}, {"error": message})
        self._render_matches({"error": message}, "")
        self._set_json(self.gameflow_view, {"error": message})
        self._set_json(self.raw_view, {"error": message})

    def _set_json(self, text: tk.Text, value: Any) -> None:
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.insert("1.0", json.dumps(value, ensure_ascii=False, indent=2))
        text.configure(state="disabled")

    def _render_account(self, summoner: dict[str, Any], ranked: Any) -> None:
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

        entries = _rank_entries(ranked)
        if not entries:
            self.account_status_var.set("没有读取到排位数据，可能是未定级或当前客户端接口未返回。")
            return

        for index, entry in enumerate(entries):
            wins = _number(entry.get("wins"))
            losses = _number(entry.get("losses"))
            total = wins + losses
            win_rate = f"{wins / total:.0%}" if total else "-"
            tier = _format_rank_tier(entry)
            self.rank_tree.insert(
                "",
                "end",
                iid=f"rank-{index}",
                values=(
                    _queue_label(entry.get("queueType") or entry.get("queue")),
                    tier,
                    entry.get("leaguePoints", entry.get("lp", "-")),
                    f"{wins} / {losses}",
                    win_rate,
                ),
            )

        self.account_status_var.set(f"已展示 {len(entries)} 条排位队列信息。")

    def _show_home_account(self, _event: Any = None) -> None:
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
        self.after(1500, self._poll_live_context)

    def _poll_live_context(self) -> None:
        if not self._live_polling or self._client is None:
            return

        gameflow = _safe_lcu_call(self._client.gameflow_session)
        champ_select = _safe_lcu_call(self._client.champ_select_session)
        context = _live_context(gameflow, champ_select, self._current_puuid)
        if context:
            signature = _live_signature(context)
            if signature and signature != self._live_signature:
                self._live_signature = signature
                self._update_recommendation_pages(context)
                self._queue.put(("live", {"context": context, "players": [_basic_live_player(item) for item in context["participants"]]}))
                thread = threading.Thread(target=self._load_live_popup_data, args=(context,), daemon=True)
                thread.start()
        self.after(5000, self._poll_live_context)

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
            tree.heading(column, text=headings[column])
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
        queue_id = context.get("queue_id")
        champion = _champion_label(champion_id, self._champion_names)
        if not champion_id:
            return

        opgg_payload = {
            "champion": champion,
            "queue": context.get("queue_label"),
            "source": "OP.GG public champion page",
            "opgg_url": f"https://www.op.gg/champions/{self._champion_aliases.get(_number(champion_id), champion_id)}",
            "status": "已检测到当前选择英雄。OP.GG 非官方接口不稳定，此页先提供可靠入口和待接入结构。",
            "sections": ["符文", "加点", "出装推荐"],
        }
        aram_payload = {
            "champion": champion,
            "queue": context.get("queue_label"),
            "reference": "海斗小助手玩法结构",
            "status": "大乱斗玩法数据源未接入；此页保留玩法建议展示结构。",
            "sections": ["核心思路", "召唤师技能", "符文方向", "出门装", "核心装备", "团战打法"],
        }
        if queue_id in (450, 2300, 2400):
            self._set_json(self.aram_view, aram_payload)
            self.notebook.select(self.aram_view)
        else:
            self._set_json(self.opgg_view, opgg_payload)
            self.notebook.select(self.opgg_view)

    def _show_account_matches(self) -> None:
        if not self._account_puuid or self._client is None:
            return
        self.notebook.select(self.match_view)
        self.match_status_var.set("正在加载该账号近期对局...")
        thread = threading.Thread(target=self._load_account_matches, args=(self._account_puuid,), daemon=True)
        thread.start()

    def _load_account_matches(self, puuid: str) -> None:
        if self._client is None:
            return
        matches = _safe_lcu_call(lambda: self._client.full_match_history(puuid))
        self._queue.put(("player", {"kind": "matches", "puuid": puuid, "matches": matches}))

    def _render_matches(self, matches: Any, puuid: str) -> None:
        self._match_images.clear()
        self._champion_icon_sources.clear()
        self._match_rows.clear()
        for item_id in self.match_tree.get_children():
            self.match_tree.delete(item_id)

        normalized = _normalize_matches(matches, puuid)
        if isinstance(normalized, dict) and normalized.get("error"):
            self._set_match_metrics(total=0, wins=0, losses=0, avg_kda=None)
            self.match_status_var.set(normalized["error"])
            return

        if not normalized:
            self._set_match_metrics(total=0, wins=0, losses=0, avg_kda=None)
            self.match_status_var.set("没有读取到近期对局。客户端可能尚未同步战绩，或当前区服接口返回为空。")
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
            self._render_matches(payload.get("matches"), str(payload.get("puuid") or ""))
            return

        summoner = payload.get("summoner")
        ranked = payload.get("ranked")
        if isinstance(summoner, dict):
            self._render_account(summoner, ranked)
            self.notebook.select(self.account_view)
        else:
            self.account_status_var.set("无法读取该玩家账号详情。")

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
        thread = threading.Thread(target=self._load_match_detail, args=(row,), daemon=True)
        thread.start()

    def _load_match_detail(self, row: dict[str, Any]) -> None:
        game_id = row.get("game_id")
        detail = row.get("raw_game")
        if self._client is not None and game_id not in (None, "-"):
            fetched = _safe_lcu_call(lambda: self._client.game_detail(game_id))
            if isinstance(fetched, dict) and not fetched.get("error"):
                detail = fetched
        self._queue.put(("detail", {"row": row, "detail": detail}))

    def _render_detail(self, payload: dict[str, Any]) -> None:
        row = payload["row"]
        detail = payload["detail"]
        self._clear_detail_rows()
        self._detail_images.clear()
        self._detail_rows.clear()

        participants = _extract_detail_participants(detail)
        if not participants:
            self.detail_summary_var.set(f"对局 {row.get('game_id')} 没有可展示的详细数据")
            return

        self.detail_summary_var.set(
            f"对局 {row.get('game_id')} | {row.get('queue')} | {row.get('created_at')} | {row.get('duration')}"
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
        thread = threading.Thread(target=self._load_player_account, args=(puuid,), daemon=True)
        thread.start()

    def _load_player_account(self, puuid: str) -> None:
        if self._client is None:
            return
        summoner = _safe_lcu_call(lambda: self._client.get(f"/lol-summoner/v2/summoners/puuid/{puuid}"))
        ranked = _safe_lcu_call(lambda: self._client.ranked_stats(puuid))
        self._queue.put(("player", {"kind": "account", "puuid": puuid, "summoner": summoner, "ranked": ranked}))

    def _set_match_metrics(self, total: int, wins: int, losses: int, avg_kda: float | None) -> None:
        win_rate = f"{wins / total:.0%}" if total else "-"
        self.match_metric_vars["total"].set(str(total))
        self.match_metric_vars["win_rate"].set(win_rate)
        self.match_metric_vars["wins"].set(str(wins))
        self.match_metric_vars["losses"].set(str(losses))
        self.match_metric_vars["avg_kda"].set(f"{avg_kda:.2f}" if avg_kda is not None else "-")

    def _set_loading_state(self, is_loading: bool) -> None:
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
        try:
            raw = self._client.champion_icon(champion_id)
            data = base64.b64encode(raw).decode("ascii")
            return tk.PhotoImage(data=data)
        except Exception:
            return None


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


def _live_context(gameflow: Any, champ_select: Any, current_puuid: str) -> dict[str, Any] | None:
    phase = gameflow.get("phase") if isinstance(gameflow, dict) else None
    if phase not in {"ChampSelect", "InProgress", "GameStart", "ReadyCheck"} and not isinstance(champ_select, dict):
        return None

    participants = _live_participants_from_champ_select(champ_select) if isinstance(champ_select, dict) else []
    queue_id = _queue_id(champ_select.get("gameData", {}).get("queue", {}).get("id")) if isinstance(champ_select, dict) else None
    selected_champion_id = _selected_champion_id(champ_select, current_puuid) if isinstance(champ_select, dict) else None

    if not participants and isinstance(gameflow, dict):
        participants = _live_participants_from_gameflow(gameflow)
        queue_id = queue_id or _queue_id(gameflow.get("gameData", {}).get("queue", {}).get("id"))
        if selected_champion_id is None:
            selected_champion_id = _selected_champion_from_participants(participants, current_puuid)

    if not participants:
        return None

    return {
        "phase": phase or "ChampSelect",
        "queue_id": queue_id,
        "queue_label": _BATTLE_TYPE_NAMES.get(queue_id, f"Queue {queue_id}" if queue_id else "-"),
        "selected_champion_id": selected_champion_id,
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
    seen: set[str] = set()
    for participant in participants:
        key = str(participant.get("puuid") or participant.get("summonerId") or len(result))
        if key in seen:
            continue
        seen.add(key)
        result.append(participant)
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
            participants.append(
                {
                    "team": "对局",
                    "puuid": player.get("puuid"),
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


def _selected_champion_id(session: dict[str, Any], current_puuid: str) -> int | None:
    local_cell_id = session.get("localPlayerCellId")
    for player in session.get("myTeam", []) if isinstance(session.get("myTeam"), list) else []:
        if not isinstance(player, dict):
            continue
        if player.get("cellId") == local_cell_id or player.get("puuid") == current_puuid:
            return _number(player.get("championId")) or _number(player.get("championPickIntent")) or None
    return None


def _selected_champion_from_participants(participants: list[dict[str, Any]], current_puuid: str) -> int | None:
    for player in participants:
        if str(player.get("puuid") or "") == current_puuid:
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
    if not isinstance(matches, dict):
        return {"error": "近期对局返回格式不是对象。"}

    if matches.get("error"):
        return {"error": str(matches["error"])}

    games = matches.get("games", {})
    game_list = games.get("games") if isinstance(games, dict) else None
    if not isinstance(game_list, list):
        return {"error": "近期对局返回中没有 games.games 列表。"}

    normalized = []
    for game in game_list:
        participant = _find_current_participant(game, puuid)
        stats = participant.get("stats", {}) if isinstance(participant, dict) else {}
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
                "kills": kills,
                "deaths": deaths,
                "assists": assists,
                "kda": _kda(kills, deaths, assists),
                "kda_text": _format_kda(kills, deaths, assists),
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
            if isinstance(participant, dict) and participant.get("participantId") == participant_id:
                return participant

    for participant in participants:
        if not isinstance(participant, dict):
            continue
        player_puuid = participant.get("puuid") or participant.get("player", {}).get("puuid")
        if puuid and player_puuid == puuid:
            return participant

    return participants[0] if isinstance(participants[0], dict) else {}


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
            return participant_id if isinstance(participant_id, int) else None
    return None


def _extract_detail_participants(detail: Any) -> list[dict[str, Any]]:
    if not isinstance(detail, dict):
        return []

    participants = _participants_from_game(detail)
    if participants:
        return participants

    game = detail.get("game")
    if isinstance(game, dict):
        participants = _participants_from_game(game)
        if participants:
            return participants

    games = detail.get("games")
    if isinstance(games, dict):
        nested_games = games.get("games")
        if isinstance(nested_games, list) and nested_games:
            first_game = nested_games[0]
            if isinstance(first_game, dict):
                participants = _participants_from_game(first_game)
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
            identity_player = identity_map.get(participant.get("participantId"))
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
            result[identity.get("participantId")] = player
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
    if not matches:
        return None
    return sum(float(item["kda"]) for item in matches) / len(matches)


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
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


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
