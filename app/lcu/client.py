from __future__ import annotations

from dataclasses import asdict
import base64
import errno
import json
import ssl
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen, build_opener, ProxyHandler, HTTPSHandler

from app.lcu.discovery import LcuCredentials
from app.lcu.sgp import SgpClient, SgpError
from app.lcu.matches import extract_games


class LcuRequestError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, connection_lost: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.connection_lost = connection_lost


def _connection_error(exc: Exception) -> LcuRequestError:
    reason = getattr(exc, "reason", exc)
    refused = (isinstance(reason, ConnectionRefusedError)
               or getattr(reason, "errno", None) in {errno.ECONNREFUSED, 10061}
               or getattr(reason, "winerror", None) == 10061)
    if refused:
        return LcuRequestError("客户端连接已失效，正在等待重新连接。请确认英雄联盟客户端已启动并登录。",
                               connection_lost=True)
    return LcuRequestError(f"无法连接 LCU: {reason}")


class LcuClient:
    def __init__(self, credentials: LcuCredentials, timeout: float = 8) -> None:
        self.credentials = credentials
        self.base_url = f"{credentials.protocol}://127.0.0.1:{credentials.port}"
        self._ssl_context = ssl._create_unverified_context()
        self.timeout = timeout
        # Local client traffic must not be routed through a system proxy.
        self._opener = build_opener(ProxyHandler({}), HTTPSHandler(context=self._ssl_context))
        auth = base64.b64encode(f"riot:{credentials.password}".encode("utf-8")).decode("ascii")
        self._headers = {
            "Accept": "application/json",
            "Authorization": f"Basic {auth}",
            "User-Agent": "LoL-LCU-Desktop-MVP",
        }

    def get(self, path: str) -> Any:
        if not path.startswith("/"):
            path = "/" + path
        request = Request(self.base_url + path, headers=self._headers, method="GET")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                body = response.read()
                if not body:
                    return None
                return json.loads(body.decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise LcuRequestError(f"LCU HTTP {exc.code} for {path}: {detail}", exc.code) from exc
        except (URLError, OSError) as exc:
            raise _connection_error(exc) from exc
        except json.JSONDecodeError as exc:
            raise LcuRequestError(f"LCU 返回了非 JSON 数据: {path}") from exc

    def get_bytes(self, path: str) -> bytes:
        if not path.startswith("/"):
            path = "/" + path
        headers = dict(self._headers)
        headers["Accept"] = "*/*"
        request = Request(self.base_url + path, headers=headers, method="GET")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise LcuRequestError(f"LCU HTTP {exc.code} for {path}: {detail}", exc.code) from exc
        except (URLError, OSError) as exc:
            raise _connection_error(exc) from exc

    def champion_icon(self, champion_id: int | str) -> bytes:
        return self.get_bytes(f"/lol-game-data/assets/v1/champion-icons/{champion_id}.png")

    def current_summoner(self) -> dict[str, Any]:
        return self.get("/lol-summoner/v1/current-summoner")

    def gameflow_session(self) -> dict[str, Any] | None:
        return self.get("/lol-gameflow/v1/session")

    def champ_select_session(self) -> dict[str, Any] | None:
        return self.get("/lol-champ-select/v1/session")

    def summoner_by_id(self, summoner_id: int | str) -> dict[str, Any] | None:
        return self.get(f"/lol-summoner/v1/summoners/{summoner_id}")

    def summoner_by_puuid(self, puuid: str) -> dict[str, Any] | None:
        return self.get(f"/lol-summoner/v2/summoners/puuid/{quote(puuid, safe='')}")

    def search_summoner(self, query: str) -> dict[str, Any]:
        query = query.strip().replace("＃", "#")
        if not query or query.count("#") > 1:
            raise LcuRequestError("请输入玩家名称或完整的 玩家名#编号。")
        if "#" in query:
            name, tag = (part.strip() for part in query.split("#", 1))
            if not name or not tag:
                raise LcuRequestError("玩家名和 # 后的编号都不能为空。")
            alias = self.get("/lol-summoner/v1/alias/lookup?" + urlencode({"gameName": name, "tagLine": tag}))
            if not isinstance(alias, dict) or alias.get("errorCode") or not alias.get("puuid"):
                raise LcuRequestError("未找到该玩家，请检查名称、编号和当前登录大区。")
            result = self.summoner_by_puuid(alias["puuid"])
            if isinstance(result, dict) and result.get("puuid") != alias["puuid"]:
                raise LcuRequestError("玩家资料身份不匹配，请重试。")
        else:
            result = self.get("/lol-summoner/v1/summoners?" + urlencode({"name": query}))
        if not isinstance(result, dict) or result.get("errorCode") or not result.get("puuid"):
            raise LcuRequestError("未找到该玩家，请输入完整的 玩家名#编号，并确认登录大区。")
        return result

    def champion_summary(self) -> list[dict[str, Any]] | dict[str, Any] | None:
        return self.get("/lol-game-data/assets/v1/champion-summary.json")

    def ranked_stats(self, puuid: str) -> dict[str, Any] | None:
        return self.get(f"/lol-ranked/v1/ranked-stats/{puuid}")

    def match_history(self, puuid: str, begin_index: int = 0, end_index: int = 20) -> dict[str, Any] | None:
        return self.get(
            f"/lol-match-history/v1/products/lol/{puuid}/matches"
            f"?begIndex={begin_index}&endIndex={end_index}"
        )

    def current_summoner_match_history(self, begin_index: int = 0, end_index: int = 20) -> dict[str, Any] | None:
        return self.get(f"/lol-match-history/v1/products/lol/current-summoner/matches?begIndex={begin_index}&endIndex={end_index}")

    def match_history_v2_matchlist(self, begin_index: int = 0, end_index: int = 20) -> dict[str, Any] | None:
        return self.get(f"/lol-match-history/v2/matchlist?begIndex={begin_index}&endIndex={end_index}")

    def match_history_v1_matchlist(self, begin_index: int = 0, end_index: int = 20) -> dict[str, Any] | None:
        return self.get(f"/lol-match-history/v1/matchlist?begIndex={begin_index}&endIndex={end_index}")

    def game_detail(self, game_id: int | str) -> dict[str, Any] | None:
        return self.get(f"/lol-match-history/v1/games/{game_id}")

    def full_match_history(self, puuid: str, page_size: int = 20, max_pages: int = 10,
                           enhanced: bool = False) -> dict[str, Any] | None:
        if not puuid or page_size < 1 or max_pages < 1:
            raise ValueError("战绩查询参数无效")
        sources = [
            ("lol-match-history products by puuid",
             lambda begin, end: self.match_history(puuid, begin_index=begin, end_index=end)),
        ]
        # Unscoped matchlists are only valid after verifying the requested identity.
        try:
            current = self.current_summoner()
        except LcuRequestError:
            current = None
        if isinstance(current, dict) and current.get("puuid") == puuid:
            sources.extend([
            (
                "lol-match-history current-summoner",
                lambda begin, end: self.current_summoner_match_history(begin_index=begin, end_index=end),
            ),
            (
                "lol-match-history v2 matchlist",
                lambda begin, end: self.match_history_v2_matchlist(begin_index=begin, end_index=end),
            ),
            (
                "lol-match-history v1 matchlist",
                lambda begin, end: self.match_history_v1_matchlist(begin_index=begin, end_index=end),
            ),
            ])
        results = []
        if enhanced:
            try:
                sgp = SgpClient(self)
                sources.insert(0, ("国服 SGP", lambda begin, end: sgp.match_history(puuid, begin, end)))
            except (SgpError, LcuRequestError) as exc:
                results.append(_match_history_error("国服 SGP", exc))
        for source_name, fetch_page in sources:
            try:
                result = self._paged_match_history(source_name, fetch_page, page_size=page_size, max_pages=max_pages)
            except (LcuRequestError, SgpError) as exc:
                results.append(_match_history_error(source_name, exc))
                continue
            if result is not None:
                results.append(result)
                # A valid source already contains the requested player's history.
                # Do not block display by fetching the same history from every fallback.
                if _match_history_game_count(result):
                    break

        if not results:
            return {"games": {"games": [], "gameCount": 0}}

        best = max(results, key=_match_history_game_count)
        games = best.get("games")
        if isinstance(games, dict):
            games["sourceResults"] = [_match_history_result_summary(result) for result in results]
        if not _match_history_game_count(best) and any(r.get("games", {}).get("error") for r in results):
            best["error"] = "；".join(f"{r['games']['source']}：{r['games']['error']}"
                                     for r in results if r.get("games", {}).get("error"))
            server_codes = sorted({r["games"]["httpStatus"] for r in results
                                   if 500 <= (r.get("games", {}).get("httpStatus") or 0) < 600})
            if server_codes:
                codes = " / ".join(str(code) for code in server_codes)
                best["error"] = (f"战绩查询失败：服务返回 HTTP {codes}，本次未取得战绩。"
                                 "请稍后点击刷新，并检查游戏客户端的战绩页是否能加载。")
        return best

    def _paged_match_history(self, source_name: str, fetch_page: Any, page_size: int, max_pages: int) -> dict[str, Any] | None:
        merged: dict[str, Any] | None = None
        merged_games: list[dict[str, Any]] = []
        seen_game_ids: set[str] = set()
        pages_fetched = 0
        stop_reason = "max_pages"

        for page in range(max_pages):
            begin_index = page * page_size
            end_index = begin_index + page_size
            try:
                page_data = fetch_page(begin_index, end_index)
            except (LcuRequestError, SgpError):
                if merged is None:
                    raise
                stop_reason = "request_error"
                break

            try:
                page_games = extract_games(page_data)
            except ValueError as exc:
                if merged is None:
                    raise LcuRequestError(str(exc)) from exc
                stop_reason = "invalid_page"
                break
            if not page_games:
                stop_reason = "empty_page"
                break

            pages_fetched += 1
            if merged is None:
                merged = {"games": {}}

            added_count = 0
            for game in page_games:
                if not isinstance(game, dict):
                    continue
                game_id = str(game.get("gameId", ""))
                if not game_id:
                    game_id = str(game.get("game_id", ""))
                if game_id and game_id in seen_game_ids:
                    continue
                if game_id:
                    seen_game_ids.add(game_id)
                merged_games.append(game)
                added_count += 1

            if added_count == 0:
                stop_reason = "duplicate_page"
                break
            if len(page_games) < page_size:
                stop_reason = "short_page"
                break

        if merged is None:
            return None

        games = merged["games"]
        games["games"] = merged_games
        games["gameCount"] = len(merged_games)
        games["fetchedUntilExhausted"] = stop_reason in {"empty_page", "short_page", "duplicate_page"}
        games["source"] = source_name
        games["pageSize"] = page_size
        games["pagesFetched"] = pages_fetched
        games["maxPages"] = max_pages
        games["stopReason"] = stop_reason
        return merged

    def connection_info(self) -> dict[str, Any]:
        data = asdict(self.credentials)
        data["lockfile_path"] = str(self.credentials.lockfile_path)
        data["password"] = "***"
        data["base_url"] = self.base_url
        return data


def _extract_match_games(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []

    games = data.get("games")
    if isinstance(games, dict):
        nested_games = games.get("games")
        if isinstance(nested_games, list):
            return [game for game in nested_games if isinstance(game, dict)]
    if isinstance(games, list):
        return [game for game in games if isinstance(game, dict)]

    for key in ("matches", "gameList", "matchList"):
        value = data.get(key)
        if isinstance(value, list):
            return [game for game in value if isinstance(game, dict)]

    return []


def _match_history_game_count(data: Any) -> int:
    if not isinstance(data, dict):
        return 0
    games = data.get("games")
    if isinstance(games, dict):
        count = games.get("gameCount")
        if isinstance(count, int):
            return count
    return len(_extract_match_games(data))


def _match_history_result_summary(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {"source": "unknown", "gameCount": 0, "stopReason": "invalid_result"}
    games = data.get("games")
    if not isinstance(games, dict):
        return {"source": "unknown", "gameCount": 0, "stopReason": "invalid_result"}
    return {
        "source": games.get("source", "unknown"),
        "gameCount": games.get("gameCount", 0),
        "pagesFetched": games.get("pagesFetched", 0),
        "stopReason": games.get("stopReason", "unknown"),
        "error": games.get("error"),
        "httpStatus": games.get("httpStatus"),
    }


def _match_history_error(source_name: str, exc: Exception) -> dict[str, Any]:
    return {
        "games": {
            "games": [],
            "gameCount": 0,
            "source": source_name,
            "pagesFetched": 0,
            "stopReason": "source_error",
            "error": str(exc),
            "httpStatus": getattr(exc, "status_code", None),
        }
    }
