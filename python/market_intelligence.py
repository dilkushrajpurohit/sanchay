"""Local mandi prices, sales-matched signals, and lightweight map analytics."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import sqlite3
import statistics
import uuid


MARKET_SOURCE = "DEMO_SEED"
FREIGHT_RATE_PER_KM_PER_QUINTAL = 0.12
FEED_LOOKBACK_DAYS = 30
FEED_MAX_ITEMS = 5

COMMODITIES = {
    "wheat": {"label": "Atta / Wheat", "hindi": "gehu", "base": 2480},
    "rice": {"label": "Chawal / Rice", "hindi": "chawal", "base": 3100},
    "mustard": {"label": "Sarso / Mustard", "hindi": "sarso", "base": 5800},
    "pulses": {"label": "Daal / Pulses", "hindi": "daal", "base": 7200},
    "onion": {"label": "Pyaz / Onion", "hindi": "pyaz", "base": 2500},
    "tomato": {"label": "Tamatar / Tomato", "hindi": "tamatar", "base": 3000},
}

MANDIS = (
    ("JODHPUR", "Jodhpur Mandi", "Rajasthan", "Jodhpur", 26.2389, 73.0243, "REGIONAL"),
    ("JAIPUR", "Jaipur Mandi", "Rajasthan", "Jaipur", 26.9124, 75.7873, "REGIONAL"),
    ("KOTA", "Kota Mandi", "Rajasthan", "Kota", 25.2138, 75.8648, "REGIONAL"),
    ("BIKANER", "Bikaner Mandi", "Rajasthan", "Bikaner", 28.0229, 73.3119, "LOCAL"),
    ("UDAIPUR", "Udaipur Mandi", "Rajasthan", "Udaipur", 24.5854, 73.7125, "LOCAL"),
    ("DELHI_AZADPUR", "Delhi Azadpur Mandi", "Delhi", "North Delhi", 28.7041, 77.1674, "MAJOR_HUB"),
    ("INDORE", "Indore Mandi", "Madhya Pradesh", "Indore", 22.7196, 75.8577, "MAJOR_HUB"),
    ("MUMBAI_VASHI", "Mumbai Vashi Mandi", "Maharashtra", "Navi Mumbai", 19.0760, 72.9480, "MAJOR_HUB"),
    ("AHMEDABAD", "Ahmedabad Mandi", "Gujarat", "Ahmedabad", 23.0225, 72.5714, "MAJOR_HUB"),
    ("LUCKNOW", "Lucknow Mandi", "Uttar Pradesh", "Lucknow", 26.8467, 80.9462, "MAJOR_HUB"),
)

MANDI_PRICE_FACTORS = {
    "JODHPUR": 0.99,
    "JAIPUR": 1.01,
    "KOTA": 0.97,
    "BIKANER": 0.95,
    "UDAIPUR": 1.04,
    "DELHI_AZADPUR": 1.03,
    "INDORE": 0.96,
    "MUMBAI_VASHI": 1.11,
    "AHMEDABAD": 1.00,
    "LUCKNOW": 0.98,
}

COMMODITY_ALIASES = {
    "wheat": ("wheat", "gehu", "gehun", "atta", "flour"),
    "rice": ("rice", "chawal", "paddy", "dhan"),
    "mustard": ("mustard", "sarso", "mustard seed", "rai"),
    "pulses": ("pulse", "pulses", "dal", "daal", "lentil", "chana", "gram"),
    "onion": ("onion", "pyaz", "pyaaz"),
    "tomato": ("tomato", "tamatar"),
}


def _connect(database_path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def normalize_commodity(value: str | None) -> str | None:
    text = " ".join(str(value or "").casefold().replace("_", " ").replace("-", " ").split())
    if not text:
        return None
    for commodity, aliases in COMMODITY_ALIASES.items():
        if any(alias in text for alias in aliases):
            return commodity
    return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    earth_radius_km = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    term = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return earth_radius_km * 2 * math.atan2(math.sqrt(term), math.sqrt(1 - term))


def estimate_freight_cost(distance_km: float, diesel_index: float = 1.0) -> float:
    if not math.isfinite(distance_km) or distance_km < 0:
        raise ValueError("distance_km must be a non-negative finite number.")
    if not math.isfinite(diesel_index) or diesel_index <= 0:
        raise ValueError("diesel_index must be a positive finite number.")
    return round(distance_km * FREIGHT_RATE_PER_KM_PER_QUINTAL * diesel_index, 2)


def estimate_landed_price(
    modal_price: float,
    distance_km: float,
    diesel_index: float = 1.0,
) -> float:
    if not math.isfinite(modal_price) or modal_price < 0:
        raise ValueError("modal_price must be a non-negative finite number.")
    return round(modal_price + estimate_freight_cost(distance_km, diesel_index), 2)


def initialize_market_data(database_path: str) -> None:
    connection = _connect(database_path)
    try:
        with connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS mandis (
                    mandi_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    state TEXT NOT NULL,
                    district TEXT NOT NULL,
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    tier TEXT NOT NULL CHECK (tier IN ('LOCAL', 'REGIONAL', 'MAJOR_HUB'))
                );
                CREATE TABLE IF NOT EXISTS market_prices (
                    price_id TEXT PRIMARY KEY,
                    mandi_id TEXT NOT NULL REFERENCES mandis(mandi_id),
                    commodity TEXT NOT NULL,
                    date TEXT NOT NULL,
                    min_price REAL NOT NULL,
                    max_price REAL NOT NULL,
                    modal_price REAL NOT NULL,
                    unit TEXT NOT NULL DEFAULT 'INR/QUINTAL',
                    arrival_qty REAL NOT NULL DEFAULT 0,
                    source TEXT NOT NULL,
                    UNIQUE (mandi_id, commodity, date, source)
                );
                CREATE INDEX IF NOT EXISTS market_prices_latest
                    ON market_prices (commodity, date, mandi_id);
                CREATE TABLE IF NOT EXISTS market_signals (
                    signal_id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                    sku_id TEXT NOT NULL,
                    commodity TEXT NOT NULL,
                    best_mandi_id TEXT REFERENCES mandis(mandi_id),
                    modal_price REAL NOT NULL,
                    landed_price REAL NOT NULL,
                    delta_vs_last_buy REAL,
                    signal_color TEXT NOT NULL
                        CHECK (signal_color IN ('GREEN', 'YELLOW', 'RED')),
                    reason_code TEXT NOT NULL,
                    tts_message TEXT NOT NULL,
                    computed_at TEXT NOT NULL,
                    UNIQUE (business_id, sku_id, commodity)
                );
                """
            )
            for mandi in MANDIS:
                connection.execute(
                    """
                    INSERT INTO mandis
                        (mandi_id, name, state, district, latitude, longitude, tier)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(mandi_id) DO UPDATE SET
                        name=excluded.name, state=excluded.state, district=excluded.district,
                        latitude=excluded.latitude, longitude=excluded.longitude, tier=excluded.tier
                    """,
                    mandi,
                )
            cutoff = (date.today() - timedelta(days=364)).isoformat()
            connection.execute(
                "DELETE FROM market_prices WHERE source = ? AND date < ?",
                (MARKET_SOURCE, cutoff),
            )
            _seed_demo_prices(connection)
    finally:
        connection.close()


