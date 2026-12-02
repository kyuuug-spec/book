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
