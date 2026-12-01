"""Read ARAMKit's public, versioned statistics. Never receives LCU credentials."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen, build_opener, ProxyHandler


class AramKitError(RuntimeError):
    pass


class AramKitClient:
    HOSTS = ("https://data.aramkit.cn", "https://data.aramkit.com")

    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}
        self._version: dict = {}
        self._version_time = 0.0
        self._direct_opener = build_opener(ProxyHandler({}))

    def _open(self, request):
        try:
            return urlopen(request, timeout=15)
        except HTTPError:
            # HTTP errors are server responses, not a broken proxy connection.
            raise
        except (URLError, OSError):
            # A stopped local proxy must not make the public data unavailable.
            # Keep normal TLS verification and never change system proxy settings.
            return self._direct_opener.open(request, timeout=15)

    def _get(self, path: str, *, cache: bool = True) -> Any:
        if cache and path in self._cache:
            return self._cache[path]
        if ".." in path or ":" in path or path.startswith("/"):
            raise AramKitError("无效的数据路径")
        errors = []
        for host in self.HOSTS:
            try:
                request = Request(host + "/" + path, headers={
                    "User-Agent": "LoL-LCU-Desktop/1.0", "Accept": "application/json",
                    "Referer": "https://aramkit.cn/",
                })
                with self._open(request) as response:
                    data = json.load(response)
                if not isinstance(data, dict):
                    raise ValueError("数据格式不是对象")
                if cache:
                    # Bound memory when switching through many champions.
                    if len(self._cache) >= 48:
                        self._cache.clear()
                    self._cache[path] = data
                return data
            except Exception as exc:
                errors.append(f"{host}: {exc}")
        raise AramKitError("ARAMKit 数据暂时无法读取，请稍后重试。\n" + "\n".join(errors))

    def version(self) -> dict:
        if not self._version or time.monotonic() - self._version_time > 900:
            manifest = self._get("data/versions.json", cache=False)
            row = next((v for v in manifest.get("versions", [])
                        if v.get("version") == manifest.get("latest")), None)
            if not row or not row.get("dataPath") or not row.get("resourcePath"):
                raise AramKitError("ARAMKit 版本索引格式已变化")
            self._version, self._version_time = row, time.monotonic()
        return dict(self._version)

    def load(self, champion_id: int) -> "ChampionData":
        version = self.version()
        paths = {name: f"{version['resourcePath']}/zh-CN/resources/{name}.json"
                 for name in ("champions", "items", "augments", "summoner-spells", "archetypes")}
        paths["detail"] = f"{version['dataPath']}/stats/all/champion-details/{int(champion_id)}.json"
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {key: pool.submit(self._get, path) for key, path in paths.items()}
            loaded = {key: future.result() for key, future in futures.items()}
        detail = loaded.pop("detail")
        if detail.get("champion", {}).get("id") != champion_id:
            raise AramKitError("该英雄暂无统计，或数据格式已变化")
        return ChampionData(version, detail, loaded)

    def load_single_augments(self, data: "ChampionData") -> dict:
        return self._get(f"{data.version['dataPath']}/stats/all/champion-details/"
                         f"{data.champion_id}-single-augments.json")


def ranked(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (r.get("rank") or 10**9))


def percent(value: Any) -> str:
    return "—" if value is None else f"{float(value) * 100:.2f}%"


def benefit(row: dict, baseline: float | None) -> str:
    if row.get("winRate") is None or baseline is None:
        return "—"
    return f"{(row['winRate'] - baseline) * 100:+.2f}"


def page_slice(rows: list, page: int, size: int = 10) -> tuple[list, int, int]:
    pages = max(1, (len(rows) + size - 1) // size)
    page = max(1, min(page, pages))
    return rows[(page - 1) * size:page * size], page, pages


@dataclass
class ChampionData:
    version: dict
    detail: dict
    resources: dict
    single: dict | None = None

    @property
    def champion_id(self) -> int:
        return self.detail["champion"]["id"]

    @property
    def champion(self) -> dict:
        return self.resources["champions"].get(str(self.champion_id), {})

    @property
    def baseline(self) -> float | None:
        return self.detail["champion"].get("stats", {}).get("winRate")

    def name(self, resource: str, value: Any) -> str:
        item_id = value.get("id") if isinstance(value, dict) else value
        return self.resources.get(resource, {}).get(str(item_id), {}).get("name", f"#{item_id}")

    def names(self, resource: str, values: list) -> str:
        return " + ".join(self.name(resource, value) for value in values)

    def augments(self, rarity: str = "all", stage: str = "all") -> list[dict]:
        source = self.detail.get("augments", {})
        rows = source.get("all", []) if stage == "all" else source.get("stages", {}).get(stage, [])
        return ranked([r for r in rows if rarity == "all" or
                       self.resources["augments"].get(str(r["id"]), {}).get("rarity") == rarity])

    def build_scope(self, augment_id: str = "") -> dict:
        if augment_id:
            return next((r for r in (self.single or {}).get("builds", [])
                         if str(r.get("augmentId")) == augment_id), {})
        builds = self.detail.get("builds", {})
        return builds.get("unfiltered", builds)

    def archetypes(self, augment_id: str = "") -> list[dict]:
        return ranked(self.build_scope(augment_id).get("archetypes", []))

    def profiles(self, archetype: str, augment_id: str = "") -> list[dict]:
        row = next((a for a in self.archetypes(augment_id) if a.get("key") == archetype), {})
        return ranked(row.get("profiles", []))[:5]

    def search_augments(self, query: str) -> list[tuple[str, str]]:
        query = query.strip().casefold()
        ids = {str(r['augmentId']) for r in (self.single or {}).get("builds", [])}
        return [(key, self.name("augments", key)) for key in sorted(ids)
                if not query or query in key or query in self.name("augments", key).casefold()]

    def items(self) -> list[dict]:
        items = self.detail.get("items", {})
        return ranked(items.get("unfiltered", items).get("all", []))

    def balance_text(self) -> str:
        balance = self.champion.get("balance", {})
        labels = {"damageDealt": "造成伤害", "damageTaken": "承受伤害", "healing": "治疗效果",
                  "shielding": "护盾效果", "abilityHaste": "技能急速", "attackSpeed": "攻击速度",
                  "energyRegen": "能量回复", "tenacity": "韧性"}
        lines = []
        for item in balance.get("modifiers", []):
            value = item.get("value", 0)
            text = f"{value:+g}" if item.get("unit") == "number" else f"{value * 100:+g}%"
            lines.append(f"{labels.get(item['key'], item['key'])}：{text}")
        for ability in balance.get("abilityChanges", []):
            lines.append(f"{ability.get('key', '')} {ability.get('ability', '')}")
            lines.extend(ability.get("lines", []))
        return "\n".join(lines) or "网站未列出该英雄的海克斯大乱斗调整。"