def _seed_demo_prices(connection: sqlite3.Connection) -> None:
    today = date.today()
    rows = []
    for days_ago in range(89, -1, -1):
        observed_date = today - timedelta(days=days_ago)
        for mandi_id, *_ in MANDIS:
            for commodity, config in COMMODITIES.items():
                digest = hashlib.sha256(
                    f"{mandi_id}:{commodity}:{observed_date.isoformat()}".encode("utf-8")
                ).digest()
                noise = (int.from_bytes(digest[:2], "big") / 65535 - 0.5) * 0.018
                phase = (sum(mandi_id.encode("utf-8")) + len(commodity) * 7) % 31
                seasonal = 0.035 * math.sin((days_ago + phase) / 13)
                modal = round(
                    config["base"] * MANDI_PRICE_FACTORS[mandi_id] * (1 + seasonal + noise),
                    0,
                )
                spread = max(20, round(modal * 0.045, 0))
                arrival_qty = round(
                    40 + (digest[2] * 2) + 35 * (1 + math.sin((days_ago + phase) / 9)),
                    1,
                )
                rows.append((
                    str(uuid.uuid5(uuid.NAMESPACE_URL, f"{mandi_id}:{commodity}:{observed_date}")),
                    mandi_id,
                    commodity,
                    observed_date.isoformat(),
                    max(0, modal - spread),
                    modal + spread,
                    modal,
                    "INR/QUINTAL",
                    arrival_qty,
                    MARKET_SOURCE,
                ))
    connection.executemany(
        """
        INSERT OR IGNORE INTO market_prices
            (price_id, mandi_id, commodity, date, min_price, max_price, modal_price,
             unit, arrival_qty, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def _business_location(connection: sqlite3.Connection, business_id: str) -> tuple[float, float] | None:
    row = connection.execute(
        "SELECT latitude, longitude FROM business_profiles WHERE business_id = ?",
        (business_id,),
    ).fetchone()
    if not row or row["latitude"] is None or row["longitude"] is None:
        return None
    return float(row["latitude"]), float(row["longitude"])


def _infer_state(connection: sqlite3.Connection, latitude: float, longitude: float) -> str:
    mandis = connection.execute("SELECT state, latitude, longitude FROM mandis").fetchall()
    nearest = min(
        mandis,
        key=lambda row: haversine_km(latitude, longitude, row["latitude"], row["longitude"]),
    )
    return str(nearest["state"])


def _latest_prices(connection: sqlite3.Connection, commodity: str) -> list[dict]:
    rows = connection.execute(
        """
        SELECT p.*, m.name AS mandi_name, m.state, m.district, m.latitude, m.longitude, m.tier
        FROM market_prices AS p
        JOIN mandis AS m ON m.mandi_id = p.mandi_id
        JOIN (
            SELECT mandi_id, MAX(date) AS latest_date
            FROM market_prices WHERE commodity = ? GROUP BY mandi_id
        ) AS latest ON latest.mandi_id = p.mandi_id AND latest.latest_date = p.date
        WHERE p.commodity = ?
        """,
        (commodity, commodity),
    ).fetchall()
    return [dict(row) for row in rows]


def _price_history(connection: sqlite3.Connection, mandi_id: str, commodity: str, days: int) -> list[dict]:
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    rows = connection.execute(
        """
        SELECT date, min_price, max_price, modal_price, arrival_qty, source
        FROM market_prices
        WHERE mandi_id = ? AND commodity = ? AND date >= ?
        ORDER BY date
        """,
        (mandi_id, commodity, since),
    ).fetchall()
    return [dict(row) for row in rows]


def _price_signals(
    connection: sqlite3.Connection,
    commodity: str,
    latest: list[dict] | None = None,
) -> dict[str, dict]:
    latest = latest if latest is not None else _latest_prices(connection, commodity)
    if not latest:
        return {}
    market_median = statistics.median(row["modal_price"] for row in latest)
    arrival_median = statistics.median(row["arrival_qty"] for row in latest)
    market_low = min(row["modal_price"] for row in latest)
    signals = {}
    for row in latest:
        history = _price_history(connection, row["mandi_id"], commodity, 15)
        prior = [item["modal_price"] for item in history[:-1]][-7:]
        prior_average = statistics.mean(prior) if prior else row["modal_price"]
        trend_delta = (
            (row["modal_price"] - prior_average) / prior_average
            if prior_average else 0
        )
        if (
            row["modal_price"] >= market_median * 1.1
            or (arrival_median > 0 and row["arrival_qty"] < arrival_median * 0.3)
        ):
            color, reason = "RED", "HIGH_PRICE_OR_LOW_ARRIVALS"
        elif trend_delta >= 0.03:
            color, reason = "YELLOW", "PRICE_RISING"
        elif row["modal_price"] <= market_low * 1.03 or row["modal_price"] <= market_median * 0.97:
            color, reason = "GREEN", "LOW_MARKET_PRICE"
        else:
            color, reason = "YELLOW", "NEUTRAL_MARKET_PRICE"
        signals[row["mandi_id"]] = {
            "signal_color": color,
            "reason_code": reason,
            "trend_delta_pct": round(trend_delta * 100, 2),
        }
    return signals


def _map_points(
    connection: sqlite3.Connection,
    commodity: str,
    latitude: float | None = None,
    longitude: float | None = None,
    radius_km: float | None = None,
    state: str | None = None,
) -> list[dict]:
    latest = _latest_prices(connection, commodity)
    signals = _price_signals(connection, commodity, latest)
    points = []
    for row in latest:
        distance = None
        if latitude is not None and longitude is not None:
            distance = haversine_km(latitude, longitude, row["latitude"], row["longitude"])
        if state and row["state"].casefold() != state.casefold():
            continue
        if radius_km is not None and distance is not None and distance > radius_km:
            continue
        freight = estimate_freight_cost(distance) if distance is not None else None
        points.append({
            "mandi_id": row["mandi_id"],
            "mandi_name": row["mandi_name"],
            "state": row["state"],
            "district": row["district"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "tier": row["tier"],
            "commodity": commodity,
            "date": row["date"],
            "modal_price": row["modal_price"],
            "unit": row["unit"],
            "arrival_qty": row["arrival_qty"],
            "source": row["source"],
            "distance_km": round(distance, 1) if distance is not None else None,
            "estimated_freight": freight,
            "landed_price": (
                estimate_landed_price(row["modal_price"], distance)
                if distance is not None else None
            ),
            **signals[row["mandi_id"]],
        })
    points.sort(key=lambda point: (
        point["landed_price"] is None,
        point["landed_price"] if point["landed_price"] is not None else point["modal_price"],
        point["distance_km"] if point["distance_km"] is not None else math.inf,
    ))
    return points


def _sales_skus(connection: sqlite3.Connection, business_id: str) -> list[dict]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=FEED_LOOKBACK_DAYS)).isoformat()
    rows = connection.execute(
        """
        SELECT event_type, payload_json, created_at
        FROM events
        WHERE business_id = ? AND created_at >= ?
          AND status = 'APPLIED'
          AND event_type IN (
              'SCAN_OUT', 'VOICE_SALE', 'BILL_CAPTURED',
              'TRUCK_DISPATCHED', 'LOT_PICK_ALLOCATED', 'DATA_IMPORT'
          )
        ORDER BY created_at DESC
        """,
        (business_id, cutoff),
    ).fetchall()
    totals: dict[str, dict] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        items = payload.get("normalized_items", [])
        if not items:
            items = payload.get("parsed_items", payload.get("manifest_items", payload.get("items", [])))
        for item in items:
            direction = str(item.get("direction") or "").casefold()
            event_type = row["event_type"]
            if event_type in {"BILL_CAPTURED", "DATA_IMPORT"} and direction != "out":
                continue
            if event_type not in {
                "BILL_CAPTURED", "SCAN_OUT", "VOICE_SALE", "TRUCK_DISPATCHED",
                "LOT_PICK_ALLOCATED", "DATA_IMPORT",
            }:
                continue
            if direction == "in":
                continue
            sku_id = str(item.get("sku_id") or item.get("sku_code") or item.get("name") or "").strip()
            if not sku_id:
                continue
            try:
                quantity = float(
                    item.get("quantity", item.get("qty", 0))
                    if event_type == "DATA_IMPORT"
                    else item.get("applied_quantity", item.get("quantity", item.get("qty", 0)))
                )
            except (TypeError, ValueError):
                continue
            if not math.isfinite(quantity) or quantity <= 0:
                continue
            entry = totals.setdefault(sku_id, {
                "sku_id": sku_id,
                "product_name": str(item.get("name") or item.get("item") or sku_id),
                "quantity_sold": 0.0,
            })
            entry["quantity_sold"] += quantity
            if item.get("name") or item.get("item"):
                entry["product_name"] = str(item.get("name") or item.get("item"))
    return sorted(totals.values(), key=lambda item: (-item["quantity_sold"], item["sku_id"]))


def _last_purchase_price(connection: sqlite3.Connection, business_id: str, sku_id: str) -> float | None:
    rows = connection.execute(
        """
        SELECT items_json FROM purchase_history
        WHERE business_id = ? ORDER BY created_at DESC LIMIT 100
        """,
        (business_id,),
    ).fetchall()
    for row in rows:
        try:
            items = json.loads(row["items_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        for item in items:
            if item.get("sku_id") != sku_id or item.get("unit_cost") is None:
                continue
            unit = str(item.get("unit") or "").strip().casefold()
            try:
                cost = float(item["unit_cost"])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(cost) or cost < 0:
                continue
            if unit in {"kg", "kilogram", "kilograms"}:
                return cost * 100
            if unit in {"qtl", "quintal", "quintals"}:
                return cost
            if unit in {"ton", "tonne", "tonnes", "metric ton"}:
                return cost * 10
            return None
    return None


def _location_profile(connection: sqlite3.Connection, business_id: str) -> dict | None:
    row = connection.execute(
        "SELECT latitude, longitude, location_label FROM business_profiles WHERE business_id = ?",
        (business_id,),
    ).fetchone()
    if not row or row["latitude"] is None or row["longitude"] is None:
        return None
    return {
        "latitude": float(row["latitude"]),
        "longitude": float(row["longitude"]),
        "location_label": str(row["location_label"] or "").strip(),
    }


def _inventory_commodities(connection: sqlite3.Connection, business_id: str) -> tuple[list[str], list[str]]:
    """Return (unique_inventory_skus, matched_mandi_commodities) from real stock + recent sales."""
    skus: list[str] = []
    seen_skus: set[str] = set()
    for table, qty_col in (("inventory_balances", "available_qty"), ("inventory_lots", "qty_remaining")):
        has_table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not has_table:
            continue
        rows = connection.execute(
            f"SELECT DISTINCT sku_id FROM {table} WHERE business_id = ? AND {qty_col} > 0",
            (business_id,),
        ).fetchall()
        for r in rows:
            val = str(r["sku_id"] or "").strip()
            if val and val.upper() not in seen_skus:
                seen_skus.add(val.upper())
                skus.append(val)
    matched: list[str] = []
    for sku in skus:
        comm = normalize_commodity(sku)
        if comm and comm not in matched:
            matched.append(comm)
    return skus, matched


def _dashboard_facts(
    connection: sqlite3.Connection,
    location: tuple[float, float],
    items: list[dict],
    allowed_commodities: list[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    lat, lon = location
    facts: list[dict] = []
    nearest_map: dict[str, dict] = {}
    best_opportunity: dict | None = None
    target_commodities = (
        {c: COMMODITIES[c] for c in allowed_commodities if c in COMMODITIES}
        if allowed_commodities is not None
        else COMMODITIES
    )
    if not target_commodities:
        return [], []
    for commodity, meta in target_commodities.items():
        points = _map_points(connection, commodity, lat, lon, radius_km=20050)
        if not points:
            continue
        by_distance = sorted(
            points,
            key=lambda p: (p["distance_km"] if p["distance_km"] is not None else 1e9),
        )
        nearest = by_distance[0]
        if nearest["mandi_id"] not in nearest_map:
            nearest_map[nearest["mandi_id"]] = {
                "mandi_id": nearest["mandi_id"],
                "mandi_name": nearest["mandi_name"],
                "state": nearest["state"],
                "distance_km": nearest["distance_km"],
                "sample_commodity": meta["label"],
                "modal_price": nearest["modal_price"],
                "signal_color": nearest["signal_color"],
            }
        cheapest = min(points, key=lambda p: (p["landed_price"] if p["landed_price"] is not None else p["modal_price"]))
        avg_price = statistics.mean(p["modal_price"] for p in points)
        savings_vs_avg = round(avg_price - cheapest["modal_price"], 2)
        if best_opportunity is None or savings_vs_avg > best_opportunity["savings_vs_avg"]:
            best_opportunity = {
                "commodity": commodity,
                "label": meta["label"],
                "mandi_name": cheapest["mandi_name"],
                "modal_price": cheapest["modal_price"],
                "landed_price": cheapest["landed_price"],
                "distance_km": cheapest["distance_km"],
                "signal_color": cheapest["signal_color"],
                "savings_vs_avg": savings_vs_avg,
            }
    nearest_mandis = sorted(
        nearest_map.values(),
        key=lambda m: (m["distance_km"] if m["distance_km"] is not None else 1e9),
    )[:3]
    if nearest_mandis:
        top = nearest_mandis[0]
        facts.append({
            "key": "nearest",
            "label": "Nearest Mandi",
            "value": top["mandi_name"],
            "meta": f"{top['distance_km']} km" if top["distance_km"] is not None else top["state"],
            "tone": "info",
        })
    if best_opportunity:
        facts.append({
            "key": "best_deal",
            "label": f"Best {best_opportunity['label']}",
            "value": f"₹{best_opportunity['modal_price']:,.0f}/qtl",
            "meta": f"{best_opportunity['mandi_name']} · ₹{max(0, best_opportunity['savings_vs_avg']):,.0f} below avg",
            "tone": best_opportunity["signal_color"].lower(),
        })
        if best_opportunity["landed_price"] is not None:
            facts.append({
                "key": "landed",
                "label": "Est. Landed",
                "value": f"₹{best_opportunity['landed_price']:,.0f}/qtl",
                "meta": f"{best_opportunity['distance_km']} km freight",
                "tone": "neutral",
            })
    green_count = sum(1 for item in items if item.get("signal_color") == "GREEN")
    if items:
        facts.append({
            "key": "buy_signals",
            "label": "Buy Signals",
            "value": f"{green_count}/{len(items)}",
            "meta": "Top SKUs tracked",
            "tone": "green" if green_count else "yellow",
        })
    return facts, nearest_mandis


def dashboard_feed(
    database_path: str,
    business_id: str,
    limit: int = FEED_MAX_ITEMS,
) -> dict:
    limit = max(1, min(int(limit), FEED_MAX_ITEMS))
    connection = _connect(database_path)
    try:
        location_profile = _location_profile(connection, business_id)
        location = (
            (location_profile["latitude"], location_profile["longitude"])
            if location_profile
            else None
        )
        sales = _sales_skus(connection, business_id)
        inventory_skus, matched_commodities = _inventory_commodities(connection, business_id)
        # Include recent sales SKUs if they also match a mandi commodity
        if location is None:
            return {
                "items": [],
                "facts": [],
                "nearest_mandis": [],
                "inventory_skus": inventory_skus,
                "matched_commodities": matched_commodities,
                "home_location": None,
                "location_required": True,
                "message": "Set your business location to find nearby mandi rates.",
                "source": MARKET_SOURCE,
            }
        items = []
        seen_commodities: set[str] = set()
        candidates = list(sales)
        # Also include inventory SKUs directly even before first sale
        for sku in inventory_skus:
            if not any(s["sku_id"].upper() == sku.upper() for s in candidates):
                candidates.append({"sku_id": sku, "product_name": sku, "quantity_sold": 0.0})
        for sale in candidates:
            commodity = normalize_commodity(
                f"{sale['sku_id']} {sale['product_name']}"
            )
            if commodity is None:
                continue
            seen_commodities.add(commodity)
            points = _map_points(
                connection,
                commodity,
                location[0],
                location[1],
                radius_km=20050,
            )
            if not points:
                continue
            best = points[0]
            last_buy = _last_purchase_price(connection, business_id, sale["sku_id"])
            delta = round(best["modal_price"] - last_buy, 2) if last_buy is not None else None
            name = COMMODITIES[commodity]["label"]
            if delta is None:
                delta_text = ""
            elif delta < 0:
                delta_text = f"₹{abs(delta):,.0f} sasta"
            elif delta > 0:
                delta_text = f"₹{delta:,.0f} mehenga"
            else:
                delta_text = "last purchase ke barabar"
            tts_message = (
                f"Sabse sasta {COMMODITIES[commodity]['hindi']} {best['mandi_name']} mein "
                f"{best['modal_price']:,.0f} rupaye per quintal mil raha hai."
            )
            if delta_text:
                tts_message += f" Aapke last rate se {delta_text}."
            item = {
                "sku_id": sale["sku_id"],
                "product_name": sale["product_name"] or name,
                "commodity": commodity,
                "commodity_label": name,
                "quantity_sold": round(sale["quantity_sold"], 2),
                "best_mandi_id": best["mandi_id"],
                "best_mandi_name": best["mandi_name"],
                "modal_price": best["modal_price"],
                "landed_price": best["landed_price"],
                "unit": best["unit"],
                "distance_km": best["distance_km"],
                "last_purchase_price": last_buy,
                "delta_vs_last_buy": delta,
                "delta_text": delta_text,
                "signal_color": best["signal_color"],
                "reason_code": best["reason_code"],
                "tts_message": tts_message,
                "source": best["source"],
                "price_date": best["date"],
            }
            items.append(item)
            _save_signal(connection, business_id, item)
            if len(items) >= limit:
                break
        final_matched = sorted(set(matched_commodities) | seen_commodities)
        facts, nearest_mandis = _dashboard_facts(
            connection,
            location,
            items,
            allowed_commodities=final_matched,
        )
        connection.commit()
        return {
            "items": items,
            "facts": facts,
            "nearest_mandis": nearest_mandis,
            "inventory_skus": inventory_skus,
            "matched_commodities": final_matched,
            "home_location": location_profile,
            "location_required": False,
            "source": MARKET_SOURCE,
            "lookback_days": FEED_LOOKBACK_DAYS,
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }
    finally:
        connection.close()


def _save_signal(connection: sqlite3.Connection, business_id: str, item: dict) -> None:
    connection.execute(
        """
        INSERT INTO market_signals
            (signal_id, business_id, sku_id, commodity, best_mandi_id, modal_price,
             landed_price, delta_vs_last_buy, signal_color, reason_code, tts_message,
             computed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(business_id, sku_id, commodity) DO UPDATE SET
            best_mandi_id=excluded.best_mandi_id,
            modal_price=excluded.modal_price,
            landed_price=excluded.landed_price,
            delta_vs_last_buy=excluded.delta_vs_last_buy,
            signal_color=excluded.signal_color,
            reason_code=excluded.reason_code,
            tts_message=excluded.tts_message,
            computed_at=excluded.computed_at
        """,
        (
            str(uuid.uuid4()), business_id, item["sku_id"], item["commodity"],
            item["best_mandi_id"], item["modal_price"], item["landed_price"],
            item["delta_vs_last_buy"], item["signal_color"], item["reason_code"],
            item["tts_message"], datetime.now(timezone.utc).isoformat(),
        ),
    )


def map_data(
    database_path: str,
    business_id: str,
    commodity_query: str | None,
    latitude: float | None,
    longitude: float | None,
    radius_km: float | None,
    state: str | None = None,
) -> dict:
    connection = _connect(database_path)
    try:
        location = _business_location(connection, business_id)
        if latitude is None or longitude is None:
            if location is not None:
                latitude, longitude = location
        all_commodities = str(commodity_query or "").strip().casefold() in {
            "all", "sabhi", "*",
        }
        matched_sku = None
        if all_commodities:
            commodity = "all"
        else:
            query_sku = str(commodity_query or "").strip().casefold()
            matching_sales = [
                sale for sale in _sales_skus(connection, business_id)
                if sale["sku_id"].casefold() == query_sku
            ]
            if matching_sales:
                matched_sku = matching_sales[0]["sku_id"]
                commodity = normalize_commodity(
                    f"{matching_sales[0]['sku_id']} {matching_sales[0]['product_name']}"
                )
            else:
                commodity = normalize_commodity(commodity_query)
            if commodity is None:
                raise ValueError("No mandi commodity match was found for this product.")
        home_state = (
            _infer_state(connection, latitude, longitude)
            if latitude is not None and longitude is not None
            else None
        )
        effective_state = state
        effective_radius = radius_km
        if state and state.casefold() == "home":
            effective_state = home_state
        if all_commodities:
            grouped: dict[str, dict] = {}
            for commodity_name in COMMODITIES:
                for price_point in _map_points(
                    connection,
                    commodity_name,
                    latitude,
                    longitude,
                    effective_radius,
                    effective_state,
                ):
                    grouped.setdefault(price_point["mandi_id"], {
                        key: price_point[key]
                        for key in (
                            "mandi_id", "mandi_name", "state", "district",
                            "latitude", "longitude", "tier", "distance_km",
                        )
                    })
                    grouped[price_point["mandi_id"]].setdefault("prices", []).append({
                        key: price_point[key]
                        for key in (
                            "commodity", "modal_price", "unit", "arrival_qty",
                            "estimated_freight", "landed_price", "signal_color",
                            "reason_code", "source", "date",
                        )
                    })
            points = []
            for point in grouped.values():
                colors = {price["signal_color"] for price in point["prices"]}
                point["commodity"] = "all"
                point["signal_color"] = (
                    "RED" if "RED" in colors
                    else "YELLOW" if "YELLOW" in colors
                    else "GREEN"
                )
                point["reason_code"] = "MIXED_COMMODITY_SIGNALS"
                points.append(point)
            points.sort(key=lambda point: point["mandi_name"])
        else:
            points = _map_points(
                connection,
                commodity,
                latitude,
                longitude,
                effective_radius,
                effective_state,
            )
        if matched_sku:
            last_buy = _last_purchase_price(connection, business_id, matched_sku)
            for point in points:
                point["sku_id"] = matched_sku
                point["last_purchase_price"] = last_buy
                point["delta_vs_last_buy"] = (
                    round(point["modal_price"] - last_buy, 2)
                    if last_buy is not None else None
                )
        points_by_id = {point["mandi_id"]: point for point in points}
        features = [
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [point["longitude"], point["latitude"]],
                },
                "properties": point,
            }
            for point in points
        ]
        return {
            "type": "FeatureCollection",
            "commodity": commodity,
            "sku_id": matched_sku,
            "unit": "INR/QUINTAL",
            "source": MARKET_SOURCE,
            "home_location": {
                "latitude": latitude,
                "longitude": longitude,
                "state": home_state,
            } if latitude is not None and longitude is not None else None,
            "features": features,
            "mandis": list(points_by_id.values()),
        }
    finally:
        connection.close()


def mandi_details(
    database_path: str,
    business_id: str,
    mandi_id: str,
    commodity_query: str,
) -> dict:
    commodity = normalize_commodity(commodity_query)
    if commodity is None:
        raise ValueError("Choose a supported commodity to view mandi details.")
    connection = _connect(database_path)
    try:
        mandi = connection.execute(
            "SELECT * FROM mandis WHERE mandi_id = ?", (mandi_id,)
        ).fetchone()
        if not mandi:
            raise LookupError("Mandi not found.")
        history = _price_history(connection, mandi_id, commodity, 30)
        if not history:
            raise LookupError("No price history is available for this commodity.")
        home = _business_location(connection, business_id)
        distance = (
            haversine_km(home[0], home[1], mandi["latitude"], mandi["longitude"])
            if home else None
        )
        freight = estimate_freight_cost(distance) if distance is not None else None
        latest = history[-1]
        landed = latest["modal_price"] + freight if freight is not None else None
        all_latest = _latest_prices(connection, commodity)
        signals = _price_signals(connection, commodity, all_latest)
        hub = _nearest_major_hub(connection, mandi_id)
        hub_lag = _lead_lag(connection, mandi_id, hub["mandi_id"], commodity) if hub else None
        points = []
        baseline = [row["modal_price"] for row in history[:7]]
        for index, row in enumerate(history):
            reference = statistics.median(baseline) if baseline else row["modal_price"]
            shifted = reference > 0 and abs(row["modal_price"] - reference) / reference >= 0.05
            points.append({**row, "change_point": bool(shifted and index >= 7)})
            baseline = (baseline + [row["modal_price"]])[-7:]
        current_signal = signals.get(mandi_id, {"signal_color": "YELLOW", "reason_code": "NO_SIGNAL"})
        return {
            "mandi": dict(mandi),
            "commodity": commodity,
            "history": points,
            "distance_km": round(distance, 1) if distance is not None else None,
            "modal_price": latest["modal_price"],
            "estimated_freight": freight,
            "landed_price": round(landed, 2) if landed is not None else None,
            "unit": latest.get("unit", "INR/QUINTAL"),
            "signal_color": current_signal["signal_color"],
            "reason_code": current_signal["reason_code"],
            "lead_lag": hub_lag,
            "hub": hub,
            "source": latest["source"],
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "freight_rate": FREIGHT_RATE_PER_KM_PER_QUINTAL,
            "diesel_index": 1.0,
        }
    finally:
        connection.close()


def _nearest_major_hub(connection: sqlite3.Connection, mandi_id: str) -> dict | None:
    local = connection.execute(
        "SELECT latitude, longitude FROM mandis WHERE mandi_id = ?", (mandi_id,)
    ).fetchone()
    hubs = connection.execute(
        "SELECT mandi_id, name, latitude, longitude FROM mandis "
        "WHERE tier = 'MAJOR_HUB' AND mandi_id != ?",
        (mandi_id,),
    ).fetchall()
    if not local or not hubs:
        return None
    hub = min(
        hubs,
        key=lambda row: haversine_km(
            local["latitude"], local["longitude"], row["latitude"], row["longitude"]
        ),
    )
    return dict(hub)


def _lead_lag(connection: sqlite3.Connection, local_id: str, hub_id: str, commodity: str) -> dict:
    local = _price_history(connection, local_id, commodity, 30)
    hub = _price_history(connection, hub_id, commodity, 30)
    local_by_date = {row["date"]: row["modal_price"] for row in local}
    hub_by_date = {row["date"]: row["modal_price"] for row in hub}
    dates = sorted(set(local_by_date) & set(hub_by_date))
    if len(dates) < 10:
        return {"hub_mandi_id": hub_id, "lag_days": None, "correlation": None}
    local_returns = {
        dates[index]: local_by_date[dates[index]] / local_by_date[dates[index - 1]] - 1
        for index in range(1, len(dates))
        if local_by_date[dates[index - 1]]
    }
    hub_returns = {
        dates[index]: hub_by_date[dates[index]] / hub_by_date[dates[index - 1]] - 1
        for index in range(1, len(dates))
        if hub_by_date[dates[index - 1]]
    }
    best = None
    for lag in range(0, 8):
        pairs = []
        for index in range(1 + lag, len(dates)):
            local_date = dates[index]
            hub_date = dates[index - lag]
            if local_date in local_returns and hub_date in hub_returns:
                pairs.append((hub_returns[hub_date], local_returns[local_date]))
        if len(pairs) < 8:
            continue
        first, second = zip(*pairs)
        if statistics.pstdev(first) == 0 or statistics.pstdev(second) == 0:
            correlation = 0.0
        else:
            correlation = statistics.correlation(first, second)
        candidate = (abs(correlation), lag, correlation)
        if best is None or candidate[0] > best[0]:
            best = candidate
    return {
        "hub_mandi_id": hub_id,
        "lag_days": best[1] if best else None,
        "correlation": round(best[2], 3) if best else None,
    }
