from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk
import webbrowser

from app.aramkit import AramKitClient, ChampionData, benefit, page_slice, percent, ranked


class StatsTable(ttk.Frame):
    """Fixed row count, source ranks and explicit pagination."""

    def __init__(self, parent, title: str, size: int = 10, paginate: bool = True):
        super().__init__(parent, padding=(0, 4))
        self.rows = []
        self.page = 1
        self.size = size
        self.labeler = str
        self.baseline = None
        ttk.Label(self, text=title, font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w", pady=(0, 6))
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        columns = ("rank", "name", "win", "pick", "benefit", "sample")
        self.tree = ttk.Treeview(body, columns=columns, show="headings", height=size,
                                 selectmode="browse", style="Aram.Treeview")
        for key, title, width in zip(columns, ("排名", "名称 / 方案", "胜率", "选取率", "收益率（百分点）", "样本数"),
                                     (48, 350, 80, 80, 130, 90)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=width if key != "name" else 160,
                             stretch=key == "name", anchor="w" if key == "name" else "center")
        self.tree.tag_configure("positive", foreground="#147d58")
        self.tree.tag_configure("negative", foreground="#b64051")
        self.tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        footer = ttk.Frame(self)
        footer.pack(fill="x", pady=(4, 0))
        self.info = tk.StringVar()
        ttk.Label(footer, textvariable=self.info).pack(side="left")
        self.previous = ttk.Button(footer, text="上一页", command=lambda: self.turn(-1))
        self.next = ttk.Button(footer, text="下一页", command=lambda: self.turn(1))
        if paginate:
            self.next.pack(side="right")
            self.previous.pack(side="right", padx=6)

    def set_rows(self, rows, labeler, baseline, reset=True):
        self.rows, self.labeler, self.baseline = rows, labeler, baseline
        if reset:
            self.page = 1
        self.render()

    def render(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        visible, self.page, pages = page_slice(self.rows, self.page, self.size)
        for index, row in enumerate(visible):
            delta = benefit(row, self.baseline)
            self.tree.insert("", "end", iid=str(index), values=(row.get("rank", "—"), self.labeler(row),
                percent(row.get("winRate")), percent(row.get("pickRate")), delta,
                f"{row['sampleCount']:,}" if row.get("sampleCount") is not None else "—"),
                tags=("positive" if delta.startswith("+") else "negative" if delta.startswith("-") else "",))
        self.info.set(f"第 {self.page} / {pages} 页 · 共 {len(self.rows)} 条" if self.rows else "暂无符合条件的数据")
        self.previous.configure(state="normal" if self.page > 1 else "disabled")
        self.next.configure(state="normal" if self.page < pages else "disabled")

    def turn(self, delta):
        self.page += delta
        self.render()

    def selected(self):
        selection = self.tree.selection()
        if not selection:
            return None
        index = (self.page - 1) * self.size + int(selection[0])
        return self.rows[index] if index < len(self.rows) else None


class AramKitPopup(tk.Toplevel):
    def __init__(self, master, client: AramKitClient, champion_id: int, on_detect=None):
        super().__init__(master)
        self.client = client
        self.data: ChampionData | None = None
        self.champion_id = champion_id
        self._generation = 0
        self._results = queue.Queue()
        self._poll_id = None
        self.augment_id = ""
        self.search_results = []
        self.profile = None
        self.title("海克斯大乱斗 · ARAMKit")
        self.geometry("1180x900")
        self.minsize(1000, 760)
        ttk.Style(self).configure("Aram.Treeview", rowheight=27, font=("Microsoft YaHei UI", 9))
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        outer = ttk.Frame(self, padding=16)
        outer.pack(fill="both", expand=True)
        header = ttk.Frame(outer)
        header.pack(fill="x")
        self.heading = tk.StringVar(value="正在读取英雄数据…")
        ttk.Label(header, textvariable=self.heading, font=("Microsoft YaHei UI", 18, "bold")).pack(side="left")
        ttk.Button(header, text="查看来源网页", command=self.open_source).pack(side="right")
        ttk.Button(header, text="重新加载", command=lambda: self.load(self.champion_id)).pack(side="right", padx=8)
        self.detect_button = ttk.Button(header, text="检测当前英雄", command=on_detect,
                                       state="normal" if on_detect else "disabled")
        self.detect_button.pack(side="right", padx=8)
        self.detection_status = tk.StringVar(value="每 5 秒自动检测当前英雄；也可点击“检测当前英雄”立即检查。")
        ttk.Label(outer, textvariable=self.detection_status).pack(anchor="w", pady=(8, 0))
        self.summary = tk.StringVar()
        ttk.Label(outer, textvariable=self.summary, font=("Microsoft YaHei UI", 11)).pack(anchor="w", pady=8)
        self.status = tk.StringVar()
        ttk.Label(outer, textvariable=self.status, wraplength=1100).pack(anchor="w", pady=(0, 8))
        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill="both", expand=True)
        self.load(champion_id)
        self._poll_id = self.after(100, self._drain)

    def set_detection_status(self, message, busy=False):
        self.detection_status.set(message)
        self.detect_button.configure(state="disabled" if busy else "normal")

    def destroy(self):
        self._generation += 1
        if self._poll_id:
            self.after_cancel(self._poll_id)
            self._poll_id = None
        super().destroy()

    def open_source(self):
        slug = self.data.champion.get("slug") if self.data else None
        webbrowser.open("https://aramkit.cn/zh-CN/champions/" + slug if slug else "https://aramkit.cn/zh-CN")

    def load(self, champion_id):
        self.champion_id = int(champion_id)
        self._generation += 1
        generation = self._generation
        self.data = None
        self.augment_id = ""
        for child in self.notebook.winfo_children():
            child.destroy()
        self.heading.set(f"英雄 #{champion_id} · 正在加载")
        self.summary.set("")
        self.status.set("正在读取 ARAMKit 最新版本统计；加载期间窗口仍可操作。")

        def worker():
            try:
                data = self.client.load(champion_id)
                self._results.put((generation, "data", data))
                try:
                    single = self.client.load_single_augments(data)
                    self._results.put((generation, "single", single))
                except Exception as exc:
                    self._results.put((generation, "single_error", str(exc)))
            except Exception as exc:
                self._results.put((generation, "error", str(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def _drain(self):
        try:
            while True:
                generation, kind, payload = self._results.get_nowait()
                if generation != self._generation:
                    continue
                if kind == "data":
                    self.data = payload
                    self._build()
                elif kind == "single" and self.data:
                    self.data.single = payload
                    self.search_entry.configure(state="normal")
                    self.search_hint.set("输入海克斯名称或编号，点击匹配结果即可筛选；清空筛选可恢复全部样本。")
                    self._search()
                elif kind == "single_error":
                    self.search_hint.set("指定海克斯数据加载失败；其他统计可用。点击顶部“重新加载”重试。")
                elif kind == "error":
                    self.heading.set(f"英雄 #{self.champion_id} · 数据加载失败")
                    self.status.set(payload)
        except queue.Empty:
            pass
        except Exception as exc:
            self.status.set(f"攻略显示失败（{type(exc).__name__}），请点击“重新加载”重试。")
        finally:
            self._poll_id = self.after(100, self._drain)

    def _tab(self, title):
        frame = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(frame, text=title)
        return frame

    def _build(self):
        d = self.data
        hero = d.detail["champion"]
        stats = hero.get("stats", {})
        self.heading.set(f"{d.champion.get('name', '')} · {d.champion.get('title', '')}")
        self.summary.set(f"评级 {hero.get('tier', '—')}     排名 #{hero.get('rank', '—')}     "
                         f"胜率 {percent(stats.get('winRate'))}     选取率 {percent(stats.get('pickRate'))}     "
                         f"样本 {stats.get('sampleCount', 0):,} 场")
        self.status.set(f"来源 ARAMKit · 版本 {d.version['version']} · 数据日期 {d.version.get('dataDate', '—')} · 全部对局样本\n"
                        "按网站排名排序；收益率为胜率相对基准的百分点差。小样本结果请结合样本数判断。")
        aug = self._tab("海克斯排行")
        filters = ttk.Frame(aug)
        filters.pack(fill="x", pady=(0, 8))
        self.rarity = tk.StringVar(value="全部品质")
        self.stage = tk.StringVar(value="全阶段")
        for label, var, choices in (("品质", self.rarity, ["全部品质", "棱彩", "黄金", "白银"]),
                                    ("阶段", self.stage, ["全阶段", "1阶段", "2阶段", "3阶段", "4阶段"])):
            ttk.Label(filters, text=label).pack(side="left", padx=(0, 6))
            box = ttk.Combobox(filters, textvariable=var, values=choices, state="readonly", width=12)
            box.pack(side="left", padx=(0, 18))
            box.bind("<<ComboboxSelected>>", lambda e: self._augments())
        self.aug_table = StatsTable(aug, "海克斯 · 每页 20 条", 20)
        self.aug_table.tree.configure(height=10)
        self.aug_table.pack(fill="both", expand=True)
        ttk.Label(aug, text="收益率基准：当前英雄整体胜率。筛选后保留网站原始排名。", wraplength=1000).pack(anchor="w", pady=8)
        self._augments()

        info = self._tab("英雄调整与技能")
        adjustment = ttk.LabelFrame(info, text="海克斯大乱斗调整", padding=8)
        adjustment.pack(fill="both", expand=True, pady=(0, 6))
        text = tk.Text(adjustment, height=5, wrap="word", font=("Microsoft YaHei UI", 10), relief="flat")
        scroll = ttk.Scrollbar(adjustment, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)
        text.insert("1.0", d.balance_text())
        text.configure(state="disabled")
        for title, rows, labeler in (
            ("推荐召唤师技能 · 前三", d.detail.get("summoners", []), lambda r: d.names("summoner-spells", r.get("spells", []))),
            ("推荐技能加点 · 前三（技能优先级）", d.detail.get("skills", []), lambda r: r.get("order", "—")),
        ):
            table = StatsTable(info, title, 3, False)
            table.pack(fill="x", pady=4)
            table.set_rows(ranked(rows)[:3], labeler, d.baseline)

        build_tab = self._tab("核心出装")
        canvas = tk.Canvas(build_tab, highlightthickness=0, bg="#f5f7fb")
        scrollbar = ttk.Scrollbar(build_tab, orient="vertical", command=canvas.yview)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        builds = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=builds, anchor="nw")
        builds.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        filters = ttk.Frame(builds)
        filters.pack(fill="x")
        ttk.Label(filters, text="玩法").pack(side="left")
        self.archetype = tk.StringVar()
        self.archetype_box = ttk.Combobox(filters, textvariable=self.archetype, state="readonly", width=16)
        self.archetype_box.pack(side="left", padx=8)
        self.archetype_box.bind("<<ComboboxSelected>>", lambda e: self._profiles())
        ttk.Label(filters, text="指定海克斯").pack(side="left", padx=(16, 6))
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(filters, textvariable=self.search_var, width=28, state="disabled")
        self.search_entry.pack(side="left")
        self.search_entry.bind("<KeyRelease>", lambda e: self._search())
        ttk.Button(filters, text="清空筛选", command=self._clear_augment).pack(side="left", padx=8)
        self.search_hint = tk.StringVar(value="正在加载指定海克斯的出装统计…")
        ttk.Label(builds, textvariable=self.search_hint).pack(anchor="w", pady=4)
        self.matches = tk.Listbox(builds, height=3, exportselection=False, font=("Microsoft YaHei UI", 9))
        self.matches.pack(fill="x")
        self.matches.bind("<<ListboxSelect>>", self._choose_augment)
        self.core_table = StatsTable(builds, "核心出装 · 前五套（点击方案查看出门装和鞋子）", 5, False)
        self.core_table.pack(fill="x")
        self.core_table.tree.bind("<<TreeviewSelect>>", lambda e: self._profile_selected())
        routes = ttk.Frame(builds)
        routes.pack(fill="x", pady=4)
        ttk.Label(routes, text="购买顺序").pack(side="left")
        self.route_var = tk.StringVar()
        self.route_box = ttk.Combobox(routes, textvariable=self.route_var, state="readonly", width=80)
        self.route_box.pack(side="left", padx=8)
        self.route_box.bind("<<ComboboxSelected>>", lambda e: self._route_selected())
        self.route_note = tk.StringVar()
        ttk.Label(builds, textvariable=self.route_note).pack(anchor="w")
        # Compact rows keep all three sections visible at the default window size.
        self.starters = StatsTable(builds, "出门装 · 前三", 3, False)
        self.starters.pack(fill="x")
        self.boots = StatsTable(builds, "鞋子 · 前五", 5, False)
        self.boots.pack(fill="both", expand=True)
        self._archetypes()

        items = self._tab("成装排行")
        self.item_scope = tk.StringVar(value="英雄全部成装")
        box = ttk.Combobox(items, textvariable=self.item_scope, state="readonly", width=30,
                          values=["英雄全部成装", "当前核心方案的后续成装"])
        box.pack(anchor="w", pady=(0, 8))
        box.bind("<<ComboboxSelected>>", lambda e: self._items())
        self.item_table = StatsTable(items, "成装 · 每页 10 条")
        self.item_table.pack(fill="both", expand=True)
        self.item_note = tk.StringVar()
        ttk.Label(items, textvariable=self.item_note).pack(anchor="w", pady=8)
        self._items()
        combos = self._tab("海克斯组合")
        table = StatsTable(combos, "海克斯组合 · 每页 5 条", 5)
        table.pack(fill="both", expand=True)
        table.set_rows(ranked(d.detail.get("augmentCombinations", [])),
                       lambda r: d.names("augments", r.get("augmentIds", [])), d.baseline)
        ttk.Label(combos, text="收益率基准：英雄整体胜率。仅展示网站提供的组合，未提供的组合不作推算。").pack(anchor="w", pady=8)

    def _augments(self):
        rarity = {"全部品质": "all", "棱彩": "prismatic", "黄金": "gold", "白银": "silver"}[self.rarity.get()]
        stage = "all" if self.stage.get() == "全阶段" else self.stage.get()[0]
        self.aug_table.set_rows(self.data.augments(rarity, stage),
                               lambda r: self.data.name("augments", r) + f"  [{r.get('tier', '—')}]", self.data.baseline)

    def _search(self):
        self.search_results = self.data.search_augments(self.search_var.get())
        self.matches.delete(0, "end")
        for key, name in self.search_results:
            self.matches.insert("end", f"{name}  ·  #{key}")
        if self.data.single is not None:
            selected = self.data.name("augments", self.augment_id) if self.augment_id else "全部样本"
            self.search_hint.set(f"当前筛选：{selected} · 匹配 {len(self.search_results)} 个海克斯（点击选择）")

    def _choose_augment(self, event=None):
        selection = self.matches.curselection()
        if selection and selection[0] < len(self.search_results):
            self.augment_id, name = self.search_results[selection[0]]
            self.search_hint.set(f"当前筛选：{name} · 以下出装仅使用包含该海克斯的样本")
            self._archetypes()

    def _clear_augment(self):
        self.augment_id = ""
        self.search_var.set("")
        self._search()
        self._archetypes()

    def _archetypes(self):
        self.archetype_rows = self.data.archetypes(self.augment_id)
        labels = [self.data.name("archetypes", a["key"]) for a in self.archetype_rows]
        previous = self.archetype.get()
        self.archetype_box.configure(values=labels)
        self.archetype.set(previous if previous in labels else labels[0] if labels else "暂无玩法")
        self._profiles()

    def _profiles(self):
        index = self.archetype_box.current()
        key = self.archetype_rows[index]["key"] if index >= 0 else ""
        rows = self.data.profiles(key, self.augment_id)
        self.core_table.set_rows(rows, lambda r: self.data.names("items", r.get("itemSet", [])), self.data.baseline)
        self.profile = rows[0] if rows else None
        if rows:
            self.core_table.tree.selection_set("0")
        self._routes()

    def _profile_selected(self):
        self.profile = self.core_table.selected()
        self._routes()

    def _routes(self):
        self.route_rows = ranked((self.profile or {}).get("routes", []))
        labels = [f"#{r.get('rank', i + 1)}  " + self.data.names("items", r.get("purchaseOrder", []))
                  for i, r in enumerate(self.route_rows)]
        self.route_box.configure(values=labels)
        self.route_var.set(labels[0] if labels else "暂无购买顺序数据")
        self._route_selected()

    def _route_selected(self):
        index = self.route_box.current()
        self.route = self.route_rows[index] if index >= 0 else {}
        baseline = (self.profile or {}).get("winRate")
        self.route_note.set(f"出门装、鞋子及后续成装收益率基准：当前核心方案胜率 {percent(baseline)}")
        self.starters.set_rows(ranked(self.route.get("starters", []))[:3],
                               lambda r: self.data.names("items", r.get("items", [])), baseline)
        self.boots.set_rows(ranked(self.route.get("boots", []))[:5],
                            lambda r: self.data.name("items", r.get("item", {})), baseline)
        if hasattr(self, "item_table") and self.item_table.winfo_exists():
            self._items()

    def _items(self):
        if self.item_scope.get() == "英雄全部成装":
            self.item_table.set_rows(self.data.items(), lambda r: self.data.name("items", r), self.data.baseline)
            self.item_note.set("全部样本 · 收益率基准：英雄整体胜率")
        else:
            self.item_table.set_rows(ranked(self.route.get("laterItems", [])),
                                    lambda r: self.data.name("items", r.get("item", {})),
                                    (self.profile or {}).get("winRate"))
            self.item_note.set("随“核心出装”页的玩法、指定海克斯、核心方案和购买顺序联动。")
