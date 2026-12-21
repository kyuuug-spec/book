"""Regression checks for the registered dashboard catalog."""
import json
import unittest
from pathlib import Path

class CatalogContract(unittest.TestCase):
    def test_catalog_identity(self):
        books = json.loads((Path(__file__).resolve().parents[1] / "books.json").read_text(encoding="utf-8"))
        self.assertEqual(len(books), 18)
        for field in ("id", "isbn", "kyobo", "yes24", "aladinItemId"):
            values = [b[field] for b in books]
            self.assertTrue(all(isinstance(v, str) and v.strip() for v in values))
            self.assertEqual(len(set(values)), 18, field)
        for b in books:
            self.assertRegex(b["isbn"], r"^[0-9]{13}$")
            self.assertRegex(b["kyobo"], r"^S[0-9]+$")
            self.assertRegex(b["yes24"], r"^[0-9]+$")
            self.assertRegex(b["aladinItemId"], r"^[0-9]+$")
