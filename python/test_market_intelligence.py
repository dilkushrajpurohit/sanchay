import json
import os
import tempfile
import unittest
from datetime import datetime, timezone

import event_ledger
import market_intelligence


class MarketIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "market.sqlite3")
        event_ledger.initialize_ledger(self.database_path)
        with event_ledger._connect(self.database_path) as connection:
            for business_id, latitude, longitude in (
                ("business-a", 26.2389, 73.0243),
                ("business-b", 28.7041, 77.1674),
            ):
                connection.execute(
                    """
                    INSERT INTO business_profiles
                        (business_id, business_name, business_category, business_type,
                         business_size, team_size_bucket, created_at, latitude, longitude)
                    VALUES (?, ?, 'KIRANA_GROCERY', 'RETAILER', 'SMALL', 'JUST_ME', ?, ?, ?)
                    """,
                    (
                        business_id,
                        business_id,
                        datetime.now(timezone.utc).isoformat(),
                        latitude,
                        longitude,
                    ),
                )
        market_intelligence.initialize_market_data(self.database_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _record_sale(self, business_id, sku_id, name, quantity, event_type="SCAN_OUT"):
        now = datetime.now(timezone.utc).isoformat()
        with event_ledger._connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO events
                    (event_id, event_type, payload_json, source, timestamp,
                     business_id, status, created_at)
                VALUES (?, ?, ?, 'API', ?, ?, 'APPLIED', ?)
                """,
                (
                    f"{business_id}-{sku_id}-{quantity}",
                    event_type,
                    json.dumps({
                        "normalized_items": [{
                            "sku_id": sku_id,
                            "name": name,
                            "quantity": quantity,
                            "direction": "out",
                        }]
                    }),
                    now,
                    business_id,
                    now,
                ),
            )

    def test_dashboard_feed_contains_only_business_top_selling_supported_skus(self):
        self._record_sale("business-a", "SKU-WHEAT", "Wheat atta", 12)
        self._record_sale("business-a", "SKU-RICE", "Chawal", 8)
        self._record_sale("business-a", "SKU-TOOLS", "Power drill", 1000)
        self._record_sale("business-b", "SKU-OTHER-WHEAT", "Wheat", 5000)

        result = market_intelligence.dashboard_feed(
            self.database_path,
            "business-a",
            5,
        )

        self.assertEqual(
            {item["sku_id"] for item in result["items"]},
            {"SKU-WHEAT", "SKU-RICE"},
        )
        self.assertEqual(result["items"][0]["sku_id"], "SKU-WHEAT")
        self.assertTrue(all(item["source"] == "DEMO_SEED" for item in result["items"]))

    def test_freight_can_make_higher_sticker_price_the_better_landed_rate(self):
        distant_landed = market_intelligence.estimate_landed_price(2500, 1000)
        nearby_landed = market_intelligence.estimate_landed_price(2600, 0)

        self.assertGreater(distant_landed, nearby_landed)
        self.assertEqual(market_intelligence.estimate_freight_cost(1000), 120)

    def test_map_feature_colors_match_returned_market_signals(self):
        result = market_intelligence.map_data(
            self.database_path,
            "business-a",
            "wheat",
            None,
            None,
            20050,
        )

        self.assertGreaterEqual(len(result["features"]), 10)
        for feature in result["features"]:
            point = feature["properties"]
            matching_mandi = next(
                row for row in result["mandis"] if row["mandi_id"] == point["mandi_id"]
            )
            self.assertEqual(point["signal_color"], matching_mandi["signal_color"])
            self.assertIn(point["signal_color"], {"GREEN", "YELLOW", "RED"})

    def test_all_commodity_map_groups_each_mandi_and_includes_each_seeded_price(self):
        result = market_intelligence.map_data(
            self.database_path,
            "business-a",
            "sabhi",
            None,
            None,
            20050,
        )

        self.assertEqual(result["commodity"], "all")
        self.assertEqual(len(result["features"]), 10)
        self.assertTrue(all(
            len(feature["properties"]["prices"]) == len(market_intelligence.COMMODITIES)
            for feature in result["features"]
        ))

    def test_mandi_detail_has_30_day_history_and_landed_cost_inputs(self):
        first_mandi = market_intelligence.MANDIS[0][0]
        result = market_intelligence.mandi_details(
            self.database_path,
            "business-a",
            first_mandi,
            "wheat",
        )

        self.assertEqual(len(result["history"]), 30)
        self.assertIsNotNone(result["estimated_freight"])
        self.assertIsNotNone(result["landed_price"])
        self.assertIn("lag_days", result["lead_lag"])


if __name__ == "__main__":
    unittest.main()
