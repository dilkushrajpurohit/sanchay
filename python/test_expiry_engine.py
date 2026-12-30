import unittest
from datetime import date

import expiry_engine


class ExpiryEngineTests(unittest.TestCase):
    def test_gs1_expiry_and_batch_are_extracted(self):
        result = expiry_engine.extract_expiry(
            barcode="(01)09506000134352(17)270630(10)LOT-42",
            captured_on=date(2026, 12, 24),
        )

        self.assertEqual(result["expiry_date"], "2027-06-30")
        self.assertEqual(result["batch_code"], "LOT-42")
        self.assertEqual(result["expiry_source"], "GS1_AI_17")

    def test_ocr_and_category_fallback_keep_source_confidence_explicit(self):
        scanned = expiry_engine.extract_expiry(
            ocr_text="EXP: 24/12/2027\nMFG: 24/12/2026",
            captured_on=date(2026, 12, 24),
        )
        inferred = expiry_engine.extract_expiry(
            category="KIRANA_GROCERY",
            product_name="Rice bag",
            manufacture_date="2026-01-01",
            captured_on=date(2026, 12, 24),
        )

        self.assertEqual(scanned["expiry_date"], "2027-12-24")
        self.assertEqual(scanned["expiry_source"], "LABEL_OCR")
        self.assertEqual(scanned["manufacture_date"], "2026-12-24")
        self.assertEqual(inferred["expiry_source"], "INFERRED_ESTIMATE")
        self.assertEqual(inferred["expiry_confidence"], 0.3)

    def test_transit_aware_fefo_skips_lot_that_will_not_survive_delivery(self):
        transit = expiry_engine.estimate_transit(
            transit_days_p50=2,
            transit_days_p90=4,
            delay_probability=0.25,
        )
        plan = expiry_engine.plan_fefo(
            [
                {
                    "lot_id": "near",
                    "sku_id": "SKU-MILK",
                    "batch_code": "NEAR",
                    "zone_id": "WH_1",
                    "rack_id": "WH_1-A",
                    "bin_code": "WH_1-A-1-0",
                    "qty_remaining": 10,
                    "expiry_date": "2026-12-26",
                },
                {
                    "lot_id": "safe",
                    "sku_id": "SKU-MILK",
                    "batch_code": "SAFE",
                    "zone_id": "WH_1",
                    "rack_id": "WH_1-B",
                    "bin_code": "WH_1-B-1-0",
                    "qty_remaining": 10,
                    "expiry_date": "2027-01-20",
                },
            ],
            5,
            transit,
            today=date(2026, 12, 24),
        )

        self.assertEqual([lot["lot_id"] for lot in plan["chosen_lots"]], ["safe"])
        self.assertEqual(plan["skipped_lots"][0]["reason_codes"], ["ARRIVES_EXPIRED"])
        self.assertTrue(plan["explanation"]["reason_codes"])
        self.assertEqual(plan["explanation"]["inputs"]["transit_days_p90"], 4)

    def test_partial_demand_splits_across_exact_bins_with_reasons(self):
        transit = expiry_engine.estimate_transit(transit_days_p50=1, transit_days_p90=2)
        plan = expiry_engine.plan_fefo(
            [
                {
                    "lot_id": "lot-a",
                    "sku_id": "SKU-RICE",
                    "batch_code": "A",
                    "zone_id": "WH_1",
                    "rack_id": "WH_1-A",
                    "bin_code": "WH_1-A-1-0",
                    "qty_remaining": 3,
                    "expiry_date": "2027-01-20",
                },
                {
                    "lot_id": "lot-b",
                    "sku_id": "SKU-RICE",
                    "batch_code": "B",
                    "zone_id": "WH_1",
                    "rack_id": "WH_1-B",
                    "bin_code": "WH_1-B-1-0",
                    "qty_remaining": 4,
                    "expiry_date": "2027-02-20",
                },
            ],
            5,
            transit,
            today=date(2026, 12, 24),
        )

        self.assertEqual([lot["quantity"] for lot in plan["chosen_lots"]], [3, 2])
        self.assertEqual(
            [lot["bin_code"] for lot in plan["chosen_lots"]],
            ["WH_1-A-1-0", "WH_1-B-1-0"],
        )
        self.assertTrue(all(lot["reason_codes"] for lot in plan["chosen_lots"]))
        self.assertEqual(plan["unfilled_quantity"], 0)

    def test_allocate_normalizes_ddmmyyyy_and_tally_relative_period(self):
        iso_ocr, err_ocr = expiry_engine.normalize_expiry_date("30/12/2026")
        iso_tally, err_tally = expiry_engine.normalize_expiry_date(
            None, manufacture_date="2026-12-26", expiry_period="4 Days"
        )
        iso_missing, err_missing = expiry_engine.normalize_expiry_date("not-a-date")

        self.assertEqual((iso_ocr, err_ocr), ("2026-12-30", None))
        self.assertEqual((iso_tally, err_tally), ("2026-12-30", None))
        self.assertIsNone(iso_missing)
        self.assertIn("unparseable_expiry_date", err_missing)

    def test_allocate_does_not_hard_block_short_dated_and_surfaces_needs_review(self):
        result = expiry_engine.allocate_dispatch_batches(
            [
                {
                    "lot_id": "expired",
                    "batch_code": "EXP-1",
                    "sku_id": "MILK",
                    "qty_remaining": 10,
                    "expiry_date": "2026-12-25",
                },
                {
                    "lot_id": "null-exp",
                    "batch_code": "NULL-1",
                    "sku_id": "MILK",
                    "qty_remaining": 8,
                    "expiry_date": None,
                },
                {
                    "lot_id": "zero",
                    "batch_code": "ZERO-1",
                    "sku_id": "MILK",
                    "qty_remaining": 0,
                    "expiry_date": "2027-01-05",
                },
                {
                    "lot_id": "short-dated",
                    "batch_code": "B-2612-A",
                    "sku_id": "MILK",
                    "qty_remaining": 3,
                    "expiry_date": "30/12/2026",
                    "manufacture_date": "2026-12-23",
                    "unit_cost": 50,
                },
                {
                    "lot_id": "tally-rel",
                    "batch_code": "B-2612-B",
                    "sku_id": "MILK",
                    "qty_remaining": 5,
                    "manufacture_date": "2026-12-28",
                    "expiry_period": "4 Days",
                    "unit_cost": 50,
                },
            ],
            5,
            reference_date="2026-12-28",
            buyer_avg_daily_take_units=3,
            avg_daily_sales_units=1,
            route_name="Route A",
        )

        self.assertEqual([b["batch_no"] for b in result["allocated_batches"]], ["B-2612-A", "B-2612-B"])
        self.assertEqual([b["qty_allocated"] for b in result["allocated_batches"]], [3, 2])
        self.assertEqual(result["shortfall_qty"], 0)
        self.assertTrue(result["FEFO_compliant"])
        self.assertEqual([r["batch_no"] for r in result["needs_review"]], ["NULL-1"])
        reasons = {r["batch_no"]: r["reason"] for r in result["rejected_batches"]}
        self.assertEqual(reasons["EXP-1"], "expired")
        self.assertEqual(reasons["NULL-1"], "missing_expiry_date")
        self.assertEqual(reasons["ZERO-1"], "zero_stock")
        self.assertTrue(any("Route A" in w for w in result["warnings"]))

    def test_allocate_prefers_buyer_absorbable_and_value_at_risk(self):
        result = expiry_engine.allocate_dispatch_batches(
            [
                {
                    "lot_id": "lot-low-cost",
                    "batch_code": "LOW-COST",
                    "sku_id": "CURD",
                    "qty_remaining": 10,
                    "expiry_date": "2026-12-31",
                    "unit_cost": 10,
                },
                {
                    "lot_id": "lot-high-cost",
                    "batch_code": "HIGH-COST",
                    "sku_id": "CURD",
                    "qty_remaining": 10,
                    "expiry_date": "2026-12-31",
                    "unit_cost": 200,
                },
            ],
            4,
            reference_date="2026-12-28",
            buyer_avg_daily_take_units=5,
            avg_daily_sales_units=1,
        )

        self.assertEqual(result["allocated_batches"][0]["batch_no"], "HIGH-COST")
        self.assertGreater(
            result["allocated_batches"][0]["value_at_risk_inr"],
            0,
        )

    def test_allocate_strict_buyer_contract_rejects_short_dated(self):
        result = expiry_engine.allocate_dispatch_batches(
            [
                {
                    "lot_id": "short",
                    "batch_code": "SHORT",
                    "sku_id": "MILK",
                    "qty_remaining": 5,
                    "expiry_date": "2026-12-29",
                },
            ],
            5,
            reference_date="2026-12-28",
            strict_buyer_contract=True,
            min_shelf_life_days=3,
        )

        self.assertEqual(result["allocated_batches"], [])
        self.assertEqual(result["shortfall_qty"], 5)
        self.assertEqual(result["rejected_batches"][0]["reason"], "buyer_velocity_mismatch")
        self.assertIn("SHORT: buyer_velocity_mismatch (1d)", result["warnings"][0])


if __name__ == "__main__":
    unittest.main()
