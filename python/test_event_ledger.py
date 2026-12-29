import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone

import event_ledger


class EventLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "events.sqlite3")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_append_and_undo_preserve_original_events(self):
        original = event_ledger.append_event(
            "SCAN_IN",
            {"product_id": "SKU_5", "previous_level": 4, "new_level": 5},
            "barcode",
            self.database_path,
        )

        undo = event_ledger.append_undo(original["event_id"], self.database_path)
        history = event_ledger.list_events(database_path=self.database_path)

        self.assertEqual(undo["event_type"], "UNDO")
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["payload"]["original_event_id"], original["event_id"])
        self.assertEqual(event_ledger.get_event(original["event_id"], self.database_path), original)

    def test_ledger_rejects_mutation_and_duplicate_undo(self):
        original = event_ledger.append_event(
            "SCAN_OUT",
            {"product_id": "SKU_5"},
            "barcode",
            self.database_path,
        )
        event_ledger.append_undo(original["event_id"], self.database_path)

        with self.assertRaises(ValueError):
            event_ledger.append_undo(original["event_id"], self.database_path)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE events SET source = 'changed' WHERE event_id = ?",
                    (original["event_id"],),
                )

    def test_list_events_since_filters_by_timestamp(self):
        event_ledger.append_event(
            "SCAN_IN",
            {"product_id": "SKU_5"},
            "barcode",
            self.database_path,
        )
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()

        self.assertEqual(event_ledger.list_events_since(future, self.database_path), [])
        self.assertEqual(
            len(event_ledger.list_events_since("0001-01-01T00:00:00+00:00", self.database_path)),
            1,
        )


if __name__ == "__main__":
    unittest.main()
