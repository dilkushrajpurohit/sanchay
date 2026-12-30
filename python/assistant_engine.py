"""Intelligent multilingual business assistant grounded in live SQLite data.

Answers ANY question about the user's real inventory, batches, expiry, ML insights,
seasonal forecasts, alerts, late trucks, dispatch orders, shops, and mandi rates.
Uses Gemini when available (reading GEMINI_API_KEY or VITE_GEMINI_API_KEY from .env),
and falls back to accurate local live-data reasoning when offline or rate-limited.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime, timezone

import alerts_engine
import auth_store
import event_ledger
import expiry_engine
import growth_forecaster
import market_intelligence
import wms_dispatch


def _load_gemini_key() -> str:
    for env_name in ("GEMINI_API_KEY", "VITE_GEMINI_API_KEY"):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    # Check semicolons/.env relative to this file
    env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if os.path.exists(env_path):
        try:
            with open(env_path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line.startswith("VITE_GEMINI_API_KEY=") or line.startswith("GEMINI_API_KEY="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
    return ""


def _gather_live_context(business_id: str, language: str = "en") -> dict:
    db_path = event_ledger.DATABASE_PATH
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        balances = [
            dict(r)
            for r in conn.execute(
                "SELECT sku_id, zone_id, available_qty, quarantined_qty FROM inventory_balances WHERE business_id = ?",
                (business_id,),
            ).fetchall()
        ]
        lots = [
            dict(r)
            for r in conn.execute(
                "SELECT lot_id, sku_id, batch_code, zone_id, qty_remaining, quarantined_qty, expiry_date FROM inventory_lots WHERE business_id = ?",
                (business_id,),
            ).fetchall()
        ]
        for lot in lots:
            lot.update(expiry_engine.classify_expiry(lot))
        recent_events = [
            {
                "type": r["event_type"],
                "source": r["source"],
                "status": r["status"],
                "time": r["created_at"],
            }
            for r in conn.execute(
                "SELECT event_type, source, status, created_at FROM events WHERE business_id = ? ORDER BY created_at DESC LIMIT 10",
                (business_id,),
            ).fetchall()
        ]

    shops = auth_store.list_shops(business_id, db_path)
    alerts = alerts_engine.get_live_alerts(business_id, db_path)
    forecast = growth_forecaster.compute_business_growth_forecast(
        business_id, database_path=db_path, horizon_days=30, language=language
    )
    mandi = market_intelligence.dashboard_feed(db_path, business_id, limit=5)
    orders = wms_dispatch.list_dispatch_orders(business_id, limit=10, database_path=db_path)
    trucks = wms_dispatch.list_trucks(business_id, db_path)

    return {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "total_stock_units": sum(float(b["available_qty"] or 0) for b in balances),
        "balances": balances,
        "batches": lots,
        "shops_and_godowns": [
            {"name": s["name"], "type": s["shop_type"], "city": s.get("city", "")}
            for s in shops
        ],
        "alerts_summary": {
            "total": len(alerts["alerts"]),
            "late_truck_count": alerts["late_count"],
            "alerts": [
                {"title": a["title"], "detail": a["detail"], "severity": a["severity"], "tag": a["tag"]}
                for a in alerts["alerts"][:12]
            ],
        },
        "ml_forecast": {
            "month": forecast["month"],
            "seasonal_event": forecast["seasonal_event"],
            "models_used": forecast["models_used"],
            "top_summary": forecast["top_summary"],
            "items": [
                {
                    "sku": i["sku_id"],
                    "stock": i["current_stock"],
                    "forecast_30d": i["forecast_monthly_units"],
                    "growth_pct": i["growth_chance_pct"],
                    "abc_xyz": i["abc_xyz"],
                    "safety_stock": i["safety_stock"],
                    "reorder_point": i["reorder_point"],
                    "days_of_cover": i["days_of_cover"],
                    "expected_profit_inr": i["expected_profit_inr"],
                    "stockout_risk_inr": i["stockout_risk_inr"],
                    "profit_minus_risk_score": i["score"],
                    "algorithm": i["algorithm"],
                    "tip": i["sentence"],
                }
                for i in forecast["items"]
            ],
        },
        "mandi_feed": {
            "matched_commodities": mandi.get("matched_commodities", []),
            "items": mandi.get("items", []),
            "facts": mandi.get("facts", []),
        },
        "trucks_available": sum(1 for t in trucks if t["status"] == "Available"),
        "trucks_on_trip": sum(1 for t in trucks if t["status"] == "On-Trip"),
        "recent_orders": [
            {
                "order_id": o["order_id"],
                "customer": o["customer_name"],
                "destination": o["delivery_address"],
                "status": o["status"],
                "weight_tons": o["total_weight_tons"],
                "eta": o["eta"].get("formatted"),
            }
            for o in orders[:5]
        ],
        "recent_events": recent_events,
    }


def _call_gemini(
    api_key: str,
    question: str,
    context: dict,
    language_hint: str,
    history: list[dict] | None = None,
) -> str | None:
    system_prompt = (
        "You are Sanchay AI, an intelligent, thoughtful multilingual assistant built into a shop/godown inventory app. "
        "Understand ANY language the user speaks or writes (English, Hindi, Hinglish, Gujarati, Marathi, Punjabi, "
        "Bengali, Tamil, Telugu, Kannada, etc.) and ALWAYS reply in the EXACT same language/style the user used. "
        "Think carefully through the real live database snapshot below and give a direct, specific, genuinely helpful answer "
        "citing real product names, quantities, batch numbers, expiry dates, alerts, forecasts, ABC/XYZ classes, and rupee figures. "
        "Never give canned filler or invent fake products, fake trucks, or fake numbers. "
        "Keep answers clear and concise (2-5 short sentences) so they read and sound great aloud."
    )
    contents: list[dict] = []
    for msg in (history or [])[-6:]:
        role = "model" if msg.get("role") == "assistant" else "user"
        text = str(msg.get("text") or "").strip()
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})
    contents.append(
        {
            "role": "user",
            "parts": [
                {
                    "text": (
                        f"Selected speech language: {language_hint}\n"
                        f"LIVE DATABASE SNAPSHOT:\n{json.dumps(context, ensure_ascii=False)}\n\n"
                        f"USER QUESTION: {question}"
                    )
                }
            ],
        }
    )
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 500},
    }
    for model in ("gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
                .strip()
            )
            if text:
                return text
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError):
            continue
    return None


def _find_matching_batches(question: str, batches: list[dict]) -> list[dict]:
    q = question.casefold()
    # Ignore generic words when doing token matching
    stopwords = {
        "what", "when", "where", "which", "have", "with", "from", "that", "this", "your",
        "tell", "show", "give", "about", "stock", "batch", "expiry", "expire", "expires",
        "quantity", "price", "cost", "profit", "forecast", "insight", "insights", "alert",
        "alerts", "truck", "trucks", "late", "mandi", "rate", "rates", "much", "many",
        "kitna", "kitne", "kya", "batao", "bataiye", "dikhao", "mera", "meri", "mere",
        "aaj", "hai", "hain", "aur", "mein", "karo", "kaun", "kaise", "unit", "units",
        "shop", "godown", "warehouse", "item", "items", "product", "products",
    }
    q_tokens = {tok for tok in re.findall(r"[a-z0-9]{4,}", q) if tok not in stopwords}
    matches = []
    for b in batches:
        sku_low = str(b.get("sku_id") or "").casefold()
        batch_low = str(b.get("batch_code") or "").casefold()
        if not sku_low:
            continue
        if sku_low in q or (batch_low and len(batch_low) >= 3 and batch_low in q):
            matches.append(b)
            continue
        sku_tokens = set(re.findall(r"[a-z0-9]{4,}", sku_low))
        if q_tokens & sku_tokens:
            matches.append(b)
    return matches


def _local_reasoned_answer(question: str, context: dict, language_hint: str) -> str:
    """Accurate local fallback engine over live SQLite context when Gemini is unavailable."""
    q = question.casefold()
    is_hi = language_hint.startswith("hi") or bool(re.search(r"[\u0900-\u097F]", question)) or any(
        w in q for w in ("mera", "meri", "mere", "batao", "dikhao", "kya", "kitna", "kitne", "aaj", "hai", "kaise", "kamai")
    )
    ml = context["ml_forecast"]
    items = ml["items"]
    total_units = context["total_stock_units"]
    alerts = context["alerts_summary"]
    batches = context["batches"]

    # 1. Specific product query FIRST so "gopal namkeen ka expiry" talks about GOPAL NAMKEEN directly
    matched_batches = _find_matching_batches(question, batches)
    if matched_batches and not any(k in q for k in ("all product", "sab product", "all item", "sabhi")):
        parts = []
        for b in matched_batches[:3]:
            sku = str(b["sku_id"])
            qty = float(b["qty_remaining"] or 0)
            exp = b.get("expiry_date") or ("expiry date record nahi hai" if is_hi else "no expiry date recorded")
            fc_item = next((i for i in items if i["sku"].casefold() == sku.casefold()), None)
            if is_hi:
                line = f"{sku} (Batch {b['batch_code']}): {qty:g} units {b['zone_id']} mein hain, expiry: {exp}."
                if fc_item:
                    line += (
                        f" {ml['seasonal_event']} mein +{fc_item['growth_pct']:.0f}% demand growth chance hai, "
                        f"30 din ka estimate {fc_item['forecast_30d']:.0f} units ({fc_item['days_of_cover']} din chalega), class {fc_item['abc_xyz']}."
                    )
            else:
                line = f"{sku} (Batch {b['batch_code']}): {qty:g} units in {b['zone_id']}, expiry: {exp}."
                if fc_item:
                    line += (
                        f" Seasonal forecast for {ml['seasonal_event']}: +{fc_item['growth_pct']:.0f}% growth chance, "
                        f"~{fc_item['forecast_30d']:.0f} units/30d ({fc_item['days_of_cover']}d cover), class {fc_item['abc_xyz']}."
                    )
            parts.append(line)
        return " ".join(parts)

    # 2. ML Insights / Forecasting / Growth / Profit
    if any(k in q for k in ("ml", "insight", "forecast", "predict", "growth", "season", "profit", "kamai", "bhavishya", "model", "abc", "reorder", "rop")):
        if not items:
            return (
                "Abhi database mein koi inventory nahi hai, isliye ML forecast nahi ban sakta."
                if is_hi
                else "There is no inventory in your database yet, so no ML insights can be generated."
            )
        top = items[0]
        total_profit = sum(float(i["expected_profit_inr"] or 0) for i in items)
        total_risk = sum(float(i["stockout_risk_inr"] or 0) for i in items)
        parts = [
            (
                f"Aapke ML Insights ({ml['seasonal_event']}): {len(items)} products track ho rahe hain. "
                f"Top item {top['sku']} hai — {top['growth_pct']:.0f}% demand growth chance, "
                f"30 din mein lagbhag {top['forecast_30d']:.0f} units bikein ge, "
                f"stock {top['stock']:.0f} hai ({top['days_of_cover']} din chalega), class {top['abc_xyz']}. "
                f"Kul estimated 30-day profit ₹{total_profit:,.0f} aur stockout risk ₹{total_risk:,.0f} hai."
            )
            if is_hi
            else (
                f"Your ML Insights for {ml['seasonal_event']}: {len(items)} product(s) tracked. "
                f"Top product is {top['sku']} with +{top['growth_pct']:.0f}% seasonal growth chance, "
                f"estimated {top['forecast_30d']:.0f} units demand over 30 days, "
                f"{top['stock']:.0f} units in stock ({top['days_of_cover']}d cover), ABC/XYZ class {top['abc_xyz']}. "
                f"Total estimated 30-day profit is ₹{total_profit:,.0f} and stockout risk is ₹{total_risk:,.0f}."
            )
        ]
        if len(items) > 1:
            second = items[1]
            parts.append(
                f"Next: {second['sku']} ({second['stock']:.0f} in stock, ROP {second['reorder_point']:.0f})."
            )
        return " ".join(parts)

    # 3. Alerts / Expiry / Full / Low Stock
    if any(k in q for k in ("alert", "expir", "low", "kam", "full", "bhar", "warning", "danger")):
        if alerts["total"] == 0:
            return "Sab theek hai — abhi koi active alert nahi hai." if is_hi else "All clear — you have no active alerts right now."
        top_alerts = "; ".join(f"{a['title']} ({a['detail']})" for a in alerts["alerts"][:3])
        return (
            f"Abhi {alerts['total']} active alert hain: {top_alerts}."
            if is_hi
            else f"You have {alerts['total']} active alert(s): {top_alerts}."
        )

    # 4. Trucks / Delivery / Late / Orders
    if any(k in q for k in ("truck", "late", "deliver", "dispatch", "order", "route", "bheja")):
        late_n = alerts["late_truck_count"]
        orders = context["recent_orders"]
        if not orders and late_n == 0:
            return (
                f"Koi late truck nahi hai. {context['trucks_available']} trucks available hain."
                if is_hi
                else f"No late trucks right now. {context['trucks_available']} trucks are available for dispatch."
            )
        latest = orders[0] if orders else None
        extra = f" Latest order: {latest['order_id']} for {latest['customer']} ({latest['status']}, ETA {latest['eta']})." if latest else ""
        return f"{late_n} late truck(s), {context['trucks_on_trip']} on-trip, {context['trucks_available']} available.{extra}"

    # 5. Mandi / Market Prices
    if any(k in q for k in ("mandi", "bhav", "market", "rate", "price")):
        mandi = context["mandi_feed"]
        if not mandi["items"]:
            return (
                "Aapke current stock mein mandi commodity match nahi hua (wheat, rice, onion, tomato, pulses, mustard)."
                if is_hi
                else "No mandi commodity matches your current inventory (wheat, rice, mustard, pulses, onion, tomato)."
            )
        lines = ", ".join(
            f"{m['commodity_label']} ₹{m['modal_price']}/qtl at {m['best_mandi_name']}"
            for m in mandi["items"][:3]
        )
        return f"Nearby mandi rates for your stock: {lines}."

    # 6. Shops / Godowns
    if any(k in q for k in ("shop", "godown", "warehouse", "dukan", "branch", "location")):
        shops = context["shops_and_godowns"]
        if not shops:
            return "Abhi koi extra shop ya godown add nahi hai." if is_hi else "No extra shops or godowns are added yet."
        names = ", ".join(f"{s['name']} ({s['type']})" for s in shops[:5])
        return f"You have {len(shops)} shop(s)/godown(s): {names}."

    # 7. Default comprehensive live summary (already handled specific product match above)
    if not batches:
        return (
            "Abhi aapke paas koi stock record nahi hai. Naya bill scan karein ya item add karein."
            if is_hi
            else "You currently have no stock records in the database. Scan a bill or add an item to get started."
        )
    stock_list = ", ".join(f"{b['sku_id']}: {float(b['qty_remaining']):g}" for b in batches[:5])
    return (
        f"Aapke paas kul {total_units:g} units stock hai ({stock_list}). "
        f"{alerts['total']} active alert aur {alerts['late_truck_count']} late truck hain. "
        f"ML forecast ke hisab se {items[0]['sku']} mein +{items[0]['growth_pct']:.0f}% demand growth chance hai."
        if is_hi and items
        else (
            f"You have {total_units:g} total units in stock ({stock_list}), "
            f"{alerts['total']} active alert(s), and {alerts['late_truck_count']} late truck(s). "
            + (
                f"Top ML forecast: {items[0]['sku']} (+{items[0]['growth_pct']:.0f}% seasonal growth, {items[0]['days_of_cover']}d cover)."
                if items
                else ""
            )
        )
    )


def answer_question(
    business_id: str,
    question: str,
    *,
    language: str = "auto",
    history: list[dict] | None = None,
) -> dict:
    clean_q = str(question or "").strip()
    if not clean_q:
        raise ValueError("Please ask a question.")
    context = _gather_live_context(business_id, language=language)
    api_key = _load_gemini_key()
    answer = None
    engine = "live_reasoning"
    if api_key:
        answer = _call_gemini(api_key, clean_q, context, language, history=history)
        if answer:
            engine = "gemini_live_db"
    if not answer:
        answer = _local_reasoned_answer(clean_q, context, language)
    # Suggest optional page navigation if directly relevant
    q = clean_q.casefold()
    suggested_route = None
    if any(k in q for k in ("ml", "insight", "forecast", "prediction")):
        suggested_route = "/ml-insights"
    elif any(k in q for k in ("alert", "expir")):
        suggested_route = "/alerts"
    elif any(k in q for k in ("mandi", "bhav")):
        suggested_route = "/mandi-map"
    elif any(k in q for k in ("hisaab", "analytics", "profit", "kamai")):
        suggested_route = "/analytics"
    elif any(k in q for k in ("stock", "inventory")):
        suggested_route = "/inventory"
    elif any(k in q for k in ("truck", "deliver", "dispatch")):
        suggested_route = "/logistics"
    return {
        "question": clean_q,
        "answer": answer,
        "engine": engine,
        "suggested_route": suggested_route,
    }
