import unittest
from collect import positive_rank, validate_ranks


class RankEvidenceBoundaries(unittest.TestCase):
    def test_non_rank_metrics_rejected(self):
        for value in (True, False, 0, -1, 1.5, "판매지수 123", "12,34", "0위"):
            with self.subTest(value=value):
                self.assertIsNone(positive_rank(value))

    def test_conflicting_weekly_ranks_not_guessed(self):
        for store in ("kyobo", "yes24", "aladin"):
            info = {"overallRank": 1, "childrenRank": 2, "rank": [
                {"label": "종합", "period": "주간", "rank": 7},
                {"label": "종합", "period": "주간", "rank": 8},
                {"label": "어린이", "period": "주간", "rank": 3},
                {"label": "어린이", "period": "월간", "rank": 1},
            ]}
            validate_ranks(store, info)
            self.assertIsNone(info["overallRank"])
            self.assertEqual(info["overallRankStatus"], "conflicting_source")
            self.assertEqual(info["childrenRank"], 3)

    def test_aladin_requires_weekly_period(self):
        info = {"overallRank": 9, "rank": [{"label": "종합", "rank": 9}]}
        validate_ranks("aladin", info)
        self.assertIsNone(info["overallRank"])
        self.assertEqual(info["overallRankStatus"], "not_verified")
