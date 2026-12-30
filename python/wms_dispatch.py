"""Smart Bill Out / WMS Dispatch Engine: FEFO + Proximity + Truck Load Planning + Route & ETA."""

from __future__ import annotations

import json
import math
import sqlite3
import urllib.request
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone

import event_ledger
import expiry_engine


CITY_COORDS: dict[str, tuple[float, float]] = {
    "mumbai": (19.0760, 72.8777),
    "navi mumbai": (19.0330, 73.0297),
    "pune": (18.5204, 73.8567),
    "delhi": (28.7041, 77.1025),
    "new delhi": (28.6139, 77.2090),
    "noida": (28.5355, 77.3910),
    "gurgaon": (28.4595, 77.0266),
    "gurugram": (28.4595, 77.0266),
    "jaipur": (26.9124, 75.7873),
    "jodhpur": (26.2389, 73.0243),
    "kota": (25.2138, 75.8648),
    "udaipur": (24.5854, 73.7125),
    "bikaner": (28.0229, 73.3119),
    "ahmedabad": (23.0225, 72.5714),
    "surat": (21.1702, 72.8311),
    "indore": (22.7196, 75.8577),
    "bhopal": (23.2599, 77.4126),
    "lucknow": (26.8467, 80.9462),
    "kanpur": (26.4499, 80.3319),
    "bangalore": (12.9716, 77.5946),
    "bengaluru": (12.9716, 77.5946),
    "chennai": (13.0827, 80.2707),
    "hyderabad": (17.3850, 78.4867),
    "kolkata": (22.5726, 88.3639),
    "nagpur": (21.1458, 79.0882),
    "nashik": (19.9975, 73.7898),
}

DEFAULT_GODOWNS = (
    ("WH_1", "Mumbai Central Godown", "Mumbai", 19.0760, 72.8777),
    ("WH_2", "Delhi NCR Hub", "Delhi", 28.7041, 77.1025),
    ("WH_3", "Bangalore Hub", "Bangalore", 12.9716, 77.5946),
    ("WH_4", "Chennai Port Godown", "Chennai", 13.0827, 80.2707),
    ("WH_5", "Kolkata East Godown", "Kolkata", 22.5726, 88.3639),
)

DEFAULT_TRUCKS = (
    ("TRK-101", "MH-12-PQ-4410", "Rajesh Kumar", "+91-9820111223", 10.0, 32.0, 48.0, 19.0760, 72.8777),
    ("TRK-102", "MH-12-PQ-4428", "Suresh Yadav", "+91-9820111224", 10.0, 32.0, 48.0, 19.1200, 72.9050),
    ("TRK-103", "DL-01-GB-8832", "Vikram Singh", "+91-9811223344", 16.0, 50.0, 45.0, 28.7041, 77.1025),
    ("TRK-104", "RJ-14-GC-2190", "Mahesh Sharma", "+91-9414002211", 7.0, 24.0, 52.0, 26.9124, 75.7873),
    ("TRK-105", "KA-01-AK-7715", "Anil Nair", "+91-9900112233", 5.0, 18.0, 55.0, 12.9716, 77.5946),
)

ROAD_TORTUOSITY = 1.22


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1 - a))), 2)


def resolve_coords(address: str = "", lat: float | None = None, lng: float | None = None) -> tuple[float, float]:
    if lat is not None and lng is not None:
        return float(lat), float(lng)
    low = (address or "").casefold()
    for city, coords in CITY_COORDS.items():
        if city in low:
            return coords
    # Default to Jaipur center when no city match
    return (26.9124, 75.7873)


