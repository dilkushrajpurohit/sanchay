"""Shipment delay distribution estimates with explicit sparse-data fallbacks."""

from __future__ import annotations

import math
import statistics


def fit_delay_distribution(
    observed_lead_times: list[float],
    *,
    default_days: float = 7.0,
    weather_risk: float = 0.0,
) -> dict:
    samples = [
        float(value) for value in observed_lead_times
        if math.isfinite(float(value)) and float(value) > 0
    ]
    if samples:
        mean = statistics.fmean(samples)
        sigma = statistics.pstdev(samples) if len(samples) > 1 else max(1.0, mean * 0.2)
        source = "business_event_history"
    else:
        mean = max(1.0, float(default_days))
        sigma = max(1.0, mean * 0.25)
        source = "configured_fallback"
    risk = min(1.0, max(0.0, float(weather_risk)))
    slip_mean = max(0.0, (mean - max(1.0, float(default_days))) + risk * 2.0)
    slip_sigma = max(0.5, sigma * (1.0 + risk))
    delay_probability = min(0.95, max(0.05, 0.5 * math.erfc(
        (max(0.0, float(default_days)) - mean) / (slip_sigma * math.sqrt(2))
    )))
    return {
        "lead_time_mean": mean,
        "lead_time_sigma": sigma,
        "delay_probability": delay_probability,
        "eta_slip_mean": slip_mean,
        "eta_slip_sigma": slip_sigma,
        "source": source,
        "observations": len(samples),
    }


def sample_lead_times(distribution: dict, count: int, seed: int = 17) -> list[int]:
    import random

    rng = random.Random(seed)
    mean = float(distribution["lead_time_mean"])
    sigma = float(distribution["lead_time_sigma"])
    return [
        max(1, round(rng.gauss(mean, sigma)))
        for _ in range(max(1, count))
    ]
