"""Point-in-time feature extraction from the immutable business event stream."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from contextlib import closing
import json
import sqlite3


OUTBOUND_EVENT_TYPES = {
    "SCAN_OUT", "VOICE_SALE", "TRUCK_DISPATCHED", "INVENTORY_DAMAGED",
}
ALLOWED_EXTERNAL_COVARIATES = {
    "temperature_c", "precipitation_mm", "heatwave_alert", "rain_alert",
    "festival_flag", "harvest_flag", "wedding_window", "salary_cycle",
    "diesel_index", "freight_index", "mandi_price_delta",
    "search_trend_index", "peer_velocity", "demand_multiplier",
}


def normalize_as_of(value: str | datetime | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _event_date(timestamp: str) -> date:
    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).date()


def _outbound_items(event_type: str, payload: dict) -> list[dict]:
    items = payload.get("normalized_items")
    if not isinstance(items, list):
        items = [payload]
    if event_type == "DATA_IMPORT":
        return [
            {**item, "applied_quantity": item.get("quantity", item.get("qty", 0))}
            for item in items
            if str(item.get("direction", "")).lower() == "out"
        ]
    if event_type == "BILL_CAPTURED":
        return [item for item in items if str(item.get("direction", "")).lower() == "out"]
    if event_type in OUTBOUND_EVENT_TYPES:
        return items
    if event_type == "VOICE_ADJUSTMENT":
        return [
            item for item in items
            if str(item.get("direction", payload.get("direction", ""))).lower() == "out"
        ]
    return []


def load_business_series(
    database_path: str,
    business_id: str,
    as_of_timestamp: str | datetime | None = None,
) -> tuple[dict[tuple[str, str], list[dict]], list[float], datetime]:
    as_of = normalize_as_of(as_of_timestamp)
    demand = defaultdict(lambda: defaultdict(float))
    revenue = defaultdict(lambda: defaultdict(float))
    censored = defaultdict(bool)
    lead_times = []
    with closing(sqlite3.connect(database_path, timeout=20)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT event_id, business_id, event_type, payload_json, created_at, status
            FROM events
            WHERE business_id = ?
            ORDER BY created_at, event_id
            """,
            (business_id,),
        ).fetchall()
        snapshots = {
            row["event_id"]: json.loads(row["snapshot_json"])
            for row in connection.execute(
                """
                SELECT e.event_id, s.snapshot_json
                FROM events e JOIN event_projection_snapshots s
                  ON s.event_id = e.event_id
                WHERE e.business_id = ?
                """,
                (business_id,),
            ).fetchall()
        }
        reversal_times = {}
        for row in rows:
            if row["event_type"] != "COMPENSATING_REVERSAL":
                continue
            try:
                reversed_payload = json.loads(row["payload_json"])
                original_id = reversed_payload.get("original_event_id")
                if original_id:
                    reversal_times[original_id] = normalize_as_of(row["created_at"])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        for row in rows:
            event_timestamp = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
            if event_timestamp.tzinfo is None:
                event_timestamp = event_timestamp.replace(tzinfo=timezone.utc)
            if event_timestamp.astimezone(timezone.utc) > as_of:
                continue
            if row["event_type"] == "COMPENSATING_REVERSAL":
                continue
            if row["status"] == "UNDONE" and reversal_times.get(
                row["event_id"], datetime.max.replace(tzinfo=timezone.utc)
            ) <= as_of:
                continue
            if row["status"] in {"REJECTED"}:
                continue
            if row["status"] == "PENDING_CONFIRMATION":
                snapshot = snapshots.get(row["event_id"], {})
                if not snapshot.get("applied", False):
                    continue
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            for item in _outbound_items(row["event_type"], payload):
                event_date = _event_date(row["created_at"])
                if row["event_type"] == "DATA_IMPORT" and item.get("business_date"):
                    try:
                        event_date = date.fromisoformat(str(item["business_date"])[:10])
                    except ValueError:
                        pass
                sku_id = str(item.get("sku_id") or item.get("sku_code") or item.get("product_id") or "")
                location_id = str(item.get("zone_id") or payload.get("zone_id") or "MAIN")
                if not sku_id:
                    continue
                requested = float(item.get("quantity") or item.get("qty") or 0)
                applied = float(item.get("applied_quantity", requested) or 0)
                key = (sku_id, location_id)
                demand[key][event_date] += max(0.0, applied)
                try:
                    unit_price = float(item.get("unit_price") or 0)
                except (TypeError, ValueError):
                    unit_price = 0.0
                revenue[key][event_date] += max(0.0, applied) * max(0.0, unit_price)
                censored[key, event_date] = censored[key, event_date] or bool(
                    item.get("is_stockout_censored")
                    or payload.get("is_stockout_censored")
                    or applied < requested
                )
            if row["event_type"] in {"BILL_CAPTURED", "TRUCK_DISPATCHED"}:
                value = payload.get("observed_lead_time_days")
                if value is None:
                    value = payload.get("lead_time_days")
                try:
                    delay = float(value)
                except (TypeError, ValueError):
                    delay = 0.0
                if delay > 0:
                    lead_times.append(delay)

    series = {}
    for key, observations in demand.items():
        days = []
        current = min(observations)
        while current <= as_of.date():
            days.append({
                "date": current.isoformat(),
                "demand": observations.get(current, 0.0),
                "revenue": revenue[key].get(current, 0.0),
                "is_stockout_censored": censored[key, current],
            })
            current += timedelta(days=1)
        series[key] = days
    return series, lead_times, as_of


