"""Transactional event reducers and business-scoped projections."""

from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
import difflib
import json
import math
import os
import re
import sqlite3
import uuid

import event_ledger
import expiry_engine


DATABASE_PATH = event_ledger.DATABASE_PATH
UNDO_WINDOW_SECONDS = int(os.environ.get("SANCHAY_EVENT_UNDO_SECONDS", "5"))
EVENT_TYPES = {
    "SCAN_IN",
    "SCAN_OUT",
    "BILL_CAPTURED",
    "TRUCK_DISPATCHED",
    "VOICE_SALE",
    "VOICE_ADJUSTMENT",
    "INVENTORY_DAMAGED",
    "COUNTERFEIT_FLAG",
    "LOT_PICK_ALLOCATED",
    "DISPATCH",
    "EXPIRY_QUARANTINED",
    "DATA_IMPORT",
}
EVENT_SOURCES = {
    "CAMERA_SCAN", "BILL_OCR", "GATE_QR", "VOICE_STT", "API",
    "CSV_IMPORT", "TALLY_XML",
}
_subscribers: dict[str, set[asyncio.Queue]] = {}
_event_loop: asyncio.AbstractEventLoop | None = None


class LedgerLockedError(ValueError):
    """Raised when an action would mutate a closed business-day ledger."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


def _connect(database_path: str = DATABASE_PATH) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path, timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("BEGIN IMMEDIATE")
    return connection


def _is_day_closed(
    connection: sqlite3.Connection,
    business_id: str,
    operation_date: str,
) -> bool:
    return connection.execute(
        """
        SELECT 1 FROM daily_ledger_closures
        WHERE business_id = ? AND operation_date = ?
        """,
        (business_id, operation_date),
    ).fetchone() is not None


def initialize_pipeline(database_path: str = DATABASE_PATH) -> None:
    event_ledger.initialize_ledger(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS import_batches (
                import_batch_id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                event_id TEXT NOT NULL UNIQUE REFERENCES events(event_id),
                source TEXT NOT NULL CHECK (source IN ('CSV_IMPORT', 'TALLY_XML')),
                rows_total INTEGER NOT NULL,
                rows_in INTEGER NOT NULL,
                rows_out INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                undo_expires_at TEXT,
                status TEXT NOT NULL DEFAULT 'APPLIED'
            )
            """
        )


def set_event_loop() -> None:
    global _event_loop
    _event_loop = asyncio.get_running_loop()


def _event_from_row(row: sqlite3.Row) -> dict:
    return event_ledger._event_from_row(row)


