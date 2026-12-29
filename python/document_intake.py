"""Heuristic bill and challan classification for locally OCR'd document text."""

from __future__ import annotations

import re
from difflib import SequenceMatcher


_IN_HEADER_SIGNALS = (
    (r"\b(?:purchase\s+(?:bill|invoice|order)|supplier\s+bill|vendor\s+bill)\b", 0.48, "purchase_header"),
    (r"\b(?:goods\s+received|received\s+from|gstin\s+of\s+vendor)\b", 0.36, "supplier_receipt_header"),
)
_OUT_HEADER_SIGNALS = (
    (r"\b(?:delivery\s+challan|customer\s+challan|sales\s+invoice|dispatch\s+(?:memo|note|challan))\b", 0.48, "dispatch_header"),
    (r"\b(?:goods\s+out|outward|sold\s+to|ship\s+to|deliver\s+to|consignee)\b", 0.34, "retailer_delivery_header"),
)
_AMOUNT = r"(?:(?:₹|rs\.?|inr)\s*)?[\d,]+(?:\.\d{1,2})?"
_UNIT_TOKENS = (
    r"pieces?|pcs?|pc|boxes?|box|cases?|case|"
    r"cartons?|carton|kgs?|grams?|gms?|gm|g|litres?|liters?|ltrs?|ltr|l|ml|"
    r"strips?|packs?|pack|pkts?|pkt|packets?|packet|bags?|bag|"
    r"btls?|bottles?|bottle|tins?|tin|jars?|jar|dozens?|dz|nos\.?|no\.?|"
    r"units?|unit|qtls?|qtl|quintals?|trays?|tray|crates?|crate|"
    r"bundles?|bundle|bori|peti"
)
_SERIAL_PREFIX = re.compile(r"^\s*\d{1,3}\s*[.)\]]\s*")
_ITEM_LINE = re.compile(
    rf"^(?P<label>.+?)\s+(?P<quantity>\d+(?:\.\d+)?)"
    rf"\s*(?P<unit>{_UNIT_TOKENS})?"
    rf"(?:\s*(?:@|x|×|-|\|)?\s*(?P<unit_cost>{_AMOUNT}))?"
    rf"(?:\s+{_AMOUNT})*"
    rf"(?:\s*(?:%|\|-|/-))?$",
    re.IGNORECASE,
)
_ITEM_INLINE_LABELED = re.compile(
    rf"^(?P<label>.+?)\s+(?:qty|quantity|qnty|nos\.?)\s*[:=-]?\s*"
    rf"(?P<quantity>\d+(?:\.\d+)?)\s*(?P<unit>{_UNIT_TOKENS})?"
    rf"(?:.*?(?:rate|price|mrp)?\s*[:=@]?\s*(?P<unit_cost>{_AMOUNT}))?",
    re.IGNORECASE,
)
_LABEL_ONLY_ITEM = re.compile(
    r"^\s*(?:product(?:\s+name)?|item(?:\s+name)?|particulars|description|goods)"
    r"\s*[:#-]\s*(.+?)\s*$",
    re.I,
)
_LABEL_ONLY_QTY = re.compile(
    rf"^\s*(?:qty|quantity|qnty|count|units?)\s*[:#=-]\s*"
    rf"(?P<quantity>\d+(?:\.\d+)?)\s*(?P<unit>{_UNIT_TOKENS})?",
    re.I,
)
_LABEL_ONLY_RATE = re.compile(
    rf"^\s*(?:rate|unit\s+cost|unit\s+price|price|mrp)\s*[:#=-]\s*(?P<unit_cost>{_AMOUNT})",
    re.I,
)
_TOTAL_LINE = re.compile(r"\b(grand\s+total|net\s+total|invoice\s+total|total\s+amount|amount\s+due|sub\s*total|total)\b", re.I)
_NON_ITEM_LINE = re.compile(
    r"^\s*(?:tax\s+invoice|invoice\s*(?:no|#|number|date)?|bill\s*(?:no|#|number|date)?|"
    r"challan\s*(?:no|#|number|date)?|date\b|dated\b|time\b|phone\b|ph\.?\b|mob(?:ile)?\b|"
    r"tel\.?\b|email\b|address\b|addr\.?\b|gstin\b|gst\s*(?:no|#|%)?|cgst\b|sgst\b|igst\b|"
    r"pan\b|hsn\b|sac\b|supplier\b|vendor\b|seller\b|customer\b|consignee\b|billed\s+to\b|"
    r"ship\s+to\b|deliver\s+to\b|sold\s+to\b|received\s+from\b|from\s*[:#-]|"
    r"subtotal\b|discount\b|round\s*off\b|balance\b|amount\s+paid\b|paid\b|due\b|"
    r"page\s*\d+|sr\.?\s*no|s\.?\s*no|sl\.?\s*no|terms\b|bank\b|ifsc\b|account\b|"
    r"signature\b|authorized\b|thank\s+you\b|purchase\s+(?:bill|invoice|order)\b|"
    r"delivery\s+challan\b|sales\s+invoice\b|dispatch\s+(?:memo|note|challan)\b)",
    re.I,
)
_FIELD_PATTERNS = {
    "supplier": re.compile(
        r"^\s*(?:supplier(?:\s+name)?|vendor(?:\s+name)?|seller(?:\s+name)?|"
        r"received\s+from|from)\s*[:#-]\s*(.+?)\s*$",
        re.I,
    ),
    "customer": re.compile(
        r"^\s*(?:customer(?:\s+name)?|ship\s+to|deliver\s+to|sold\s+to|consignee)"
        r"\s*[:#-]\s*(.+?)\s*$",
        re.I,
    ),
    "billed_to": re.compile(
        r"^\s*billed\s+to\s*[:#-]\s*(.+?)\s*$",
        re.I,
    ),
}
_PRODUCT_CODE = re.compile(
    r"^(?P<code>(?:SKU[-_ ]?[A-Z0-9][A-Z0-9._/-]*|PD\d{4,}|[A-Z]{2,}[-_]\d{2,}))"
    r"(?:\s+(?P<name>.+))?$",
    re.I,
)


