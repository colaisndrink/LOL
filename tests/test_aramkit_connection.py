import io
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from app.aramkit import AramKitClient


class AramKitConnectionTests(unittest.TestCase):
    def test_refused_proxy_falls_back_to_direct_and_caches_data(self):
        client = AramKitClient()
        client._direct_opener = Mock()
        client._direct_opener.open.return_value = io.BytesIO(b'{"latest":"16.23"}')
        with patch("app.aramkit.urlopen", side_effect=URLError(ConnectionRefusedError(10061, "refused"))) as proxy:
            self.assertEqual(client._get("data/versions.json"), {"latest": "16.23"})
            self.assertEqual(client._get("data/versions.json"), {"latest": "16.23"})
        proxy.assert_called_once()
        client._direct_opener.open.assert_called_once()
        self.assertEqual(client._direct_opener.open.call_args.args[0].full_url,
                         "https://data.aramkit.cn/data/versions.json")

    def test_http_failure_tries_mirror_without_direct_retry(self):
        client = AramKitClient()
        client._direct_opener = Mock()
        with patch("app.aramkit.urlopen", side_effect=[
            HTTPError("https://data.aramkit.cn", 403, "Forbidden", {}, None),
            io.BytesIO(b'{"latest":"16.23"}')]):
            self.assertEqual(client._get("data/versions.json")["latest"], "16.23")
        client._direct_opener.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
