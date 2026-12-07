import json
import unittest
from pathlib import Path


class CatalogIntegrityTests(unittest.TestCase):
    def test_catalog(self):
        books = json.loads((Path(__file__).resolve().parents[1] / 'books.json').read_text(encoding='utf-8'))
        required = {'human-report-20', 'ai-literacy-newspaper'} | {f'literacy-{i}' for i in range(1, 4)} | {f'future-science-{i}' for i in range(1, 5)} | {f'human-body-{i}' for i in range(1, 4)} | {f'yako-knowledge-{i}' for i in range(1, 7)}
        self.assertTrue(required <= {b['id'] for b in books})
        for key in ('id', 'isbn', 'kyobo', 'yes24', 'aladinItemId'):
            values = [b[key] for b in books]
            self.assertTrue(all(isinstance(v, str) and v.strip() for v in values), key)
            self.assertEqual(len(values), len(set(values)), key)


if __name__ == '__main__':
    unittest.main()
