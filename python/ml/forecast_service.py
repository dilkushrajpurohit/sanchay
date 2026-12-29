"""Business-scoped forecast orchestration and worker-facing action cards."""

from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import sqlite3

import auth_store
from ml import delay_model, feature_store, forecast_store, forecasting, inventory_opt


DATABASE_PATH = auth_store.DATABASE_PATH


def _cost_inputs(database_path: str, business_id: str, as_of: datetime) -> tuple[dict, dict]:
    costs = {}
    prices = {}
    with closing(sqlite3.connect(database_path, timeout=20)) as connection:
        rows = connection.execute(
            """
            SELECT e.event_id, e.event_type, e.payload_json, e.created_at, e.status,
                   s.snapshot_json
            FROM events e
            LEFT JOIN event_projection_snapshots s ON s.event_id = e.event_id
            WHERE e.business_id = ? AND e.event_type = 'BILL_CAPTURED'
            ORDER BY e.created_at
            """,
            (business_id,),
        ).fetchall()
        reversals = connection.execute(
            """
            SELECT payload_json, created_at FROM events
            WHERE business_id = ? AND event_type = 'COMPENSATING_REVERSAL'
            """,
            (business_id,),
        ).fetchall()
    reversed_at_by_event = {}
    for payload_json, created_at in reversals:
        try:
            original_id = json.loads(payload_json).get("original_event_id")
            if original_id:
                reversed_at_by_event[original_id] = created_at
        except (TypeError, json.JSONDecodeError):
            continue
    for event_id, event_type, payload_json, created_at, status, snapshot_json in rows:
        if status == "REJECTED":
            continue
        if feature_store.normalize_as_of(created_at) > as_of:
            continue
        reversed_at = reversed_at_by_event.get(event_id)
        if status == "UNDONE" and reversed_at and feature_store.normalize_as_of(reversed_at) <= as_of:
            continue
        if status == "PENDING_CONFIRMATION":
            try:
                if not json.loads(snapshot_json or "{}").get("applied", False):
                    continue
            except json.JSONDecodeError:
                continue
        try:
            payload = json.loads(payload_json)
        except (TypeError, json.JSONDecodeError):
            continue
        for item in payload.get("normalized_items", []):
            sku_id = str(item.get("sku_id") or "")
            if not sku_id:
                continue
            try:
                if item.get("unit_cost") is not None:
                    costs[sku_id] = float(item["unit_cost"])
                if item.get("unit_price") is not None:
                    prices[sku_id] = float(item["unit_price"])
            except (TypeError, ValueError):
                continue
    return costs, prices


def _worker_card(
    *,
    sku_id: str,
    horizon: int,
    q10: float,
    q50: float,
    q90: float,
    stock: float,
    unit: str,
    language: str,
) -> dict:
    if stock < q50:
        color = "RED"
    elif stock < q90:
        color = "YELLOW"
    else:
        color = "GREEN"
    if language == "hi":
        sentence = (
            f"Agle {horizon} din mein {q50:g} {unit} {sku_id} ki zaroorat hai; "
            f"safe range {q10:g} se {q90:g} {unit} hai."
        )
    elif language == "hinglish":
        sentence = (
            f"Agle {horizon} din mein {q50:g} {unit} {sku_id} chahiye; "
            f"safe range {q10:g} se {q90:g} {unit} hai."
        )
    else:
        sentence = (
            f"Plan for {q50:g} {unit} of {sku_id} over the next {horizon} days; "
            f"the safe range is {q10:g} to {q90:g} {unit}."
        )
    return {
        "sku_id": sku_id,
        "color": color,
        "sentence": sentence,
        "tts": sentence,
        "forecast_units": {"q10": q10, "q50": q50, "q90": q90, "unit": unit},
        "current_stock": stock,
    }


