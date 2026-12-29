"""Deterministic expiry extraction and transit-aware FEFO allocation."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta
import math
import re


_GS1_DATE = re.compile(r"(?:\(?17\)?)(\d{6})")
_GS1_MFG_DATE = re.compile(r"(?:\(?11\)?)(\d{6})")
_GS1_BATCH = re.compile(r"\(10\)([^()]*)")
_GS1_UNPARENTHESIZED_BATCH = re.compile(r"(?:^|\x1d)10([A-Z0-9-]+)(?=\x1d|$)", re.I)
_LABELED_DATE = re.compile(
    r"(?:EXP(?:IRY)?|USE\s*BY|BEST\s*BEFORE|B\.?\s*B\.?|BB|"
    r"समाप्ति|उपयोग\s*करें)\s*[:#-]?\s*"
    r"(\d{1,4}[./-]\d{1,2}[./-]\d{1,4})",
    re.IGNORECASE,
)
_LABELED_MFG_DATE = re.compile(
    r"(?:MFG|MFD|MANUFACTURED)(?:\s+DATE)?\s*[:#-]?\s*"
    r"(\d{1,4}[./-]\d{1,2}[./-]\d{1,4})",
    re.IGNORECASE,
)


_RELATIVE_PERIOD = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(day|days|d|week|weeks|wk|wks|month|months|mon|mo|year|years|yr|yrs)\s*$",
    re.IGNORECASE,
)


def _add_relative_period(base: date, period_text: str) -> date | None:
    match = _RELATIVE_PERIOD.match(str(period_text or ""))
    if not match:
        return None
    amount = int(round(float(match.group(1))))
    unit = match.group(2).casefold()
    if unit.startswith("d"):
        return base + timedelta(days=amount)
    if unit.startswith("w"):
        return base + timedelta(days=amount * 7)
    if unit.startswith("m"):
        month_index = base.month - 1 + amount
        year = base.year + month_index // 12
        month = month_index % 12 + 1
        day = min(base.day, monthrange(year, month)[1])
        return date(year, month, day)
    if unit.startswith("y"):
        year = base.year + amount
        day = min(base.day, monthrange(year, base.month)[1])
        return date(year, base.month, day)
    return None


def _parse_date(value: object, *, manufacture_date: object = None, expiry_period: object = None) -> date | None:
    if value:
        text = str(value).strip()
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            pass
        if re.fullmatch(r"\d{8}", text):
            try:
                return datetime.strptime(text, "%Y%m%d").date()
            except ValueError:
                pass
        month_year = re.fullmatch(r"(\d{1,2})[./-](\d{4})", text)
        if month_year:
            month, year = int(month_year.group(1)), int(month_year.group(2))
            try:
                return date(year, month, monthrange(year, month)[1])
            except ValueError:
                return None
        for pattern in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%Y/%m/%d", "%d %b %Y", "%d-%b-%Y"):
            try:
                return datetime.strptime(text, pattern).date()
            except ValueError:
                continue
        parts = re.split(r"[./-]", text)
        if len(parts) == 3 and len(parts[0]) == 2 and parts[2] == "00":
            try:
                year, month = int(parts[0]), int(parts[1])
                year += 2000 if year < 70 else 1900
                return date(year, month, monthrange(year, month)[1])
            except ValueError:
                return None
        # Also allow relative duration directly inside value ("4 Days")
        if manufacture_date:
            base = _parse_date(manufacture_date)
            if base:
                computed = _add_relative_period(base, text)
                if computed:
                    return computed
    if expiry_period and manufacture_date:
        base = _parse_date(manufacture_date)
        if base:
            return _add_relative_period(base, str(expiry_period))
    return None


def normalize_expiry_date(
    value: object,
    *,
    manufacture_date: object = None,
    expiry_period: object = None,
) -> tuple[str | None, str | None]:
    """Normalize expiry date to ISO YYYY-MM-DD; return (iso_date, error_reason)."""
    parsed = _parse_date(value, manufacture_date=manufacture_date, expiry_period=expiry_period)
    if parsed is not None:
        return parsed.isoformat(), None
    if value and str(value).strip():
        return None, f"unparseable_expiry_date:{str(value).strip()}"
    if expiry_period and str(expiry_period).strip() and not manufacture_date:
        return None, "missing_manufacture_date_for_expiry_period"
    return None, "missing_expiry_date"


def _gs1_date(value: str) -> date | None:
    if len(value) != 6 or not value.isdigit():
        return None
    year, month, day = int(value[:2]), int(value[2:4]), int(value[4:6])
    year += 2000 if year < 70 else 1900
    if day == 0:
        try:
            day = monthrange(year, month)[1]
        except ValueError:
            return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def storage_class_for(category: str = "", product_name: str = "", explicit: str = "") -> str:
    allowed = {"DAIRY", "FROZEN", "PRODUCE", "PHARMA_COLD", "DRY_GOODS"}
    explicit_value = str(explicit or "").strip().upper()
    if explicit_value in allowed:
        return explicit_value
    text = f"{category} {product_name}".casefold()
    if any(word in text for word in ("milk", "dairy", "yogurt", "curd", "cheese")):
        return "DAIRY"
    if any(word in text for word in ("frozen", "ice cream")):
        return "FROZEN"
    if any(word in text for word in ("produce", "vegetable", "fruit", "fresh")):
        return "PRODUCE"
    if "pharma_cold" in text or "cold chain" in text:
        return "PHARMA_COLD"
    return "DRY_GOODS"


def _fallback_shelf_life(category: str, product_name: str, override: int | None) -> int | None:
    if override is not None:
        try:
            return max(1, int(override))
        except (TypeError, ValueError):
            raise ValueError("shelf_life_days must be a positive integer.")
    text = f"{category} {product_name}".casefold()
    if any(word in text for word in ("milk", "dairy", "yogurt", "curd")):
        return 7
    if any(word in text for word in ("grain", "rice", "atta", "flour", "spice")):
        return 365
    return None


def extract_expiry(
    *,
    barcode: str = "",
    ocr_text: str = "",
    expiry_date: str | None = None,
    expiry_source: str = "",
    expiry_confidence: float | None = None,
    manufacture_date: str | None = None,
    batch_code: str = "",
    category: str = "",
    product_name: str = "",
    storage_class: str = "",
    shelf_life_days: int | None = None,
    temperature_c: float | None = None,
    nominal_temperature_c: float = 4.0,
    q10: float = 2.0,
    captured_on: date | None = None,
) -> dict:
    """Resolve printed dates before OCR or an explicitly marked shelf-life estimate."""
    qr_text = str(barcode or "")
    label_text = str(ocr_text or "")
    gs1_expiry = _GS1_DATE.search(qr_text)
    gs1_mfg = _GS1_MFG_DATE.search(qr_text)
    resolved_expiry = _parse_date(expiry_date)
    source = (expiry_source or "EXPLICIT") if resolved_expiry else ""
    default_confidence = {
        "GS1_AI_17": 0.99,
        "LABEL_OCR": 0.8,
        "INFERRED_ESTIMATE": 0.3,
    }.get(source, 1.0)
    confidence = (
        float(expiry_confidence)
        if resolved_expiry and expiry_confidence is not None
        else default_confidence if resolved_expiry else 0.0
    )
    if not 0 <= confidence <= 1:
        raise ValueError("expiry_confidence must be between 0 and 1.")
    if resolved_expiry is None and gs1_expiry:
        resolved_expiry = _gs1_date(gs1_expiry.group(1))
        source = "GS1_AI_17" if resolved_expiry else ""
        confidence = 0.99 if resolved_expiry else 0.0
    if resolved_expiry is None:
        labeled = _LABELED_DATE.search(label_text)
        candidate = _parse_date(labeled.group(1)) if labeled else None
        if candidate is not None:
            resolved_expiry = candidate
            source = "LABEL_OCR"
            confidence = 0.8
    resolved_mfg = _parse_date(manufacture_date)
    if resolved_mfg is None and gs1_mfg:
        resolved_mfg = _gs1_date(gs1_mfg.group(1))
    if resolved_mfg is None:
        mfg_match = _LABELED_MFG_DATE.search(label_text)
        resolved_mfg = _parse_date(mfg_match.group(1)) if mfg_match else None
    resolved_batch = str(batch_code or "").strip()
    if not resolved_batch:
        batch_match = _GS1_BATCH.search(qr_text) or _GS1_UNPARENTHESIZED_BATCH.search(qr_text)
        resolved_batch = batch_match.group(1).strip() if batch_match else ""

    shelf_life = _fallback_shelf_life(category, product_name, shelf_life_days)
    if resolved_expiry is None and shelf_life is not None:
        resolved_expiry = (resolved_mfg or captured_on or date.today()) + timedelta(days=shelf_life)
        source = "INFERRED_ESTIMATE"
        confidence = 0.3

    effective_expiry = resolved_expiry
    try:
        temperature = float(temperature_c) if temperature_c is not None else None
        nominal_temperature = float(nominal_temperature_c)
        q10_value = float(q10)
    except (TypeError, ValueError):
        raise ValueError("Temperature and Q10 values must be numeric.")
    if (
        not math.isfinite(nominal_temperature)
        or not math.isfinite(q10_value)
        or q10_value < 1
        or q10_value > 10
    ):
        raise ValueError("Q10 must be between 1 and 10 and nominal temperature must be finite.")
    if temperature is not None and not math.isfinite(temperature):
        raise ValueError("temperature_c must be finite.")
    if (
        effective_expiry is not None
        and temperature is not None
        and storage_class_for(category, product_name, storage_class) != "DRY_GOODS"
        and temperature > nominal_temperature
    ):
        remaining_days = max(0.0, (effective_expiry - (captured_on or date.today())).days)
        acceleration = q10_value ** ((temperature - nominal_temperature) / 10.0)
        effective_expiry = (captured_on or date.today()) + timedelta(
            days=max(0.0, remaining_days / acceleration)
        )

    return {
        "expiry_date": resolved_expiry.isoformat() if resolved_expiry else None,
        "effective_expiry_at": effective_expiry.isoformat() if effective_expiry else None,
        "manufacture_date": resolved_mfg.isoformat() if resolved_mfg else None,
        "batch_code": resolved_batch or None,
        "expiry_source": source or "UNKNOWN",
        "expiry_confidence": confidence,
        "storage_class": storage_class_for(category, product_name, storage_class),
        "q10": q10_value if temperature is not None else None,
    }


def estimate_transit(
    *,
    transit_days_p50: float | None = None,
    transit_days_p90: float | None = None,
    distance_km: float | None = None,
    delay_probability: float | None = None,
) -> dict:
    if transit_days_p50 is None:
        transit_days_p50 = max(0.25, float(distance_km) / 400.0) if distance_km else 1.0
    if transit_days_p90 is None:
        transit_days_p90 = max(transit_days_p50, transit_days_p50 * 1.5)
        if distance_km is None:
            transit_days_p90 = max(transit_days_p90, 2.0)
    if transit_days_p50 < 0 or transit_days_p90 < transit_days_p50:
        raise ValueError("Transit P50/P90 must be non-negative and P90 >= P50.")
    if delay_probability is None:
        delay_probability = min(
            0.95,
            max(0.05, (transit_days_p90 - transit_days_p50) / max(transit_days_p90, 1.0)),
        )
    if not 0 <= delay_probability <= 1:
        raise ValueError("delay_probability must be between 0 and 1.")
    return {
        "transit_days_p50": round(float(transit_days_p50), 2),
        "transit_days_p90": round(float(transit_days_p90), 2),
        "delay_probability": round(float(delay_probability), 3),
        "source": "PROVIDED" if distance_km is None else "DISTANCE_ESTIMATE",
    }


def classify_expiry(lot: dict, *, today: date | None = None) -> dict:
    today = today or date.today()
    expiry = _parse_date(lot.get("effective_expiry_at") or lot.get("expiry_date"))
    if expiry is None:
        return {"expiry_status": "UNKNOWN", "days_to_expiry": None}
    days_left = (expiry - today).days
    manufactured = _parse_date(lot.get("manufacture_date"))
    expiry_date = _parse_date(lot.get("expiry_date"))
    shelf_life = (expiry_date - manufactured).days if manufactured and expiry_date else 0
    warning_days = max(2 if lot.get("storage_class") == "DAIRY" else 0, shelf_life * 0.2)
    if days_left < 0:
        status = "EXPIRED"
    elif days_left <= 1:
        status = "CRITICAL"
    elif days_left <= warning_days:
        status = "EXPIRING_SOON"
    else:
        status = "SAFE"
    return {"expiry_status": status, "days_to_expiry": days_left}


def plan_fefo(
    lots: list[dict],
    quantity: float,
    transit: dict,
    *,
    min_shelf_life_days: int = 0,
    today: date | None = None,
    allow_manager_override: bool = False,
) -> dict:
    today = today or date.today()
    transit_p50 = float(transit["transit_days_p50"])
    transit_p90 = float(transit["transit_days_p90"])
    candidates = []
    skipped = []
    for lot in lots:
        expiry = _parse_date(lot.get("effective_expiry_at") or lot.get("expiry_date"))
        if expiry is None:
            skipped.append({
                **lot,
                "reason_codes": ["EXPIRY_UNKNOWN"],
                "reason": "Expiry date is unknown; dispatch needs an owner override.",
            })
            continue
        days_left = (expiry - today).days
        arrival_buffer = days_left - transit_p90 - min_shelf_life_days
        row = {
            **lot,
            "days_to_expiry": days_left,
            "post_delivery_days_left": round(days_left - transit_p50, 2),
            "buffer_after_delivery": round(arrival_buffer, 2),
        }
        if days_left <= transit_p50:
            row["reason_codes"] = ["ARRIVES_EXPIRED"]
            row["reason"] = (
                f"Skipped {lot.get('rack_id')}/{lot.get('bin_code')}: "
                f"expires in {days_left} days, before the {transit_p50:g}-day median trip."
            )
            skipped.append(row)
        elif arrival_buffer < 0:
            row["reason_codes"] = ["SHORT_SHELF_LIFE_ON_ARRIVAL"]
            row["reason"] = "Remaining shelf life is below the customer arrival requirement."
            skipped.append(row)
        else:
            row["reason_codes"] = ["SAFE_FEFO"]
            candidates.append(row)

    if allow_manager_override:
        overridden = [
            row for row in skipped
            if row["reason_codes"] != ["EXPIRY_UNKNOWN"]
        ]
        for row in overridden:
            row["reason_codes"].append("MANAGER_OVERRIDE")
        candidates.extend(overridden)
        skipped = [row for row in skipped if row["reason_codes"] == ["EXPIRY_UNKNOWN"]]
    candidates.sort(key=lambda row: (row["days_to_expiry"], row["rack_id"], row["bin_code"]))
    remaining = float(quantity)
    chosen = []
    for lot in candidates:
        available = max(0.0, float(lot.get("qty_remaining", 0)))
        picked = min(remaining, available)
        if picked <= 0:
            continue
        chosen.append({
            "lot_id": lot["lot_id"],
            "sku_id": lot["sku_id"],
            "batch_code": lot["batch_code"],
            "zone_id": lot["zone_id"],
            "rack_id": lot["rack_id"],
            "bin_code": lot["bin_code"],
            "quantity": picked,
            "expiry_date": lot.get("expiry_date"),
            "days_to_expiry": lot["days_to_expiry"],
            "post_delivery_days_left": lot["post_delivery_days_left"],
            "buffer_after_delivery": lot["buffer_after_delivery"],
            "reason_codes": lot["reason_codes"],
        })
        remaining -= picked
        if remaining <= 1e-9:
            break
    warnings = []
    if remaining > 1e-9:
        warnings.append(f"Only {quantity - remaining:g} of {quantity:g} requested units pass expiry checks.")
    if skipped:
        warnings.extend(row["reason"] for row in skipped)
    risk_badge = "RED" if remaining > 1e-9 else "YELLOW" if skipped else "GREEN"
    if chosen:
        first = chosen[0]
        explanation_line = (
            f"Pick {sum(row['quantity'] for row in chosen):g} from "
            f"{first['rack_id']}/{first['bin_code']} first; it expires in "
            f"{first['days_to_expiry']} days and has {first['post_delivery_days_left']:g} "
            f"days left after median transit."
        )
    else:
        explanation_line = "No lot meets the transit and minimum shelf-life requirement."
    return {
        "chosen_lots": chosen,
        "skipped_lots": skipped,
        "unfilled_quantity": max(0.0, remaining),
        "risk_badge": risk_badge,
        "warnings": warnings,
        "explanation": {
            "line": explanation_line,
            "reason_codes": list(dict.fromkeys(
                code for lot in chosen + skipped for code in lot.get("reason_codes", [])
            )),
            "inputs": {
                "transit_days_p50": transit_p50,
                "transit_days_p90": transit_p90,
                "delay_probability": float(transit["delay_probability"]),
                "min_shelf_life_days": min_shelf_life_days,
                "requested_quantity": float(quantity),
            },
        },
    }


def allocate_dispatch_batches(
    lots: list[dict],
    requested_qty: float,
    *,
    reference_date: date | str | None = None,
    buyer_avg_daily_take_units: float | None = None,
    avg_daily_sales_units: float | None = None,
    unit_cost_inr: float = 0.0,
    shelf_life_days_total: int | None = None,
    route_name: str | None = None,
    buyer_name: str | None = None,
    strict_buyer_contract: bool = False,
    min_shelf_life_days: int = 0,
    transit_days_p50: float = 0.0,
) -> dict:
    """Multi-factor perishable batch allocator with FEFO, velocity match, and rupee value-at-risk.

    Only hard-blocks expired lots (days_left < 0). Short-dated non-expired lots remain eligible
    unless strict_buyer_contract=True. Missing/unparseable expiry dates are surfaced separately
    in needs_review and rejected_batches without being miscounted as expired.
    """
    ref_date = (
        reference_date
        if isinstance(reference_date, date)
        else _parse_date(reference_date) or date.today()
    )
    requested = float(requested_qty)
    cost_per_unit = max(0.0, float(unit_cost_inr or 0.0))
    daily_sales = max(0.0, float(avg_daily_sales_units or 0.0))
    buyer_daily_take = (
        max(0.0, float(buyer_avg_daily_take_units))
        if buyer_avg_daily_take_units is not None
        else None
    )
    route_label = (route_name or buyer_name or "assigned route").strip()

    eligible: list[dict] = []
    rejected_batches: list[dict] = []
    needs_review: list[dict] = []
    warnings: list[str] = []

    for lot in lots:
        batch_no = str(lot.get("batch_code") or lot.get("batch_no") or lot.get("lot_id") or "UNKNOWN")
        qty_on_hand = max(0.0, float(lot.get("qty_remaining", lot.get("qty_on_hand", 0)) or 0.0))
        mfd_raw = lot.get("manufacture_date") or lot.get("mfd_on") or lot.get("MFDON")
        mfd_date = _parse_date(mfd_raw)
        raw_expiry = lot.get("effective_expiry_at") or lot.get("expiry_date")
        expiry_period = lot.get("expiry_period") or lot.get("EXPIRYPERIOD")

        iso_expiry, parse_err = normalize_expiry_date(
            raw_expiry,
            manufacture_date=mfd_raw,
            expiry_period=expiry_period,
        )

        if qty_on_hand <= 0:
            rejected_batches.append({
                "lot_id": lot.get("lot_id"),
                "batch_no": batch_no,
                "expiry_date": iso_expiry,
                "days_left": (date.fromisoformat(iso_expiry) - ref_date).days if iso_expiry else None,
                "qty_on_hand": 0.0,
                "reason": "zero_stock",
            })
            continue

        if iso_expiry is None:
            review_row = {
                "lot_id": lot.get("lot_id"),
                "batch_no": batch_no,
                "sku_id": lot.get("sku_id"),
                "qty_on_hand": qty_on_hand,
                "zone_id": lot.get("zone_id"),
                "rack_id": lot.get("rack_id"),
                "bin_code": lot.get("bin_code"),
                "raw_expiry": raw_expiry,
                "reason": "missing_expiry_date",
                "detail": parse_err or "missing_expiry_date",
            }
            needs_review.append(review_row)
            rejected_batches.append({
                "lot_id": lot.get("lot_id"),
                "batch_no": batch_no,
                "expiry_date": None,
                "days_left": None,
                "qty_on_hand": qty_on_hand,
                "reason": "missing_expiry_date",
            })
            warnings.append(
                f"Batch {batch_no} ({qty_on_hand:g} units) needs review: missing or unparseable expiry date."
            )
            continue

        expiry_dt = date.fromisoformat(iso_expiry)
        days_left = (expiry_dt - ref_date).days

        if days_left < 0:
            rejected_batches.append({
                "lot_id": lot.get("lot_id"),
                "batch_no": batch_no,
                "expiry_date": iso_expiry,
                "days_left": days_left,
                "qty_on_hand": qty_on_hand,
                "reason": "expired",
            })
            warnings.append(
                f"Batch {batch_no} rejected (expired {abs(days_left)} day(s) ago on {iso_expiry})."
            )
            continue

        # Strict contract check only when explicitly enabled
        required_days = max(int(min_shelf_life_days or 0), math.ceil(float(transit_days_p50 or 0)))
        if strict_buyer_contract and days_left < required_days:
            rejected_batches.append({
                "lot_id": lot.get("lot_id"),
                "batch_no": batch_no,
                "expiry_date": iso_expiry,
                "days_left": days_left,
                "qty_on_hand": qty_on_hand,
                "reason": "buyer_velocity_mismatch",
            })
            warnings.append(
                f"Batch {batch_no} rejected (strict contract requires {required_days}d; only {days_left}d left)."
            )
            continue

        # Compute multi-factor metrics
        derived_shelf_life = (
            (expiry_dt - mfd_date).days
            if mfd_date and expiry_dt > mfd_date
            else int(shelf_life_days_total)
            if shelf_life_days_total
            else max(days_left, 7 if lot.get("storage_class") == "DAIRY" else 30)
        )
        total_life = max(1, derived_shelf_life)
        remaining_life_pct = round(min(100.0, max(0.0, (days_left / total_life) * 100.0)), 1)

        lot_cost = float(lot.get("unit_cost") or lot.get("unit_cost_inr") or cost_per_unit)
        est_unsold = max(0.0, qty_on_hand - (daily_sales * max(0, days_left)))
        value_at_risk_inr = round(est_unsold * lot_cost, 2)

        buyer_sellable_qty = (
            round(buyer_daily_take * max(0, days_left), 2)
            if buyer_daily_take is not None
            else None
        )
        can_buyer_absorb = (
            True
            if buyer_sellable_qty is None
            else buyer_sellable_qty >= min(qty_on_hand, requested)
        )

        # Transparent score (0-100): FEFO + absorption + risk + low life urgency
        fefo_component = max(0.0, 40.0 - min(days_left, 40))
        absorb_component = 25.0 if can_buyer_absorb else 0.0
        risk_component = min(20.0, value_at_risk_inr / 500.0) if value_at_risk_inr > 0 else 0.0
        life_component = max(0.0, 15.0 * (1.0 - remaining_life_pct / 100.0))
        score = round(min(100.0, fefo_component + absorb_component + risk_component + life_component), 2)

        eligible.append({
            **lot,
            "batch_no": batch_no,
            "qty_on_hand": qty_on_hand,
            "expiry_date": iso_expiry,
            "days_left": days_left,
            "shelf_life_days_total": total_life,
            "remaining_life_pct": remaining_life_pct,
            "buyer_sellable_qty": buyer_sellable_qty,
            "can_buyer_absorb": can_buyer_absorb,
            "est_unsold": round(est_unsold, 2),
            "value_at_risk_inr": value_at_risk_inr,
            "score": score,
            "push_fast_route": remaining_life_pct < 30.0 or days_left <= 2,
        })

    # Ranking hierarchy:
    # 1. Eligible non-expired (already filtered)
    # 2. Buyer can absorb before expiry
    # 3. Earliest expiry_date (FEFO)
    # 4. Highest value_at_risk_inr
    # 5. Lowest remaining_life_pct
    eligible.sort(key=lambda b: (
        0 if b["can_buyer_absorb"] else 1,
        b["expiry_date"],
        -b["value_at_risk_inr"],
        b["remaining_life_pct"],
        str(b.get("lot_id") or b["batch_no"]),
    ))

    # Strict pure-FEFO order for compliance tracking
    earliest_eligible_expiry = min((b["expiry_date"] for b in eligible), default=None)

    remaining = requested
    allocated_batches: list[dict] = []
    chosen_lots: list[dict] = []
    for batch in eligible:
        if remaining <= 1e-9:
            break
        allocated = min(remaining, batch["qty_on_hand"])
        if allocated <= 0:
            continue
        notes = []
        if batch["push_fast_route"]:
            notes.append("Push / Fast Route Only")
        if batch["days_left"] <= 2:
            warnings.append(
                f"Batch {batch['batch_no']} has only {batch['days_left']} day(s) left—matched to {route_label}."
            )
            notes.append(f"short-dated ({batch['days_left']}d left)")
        elif batch["remaining_life_pct"] < 30.0:
            warnings.append(
                f"Batch {batch['batch_no']} has {batch['remaining_life_pct']}% shelf life left—Push / Fast Route Only."
            )
        if batch["buyer_sellable_qty"] is not None and not batch["can_buyer_absorb"]:
            warnings.append(
                f"Batch {batch['batch_no']} ({allocated:g} units) exceeds buyer sellable capacity ({batch['buyer_sellable_qty']:g} units before expiry)."
            )
        reason_parts = [f"FEFO ({batch['days_left']}d left)"]
        if batch["can_buyer_absorb"] and batch["buyer_sellable_qty"] is not None:
            reason_parts.append(f"buyer absorbable ({batch['buyer_sellable_qty']:g}u)")
        if batch["value_at_risk_inr"] > 0:
            reason_parts.append(f"₹{batch['value_at_risk_inr']:,.0f} at risk")
        if notes:
            reason_parts.append("; ".join(notes))

        allocated_entry = {
            "lot_id": batch.get("lot_id"),
            "batch_no": batch["batch_no"],
            "batch_code": batch["batch_no"],
            "sku_id": batch.get("sku_id"),
            "zone_id": batch.get("zone_id"),
            "rack_id": batch.get("rack_id"),
            "bin_code": batch.get("bin_code"),
            "qty_allocated": round(allocated, 4),
            "expiry_date": batch["expiry_date"],
            "days_left": batch["days_left"],
            "remaining_life_pct": batch["remaining_life_pct"],
            "value_at_risk_inr": batch["value_at_risk_inr"],
            "buyer_sellable_qty": batch["buyer_sellable_qty"],
            "push_fast_route": batch["push_fast_route"],
            "score": batch["score"],
            "reason": " · ".join(reason_parts),
        }
        allocated_batches.append(allocated_entry)
        chosen_lots.append({
            "lot_id": batch.get("lot_id"),
            "sku_id": batch.get("sku_id"),
            "batch_code": batch["batch_no"],
            "batch_no": batch["batch_no"],
            "zone_id": batch.get("zone_id"),
            "rack_id": batch.get("rack_id"),
            "bin_code": batch.get("bin_code"),
            "quantity": round(allocated, 4),
            "expiry_date": batch["expiry_date"],
            "days_to_expiry": batch["days_left"],
            "days_left": batch["days_left"],
            "post_delivery_days_left": round(batch["days_left"] - float(transit_days_p50 or 0), 2),
            "value_at_risk_inr": batch["value_at_risk_inr"],
            "remaining_life_pct": batch["remaining_life_pct"],
            "score": batch["score"],
            "reason_codes": (
                ["PUSH_FAST_ROUTE", "FEFO_ELIGIBLE"]
                if batch["push_fast_route"]
                else ["SAFE_FEFO"]
            ),
            "reason": allocated_entry["reason"],
        })
        remaining -= allocated

    shortfall_qty = round(max(0.0, remaining), 4)
    fefo_compliant = bool(
        allocated_batches
        and earliest_eligible_expiry is not None
        and allocated_batches[0]["expiry_date"] == earliest_eligible_expiry
    )

    if shortfall_qty > 1e-9:
        rej_summary = ", ".join(
            f"{r['batch_no']}: {r['reason']}" + (f" ({r['days_left']}d)" if r.get("days_left") is not None else "")
            for r in rejected_batches
        ) or "no stock records found"
        warnings.insert(
            0,
            f"Dispatched {requested - shortfall_qty:g} of {requested:g} units (shortfall: {shortfall_qty:g}). "
            f"Rejected/unavailable batches — {rej_summary}.",
        )

    risk_badge = (
        "RED" if shortfall_qty > 1e-9 or not allocated_batches
        else "YELLOW" if any(b["push_fast_route"] for b in allocated_batches) or needs_review
        else "GREEN"
    )
    if allocated_batches:
        first = allocated_batches[0]
        explanation_line = (
            f"Allocated {requested - shortfall_qty:g}/{requested:g} units starting with "
            f"batch {first['batch_no']} ({first['days_left']}d left, score {first['score']})."
        )
    else:
        explanation_line = (
            warnings[0] if warnings else "No eligible non-expired batches available for dispatch."
        )

    return {
        "reference_date": ref_date.isoformat(),
        "allocated_batches": allocated_batches,
        "chosen_lots": chosen_lots,
        "shortfall_qty": shortfall_qty,
        "unfilled_quantity": shortfall_qty,
        "needs_review": needs_review,
        "rejected_batches": rejected_batches,
        "skipped_lots": rejected_batches,
        "warnings": warnings,
        "FEFO_compliant": fefo_compliant,
        "risk_badge": risk_badge,
        "explanation": {
            "line": explanation_line,
            "reason_codes": list(dict.fromkeys(
                code for lot in chosen_lots for code in lot.get("reason_codes", [])
            )),
            "inputs": {
                "reference_date": ref_date.isoformat(),
                "requested_quantity": requested,
                "strict_buyer_contract": strict_buyer_contract,
                "buyer_avg_daily_take_units": buyer_daily_take,
                "avg_daily_sales_units": daily_sales,
                "unit_cost_inr": cost_per_unit,
            },
        },
    }
