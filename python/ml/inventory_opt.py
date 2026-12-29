"""Stochastic reorder and constrained purchase-order allocation policies."""

from __future__ import annotations

import math
import random

import numpy as np


def _quantile(values: list[float], probability: float) -> float:
    if not values:
        return 0.0
    return float(np.quantile(values, min(1.0, max(0.0, probability))))


def lead_time_demand_samples(
    daily_demand: list[float],
    lead_times: list[int],
    *,
    count: int = 1000,
    seed: int = 29,
) -> list[float]:
    if not daily_demand:
        raise ValueError("At least one daily demand observation is required.")
    if not lead_times:
        raise ValueError("At least one lead-time sample is required.")
    history = [max(0.0, float(value)) for value in daily_demand]
    rng = random.Random(seed)
    samples = []
    for _ in range(count):
        duration = max(1, int(rng.choice(lead_times)))
        samples.append(sum(rng.choice(history) for _ in range(duration)))
    return samples


def optimize_order(
    *,
    daily_demand: list[float],
    lead_times: list[int],
    current_stock: float,
    unit_cost: float,
    unit_price: float,
    spoilage_cost: float = 0.0,
    minimum_order_quantity: float = 0.0,
    supplier_reliability: float = 1.0,
    budget_cap: float | None = None,
) -> dict:
    if unit_cost < 0 or unit_price < 0 or spoilage_cost < 0:
        raise ValueError("Costs and prices must be non-negative.")
    supplier_reliability = min(1.0, max(0.0, supplier_reliability))
    understock_cost = max(0.0, unit_price - unit_cost) * max(0.05, supplier_reliability)
    overstock_cost = max(unit_cost, spoilage_cost, 1e-6)
    critical_ratio = min(
        0.999,
        max(0.001, understock_cost / (understock_cost + overstock_cost)),
    )
    samples = lead_time_demand_samples(daily_demand, lead_times)
    reorder_point = _quantile(samples, critical_ratio)
    target_stock = reorder_point
    order_quantity = max(0.0, target_stock - max(0.0, current_stock))
    if 0 < order_quantity < minimum_order_quantity:
        order_quantity = minimum_order_quantity
    if budget_cap is not None and unit_cost > 0:
        order_quantity = min(order_quantity, max(0.0, budget_cap) / unit_cost)

    stockout_cost = sum(
        max(0.0, demand - max(0.0, current_stock + order_quantity))
        * understock_cost
        for demand in samples
    ) / len(samples)
    holding_cost = sum(
        max(0.0, current_stock + order_quantity - demand)
        * overstock_cost
        for demand in samples
    ) / len(samples)
    return {
        "order_quantity": order_quantity,
        "reorder_point": reorder_point,
        "critical_ratio": critical_ratio,
        "lead_time_demand_q90": _quantile(samples, 0.9),
        "expected_stockout_cost": stockout_cost,
        "expected_holding_cost": holding_cost,
        "supplier_reliability": min(1.0, max(0.0, supplier_reliability)),
        "budget_limited": budget_cap is not None and order_quantity * unit_cost >= budget_cap,
        "sample_count": len(samples),
    }


def allocate_purchase_orders(
    recommendations: list[dict],
    budget_cap: float | None,
) -> list[dict]:
    remaining = math.inf if budget_cap is None else max(0.0, float(budget_cap))
    ordered = sorted(
        recommendations,
        key=lambda item: (
            -float(item.get("priority", 0)),
            -float(item.get("supplier_reliability", 1)),
            str(item.get("sku_id", "")),
        ),
    )
    allocation = []
    for item in ordered:
        unit_cost = max(0.0, float(item.get("unit_cost", 0)))
        desired = max(0.0, float(item.get("order_quantity", 0)))
        affordable = desired if unit_cost == 0 else remaining / unit_cost
        quantity = min(desired, affordable)
        allocation.append({**item, "allocated_quantity": quantity})
        if math.isfinite(remaining):
            remaining = max(0.0, remaining - quantity * unit_cost)
    return allocation


def replay_cost(
    demand_samples: list[float],
    *,
    stock: float,
    order_quantity: float,
    unit_cost: float,
    unit_price: float,
    spoilage_cost: float,
) -> dict:
    if not demand_samples:
        return {"stockout_cost": 0.0, "holding_cost": 0.0, "po_spend": 0.0, "total_cost": 0.0}
    under_cost = max(0.0, unit_price - unit_cost)
    over_cost = max(unit_cost, spoilage_cost)
    stockout = sum(
        max(0.0, demand - stock - order_quantity) * under_cost
        for demand in demand_samples
    ) / len(demand_samples)
    holding = sum(
        max(0.0, stock + order_quantity - demand) * over_cost
        for demand in demand_samples
    ) / len(demand_samples)
    spend = order_quantity * unit_cost
    return {
        "stockout_cost": stockout,
        "holding_cost": holding,
        "po_spend": spend,
        "total_cost": stockout + holding + spend,
    }