def _clean_label(raw: str) -> str:
    label = _SERIAL_PREFIX.sub("", raw).strip(" :|-,\t")
    # Strip trailing standalone HSN/code columns like "Basmati Rice 1006"
    label = re.sub(r"\s+\b\d{4,8}\b$", "", label).strip(" :|-,\t")
    # Collapse OCR whitespace
    return re.sub(r"\s{2,}", " ", label)


def _build_item(label: str, quantity: float, unit: str = "", unit_cost_raw: str | None = None) -> dict | None:
    cleaned = _clean_label(label)
    if not cleaned or not re.search(r"[A-Za-z\u0900-\u097F]", cleaned):
        return None
    if len(cleaned) > 120 or quantity <= 0:
        return None
    code_match = _PRODUCT_CODE.match(cleaned)
    sku_code = code_match.group("code").strip() if code_match else None
    item_name = (
        code_match.group("name").strip()
        if code_match and code_match.group("name")
        else cleaned
    )
    item = {
        "sku_code": sku_code,
        "name": item_name,
        "quantity": float(quantity),
        "unit": (unit or "").casefold().rstrip("."),
    }
    if unit_cost_raw:
        try:
            cost = _amount_value(unit_cost_raw)
            if cost >= 0:
                item["rate"] = cost
                item["unit_cost"] = cost
        except ValueError:
            pass
    return item


def _parse_pipe_or_tab_line(line: str) -> dict | None:
    if "|" not in line and "\t" not in line:
        return None
    sep = "|" if "|" in line else "\t"
    parts = [part.strip() for part in line.split(sep) if part.strip()]
    if len(parts) < 2:
        return None
    # Drop leading serial number column
    if re.fullmatch(r"\d{1,3}[.)]?", parts[0]):
        parts = parts[1:]
    if len(parts) < 2:
        return None
    label = parts[0]
    if not re.search(r"[A-Za-z\u0900-\u097F]", label):
        return None
    if re.fullmatch(r"(?:item|product|description|particulars|name)", label, re.I):
        return None
    quantity = None
    unit = ""
    unit_cost_raw = None
    for part in parts[1:]:
        qty_match = re.fullmatch(rf"(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>{_UNIT_TOKENS})?", part, re.I)
        if quantity is None and qty_match:
            val = float(qty_match.group("qty"))
            # Skip obvious 4-8 digit HSN codes when looking for quantity
            if not (qty_match.group("unit") is None and val >= 1000 and "." not in qty_match.group("qty")):
                quantity = val
                unit = qty_match.group("unit") or ""
                continue
        if quantity is not None and not unit and re.fullmatch(_UNIT_TOKENS, part, re.I):
            unit = part
            continue
        if unit_cost_raw is None and re.fullmatch(_AMOUNT, part, re.I):
            unit_cost_raw = part
    if quantity is None:
        return None
    return _build_item(label, quantity, unit, unit_cost_raw)