def _insert_event(
    connection: sqlite3.Connection,
    *,
    event_id: str,
    event_type: str,
    payload: dict,
    source: str,
    business_id: str,
    actor_user_id: str | None,
    idempotency_key: str | None,
    confidence_score: float = 1.0,
    status: str = "APPLIED",
    created_at: str | None = None,
    undo_expires_at: str | None = None,
    projection_before: dict | None = None,
) -> dict:
    timestamp = created_at or _iso()
    connection.execute(
        """
        INSERT INTO events (
            event_id, event_type, payload_json, source, timestamp,
            idempotency_key, business_id, actor_user_id, confidence_score,
            status, created_at, undo_expires_at, projection_before_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            event_type,
            json.dumps(payload, ensure_ascii=False, allow_nan=False),
            source,
            timestamp,
            idempotency_key,
            business_id,
            actor_user_id,
            confidence_score,
            status,
            timestamp,
            undo_expires_at,
            json.dumps(projection_before or {}, ensure_ascii=False, allow_nan=False),
        ),
    )
    return {
        "event_id": event_id,
        "event_type": event_type,
        "payload": payload,
        "source": source,
        "timestamp": timestamp,
        "idempotency_key": idempotency_key,
        "business_id": business_id,
        "actor_user_id": actor_user_id,
        "confidence_score": confidence_score,
        "status": status,
        "created_at": timestamp,
        "undo_expires_at": undo_expires_at,
    }


def _normalize_alias(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _record_alias(
    connection: sqlite3.Connection,
    business_id: str,
    alias: object,
    sku_id: str,
) -> None:
    normalized = _normalize_alias(alias)
    if normalized:
        connection.execute(
            """
            INSERT OR IGNORE INTO sku_aliases (business_id, alias_norm, sku_id)
            VALUES (?, ?, ?)
            """,
            (business_id, normalized, sku_id),
        )


def _resolve_sku(
    connection: sqlite3.Connection,
    business_id: str,
    item: dict,
) -> str:
    raw = (
        item.get("sku_code")
        or item.get("sku_id")
        or item.get("product_id")
        or item.get("item")
        or item.get("name")
    )
    if not raw:
        raise ValueError("Each inventory item must identify a SKU.")
    normalized = _normalize_alias(raw)
    row = connection.execute(
        """
        SELECT sku_id FROM sku_aliases
        WHERE business_id = ? AND alias_norm = ?
        """,
        (business_id, normalized),
    ).fetchone()
    return str(row["sku_id"]) if row else str(raw).strip().upper()


def _profile_units(connection: sqlite3.Connection, business_id: str) -> dict:
    row = connection.execute(
        "SELECT unit_presets_json FROM business_profiles WHERE business_id = ?",
        (business_id,),
    ).fetchone()
    if row is None:
        raise ValueError("Complete business setup before recording events.")
    try:
        return json.loads(row["unit_presets_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}


def _profile_category(connection: sqlite3.Connection, business_id: str) -> str:
    row = connection.execute(
        "SELECT business_category FROM business_profiles WHERE business_id = ?",
        (business_id,),
    ).fetchone()
    return str(row["business_category"]) if row else ""


def _quantity(value: object) -> float:
    try:
        quantity = float(value)
    except (TypeError, ValueError):
        raise ValueError("Each inventory item needs a numeric quantity.")
    if not math.isfinite(quantity) or quantity <= 0 or quantity > 1_000_000_000:
        raise ValueError("Quantity must be greater than zero and at most one billion.")
    return quantity


def _items_for_event(event_type: str, payload: dict) -> list[dict]:
    if event_type in {
        "BILL_CAPTURED", "TRUCK_DISPATCHED", "LOT_PICK_ALLOCATED", "DISPATCH",
        "EXPIRY_QUARANTINED", "DATA_IMPORT",
    }:
        key = (
            "parsed_items" if event_type == "BILL_CAPTURED"
            else "manifest_items" if event_type == "TRUCK_DISPATCHED"
            else "items" if event_type == "DATA_IMPORT"
            else "items"
        )
        items = payload.get(key)
        if not isinstance(items, list) or not items:
            raise ValueError(f"{key} must contain at least one item.")
        if not all(isinstance(item, dict) for item in items):
            raise ValueError(f"Every {key} entry must be an object.")
        return items
    if event_type in {"COUNTERFEIT_FLAG", "EXPIRY_QUARANTINED"}:
        return [payload]
    if event_type in {"VOICE_SALE", "VOICE_ADJUSTMENT", "INVENTORY_DAMAGED"}:
        entities = payload.get("entities") or {}
        if not isinstance(entities, dict):
            raise ValueError("Voice entities must be an object.")
        return [{**entities, **payload}]
    return [payload]


def _zone_occupancy_ratio(
    connection: sqlite3.Connection,
    business_id: str,
    zone_id: str,
    capacity: object = None,
) -> float:
    zone = connection.execute(
        """
        SELECT capacity_qty FROM warehouse_zone_states
        WHERE business_id = ? AND zone_id = ?
        """,
        (business_id, zone_id),
    ).fetchone()
    totals = connection.execute(
        """
        SELECT COALESCE(SUM(available_qty + quarantined_qty), 0) AS occupancy
        FROM inventory_balances WHERE business_id = ? AND zone_id = ?
        """,
        (business_id, zone_id),
    ).fetchone()
    try:
        zone_capacity = float(
            zone["capacity_qty"] if zone else (capacity or 1000.0)
        )
    except (TypeError, ValueError):
        zone_capacity = 1000.0
    if not math.isfinite(zone_capacity) or zone_capacity <= 0:
        zone_capacity = 1000.0
    return float(totals["occupancy"]) / zone_capacity


def _overflow_bay(
    connection: sqlite3.Connection,
    business_id: str,
    zone_id: str,
    capacity: object = None,
) -> str:
    match = re.match(r"^(.*)_BAY_(\d+)$", zone_id)
    root = match.group(1) if match else zone_id
    source_bay = int(match.group(2)) if match else 0
    existing_zones = connection.execute(
        """
        SELECT zone_id FROM warehouse_zone_states WHERE business_id = ?
        UNION
        SELECT zone_id FROM inventory_balances WHERE business_id = ?
        """,
        (business_id, business_id),
    ).fetchall()
    highest_bay = max(
        (
            int(found.group(1))
            for row in existing_zones
            if (found := re.match(rf"^{re.escape(root)}_BAY_(\d+)$", row["zone_id"]))
        ),
        default=0,
    )
    profile = connection.execute(
        "SELECT business_size FROM business_profiles WHERE business_id = ?",
        (business_id,),
    ).fetchone()
    configured_bays = {"SMALL": 0, "MEDIUM": 1, "BIG": 2}.get(
        str(profile["business_size"]).upper() if profile else "SMALL",
        0,
    )
    last_candidate = max(highest_bay, configured_bays) + 1
    for bay_number in range(1, last_candidate + 1):
        candidate = f"{root}_BAY_{bay_number}"
        if candidate == zone_id:
            continue
        if _zone_occupancy_ratio(
            connection, business_id, candidate, capacity
        ) <= 0.9:
            return candidate
    return f"{root}_BAY_{last_candidate + 1}"


def _normalize_payload(
    connection: sqlite3.Connection,
    business_id: str,
    event_type: str,
    payload: dict,
) -> tuple[dict, list[str]]:
    profile_units = _profile_units(connection, business_id)
    business_category = _profile_category(connection, business_id)
    factors = profile_units.get("factors", {})
    if not isinstance(factors, dict):
        factors = {}
    source_items = _items_for_event(event_type, payload)
    normalized_items = []
    warnings = []

    for source_item in source_items:
        item = dict(source_item)
        sku_id = _resolve_sku(connection, business_id, item)
        zone_id = str(item.get("zone_id") or payload.get("zone_id") or "MAIN").strip()
        batch_id = str(item.get("batch_id") or item.get("batch_code") or "").strip() or None
        direction = (
            "in" if event_type in {"SCAN_IN", "BILL_CAPTURED"}
            else "out" if event_type in {
                "SCAN_OUT", "VOICE_SALE", "TRUCK_DISPATCHED", "INVENTORY_DAMAGED",
                "LOT_PICK_ALLOCATED", "DISPATCH",
            }
            else "quarantine" if event_type == "EXPIRY_QUARANTINED"
            else str(item.get("direction") or payload.get("direction") or "").casefold()
            if event_type == "DATA_IMPORT"
            else str(item.get("direction") or payload.get("direction") or "in").casefold()
        )
        if event_type in {"VOICE_ADJUSTMENT", "LOT_PICK_ALLOCATED", "DISPATCH", "DATA_IMPORT"} and direction not in {"in", "out"}:
            raise ValueError("Inventory direction must be 'in' or 'out'.")
        if event_type in {"COUNTERFEIT_FLAG", "EXPIRY_QUARANTINED"}:
            direction = "quarantine"
            quantity = float(item.get("quantity") or item.get("affected_qty") or 0)
        else:
            entered_quantity = _quantity(
                item.get("quantity", item.get("qty", payload.get("quantity", payload.get("qty"))))
            )
            unit = str(item.get("unit") or payload.get("unit") or "").strip().casefold()
            multiplier = factors.get(unit, 1.0) if unit else 1.0
            try:
                multiplier = float(multiplier)
            except (TypeError, ValueError):
                raise ValueError(f"Invalid conversion factor configured for '{unit}'.")
            if not math.isfinite(multiplier) or multiplier <= 0:
                raise ValueError(f"Invalid conversion factor configured for '{unit}'.")
            quantity = entered_quantity * multiplier
            if unit and unit not in factors:
                warnings.append(
                    f"No {unit} conversion is configured; quantity was kept in entered units."
                )

        unit_cost = item.get("unit_cost", item.get("unit_price"))
        if event_type in {"BILL_CAPTURED", "DATA_IMPORT"} and unit_cost is not None:
            try:
                unit_cost = float(unit_cost)
            except (TypeError, ValueError):
                raise ValueError("Bill item unit_cost must be numeric.")
            if not math.isfinite(unit_cost) or unit_cost < 0:
                raise ValueError("Bill item unit_cost must be a non-negative finite number.")

        zone_capacity = item.get("zone_capacity", payload.get("zone_capacity"))
        if direction == "in" and _zone_occupancy_ratio(
            connection, business_id, zone_id, zone_capacity
        ) > 0.9:
            original_zone = zone_id
            zone_id = _overflow_bay(
                connection, business_id, zone_id, zone_capacity
            )
            warnings.append(
                f"{original_zone} is over 90% full; stock was automatically assigned to {zone_id}."
            )

        rack_id = str(item.get("rack_id") or f"{zone_id}-A").strip()
        bin_code = str(item.get("bin_code") or f"{rack_id}-1-1").strip()
        if direction == "in" and not batch_id:
            batch_id = f"LOT-{uuid.uuid4().hex[:12].upper()}"
        lot_id = item.get("lot_id")
        if direction == "in" and not lot_id:
            existing_lot = _lot_row(
                connection,
                business_id,
                sku_id=sku_id,
                batch_code=batch_id,
                zone_id=zone_id,
                rack_id=rack_id,
                bin_code=bin_code,
            )
            lot_id = existing_lot["lot_id"] if existing_lot else str(uuid.uuid4())
        item_ocr_text = item.get("ocr_text")
        if not item_ocr_text and len(source_items) == 1:
            item_ocr_text = payload.get("ocr_text")
        expiry = expiry_engine.extract_expiry(
            barcode=str(item.get("barcode") or ""),
            ocr_text=str(item_ocr_text or ""),
            expiry_date=item.get("expiry_date"),
            expiry_source=str(item.get("expiry_source") or ""),
            expiry_confidence=item.get("expiry_confidence"),
            manufacture_date=item.get("manufacture_date") or item.get("mfg_date"),
            batch_code=batch_id or "",
            category=business_category,
            product_name=str(item.get("name") or item.get("item") or sku_id),
            storage_class=str(item.get("storage_class") or ""),
            shelf_life_days=item.get("shelf_life_days"),
            temperature_c=item.get("temperature_c"),
            nominal_temperature_c=float(item.get("nominal_temperature_c", 4.0)),
            q10=float(item.get("q10", 2.0)),
        )
        normalized_items.append({
            "sku_id": sku_id,
            "zone_id": zone_id,
            "batch_id": batch_id,
            "lot_id": lot_id,
            "lot_code": batch_id,
            "rack_id": rack_id,
            "bin_code": bin_code,
            "direction": direction,
            "quantity": quantity,
            "entered_quantity": item.get("quantity", item.get("qty", payload.get("quantity"))),
            "unit": str(item.get("unit") or payload.get("unit") or ""),
            "unit_cost": unit_cost,
            "name": item.get("name") or item.get("item"),
            "zone_capacity": zone_capacity,
            "business_date": item.get("business_date"),
            **expiry,
        })

    normalized = {**payload, "normalized_items": normalized_items}
    if event_type == "BILL_CAPTURED":
        supplier = payload.get("parsed_supplier") or payload.get("supplier")
        if isinstance(supplier, str):
            supplier = {"name": supplier}
        if not isinstance(supplier, dict) or not str(supplier.get("name", "")).strip():
            raise ValueError("A bill must include the parsed supplier name.")
        normalized["parsed_supplier"] = {
            "name": str(supplier["name"]).strip(),
            "phone": str(supplier.get("phone") or "").strip() or None,
        }
        try:
            normalized["total_amount"] = float(payload.get("total_amount") or 0)
        except (TypeError, ValueError):
            raise ValueError("Bill total_amount must be numeric.")
        if not math.isfinite(normalized["total_amount"]) or normalized["total_amount"] < 0:
            raise ValueError("Bill total_amount cannot be negative.")
    if event_type == "COUNTERFEIT_FLAG":
        if not normalized_items[0].get("batch_id"):
            raise ValueError("Counterfeit flags must identify the affected batch.")
        normalized["reason"] = str(payload.get("reason") or "Counterfeit concern").strip()
        risk = float(payload.get("risk_score", 1.0))
        if not math.isfinite(risk) or risk < 0 or risk > 1:
            raise ValueError("risk_score must be between 0 and 1.")
        normalized["risk_score"] = risk
    elif event_type == "EXPIRY_QUARANTINED":
        if not normalized_items[0].get("lot_id") or not normalized_items[0].get("batch_id"):
            raise ValueError("Expiry quarantine must identify the affected lot and batch.")
        normalized["reason"] = str(payload.get("reason") or "Expired or critically short shelf life").strip()
    return normalized, warnings


def _supplier_match(
    connection: sqlite3.Connection,
    business_id: str,
    supplier: dict,
) -> sqlite3.Row | None:
    phone = supplier.get("phone")
    if phone:
        match = connection.execute(
            "SELECT * FROM suppliers WHERE business_id = ? AND phone = ? LIMIT 1",
            (business_id, phone),
        ).fetchone()
        if match:
            return match
    normalized_name = _normalize_alias(supplier["name"])
    match = connection.execute(
        "SELECT * FROM suppliers WHERE business_id = ? AND normalized_name = ? LIMIT 1",
        (business_id, normalized_name),
    ).fetchone()
    if match:
        return match
    rows = connection.execute(
        "SELECT * FROM suppliers WHERE business_id = ?",
        (business_id,),
    ).fetchall()
    candidates = [
        row for row in rows
        if difflib.SequenceMatcher(
            None,
            normalized_name,
            row["normalized_name"],
        ).ratio() >= 0.9
    ]
    return candidates[0] if candidates else None


def _historical_quantities(
    connection: sqlite3.Connection,
    business_id: str,
    sku_id: str,
) -> list[float]:
    rows = connection.execute(
        """
        SELECT payload_json FROM events
        WHERE business_id = ? AND event_type IN
            ('SCAN_IN', 'SCAN_OUT', 'VOICE_SALE', 'VOICE_ADJUSTMENT', 'BILL_CAPTURED')
          AND status IN ('APPLIED', 'PENDING_CONFIRMATION')
        ORDER BY created_at DESC LIMIT 100
        """,
        (business_id,),
    ).fetchall()
    quantities = []
    for row in rows:
        try:
            items = json.loads(row["payload_json"]).get("normalized_items", [])
        except (TypeError, json.JSONDecodeError):
            continue
        for item in items:
            if item.get("sku_id") == sku_id:
                quantity = item.get("quantity")
                if isinstance(quantity, (int, float)) and quantity > 0:
                    quantities.append(float(quantity))
    return quantities


def _rolling_spike(
    connection: sqlite3.Connection,
    business_id: str,
    normalized_items: list[dict],
) -> str | None:
    for item in normalized_items:
        quantities = _historical_quantities(connection, business_id, item["sku_id"])
        if not quantities:
            continue
        quantities.sort()
        p95 = quantities[min(len(quantities) - 1, math.ceil(len(quantities) * 0.95) - 1)]
        if p95 > 0 and item["quantity"] > 3 * p95:
            return (
                f"{item['sku_id']} quantity {item['quantity']:g} exceeds "
                f"three times its rolling P95 ({p95:g})."
            )
    return None


def _inventory_row(
    connection: sqlite3.Connection,
    business_id: str,
    sku_id: str,
    zone_id: str,
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT * FROM inventory_balances
        WHERE business_id = ? AND sku_id = ? AND zone_id = ?
        """,
        (business_id, sku_id, zone_id),
    ).fetchone()


