"""Multi-algorithm product growth & seasonal forecasting engine for actual business inventory.

Combines:
- Baseline time-series smoothing (Holt-Winters trend + Croston's method for intermittent/slow movers)
- Inventory math (Safety Stock, Reorder Point, ABC/XYZ classification)
- Calendar / Indian seasonal demand multipliers (festivals, weather, active promos)
- ML signal blend (GradientBoostingRegressor when >= 14 daily observations exist, else transparent weighted heuristic)
- Final ranking score: Expected Profit - Stockout Risk
- Monthly forecast vs actual tracking table (forecast_accuracy_log)
"""

from __future__ import annotations

import math
import sqlite3
import statistics
import uuid
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

import event_ledger

try:
    import numpy as np
    from sklearn.ensemble import GradientBoostingRegressor
    _HAS_SKLEARN = True
except Exception:
    _HAS_SKLEARN = False


# Indian seasonal / festival demand multipliers by month & product keyword group
_MONTH_EVENTS = {
    1: ("Makar Sankranti & Winter Peak", 1.15, {"snacks", "grain", "dairy", "clothing", "default"}),
    2: ("Wedding Season", 1.12, {"snacks", "grain", "dairy", "clothing", "default"}),
    3: ("Holi Festive Surge", 1.28, {"snacks", "dairy", "produce", "grain", "default"}),
    4: ("Summer Start", 1.10, {"dairy", "produce", "drinks", "default"}),
    5: ("Peak Summer", 1.18, {"dairy", "drinks", "produce", "default"}),
    6: ("Monsoon Prep", 1.08, {"grain", "snacks", "default"}),
    7: ("Monsoon Tea-Time Snacks", 1.20, {"snacks", "grain", "default"}),
    8: ("Raksha Bandhan & Independence Day", 1.24, {"snacks", "dairy", "clothing", "default"}),
    9: ("Ganesh Chaturthi / Navratri Prep", 1.22, {"snacks", "dairy", "grain", "produce", "default"}),
    10: ("Diwali / Dussehra Mega Season", 1.42, {"snacks", "dairy", "clothing", "electronics", "grain", "default"}),
    11: ("Diwali Post-Wave & Weddings", 1.30, {"snacks", "clothing", "grain", "dairy", "default"}),
    12: ("Winter, Christmas & New Year", 1.26, {"snacks", "dairy", "clothing", "drinks", "default"}),
}

_CATEGORY_KEYWORDS = {
    "snacks": ("namkeen", "gopal", "chips", "biscuit", "bhujia", "sev", "snack", "kurkure", "mixture", "wafer", "bread", "rusk", "cake", "sweet", "mithai"),
    "dairy": ("milk", "paneer", "curd", "yogurt", "butter", "ghee", "cheese", "dairy", "cream", "chaap"),
    "grain": ("wheat", "atta", "rice", "chawal", "daal", "dal", "pulse", "flour", "sugar", "salt", "oil", "mustard", "sarso"),
    "produce": ("onion", "pyaz", "tomato", "tamatar", "potato", "aalu", "fruit", "veg"),
    "drinks": ("juice", "cola", "soda", "water", "tea", "coffee", "drink"),
    "clothing": ("shirt", "kurta", "saree", "jeans", "cloth", "textile", "garment"),
    "electronics": ("cable", "charger", "led", "battery", "phone", "motor", "switch"),
}


def _detect_group(sku_name: str, business_category: str = "") -> str:
    low = f"{sku_name} {business_category}".casefold()
    for group, keywords in _CATEGORY_KEYWORDS.items():
        if any(k in low for k in keywords):
            return group
    if "CLOTHING" in business_category:
        return "clothing"
    if "ELECTRONICS" in business_category:
        return "electronics"
    if "MANDI" in business_category or "GRAIN" in business_category:
        return "grain"
    return "default"


def _holt_forecast(series: list[float], horizon: int = 30) -> float:
    """Double exponential smoothing (Holt's linear trend) returning projected daily mean."""
    if not series:
        return 0.0
    if len(series) == 1:
        return max(0.0, float(series[0]))
    alpha, beta = 0.35, 0.15
    level = float(series[0])
    trend = float(series[1] - series[0])
    for val in series[1:]:
        prev_level = level
        level = alpha * float(val) + (1.0 - alpha) * (level + trend)
        trend = beta * (level - prev_level) + (1.0 - beta) * trend
    preds = [max(0.0, level + step * 0.25 * trend) for step in range(1, horizon + 1)]
    return round(sum(preds) / len(preds), 3)


