import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
import json
from contextlib import closing

import auth_store
import event_ledger
import event_pipeline
from ml import delay_model, feature_store, forecast_service, forecast_store, forecasting, inventory_opt


class ForecastingEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "forecast.sqlite3")
        user = auth_store.create_user(
            full_name="Owner",
            email="forecast-owner@example.test",
            password="example-pass",
            role="OWNER",
            database_path=self.database_path,
        )
        self.user_id = user["user_id"]
        profile = auth_store.save_profile(
            self.user_id,
            {
                "business_name": "Forecast Shop",
                "business_category": "KIRANA_GROCERY",
                "business_type": "RETAILER",
                "business_size": "SMALL",
                "team_size_bucket": "JUST_ME",
            },
            self.database_path,
        )
        self.business_id = profile["business_id"]
        event_ledger.initialize_ledger(self.database_path)
        event_pipeline.initialize_pipeline(self.database_path)
        forecast_store.initialize(self.database_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def add_event(
        self,
        event_id,
        event_type,
        timestamp,
        quantity,
        *,
        status="APPLIED",
        applied_quantity=None,
        sku_id="SKU-A",
        location_id="ZONE-1",
        censored=False,
    ):
        created_at = timestamp.isoformat()
        payload = {
            "normalized_items": [{
                "sku_id": sku_id,
                "zone_id": location_id,
                "direction": "out",
                "quantity": quantity,
                "applied_quantity": quantity if applied_quantity is None else applied_quantity,
                "unit_price": 2.0,
                "is_stockout_censored": censored,
            }],
        }
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO events (
                    event_id, event_type, payload_json, source, timestamp,
                    idempotency_key, business_id, actor_user_id, confidence_score,
                    status, created_at, undo_expires_at, projection_before_json
                ) VALUES (?, ?, ?, 'API', ?, ?, ?, ?, 1, ?, ?, NULL, '{}')
                """,
                (
                    event_id, event_type, json.dumps(payload),
                    created_at, event_id, self.business_id, self.user_id,
                    status, created_at,
                ),
            )

    def test_point_in_time_features_exclude_future_events_and_covariate_vintages(self):
        self.add_event(
            "past-sale",
            "SCAN_OUT",
            datetime(2026, 1, 9, tzinfo=timezone.utc),
            3,
        )
        self.add_event(
            "future-sale",
            "SCAN_OUT",
            datetime(2026, 1, 11, tzinfo=timezone.utc),
            100,
        )
        forecast_store.store_covariate_vintage(
            database_path=self.database_path,
            business_id=self.business_id,
            target_date="2026-01-11",
            feature_name="demand_multiplier",
            feature_value=1.2,
            published_at="2026-01-09T00:00:00+00:00",
            source="weather-demo",
        )
        forecast_store.store_covariate_vintage(
            database_path=self.database_path,
            business_id=self.business_id,
            target_date="2026-01-11",
            feature_name="demand_multiplier",
            feature_value=3.0,
            published_at="2026-01-12T00:00:00+00:00",
            source="later-vintage",
        )

        series, _, as_of = feature_store.load_business_series(
            self.database_path,
            self.business_id,
            "2026-01-10T12:00:00+00:00",
        )
        features = feature_store.point_in_time_features(
            self.database_path,
            self.business_id,
            "SKU-A",
            "ZONE-1",
            "2026-01-11",
            as_of,
        )

        self.assertEqual([row["demand"] for row in series[("SKU-A", "ZONE-1")]], [3, 0])
        self.assertEqual(features["external_covariates"]["demand_multiplier"], 1.2)

    def test_undone_event_is_visible_only_before_its_reversal_time(self):
        original_time = datetime(2026, 1, 3, tzinfo=timezone.utc)
        reversal_time = datetime(2026, 1, 5, tzinfo=timezone.utc)
        self.add_event(
            "undone-sale",
            "SCAN_OUT",
            original_time,
            4,
            status="UNDONE",
        )
        reversal_payload = {"original_event_id": "undone-sale"}
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO events (
                    event_id, event_type, payload_json, source, timestamp,
                    idempotency_key, business_id, actor_user_id, confidence_score,
                    status, created_at, undo_expires_at, projection_before_json
                ) VALUES (?, 'COMPENSATING_REVERSAL', ?, 'API', ?, ?, ?, NULL, 1,
                          'APPLIED', ?, NULL, '{}')
                """,
                (
                    "undo-reversal",
                    json.dumps(reversal_payload),
                    reversal_time.isoformat(),
                    "undo-reversal",
                    self.business_id,
                    reversal_time.isoformat(),
                ),
            )

        before_reversal, _, _ = feature_store.load_business_series(
            self.database_path, self.business_id, "2026-01-04T00:00:00+00:00"
        )
        after_reversal, _, _ = feature_store.load_business_series(
            self.database_path, self.business_id, "2026-01-06T00:00:00+00:00"
        )
        self.assertEqual(before_reversal[("SKU-A", "ZONE-1")][0]["demand"], 4)
        self.assertEqual(after_reversal, {})

    def test_hierarchical_reconciliation_sums_bottom_level_series(self):
        result = forecasting.reconcile_bottom_up(
            {"sku-a": [1.0, 2.0], "sku-b": [3.0, 4.0]},
            {"sku-a": "category", "sku-b": "category"},
        )
        self.assertEqual(result["category"], [4.0, 6.0])

    def test_stockout_censoring_uses_uncensored_same_weekday_demand(self):
        rows = [
            {"date": "2026-01-05", "demand": 12, "is_stockout_censored": False},
            {"date": "2026-01-12", "demand": 8, "is_stockout_censored": False},
            {"date": "2026-01-19", "demand": 1, "is_stockout_censored": True},
        ]
        adjusted = feature_store.estimate_censored_demand(rows)
        self.assertEqual(adjusted[:2], [12, 8])
        self.assertGreater(adjusted[2], rows[2]["demand"])

    def test_delay_model_falls_back_explicitly_and_uses_observed_lead_times(self):
        observed = delay_model.fit_delay_distribution([3, 5, 4], default_days=7)
        fallback = delay_model.fit_delay_distribution([], default_days=6)
        self.assertEqual(observed["source"], "business_event_history")
        self.assertEqual(observed["lead_time_mean"], 4)
        self.assertEqual(fallback["source"], "configured_fallback")

    def test_lead_time_convolution_policy_reduces_stockout_and_waste_cost(self):
        history = [0, 0, 2, 4, 5, 8, 12, 18, 24, 30]
        lead_times = [1, 2, 7]
        policy = inventory_opt.optimize_order(
            daily_demand=history,
            lead_times=lead_times,
            current_stock=0,
            unit_cost=1,
            unit_price=3,
            spoilage_cost=0.2,
            supplier_reliability=1,
        )
        samples = inventory_opt.lead_time_demand_samples(history, lead_times)
        naive_order = sum(history) / len(history) * sum(lead_times) / len(lead_times)
        optimized_cost = inventory_opt.replay_cost(
            samples,
            stock=0,
            order_quantity=policy["order_quantity"],
            unit_cost=1,
            unit_price=3,
            spoilage_cost=0.2,
        )
        naive_cost = inventory_opt.replay_cost(
            samples,
            stock=0,
            order_quantity=naive_order,
            unit_cost=1,
            unit_price=3,
            spoilage_cost=0.2,
        )
        self.assertLess(
            optimized_cost["stockout_cost"] + optimized_cost["holding_cost"],
            naive_cost["stockout_cost"] + naive_cost["holding_cost"],
        )

    def test_forecast_run_persists_worker_cards_and_analyst_diagnostics(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for day in range(45):
            self.add_event(
                f"sale-{day}",
                "SCAN_OUT",
                start + timedelta(days=day),
                2 + day % 5,
            )

        result = forecast_service.run_forecast(
            business_id=self.business_id,
            horizon_days=7,
            as_of_timestamp="2026-02-20T00:00:00+00:00",
            database_path=self.database_path,
        )
        worker_result = forecast_service.latest_worker_cards(
            self.business_id,
            database_path=self.database_path,
        )
        default_result = forecast_service.get_forecast(
            self.business_id,
            "SKU-A",
            database_path=self.database_path,
        )
        analyst_result = forecast_service.get_forecast(
            self.business_id,
            "SKU-A",
            include_diagnostics=True,
            database_path=self.database_path,
        )
        leaderboard = forecast_store.leaderboard(self.database_path, self.business_id)

        self.assertEqual(len(result["worker_action_cards"]), 1)
        self.assertEqual(len(worker_result["cards"]), 1)
        self.assertNotIn("provenance_badge", default_result)
        self.assertIn("historical_actuals", analyst_result["diagnostics"])
        self.assertTrue(leaderboard["leaderboard"])

    def test_imported_outbound_history_feeds_the_latest_forecast_with_model_provenance(self):
        now = datetime.now(timezone.utc)
        first_date = (now.date() - timedelta(days=2)).isoformat()
        sale_date = (now.date() - timedelta(days=1)).isoformat()
        event_pipeline.ingest_event(
            business_id=self.business_id,
            actor_user_id=self.user_id,
            idempotency_key="forecast-import-history",
            event_type="DATA_IMPORT",
            source="CSV_IMPORT",
            payload={
                "import_batch_id": "forecast-import-history-batch",
                "items": [
                    {
                        "sku_code": "SKU-A",
                        "quantity": 20,
                        "direction": "in",
                        "business_date": first_date,
                    },
                    {
                        "sku_code": "SKU-A",
                        "quantity": 4,
                        "direction": "out",
                        "business_date": sale_date,
                    },
                ],
            },
            database_path=self.database_path,
        )

        forecast_service.run_forecast(
            business_id=self.business_id,
            horizon_days=7,
            as_of_timestamp=now + timedelta(seconds=5),
            database_path=self.database_path,
        )
        worker_result = forecast_service.latest_worker_cards(
            self.business_id,
            database_path=self.database_path,
        )

        self.assertEqual(worker_result["horizon_days"], 7)
        self.assertIn("seasonal_naive", worker_result["models_used"])
        self.assertIn("ensemble", worker_result["models_used"])
        self.assertEqual(worker_result["cards"][0]["sku_id"], "SKU-A")


if __name__ == "__main__":
    unittest.main()