def _amount_value(value: str) -> float:
    return float(value.replace(",", "").replace("₹", "").strip())


def _normalized(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _party_match(party_name: str | None, identifiers: list[str], known_parties: list[dict | str]) -> dict | None:
    candidates = []
    for party in known_parties:
        record = {"name": party} if isinstance(party, str) else party
        name = str(record.get("name") or record.get("supplier_name") or record.get("customer_name") or "")
        normalized_name = _normalized(name)
        if party_name and normalized_name:
            candidate_name = _normalized(party_name)
            similarity = SequenceMatcher(None, candidate_name, normalized_name).ratio()
            if candidate_name == normalized_name or (
                min(len(candidate_name), len(normalized_name)) >= 5
                and (candidate_name in normalized_name or normalized_name in candidate_name)
            ) or similarity >= 0.92:
                candidates.append((similarity, record))
        party_identifiers = {
            _normalized(record.get(key))
            for key in ("phone", "gstin")
            if record.get(key)
        }
        if party_identifiers.intersection(_normalized(value) for value in identifiers):
            candidates.append((1.0, record))
    return max(candidates, key=lambda match: match[0])[1] if candidates else None


def classify_document(
    ocr_text: str,
    *,
    known_suppliers: list[dict | str] | None = None,
    known_customers: list[dict | str] | None = None,
    business_name: str | None = None,
    last_purchase_costs: dict[str, float] | None = None,
) -> dict:
    """Score OCR headers, known parties, and purchase rates to infer stock direction."""
    text = "\n".join(line.strip() for line in ocr_text.splitlines() if line.strip())
    if len(text) < 10:
        raise ValueError("The scanned document text is too short to classify.")

    lowered = text.casefold()
    fields = {"supplier": None, "customer": None, "billed_to": None}
    for line in text.splitlines():
        for field_name, pattern in _FIELD_PATTERNS.items():
            match = pattern.match(line)
            if match and not fields[field_name]:
                fields[field_name] = match.group(1).strip()

    phone_values = re.findall(r"(?<!\d)(?:\+?91[- ]?)?[6-9]\d{9}(?!\d)", text)
    gstin_values = re.findall(
        r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]\b",
        text,
        re.I,
    )
    identifiers = phone_values + gstin_values
    in_signals = []
    out_signals = []
    for pattern, weight, name in _IN_HEADER_SIGNALS:
        if re.search(pattern, lowered):
            in_signals.append({"name": name, "weight": weight})
    for pattern, weight, name in _OUT_HEADER_SIGNALS:
        if re.search(pattern, lowered):
            out_signals.append({"name": name, "weight": weight})
    if fields["supplier"]:
        in_signals.append({"name": "supplier_party_label", "weight": 0.16})
    if fields["customer"]:
        out_signals.append({"name": "customer_party_label", "weight": 0.16})
    if re.search(r"\btax\s+invoice\b", lowered):
        if fields["supplier"]:
            in_signals.append({"name": "tax_invoice_supplier", "weight": 0.12})
        elif fields["customer"]:
            out_signals.append({"name": "tax_invoice_customer", "weight": 0.12})
    if (
        fields["billed_to"]
        and business_name
        and _normalized(fields["billed_to"]) == _normalized(business_name)
    ):
        in_signals.append({"name": "billed_to_own_business", "weight": 0.42})

    supplier_match = _party_match(
        fields["supplier"] or fields["billed_to"],
        identifiers,
        known_suppliers or [],
    )
    customer_match = _party_match(
        fields["customer"] or fields["billed_to"],
        identifiers,
        known_customers or [],
    )
    if supplier_match:
        in_signals.append({"name": "known_supplier_match", "weight": 0.30})
        fields["supplier"] = (
            fields["supplier"]
            or supplier_match.get("name")
            or supplier_match.get("supplier_name")
        )
    if customer_match:
        out_signals.append({"name": "known_customer_match", "weight": 0.30})
        fields["customer"] = (
            fields["customer"]
            or customer_match.get("name")
            or customer_match.get("customer_name")
        )

    items = []
    total_amount = None
    pending_label: str | None = None
    pending_qty: tuple[float, str] | None = None
    pending_rate: str | None = None

    def flush_pending() -> None:
        nonlocal pending_label, pending_qty, pending_rate
        if pending_label and pending_qty:
            built = _build_item(pending_label, pending_qty[0], pending_qty[1], pending_rate)
            if built:
                items.append(built)
        pending_label = None
        pending_qty = None
        pending_rate = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _TOTAL_LINE.search(line):
            amounts = re.findall(_AMOUNT, line)
            if amounts:
                try:
                    total_amount = _amount_value(amounts[-1])
                except ValueError:
                    pass
            continue
        # Handle key/value multi-line items: "Product: Milk", "Qty: 12 pcs", "Rate: 50"
        labeled_item = _LABEL_ONLY_ITEM.match(line)
        if labeled_item:
            flush_pending()
            pending_label = labeled_item.group(1).strip()
            continue
        labeled_qty = _LABEL_ONLY_QTY.match(line)
        if labeled_qty:
            qty_val = float(labeled_qty.group("quantity"))
            unit_val = labeled_qty.group("unit") or ""
            pending_qty = (qty_val, unit_val)
            if pending_label:
                flush_pending()
            continue
        labeled_rate = _LABEL_ONLY_RATE.match(line)
        if labeled_rate and items and items[-1].get("unit_cost") is None:
            try:
                rate_val = _amount_value(labeled_rate.group("unit_cost"))
                items[-1]["rate"] = rate_val
                items[-1]["unit_cost"] = rate_val
            except ValueError:
                pass
            continue
        if _NON_ITEM_LINE.search(line):
            continue
        # Try table (pipe/tab) rows first
        parsed = _parse_pipe_or_tab_line(line)
        if parsed:
            flush_pending()
            items.append(parsed)
            continue
        # Try inline labeled quantity: "Basmati Rice Qty: 5 bori Rate: 1200"
        inline_match = _ITEM_INLINE_LABELED.match(_SERIAL_PREFIX.sub("", line))
        if inline_match:
            parsed = _build_item(
                inline_match.group("label"),
                float(inline_match.group("quantity")),
                inline_match.group("unit") or "",
                inline_match.group("unit_cost"),
            )
            if parsed:
                flush_pending()
                items.append(parsed)
                continue
        # Try standard single-line item pattern (tolerating serial prefixes and trailing columns)
        candidate_line = _SERIAL_PREFIX.sub("", line)
        match = _ITEM_LINE.match(candidate_line)
        if not match:
            continue
        parsed = _build_item(
            match.group("label"),
            float(match.group("quantity")),
            match.group("unit") or "",
            match.group("unit_cost"),
        )
        if parsed:
            flush_pending()
            items.append(parsed)
    flush_pending()

    purchase_costs = {
        _normalized(key): float(value)
        for key, value in (last_purchase_costs or {}).items()
        if value is not None
    }
    comparisons = []
    for item in items:
        keys = (item.get("sku_code"), item.get("name"))
        last_cost = next(
            (purchase_costs[_normalized(key)] for key in keys if _normalized(key) in purchase_costs),
            None,
        )
        rate = item.get("rate")
        if last_cost and rate is not None:
            comparisons.append("IN" if rate <= last_cost * 1.03 else "OUT")
    if comparisons:
        inbound_ratio = comparisons.count("IN") / len(comparisons)
        if inbound_ratio >= 0.7:
            in_signals.append({"name": "purchase_rate_matches_history", "weight": 0.18})
        elif inbound_ratio <= 0.3:
            out_signals.append({"name": "selling_rate_above_purchase_history", "weight": 0.18})

    in_score = min(1.0, sum(signal["weight"] for signal in in_signals))
    out_score = min(1.0, sum(signal["weight"] for signal in out_signals))
    suggested_direction = "IN" if in_score >= out_score else "OUT"
    score_gap = abs(in_score - out_score)
    direction = suggested_direction if score_gap >= 0.14 else "AMBIGUOUS"
    confidence = min(0.99, 0.5 + score_gap)
    event_direction = direction if direction != "AMBIGUOUS" else suggested_direction

    return {
        "direction": direction,
        "suggested_direction": suggested_direction,
        "event_type": "TRUCK_DISPATCHED" if event_direction == "OUT" else "BILL_CAPTURED",
        "confidence_score": confidence,
        "signal_scores": {"IN": in_score, "OUT": out_score},
        "signals": {
            "header": [*in_signals, *out_signals],
            "supplier_match": bool(supplier_match),
            "customer_match": bool(customer_match),
            "price_comparisons": comparisons,
        },
        "supplier_name": fields["supplier"],
        "customer_name": fields["customer"],
        "items": items,
        "total_amount": total_amount,
        "ocr_text": text,
    }
