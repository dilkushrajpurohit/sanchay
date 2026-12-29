import unittest

import business_reporting


class BusinessReportingTests(unittest.TestCase):
    def test_daily_totals_exclude_undone_sales_and_price_damage(self):
        events = [
            {
                "event_id": "sale",
                "event_type": "VOICE_SALE",
                "payload": {
                    "quantity": 4,
                    "changed_quantity": 3,
                    "unit_price": 20,
                    "unit_cost": 12,
                },
            },
            {
                "event_id": "damage",
                "event_type": "INVENTORY_DAMAGED",
                "payload": {"quantity": 2, "unit_cost": 12},
            },
            {
                "event_id": "undo",
                "event_type": "UNDO",
                "payload": {"original_event_id": "sale"},
            },
        ]

        totals = business_reporting.aggregate_daily_events(
            business_reporting.active_events(events),
            lambda _payload: {},
        )

        self.assertEqual(totals["sales_event_count"], 0)
        self.assertEqual(totals["sales_units"], 0)
        self.assertEqual(totals["gross_profit"], 0)
        self.assertEqual(totals["damaged_units"], 2)
        self.assertEqual(totals["damaged_cost"], 24)

    def test_daily_totals_use_changed_quantity_for_sales(self):
        events = [{
            "event_id": "sale",
            "event_type": "VOICE_SALE",
            "payload": {
                "quantity": 5,
                "changed_quantity": 2,
                "unit_price": 30,
                "unit_cost": 18,
            },
        }]

        totals = business_reporting.aggregate_daily_events(
            events,
            lambda _payload: {},
        )

        self.assertEqual(totals["sales_event_count"], 1)
        self.assertEqual(totals["sales_units"], 2)
        self.assertEqual(totals["revenue"], 60)
        self.assertEqual(totals["gross_profit"], 24)


if __name__ == "__main__":
    unittest.main()