def initialize_wms(database_path: str = event_ledger.DATABASE_PATH) -> None:
    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS godowns (
                id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL,
                zone_id TEXT NOT NULL,
                name TEXT NOT NULL,
                city TEXT NOT NULL DEFAULT '',
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS trucks (
                truck_id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL,
                vehicle_number TEXT NOT NULL,
                driver_name TEXT NOT NULL,
                driver_phone TEXT NOT NULL DEFAULT '',
                capacity_tons REAL NOT NULL,
                volume_cbm REAL NOT NULL DEFAULT 25.0,
                avg_speed_kmph REAL NOT NULL DEFAULT 48.0,
                status TEXT NOT NULL DEFAULT 'Available'
                    CHECK (status IN ('Available', 'On-Trip', 'Maintenance')),
                current_lat REAL NOT NULL,
                current_lng REAL NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS dispatch_orders (
                order_id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                delivery_address TEXT NOT NULL,
                delivery_lat REAL NOT NULL,
                delivery_lng REAL NOT NULL,
                strategy TEXT NOT NULL DEFAULT 'balanced',
                total_weight_tons REAL NOT NULL,
                total_volume_cbm REAL NOT NULL,
                fefo_compliant INTEGER NOT NULL DEFAULT 1,
                allocated_godowns_json TEXT NOT NULL,
                assigned_trucks_json TEXT NOT NULL,
                route_json TEXT NOT NULL,
                eta_json TEXT NOT NULL,
                loading_slip_json TEXT NOT NULL,
                warnings_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'PLANNED',
                event_id TEXT,
                created_at TEXT NOT NULL
            );
            """
        )


def ensure_business_wms_seed(business_id: str, database_path: str = event_ledger.DATABASE_PATH) -> None:
    initialize_wms(database_path)
    now = _now_iso()
    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        existing_g = conn.execute(
            "SELECT COUNT(*) FROM godowns WHERE business_id = ?", (business_id,)
        ).fetchone()[0]
        if existing_g == 0:
            for zone_id, name, city, lat, lng in DEFAULT_GODOWNS:
                conn.execute(
                    """
                    INSERT INTO godowns (id, business_id, zone_id, name, city, latitude, longitude, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (f"{business_id[:8]}-{zone_id}", business_id, zone_id, name, city, lat, lng, now),
                )
        # Sync user-added shops/godowns if the shops table exists
        has_shops = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='shops'"
        ).fetchone()
        if has_shops:
            shops = conn.execute(
                "SELECT shop_id, name, city, zone_id FROM shops WHERE business_id = ?",
                (business_id,),
            ).fetchall()
            for s in shops:
                gid = f"SHOP-{s['shop_id']}"
                exists = conn.execute(
                    "SELECT 1 FROM godowns WHERE id = ?", (gid,)
                ).fetchone()
                if not exists:
                    lat, lng = resolve_coords(s["city"] or s["name"])
                    conn.execute(
                        """
                        INSERT INTO godowns (id, business_id, zone_id, name, city, latitude, longitude, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            gid,
                            business_id,
                            s["zone_id"] or gid[:12],
                            s["name"],
                            s["city"] or "",
                            lat,
                            lng,
                            now,
                        ),
                    )
        existing_t = conn.execute(
            "SELECT COUNT(*) FROM trucks WHERE business_id = ?", (business_id,)
        ).fetchone()[0]
        if existing_t == 0:
            for tid, veh, driver, phone, cap, vol, speed, lat, lng in DEFAULT_TRUCKS:
                conn.execute(
                    """
                    INSERT INTO trucks
                        (truck_id, business_id, vehicle_number, driver_name, driver_phone,
                         capacity_tons, volume_cbm, avg_speed_kmph, status, current_lat, current_lng, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Available', ?, ?, ?)
                    """,
                    (f"{business_id[:6].upper()}-{tid}", business_id, veh, driver, phone, cap, vol, speed, lat, lng, now),
                )


def list_godowns(business_id: str, database_path: str = event_ledger.DATABASE_PATH) -> list[dict]:
    ensure_business_wms_seed(business_id, database_path)
    with closing(sqlite3.connect(database_path)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM godowns WHERE business_id = ? ORDER BY created_at ASC",
            (business_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def list_trucks(business_id: str, database_path: str = event_ledger.DATABASE_PATH) -> list[dict]:
    ensure_business_wms_seed(business_id, database_path)
    with closing(sqlite3.connect(database_path)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM trucks WHERE business_id = ? ORDER BY capacity_tons DESC, truck_id ASC",
            (business_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def add_truck(
    business_id: str,
    *,
    vehicle_number: str,
    driver_name: str,
    driver_phone: str = "",
    capacity_tons: float = 10.0,
    volume_cbm: float = 32.0,
    avg_speed_kmph: float = 48.0,
    current_lat: float = 26.9124,
    current_lng: float = 75.7873,
    database_path: str = event_ledger.DATABASE_PATH,
) -> dict:
    ensure_business_wms_seed(business_id, database_path)
    truck_id = f"TRK-{uuid.uuid4().hex[:6].upper()}"
    now = _now_iso()
    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            INSERT INTO trucks
                (truck_id, business_id, vehicle_number, driver_name, driver_phone,
                 capacity_tons, volume_cbm, avg_speed_kmph, status, current_lat, current_lng, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Available', ?, ?, ?)
            """,
            (
                truck_id, business_id, vehicle_number.strip().upper(),
                driver_name.strip(), driver_phone.strip(),
                float(capacity_tons), float(volume_cbm), float(avg_speed_kmph),
                float(current_lat), float(current_lng), now,
            ),
        )
        row = conn.execute("SELECT * FROM trucks WHERE truck_id = ?", (truck_id,)).fetchone()
    return dict(row)


def update_truck_status(
    business_id: str,
    truck_id: str,
    status: str,
    database_path: str = event_ledger.DATABASE_PATH,
) -> dict:
    if status not in {"Available", "On-Trip", "Maintenance"}:
        raise ValueError("status must be Available, On-Trip, or Maintenance.")
    ensure_business_wms_seed(business_id, database_path)
    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(
            "UPDATE trucks SET status = ? WHERE business_id = ? AND truck_id = ?",
            (status, business_id, truck_id),
        )
        if cur.rowcount != 1:
            raise LookupError("Truck not found.")
        row = conn.execute("SELECT * FROM trucks WHERE truck_id = ?", (truck_id,)).fetchone()
    return dict(row)


def list_dispatch_orders(
    business_id: str,
    limit: int = 20,
    database_path: str = event_ledger.DATABASE_PATH,
) -> list[dict]:
    initialize_wms(database_path)
    with closing(sqlite3.connect(database_path)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT * FROM dispatch_orders
            WHERE business_id = ?
            ORDER BY created_at DESC LIMIT ?
            """,
            (business_id, limit),
        ).fetchall()
    output = []
    for r in rows:
        item = dict(r)
        for key in ("allocated_godowns", "assigned_trucks", "route", "eta", "loading_slip", "warnings"):
            item[key] = json.loads(item.pop(f"{key}_json", "[]"))
        item["fefo_compliant"] = bool(item["fefo_compliant"])
        output.append(item)
    return output


def allocate_trucks(total_weight_tons: float, total_volume_cbm: float, available_trucks: list[dict]) -> dict:
    """Assign optimal trucks from available fleet to cover total weight and volume."""
    if total_weight_tons <= 0:
        return {"trucks": [], "total_capacity_tons": 0.0, "unassigned_tons": 0.0, "summary": "0 Tons — no truck needed."}
    pool = sorted(
        [t for t in available_trucks if t["status"] == "Available"],
        key=lambda t: float(t["capacity_tons"]),
        reverse=True,
    )
    remaining_w = float(total_weight_tons)
    remaining_v = float(total_volume_cbm)
    assigned = []
    used_ids = set()

    while remaining_w > 1e-6 or remaining_v > 1e-6:
        candidates = [t for t in pool if t["truck_id"] not in used_ids]
        if not candidates:
            break
        # Pick smallest single truck that finishes the rest; otherwise pick largest available
        fit_all = [
            t for t in candidates
            if float(t["capacity_tons"]) >= remaining_w and float(t["volume_cbm"]) >= remaining_v
        ]
        chosen = min(fit_all, key=lambda t: float(t["capacity_tons"])) if fit_all else candidates[0]
        used_ids.add(chosen["truck_id"])
        cap_w = float(chosen["capacity_tons"])
        cap_v = float(chosen["volume_cbm"])
        loaded_w = round(min(remaining_w, cap_w), 2)
        loaded_v = round(min(remaining_v, cap_v), 2)
        assigned.append({
            "truck_id": chosen["truck_id"],
            "vehicle_number": chosen["vehicle_number"],
            "driver_name": chosen["driver_name"],
            "driver_phone": chosen["driver_phone"],
            "capacity_tons": cap_w,
            "volume_cbm": cap_v,
            "avg_speed_kmph": float(chosen["avg_speed_kmph"]),
            "loaded_tons": loaded_w,
            "loaded_cbm": loaded_v,
            "utilization_pct": round(min(100.0, (loaded_w / max(cap_w, 0.01)) * 100.0), 1),
        })
        remaining_w = max(0.0, remaining_w - cap_w)
        remaining_v = max(0.0, remaining_v - cap_v)

    total_cap = round(sum(t["capacity_tons"] for t in assigned), 2)
    caps_desc = ", ".join(f"{t['capacity_tons']:g}T" for t in assigned)
    summary = (
        f"Total weight: {total_weight_tons:.2f} Tons → Assign {len(assigned)} Truck(s) ({caps_desc})"
        if assigned
        else f"Total weight: {total_weight_tons:.2f} Tons → No available trucks!"
    )
    if remaining_w > 1e-3:
        summary += f" (Short by {remaining_w:.2f} Tons — add more trucks or split later.)"
    return {
        "trucks": assigned,
        "total_capacity_tons": total_cap,
        "unassigned_tons": round(remaining_w, 2),
        "summary": summary,
    }


def _curved_polyline(lat1: float, lng1: float, lat2: float, lng2: float, steps: int = 10) -> list[list[float]]:
    points = []
    dx = lng2 - lng1
    dy = lat2 - lat1
    for i in range(steps + 1):
        t = i / steps
        # Slight realistic highway curve offset
        curve = math.sin(t * math.pi) * 0.08
        points.append([
            round(lat1 + dy * t + (-dx * curve), 5),
            round(lng1 + dx * t + (dy * curve), 5),
        ])
    return points


def _fetch_osrm_route(lat1: float, lng1: float, lat2: float, lng2: float) -> tuple[float, float, list[list[float]]] | None:
    url = (
        f"https://router.project-osrm.org/route/v1/driving/"
        f"{lng1:.5f},{lat1:.5f};{lng2:.5f},{lat2:.5f}?overview=simplified&geometries=geojson"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SanchayWMS/2.0"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("code") == "Ok" and data.get("routes"):
            route = data["routes"][0]
            dist_km = round(float(route["distance"]) / 1000.0, 2)
            dur_hrs = float(route["duration"]) / 3600.0
            coords = [[round(lat, 5), round(lng, 5)] for lng, lat in route["geometry"]["coordinates"]]
            return dist_km, dur_hrs, coords
    except Exception:
        return None
    return None


def compute_route_and_eta(
    godown: dict,
    dest_lat: float,
    dest_lng: float,
    *,
    total_weight_tons: float,
    avg_speed_kmph: float = 48.0,
    try_live_osrm: bool = True,
) -> tuple[dict, dict]:
    """Calculate route geometry, traffic/no-entry/toll factors, ETA breakdown, and driver link."""
    lat1, lng1 = float(godown["latitude"]), float(godown["longitude"])
    live = _fetch_osrm_route(lat1, lng1, dest_lat, dest_lng) if try_live_osrm else None
    if live:
        distance_km, base_drive_hours, polyline = live
        source = "OSRM_LIVE"
    else:
        straight = _haversine_km(lat1, lng1, dest_lat, dest_lng)
        distance_km = round(max(1.0, straight * ROAD_TORTUOSITY), 2)
        base_drive_hours = distance_km / max(25.0, avg_speed_kmph)
        polyline = _curved_polyline(lat1, lng1, dest_lat, dest_lng)
        source = "ESTIMATED_ROAD"

    # Indian IST time-of-day heuristics
    now_ist = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    hour_ist = now_ist.hour + now_ist.minute / 60.0
    is_peak = (8.5 <= hour_ist <= 11.0) or (17.5 <= hour_ist <= 21.0)
    traffic_multiplier = 1.22 if is_peak else 1.06
    travel_hours = round(base_drive_hours * traffic_multiplier, 2)

    # Heavy vehicle city no-entry restriction check (>7.5T daytime ban in Indian metros)
    heavy_vehicle = total_weight_tons > 7.5
    no_entry_warning = None
    if heavy_vehicle and 8.0 <= hour_ist <= 21.0:
        no_entry_warning = (
            "Heavy-vehicle city no-entry active (08:00–21:00 IST). Schedule urban entry after 9:00 PM."
        )

    # Toll estimate (INR/km)
    toll_rate = 2.4 if heavy_vehicle else 1.5
    toll_estimate_inr = round(distance_km * toll_rate)

    # Loading + unloading time (1.0 hr base + 0.08 hr/ton)
    loading_unloading_hours = round(1.0 + max(0.0, total_weight_tons) * 0.08, 2)

    # Mandatory driver rest hours: 0.75h break every 4.5h driving + 8h rest per 10h driving
    short_breaks = int(travel_hours // 4.5) * 0.75
    overnight_rests = int(travel_hours // 10.0) * 8.0
    driver_rest_hours = round(short_breaks + overnight_rests, 2)

    total_hours = round(travel_hours + loading_unloading_hours + driver_rest_hours, 2)
    days = int(total_hours // 24)
    rem_hours = int(round(total_hours - days * 24))
    if rem_hours == 24:
        days += 1
        rem_hours = 0
    eta_text = (
        f"{days} day{'s' if days != 1 else ''}, {rem_hours} hour{'s' if rem_hours != 1 else ''}"
        if days > 0
        else f"{max(1, rem_hours)} hour{'s' if rem_hours != 1 else ''}"
    )
    arrival_iso = (datetime.now(timezone.utc) + timedelta(hours=total_hours)).isoformat()

    google_maps_url = (
        f"https://www.google.com/maps/dir/?api=1&origin={lat1:.5f},{lng1:.5f}"
        f"&destination={dest_lat:.5f},{dest_lng:.5f}&travelmode=driving"
    )
    osm_url = (
        f"https://www.openstreetmap.org/directions?engine=fossgis_osrm_car&route="
        f"{lat1:.5f}%2C{lng1:.5f}%3B{dest_lat:.5f}%2C{dest_lng:.5f}"
    )

    route = {
        "godown_id": godown["id"],
        "godown_name": godown["name"],
        "zone_id": godown["zone_id"],
        "origin": [lat1, lng1],
        "destination": [dest_lat, dest_lng],
        "distance_km": distance_km,
        "source": source,
        "traffic_level": "HIGH" if is_peak else "MODERATE",
        "traffic_multiplier": traffic_multiplier,
        "toll_estimate_inr": toll_estimate_inr,
        "no_entry_warning": no_entry_warning,
        "polyline": polyline,
        "google_maps_url": google_maps_url,
        "osm_url": osm_url,
    }
    eta = {
        "travel_hours": travel_hours,
        "loading_unloading_hours": loading_unloading_hours,
        "driver_rest_hours": driver_rest_hours,
        "total_hours": total_hours,
        "formatted": eta_text,
        "estimated_arrival_iso": arrival_iso,
    }
    return route, eta


def _godown_for_zone(godowns: list[dict], zone_id: str) -> dict:
    clean = str(zone_id or "").strip().upper()
    for g in godowns:
        if g["zone_id"].upper() == clean or g["id"].upper() == clean:
            return g
    # Fuzzy match numeric/base zone like "WH_1_BAY_1" -> "WH_1"
    for g in godowns:
        if clean.startswith(g["zone_id"].upper()):
            return g
    return godowns[0]


def plan_bill_out(
    business_id: str,
    *,
    customer_name: str,
    delivery_address: str,
    items: list[dict],
    delivery_lat: float | None = None,
    delivery_lng: float | None = None,
    strategy: str = "balanced",
    reference_date: str | None = None,
    try_live_osrm: bool = True,
    database_path: str = event_ledger.DATABASE_PATH,
) -> dict:
    """Compute smart multi-godown FEFO + Proximity selection, truck load plan, routes, ETA, and loading slip."""
    ensure_business_wms_seed(business_id, database_path)
    godowns = list_godowns(business_id, database_path)
    trucks = list_trucks(business_id, database_path)
    dest_lat, dest_lng = resolve_coords(delivery_address, delivery_lat, delivery_lng)

    ref_date = (
        expiry_engine._parse_date(reference_date) if reference_date else None
    ) or datetime.now(timezone.utc).date()

    # Precompute distance from each godown to delivery location
    godown_distances = {
        g["id"]: round(_haversine_km(float(g["latitude"]), float(g["longitude"]), dest_lat, dest_lng) * ROAD_TORTUOSITY, 2)
        for g in godowns
    }
    max_dist = max(godown_distances.values(), default=1.0) or 1.0

    allocated_batches: list[dict] = []
    rejected_batches: list[dict] = []
    needs_review: list[dict] = []
    warnings: list[str] = []
    total_weight_kg = 0.0
    total_volume_cbm = 0.0
    total_shortfall = 0.0
    fefo_compliant = True

    with closing(sqlite3.connect(database_path)) as conn:
        conn.row_factory = sqlite3.Row
        for req in items:
            sku_input = str(req.get("sku_id") or req.get("sku_code") or req.get("name") or "").strip()
            qty_req = float(req.get("quantity") or 0)
            unit_weight_kg = float(req.get("unit_weight_kg") or 20.0)
            unit_cbm = float(req.get("unit_volume_cbm") or 0.06)
            if not sku_input or qty_req <= 0:
                continue

            total_weight_kg += qty_req * unit_weight_kg
            total_volume_cbm += qty_req * unit_cbm

            rows = conn.execute(
                """
                SELECT * FROM inventory_lots
                WHERE business_id = ? AND UPPER(sku_id) = UPPER(?) AND quarantined_qty = 0
                """,
                (business_id, sku_input),
            ).fetchall()

            candidates = []
            for row in rows:
                lot = dict(row)
                qty_on_hand = max(0.0, float(lot.get("qty_remaining") or 0))
                iso_exp, err = expiry_engine.normalize_expiry_date(
                    lot.get("effective_expiry_at") or lot.get("expiry_date"),
                    manufacture_date=lot.get("manufacture_date"),
                )
                batch_no = str(lot.get("batch_code") or lot.get("lot_id"))
                godown = _godown_for_zone(godowns, lot.get("zone_id"))
                dist_km = godown_distances.get(godown["id"], 0.0)

                if qty_on_hand <= 0:
                    rejected_batches.append({
                        "sku_id": lot["sku_id"],
                        "batch_no": batch_no,
                        "godown_name": godown["name"],
                        "reason": "zero_stock",
                        "days_left": None,
                    })
                    continue

                if iso_exp is None:
                    needs_review.append({
                        "lot_id": lot["lot_id"],
                        "sku_id": lot["sku_id"],
                        "batch_no": batch_no,
                        "godown_name": godown["name"],
                        "qty_on_hand": qty_on_hand,
                        "reason": "missing_expiry_date",
                    })
                    rejected_batches.append({
                        "sku_id": lot["sku_id"],
                        "batch_no": batch_no,
                        "godown_name": godown["name"],
                        "reason": "missing_expiry_date",
                        "days_left": None,
                    })
                    continue

                days_left = (datetime.fromisoformat(iso_exp).date() - ref_date).days
                if days_left < 0:
                    rejected_batches.append({
                        "sku_id": lot["sku_id"],
                        "batch_no": batch_no,
                        "godown_name": godown["name"],
                        "reason": "expired",
                        "days_left": days_left,
                    })
                    warnings.append(f"Batch {batch_no} in {godown['name']} skipped (expired {abs(days_left)}d ago).")
                    continue

                candidates.append({
                    **lot,
                    "batch_no": batch_no,
                    "expiry_date": iso_exp,
                    "days_left": days_left,
                    "qty_on_hand": qty_on_hand,
                    "godown": godown,
                    "distance_km": dist_km,
                })

            if not candidates:
                total_shortfall += qty_req
                warnings.append(f"No eligible stock found for {sku_input} (requested {qty_req:g}).")
                continue

            earliest_exp = min(c["expiry_date"] for c in candidates)
            if strategy == "fefo_first":
                candidates.sort(key=lambda c: (c["days_left"], c["distance_km"]))
            elif strategy == "proximity_first":
                candidates.sort(key=lambda c: (c["distance_km"], c["days_left"]))
            else:
                # Balanced score: lower is better (60% FEFO, 40% Proximity)
                max_days = max(c["days_left"] for c in candidates) or 1
                candidates.sort(
                    key=lambda c: (
                        0.6 * (c["days_left"] / max(1, max_days))
                        + 0.4 * (c["distance_km"] / max(1.0, max_dist))
                    )
                )

            if candidates[0]["expiry_date"] != earliest_exp:
                fefo_compliant = False

            remaining = qty_req
            for c in candidates:
                if remaining <= 1e-6:
                    break
                take = min(remaining, c["qty_on_hand"])
                if take <= 0:
                    continue
                if c["days_left"] <= 2:
                    warnings.append(f"Batch {c['batch_no']} has only {c['days_left']}d left — prioritize fast delivery.")
                allocated_batches.append({
                    "lot_id": c["lot_id"],
                    "sku_id": c["sku_id"],
                    "batch_no": c["batch_no"],
                    "zone_id": c["zone_id"],
                    "rack_id": c["rack_id"],
                    "bin_code": c["bin_code"],
                    "godown_id": c["godown"]["id"],
                    "godown_name": c["godown"]["name"],
                    "distance_km": c["distance_km"],
                    "qty_allocated": round(take, 4),
                    "weight_tons": round((take * unit_weight_kg) / 1000.0, 3),
                    "expiry_date": c["expiry_date"],
                    "days_left": c["days_left"],
                })
                remaining -= take
            if remaining > 1e-6:
                total_shortfall += remaining
                warnings.append(f"Shortfall for {sku_input}: {remaining:g} units unavailable across all godowns.")

    # Group allocations by godown
    by_godown: dict[str, dict] = {}
    for b in allocated_batches:
        gid = b["godown_id"]
        if gid not in by_godown:
            by_godown[gid] = {
                "godown": _godown_for_zone(godowns, gid),
                "batches": [],
                "weight_tons": 0.0,
            }
        by_godown[gid]["batches"].append(b)
        by_godown[gid]["weight_tons"] += b["weight_tons"]

    if len(by_godown) > 1:
        warnings.append(f"Order automatically split across {len(by_godown)} godowns to fulfill stock & FEFO.")

    total_weight_tons = round(total_weight_kg / 1000.0, 3)
    total_volume_cbm = round(total_volume_cbm, 2)
    truck_plan = allocate_trucks(total_weight_tons, total_volume_cbm, trucks)

    # Compute route & ETA per godown
    routes = []
    eta_list = []
    avg_speed = (
        sum(t["avg_speed_kmph"] for t in truck_plan["trucks"]) / len(truck_plan["trucks"])
        if truck_plan["trucks"]
        else 48.0
    )
    for entry in by_godown.values():
        r, e = compute_route_and_eta(
            entry["godown"],
            dest_lat,
            dest_lng,
            total_weight_tons=total_weight_tons,
            avg_speed_kmph=avg_speed,
            try_live_osrm=try_live_osrm,
        )
        if r["no_entry_warning"]:
            warnings.append(r["no_entry_warning"])
        routes.append(r)
        eta_list.append({"godown_name": entry["godown"]["name"], **e})

    primary_eta = max(eta_list, key=lambda x: x["total_hours"]) if eta_list else {
        "travel_hours": 0, "loading_unloading_hours": 0, "driver_rest_hours": 0,
        "total_hours": 0, "formatted": "—", "estimated_arrival_iso": None,
    }

    loading_slip = {
        "generated_at": _now_iso(),
        "customer_name": customer_name,
        "delivery_address": delivery_address,
        "strategy": strategy,
        "godown_picklists": [
            {
                "godown_name": entry["godown"]["name"],
                "zone_id": entry["godown"]["zone_id"],
                "weight_tons": round(entry["weight_tons"], 3),
                "batches": entry["batches"],
                "driver_route_url": next(
                    (rt["google_maps_url"] for rt in routes if rt["godown_id"] == entry["godown"]["id"]),
                    None,
                ),
            }
            for entry in by_godown.values()
        ],
        "assigned_trucks": truck_plan["trucks"],
    }

    return {
        "customer_name": customer_name,
        "delivery_address": delivery_address,
        "delivery_lat": dest_lat,
        "delivery_lng": dest_lng,
        "strategy": strategy,
        "reference_date": ref_date.isoformat(),
        "total_weight_tons": total_weight_tons,
        "total_volume_cbm": total_volume_cbm,
        "shortfall_qty": round(total_shortfall, 4),
        "FEFO_compliant": fefo_compliant if allocated_batches else False,
        "allocated_batches": allocated_batches,
        "allocated_godowns": [entry["godown"] for entry in by_godown.values()],
        "truck_plan": truck_plan,
        "routes": routes,
        "eta": primary_eta,
        "eta_by_godown": eta_list,
        "loading_slip": loading_slip,
        "rejected_batches": rejected_batches,
        "needs_review": needs_review,
        "warnings": list(dict.fromkeys(warnings)),
    }


def record_dispatch_order(
    business_id: str,
    plan: dict,
    *,
    event_id: str | None = None,
    status: str = "DISPATCHED",
    database_path: str = event_ledger.DATABASE_PATH,
) -> dict:
    initialize_wms(database_path)
    order_id = f"DSP-{uuid.uuid4().hex[:8].upper()}"
    now = _now_iso()
    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO dispatch_orders
                (order_id, business_id, customer_name, delivery_address, delivery_lat, delivery_lng,
                 strategy, total_weight_tons, total_volume_cbm, fefo_compliant,
                 allocated_godowns_json, assigned_trucks_json, route_json, eta_json,
                 loading_slip_json, warnings_json, status, event_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                business_id,
                plan["customer_name"],
                plan["delivery_address"],
                plan["delivery_lat"],
                plan["delivery_lng"],
                plan["strategy"],
                plan["total_weight_tons"],
                plan["total_volume_cbm"],
                1 if plan["FEFO_compliant"] else 0,
                json.dumps(plan["allocated_godowns"]),
                json.dumps(plan["truck_plan"]),
                json.dumps(plan["routes"]),
                json.dumps(plan["eta"]),
                json.dumps(plan["loading_slip"]),
                json.dumps(plan["warnings"]),
                status,
                event_id,
                now,
            ),
        )
        for t in plan["truck_plan"]["trucks"]:
            conn.execute(
                "UPDATE trucks SET status = 'On-Trip' WHERE business_id = ? AND truck_id = ?",
                (business_id, t["truck_id"]),
            )
    return {"order_id": order_id, "created_at": now, "status": status}


def update_dispatch_order_status(
    business_id: str,
    order_id: str,
    status: str,
    database_path: str = event_ledger.DATABASE_PATH,
) -> dict:
    allowed = {"DISPATCHED", "PARTIAL_DISPATCH", "OUT_FOR_DELIVERY", "DELIVERED"}
    clean = status.strip().upper()
    if clean not in allowed:
        raise ValueError(f"status must be one of {sorted(allowed)}")
    initialize_wms(database_path)
    with closing(sqlite3.connect(database_path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(
            "UPDATE dispatch_orders SET status = ? WHERE business_id = ? AND order_id = ?",
            (clean, business_id, order_id),
        )
        if cur.rowcount != 1:
            raise LookupError("Dispatch order not found.")
        row = conn.execute(
            "SELECT * FROM dispatch_orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if clean == "DELIVERED":
            trucks_obj = json.loads(row["assigned_trucks_json"] or "{}")
            for t in trucks_obj.get("trucks", []):
                conn.execute(
                    "UPDATE trucks SET status = 'Available' WHERE business_id = ? AND truck_id = ?",
                    (business_id, t["truck_id"]),
                )
    return {"order_id": order_id, "status": clean}


# Indian industrial, raw-material & import logistics hubs used for site-selection scoring
_LOGISTICS_HUBS = [
    {"name": "Bhiwandi / Mumbai Port Corridor", "city": "Mumbai", "lat": 19.2967, "lng": 73.0631, "strengths": {"fmcg", "snacks", "clothing", "electronics", "import", "default"}, "import_score": 98, "note": "JNPT sea-port access + largest FMCG/warehouse belt"},
    {"name": "Rajkot / Ahmedabad GIDC Belt", "city": "Ahmedabad", "lat": 23.0225, "lng": 72.5714, "strengths": {"snacks", "grain", "clothing", "fmcg", "import", "default"}, "import_score": 92, "note": "Top edible oil, namkeen & snack raw-material cluster + Mundra/Kandla ports"},
    {"name": "Indore / Pithampur Hub", "city": "Indore", "lat": 22.7196, "lng": 75.8577, "strengths": {"snacks", "grain", "fmcg", "default"}, "import_score": 84, "note": "Central India hub, gram/flour/oil raw materials & low lease cost"},
    {"name": "Jaipur / Sitapura Corridor", "city": "Jaipur", "lat": 26.7833, "lng": 75.8235, "strengths": {"snacks", "grain", "clothing", "default"}, "import_score": 82, "note": "NH-48 Delhi-Mumbai access, strong grain/spices supply"},
    {"name": "Delhi NCR / Kundli-Gurgaon Belt", "city": "Delhi", "lat": 28.8620, "lng": 77.1180, "strengths": {"dairy", "fmcg", "electronics", "clothing", "default"}, "import_score": 88, "note": "Huge consumer density & North India highway crossroads"},
    {"name": "Pune / Chakan Industrial Hub", "city": "Pune", "lat": 18.7606, "lng": 73.8636, "strengths": {"electronics", "fmcg", "dairy", "snacks", "default"}, "import_score": 86, "note": "Western freight corridor + strong manufacturing & dairy belt"},
    {"name": "Nagpur Zero-Mile Hub", "city": "Nagpur", "lat": 21.1458, "lng": 79.0882, "strengths": {"grain", "fmcg", "produce", "default"}, "import_score": 80, "note": "Geographic center of India — minimizes pan-India average haul"},
    {"name": "Surat / Hazira Port Hub", "city": "Surat", "lat": 21.1702, "lng": 72.8311, "strengths": {"clothing", "snacks", "import", "default"}, "import_score": 90, "note": "Textile capital + Hazira port + fast NH-48 connectivity"},
    {"name": "Bengaluru / Nelamangala Hub", "city": "Bangalore", "lat": 13.0994, "lng": 77.3924, "strengths": {"electronics", "fmcg", "dairy", "default"}, "import_score": 83, "note": "South India distribution & cold-chain logistics cluster"},
]


def pitch_warehouse_locations(
    business_id: str,
    *,
    current_lat: float | None = None,
    current_lng: float | None = None,
    database_path: str = event_ledger.DATABASE_PATH,
) -> dict:
    """Suggest optimal warehouse sites using weighted geometric median + hub/raw-material scoring."""
    initialize_wms(database_path)
    with closing(sqlite3.connect(database_path)) as conn:
        conn.row_factory = sqlite3.Row

        prof = conn.execute(
            "SELECT business_category, latitude, longitude, location_label FROM business_profiles WHERE business_id = ?",
            (business_id,),
        ).fetchone()
        category = str(prof["business_category"] if prof else "").upper()

        if current_lat is None or current_lng is None:
            if prof and prof["latitude"] is not None and prof["longitude"] is not None:
                current_lat = float(prof["latitude"])
                current_lng = float(prof["longitude"])
            else:
                current_lat, current_lng = 22.7196, 75.8577  # central India fallback

        # Determine product affinity tags from real inventory SKUs + business category
        skus = [
            str(r["sku_id"]).casefold()
            for r in conn.execute(
                "SELECT DISTINCT sku_id FROM inventory_balances WHERE business_id = ? AND available_qty > 0",
                (business_id,),
            ).fetchall()
        ]
        joined = f"{' '.join(skus)} {category.casefold()}"
        tags = {"default"}
        if any(k in joined for k in ("namkeen", "gopal", "snack", "chips", "biscuit", "bhujia", "fmcg")):
            tags.update({"snacks", "fmcg"})
        if any(k in joined for k in ("wheat", "rice", "atta", "dal", "grain", "mandi", "oil")):
            tags.add("grain")
        if any(k in joined for k in ("milk", "paneer", "curd", "dairy", "butter")):
            tags.add("dairy")
        if any(k in joined for k in ("shirt", "textile", "cloth", "garment")):
            tags.add("clothing")
        if any(k in joined for k in ("elec", "cable", "motor", "phone", "part")):
            tags.add("electronics")

        # Gather client & shop points (weighted)
        demand_points: list[tuple[float, float, float, str]] = [
            (float(current_lat), float(current_lng), 2.5, "Current Location")
        ]
        has_shops = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='shops'"
        ).fetchone()
        if has_shops:
            shop_cols = {r["name"] for r in conn.execute("PRAGMA table_info(shops)")}
            sel = "name, city, latitude, longitude" if {"latitude", "longitude"}.issubset(shop_cols) else "name, city, NULL AS latitude, NULL AS longitude"
            for s in conn.execute(f"SELECT {sel} FROM shops WHERE business_id = ?", (business_id,)).fetchall():
                if s["latitude"] is not None and s["longitude"] is not None:
                    demand_points.append((float(s["latitude"]), float(s["longitude"]), 1.5, s["name"]))
                elif s["city"]:
                    slat, slng = resolve_coords(s["city"])
                    demand_points.append((slat, slng, 1.5, s["name"]))

        has_orders = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dispatch_orders'"
        ).fetchone()
        if has_orders:
            for o in conn.execute(
                "SELECT customer_name, delivery_lat, delivery_lng FROM dispatch_orders WHERE business_id = ? LIMIT 40",
                (business_id,),
            ).fetchall():
                demand_points.append((float(o["delivery_lat"]), float(o["delivery_lng"]), 2.0, o["customer_name"]))

        # Weighted centroid + Weiszfeld geometric-median step for minimum total freight distance
        total_w = sum(w for _, _, w, _ in demand_points)
        est_lat = sum(la * w for la, _, w, _ in demand_points) / total_w
        est_lng = sum(lo * w for _, lo, w, _ in demand_points) / total_w
        for _ in range(12):
            num_lat = num_lng = den = 0.0
            for la, lo, w, _ in demand_points:
                d = max(1.0, _haversine_km(est_lat, est_lng, la, lo))
                wt = w / d
                num_lat += la * wt
                num_lng += lo * wt
                den += wt
            if den > 0:
                est_lat, est_lng = num_lat / den, num_lng / den

        # Baseline average freight distance from current location
        current_avg_km = (
            sum(_haversine_km(current_lat, current_lng, la, lo) * w for la, lo, w, _ in demand_points) / total_w
        )

        # Score candidate logistics/import hubs
        scored = []
        for hub in _LOGISTICS_HUBS:
            avg_client_km = (
                sum(_haversine_km(hub["lat"], hub["lng"], la, lo) * w for la, lo, w, _ in demand_points) / total_w
            )
            dist_from_base = _haversine_km(current_lat, current_lng, hub["lat"], hub["lng"])
            proximity_score = max(0.0, 100.0 - (dist_from_base / 18.0))
            client_score = max(0.0, 100.0 - (avg_client_km / 14.0))
            product_match_count = len(tags & hub["strengths"])
            material_score = min(100.0, 55.0 + product_match_count * 15.0)
            import_score = float(hub["import_score"])

            final_score = round(
                0.30 * client_score
                + 0.25 * proximity_score
                + 0.25 * material_score
                + 0.20 * import_score,
                1,
            )
            freight_delta_pct = (
                round(((current_avg_km - avg_client_km) / max(current_avg_km, 1.0)) * 100.0, 1)
                if len(demand_points) > 1
                else 0.0
            )
            scored.append({
                "name": hub["name"],
                "city": hub["city"],
                "latitude": hub["lat"],
                "longitude": hub["lng"],
                "score": final_score,
                "distance_from_you_km": round(dist_from_base, 1),
                "avg_client_km": round(avg_client_km, 1),
                "import_access_score": int(import_score),
                "material_fit_score": int(material_score),
                "est_freight_savings_pct": max(0.0, freight_delta_pct),
                "reason": hub["note"],
            })

        scored.sort(key=lambda s: s["score"], reverse=True)
        return {
            "base_location": {"latitude": current_lat, "longitude": current_lng},
            "optimal_centroid": {"latitude": round(est_lat, 5), "longitude": round(est_lng, 5)},
            "product_tags": sorted(tags - {"default"}),
            "inventory_skus": skus,
            "demand_points_count": len(demand_points),
            "suggestions": scored[:3],
            "method": "Weiszfeld Geometric Median + Weighted Hub/Material Scoring",
        }