def load_inventory_as_of(
    database_path: str,
    business_id: str,
    as_of_timestamp: str | datetime,
) -> dict[tuple[str, str], float]:
    as_of = normalize_as_of(as_of_timestamp)
    with closing(sqlite3.connect(database_path, timeout=20)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT event_id, event_type, payload_json, created_at, status
            FROM events
            WHERE business_id = ?
            ORDER BY created_at, event_id
            """,
            (business_id,),
        ).fetchall()
        snapshots = {
            row["event_id"]: json.loads(row["snapshot_json"])
            for row in connection.execute(
                """
                SELECT e.event_id, s.snapshot_json
                FROM events e JOIN event_projection_snapshots s
                  ON s.event_id = e.event_id
                WHERE e.business_id = ?
                """,
                (business_id,),
            ).fetchall()
        }

    reversal_times = {}
    for row in rows:
        if row["event_type"] != "COMPENSATING_REVERSAL":
            continue
        try:
            payload = json.loads(row["payload_json"])
            original_id = payload.get("original_event_id")
            if original_id:
                reversal_times[original_id] = normalize_as_of(row["created_at"])
        except (TypeError, ValueError, json.JSONDecodeError):
            continue

    balances: dict[tuple[str, str], float] = defaultdict(float)
    for row in rows:
        created_at = normalize_as_of(row["created_at"])
        if created_at > as_of or row["event_type"] == "COMPENSATING_REVERSAL":
            continue
        if row["status"] == "UNDONE" and reversal_times.get(
            row["event_id"], datetime.max.replace(tzinfo=timezone.utc)
        ) <= as_of:
            continue
        if row["status"] == "REJECTED":
            continue
        if row["status"] == "PENDING_CONFIRMATION" and not snapshots.get(
            row["event_id"], {}
        ).get("applied", False):
            continue
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        if row["event_type"] == "OPENING_BALANCE":
            key = (
                str(payload.get("sku_id") or ""),
                str(payload.get("zone_id") or "MAIN"),
            )
            if key[0]:
                balances[key] += max(0.0, float(payload.get("quantity") or 0))
            continue
        items = payload.get("normalized_items")
        if not isinstance(items, list):
            continue
        for item in items:
            sku_id = str(item.get("sku_id") or "")
            if not sku_id:
                continue
            key = (sku_id, str(item.get("zone_id") or "MAIN"))
            quantity = max(
                0.0,
                float(item.get("applied_quantity", item.get("quantity", 0)) or 0),
            )
            if row["event_type"] == "COUNTERFEIT_FLAG" or item.get("direction") == "out":
                balances[key] = max(0.0, balances[key] - quantity)
            else:
                balances[key] += quantity
    return dict(balances)


def point_in_time_features(
    database_path: str,
    business_id: str,
    sku_id: str,
    location_id: str,
    target_date: str,
    as_of_timestamp: str | datetime,
) -> dict:
    as_of = normalize_as_of(as_of_timestamp)
    with closing(sqlite3.connect(database_path, timeout=20)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT sku_id, location_id, feature_name, feature_value, published_at
            FROM forecast_covariate_vintages
            WHERE business_id = ?
              AND target_date = ?
              AND sku_id IN (?, '*')
              AND location_id IN (?, '*')
            ORDER BY published_at DESC
            """,
            (business_id, target_date, sku_id, location_id),
        ).fetchall()
    selected = {}
    selected_vintages = {}
    for row in rows:
        published_at = normalize_as_of(row["published_at"])
        if published_at > as_of:
            continue
        specificity = int(row["sku_id"] == sku_id) + int(row["location_id"] == location_id)
        candidate = (published_at, specificity)
        if row["feature_name"] not in selected_vintages or candidate > selected_vintages[row["feature_name"]]:
            selected[row["feature_name"]] = float(row["feature_value"])
            selected_vintages[row["feature_name"]] = candidate
    return {
        "business_id": business_id,
        "sku_id": sku_id,
        "location_id": location_id,
        "target_date": target_date,
        "as_of_timestamp": as_of.isoformat(),
        "external_covariates": selected,
    }


