import unittest
from collect import positive_rank, validate_ranks


class ExplicitRankTests(unittest.TestCase):
    def test_reject_non_rank_metrics(self):
        for value in (True, False, 0, -1, None, "판매지수 123", "1.5", "12,34"):
            with self.subTest(value=value):
                self.assertIsNone(positive_rank(value))

    def test_explicit_weekly_rank(self):
        for store in ("kyobo", "yes24", "aladin"):
            with self.subTest(store=store):
                info = {"rank": [{"period": "주간", "label": "어린이", "rank": "24위"}]}
                validate_ranks(store, info)
                self.assertEqual(info["childrenRank"], 24)
                self.assertEqual(info["childrenRankStatus"], "explicit_source")
                self.assertIsNone(info["overallRank"])

    def test_conflicting_evidence(self):
        info = {"rank": [{"period": "주간", "label": "어린이", "rank": n} for n in (24, 25)]}
        validate_ranks("yes24", info)
        self.assertIsNone(info["childrenRank"])
        self.assertEqual(info["childrenRankStatus"], "conflicting_source")

    def test_monthly_rank_not_weekly(self):
        info = {"overallRank": 12, "rank": [{"period": "월간", "label": "종합", "rank": 12}]}
        validate_ranks("aladin", info)
        self.assertIsNone(info["overallRank"])

    def test_malformed_evidence(self):
        info = {"childrenRank": 5, "rank": {"rank": 5}}
        validate_ranks("kyobo", info)
        self.assertIsNone(info["childrenRank"])


if __name__ == "__main__":
    unittest.main()
