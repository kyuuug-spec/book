"""Protect the existing catalog against accidental loss during collection."""
import json
import unittest
from pathlib import Path

class CatalogIntegrity(unittest.TestCase):
    def test_catalog(self):
        books = json.loads((Path(__file__).resolve().parents[1] / "books.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(books), 18)
        ids = [b["id"] for b in books]
        self.assertEqual(len(ids), len(set(ids)))
        for book in books:
            self.assertTrue(book["id"])
            self.assertTrue(book["title"])

if __name__ == "__main__":
    unittest.main()
