"""Read match summaries from the logged-in Tencent platform's SGP service."""
from __future__ import annotations

import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, build_opener, ProxyHandler, HTTPSHandler, HTTPRedirectHandler

from app.lcu.discovery import _league_processes, _command_arg


PLATFORMS = {"hn1", "hn10", "bgp2", "tj100", "cq100", "gz100", "nj100", "tj101"}


class SgpError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def discover_platform(credentials) -> str:
    for process in _league_processes():
        command = str(process.get("CommandLine") or "")
        # A second logged-in client must never supply this client's platform.
        if (str(process.get("ProcessId")) != str(credentials.pid)
                and _command_arg(command, "app-port") != str(credentials.port)):
            continue
        platform = (_command_arg(command, "rso_platform_id") or "").lower()
        if platform in PLATFORMS:
            return platform
    raise SgpError("无法识别当前客户端的国服大区，增强查询暂不可用。")


class SgpClient:
    def __init__(self, lcu):
        platform = discover_platform(lcu.credentials)
        suffix = "-k8s-sgp" if platform in {"hn1", "hn10", "bgp2"} else "-sgp"
        self.base_url = f"https://{platform}{suffix}.lol.qq.com:21019"
        self.lcu = lcu
        self.opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()), _NoRedirect())

    def match_history(self, puuid: str, begin: int, end: int) -> dict:
        token_data = self.lcu.get("/entitlements/v1/token")
        token = token_data.get("accessToken") if isinstance(token_data, dict) else None
        if not isinstance(token, str) or not token:
            raise SgpError("客户端尚未提供战绩服务凭据，请重新登录后重试。")
        path = f"/match-history-query/v1/products/lol/player/{quote(puuid, safe='')}/SUMMARY"
        params = urlencode({"startIndex": begin, "count": end - begin})
        request = Request(self.base_url + path + "?" + params,
                          headers={"Accept": "application/json", "Authorization": "Bearer " + token})
        try:
            with self.opener.open(request, timeout=self.lcu.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            messages = {401: "登录凭据已过期，请重新登录后重试。", 403: "服务拒绝访问该玩家战绩。",
                        404: "当前区服战绩接口或玩家记录不可用。", 429: "查询过于频繁，请稍后重试。"}
            raise SgpError(messages.get(exc.code, f"战绩服务返回 HTTP {exc.code}。"), exc.code) from None
        except (URLError, OSError):
            raise SgpError("无法连接国服战绩服务，请检查网络或稍后重试。") from None
        except (ValueError, UnicodeError):
            raise SgpError("战绩服务返回了无效数据。") from None
        result = normalize_summary(data)
        for game in result["games"]["games"]:
            identities = game.get("participantIdentities", [])
            if not any(player.get("puuid") == puuid for player in game["participants"]) and not any(
                    identity.get("player", {}).get("puuid") == puuid for identity in identities):
                raise SgpError("战绩返回的玩家身份不匹配，已停止展示该来源。")
        return result


def normalize_summary(data) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("games"), list):
        raise SgpError("战绩服务返回格式不受支持。")
    games = []
    for entry in data["games"]:
        if not isinstance(entry, dict):
            raise SgpError("战绩服务包含无效对局。")
        game = entry.get("json", entry)
        if isinstance(game, str):
            try:
                game = json.loads(game)
            except ValueError:
                raise SgpError("战绩服务包含无效对局。") from None
        if not isinstance(game, dict):
            raise SgpError("战绩服务包含无效对局。")
        # SGP summaries use the match-v5 shape; adapt to the desktop's LCU shape.
        info = game.get("info", game)
        if not isinstance(info, dict) or not info.get("gameId"):
            raise SgpError("战绩服务缺少对局编号。")
        converted = dict(info)
        participants = []
        identities = []
        for index, player in enumerate(info.get("participants", []), 1):
            if not isinstance(player, dict):
                continue
            participant = dict(player)
            participant.setdefault("participantId", index)
            participant.setdefault("stats", dict(player))
            participants.append(participant)
            identities.append({"participantId": participant["participantId"], "player": dict(player)})
        converted["participants"] = participants
        converted.setdefault("participantIdentities", identities)
        converted["_sgp"] = True
        games.append(converted)
    return {"games": {"games": games}}
