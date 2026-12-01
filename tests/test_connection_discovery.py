import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.lcu.discovery import LcuCredentials, find_lockfile


class ConnectionDiscoveryTests(unittest.TestCase):
    def test_stale_lockfile_falls_back_to_current_process(self):
        stale = LcuCredentials("LeagueClient", 1, 1234, "old", "https", Path("lockfile"))
        live = LcuCredentials("LeagueClientUx", 2, 5678, "new", "https", Path("lockfile"))
        with patch("app.lcu.discovery.Path.is_file", return_value=True), \
                patch("app.lcu.discovery.Path.is_dir", return_value=False), \
                patch("app.lcu.discovery.parse_lockfile", return_value=stale), \
                patch("app.lcu.discovery.socket.create_connection", side_effect=ConnectionRefusedError), \
                patch("app.lcu.discovery._discover_credentials_from_process", return_value=live):
            self.assertEqual(find_lockfile("lockfile"), live)


if __name__ == "__main__":
    unittest.main()
