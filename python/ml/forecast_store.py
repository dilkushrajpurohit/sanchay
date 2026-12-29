"""SQLite persistence for forecast runs, diagnostics, policies, and covariate vintages."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
import uuid


MODEL_VERSION = "sanchay-forecast-1"


def initialize(database_path: str) -> None:
    with closing(sqlite3.connect(database_path, timeout=20)) as connection, connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS forecast_runs (
                run_id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL,
                observed_as_of TEXT NOT NULL,
                model_version TEXT NOT NULL,
                horizon_days INTEGER NOT NULL CHECK (horizon_days BETWEEN 1 AND 90),
                created_at TEXT NOT NULL,
                metrics_json TEXT NOT NULL DEFAULT '{}',
                provenance_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS forecast_runs_latest
                ON forecast_runs (business_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS forecast_quantiles (
                run_id TEXT NOT NULL REFERENCES forecast_runs(run_id),
                sku_id TEXT NOT NULL,
                location_id TEXT NOT NULL,
                target_date TEXT NOT NULL,
                q10 REAL NOT NULL,
                q50 REAL NOT NULL,
                q90 REAL NOT NULL,
                actual REAL,
                is_stockout_censored INTEGER NOT NULL DEFAULT 0,
                is_festival INTEGER NOT NULL DEFAULT 0,
                external_features_json TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY (run_id, sku_id, location_id, target_date)
            );
            CREATE INDEX IF NOT EXISTS forecast_quantiles_sku
                ON forecast_quantiles (run_id, sku_id, location_id, target_date);
            CREATE TABLE IF NOT EXISTS backtest_metrics (
                metric_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES forecast_runs(run_id),
                business_id TEXT NOT NULL,
                sku_id TEXT NOT NULL,
                location_id TEXT NOT NULL,
                model_name TEXT NOT NULL,
                mase REAL,
                smape REAL,
                pinball_q10 REAL,
                pinball_q50 REAL,
                pinball_q90 REAL,
                quantile_coverage_q10 REAL,
                quantile_coverage_q50 REAL,
                quantile_coverage_q90 REAL,
                crps REAL,
                interval_coverage REAL,
                segment_tier TEXT,
                period_type TEXT,
                stockout_cost REAL NOT NULL DEFAULT 0,
                holding_cost REAL NOT NULL DEFAULT 0,
                po_spend REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS backtest_metrics_business
                ON backtest_metrics (business_id, created_at DESC, model_name);
            CREATE TABLE IF NOT EXISTS policy_recommendations (
                run_id TEXT NOT NULL REFERENCES forecast_runs(run_id),
                business_id TEXT NOT NULL,
                sku_id TEXT NOT NULL,
                location_id TEXT NOT NULL,
                order_quantity REAL NOT NULL,
                reorder_point REAL NOT NULL,
                recommendation_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (run_id, sku_id, location_id)
            );
            CREATE TABLE IF NOT EXISTS forecast_covariate_vintages (
                business_id TEXT NOT NULL,
                sku_id TEXT NOT NULL DEFAULT '*',
                location_id TEXT NOT NULL DEFAULT '*',
                target_date TEXT NOT NULL,
                published_at TEXT NOT NULL,
                feature_name TEXT NOT NULL,
                feature_value REAL NOT NULL,
                source TEXT NOT NULL,
                PRIMARY KEY (
                    business_id, sku_id, location_id, target_date,
                    published_at, feature_name, source
                )
            );
            CREATE INDEX IF NOT EXISTS covariate_vintages_asof
                ON forecast_covariate_vintages
                   (business_id, target_date, published_at);
            """
        )
        metric_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(backtest_metrics)")
        }
        for column, definition in (
            ("quantile_coverage_q10", "REAL"),
            ("quantile_coverage_q50", "REAL"),
            ("quantile_coverage_q90", "REAL"),
            ("segment_tier", "TEXT"),
            ("period_type", "TEXT"),
        ):
            if column not in metric_columns:
                connection.execute(
                    f"ALTER TABLE backtest_metrics ADD COLUMN {column} {definition}"
                )


def save_run(
    *,
    database_path: str,
    business_id: str,
    observed_as_of: str,
    horizon_days: int,
    forecasts: list[dict],
    policies: list[dict],
    metrics: list[dict],
    provenance: dict,
) -> str:
    initialize(database_path)
    run_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(database_path, timeout=20)) as connection, connection:
        connection.execute(
            """
            INSERT INTO forecast_runs (
                run_id, business_id, observed_as_of, model_version,
                horizon_days, created_at, metrics_json, provenance_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id, business_id, observed_as_of, MODEL_VERSION,
                horizon_days, created_at, json.dumps({"models": metrics}),
                json.dumps(provenance),
            ),
        )
        connection.executemany(
            """
            INSERT INTO forecast_quantiles (
                run_id, sku_id, location_id, target_date, q10, q50, q90,
                actual, is_stockout_censored, is_festival, external_features_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    run_id, row["sku_id"], row["location_id"], row["target_date"],
                    row["q10"], row["q50"], row["q90"], row.get("actual"),
                    int(row.get("is_stockout_censored", False)),
                    int(row.get("is_festival", False)),
                    json.dumps(row.get("external_features", {})),
                )
                for row in forecasts
            ],
        )
        connection.executemany(
            """
            INSERT INTO policy_recommendations (
                run_id, business_id, sku_id, location_id, order_quantity,
                reorder_point, recommendation_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    run_id, business_id, row["sku_id"], row["location_id"],
                    row["order_quantity"], row["reorder_point"],
                    json.dumps(row), created_at,
                )
                for row in policies
            ],
        )
        connection.executemany(
            """
            INSERT INTO backtest_metrics (
                metric_id, run_id, business_id, sku_id, location_id,
                model_name, mase, smape, pinball_q10, pinball_q50, pinball_q90,
                quantile_coverage_q10, quantile_coverage_q50,
                quantile_coverage_q90, crps, interval_coverage, segment_tier,
                period_type, stockout_cost, holding_cost,
                po_spend, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    str(uuid.uuid4()), run_id, business_id,
                    metric.get("sku_id", "*"), metric.get("location_id", "*"),
                    metric["model_name"], metric.get("mase"), metric.get("smape"),
                    metric.get("pinball_q10"), metric.get("pinball_q50"),
                    metric.get("pinball_q90"), metric.get("quantile_coverage_q10"),
                    metric.get("quantile_coverage_q50"),
                    metric.get("quantile_coverage_q90"), metric.get("crps"),
                    metric.get("interval_coverage"), metric.get("segment_tier"),
                    metric.get("period_type"),
                    metric.get("stockout_cost", 0), metric.get("holding_cost", 0),
                    metric.get("po_spend", 0), created_at,
                )
                for metric in metrics
            ],
        )
    return run_id


