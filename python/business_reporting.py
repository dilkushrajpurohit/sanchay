"""Helpers for building reports from recorded business events."""

from collections.abc import Callable


def active_events(events: list[dict]) -> list[dict]:
    undone_event_ids = {
        event["payload"].get("original_event_id")
        for event in events
        if event["event_type"] == "UNDO"
    }
    return [
        event for event in events
        if event["event_type"] != "UNDO"
        and event["event_type"] != "COMPENSATING_REVERSAL"
        and event.get("status", "APPLIED") in {"APPLIED", "QUARANTINED"}
        and event["event_id"] not in undone_event_ids
    ]


def aggregate_daily_events(
    events: list[dict],
    inventory_row_for_event: Callable[[dict], dict],
) -> dict:
    sales_event_count = 0
    sales_units = 0.0
    revenue = 0.0
    gross_profit = 0.0
    sales_financials_complete = True
    damaged_units = 0
    damaged_cost = 0.0
    damage_cost_complete = True
    truck_dispatches = []

    for event in events:
        payload = event["payload"]
        items = payload.get("normalized_items") or [payload]
        if event["event_type"] == "VOICE_SALE":
            sale_had_quantity = False
            for item in items:
                quantity = float(item.get(
                    "applied_quantity",
                    item.get("changed_quantity", item.get("quantity", payload.get("quantity", 0))),
                ))
                if quantity <= 0:
                    continue
                sale_had_quantity = True
                sales_units += quantity
                details = {**payload, **item}
                row = inventory_row_for_event(details)
                unit_price_value = details.get("unit_price")
                if unit_price_value is None:
                    unit_price_value = row.get("Unit_Price")
                unit_cost_value = details.get("unit_cost")
                if unit_cost_value is None:
                    unit_cost_value = row.get("Unit_Cost")
                try:
                    unit_price = float(unit_price_value)
                    unit_cost = float(unit_cost_value)
                except (TypeError, ValueError):
                    sales_financials_complete = False
                    continue
                revenue += unit_price * quantity
                gross_profit += (unit_price - unit_cost) * quantity
            sales_event_count += int(sale_had_quantity)
        elif event["event_type"] == "INVENTORY_DAMAGED":
            for item in items:
                quantity = float(item.get(
                    "applied_quantity",
                    item.get("changed_quantity", item.get("quantity", payload.get("quantity", 0))),
                ))
                if quantity <= 0:
                    continue
                damaged_units += quantity
                details = {**payload, **item}
                row = inventory_row_for_event(details)
                unit_cost_value = details.get("unit_cost")
                if unit_cost_value is None:
                    unit_cost_value = row.get("Unit_Cost")
                try:
                    unit_cost = float(unit_cost_value)
                except (TypeError, ValueError):
                    damage_cost_complete = False
                    continue
                damaged_cost += unit_cost * quantity
        elif event["event_type"] == "TRUCK_DISPATCHED":
            truck_dispatches.append(payload)

    return {
        "sales_event_count": sales_event_count,
        "sales_units": sales_units,
        "revenue": round(revenue, 2),
        "gross_profit": round(gross_profit, 2),
        "sales_financials_complete": sales_financials_complete,
        "damaged_units": damaged_units,
        "damaged_cost": round(damaged_cost, 2),
        "damage_cost_complete": damage_cost_complete,
        "truck_dispatches": truck_dispatches,
    }
