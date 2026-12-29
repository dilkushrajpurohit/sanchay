import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta

import auth_store
import event_pipeline


class EventPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "pipeline.sqlite3")
        user = auth_store.create_user(
            full_name="Owner",
            email="owner@example.test",
            password="example-pass",
            role="OWNER",
            database_path=self.database_path,
        )
        self.user_id = user["user_id"]
        self.profile = auth_store.save_profile(
            self.user_id,
            {
                "business_name": "Test Shop",
                "business_category": "KIRANA_GROCERY",
                "business_type": "RETAILER",
                "business_size": "SMALL",
                "team_size_bucket": "JUST_ME",
            },
            self.database_path,
        )
        self.business_id = self.profile["business_id"]

    def tearDown(self):
        self.temp_dir.cleanup()

    def ingest(self, event_type, payload, key, source="API"):
        return event_pipeline.ingest_event(
            business_id=self.business_id,
            actor_user_id=self.user_id,
            idempotency_key=key,
            event_type=event_type,
            source=source,
            payload=payload,
            database_path=self.database_path,
        )

    def test_duplicate_idempotency_key_does_not_double_count_stock(self):
        payload = {
            "sku_code": "SKU-A",
            "batch_id": "LOT-1",
            "zone_id": "ZONE-1",
            "quantity": 5,
        }
        first = self.ingest("SCAN_IN", payload, "scan-unique")
        retry = self.ingest("SCAN_IN", payload, "scan-unique")
        state = event_pipeline.get_business_state(self.business_id, self.database_path)

        self.assertFalse(first["duplicate"])
        self.assertTrue(retry["duplicate"])
        self.assertEqual(len(state["balances"]), 1)
        self.assertEqual(state["balances"][0]["available_qty"], 5)

    def test_import_batch_projects_stock_tracks_movement_and_rolls_back_atomically(self):
        batch_id = "import-batch-csv-test-0001"
        expiry_date = (date.today() + timedelta(days=12)).isoformat()
        receipt = self.ingest(
            "DATA_IMPORT",
            {
                "import_batch_id": batch_id,
                "items": [
                    {
                        "sku_code": "SKU-IMPORT",
                        "quantity": 10,
                        "direction": "in",
                        "batch_code": "BATCH-IMPORT",
                        "business_date": "2026-12-20",
                        "expiry_date": expiry_date,
                        "unit_cost": 25,
                    },
                    {
                        "sku_code": "SKU-IMPORT",
                        "quantity": 3,
                        "direction": "out",
                        "business_date": "2026-12-21",
                    },
                ],
            },
            f"import:{batch_id}",
            source="CSV_IMPORT",
        )

        self.assertEqual(receipt["source"], "CSV_IMPORT")
        self.assertTrue(receipt["undo_available"])
        state = event_pipeline.get_business_state(self.business_id, self.database_path)
        self.assertEqual(state["balances"][0]["available_qty"], 7)
        batches = event_pipeline.list_import_batches(self.business_id, self.database_path)
        self.assertEqual(batches[0]["rows_total"], 2)
        self.assertEqual((batches[0]["rows_in"], batches[0]["rows_out"]), (1, 1))
        self.assertEqual(
            event_pipeline.latest_unit_costs(self.business_id, self.database_path),
            {"SKU-IMPORT": 25},
        )
        self.assertEqual(
            event_pipeline.import_movement_history(self.business_id, self.database_path),
            [
                {"date": "2026-12-20", "inbound": 10, "outbound": 0},
                {"date": "2026-12-21", "inbound": 0, "outbound": 3},
            ],
        )
        imported_events = event_pipeline.list_business_events(
            self.business_id,
            source="CSV_IMPORT",
            database_path=self.database_path,
        )
        self.assertEqual([event["event_id"] for event in imported_events], [receipt["event_id"]])

        rollback = event_pipeline.undo_import_batch(
            self.business_id,
            batch_id,
            self.database_path,
        )
        self.assertEqual(rollback["status"], "undone")
        self.assertEqual(event_pipeline.get_business_state(self.business_id, self.database_path)["balances"], [])
        self.assertEqual(event_pipeline.import_movement_history(self.business_id, self.database_path), [])
        self.assertEqual(event_pipeline.latest_unit_costs(self.business_id, self.database_path), {})
        self.assertEqual(
            event_pipeline.list_import_batches(self.business_id, self.database_path)[0]["status"],
            "UNDONE",
        )

    def test_voice_adjustments_apply_inbound_and_outbound_directions(self):
        self.ingest(
            "VOICE_ADJUSTMENT",
            {
                "transcript": "Add four units",
                "entities": {
                    "item": "SKU-VOICE",
                    "qty": 4,
                    "direction": "in",
                },
            },
            "voice-add",
            source="VOICE_STT",
        )
        self.ingest(
            "VOICE_ADJUSTMENT",
            {
                "transcript": "Remove one unit",
                "entities": {
                    "item": "SKU-VOICE",
                    "qty": 1,
                    "direction": "out",
                },
            },
            "voice-remove",
            source="VOICE_STT",
        )

        state = event_pipeline.get_business_state(self.business_id, self.database_path)
        self.assertEqual(state["balances"][0]["available_qty"], 3)

    def test_inbound_stock_moves_to_a_new_bay_after_zone_exceeds_90_percent(self):
        self.ingest(
            "SCAN_IN",
            {"sku_code": "SKU-FULL", "zone_id": "WH_1", "quantity": 91, "zone_capacity": 100},
            "fill-zone",
        )
        receipt = self.ingest(
            "SCAN_IN",
            {"sku_code": "SKU-NEW", "zone_id": "WH_1", "quantity": 2, "zone_capacity": 100},
            "overflow-zone",
        )
        state = event_pipeline.get_business_state(self.business_id, self.database_path)

        self.assertEqual(
            receipt["payload"]["normalized_items"][0]["zone_id"],
            "WH_1_BAY_1",
        )
        self.assertTrue(any(balance["zone_id"] == "WH_1_BAY_1" for balance in state["balances"]))
        self.assertTrue(any(zone["zone_id"] == "WH_1_BAY_1" for zone in state["zones"]))
        self.assertTrue(any("automatically assigned" in warning for warning in receipt["warnings"]))

    def test_stockout_turns_warehouse_zone_red(self):
        receipt = self.ingest(
            "SCAN_OUT",
            {"sku_code": "SKU-EMPTY", "zone_id": "WH_2", "quantity": 1},
            "stockout-zone",
        )
        state = event_pipeline.get_business_state(self.business_id, self.database_path)

        self.assertEqual(receipt["color_state"], "RED")
        self.assertEqual(state["zones"][0]["color_state"], "RED")

    def test_expiry_pick_decrements_exact_lot_and_undo_restores_it(self):
        received = self.ingest(
            "SCAN_IN",
            {
                "sku_code": "SKU-MILK",
                "batch_id": "MILK-LOT-1",
                "zone_id": "WH_1",
                "rack_id": "WH_1-B",
                "bin_code": "WH_1-B-2-1",
                "expiry_date": "2027-01-10",
                "quantity": 10,
            },
            "milk-lot-in",
        )
        lot_id = received["payload"]["normalized_items"][0]["lot_id"]
        pick = self.ingest(
            "LOT_PICK_ALLOCATED",
            {
                "destination": "North Shop",
                "items": [{
                    "sku_code": "SKU-MILK",
                    "batch_id": "MILK-LOT-1",
                    "lot_id": lot_id,
                    "zone_id": "WH_1",
                    "rack_id": "WH_1-B",
                    "bin_code": "WH_1-B-2-1",
                    "quantity": 3,
                }],
            },
            "milk-lot-pick",
        )

        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            picked_qty = connection.execute(
                "SELECT qty_remaining FROM inventory_lots WHERE lot_id = ?",
                (lot_id,),
            ).fetchone()[0]
        self.assertEqual(picked_qty, 7)
        event_pipeline.undo_event(
            self.business_id,
            pick["event_id"],
            self.database_path,
        )
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            restored_qty = connection.execute(
                "SELECT qty_remaining FROM inventory_lots WHERE lot_id = ?",
                (lot_id,),
            ).fetchone()[0]
        self.assertEqual(restored_qty, 10)

    def test_expiry_quarantine_moves_lot_stock_out_and_can_be_undone(self):
        received = self.ingest(
            "SCAN_IN",
            {
                "sku_code": "SKU-EXPIRED",
                "batch_id": "EXPIRED-LOT",
                "zone_id": "WH_3",
                "expiry_date": "2026-01-01",
                "quantity": 4,
            },
            "expired-lot-in",
        )
        item = received["payload"]["normalized_items"][0]
        quarantine = self.ingest(
            "EXPIRY_QUARANTINED",
            {
                "items": [{
                    "sku_code": item["sku_id"],
                    "batch_id": item["batch_id"],
                    "lot_id": item["lot_id"],
                    "zone_id": item["zone_id"],
                    "rack_id": item["rack_id"],
                    "bin_code": item["bin_code"],
                    "quantity": 4,
                }],
            },
            "expired-lot-quarantine",
        )
        state = event_pipeline.get_business_state(self.business_id, self.database_path)
        self.assertEqual(state["balances"][0]["available_qty"], 0)
        self.assertEqual(state["balances"][0]["quarantined_qty"], 4)
        self.assertEqual(quarantine["color_state"], "RED")

        event_pipeline.undo_event(
            self.business_id,
            quarantine["event_id"],
            self.database_path,
        )
        state = event_pipeline.get_business_state(self.business_id, self.database_path)
        self.assertEqual(state["balances"][0]["available_qty"], 4)
        self.assertEqual(state["balances"][0]["quarantined_qty"], 0)

    def test_new_supplier_bill_adds_supplier_and_stock(self):
        receipt = self.ingest(
            "BILL_CAPTURED",
            {
                "parsed_supplier": {"name": "Fresh Grain Co", "phone": "555-0101"},
                "parsed_items": [{
                    "sku_code": "SKU-B",
                    "batch_id": "B-22",
                    "zone_id": "ZONE-2",
                    "quantity": 4,
                    "unit_cost": 8.5,
                }],
                "total_amount": 34,
            },
            "bill-unique",
            source="BILL_OCR",
        )
        state = event_pipeline.get_business_state(self.business_id, self.database_path)
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            supplier = connection.execute(
                "SELECT supplier_name, needs_confirmation FROM suppliers WHERE business_id = ?",
                (self.business_id,),
            ).fetchone()
            purchase_count = connection.execute(
                "SELECT COUNT(*) FROM purchase_history WHERE business_id = ?",
                (self.business_id,),
            ).fetchone()[0]

        self.assertEqual(receipt["status"], "PENDING_CONFIRMATION")
        self.assertEqual(supplier, ("Fresh Grain Co", 1))
        self.assertEqual(purchase_count, 1)
        self.assertEqual(state["balances"][0]["available_qty"], 4)

    def test_bill_rejects_negative_unit_cost_without_creating_supplier_or_stock(self):
        with self.assertRaisesRegex(ValueError, "unit_cost"):
            self.ingest(
                "BILL_CAPTURED",
                {
                    "parsed_supplier": {"name": "Bad Rate Supplier"},
                    "parsed_items": [{
                        "sku_code": "SKU-BAD-RATE",
                        "quantity": 2,
                        "unit_cost": -1,
                    }],
                    "total_amount": 10,
                },
                "bill-negative-rate",
                source="BILL_OCR",
            )

        state = event_pipeline.get_business_state(self.business_id, self.database_path)
        self.assertEqual(state["balances"], [])
        self.assertEqual(state["suppliers"], [])

    def test_undo_restores_exact_balance_and_zone_state(self):
        self.ingest(
            "SCAN_IN",
            {"sku_code": "SKU-C", "zone_id": "ZONE-3", "quantity": 8},
            "scan-before-undo",
        )
        before = event_pipeline.get_business_state(self.business_id, self.database_path)
        outbound = self.ingest(
            "SCAN_OUT",
            {"sku_code": "SKU-C", "zone_id": "ZONE-3", "quantity": 3},
            "scan-to-undo",
        )

        event_pipeline.undo_event(
            self.business_id,
            outbound["event_id"],
            self.database_path,
        )
        after = event_pipeline.get_business_state(self.business_id, self.database_path)

        self.assertEqual(after["balances"], before["balances"])
        self.assertEqual(after["zones"], before["zones"])
        undone = event_pipeline.get_event_for_business(
            self.business_id,
            outbound["event_id"],
            self.database_path,
        )
        self.assertEqual(undone["status"], "UNDONE")
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            reversal_count = connection.execute(
                "SELECT COUNT(*) FROM events WHERE event_type = 'COMPENSATING_REVERSAL'"
            ).fetchone()[0]
        self.assertEqual(reversal_count, 1)

    def test_counterfeit_flag_quarantines_batch_and_turns_zone_red(self):
        self.ingest(
            "SCAN_IN",
            {
                "sku_code": "SKU-D",
                "batch_id": "LOT-D",
                "zone_id": "ZONE-4",
                "quantity": 6,
            },
            "scan-counterfeit-stock",
        )
        receipt = self.ingest(
            "COUNTERFEIT_FLAG",
            {
                "sku_code": "SKU-D",
                "batch_id": "LOT-D",
                "zone_id": "ZONE-4",
                "reason": "Seal mismatch",
                "risk_score": 0.98,
            },
            "fake-flag",
        )
        state = event_pipeline.get_business_state(self.business_id, self.database_path)

        self.assertEqual(receipt["color_state"], "RED")
        self.assertEqual(state["balances"][0]["available_qty"], 0)
        self.assertEqual(state["balances"][0]["quarantined_qty"], 6)
        self.assertEqual(state["zones"][0]["color_state"], "RED")
        self.assertTrue(state["zones"][0]["has_quarantine"])

    def test_daily_close_is_idempotent_and_locks_new_events(self):
        self.ingest(
            "SCAN_IN",
            {"sku_code": "SKU-E", "zone_id": "ZONE-5", "quantity": 3},
            "scan-before-close",
        )

        closure = event_pipeline.close_daily_ledger(
            self.business_id,
            self.user_id,
            self.database_path,
        )
        retry = event_pipeline.close_daily_ledger(
            self.business_id,
            self.user_id,
            self.database_path,
        )

        self.assertFalse(closure["duplicate"])
        self.assertTrue(retry["duplicate"])
        self.assertEqual(closure["snapshot"]["balances"][0]["available_qty"], 3)
        with self.assertRaises(event_pipeline.LedgerLockedError):
            self.ingest(
                "SCAN_IN",
                {"sku_code": "SKU-E", "zone_id": "ZONE-5", "quantity": 1},
                "scan-after-close",
            )


if __name__ == "__main__":
    unittest.main()