def latest_forecast(database_path: str, business_id: str, sku_id: str) -> dict | None:
    initialize(database_path)
    with closing(sqlite3.connect(database_path, timeout=20)) as connection:
        connection.row_factory = sqlite3.Row
        run = connection.execute(
            """
            SELECT r.* FROM forecast_runs r
            JOIN forecast_quantiles q ON q.run_id = r.run_id
            WHERE r.business_id = ? AND q.sku_id = ?
            ORDER BY r.created_at DESC LIMIT 1
            """,
            (business_id, sku_id),
        ).fetchone()
        if run is None:
            return None
        rows = connection.execute(
            """
            SELECT * FROM forecast_quantiles
            WHERE run_id = ? AND sku_id = ?
            ORDER BY location_id, target_date
            """,
            (run["run_id"], sku_id),
        ).fetchall()
        policy_rows = connection.execute(
            """
            SELECT recommendation_json FROM policy_recommendations
            WHERE run_id = ? AND sku_id = ?
            """,
            (run["run_id"], sku_id),
        ).fetchall()
    if not rows:
        return None
    result = dict(run)
    result["forecasts"] = [
        {
            **dict(row),
            "is_stockout_censored": bool(row["is_stockout_censored"]),
            "is_festival": bool(row["is_festival"]),
            "external_features": json.loads(row["external_features_json"]),
        }
        for row in rows
    ]
    result["policies"] = [json.loads(row["recommendation_json"]) for row in policy_rows]
    return result


def leaderboard(database_path: str, business_id: str, limit: int = 20) -> dict:
    initialize(database_path)
    with closing(sqlite3.connect(database_path, timeout=20)) as connection:
        connection.row_factory = sqlite3.Row
        metrics = connection.execute(
            """
            SELECT model_name,
                   AVG(mase) AS mase, AVG(smape) AS smape,
                   AVG(pinball_q10) AS pinball_q10,
                   AVG(pinball_q50) AS pinball_q50,
                   AVG(pinball_q90) AS pinball_q90,
                   AVG(quantile_coverage_q10) AS quantile_coverage_q10,
                   AVG(quantile_coverage_q50) AS quantile_coverage_q50,
                   AVG(quantile_coverage_q90) AS quantile_coverage_q90,
                   AVG(crps) AS crps,
                   AVG(interval_coverage) AS interval_coverage,
                   SUM(stockout_cost) AS stockout_cost,
                   SUM(holding_cost) AS holding_cost,
                   SUM(po_spend) AS po_spend,
                   COUNT(*) AS evaluated_series
            FROM backtest_metrics
            WHERE business_id = ?
            GROUP BY model_name
            ORDER BY COALESCE(mase, 1e99), model_name
            LIMIT ?
            """,
            (business_id, limit),
        ).fetchall()
        pareto = connection.execute(
            """
            SELECT model_name, SUM(holding_cost) AS holding_cost,
                   SUM(stockout_cost) AS stockout_cost,
                   SUM(po_spend) AS po_spend
            FROM backtest_metrics
            WHERE business_id = ?
            GROUP BY model_name
            ORDER BY SUM(holding_cost), SUM(stockout_cost)
            """,
            (business_id,),
        ).fetchall()
        segments = connection.execute(
            """
            SELECT segment_tier, model_name, AVG(mase) AS mase,
                   AVG(smape) AS smape, AVG(interval_coverage) AS interval_coverage,
                   COUNT(*) AS evaluated_series
            FROM backtest_metrics
            WHERE business_id = ? AND segment_tier IS NOT NULL
            GROUP BY segment_tier, model_name
            ORDER BY segment_tier, COALESCE(AVG(mase), 1e99)
            """,
            (business_id,),
        ).fetchall()
    return {
        "leaderboard": [dict(row) for row in metrics],
        "cost_service_pareto": [dict(row) for row in pareto],
        "segment_breakdown": [dict(row) for row in segments],
    }


def store_covariate_vintage(
    *,
    database_path: str,
    business_id: str,
    target_date: str,
    feature_name: str,
    feature_value: float,
    published_at: str,
    source: str,
    sku_id: str = "*",
    location_id: str = "*",
) -> None:
    initialize(database_path)
    with closing(sqlite3.connect(database_path, timeout=20)) as connection, connection:
        connection.execute(
            """
            INSERT OR REPLACE INTO forecast_covariate_vintages (
                business_id, sku_id, location_id, target_date, published_at,
                feature_name, feature_value, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                business_id, sku_id, location_id, target_date, published_at,
                feature_name, feature_value, source,
            ),
        )
