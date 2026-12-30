"""Unified real business alerts engine + custom user alerts (voice/text)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone

import event_ledger
import expiry_engine


def initialize_alerts(database_path: str = event_ledger.DATABASE_PATH) -> None:
    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS custom_alerts (
                alert_id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL,
                title TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                alert_type TEXT NOT NULL DEFAULT 'custom',
                severity TEXT NOT NULL DEFAULT 'warning',
                source TEXT NOT NULL DEFAULT 'TEXT',
                resolved INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )


def create_custom_alert(
    business_id: str,
    *,
    title: str,
    detail: str = "",
    alert_type: str = "custom",
    severity: str = "warning",
    source: str = "TEXT",
    database_path: str = event_ledger.DATABASE_PATH,
) -> dict:
    initialize_alerts(database_path)
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Alert title is required.")
    if severity not in {"critical", "warning", "low"}:
        severity = "warning"
    alert_id = f"CAL-{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO custom_alerts
                (alert_id, business_id, title, detail, alert_type, severity, source, resolved, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (alert_id, business_id, clean_title, detail.strip(), alert_type, severity, source, now),
        )
    return {
        "id": alert_id,
        "type": alert_type,
        "severity": severity,
        "title": clean_title,
        "detail": detail.strip(),
        "tag": "Custom" if alert_type == "custom" else alert_type.replace("_", " ").title(),
        "source": source,
        "timestamp": now,
        "can_delete": True,
    }


def delete_custom_alert(
    business_id: str,
    alert_id: str,
    database_path: str = event_ledger.DATABASE_PATH,
) -> dict:
    initialize_alerts(database_path)
    with closing(sqlite3.connect(database_path)) as conn, conn:
        cur = conn.execute(
            "DELETE FROM custom_alerts WHERE business_id = ? AND alert_id = ?",
            (business_id, alert_id),
        )
        if cur.rowcount != 1:
            raise LookupError("Alert not found.")
    return {"deleted": True, "alert_id": alert_id}


def get_live_alerts(business_id: str, database_path: str = event_ledger.DATABASE_PATH) -> dict:
    """Return ONLY real alerts derived from this business's SQLite data (zero mock/CSV noise)."""
    initialize_alerts(database_path)
    alerts: list[dict] = []
    late_trucks: list[dict] = []
    now = datetime.now(timezone.utc)

    with closing(sqlite3.connect(database_path)) as conn:
        conn.row_factory = sqlite3.Row

        # 1. Real Expiry Alerts from inventory_lots
        lot_rows = conn.execute(
            """
            SELECT * FROM inventory_lots
            WHERE business_id = ? AND (qty_remaining > 0 OR quarantined_qty > 0)
            """,
            (business_id,),
        ).fetchall()
        for row in lot_rows:
            lot = dict(row)
            state = expiry_engine.classify_expiry(lot)
            days = state["days_to_expiry"]
            if days is not None and days <= 7:
                sev = "critical" if days <= 1 else "warning"
                label = f"Expired {abs(days)}d ago" if days < 0 else "Expires today" if days == 0 else f"Expires in {days}d"
                alerts.append({
                    "id": f"EXP-{lot['lot_id']}",
                    "type": "expiry",
                    "severity": sev,
                    "title": f"{lot['sku_id']} · Batch {lot['batch_code']}",
                    "detail": f"{label} ({lot.get('expiry_date')}). {float(lot['qty_remaining']):g} units in {lot['zone_id']}.",
                    "tag": "Expiry",
                    "timestamp": lot.get("expiry_date") or "",
                })

        # 2. Real Inventory Full / Low Stock Alerts
        zone_rows = conn.execute(
            """
            SELECT zone_id, occupancy_ratio, capacity_qty, color_state, updated_at
            FROM warehouse_zone_states
            WHERE business_id = ?
            """,
            (business_id,),
        ).fetchall()
        for z in zone_rows:
            ratio = float(z["occupancy_ratio"] or 0)
            if ratio >= 0.8:
                alerts.append({
                    "id": f"FULL-{z['zone_id']}",
                    "type": "capacity",
                    "severity": "critical" if ratio >= 0.95 else "warning",
                    "title": f"Inventory Full: {z['zone_id']}",
                    "detail": f"Zone is {ratio * 100:.0f}% full (capacity {float(z['capacity_qty'] or 1000):g} units).",
                    "tag": "Full",
                    "timestamp": z["updated_at"] or "",
                })

        bal_rows = conn.execute(
            """
            SELECT sku_id, zone_id, available_qty, updated_at
            FROM inventory_balances
            WHERE business_id = ?
            """,
            (business_id,),
        ).fetchall()
        for b in bal_rows:
            qty = float(b["available_qty"] or 0)
            if qty <= 5:
                alerts.append({
                    "id": f"LOW-{b['sku_id']}-{b['zone_id']}",
                    "type": "stock",
                    "severity": "critical" if qty <= 0 else "warning",
                    "title": f"Low Stock: {b['sku_id']}",
                    "detail": f"Only {qty:g} unit(s) left in {b['zone_id']}.",
                    "tag": "Out of Stock" if qty <= 0 else "Low Stock",
                    "timestamp": b["updated_at"] or "",
                })

        # 3. Real Late / Active Truck Alerts from dispatch_orders
        has_orders = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dispatch_orders'"
        ).fetchone()
        if has_orders:
            orders = conn.execute(
                """
                SELECT * FROM dispatch_orders
                WHERE business_id = ? AND status != 'DELIVERED'
                ORDER BY created_at DESC LIMIT 30
                """,
                (business_id,),
            ).fetchall()
            for o in orders:
                eta_obj = json.loads(o["eta_json"] or "{}")
                routes = json.loads(o["route_json"] or "[]")
                trucks_obj = json.loads(o["assigned_trucks_json"] or "{}")
                godowns = json.loads(o["allocated_godowns_json"] or "[]")
                slip = json.loads(o["loading_slip_json"] or "{}")
                items = []
                for pl in slip.get("godown_picklists", []):
                    items.extend(pl.get("batches", []))
                eta_iso = eta_obj.get("estimated_arrival_iso")
                is_late = False
                if eta_iso:
                    try:
                        eta_dt = datetime.fromisoformat(eta_iso.replace("Z", "+00:00"))
                        is_late = now > eta_dt and o["status"] != "DELIVERED"
                    except Exception:
                        is_late = False
                truck_entry = {
                    "order_id": o["order_id"],
                    "customer_name": o["customer_name"],
                    "delivery_address": o["delivery_address"],
                    "delivery_lat": o["delivery_lat"],
                    "delivery_lng": o["delivery_lng"],
                    "status": o["status"],
                    "is_late": is_late,
                    "eta": eta_obj,
                    "routes": routes,
                    "trucks": trucks_obj.get("trucks", []),
                    "godowns": godowns,
                    "items": items,
                    "created_at": o["created_at"],
                }
                if is_late or o["status"] in {"DISPATCHED", "PARTIAL_DISPATCH", "OUT_FOR_DELIVERY"}:
                    late_trucks.append(truck_entry)
                if is_late or o["status"] == "OUT_FOR_DELIVERY":
                    item_summary = ", ".join(f"{it.get('qty_allocated', 0):g} {it.get('sku_id')}" for it in items[:3]) or "Order items"
                    alerts.append({
                        "id": f"TRK-{o['order_id']}",
                        "order_id": o["order_id"],
                        "type": "fleet",
                        "severity": "critical" if is_late else "low",
                        "title": f"{'Late Truck' if is_late else 'Out for Delivery'}: {o['customer_name']}",
                        "detail": f"{item_summary} → {o['delivery_address']} · ETA {eta_obj.get('formatted', '—')}",
                        "tag": "Late Truck" if is_late else "Out for Delivery",
                        "status": o["status"],
                        "order": truck_entry,
                        "timestamp": o["created_at"],
                    })

        # 4. Custom User Alerts (Voice / Text)
        custom_rows = conn.execute(
            """
            SELECT * FROM custom_alerts
            WHERE business_id = ? AND resolved = 0
            ORDER BY created_at DESC
            """,
            (business_id,),
        ).fetchall()
        for c in custom_rows:
            alerts.append({
                "id": c["alert_id"],
                "type": c["alert_type"],
                "severity": c["severity"],
                "title": c["title"],
                "detail": c["detail"],
                "tag": "Custom",
                "source": c["source"],
                "timestamp": c["created_at"],
                "can_delete": True,
            })

    severity_rank = {"critical": 0, "warning": 1, "low": 2}
    alerts.sort(key=lambda a: (severity_rank.get(a.get("severity"), 3), a.get("timestamp", "")))
    return {
        "alerts": alerts,
        "late_trucks": late_trucks,
        "late_count": sum(1 for t in late_trucks if t["is_late"]),
        "active_delivery_count": len(late_trucks),
    }
