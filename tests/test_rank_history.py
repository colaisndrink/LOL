import unittest

from app.lcu.ranks import highest, rank_value, rank_summaries, record


class RankHistoryTests(unittest.TestCase):
    def test_peak_is_not_current_rank_or_previous_reward_wins(self):
        data = {"queueMap": {"RANKED_SOLO_5x5": {
            "tier": "EMERALD", "division": "I", "highestTier": "DIAMOND", "highestDivision": "II",
            "previousSeasonHighestTier": "DIAMOND", "previousSeasonHighestDivision": "I",
            "previousSeasonWinsForRewards": 32, "wins": 20, "losses": 10}}}
        entry = rank_summaries(data)[0]
        self.assertEqual(entry["peak"], {"tier": "DIAMOND", "division": "I"})
        self.assertIsNone(entry["rows"][1]["wins"])
        self.assertEqual(record(entry["wins"], entry["losses"]), ("20", "10", "66.7%"))

    def test_queue_isolation_and_missing_records(self):
        entries = rank_summaries({"queues": [{"queueType": "RANKED_TFT", "tier": "CHALLENGER"}]})
        self.assertIsNone(entries[0]["peak"])
        self.assertIsNone(entries[1]["peak"])
        self.assertEqual(entries[2]["peak"]["tier"], "CHALLENGER")
        self.assertEqual(record(None, 0), ("未提供", "0", "—"))
        self.assertEqual(record(0, 0), ("0", "0", "—"))

    def test_rank_order_and_apex_divisions(self):
        self.assertEqual(highest(rank_value("PLATINUM", "I"), rank_value("EMERALD", "IV"))["tier"], "EMERALD")
        self.assertEqual(highest(rank_value("MASTER", "IV"), rank_value("DIAMOND", "I")),
                         {"tier": "MASTER", "division": None})

    def test_season_metadata_is_not_historical_record(self):
        entries = rank_summaries({"seasons": {"RANKED_SOLO_5x5": {"currentSeasonId": 23}}})
        self.assertIsNone(entries[0]["peak"])
        self.assertIsNone(entries[0]["rows"][0]["wins"])


if __name__ == "__main__":
    unittest.main()
