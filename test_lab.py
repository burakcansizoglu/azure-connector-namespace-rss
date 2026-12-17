"""Offline checks for the ledger, preflight and cleanup guards."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import lab


class LedgerTest(unittest.TestCase):
    def test_partial_batch_then_overlap(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.db"
            for ids in (["a", "b"], ["b", "a"]):
                with self.subTest(ids=ids):
                    db = path.with_name(ids[0] + ".db")
                    self.assertEqual(lab.store(db, ids, True), (1, 1))
                    self.assertEqual(lab.store(db, []), (0, 1))
                    self.assertEqual(lab.store(db, ids[::-1]), (1, 2))
                    self.assertEqual(lab.store(db, ids), (0, 2))

    @patch("lab.urllib.request.urlopen")
    def test_missing_posts_stop_the_test(self, get):
        response = get.return_value.__enter__.return_value
        response.read.return_value = b"<rss><channel/></rss>"
        response.geturl.return_value = lab.FEED
        with self.assertRaisesRegex(RuntimeError, "left the feed"):
            lab.verify_feed()

    def test_non_ok_response_stops_processing(self):
        app = lab.Lab("0" * 36, "northeurope", "0" * 12)
        app.request = Mock(return_value={"response": {"statusCode": "BadRequest", "body": []}})
        with self.assertRaisesRegex(RuntimeError, "RSS operation failed"):
            app.read(0)

    def test_not_our_group(self):
        app = lab.Lab("0" * 36, "northeurope", "0" * 12)
        app.az = Mock(side_effect=[True, {"tags": {"rssLab": "other"}}])
        with self.assertRaisesRegex(RuntimeError, "Unexpected or absent group tag"):
            app.cleanup()
        self.assertEqual(app.az.call_count, 2)

    def test_foreign_resource_blocks_cleanup(self):
        app = lab.Lab("0" * 36, "northeurope", "0" * 12)
        app.az = Mock(side_effect=[True, {"tags": {"rssLab": "0" * 12}}, [{"id": "/unrelated"}]])
        with self.assertRaisesRegex(RuntimeError, "Unexpected resources"):
            app.cleanup()
        self.assertEqual(app.az.call_count, 3)

    def test_cleanup_can_be_repeated(self):
        app = lab.Lab("0" * 36, "northeurope", "0" * 12)
        app.az = Mock(return_value=False)
        with redirect_stdout(io.StringIO()):
            app.cleanup()
        self.assertEqual(app.az.call_count, 1)


if __name__ == "__main__":
    unittest.main()
