"""Normalize supported LCU and match-v5 records without inventing player stats."""
from __future__ import annotations

import json
from typing import Any


def normalize_game(value: Any) -> dict:
    if not isinstance(value, dict):
        return {}
    game = value
    for _ in range(5):
        nested = next((game[key] for key in ("json", "game", "info") if key in game), None)
        if isinstance(nested, str):
            try:
                nested = json.loads(nested)
            except ValueError:
                return {}
        if not isinstance(nested, dict):
            break
        game = nested
    result = dict(game)
    if value.get("_sgp"):
        result["_sgp"] = True
    result.setdefault("gameId", result.get("game_id"))
    result.setdefault("gameCreation", result.get("gameStartTimestamp"))
    participants = []
    for row in result.get("participants") or []:
        if not isinstance(row, dict):
            continue
        player = dict(row)
        # match-v5 places statistics directly on the participant.
        player["stats"] = dict(row["stats"]) if isinstance(row.get("stats"), dict) else dict(row)
        participants.append(player)
    result["participants"] = participants
    return result


def extract_games(data: Any) -> list[dict]:
    if isinstance(data, list):
        return [game for row in data if (game := normalize_game(row))]
    if isinstance(data, dict):
        if data.get("error") or data.get("errorCode"):
            raise ValueError(str(data.get("error") or data.get("message") or data.get("errorCode")))
        for key in ("games", "matches", "gameList", "matchList", "data"):
            if isinstance(data.get(key), (list, dict)):
                return extract_games(data[key])
    raise ValueError("战绩接口未返回可识别的对局列表")
