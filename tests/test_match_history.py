import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from app.lcu.client import LcuClient, LcuRequestError
from app.lcu.discovery import LcuCredentials
from app.lcu.sgp import SgpClient, SgpError, discover_platform, normalize_summary, _NoRedirect
from app.ui.desktop import LolDesktopApp, _normalize_matches


def page(*ids):
    return {"games": {"games": [{"gameId": number} for number in ids]}}


class MatchHistoryTests(unittest.TestCase):
    def setUp(self):
        self.client = LcuClient(LcuCredentials("LeagueClient", 1, 1234, "local-secret", "https", Path("lockfile")))
        self.client.current_summoner = Mock(return_value={"puuid": "self"})
        self.client.match_history = Mock(return_value=page(123))
        for name in ("current_summoner_match_history", "match_history_v2_matchlist", "match_history_v1_matchlist"):
            setattr(self.client, name, Mock(return_value=page(999)))

    def test_other_player_never_uses_self_endpoints(self):
        result = self.client.full_match_history("other")
        self.assertEqual([g["gameId"] for g in result["games"]["games"]], [123])
        self.client.current_summoner_match_history.assert_not_called()
        self.client.match_history_v2_matchlist.assert_not_called()
        self.client.match_history_v1_matchlist.assert_not_called()

    def test_search_riot_id_encodes_separately_and_resolves_profile(self):
        self.client.get = Mock(side_effect=[{"puuid": "target"}, {"puuid": "target", "privacy": "PRIVATE"}])
        result = self.client.search_summoner(" 测试 & 玩家＃123 ")
        from urllib.parse import parse_qs, urlsplit
        args = parse_qs(urlsplit(self.client.get.call_args_list[0].args[0]).query)
        self.assertEqual(args, {"gameName": ["测试 & 玩家"], "tagLine": ["123"]})
        self.assertEqual(result["puuid"], "target")
        self.assertEqual(self.client.get.call_args.args[0], "/lol-summoner/v2/summoners/puuid/target")

    def test_search_invalid_input_does_not_query(self):
        self.client.get = Mock()
        for query in ("", "  ", "name#", "#tag", "a#b#c"):
            with self.assertRaises(LcuRequestError):
                self.client.search_summoner(query)
        self.client.get.assert_not_called()

    def test_search_old_name_and_missing_player(self):
        self.client.get = Mock(return_value={"puuid": "target"})
        self.assertEqual(self.client.search_summoner("Old Name")["puuid"], "target")
        self.assertIn("name=Old+Name", self.client.get.call_args.args[0])
        self.client.get.return_value = {}
        with self.assertRaises(LcuRequestError):
            self.client.search_summoner("Name#123")

    def test_search_rejects_mismatched_profile(self):
        self.client.get = Mock(side_effect=[{"puuid": "target"}, {"puuid": "wrong"}])
        with self.assertRaises(LcuRequestError):
            self.client.search_summoner("Name#123")

    def test_self_endpoints_available_for_self(self):
        self.client.match_history.side_effect = LcuRequestError("primary unavailable")
        self.client.full_match_history("self")
        self.client.current_summoner_match_history.assert_called_once()

    def test_working_source_skips_redundant_fallback_requests(self):
        self.client.full_match_history("self")
        self.client.current_summoner_match_history.assert_not_called()
        self.client.match_history_v2_matchlist.assert_not_called()

    def test_unknown_identity_cannot_enable_self_endpoints(self):
        self.client.current_summoner.side_effect = LcuRequestError("offline")
        self.client.full_match_history("other")
        self.client.current_summoner_match_history.assert_not_called()

    def test_sgp_pagination_and_duplicate_stop(self):
        with patch("app.lcu.client.SgpClient") as factory:
            factory.return_value.match_history.side_effect = [page(1, 2), page(2, 3), page(2, 3)]
            result = self.client.full_match_history("other", page_size=2, enhanced=True)
        self.assertEqual([g["gameId"] for g in result["games"]["games"]], [1, 2, 3])
        self.assertEqual(result["games"]["stopReason"], "duplicate_page")

    def test_sgp_error_keeps_lcu_result_and_reason(self):
        with patch("app.lcu.client.SgpClient", side_effect=SgpError("unavailable")):
            result = self.client.full_match_history("other", enhanced=True)
        self.assertEqual(result["games"]["gameCount"], 1)
        self.assertEqual(result["games"]["sourceResults"][0]["error"], "unavailable")

    def test_all_failed_reports_error(self):
        self.client.match_history.side_effect = LcuRequestError("denied")
        with patch("app.lcu.client.SgpClient", side_effect=SgpError("unavailable")):
            result = self.client.full_match_history("other", enhanced=True)
        self.assertIn("unavailable", result["error"])
        self.assertIn("denied", result["error"])

    def test_partial_result_survives_failure(self):
        self.client.match_history.side_effect = [page(1, 2), LcuRequestError("offline")]
        result = self.client.full_match_history("other", page_size=2)
        self.assertEqual(result["games"]["gameCount"], 2)
        self.assertEqual(result["games"]["stopReason"], "request_error")

    def test_live_failure_pattern_is_not_reported_as_empty_history(self):
        # Status codes observed against the logged-in HN1 client and official SGP.
        self.client.match_history.side_effect = LcuRequestError("RPC_ERROR private-id", 500)
        self.client.current_summoner_match_history.side_effect = LcuRequestError("RPC_ERROR", 503)
        self.client.match_history_v2_matchlist.side_effect = LcuRequestError("Invalid URI format", 404)
        self.client.match_history_v1_matchlist.side_effect = LcuRequestError("Invalid URI format", 404)
        with patch("app.lcu.client.SgpClient") as factory:
            factory.return_value.match_history.side_effect = SgpError("Service Unavailable", 503)
            result = self.client.full_match_history("self", enhanced=True)
        self.assertIn("500 / 503", result["error"])
        self.assertNotIn("private-id", result["error"])
        self.assertIn("失败", _normalize_matches(result, "self")["error"])
        self.assertEqual([s["httpStatus"] for s in result["games"]["sourceResults"]],
                         [503, 500, 503, 404, 404])

    def test_server_failure_does_not_hide_successful_fallback(self):
        with patch("app.lcu.client.SgpClient") as factory:
            factory.return_value.match_history.side_effect = SgpError("Unavailable", 503)
            result = self.client.full_match_history("self", enhanced=True)
        self.assertNotIn("error", result)
        self.assertEqual(result["games"]["gameCount"], 1)

    def test_socket_timeout_is_a_handled_lcu_error(self):
        self.client._opener = Mock()
        self.client._opener.open.side_effect = TimeoutError("timed out")
        with self.assertRaises(LcuRequestError):
            self.client.get("/lol-match-history/v1/games/123")

    def test_refused_port_is_distinct_from_server_or_timeout_errors(self):
        self.client._opener = Mock()
        for method in (self.client.get, self.client.get_bytes):
            self.client._opener.open.side_effect = URLError(ConnectionRefusedError(10061, "refused"))
            with self.assertRaises(LcuRequestError) as caught:
                method("/lol-summoner/v1/current-summoner")
            self.assertTrue(caught.exception.connection_lost)
        self.client._opener.open.side_effect = TimeoutError("timed out")
        with self.assertRaises(LcuRequestError) as caught:
            self.client.get("/test")
        self.assertFalse(caught.exception.connection_lost)

    def test_pagination_normalizes_wrappers_without_mutating_source(self):
        source = {"matches": [{"info": {"gameId": 123, "participants": []}}]}
        self.client.match_history.return_value = source
        result = self.client.full_match_history("other")
        self.assertEqual(result["games"]["games"][0]["gameId"], 123)
        self.assertNotIn("games", source)

    def test_disabled_does_not_create_sgp_client(self):
        with patch("app.lcu.client.SgpClient") as factory:
            self.client.full_match_history("other")
            factory.assert_not_called()

    def test_platform_is_bound_to_selected_client(self):
        processes = [{"ProcessId": 2, "CommandLine": "--app-port=5555 --rso_platform_id=HN1"},
                     {"ProcessId": 1, "CommandLine": "--app-port=1234 --rso_platform_id=TJ100"}]
        with patch("app.lcu.sgp._league_processes", return_value=processes):
            self.assertEqual(discover_platform(self.client.credentials), "tj100")

    def test_unknown_platform_rejected(self):
        with patch("app.lcu.sgp._league_processes", return_value=[
            {"ProcessId": 1, "CommandLine": "--rso_platform_id=attacker.example"}
        ]):
            with self.assertRaises(SgpError):
                discover_platform(self.client.credentials)

    def test_official_request_uses_bearer_and_correct_pagination(self):
        self.client.get = Mock(return_value={"accessToken": "service-secret"})
        with patch("app.lcu.sgp.discover_platform", return_value="hn1"):
            sgp = SgpClient(self.client)
        response = Mock()
        response.__enter__ = Mock(return_value=io.BytesIO(b'{"games":[]}'))
        response.__exit__ = Mock(return_value=False)
        sgp.opener = Mock()
        sgp.opener.open.return_value = response
        sgp.match_history("player/id", 20, 40)
        request = sgp.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://hn1-k8s-sgp.lol.qq.com:21019/match-history-query/v1/products/lol/player/player%2Fid/SUMMARY?startIndex=20&count=20")
        self.assertEqual(request.get_header("Authorization"), "Bearer service-secret")
        self.assertNotIn("local-secret", str(request.headers))
        response.__enter__.return_value = io.BytesIO(b'{"games":[{"gameId":1,"participants":[{"puuid":"wrong"}]}]}')
        with self.assertRaisesRegex(SgpError, "身份不匹配"):
            sgp.match_history("target", 0, 20)
        sgp.opener.open.side_effect = HTTPError(request.full_url, 403, "secret-body", {}, None)
        with self.assertRaisesRegex(SgpError, "拒绝访问"):
            sgp.match_history("player", 0, 20)
        self.assertIsNone(_NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.example"))

    def test_old_player_or_connection_cannot_replace_current_history(self):
        app = SimpleNamespace(_account_puuid="target", _client=self.client, _render_matches=Mock())
        LolDesktopApp._render_player(app, {"kind": "matches", "puuid": "previous", "matches": page(1)})
        LolDesktopApp._render_player(app, {"kind": "matches", "puuid": "target", "client": object(), "matches": page(1)})
        app._render_matches.assert_not_called()
        LolDesktopApp._render_player(app, {"kind": "matches", "puuid": "target", "client": self.client, "matches": page(2)})
        app._render_matches.assert_called_once()

    def test_sgp_stats_belong_to_requested_player(self):
        data = {"games": [{"json": json.dumps({"info": {"gameId": 12, "participants": [
            {"puuid": "other", "kills": 1, "deaths": 2, "assists": 3},
            {"puuid": "target", "kills": 7, "deaths": 1, "assists": 9, "win": True, "championId": 22}
        ]}})}]}
        result = _normalize_matches(normalize_summary(data), "target")
        self.assertEqual(result[0]["kills"], 7)
        self.assertTrue(result[0]["win"])
        self.assertEqual(result[0]["champion_id"], 22)

    def test_invalid_sgp_response_is_not_empty_history(self):
        for data in ({"error": "forbidden"}, {"games": [{"json": "not json"}]}, {"games": [None]}):
            with self.assertRaises(SgpError):
                normalize_summary(data)


if __name__ == "__main__":
    unittest.main()