def _croston_forecast(series: list[float]) -> float:
    """Croston's method for slow/intermittent demand series."""
    non_zero = [(i, v) for i, v in enumerate(series) if v > 0]
    if not non_zero:
        return 0.0
    alpha = 0.25
    demand_est = non_zero[0][1]
    interval_est = max(1.0, float(non_zero[0][0] + 1))
    last_idx = non_zero[0][0]
    for idx, val in non_zero[1:]:
        interval = max(1.0, float(idx - last_idx))
        demand_est = alpha * val + (1.0 - alpha) * demand_est
        interval_est = alpha * interval + (1.0 - alpha) * interval_est
        last_idx = idx
    return round(demand_est / max(interval_est, 1.0), 3)


def _ml_blend_forecast(series: list[float], seasonal_mult: float) -> tuple[float | None, str]:
    """Optional tree-based ML forecast when sufficient daily history exists."""
    if not _HAS_SKLEARN or len(series) < 14:
        return None, "baseline_math"
    try:
        x_rows = []
        y_vals = []
        for idx in range(7, len(series)):
            window = series[idx - 7 : idx]
            x_rows.append([
                float(window[-1]),
                float(sum(window) / 7.0),
                float(max(window)),
                float(idx % 7),
                float(seasonal_mult),
            ])
            y_vals.append(float(series[idx]))
        model = GradientBoostingRegressor(n_estimators=24, max_depth=2, random_state=42)
        model.fit(np.array(x_rows), np.array(y_vals))
        last_window = series[-7:]
        feat = np.array([[
            float(last_window[-1]),
            float(sum(last_window) / 7.0),
            float(max(last_window)),
            float(len(series) % 7),
            float(seasonal_mult),
        ]])
        pred = max(0.0, float(model.predict(feat)[0]))
        return round(pred, 3), "holt_croston_gb_ml"
    except Exception:
        return None, "baseline_math"