def segment_skus(series: dict[tuple[str, str], list[dict]]) -> dict[str, dict]:
    by_sku: dict[str, list[float]] = defaultdict(list)
    revenue_by_sku: dict[str, float] = defaultdict(float)
    for (sku_id, _), days in series.items():
        by_sku[sku_id].extend(float(day["demand"]) for day in days)
        revenue_by_sku[sku_id] += sum(float(day.get("revenue", 0)) for day in days)
    totals = {
        sku_id: revenue_by_sku[sku_id] if revenue_by_sku[sku_id] > 0 else sum(values)
        for sku_id, values in by_sku.items()
    }
    ranked = sorted(totals.items(), key=lambda row: (-row[1], row[0]))
    total_demand = sum(totals.values())
    segments = {}
    cumulative = 0.0
    for sku_id, amount in ranked:
        share_before = cumulative / total_demand if total_demand else 0.0
        abc = "A" if share_before < 0.8 else "B" if share_before < 0.95 else "C"
        values = by_sku[sku_id]
        mean = sum(values) / len(values) if values else 0.0
        variance = sum((value - mean) ** 2 for value in values) / len(values) if values else 0.0
        cv = variance ** 0.5 / mean if mean > 0 else 0.0
        xyz = "X" if cv <= 0.5 else "Y" if cv <= 1.0 else "Z"
        segments[sku_id] = {"abc": abc, "xyz": xyz, "cv": cv, "demand_share": amount / total_demand if total_demand else 0.0}
        cumulative += amount
    return segments


def estimate_censored_demand(days: list[dict]) -> list[float]:
    """Impute right-censored sales with the median uncensored same-weekday demand."""
    uncensored_by_weekday: dict[int, list[float]] = defaultdict(list)
    for row in days:
        if not row.get("is_stockout_censored"):
            weekday = date.fromisoformat(row["date"]).weekday()
            uncensored_by_weekday[weekday].append(float(row.get("demand", 0)))
    output = []
    for row in days:
        observed = float(row.get("demand", 0))
        if not row.get("is_stockout_censored"):
            output.append(observed)
            continue
        weekday = date.fromisoformat(row["date"]).weekday()
        peers = uncensored_by_weekday.get(weekday, [])
        output.append(max(observed, sorted(peers)[len(peers) // 2]) if peers else observed)
    return output
