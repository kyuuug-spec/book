import unittest
from collect import validate_ranks

class RankTests(unittest.TestCase):
    def test_prefix(self):
        d={"rank":[{"label":"베스트 어린이","rank":40}]}
        validate_ranks("yes24",d)
        self.assertEqual(d["childrenRank"],40)
    def test_subcategory(self):
        d={"rank":[{"label":"어린이(초등)","rank":3}]}
        validate_ranks("kyobo",d)
        self.assertIsNone(d["childrenRank"])
    def test_weekly(self):
        d={"rank":[{"label":"어린이","period":"월간","rank":3},{"label":"어린이","period":"주간","rank":12}]}
        validate_ranks("aladin",d)
        self.assertEqual(d["childrenRank"],12)
    def test_conflict(self):
        d={"rank":[{"label":"어린이","rank":3},{"label":"어린이","rank":4}]}
        validate_ranks("yes24",d)
        self.assertIsNone(d["childrenRank"])
        self.assertEqual(d["childrenRankStatus"],"conflicting_source")
    def test_missing(self):
        d={"childrenRank":0,"rank":[]}
        validate_ranks("yes24",d)
        self.assertIsNone(d["childrenRank"])
    def test_duplicate_same_rank(self):
        d={"rank":[{"label":"어린이","rank":12},{"label":"베스트 어린이","rank":12}]}
        validate_ranks("yes24",d)
        self.assertEqual(d["childrenRank"],12)
        self.assertEqual(d["childrenRankStatus"],"explicit_source")
    def test_aladin_monthly_only(self):
        d={"childrenRank":3,"rank":[{"label":"어린이","period":"월간","rank":3}]}
        validate_ranks("aladin",d)
        self.assertIsNone(d["childrenRank"])
        self.assertEqual(d["childrenRankStatus"],"not_verified")
    def test_separate_categories(self):
        d={"rank":[{"label":"국내도서","rank":444},{"label":"어린이","rank":24}]}
        validate_ranks("kyobo",d)
        self.assertEqual(d["overallRank"],444)
        self.assertEqual(d["childrenRank"],24)
    def test_invalid_rank_values(self):
        for value in (0, -1, True, 2.5, "판매지수 123", "12.5", "0위"):
            with self.subTest(value=value):
                d={"rank":[{"label":"어린이","rank":value}]}
                validate_ranks("yes24",d)
                self.assertIsNone(d["childrenRank"])
                self.assertEqual(d["childrenRankStatus"],"not_verified")
    def test_formatted_explicit_rank(self):
        d={"rank":[{"label":"국내도서","rank":"1,234위"}]}
        validate_ranks("kyobo",d)
        self.assertEqual(d["overallRank"],1234)
    def test_revalidation_clears_stale_issue_and_source(self):
        d={"rank":[{"label":"어린이","rank":12},{"label":"어린이","rank":13}]}
        validate_ranks("yes24",d)
        self.assertIn("rankValidationIssues",d)
        d["rank"]=[{"label":"어린이","rank":12}]
        validate_ranks("yes24",d)
        validate_ranks("yes24",d)
        self.assertNotIn("rankValidationIssues",d)
        self.assertEqual(d["childrenRank"],12)
        d["rank"]=[]
        validate_ranks("yes24",d)
        self.assertNotIn("childrenRankSource",d)
        self.assertIsNone(d["childrenRank"])

    def test_nonweekly_and_malformed_evidence(self):
        for store in ("kyobo", "yes24", "aladin"):
            with self.subTest(store=store):
                d={"rank":[None, "invalid", {"label":"어린이","period":"월간","rank":3}, {"label":"어린이","period":"주간","rank":12}]}
                validate_ranks(store,d)
                self.assertEqual(d["childrenRank"],12)