def run_forecast(
    *,
    business_id: str,
    horizon_days: int,
    requested_skus: list[str] | None = None,
    as_of_timestamp: str | datetime | None = None,
    default_lead_time_days: float = 7.0,
    budget_cap: float | None = None,
    language: str = "en",
    database_path: str = DATABASE_PATH,
) -> dict:
    if not 1 <= horizon_days <= 90:
        raise ValueError("horizon_days must be between 1 and 90.")
    if budget_cap is not None and budget_cap < 0:
        raise ValueError("budget_cap must be non-negative.")
    profile = auth_store.get_profile(business_id, database_path)
    if profile is None:
        raise ValueError("Complete business setup before running a forecast.")

    series, observed_lead_times, as_of = feature_store.load_business_series(
        database_path, business_id, as_of_timestamp
    )
    if requested_skus:
        requested = set(requested_skus)
        series = {
            key: values for key, values in series.items()
            if key[0] in requested
        }
    if not series:
        raise ValueError("No outbound event history is available for this business and SKU selection.")

    stocks = feature_store.load_inventory_as_of(database_path, business_id, as_of)
    segments = feature_store.segment_skus(series)
    delay = delay_model.fit_delay_distribution(
        observed_lead_times,
        default_days=default_lead_time_days,
    )
    lead_samples = delay_model.sample_lead_times(delay, 500)
    costs, prices = _cost_inputs(database_path, business_id, as_of)
    try:
        units = json.loads(profile.get("unit_presets_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        units = {}
    unit = str(units.get("base_unit") or "unit")
    dates = forecasting.target_dates(as_of.date(), horizon_days)
    forecast_rows = []
    policy_rows = []
    backtest_rows = []
    action_cards = []
    model_names = set()
    external_feature_count = 0
    feature_importance = {}

    for (sku_id, location_id), daily in sorted(series.items()):
        demand = feature_store.estimate_censored_demand(daily)
        external_by_day = []
        for target in dates:
            features = feature_store.point_in_time_features(
                database_path, business_id, sku_id, location_id,
                target, as_of,
            )["external_covariates"]
            external_feature_count += len(features)
            external_by_day.append(features)
        multipliers = [
            float(features.get("demand_multiplier", 1.0))
            for features in external_by_day
        ]
        result = forecasting.forecast_series(
            demand, horizon_days, dates, demand_multipliers=multipliers
        )
        model_names.update(result["models_used"])
        if result["feature_importance"]:
            feature_importance[sku_id] = result["feature_importance"]
        quantiles = result["forecasts"]
        for index, row in enumerate(quantiles):
            forecast_rows.append({
                "sku_id": sku_id,
                "location_id": location_id,
                "target_date": dates[index],
                "q10": row["q10"],
                "q50": row["q50"],
                "q90": row["q90"],
                "is_stockout_censored": False,
                "is_festival": bool(external_by_day[index].get("festival_flag", 0)),
                "external_features": external_by_day[index],
            })

        current_stock = float(stocks.get((sku_id, location_id), 0.0))
        unit_cost = costs.get(sku_id, 1.0)
        unit_price = prices.get(sku_id, unit_cost * 1.5)
        cost_source = (
            "business_bill_history"
            if sku_id in costs and sku_id in prices
            else "bill_cost_with_estimated_50pct_markup"
            if sku_id in costs
            else "explicit_estimate_no_bill_cost"
        )
        policy = inventory_opt.optimize_order(
            daily_demand=demand,
            lead_times=lead_samples,
            current_stock=current_stock,
            unit_cost=unit_cost,
            unit_price=unit_price,
            spoilage_cost=unit_cost * 0.1,
            supplier_reliability=0.9,
            budget_cap=None,
        )
        policy["sku_id"] = sku_id
        policy["location_id"] = location_id
        policy["current_stock"] = current_stock
        policy["unit_cost"] = unit_cost
        policy["cost_inputs_source"] = cost_source
        policy["abc_xyz_tier"] = (
            f"{segments.get(sku_id, {}).get('abc', 'C')}-"
            f"{segments.get(sku_id, {}).get('xyz', 'Z')}"
        )
        policy["priority"] = max(
            0.0, policy["reorder_point"] - current_stock
        ) * policy["supplier_reliability"]
        policy_rows.append(policy)
        metrics = forecasting.rolling_origin_metrics(
            [float(day["demand"]) for day in daily],
            censored_days=daily,
        )
        for metric in metrics:
            backtest_rows.append({
                **metric,
                "sku_id": sku_id,
                "location_id": location_id,
                "segment_tier": (
                    f"{segments.get(sku_id, {}).get('abc', 'C')}-"
                    f"{segments.get(sku_id, {}).get('xyz', 'Z')}"
                ),
            })

        total_q10 = sum(row["q10"] for row in quantiles)
        total_q50 = sum(row["q50"] for row in quantiles)
        total_q90 = sum(row["q90"] for row in quantiles)
        action_cards.append(_worker_card(
            sku_id=sku_id,
            horizon=horizon_days,
            q10=round(total_q10, 2),
            q50=round(total_q50, 2),
            q90=round(total_q90, 2),
            stock=round(current_stock, 2),
            unit=unit,
            language=language,
        ))

    allocated = inventory_opt.allocate_purchase_orders(policy_rows, budget_cap)
    policy_by_key = {
        (row["sku_id"], row["location_id"]): row for row in allocated
    }
    for row in policy_rows:
        assigned = policy_by_key[(row["sku_id"], row["location_id"])]
        row["unconstrained_order_quantity"] = row["order_quantity"]
        row["order_quantity"] = assigned["allocated_quantity"]
        row["allocated_quantity"] = assigned["allocated_quantity"]

    for sku_id, location_id in sorted(series):
        history = feature_store.estimate_censored_demand(series[(sku_id, location_id)])
        demand_samples = inventory_opt.lead_time_demand_samples(history, lead_samples)
        current_stock = float(stocks.get((sku_id, location_id), 0.0))
        unit_cost = costs.get(sku_id, 1.0)
        unit_price = prices.get(sku_id, unit_cost * 1.5)
        optimized_order = policy_by_key[(sku_id, location_id)]["allocated_quantity"]
        naive_order = max(
            0.0,
            (sum(history) / len(history)) * delay["lead_time_mean"] - current_stock,
        )
        optimized_cost = inventory_opt.replay_cost(
            demand_samples, stock=current_stock, order_quantity=optimized_order,
            unit_cost=unit_cost, unit_price=unit_price, spoilage_cost=unit_cost * 0.1,
        )
        naive_cost = inventory_opt.replay_cost(
            demand_samples, stock=current_stock, order_quantity=naive_order,
            unit_cost=unit_cost, unit_price=unit_price, spoilage_cost=unit_cost * 0.1,
        )
        for model_name, costs_result in (
            ("naive_avg_demand_avg_lead", naive_cost),
            ("newsvendor_lead_convolution", optimized_cost),
        ):
            backtest_rows.append({
                "sku_id": sku_id,
                "location_id": location_id,
                "model_name": model_name,
                "stockout_cost": costs_result["stockout_cost"],
                "holding_cost": costs_result["holding_cost"],
                "po_spend": costs_result["po_spend"],
            })

    provenance = {
        "observed_as_of": as_of.isoformat(),
        "model_version": forecast_store.MODEL_VERSION,
        "models_used": sorted(model_names),
        "covariates_used": external_feature_count,
        "external_sources": [
            "forecast_covariate_vintages",
        ],
        "missing_external_feeds": [
            "weather", "festival_calendar", "diesel_freight", "mandi_prices",
            "peer_velocity",
        ],
        "lead_time_model": delay,
        "cost_inputs": "supplier bill unit costs when available; otherwise explicit estimate",
        "sku_segments": segments,
        "feature_importance": feature_importance,
    }
    run_id = forecast_store.save_run(
        database_path=database_path,
        business_id=business_id,
        observed_as_of=as_of.isoformat(),
        horizon_days=horizon_days,
        forecasts=forecast_rows,
        policies=policy_rows,
        metrics=backtest_rows,
        provenance=provenance,
    )

    by_location = {}
    for row in forecast_rows:
        key = (row["location_id"], row["target_date"])
        totals = by_location.setdefault(key, {"q10": 0.0, "q50": 0.0, "q90": 0.0})
        for field in ("q10", "q50", "q90"):
            totals[field] += row[field]
    warehouse_rollup = [
        {"location_id": location, "target_date": target, **values}
        for (location, target), values in sorted(by_location.items())
    ]
    category_rollup = []
    for target in dates:
        matching = [row for row in forecast_rows if row["target_date"] == target]
        category_rollup.append({
            "category_id": profile["business_category"],
            "target_date": target,
            "q10": sum(row["q10"] for row in matching),
            "q50": sum(row["q50"] for row in matching),
            "q90": sum(row["q90"] for row in matching),
        })
    return {
        "run_id": run_id,
        "observed_as_of": as_of.isoformat(),
        "model_version": forecast_store.MODEL_VERSION,
        "horizon_days": horizon_days,
        "worker_action_cards": action_cards,
        "policy_recommendations": policy_rows,
        "warehouse_rollup": warehouse_rollup,
        "category_rollup": category_rollup,
        "models_used": sorted(model_names),
        "diagnostics_available": bool(backtest_rows),
        "provenance": provenance,
    }


def get_forecast(
    business_id: str,
    sku_id: str,
    *,
    include_diagnostics: bool = False,
    unit: str = "units",
    language: str = "en",
    database_path: str = DATABASE_PATH,
) -> dict | None:
    record = forecast_store.latest_forecast(database_path, business_id, sku_id)
    if record is None:
        return None
    rows = record["forecasts"]
    q10 = sum(float(row["q10"]) for row in rows)
    q50 = sum(float(row["q50"]) for row in rows)
    q90 = sum(float(row["q90"]) for row in rows)
    policy = record["policies"][0] if record["policies"] else {}
    card = _worker_card(
        sku_id=sku_id,
        horizon=int(record["horizon_days"]),
        q10=round(q10, 2),
        q50=round(q50, 2),
        q90=round(q90, 2),
        stock=float(policy.get("current_stock", 0.0)),
        unit=unit,
        language=language,
    )
    result = {
        "worker_action_card": card,
        "color": card["color"],
        "tts": card["tts"],
        "policy_recommendation": policy,
    }
    if include_diagnostics:
        historical_series, _, _ = feature_store.load_business_series(
            database_path,
            business_id,
            record["observed_as_of"],
        )
        history = [
            item
            for (record_sku, _), days in historical_series.items()
            if record_sku == sku_id
            for item in days[-90:]
        ]
        result["diagnostics"] = {
            "series": rows,
            "historical_actuals": sorted(history, key=lambda item: item["date"]),
            "metrics": json.loads(record["metrics_json"]),
            "provenance": json.loads(record["provenance_json"]),
        }
        result["provenance_badge"] = {
            "observed_as_of": record["observed_as_of"],
            "model_version": record["model_version"],
        }
    return result


def latest_worker_cards(
    business_id: str,
    *,
    language: str = "en",
    database_path: str = DATABASE_PATH,
) -> dict:
    forecast_store.initialize(database_path)
    with closing(sqlite3.connect(database_path, timeout=20)) as connection:
        connection.row_factory = sqlite3.Row
        run = connection.execute(
            """
            SELECT run_id, horizon_days, observed_as_of, model_version, provenance_json
            FROM forecast_runs
            WHERE business_id = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (business_id,),
        ).fetchone()
        if run is None:
            return {
                "cards": [],
                "models_used": [],
                "message": "No forecast has been run yet.",
            }
        sku_rows = connection.execute(
            """
            SELECT DISTINCT sku_id FROM forecast_quantiles
            WHERE run_id = ? ORDER BY sku_id
            """,
            (run["run_id"],),
        ).fetchall()
    profile = auth_store.get_profile(business_id, database_path) or {}
    try:
        units = json.loads(profile.get("unit_presets_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        units = {}
    unit = str(units.get("base_unit") or "unit")
    cards = []
    for row in sku_rows:
        record = forecast_store.latest_forecast(
            database_path, business_id, row["sku_id"]
        )
        if record is None or record["run_id"] != run["run_id"]:
            continue
        policies = record["policies"]
        cards.append(_worker_card(
            sku_id=row["sku_id"],
            horizon=int(run["horizon_days"]),
            q10=round(sum(float(item["q10"]) for item in record["forecasts"]), 2),
            q50=round(sum(float(item["q50"]) for item in record["forecasts"]), 2),
            q90=round(sum(float(item["q90"]) for item in record["forecasts"]), 2),
            stock=round(sum(float(item.get("current_stock", 0)) for item in policies), 2),
            unit=unit,
            language=language,
        ))
    priority = {"RED": 0, "YELLOW": 1, "GREEN": 2}
    cards.sort(key=lambda card: (
        priority.get(card["color"], 3),
        -max(0.0, card["forecast_units"]["q50"] - card["current_stock"]),
        card["sku_id"],
    ))
    try:
        provenance = json.loads(run["provenance_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        provenance = {}
    return {
        "cards": cards,
        "horizon_days": int(run["horizon_days"]),
        "observed_as_of": run["observed_as_of"],
        "model_version": run["model_version"],
        "models_used": provenance.get("models_used", []),
    }
