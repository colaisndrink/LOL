from __future__ import annotations

from dataclasses import asdict
import base64
import json
import ssl
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.lcu.discovery import LcuCredentials


class LcuRequestError(RuntimeError):
    pass


class LcuClient:
    def __init__(self, credentials: LcuCredentials) -> None:
        self.credentials = credentials
        self.base_url = f"{credentials.protocol}://127.0.0.1:{credentials.port}"
        self._ssl_context = ssl._create_unverified_context()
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
            with urlopen(request, timeout=8, context=self._ssl_context) as response:
                body = response.read()
                if not body:
                    return None
                return json.loads(body.decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise LcuRequestError(f"LCU HTTP {exc.code} for {path}: {detail}") from exc
        except URLError as exc:
            raise LcuRequestError(f"无法连接 LCU: {exc.reason}") from exc
        except json.JSONDecodeError as exc:
            raise LcuRequestError(f"LCU 返回了非 JSON 数据: {path}") from exc

    def get_bytes(self, path: str) -> bytes:
        if not path.startswith("/"):
            path = "/" + path
        headers = dict(self._headers)
        headers["Accept"] = "*/*"
        request = Request(self.base_url + path, headers=headers, method="GET")
        try:
            with urlopen(request, timeout=8, context=self._ssl_context) as response:
                return response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise LcuRequestError(f"LCU HTTP {exc.code} for {path}: {detail}") from exc
        except URLError as exc:
            raise LcuRequestError(f"无法连接 LCU: {exc.reason}") from exc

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

    def match_history_query_summary(self, puuid: str, begin_index: int = 0, end_index: int = 20) -> dict[str, Any] | None:
        return self.get(
            f"/match-history-query/v1/products/lol/player/{puuid}/SUMMARY"
            f"?begIndex={begin_index}&endIndex={end_index}"
        )

    def game_detail(self, game_id: int | str) -> dict[str, Any] | None:
        return self.get(f"/lol-match-history/v1/games/{game_id}")

    def full_match_history(self, puuid: str, page_size: int = 20, max_pages: int = 250) -> dict[str, Any] | None:
        sources = [
            (
                "lol-match-history products by puuid",
                lambda begin, end: self.match_history(puuid, begin_index=begin, end_index=end),
            ),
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
            (
                "match-history-query summary",
                lambda begin, end: self.match_history_query_summary(puuid, begin_index=begin, end_index=end),
            ),
        ]
        results = []
        for source_name, fetch_page in sources:
            try:
                result = self._paged_match_history(source_name, fetch_page, page_size=page_size, max_pages=max_pages)
            except LcuRequestError as exc:
                results.append(_match_history_error(source_name, exc))
                continue
            if result is not None:
                results.append(result)

        if not results:
            return self.match_history(puuid, begin_index=0, end_index=page_size)

        best = max(results, key=_match_history_game_count)
        games = best.get("games")
        if isinstance(games, dict):
            games["sourceResults"] = [_match_history_result_summary(result) for result in results]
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
            except LcuRequestError:
                if merged is None:
                    raise
                stop_reason = "request_error"
                break

            if not isinstance(page_data, dict):
                stop_reason = "invalid_page"
                break

            page_games = _extract_match_games(page_data)
            if not page_games:
                stop_reason = "empty_page"
                break

            pages_fetched += 1
            if merged is None:
                merged = page_data
                if not isinstance(merged.get("games"), dict):
                    merged["games"] = {}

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
        }
    }
