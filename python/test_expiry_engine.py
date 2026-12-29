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


if __name__ == "__main__":
    unittest.main()