def _batch_row(
    connection: sqlite3.Connection,
    business_id: str,
    sku_id: str,
    batch_id: str,
    zone_id: str,
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT * FROM inventory_batches
        WHERE business_id = ? AND sku_id = ? AND batch_id = ? AND zone_id = ?
        """,
        (business_id, sku_id, batch_id, zone_id),
    ).fetchone()


def _lot_row(
    connection: sqlite3.Connection,
    business_id: str,
    lot_id: str | None = None,
    *,
    sku_id: str | None = None,
    batch_code: str | None = None,
    zone_id: str | None = None,
    rack_id: str | None = None,
    bin_code: str | None = None,
) -> sqlite3.Row | None:
    if lot_id:
        return connection.execute(
            "SELECT * FROM inventory_lots WHERE business_id = ? AND lot_id = ?",
            (business_id, lot_id),
        ).fetchone()
    return connection.execute(
        """
        SELECT * FROM inventory_lots
        WHERE business_id = ? AND sku_id = ? AND batch_code = ? AND zone_id = ?
          AND rack_id = ? AND bin_code = ?
        """,
        (business_id, sku_id, batch_code, zone_id, rack_id, bin_code),
    ).fetchone()


def _plan_import_effects(
    connection: sqlite3.Connection,
    business_id: str,
    normalized_items: list[dict],
) -> tuple[list[dict], list[str]]:
    balances = {
        (row["sku_id"], row["zone_id"]): float(row["available_qty"])
        for row in connection.execute(
            "SELECT sku_id, zone_id, available_qty FROM inventory_balances WHERE business_id = ?",
            (business_id,),
        ).fetchall()
    }
    batches = {
        (row["sku_id"], row["zone_id"], row["batch_id"]): float(row["available_qty"])
        for row in connection.execute(
            "SELECT sku_id, zone_id, batch_id, available_qty FROM inventory_batches WHERE business_id = ?",
            (business_id,),
        ).fetchall()
    }
    lots = {}
    for row in connection.execute(
        """
        SELECT lot_id, sku_id, batch_code, zone_id, rack_id, bin_code,
               qty_remaining, effective_expiry_at, expiry_date
        FROM inventory_lots WHERE business_id = ?
        """,
        (business_id,),
    ).fetchall():
        key = (row["sku_id"], row["zone_id"], row["batch_code"], row["rack_id"], row["bin_code"])
        lots[key] = {
            "lot_id": row["lot_id"],
            "sku_id": row["sku_id"],
            "zone_id": row["zone_id"],
            "batch_id": row["batch_code"],
            "remaining": float(row["qty_remaining"]),
            "expiry": row["effective_expiry_at"] or row["expiry_date"],
        }

    planned = []
    warnings = []
    for source_item in normalized_items:
        item = dict(source_item)
        balance_key = (item["sku_id"], item["zone_id"])
        current_balance = balances.get(balance_key, 0.0)
        requested = float(item["quantity"])
        if item["direction"] == "in":
            batch_id = item.get("batch_id")
            if batch_id:
                batch_key = (item["sku_id"], item["zone_id"], batch_id)
                batches[batch_key] = batches.get(batch_key, 0.0) + requested
                lot_key = (
                    item["sku_id"], item["zone_id"], batch_id,
                    item["rack_id"], item["bin_code"],
                )
                lot = lots.get(lot_key)
                if lot is None:
                    lot = {
                        "lot_id": item["lot_id"],
                        "sku_id": item["sku_id"],
                        "zone_id": item["zone_id"],
                        "batch_id": batch_id,
                        "remaining": 0.0,
                        "expiry": item.get("effective_expiry_at") or item.get("expiry_date"),
                    }
                    lots[lot_key] = lot
                item["lot_id"] = lot["lot_id"]
                lot["remaining"] += requested
                if not lot.get("expiry"):
                    lot["expiry"] = item.get("effective_expiry_at") or item.get("expiry_date")
            balances[balance_key] = current_balance + requested
            item["applied_quantity"] = requested
            item["lot_allocations"] = []
            planned.append(item)
            continue

        batch_id = item.get("batch_id")
        batch_available = (
            batches.get((item["sku_id"], item["zone_id"], batch_id), 0.0)
            if batch_id else current_balance
        )
        applied = min(requested, current_balance, batch_available)
        remaining_to_allocate = applied
        candidates = [
            lot for lot in lots.values()
            if lot["sku_id"] == item["sku_id"]
            and lot["zone_id"] == item["zone_id"]
            and lot["remaining"] > 0
            and (not batch_id or lot["batch_id"] == batch_id)
        ]
        candidates.sort(key=lambda lot: (
            lot["expiry"] is None,
            lot["expiry"] or "",
            lot["lot_id"],
        ))
        allocations = []
        for lot in candidates:
            allocated = min(remaining_to_allocate, lot["remaining"])
            if allocated <= 0:
                continue
            allocations.append({"lot_id": lot["lot_id"], "quantity": allocated})
            lot["remaining"] -= allocated
            remaining_to_allocate -= allocated
            if remaining_to_allocate <= 0:
                break
        balances[balance_key] = current_balance - applied
        if batch_id:
            batch_key = (item["sku_id"], item["zone_id"], batch_id)
            batches[batch_key] = max(0.0, batches.get(batch_key, 0.0) - applied)
        item["applied_quantity"] = applied
        item["lot_allocations"] = allocations
        if applied < requested:
            warnings.append(
                f"{item['sku_id']} import requested {requested:g} out, "
                f"but only {applied:g} was available."
            )
        planned.append(item)
    return planned, warnings


def _plan_effects(
    connection: sqlite3.Connection,
    business_id: str,
    event_type: str,
    normalized_items: list[dict],
) -> tuple[list[dict], list[str]]:
    if event_type == "DATA_IMPORT":
        return _plan_import_effects(connection, business_id, normalized_items)
    planned = []
    warnings = []
    for item in normalized_items:
        entry = dict(item)
        requested = float(item.get("quantity") or 0)
        if event_type in {"COUNTERFEIT_FLAG", "EXPIRY_QUARANTINED"}:
            batch_id = item["batch_id"]
            batch = _batch_row(
                connection, business_id, item["sku_id"], batch_id, item["zone_id"]
            )
            lot = _lot_row(
                connection,
                business_id,
                item.get("lot_id"),
                sku_id=item["sku_id"],
                batch_code=item.get("lot_code") or batch_id,
                zone_id=item["zone_id"],
                rack_id=item["rack_id"],
                bin_code=item["bin_code"],
            )
            balance = _inventory_row(
                connection, business_id, item["sku_id"], item["zone_id"]
            )
            unbatched_available = float(balance["available_qty"]) if balance else 0.0
            entry["applied_quantity"] = (
                float(lot["qty_remaining"]) if lot
                else float(batch["available_qty"]) if batch
                else requested or unbatched_available
            )
            if event_type == "EXPIRY_QUARANTINED" and not lot:
                raise ValueError("The selected expiring lot is no longer available.")
            if batch is None and lot is None:
                warnings.append(
                    f"Batch {batch_id} has no batch-level stock record; saleable stock in "
                    f"the zone was quarantined and the zone flagged red."
                )
            planned.append(entry)
            continue
        if item["direction"] == "in":
            entry["applied_quantity"] = requested
        else:
            balance = _inventory_row(
                connection, business_id, item["sku_id"], item["zone_id"]
            )
            available = float(balance["available_qty"]) if balance else 0.0
            lot = _lot_row(
                connection,
                business_id,
                item.get("lot_id"),
                sku_id=item["sku_id"],
                batch_code=item.get("lot_code") or item.get("batch_id"),
                zone_id=item["zone_id"],
                rack_id=item["rack_id"],
                bin_code=item["bin_code"],
            ) if item.get("lot_id") or item.get("batch_id") else None
            if lot:
                available = float(lot["qty_remaining"])
            elif item.get("batch_id"):
                batch = _batch_row(
                    connection,
                    business_id,
                    item["sku_id"],
                    item["batch_id"],
                    item["zone_id"],
                )
                available = float(batch["available_qty"]) if batch else 0.0
            entry["applied_quantity"] = min(requested, available)
            entry["lot_allocations"] = []
            if entry["applied_quantity"] > 0:
                if lot:
                    entry["lot_allocations"].append({
                        "lot_id": lot["lot_id"],
                        "quantity": entry["applied_quantity"],
                    })
                else:
                    lots = connection.execute(
                        """
                        SELECT lot_id, qty_remaining FROM inventory_lots
                        WHERE business_id = ? AND sku_id = ? AND zone_id = ?
                          AND qty_remaining > 0 AND quarantined_qty = 0
                        ORDER BY COALESCE(effective_expiry_at, expiry_date) IS NULL,
                                 COALESCE(effective_expiry_at, expiry_date), lot_id
                        """,
                        (business_id, item["sku_id"], item["zone_id"]),
                    ).fetchall()
                    lot_remaining = entry["applied_quantity"]
                    for row in lots:
                        picked = min(lot_remaining, float(row["qty_remaining"]))
                        if picked > 0:
                            entry["lot_allocations"].append({
                                "lot_id": row["lot_id"],
                                "quantity": picked,
                            })
                            lot_remaining -= picked
                        if lot_remaining <= 1e-9:
                            break
            if entry["applied_quantity"] < requested:
                warnings.append(
                    f"STOCK_VARIANCE: {item['sku_id']} requested {requested:g}, "
                    f"only {entry['applied_quantity']:g} saleable units were available."
                )
        planned.append(entry)
    return planned, warnings


def _snapshot(
    connection: sqlite3.Connection,
    business_id: str,
    items: list[dict],
    operation_date: str,
    supplier: sqlite3.Row | None,
    supplier_id: str | None,
    applied: bool,
) -> dict:
    balances = []
    batches = []
    lots = []
    zones = []
    seen_balances = set()
    seen_batches = set()
    seen_lots = set()
    seen_zones = set()
    for item in items:
        key = (item["sku_id"], item["zone_id"])
        if key not in seen_balances:
            seen_balances.add(key)
            row = _inventory_row(connection, business_id, *key)
            balances.append({"key": key, "row": dict(row) if row else None})
        if item.get("batch_id"):
            batch_key = (item["sku_id"], item["batch_id"], item["zone_id"])
            if batch_key not in seen_batches:
                seen_batches.add(batch_key)
                row = _batch_row(connection, business_id, *batch_key)
                batches.append({"key": batch_key, "row": dict(row) if row else None})
        lot_ids = [allocation["lot_id"] for allocation in item.get("lot_allocations", [])]
        if item.get("lot_id"):
            lot_ids.append(item["lot_id"])
        lot_keys = []
        for lot_id in lot_ids:
            row = _lot_row(connection, business_id, lot_id)
            if row:
                lot_keys.append((
                    row["sku_id"], row["batch_code"], row["zone_id"],
                    row["rack_id"], row["bin_code"],
                ))
        if item.get("direction") == "in" and item.get("lot_code"):
            lot_keys.append((
                item["sku_id"], item["lot_code"], item["zone_id"],
                item["rack_id"], item["bin_code"],
            ))
        elif item.get("direction") == "quarantine" and item.get("lot_code"):
            lot = _lot_row(
                connection,
                business_id,
                sku_id=item["sku_id"],
                batch_code=item["lot_code"],
                zone_id=item["zone_id"],
                rack_id=item["rack_id"],
                bin_code=item["bin_code"],
            )
            if lot:
                lot_keys.append((
                    item["sku_id"], item["lot_code"], item["zone_id"],
                    item["rack_id"], item["bin_code"],
                ))
        for lot_key in lot_keys:
            if lot_key in seen_lots:
                continue
            seen_lots.add(lot_key)
            row = _lot_row(
                connection,
                business_id,
                sku_id=lot_key[0],
                batch_code=lot_key[1],
                zone_id=lot_key[2],
                rack_id=lot_key[3],
                bin_code=lot_key[4],
            )
            lots.append({"key": lot_key, "row": dict(row) if row else None})
        zone_key = item["zone_id"]
        if zone_key not in seen_zones:
            seen_zones.add(zone_key)
            row = connection.execute(
                "SELECT * FROM warehouse_zone_states WHERE business_id = ? AND zone_id = ?",
                (business_id, zone_key),
            ).fetchone()
            zones.append({"key": zone_key, "row": dict(row) if row else None})

    daily = connection.execute(
        """
        SELECT * FROM daily_operations_summary
        WHERE business_id = ? AND operation_date = ?
        """,
        (business_id, operation_date),
    ).fetchone()
    stats = connection.execute(
        "SELECT * FROM supplier_ledger_stats WHERE supplier_id = ?",
        (supplier_id,),
    ).fetchone() if supplier_id else None
    return {
        "applied": applied,
        "balances": balances,
        "batches": batches,
        "lots": lots,
        "zones": zones,
        "daily": dict(daily) if daily else None,
        "supplier": dict(supplier) if supplier else None,
        "supplier_id": supplier_id,
        "supplier_stats": dict(stats) if stats else None,
    }


def _save_snapshot(connection: sqlite3.Connection, event_id: str, snapshot: dict) -> None:
    connection.execute(
        """
        INSERT INTO event_projection_snapshots (event_id, snapshot_json)
        VALUES (?, ?)
        ON CONFLICT(event_id) DO UPDATE SET snapshot_json = excluded.snapshot_json
        """,
        (event_id, json.dumps(snapshot, ensure_ascii=False, allow_nan=False)),
    )


def _refresh_zone(
    connection: sqlite3.Connection,
    business_id: str,
    zone_id: str,
    event_id: str,
    capacity: float | None = None,
    force_quarantine: bool = False,
) -> dict:
    previous = connection.execute(
        "SELECT * FROM warehouse_zone_states WHERE business_id = ? AND zone_id = ?",
        (business_id, zone_id),
    ).fetchone()
    zone_capacity = capacity or (
        float(previous["capacity_qty"]) if previous else 1000.0
    )
    if not math.isfinite(float(zone_capacity)) or float(zone_capacity) <= 0:
        zone_capacity = 1000.0
    totals = connection.execute(
        """
        SELECT COALESCE(SUM(available_qty + quarantined_qty), 0) AS occupancy,
               COALESCE(SUM(quarantined_qty), 0) AS quarantined
        FROM inventory_balances WHERE business_id = ? AND zone_id = ?
        """,
        (business_id, zone_id),
    ).fetchone()
    batch_quarantine = connection.execute(
        """
        SELECT 1 FROM inventory_batches
        WHERE business_id = ? AND zone_id = ? AND status = 'QUARANTINED'
        LIMIT 1
        """,
        (business_id, zone_id),
    ).fetchone()
    stockout = connection.execute(
        """
        SELECT 1 FROM inventory_balances
        WHERE business_id = ? AND zone_id = ? AND available_qty <= 0
        LIMIT 1
        """,
        (business_id, zone_id),
    ).fetchone()
    lots = connection.execute(
        """
        SELECT expiry_date, effective_expiry_at, manufacture_date, storage_class,
               qty_remaining
        FROM inventory_lots
        WHERE business_id = ? AND zone_id = ? AND qty_remaining > 0
        """,
        (business_id, zone_id),
    ).fetchall()
    expiry_states = [
        expiry_engine.classify_expiry(dict(lot))["expiry_status"]
        for lot in lots
    ]
    expiry_critical = any(status in {"EXPIRED", "CRITICAL"} for status in expiry_states)
    expiring_soon = "EXPIRING_SOON" in expiry_states
    quarantined = force_quarantine or bool(totals["quarantined"]) or bool(batch_quarantine)
    occupancy_ratio = float(totals["occupancy"]) / float(zone_capacity)
    color = (
        "RED" if quarantined or stockout or expiry_critical
        else "YELLOW" if occupancy_ratio >= 0.8 or expiring_soon
        else "GREEN"
    )
    connection.execute(
        """
        INSERT INTO warehouse_zone_states
            (business_id, zone_id, occupancy_ratio, color_state, has_quarantine,
             capacity_qty, last_event_id, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(business_id, zone_id) DO UPDATE SET
            occupancy_ratio = excluded.occupancy_ratio,
            color_state = excluded.color_state,
            has_quarantine = excluded.has_quarantine,
            capacity_qty = excluded.capacity_qty,
            last_event_id = excluded.last_event_id,
            updated_at = excluded.updated_at
        """,
        (
            business_id, zone_id, occupancy_ratio, color, int(quarantined),
            zone_capacity, event_id, _iso(),
        ),
    )
    return {
        "zone_id": zone_id,
        "occupancy_ratio": occupancy_ratio,
        "color_state": color,
        "has_quarantine": quarantined,
        "has_expired_lot": expiry_critical,
        "has_expiring_lot": expiring_soon,
    }


def _operation_field(event_type: str) -> str | None:
    return {
        "TRUCK_DISPATCHED": "trucks_out",
        "SCAN_IN": "scans_in",
        "SCAN_OUT": "scans_out",
        "VOICE_SALE": "scans_out",
        "INVENTORY_DAMAGED": "scans_out",
        "BILL_CAPTURED": "bills_captured",
        "LOT_PICK_ALLOCATED": "trucks_out",
        "DISPATCH": "trucks_out",
        "COUNTERFEIT_FLAG": "fake_flags",
    }.get(event_type)


def _change_daily_summary(
    connection: sqlite3.Connection,
    business_id: str,
    operation_date: str,
    event_type: str,
    delta: int,
) -> None:
    field = _operation_field(event_type)
    if field is None:
        return
    connection.execute(
        """
        INSERT INTO daily_operations_summary (business_id, operation_date)
        VALUES (?, ?)
        ON CONFLICT(business_id, operation_date) DO NOTHING
        """,
        (business_id, operation_date),
    )
    connection.execute(
        f"""
        UPDATE daily_operations_summary
        SET {field} = MAX(0, {field} + ?)
        WHERE business_id = ? AND operation_date = ?
        """,
        (delta, business_id, operation_date),
    )


def _ensure_supplier(
    connection: sqlite3.Connection,
    business_id: str,
    supplier: dict,
    supplier_id: str,
) -> tuple[str, bool]:
    existing = _supplier_match(connection, business_id, supplier)
    if existing:
        return str(existing["supplier_id"]), False
    connection.execute(
        """
        INSERT INTO suppliers
            (supplier_id, business_id, supplier_name, normalized_name,
             phone, needs_confirmation, created_at)
        VALUES (?, ?, ?, ?, ?, 1, ?)
        """,
        (
            supplier_id,
            business_id,
            supplier["name"],
            _normalize_alias(supplier["name"]),
            supplier.get("phone"),
            _iso(),
        ),
    )
    return supplier_id, True


def _apply_event(
    connection: sqlite3.Connection,
    event: dict,
    *,
    count_operation: bool = True,
) -> tuple[list[dict], list[dict]]:
    business_id = event["business_id"]
    event_id = event["event_id"]
    event_type = event["event_type"]
    payload = event["payload"]
    affected_zones = []
    affected_skus = []
    warnings = []

    if event_type in {"COUNTERFEIT_FLAG", "EXPIRY_QUARANTINED"}:
        item = payload["normalized_items"][0]
        batch = _batch_row(
            connection,
            business_id,
            item["sku_id"],
            item["batch_id"],
            item["zone_id"],
        )
        lot = _lot_row(
            connection,
            business_id,
            item.get("lot_id"),
            sku_id=item["sku_id"],
            batch_code=item.get("lot_code") or item["batch_id"],
            zone_id=item["zone_id"],
            rack_id=item["rack_id"],
            bin_code=item["bin_code"],
        )
        quarantined = float(item.get("applied_quantity", 0))
        balance = _inventory_row(
            connection, business_id, item["sku_id"], item["zone_id"]
        )
        available = float(balance["available_qty"]) if balance else 0
        if lot:
            quarantined = min(quarantined or float(lot["qty_remaining"]), float(lot["qty_remaining"]))
        if quarantined > available:
            quarantined = available
        if event_type == "EXPIRY_QUARANTINED" and not lot:
            raise ValueError("The selected expiring lot is no longer available.")
        connection.execute(
            """
            INSERT INTO inventory_batches
                (business_id, sku_id, batch_id, zone_id, available_qty,
                 quarantined_qty, status, last_event_id, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, 'QUARANTINED', ?, ?)
            ON CONFLICT(business_id, sku_id, batch_id, zone_id) DO UPDATE SET
                available_qty = MAX(0, inventory_batches.available_qty - excluded.quarantined_qty),
                quarantined_qty = inventory_batches.quarantined_qty + excluded.quarantined_qty,
                status = 'QUARANTINED',
                last_event_id = excluded.last_event_id,
                updated_at = excluded.updated_at
            """,
            (
                business_id, item["sku_id"], item["batch_id"], item["zone_id"],
                quarantined, event_id, _iso(),
            ),
        )
        if balance:
            connection.execute(
                """
                UPDATE inventory_balances
                SET available_qty = MAX(0, available_qty - ?),
                    quarantined_qty = quarantined_qty + ?, last_event_id = ?, updated_at = ?
                WHERE business_id = ? AND sku_id = ? AND zone_id = ?
                """,
                (
                    quarantined, quarantined, event_id, _iso(), business_id,
                    item["sku_id"], item["zone_id"],
                ),
            )
        else:
            connection.execute(
                """
                INSERT INTO inventory_balances
                    (business_id, sku_id, zone_id, available_qty, quarantined_qty,
                     last_event_id, updated_at)
                VALUES (?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    business_id, item["sku_id"], item["zone_id"], quarantined,
                    event_id, _iso(),
                ),
            )
        if lot:
            connection.execute(
                """
                UPDATE inventory_lots
                SET qty_remaining = MAX(0, qty_remaining - ?),
                    quarantined_qty = quarantined_qty + ?,
                    last_event_id = ?, updated_at = ?
                WHERE business_id = ? AND lot_id = ?
                """,
                (
                    quarantined, quarantined, event_id, _iso(),
                    business_id, lot["lot_id"],
                ),
            )
        zone = _refresh_zone(
            connection, business_id, item["zone_id"], event_id,
            item.get("zone_capacity"), force_quarantine=True,
        )
        affected_zones.append(zone)
        affected_skus.append(item["sku_id"])
    else:
        for item in payload.get("normalized_items", []):
            quantity = float(item.get("applied_quantity", item["quantity"]))
            current = _inventory_row(
                connection, business_id, item["sku_id"], item["zone_id"]
            )
            previous_available = float(current["available_qty"]) if current else 0.0
            if item["direction"] == "out":
                quantity = min(quantity, previous_available)
                new_available = max(0.0, previous_available - quantity)
            else:
                new_available = previous_available + quantity
            quarantined = float(current["quarantined_qty"]) if current else 0.0
            connection.execute(
                """
                INSERT INTO inventory_balances
                    (business_id, sku_id, zone_id, available_qty, quarantined_qty,
                     last_event_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(business_id, sku_id, zone_id) DO UPDATE SET
                    available_qty = excluded.available_qty,
                    last_event_id = excluded.last_event_id,
                    updated_at = excluded.updated_at
                """,
                (
                    business_id, item["sku_id"], item["zone_id"],
                    new_available, quarantined, event_id, _iso(),
                ),
            )
            if item.get("batch_id"):
                batch = _batch_row(
                    connection,
                    business_id,
                    item["sku_id"],
                    item["batch_id"],
                    item["zone_id"],
                )
                batch_available = float(batch["available_qty"]) if batch else 0.0
                batch_quarantined = float(batch["quarantined_qty"]) if batch else 0.0
                if item["direction"] == "out":
                    batch_available = max(0.0, batch_available - quantity)
                else:
                    batch_available += quantity
                connection.execute(
                    """
                    INSERT INTO inventory_batches
                        (business_id, sku_id, batch_id, zone_id, available_qty,
                         quarantined_qty, status, last_event_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'AVAILABLE', ?, ?)
                    ON CONFLICT(business_id, sku_id, batch_id, zone_id) DO UPDATE SET
                        available_qty = excluded.available_qty,
                        last_event_id = excluded.last_event_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        business_id, item["sku_id"], item["batch_id"], item["zone_id"],
                        batch_available, batch_quarantined, event_id, _iso(),
                    ),
                )
            if item["direction"] == "in" and item.get("lot_code"):
                connection.execute(
                    """
                    INSERT INTO inventory_lots
                        (lot_id, business_id, sku_id, batch_code, zone_id, rack_id,
                         bin_code, qty_remaining, quarantined_qty, manufacture_date,
                         expiry_date, effective_expiry_at, expiry_source,
                         expiry_confidence, storage_class, last_event_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(business_id, sku_id, batch_code, zone_id, rack_id, bin_code)
                    DO UPDATE SET
                        qty_remaining = inventory_lots.qty_remaining + excluded.qty_remaining,
                        manufacture_date = COALESCE(excluded.manufacture_date, inventory_lots.manufacture_date),
                        expiry_date = COALESCE(excluded.expiry_date, inventory_lots.expiry_date),
                        effective_expiry_at = COALESCE(excluded.effective_expiry_at, inventory_lots.effective_expiry_at),
                        expiry_source = CASE
                            WHEN excluded.expiry_source = 'UNKNOWN' THEN inventory_lots.expiry_source
                            ELSE excluded.expiry_source
                        END,
                        expiry_confidence = MAX(inventory_lots.expiry_confidence, excluded.expiry_confidence),
                        storage_class = excluded.storage_class,
                        last_event_id = excluded.last_event_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        item["lot_id"], business_id, item["sku_id"],
                        item["lot_code"], item["zone_id"], item["rack_id"],
                        item["bin_code"], quantity, item.get("manufacture_date"),
                        item.get("expiry_date"), item.get("effective_expiry_at"),
                        item.get("expiry_source", "UNKNOWN"),
                        item.get("expiry_confidence", 0),
                        item.get("storage_class", "DRY_GOODS"), event_id, _iso(),
                    ),
                )
            if item["direction"] == "out":
                for allocation in item.get("lot_allocations", []):
                    lot = _lot_row(connection, business_id, allocation["lot_id"])
                    if lot is None or float(lot["qty_remaining"]) < float(allocation["quantity"]):
                        raise ValueError("Selected lot quantity changed; create a new pick plan.")
                    connection.execute(
                        """
                        UPDATE inventory_lots
                        SET qty_remaining = qty_remaining - ?, last_event_id = ?, updated_at = ?
                        WHERE business_id = ? AND lot_id = ?
                        """,
                        (
                            allocation["quantity"], event_id, _iso(),
                            business_id, allocation["lot_id"],
                        ),
                    )
                    if not item.get("batch_id"):
                        connection.execute(
                            """
                            UPDATE inventory_batches
                            SET available_qty = MAX(0, available_qty - ?),
                                last_event_id = ?, updated_at = ?
                            WHERE business_id = ? AND sku_id = ? AND batch_id = ? AND zone_id = ?
                            """,
                            (
                                allocation["quantity"], event_id, _iso(),
                                business_id, lot["sku_id"], lot["batch_code"], lot["zone_id"],
                            ),
                        )
            if item.get("unit_cost") is not None and event_type == "BILL_CAPTURED":
                try:
                    item["unit_cost"] = float(item["unit_cost"])
                except (TypeError, ValueError):
                    raise ValueError("Bill item unit_cost must be numeric.")
            zone = _refresh_zone(
                connection,
                business_id,
                item["zone_id"],
                event_id,
                item.get("zone_capacity"),
            )
            affected_zones.append(zone)
            affected_skus.append(item["sku_id"])

    if event_type == "BILL_CAPTURED":
        supplier = payload["parsed_supplier"]
        supplier_id, _ = _ensure_supplier(
            connection, business_id, supplier, payload["supplier_id"]
        )
        now = _iso()
        rates = {}
        for item in payload["normalized_items"]:
            if item.get("unit_cost") is None:
                continue
            rate = float(item["unit_cost"])
            rates[item["sku_id"]] = rate
            connection.execute(
                """
                INSERT INTO supplier_rate_history
                    (rate_id, supplier_id, event_id, sku_id, unit_cost, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), supplier_id, event_id, item["sku_id"], rate, now),
            )
        connection.execute(
            """
            INSERT INTO purchase_history
                (purchase_id, event_id, business_id, supplier_id, items_json,
                 total_amount, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()), event_id, business_id, supplier_id,
                json.dumps(payload["normalized_items"], ensure_ascii=False),
                payload["total_amount"], now,
            ),
        )
        previous_stats = connection.execute(
            "SELECT total_bills FROM supplier_ledger_stats WHERE supplier_id = ?",
            (supplier_id,),
        ).fetchone()
        total_bills = int(previous_stats["total_bills"]) + 1 if previous_stats else 1
        connection.execute(
            """
            INSERT INTO supplier_ledger_stats
                (supplier_id, total_bills, last_rate_map_json, last_seen_at, last_event_id)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(supplier_id) DO UPDATE SET
                total_bills = excluded.total_bills,
                last_rate_map_json = excluded.last_rate_map_json,
                last_seen_at = excluded.last_seen_at,
                last_event_id = excluded.last_event_id
            """,
            (supplier_id, total_bills, json.dumps(rates), now, event_id),
        )

    if count_operation:
        _change_daily_summary(
            connection,
            business_id,
            datetime.now().astimezone().date().isoformat(),
            event_type,
            1,
        )
    return affected_zones, [
        {"sku_id": sku_id, "business_id": business_id}
        for sku_id in dict.fromkeys(affected_skus)
    ]