def _initialize_accuracy_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS forecast_accuracy_log (
            log_id TEXT PRIMARY KEY,
            business_id TEXT NOT NULL,
            sku_id TEXT NOT NULL,
            month_key TEXT NOT NULL,
            predicted_monthly_units REAL NOT NULL,
            actual_monthly_units REAL,
            error_pct REAL,
            computed_at TEXT NOT NULL,
            UNIQUE(business_id, sku_id, month_key)
        )
        """
    )


def _load_daily_sales(conn: sqlite3.Connection, business_id: str, days: int = 60) -> dict[str, list[float]]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """
        SELECT timestamp, payload_json FROM events
        WHERE business_id = ? AND status = 'APPLIED'
          AND event_type IN ('SCAN_OUT', 'VOICE_SALE', 'DISPATCH', 'LOT_PICK_ALLOCATED', 'TRUCK_DISPATCHED')
          AND timestamp >= ?
        """,
        (business_id, cutoff),
    ).fetchall()
    import json
    today = date.today()
    sku_dates: dict[str, dict[date, float]] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
            dt = date.fromisoformat(str(row["timestamp"])[:10])
        except Exception:
            continue
        for item in payload.get("normalized_items") or payload.get("items") or []:
            sku = str(item.get("sku_id") or item.get("sku_code") or "").strip().upper()
            qty = float(item.get("applied_quantity") or item.get("quantity") or 0)
            if not sku or qty <= 0:
                continue
            sku_dates.setdefault(sku, {})
            sku_dates[sku][dt] = sku_dates[sku].get(dt, 0.0) + qty

    result: dict[str, list[float]] = {}
    for sku, dmap in sku_dates.items():
        first_dt = min(dmap.keys())
        span = max(1, min(days, (today - first_dt).days + 1))
        start = today - timedelta(days=span - 1)
        result[sku] = [float(dmap.get(start + timedelta(days=i), 0.0)) for i in range(span)]
    return result


def compute_business_growth_forecast(
    business_id: str,
    *,
    database_path: str = event_ledger.DATABASE_PATH,
    horizon_days: int = 30,
    language: str = "en",
) -> dict:
    today = date.today()
    month_key = today.strftime("%Y-%m")
    event_name, base_month_mult, boosted_groups = _MONTH_EVENTS.get(
        today.month, ("Normal Season", 1.0, {"default"})
    )

    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        _initialize_accuracy_table(conn)

        prof = conn.execute(
            "SELECT business_category FROM business_profiles WHERE business_id = ?",
            (business_id,),
        ).fetchone()
        business_category = str(prof["business_category"] if prof else "")

        balances = conn.execute(
            """
            SELECT sku_id, SUM(available_qty) as stock, SUM(quarantined_qty) as quar
            FROM inventory_balances
            WHERE business_id = ? AND (available_qty > 0 OR quarantined_qty > 0)
            GROUP BY sku_id
            """,
            (business_id,),
        ).fetchall()

        rates = {
            str(r["sku_id"]).upper(): float(r["unit_cost"])
            for r in conn.execute(
                """
                SELECT r.sku_id, r.unit_cost
                FROM supplier_rate_history r
                JOIN suppliers s ON s.supplier_id = r.supplier_id
                WHERE s.business_id = ? AND r.unit_cost > 0
                ORDER BY r.created_at DESC
                """,
                (business_id,),
            ).fetchall()
        }

        sales_by_sku = _load_daily_sales(conn, business_id, days=60)
        lead_time_days = 4  # default supplier lead time

        items = []
        total_inv_value = 0.0
        for row in balances:
            sku_id = str(row["sku_id"])
            sku_key = sku_id.upper()
            stock = float(row["stock"] or 0)
            unit_cost = rates.get(sku_key, 100.0)
            margin_pct = 0.22  # assumed wholesale/retail gross margin if sell price absent
            est_unit_profit = round(unit_cost * margin_pct, 2)
            inv_value = stock * unit_cost
            total_inv_value += inv_value

            series = sales_by_sku.get(sku_key, [])
            group = _detect_group(sku_id, business_category)
            seasonal_mult = base_month_mult if (group in boosted_groups or "default" in boosted_groups) else 1.04

            # Baseline math: Holt-Winters vs Croston depending on intermittency
            non_zero_days = sum(1 for v in series if v > 0)
            is_slow = len(series) >= 5 and (non_zero_days / max(1, len(series))) < 0.35
            if series:
                holt_daily = _holt_forecast(series, horizon_days)
                croston_daily = _croston_forecast(series)
                baseline_daily = croston_daily if is_slow else holt_daily
                algo_used = "Croston" if is_slow else "Holt-Winters"
                mean_d = statistics.mean(series)
                std_d = statistics.pstdev(series) if len(series) > 1 else mean_d * 0.25
                cv = std_d / max(mean_d, 0.01)
            else:
                # Sparse cold-start estimate derived from current stock velocity & seasonal factor
                baseline_daily = round(max(0.5, stock / 30.0), 2)
                std_d = baseline_daily * 0.3
                cv = 0.30
                algo_used = "Seasonal Heuristic (Cold-Start)"

            ml_daily, model_mode = _ml_blend_forecast(series, seasonal_mult)
            blended_daily = (
                (0.55 * baseline_daily + 0.45 * ml_daily)
                if ml_daily is not None
                else baseline_daily
            )
            forecast_daily = round(blended_daily * seasonal_mult, 2)
            forecast_monthly_units = round(forecast_daily * horizon_days, 1)
            growth_pct = round((seasonal_mult - 1.0) * 100.0, 1)

            # Safety Stock & Reorder Point (z = 1.65 for 95% service level)
            safety_stock = round(1.65 * std_d * math.sqrt(lead_time_days), 1)
            rop = round(forecast_daily * lead_time_days + safety_stock, 1)
            days_of_cover = round(stock / max(forecast_daily, 0.01), 1)

            # XYZ volatility class
            xyz = "X" if cv < 0.25 else "Y" if cv < 0.5 else "Z"

            # Expected profit - stockout risk
            expected_profit = round(forecast_monthly_units * est_unit_profit, 2)
            stockout_units = max(0.0, forecast_daily * lead_time_days - stock)
            stockout_risk_inr = round(stockout_units * est_unit_profit * 1.5, 2)
            final_score = round(expected_profit - stockout_risk_inr, 2)

            if stock <= 0:
                status_color = "RED"
                tip = f"Out of stock! Order {max(10, round(rop))} units now."
            elif days_of_cover <= lead_time_days:
                status_color = "RED"
                tip = f"Only {days_of_cover}d cover left during {event_name}. Restock soon."
            elif growth_pct >= 18:
                status_color = "GREEN"
                tip = f"+{growth_pct:.0f}% seasonal demand likely ({event_name})."
            else:
                status_color = "YELLOW"
                tip = f"Steady demand ({forecast_monthly_units:.0f} units / 30d est.)."

            # Record monthly forecast snapshot for accuracy tracking
            conn.execute(
                """
                INSERT INTO forecast_accuracy_log
                    (log_id, business_id, sku_id, month_key, predicted_monthly_units, computed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(business_id, sku_id, month_key) DO UPDATE SET
                    predicted_monthly_units = excluded.predicted_monthly_units,
                    computed_at = excluded.computed_at
                """,
                (str(uuid.uuid4()), business_id, sku_id, month_key, forecast_monthly_units, datetime.now(timezone.utc).isoformat()),
            )

            items.append({
                "sku_id": sku_id,
                "group": group,
                "current_stock": round(stock, 1),
                "unit_cost_inr": unit_cost,
                "inv_value_inr": round(inv_value, 2),
                "algorithm": algo_used + (" + GB-ML" if ml_daily is not None else ""),
                "model_mode": model_mode,
                "seasonal_event": event_name,
                "growth_chance_pct": growth_pct,
                "forecast_daily_units": forecast_daily,
                "forecast_monthly_units": forecast_monthly_units,
                "safety_stock": safety_stock,
                "reorder_point": rop,
                "days_of_cover": days_of_cover,
                "xyz": xyz,
                "expected_profit_inr": expected_profit,
                "stockout_risk_inr": stockout_risk_inr,
                "score": final_score,
                "status_color": status_color,
                "sentence": tip,
                "history_days": len(series),
                "tts": (
                    f"{sku_id}: {event_name} ke kaaran {growth_pct:.0f}% demand badhne ka chance hai. "
                    f"Stock {stock:.0f} units hai."
                    if language in {"hi", "hinglish"}
                    else f"{sku_id}: {growth_pct:.0f}% seasonal growth chance for {event_name}. {stock:.0f} units in stock."
                ),
            })

        # Assign ABC value class based on share of inventory value
        items.sort(key=lambda x: x["inv_value_inr"], reverse=True)
        running = 0.0
        for item in items:
            share = (item["inv_value_inr"] / total_inv_value) if total_inv_value > 0 else 1.0
            running += share
            item["abc"] = "A" if running <= 0.75 or item is items[0] else "B" if running <= 0.92 else "C"
            item["abc_xyz"] = f"{item['abc']}{item['xyz']}"

        # Rank by Final Score (Expected Profit - Stockout Risk)
        items.sort(key=lambda x: (x["growth_chance_pct"], x["score"]), reverse=True)

        accuracy_rows = conn.execute(
            """
            SELECT month_key, sku_id, predicted_monthly_units, actual_monthly_units, error_pct
            FROM forecast_accuracy_log
            WHERE business_id = ?
            ORDER BY month_key DESC LIMIT 12
            """,
            (business_id,),
        ).fetchall()

    top_summary = (
        f"This month ({event_name}), {items[0]['sku_id']} has a +{items[0]['growth_chance_pct']:.0f}% demand growth chance "
        f"with estimated 30-day demand of {items[0]['forecast_monthly_units']:.0f} units."
        if items
        else "Add inventory items to see seasonal growth forecasts."
    )
    return {
        "month": month_key,
        "seasonal_event": event_name,
        "horizon_days": horizon_days,
        "models_used": ["Holt-Winters", "Croston", "ABC/XYZ", "Safety Stock & ROP", "GradientBoosting ML (when >=14d history)"],
        "items": items,
        "top_summary": top_summary,
        "accuracy_log": [dict(r) for r in accuracy_rows],
    }