def _seed_business_inventory(
    connection: sqlite3.Connection,
    business_id: str,
    actor_user_id: str | None,
    opening_balances: list[dict],
) -> None:
    existing = connection.execute(
        "SELECT 1 FROM inventory_balances WHERE business_id = ? LIMIT 1",
        (business_id,),
    ).fetchone()
    if existing or not opening_balances:
        return
    for row in opening_balances:
        sku_id = str(row.get("sku_id") or row.get("SKU_ID") or "").strip()
        zone_id = str(row.get("zone_id") or row.get("Warehouse_ID") or "MAIN").strip()
        if not sku_id or not zone_id:
            continue
        try:
            quantity = max(0.0, float(row.get("quantity", row.get("Inventory_Level", 0)) or 0))
        except (TypeError, ValueError):
            continue
        event_id = str(uuid.uuid4())
        event = _insert_event(
            connection,
            event_id=event_id,
            event_type="OPENING_BALANCE",
            payload={
                "sku_id": sku_id,
                "zone_id": zone_id,
                "quantity": quantity,
                "origin": "legacy_inventory_import",
            },
            source="API",
            business_id=business_id,
            actor_user_id=actor_user_id,
            idempotency_key=f"opening:{business_id}:{sku_id}:{zone_id}",
            undo_expires_at=None,
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO inventory_balances
                (business_id, sku_id, zone_id, available_qty, quarantined_qty,
                 last_event_id, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            """,
            (
                business_id, sku_id, zone_id, quantity, event_id, event["created_at"],
            ),
        )
        aliases = row.get("aliases") or [
            row.get("SKU_ID"), row.get("Product_ID"), row.get("Product_Name")
        ]
        for alias in aliases:
            _record_alias(connection, business_id, alias, sku_id)
    zones = connection.execute(
        "SELECT DISTINCT zone_id FROM inventory_balances WHERE business_id = ?",
        (business_id,),
    ).fetchall()
    for zone in zones:
        opening_event = connection.execute(
            """
            SELECT event_id FROM events
            WHERE business_id = ? AND event_type = 'OPENING_BALANCE'
            ORDER BY created_at DESC LIMIT 1
            """,
            (business_id,),
        ).fetchone()
        _refresh_zone(
            connection,
            business_id,
            zone["zone_id"],
            opening_event["event_id"] if opening_event else "",
        )


def seed_business_inventory(
    business_id: str,
    actor_user_id: str | None,
    opening_balances: list[dict],
    database_path: str = DATABASE_PATH,
) -> None:
    initialize_pipeline(database_path)
    connection = _connect(database_path)
    try:
        _seed_business_inventory(
            connection, business_id, actor_user_id, opening_balances
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def has_business_inventory(
    business_id: str,
    database_path: str = DATABASE_PATH,
) -> bool:
    connection = _connect(database_path)
    try:
        return connection.execute(
            "SELECT 1 FROM inventory_balances WHERE business_id = ? LIMIT 1",
            (business_id,),
        ).fetchone() is not None
    finally:
        connection.close()


def ingest_event(
    *,
    business_id: str,
    actor_user_id: str | None,
    idempotency_key: str,
    event_type: str,
    source: str,
    payload: dict,
    confidence_score: float = 1.0,
    opening_balances: list[dict] | None = None,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_pipeline(database_path)
    if event_type not in EVENT_TYPES or source not in EVENT_SOURCES:
        raise ValueError("Unsupported event type or source.")
    if not isinstance(payload, dict):
        raise ValueError("Event payload must be an object.")
    if event_type == "DATA_IMPORT":
        if source not in {"CSV_IMPORT", "TALLY_XML"}:
            raise ValueError("Data imports must use CSV_IMPORT or TALLY_XML as their source.")
        import_batch_id = str(payload.get("import_batch_id") or "").strip()
        import_items = payload.get("items")
        if not import_batch_id or len(import_batch_id) > 80:
            raise ValueError("A valid import_batch_id is required.")
        if not isinstance(import_items, list) or not 1 <= len(import_items) <= 5000:
            raise ValueError("An import must contain between 1 and 5,000 rows.")
    elif source in {"CSV_IMPORT", "TALLY_XML"}:
        raise ValueError("CSV_IMPORT and TALLY_XML sources require a DATA_IMPORT event.")
    if not idempotency_key or len(idempotency_key) > 200:
        raise ValueError("idempotency_key is required and must be at most 200 characters.")
    if not math.isfinite(confidence_score) or not 0 <= confidence_score <= 1:
        raise ValueError("confidence_score must be between 0 and 1.")

    connection = _connect(database_path)
    event = None
    warnings = []
    try:
        duplicate = connection.execute(
            "SELECT * FROM events WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if duplicate:
            if duplicate["business_id"] != business_id:
                raise ValueError("idempotency_key is already used by another business.")
            snapshot_row = connection.execute(
                "SELECT snapshot_json FROM event_projection_snapshots WHERE event_id = ?",
                (duplicate["event_id"],),
            ).fetchone()
            projection_applied = (
                json.loads(snapshot_row["snapshot_json"]).get("applied", False)
                if snapshot_row
                else duplicate["event_type"] == "OPENING_BALANCE"
            )
            connection.commit()
            return {
                **_event_from_row(duplicate),
                "duplicate": True,
                "projection_applied": projection_applied,
                "confirmation_required": duplicate["status"] == "PENDING_CONFIRMATION",
                "affected_zones": [],
                "affected_skus": [],
                "warnings": [],
                "undo_available": duplicate["status"] in {
                    "APPLIED", "QUARANTINED", "PENDING_CONFIRMATION"
                },
            }

        operation_date = datetime.now().astimezone().date().isoformat()
        if _is_day_closed(connection, business_id, operation_date):
            raise LedgerLockedError("Today's ledger is locked.")

        _seed_business_inventory(
            connection,
            business_id,
            actor_user_id,
            opening_balances or [],
        )
        normalized_payload, normalization_warnings = _normalize_payload(
            connection, business_id, event_type, payload
        )
        warnings.extend(normalization_warnings)
        supplier_row = None
        supplier_id = None
        new_supplier = False
        if event_type == "BILL_CAPTURED":
            supplier_row = _supplier_match(
                connection, business_id, normalized_payload["parsed_supplier"]
            )
            supplier_id = (
                str(supplier_row["supplier_id"])
                if supplier_row
                else str(uuid.uuid4())
            )
            new_supplier = supplier_row is None
            normalized_payload["supplier_id"] = supplier_id
            normalized_payload["new_supplier"] = new_supplier
        anomaly = None if event_type == "DATA_IMPORT" else _rolling_spike(
            connection,
            business_id,
            normalized_payload["normalized_items"],
        )
        if anomaly:
            warnings.append(anomaly)
        pending_confirmation = new_supplier or anomaly is not None
        if event_type in {"COUNTERFEIT_FLAG", "EXPIRY_QUARANTINED"}:
            initial_status = "QUARANTINED"
        else:
            initial_status = "PENDING_CONFIRMATION" if pending_confirmation else "APPLIED"
        planned_items, stock_warnings = _plan_effects(
            connection,
            business_id,
            event_type,
            normalized_payload["normalized_items"],
        )
        normalized_payload["normalized_items"] = planned_items
        warnings.extend(stock_warnings)
        applied = not bool(anomaly)
        snapshot = _snapshot(
            connection,
            business_id,
            planned_items,
            operation_date,
            supplier_row,
            supplier_id,
            applied,
        )
        event_id = str(uuid.uuid4())
        undo_expiry = (
            None if event_type == "DATA_IMPORT"
            else _iso(_now() + timedelta(seconds=UNDO_WINDOW_SECONDS))
        )
        event = _insert_event(
            connection,
            event_id=event_id,
            event_type=event_type,
            payload=normalized_payload,
            source=source,
            business_id=business_id,
            actor_user_id=actor_user_id,
            idempotency_key=idempotency_key,
            confidence_score=confidence_score,
            status=initial_status,
            undo_expires_at=undo_expiry,
            projection_before=snapshot,
        )
        _save_snapshot(connection, event_id, snapshot)
        if event_type == "DATA_IMPORT":
            directions = [
                str(item.get("direction") or "").casefold()
                for item in normalized_payload["normalized_items"]
            ]
            connection.execute(
                """
                INSERT INTO import_batches (
                    import_batch_id, business_id, event_id, source,
                    rows_total, rows_in, rows_out, created_at,
                    undo_expires_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    import_batch_id,
                    business_id,
                    event_id,
                    source,
                    len(directions),
                    sum(direction == "in" for direction in directions),
                    sum(direction == "out" for direction in directions),
                    event["created_at"],
                    undo_expiry,
                    initial_status,
                ),
            )
        if event_type == "BILL_CAPTURED":
            _, new_supplier = _ensure_supplier(
                connection,
                business_id,
                normalized_payload["parsed_supplier"],
                supplier_id,
            )
            normalized_payload["new_supplier"] = new_supplier
            if new_supplier and initial_status != "PENDING_CONFIRMATION":
                connection.execute(
                    "UPDATE events SET status = 'PENDING_CONFIRMATION' WHERE event_id = ?",
                    (event_id,),
                )
                event["status"] = "PENDING_CONFIRMATION"
        if applied:
            affected_zones, affected_skus = _apply_event(
                connection, event, count_operation=False
            )
        else:
            affected_zones, affected_skus = [], []
            if event_type == "BILL_CAPTURED":
                _ensure_supplier(
                    connection,
                    business_id,
                    normalized_payload["parsed_supplier"],
                    supplier_id,
                )
        _change_daily_summary(connection, business_id, operation_date, event_type, 1)
        queued_hooks = _enqueue_post_commit_hooks(
            connection,
            event,
            affected_zones,
            affected_skus,
            applied,
        )

        for index, warning in enumerate(stock_warnings):
            variance_id = str(uuid.uuid4())
            _insert_event(
                connection,
                event_id=variance_id,
                event_type="STOCK_VARIANCE",
                payload={"source_event_id": event_id, "warning": warning},
                source="API",
                business_id=business_id,
                actor_user_id=actor_user_id,
                idempotency_key=f"variance:{event_id}:{index}",
                status="PENDING_CONFIRMATION",
                undo_expires_at=None,
            )
        if event_type == "DATA_IMPORT":
            undo_expiry = _iso(_now() + timedelta(seconds=UNDO_WINDOW_SECONDS))
            event["undo_expires_at"] = undo_expiry
            connection.execute(
                """
                UPDATE import_batches SET undo_expires_at = ?
                WHERE import_batch_id = ?
                """,
                (undo_expiry, import_batch_id),
            )
        connection.commit()
    except sqlite3.IntegrityError as exc:
        connection.rollback()
        if "idempotency" in str(exc).casefold() or "unique" in str(exc).casefold():
            raise ValueError("idempotency_key has already been processed.") from exc
        raise
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    delta = _delta(event, affected_zones, affected_skus, warnings)
    delta["queued_hooks"] = queued_hooks
    delta["projection_applied"] = applied
    delta["post_commit_hooks"] = {
        "forecast_refresh": "FORECAST_REFRESH" in queued_hooks,
        "counterfeit_recheck": "COUNTERFEIT_RECHECK" in queued_hooks,
        "market_po_rescore": "MARKET_PO_RESCORE" in queued_hooks,
    }
    _publish_delta(business_id, delta)
    return {**event, **delta, "duplicate": False}


def _delta(
    event: dict,
    affected_zones: list[dict],
    affected_skus: list[dict],
    warnings: list[str],
) -> dict:
    urgent = event["event_type"] in {"COUNTERFEIT_FLAG", "EXPIRY_QUARANTINED"}
    sku_names = ", ".join(item["sku_id"] for item in affected_skus)
    if event["event_type"] == "COUNTERFEIT_FLAG":
        message = f"Urgent: possible counterfeit batch flagged for {sku_names}."
    elif event["event_type"] == "EXPIRY_QUARANTINED":
        message = f"Urgent: expired stock quarantined for {sku_names}."
    else:
        message = f"Inventory updated for {sku_names}."
    colors = {zone["color_state"] for zone in affected_zones}
    color_state = "RED" if "RED" in colors else "YELLOW" if "YELLOW" in colors else "GREEN"
    return {
        "event_id": event["event_id"],
        "affected_zones": affected_zones,
        "affected_skus": affected_skus,
        "tts_message": message,
        "urgent": urgent,
        "color_state": color_state,
        "warnings": warnings,
        "confirmation_required": event["status"] == "PENDING_CONFIRMATION",
        "confirmation_reason": (
            "First-time supplier or unusual quantity needs review."
            if event["status"] == "PENDING_CONFIRMATION"
            else None
        ),
        "undo_available": (
            event["status"] in {"APPLIED", "QUARANTINED", "PENDING_CONFIRMATION"}
            and event.get("undo_expires_at") is not None
        ),
        "post_commit_hooks": {
            "forecast_refresh": event["event_type"] in {
                "SCAN_IN", "SCAN_OUT", "BILL_CAPTURED", "TRUCK_DISPATCHED",
                "VOICE_SALE", "VOICE_ADJUSTMENT", "INVENTORY_DAMAGED", "LOT_PICK_ALLOCATED", "DISPATCH",
                "EXPIRY_QUARANTINED", "DATA_IMPORT",
            },
            "counterfeit_recheck": event["event_type"] in {
                "SCAN_IN", "BILL_CAPTURED", "COUNTERFEIT_FLAG",
            },
            "market_po_rescore": any(zone["color_state"] != "GREEN" for zone in affected_zones),
        },
    }


def _enqueue_post_commit_hooks(
    connection: sqlite3.Connection,
    event: dict,
    affected_zones: list[dict],
    affected_skus: list[dict],
    applied: bool,
) -> list[str]:
    hooks = []
    if applied and event["event_type"] in {
        "SCAN_IN", "SCAN_OUT", "BILL_CAPTURED", "TRUCK_DISPATCHED",
        "VOICE_SALE", "VOICE_ADJUSTMENT", "INVENTORY_DAMAGED",
    }:
        hooks.append("FORECAST_REFRESH")
    if applied and event["event_type"] in {
        "SCAN_IN", "BILL_CAPTURED", "COUNTERFEIT_FLAG", "EXPIRY_QUARANTINED",
    }:
        hooks.append("COUNTERFEIT_RECHECK")
    if applied and event["event_type"] == "DATA_IMPORT":
        hooks.append("FORECAST_REFRESH")
    if any(zone["color_state"] != "GREEN" for zone in affected_zones):
        hooks.append("MARKET_PO_RESCORE")
    payload = {
        "business_id": event["business_id"],
        "sku_ids": [item["sku_id"] for item in affected_skus],
        "zone_ids": [zone["zone_id"] for zone in affected_zones],
    }
    for hook_type in hooks:
        connection.execute(
            """
            INSERT OR IGNORE INTO event_hook_jobs
                (job_id, event_id, hook_type, status, payload_json, created_at)
            VALUES (?, ?, ?, 'QUEUED', ?, ?)
            """,
            (
                str(uuid.uuid4()),
                event["event_id"],
                hook_type,
                json.dumps(payload, ensure_ascii=False),
                _iso(),
            ),
        )
    return hooks


def _publish_delta(business_id: str, delta: dict) -> None:
    queues = tuple(_subscribers.get(business_id, ()))
    loop = _event_loop
    if not queues or loop is None or loop.is_closed():
        return
    payload = json.dumps(delta, ensure_ascii=False)
    for queue in queues:
        def enqueue(target: asyncio.Queue = queue, data: str = payload) -> None:
            if target.full():
                try:
                    target.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                target.put_nowait(data)
            except asyncio.QueueFull:
                pass
        loop.call_soon_threadsafe(enqueue)


def publish_business_delta(business_id: str, delta: dict) -> None:
    """Notify connected clients after an asynchronous business projection refresh."""
    _publish_delta(business_id, delta)


async def event_stream(business_id: str, request):
    queue: asyncio.Queue = asyncio.Queue(maxsize=50)
    _subscribers.setdefault(business_id, set()).add(queue)
    try:
        yield ": connected\n\n"
        while not await request.is_disconnected():
            try:
                message = await asyncio.wait_for(queue.get(), timeout=15)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
            else:
                yield f"data: {message}\n\n"
    finally:
        subscribers = _subscribers.get(business_id)
        if subscribers:
            subscribers.discard(queue)
            if not subscribers:
                _subscribers.pop(business_id, None)


def list_business_events(
    business_id: str,
    limit: int = 50,
    database_path: str = DATABASE_PATH,
    source: str | None = None,
    include_payload: bool = True,
) -> list[dict]:
    initialize_pipeline(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        query = """
            SELECT * FROM events
            WHERE business_id = ?
        """
        parameters: list[object] = [business_id]
        if source:
            query += " AND source = ?"
            parameters.append(source)
        query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        parameters.append(limit)
        rows = connection.execute(query, parameters).fetchall()
    events = [_event_from_row(row) for row in rows]
    if not include_payload:
        for event in events:
            payload = event.pop("payload", {})
            items = payload.get("normalized_items", [])
            event["payload_summary"] = {
                "import_batch_id": payload.get("import_batch_id"),
                "item_count": len(items),
                "items": [
                    {
                        "sku_id": item.get("sku_id"),
                        "direction": item.get("direction"),
                        "quantity": item.get("quantity"),
                        "expiry_date": item.get("expiry_date"),
                    }
                    for item in items[:5]
                ],
            }
    return events


def list_import_batches(
    business_id: str,
    database_path: str = DATABASE_PATH,
) -> list[dict]:
    initialize_pipeline(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT import_batch_id, source, rows_total, rows_in, rows_out,
                   created_at, undo_expires_at, status
            FROM import_batches
            WHERE business_id = ?
            ORDER BY created_at DESC
            LIMIT 20
            """,
            (business_id,),
        ).fetchall()
    now = _now()
    result = []
    for row in rows:
        batch = dict(row)
        expiry = (
            datetime.fromisoformat(batch["undo_expires_at"])
            if batch["undo_expires_at"] else None
        )
        batch["undo_available"] = (
            batch["status"] == "APPLIED" and expiry is not None and now <= expiry
        )
        result.append(batch)
    return result


def undo_import_batch(
    business_id: str,
    import_batch_id: str,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_pipeline(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT event_id FROM import_batches
            WHERE business_id = ? AND import_batch_id = ?
            """,
            (business_id, import_batch_id),
        ).fetchone()
    if row is None:
        raise LookupError("Import batch not found.")
    return undo_event(business_id, row["event_id"], database_path)


def import_movement_history(
    business_id: str,
    database_path: str = DATABASE_PATH,
) -> list[dict]:
    initialize_pipeline(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT e.created_at, e.payload_json
            FROM events AS e
            JOIN import_batches AS b ON b.event_id = e.event_id
            WHERE e.business_id = ? AND e.event_type = 'DATA_IMPORT'
              AND e.status = 'APPLIED'
            ORDER BY e.created_at
            """,
            (business_id,),
        ).fetchall()
    movements: dict[str, dict] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        for item in payload.get("normalized_items", []):
            direction = str(item.get("direction") or "")
            if direction not in {"in", "out"}:
                continue
            quantity = float(item.get("quantity", 0) or 0)
            if quantity <= 0:
                continue
            movement_date = str(item.get("business_date") or row["created_at"][:10])[:10]
            day = movements.setdefault(
                movement_date,
                {"date": movement_date, "inbound": 0.0, "outbound": 0.0},
            )
            day["inbound" if direction == "in" else "outbound"] += quantity
    return [
        {
            **day,
            "inbound": round(day["inbound"], 2),
            "outbound": round(day["outbound"], 2),
        }
        for _, day in sorted(movements.items())
    ]


def latest_unit_costs(
    business_id: str,
    database_path: str = DATABASE_PATH,
) -> dict[str, float]:
    initialize_pipeline(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT event_type, payload_json
            FROM events
            WHERE business_id = ? AND event_type IN ('BILL_CAPTURED', 'DATA_IMPORT')
              AND status IN ('APPLIED', 'PENDING_CONFIRMATION')
            ORDER BY created_at DESC, rowid DESC
            """,
            (business_id,),
        ).fetchall()
    costs = {}
    for row in rows:
        try:
            items = json.loads(row["payload_json"]).get("normalized_items", [])
        except (TypeError, json.JSONDecodeError):
            continue
        for item in reversed(items):
            if row["event_type"] == "DATA_IMPORT" and item.get("direction") != "in":
                continue
            sku_id = str(item.get("sku_id") or "")
            try:
                cost = float(item.get("unit_cost"))
            except (TypeError, ValueError):
                continue
            if sku_id and math.isfinite(cost) and cost >= 0:
                costs.setdefault(sku_id, cost)
    return costs


def get_event_for_business(
    business_id: str,
    event_id: str,
    database_path: str = DATABASE_PATH,
) -> dict | None:
    initialize_pipeline(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM events WHERE business_id = ? AND event_id = ?",
            (business_id, event_id),
        ).fetchone()
    return _event_from_row(row) if row else None


def _restore_row(
    connection: sqlite3.Connection,
    table: str,
    key_columns: tuple[str, ...],
    key_values: tuple,
    row: dict | None,
) -> None:
    if row is None:
        where = " AND ".join(f"{column} = ?" for column in key_columns)
        connection.execute(
            f"DELETE FROM {table} WHERE {where}",
            key_values,
        )
        return
    columns = tuple(row.keys())
    placeholders = ", ".join("?" for _ in columns)
    updates = ", ".join(
        f"{column} = excluded.{column}" for column in columns if column not in key_columns
    )
    connection.execute(
        f"""
        INSERT INTO {table} ({", ".join(columns)})
        VALUES ({placeholders})
        ON CONFLICT ({", ".join(key_columns)}) DO UPDATE SET {updates}
        """,
        tuple(row[column] for column in columns),
    )


def _restore_projection(
    connection: sqlite3.Connection,
    event: dict,
    snapshot: dict,
    final_status: str = "UNDONE",
) -> None:
    business_id = event["business_id"]
    event_id = event["event_id"]
    for entry in snapshot["balances"]:
        sku_id, zone_id = entry["key"]
        row = _inventory_row(connection, business_id, sku_id, zone_id)
        if row is None or row["last_event_id"] != event_id:
            raise ValueError("Stock changed after this event; safe undo is no longer possible.")
    for entry in snapshot["batches"]:
        sku_id, batch_id, zone_id = entry["key"]
        row = _batch_row(connection, business_id, sku_id, batch_id, zone_id)
        if row is None or row["last_event_id"] != event_id:
            raise ValueError("Batch changed after this event; safe undo is no longer possible.")
    for entry in snapshot.get("lots", []):
        sku_id, batch_code, zone_id, rack_id, bin_code = entry["key"]
        row = _lot_row(
            connection,
            business_id,
            sku_id=sku_id,
            batch_code=batch_code,
            zone_id=zone_id,
            rack_id=rack_id,
            bin_code=bin_code,
        )
        if row is None or row["last_event_id"] != event_id:
            raise ValueError("Lot changed after this event; safe undo is no longer possible.")
    for entry in snapshot["zones"]:
        row = connection.execute(
            "SELECT * FROM warehouse_zone_states WHERE business_id = ? AND zone_id = ?",
            (business_id, entry["key"]),
        ).fetchone()
        if row is None or row["last_event_id"] != event_id:
            raise ValueError("Warehouse zone changed after this event; safe undo is no longer possible.")

    for entry in snapshot["balances"]:
        _restore_row(
            connection,
            "inventory_balances",
            ("business_id", "sku_id", "zone_id"),
            (business_id, *entry["key"]),
            entry["row"],
        )
    for entry in snapshot["batches"]:
        _restore_row(
            connection,
            "inventory_batches",
            ("business_id", "sku_id", "batch_id", "zone_id"),
            (business_id, *entry["key"]),
            entry["row"],
        )
    for entry in snapshot.get("lots", []):
        _restore_row(
            connection,
            "inventory_lots",
            ("business_id", "sku_id", "batch_code", "zone_id", "rack_id", "bin_code"),
            (business_id, *entry["key"]),
            entry["row"],
        )
    for entry in snapshot["zones"]:
        _restore_row(
            connection,
            "warehouse_zone_states",
            ("business_id", "zone_id"),
            (business_id, entry["key"]),
            entry["row"],
        )

    supplier_id = snapshot.get("supplier_id")
    if supplier_id:
        stats = connection.execute(
            "SELECT * FROM supplier_ledger_stats WHERE supplier_id = ?",
            (supplier_id,),
        ).fetchone()
        if stats and stats["last_event_id"] != event_id:
            raise ValueError("Supplier ledger changed after this event; safe undo is unavailable.")
        connection.execute("DELETE FROM supplier_rate_history WHERE event_id = ?", (event_id,))
        connection.execute("DELETE FROM purchase_history WHERE event_id = ?", (event_id,))
        supplier_before = snapshot.get("supplier")
        if supplier_before is None:
            connection.execute(
                "DELETE FROM supplier_ledger_stats WHERE supplier_id = ?",
                (supplier_id,),
            )
            connection.execute(
                "DELETE FROM suppliers WHERE supplier_id = ? AND NOT EXISTS "
                "(SELECT 1 FROM purchase_history WHERE supplier_id = ?)",
                (supplier_id, supplier_id),
            )
        else:
            _restore_row(
                connection,
                "suppliers",
                ("supplier_id",),
                (supplier_id,),
                supplier_before,
            )
            _restore_row(
                connection,
                "supplier_ledger_stats",
                ("supplier_id",),
                (supplier_id,),
                snapshot.get("supplier_stats"),
            )

    payload = event["payload"]
    _change_daily_summary(
        connection,
        business_id,
        datetime.fromisoformat(event["created_at"]).astimezone().date().isoformat(),
        event["event_type"],
        -1,
    )
    reversal_id = str(uuid.uuid4())
    _insert_event(
        connection,
        event_id=reversal_id,
        event_type="COMPENSATING_REVERSAL",
        payload={
            "original_event_id": event_id,
            "original_event_type": event["event_type"],
            "restored_skus": [
                item["sku_id"] for item in payload.get("normalized_items", [])
            ],
        },
        source="API",
        business_id=business_id,
        actor_user_id=None,
        idempotency_key=f"reversal:{event_id}",
        undo_expires_at=None,
    )
    connection.execute(
        "UPDATE events SET status = ? WHERE event_id = ?",
        (final_status, event_id),
    )


def _discard_unapplied_supplier(
    connection: sqlite3.Connection,
    event: dict,
    snapshot: dict,
) -> None:
    supplier_id = snapshot.get("supplier_id")
    if not supplier_id or snapshot.get("supplier") is not None:
        return
    connection.execute("DELETE FROM supplier_rate_history WHERE event_id = ?", (event["event_id"],))
    connection.execute("DELETE FROM purchase_history WHERE event_id = ?", (event["event_id"],))
    connection.execute("DELETE FROM supplier_ledger_stats WHERE supplier_id = ?", (supplier_id,))
    connection.execute(
        "DELETE FROM suppliers WHERE supplier_id = ? AND NOT EXISTS "
        "(SELECT 1 FROM purchase_history WHERE supplier_id = ?)",
        (supplier_id, supplier_id),
    )


def undo_event(
    business_id: str,
    event_id: str,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_pipeline(database_path)
    connection = _connect(database_path)
    try:
        row = connection.execute(
            "SELECT * FROM events WHERE business_id = ? AND event_id = ?",
            (business_id, event_id),
        ).fetchone()
        if row is None:
            raise LookupError("Event not found.")
        event = _event_from_row(row)
        event_date = datetime.fromisoformat(event["created_at"]).astimezone().date().isoformat()
        if _is_day_closed(connection, business_id, event_date):
            raise LedgerLockedError("This day's ledger is already locked.")
        if event["status"] not in {"APPLIED", "QUARANTINED", "PENDING_CONFIRMATION"}:
            raise ValueError("This event is no longer undoable.")
        undo_expiry = event["undo_expires_at"]
        if event["event_type"] == "DATA_IMPORT":
            batch = connection.execute(
                """
                SELECT undo_expires_at FROM import_batches
                WHERE business_id = ? AND event_id = ?
                """,
                (business_id, event_id),
            ).fetchone()
            undo_expiry = batch["undo_expires_at"] if batch else None
        if not undo_expiry or _now() > datetime.fromisoformat(undo_expiry):
            raise TimeoutError("The event undo period has expired.")
        snapshot_row = connection.execute(
            "SELECT snapshot_json FROM event_projection_snapshots WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if snapshot_row is None:
            raise ValueError("This event has no reversible projection snapshot.")
        snapshot = json.loads(snapshot_row["snapshot_json"])
        if snapshot.get("applied"):
            _restore_projection(connection, event, snapshot)
        else:
            _discard_unapplied_supplier(connection, event, snapshot)
            _change_daily_summary(
                connection,
                business_id,
                datetime.fromisoformat(event["created_at"]).astimezone().date().isoformat(),
                event["event_type"],
                -1,
            )
            connection.execute(
                "UPDATE events SET status = 'UNDONE' WHERE event_id = ?",
                (event_id,),
            )
            _insert_event(
                connection,
                event_id=str(uuid.uuid4()),
                event_type="COMPENSATING_REVERSAL",
                payload={"original_event_id": event_id},
                source="API",
                business_id=business_id,
                actor_user_id=None,
                idempotency_key=f"reversal:{event_id}",
                undo_expires_at=None,
            )
        if event["event_type"] == "DATA_IMPORT":
            connection.execute(
                """
                UPDATE import_batches
                SET status = 'UNDONE'
                WHERE business_id = ? AND event_id = ?
                """,
                (business_id, event_id),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    delta = {
        "event_id": event_id,
        "affected_zones": [],
        "affected_skus": [],
        "tts_message": "Inventory action undone.",
        "color_state": "GREEN",
        "undo_available": False,
    }
    _publish_delta(business_id, delta)
    return {"status": "undone", **delta}


def confirm_event(
    business_id: str,
    event_id: str,
    confirmed: bool,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_pipeline(database_path)
    connection = _connect(database_path)
    try:
        row = connection.execute(
            "SELECT * FROM events WHERE business_id = ? AND event_id = ?",
            (business_id, event_id),
        ).fetchone()
        if row is None:
            raise LookupError("Event not found.")
        event = _event_from_row(row)
        if event["status"] != "PENDING_CONFIRMATION":
            raise ValueError("This event is not waiting for confirmation.")
        snapshot_row = connection.execute(
            "SELECT snapshot_json FROM event_projection_snapshots WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if snapshot_row is None:
            raise ValueError("This event has no projection snapshot.")
        snapshot = json.loads(snapshot_row["snapshot_json"])
        payload = event["payload"]
        if confirmed:
            if not snapshot.get("applied"):
                new_snapshot = _snapshot(
                    connection,
                    business_id,
                    payload.get("normalized_items", []),
                    datetime.now().astimezone().date().isoformat(),
                    None,
                    payload.get("supplier_id"),
                    True,
                )
                _save_snapshot(connection, event_id, new_snapshot)
                event["status"] = "APPLIED"
                _apply_event(connection, event, count_operation=False)
            if payload.get("supplier_id"):
                connection.execute(
                    "UPDATE suppliers SET needs_confirmation = 0 WHERE supplier_id = ?",
                    (payload["supplier_id"],),
                )
            connection.execute(
                "UPDATE events SET status = 'APPLIED' WHERE event_id = ?",
                (event_id,),
            )
            status = "confirmed"
        else:
            if snapshot.get("applied"):
                _restore_projection(connection, event, snapshot, final_status="REJECTED")
            else:
                _discard_unapplied_supplier(connection, event, snapshot)
                _change_daily_summary(
                    connection,
                    business_id,
                    datetime.fromisoformat(event["created_at"]).astimezone().date().isoformat(),
                    event["event_type"],
                    -1,
                )
                connection.execute(
                    "UPDATE events SET status = 'REJECTED' WHERE event_id = ?",
                    (event_id,),
                )
                _insert_event(
                    connection,
                    event_id=str(uuid.uuid4()),
                    event_type="COMPENSATING_REVERSAL",
                    payload={"original_event_id": event_id, "rejected": True},
                    source="API",
                    business_id=business_id,
                    actor_user_id=None,
                    idempotency_key=f"reversal:{event_id}",
                    undo_expires_at=None,
                )
            status = "rejected"
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    delta = {
        "event_id": event_id,
        "status": status,
        "tts_message": "Event confirmed." if confirmed else "Event rejected.",
    }
    _publish_delta(business_id, delta)
    return delta


def get_business_state(
    business_id: str,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_pipeline(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        balances = connection.execute(
            """
            SELECT * FROM inventory_balances
            WHERE business_id = ? ORDER BY zone_id, sku_id
            """,
            (business_id,),
        ).fetchall()
        zones = connection.execute(
            """
            SELECT * FROM warehouse_zone_states
            WHERE business_id = ? ORDER BY zone_id
            """,
            (business_id,),
        ).fetchall()
        operations = connection.execute(
            """
            SELECT * FROM daily_operations_summary
            WHERE business_id = ? AND operation_date = ?
            """,
            (business_id, datetime.now().astimezone().date().isoformat()),
        ).fetchone()
        closure = connection.execute(
            """
            SELECT operation_date, closed_by_user_id, closed_at, snapshot_json
            FROM daily_ledger_closures
            WHERE business_id = ? AND operation_date = ?
            """,
            (business_id, datetime.now().astimezone().date().isoformat()),
        ).fetchone()
        suppliers = connection.execute(
            """
            SELECT s.supplier_id, s.supplier_name, s.needs_confirmation,
                   COALESCE(l.total_bills, 0) AS total_bills,
                   l.last_rate_map_json, l.last_seen_at
            FROM suppliers s
            LEFT JOIN supplier_ledger_stats l ON l.supplier_id = s.supplier_id
            WHERE s.business_id = ? ORDER BY s.supplier_name
            """,
            (business_id,),
        ).fetchall()
    return {
        "balances": [dict(row) for row in balances],
        "zones": [dict(row) for row in zones],
        "operations": dict(operations) if operations else {
            "business_id": business_id,
            "operation_date": datetime.now().astimezone().date().isoformat(),
            "trucks_out": 0,
            "scans_in": 0,
            "scans_out": 0,
            "bills_captured": 0,
            "fake_flags": 0,
        },
        "suppliers": [dict(row) for row in suppliers],
        "daily_closure": (
            {
                **{key: closure[key] for key in ("operation_date", "closed_by_user_id", "closed_at")},
                "snapshot": json.loads(closure["snapshot_json"]),
            }
            if closure
            else None
        ),
    }


def close_daily_ledger(
    business_id: str,
    actor_user_id: str,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_pipeline(database_path)
    operation_date = datetime.now().astimezone().date().isoformat()
    local_timezone = datetime.now().astimezone().tzinfo
    local_start = datetime.fromisoformat(f"{operation_date}T00:00:00").replace(
        tzinfo=local_timezone
    )
    local_end = local_start + timedelta(days=1)
    start_utc = local_start.astimezone(timezone.utc).isoformat()
    end_utc = local_end.astimezone(timezone.utc).isoformat()
    connection = _connect(database_path)
    try:
        existing = connection.execute(
            """
            SELECT operation_date, closed_by_user_id, closed_at, snapshot_json
            FROM daily_ledger_closures
            WHERE business_id = ? AND operation_date = ?
            """,
            (business_id, operation_date),
        ).fetchone()
        if existing:
            snapshot = json.loads(existing["snapshot_json"])
            connection.commit()
            return {
                "status": "closed",
                "duplicate": True,
                "operation_date": existing["operation_date"],
                "closed_by_user_id": existing["closed_by_user_id"],
                "closed_at": existing["closed_at"],
                "snapshot": snapshot,
            }

        pending_count = connection.execute(
            """
            SELECT COUNT(*) FROM events
            WHERE business_id = ? AND status = 'PENDING_CONFIRMATION'
              AND created_at >= ? AND created_at < ?
            """,
            (business_id, start_utc, end_utc),
        ).fetchone()[0]
        if pending_count:
            raise ValueError("Resolve pending event confirmations before closing today's ledger.")

        operations_row = connection.execute(
            """
            SELECT * FROM daily_operations_summary
            WHERE business_id = ? AND operation_date = ?
            """,
            (business_id, operation_date),
        ).fetchone()
        operations = dict(operations_row) if operations_row else {
            "business_id": business_id,
            "operation_date": operation_date,
            "trucks_out": 0,
            "scans_in": 0,
            "scans_out": 0,
            "bills_captured": 0,
            "fake_flags": 0,
        }
        balances = [
            dict(row) for row in connection.execute(
                """
                SELECT * FROM inventory_balances
                WHERE business_id = ? ORDER BY zone_id, sku_id
                """,
                (business_id,),
            ).fetchall()
        ]
        zones = [
            dict(row) for row in connection.execute(
                """
                SELECT * FROM warehouse_zone_states
                WHERE business_id = ? ORDER BY zone_id
                """,
                (business_id,),
            ).fetchall()
        ]
        latest_event = connection.execute(
            """
            SELECT event_id FROM events
            WHERE business_id = ? AND created_at >= ? AND created_at < ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (business_id, start_utc, end_utc),
        ).fetchone()
        event_count = connection.execute(
            """
            SELECT COUNT(*) FROM events
            WHERE business_id = ? AND created_at >= ? AND created_at < ?
            """,
            (business_id, start_utc, end_utc),
        ).fetchone()[0]
        closed_at = _iso()
        snapshot = {
            "operation_date": operation_date,
            "operations": operations,
            "balances": balances,
            "zones": zones,
            "event_count": event_count,
            "latest_event_id": latest_event["event_id"] if latest_event else None,
        }
        connection.execute(
            """
            INSERT INTO daily_ledger_closures
                (business_id, operation_date, closed_by_user_id, closed_at, snapshot_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                business_id,
                operation_date,
                actor_user_id,
                closed_at,
                json.dumps(snapshot, separators=(",", ":"), sort_keys=True),
            ),
        )
        connection.commit()
        return {
            "status": "closed",
            "duplicate": False,
            "operation_date": operation_date,
            "closed_by_user_id": actor_user_id,
            "closed_at": closed_at,
            "snapshot": snapshot,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
