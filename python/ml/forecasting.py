"""Leakage-aware probabilistic demand forecasts and rolling-origin metrics."""

from __future__ import annotations

from datetime import date, timedelta
import math

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor


MODEL_NAMES = ("seasonal_naive", "holt_trend", "gradient_boosted_quantiles", "ensemble")
QUANTILES = (0.1, 0.5, 0.9)


def _holt_forecast(values: list[float], horizon: int) -> list[float]:
    if not values:
        return [0.0] * horizon
    level = float(values[0])
    trend = float(values[1] - values[0]) if len(values) > 1 else 0.0
    alpha, beta = 0.35, 0.2
    for observed in values[1:]:
        previous_level = level
        level = alpha * float(observed) + (1 - alpha) * (level + trend)
        trend = beta * (level - previous_level) + (1 - beta) * trend
    return [max(0.0, level + step * trend) for step in range(1, horizon + 1)]


def _seasonal_naive(values: list[float], horizon: int) -> list[float]:
    if not values:
        return [0.0] * horizon
    output = []
    for step in range(horizon):
        prior = values[-(7 - (step % 7))::7] if len(values) >= 7 else values[-7:]
        output.append(max(0.0, float(np.median(prior or values[-7:]))))
    return output


def _lag_features(values: list[float], index: int) -> list[float]:
    history = values[:index]
    recent = history[-7:]
    current_day = index % 7
    return [
        float(history[-1]),
        float(history[-7]) if len(history) >= 7 else float(history[-1]),
        float(history[-28]) if len(history) >= 28 else float(history[0]),
        float(np.mean(recent)),
        float(np.std(recent)),
        math.sin(2 * math.pi * current_day / 7),
        math.cos(2 * math.pi * current_day / 7),
    ]


def _fit_quantile_models(values: list[float]) -> dict[float, GradientBoostingRegressor]:
    if len(values) < 28:
        return {}
    features = [_lag_features(values, index) for index in range(7, len(values))]
    target = values[7:]
    models = {}
    for quantile in QUANTILES:
        model = GradientBoostingRegressor(
            loss="quantile",
            alpha=quantile,
            n_estimators=60,
            learning_rate=0.035,
            max_depth=2,
            min_samples_leaf=2,
            random_state=17,
        )
        model.fit(features, target)
        models[quantile] = model
    return models


def _gradient_quantile_forecast(
    values: list[float],
    horizon: int,
    models: dict[float, GradientBoostingRegressor],
) -> list[dict] | None:
    if not models:
        return None
    history = list(values)
    forecast = []
    for _ in range(horizon):
        features = _lag_features(history, len(history))
        row = {
            f"q{int(quantile * 100)}": max(0.0, float(model.predict([features])[0]))
            for quantile, model in models.items()
        }
        row["q10"], row["q50"], row["q90"] = sorted(
            (row["q10"], row["q50"], row["q90"])
        )
        forecast.append(row)
        history.append(row["q50"])
    return forecast


def _walk_forward_residuals(values: list[float]) -> list[float]:
    residuals = []
    first = max(7, len(values) - 60)
    for index in range(first, len(values)):
        predicted = _seasonal_naive(values[:index], 1)[0]
        residuals.append(float(values[index]) - predicted)
    return residuals


def forecast_series(
    demand: list[float],
    horizon: int,
    target_dates: list[str] | None = None,
    demand_multipliers: list[float] | None = None,
) -> dict:
    values = [max(0.0, float(value)) for value in demand]
    if horizon < 1:
        raise ValueError("Forecast horizon must be at least one day.")
    if not values:
        raise ValueError("At least one daily observation is required to forecast.")
    if target_dates is not None and len(target_dates) != horizon:
        raise ValueError("target_dates length must match the forecast horizon.")
    if demand_multipliers is not None and len(demand_multipliers) != horizon:
        raise ValueError("demand_multipliers length must match the forecast horizon.")

    seasonal = _seasonal_naive(values, horizon)
    holt = _holt_forecast(values, horizon)
    quantile_models = _fit_quantile_models(values)
    gradient = _gradient_quantile_forecast(values, horizon, quantile_models)
    point = [
        float(np.mean([seasonal[index], holt[index]]))
        for index in range(horizon)
    ]
    if gradient is not None:
        point = [
            float(np.mean([point[index], gradient[index]["q50"]]))
            for index in range(horizon)
        ]

    residuals = _walk_forward_residuals(values)
    if len(residuals) >= 5:
        ordered_errors = sorted(abs(error) for error in residuals)
        coverage_index = min(len(ordered_errors) - 1, math.ceil((len(ordered_errors) + 1) * 0.8) - 1)
        conformal_radius = ordered_errors[max(0, coverage_index)]
        lower_error, upper_error = -conformal_radius, conformal_radius
    else:
        spread = float(np.std(values, ddof=1)) if len(values) > 1 else 0.0
        lower_error, upper_error = -1.2816 * spread, 1.2816 * spread

    output = []
    for index, median in enumerate(point):
        multiplier = (
            float(demand_multipliers[index])
            if demand_multipliers is not None else 1.0
        )
        if not math.isfinite(multiplier) or not 0.25 <= multiplier <= 4.0:
            raise ValueError("External demand multipliers must be finite and between 0.25 and 4.")
        scale = math.sqrt(index + 1)
        lower = max(0.0, median + float(lower_error) * scale)
        upper = max(median, median + float(upper_error) * scale)
        if gradient is not None:
            lower = min(lower, gradient[index]["q10"])
            upper = max(upper, gradient[index]["q90"])
        lower *= multiplier
        median *= multiplier
        upper *= multiplier
        output.append({
            "target_date": target_dates[index] if target_dates else None,
            "q10": lower,
            "q50": max(lower, median),
            "q90": max(upper, median),
            "demand_multiplier": multiplier,
            "seasonal_naive": seasonal[index],
            "holt_trend": holt[index],
            "gradient_boosted_quantiles": (
                gradient[index] if gradient else None
            ),
        })

    feature_importance = {}
    if quantile_models:
        importance = np.mean(
            [model.feature_importances_ for model in quantile_models.values()],
            axis=0,
        )
        feature_importance = dict(zip(
            ("lag_1", "lag_7", "lag_28", "rolling_mean_7", "rolling_std_7", "weekday_sin", "weekday_cos"),
            [float(value) for value in importance],
        ))
    return {
        "forecasts": output,
        "models_used": [
            "seasonal_naive", "holt_trend",
            *(["gradient_boosted_quantiles"] if gradient else []),
            "ensemble",
        ],
        "quantile_model_trained": bool(quantile_models),
        "conformal_residual_count": len(residuals),
        "feature_importance": feature_importance,
    }


def pinball_loss(actual: float, predicted: float, quantile: float) -> float:
    error = actual - predicted
    return max(quantile * error, (quantile - 1) * error)


def evaluate_forecasts(
    actuals: list[float],
    predictions: list[dict],
    mase_scale: float | None = None,
) -> dict:
    if not actuals or len(actuals) != len(predictions):
        raise ValueError("Actuals and prediction rows must be non-empty and aligned.")
    actual = np.asarray(actuals, dtype=float)
    median = np.asarray([row["q50"] for row in predictions], dtype=float)
    scale = mase_scale if mase_scale is not None else (
        float(np.mean(np.abs(np.diff(actual)))) if len(actual) > 1 else 0.0
    )
    mase = float(np.mean(np.abs(actual - median)) / scale) if scale > 0 else None
    smape_denominator = np.abs(actual) + np.abs(median)
    smape = float(np.mean(
        np.divide(
            2 * np.abs(actual - median),
            smape_denominator,
            out=np.zeros_like(actual),
            where=smape_denominator > 0,
        )
    ))
    pinballs = {
        f"pinball_q{int(q * 100)}": float(np.mean([
            pinball_loss(value, row[f"q{int(q * 100)}"], q)
            for value, row in zip(actual, predictions)
        ]))
        for q in QUANTILES
    }
    coverage = float(np.mean([
        row["q10"] <= value <= row["q90"]
        for value, row in zip(actual, predictions)
    ]))
    quantile_coverage = {
        f"quantile_coverage_q{int(q * 100)}": float(np.mean([
            value <= row[f"q{int(q * 100)}"]
            for value, row in zip(actual, predictions)
        ]))
        for q in QUANTILES
    }
    crps = 2 * float(np.mean(list(pinballs.values())))
    return {
        "mase": mase,
        "smape": smape,
        **pinballs,
        **quantile_coverage,
        "crps": crps,
        "interval_coverage": coverage,
        "observations": len(actuals),
    }


def rolling_origin_metrics(
    demand: list[float],
    censored_days: list[dict] | None = None,
) -> list[dict]:
    values = [max(0.0, float(value)) for value in demand]
    if censored_days is not None and len(censored_days) != len(values):
        raise ValueError("censored_days must align with demand.")
    first = max(14, len(values) // 2)
    origins = list(range(first, len(values)))
    if len(origins) > 20:
        stride = max(1, len(origins) // 20)
        origins = origins[::stride][-20:]
    if not origins:
        return []
    candidates = {
        "seasonal_naive": [],
        "holt_trend": [],
        "gradient_boosted_quantiles": [],
        "ensemble": [],
    }
    actuals = []
    for origin in origins:
        history = values[:origin]
        if censored_days is not None:
            available_by_weekday: dict[int, list[float]] = {}
            for index in range(origin):
                row = censored_days[index]
                if row.get("is_stockout_censored"):
                    continue
                weekday = date.fromisoformat(row["date"]).weekday()
                available_by_weekday.setdefault(weekday, []).append(values[index])
            history = [
                max(
                    value,
                    float(np.median(available_by_weekday.get(
                        date.fromisoformat(censored_days[index]["date"]).weekday(),
                        [value],
                    ))),
                )
                if censored_days[index].get("is_stockout_censored")
                else value
                for index, value in enumerate(history)
            ]
            if censored_days[origin].get("is_stockout_censored"):
                continue
        actuals.append(values[origin])
        seasonal = _seasonal_naive(history, 1)[0]
        holt = _holt_forecast(history, 1)[0]
        calibration_residuals = _walk_forward_residuals(history)
        calibration_radius = (
            float(np.quantile(np.abs(calibration_residuals), 0.8))
            if len(calibration_residuals) >= 5
            else float(np.std(history, ddof=1)) if len(history) > 1 else 0.0
        )
        seasonal_row = {
            "q10": max(0.0, seasonal - calibration_radius),
            "q50": seasonal,
            "q90": seasonal + calibration_radius,
        }
        holt_row = {
            "q10": max(0.0, holt - calibration_radius),
            "q50": holt,
            "q90": holt + calibration_radius,
        }
        point = (seasonal + holt) / 2
        model = _fit_quantile_models(history)
        quantile = _gradient_quantile_forecast(history, 1, model)
        gradient_row = quantile[0] if quantile else None
        candidate_rows = {
            "seasonal_naive": seasonal_row,
            "holt_trend": holt_row,
            "gradient_boosted_quantiles": gradient_row or {
                "q10": point, "q50": point, "q90": point,
            },
            "ensemble": {
                "q10": min(seasonal_row["q10"], holt_row["q10"], gradient_row["q10"] if gradient_row else point),
                "q50": (point + (gradient_row["q50"] if gradient_row else point)) / 2,
                "q90": max(seasonal_row["q90"], holt_row["q90"], gradient_row["q90"] if gradient_row else point),
            },
        }
        for name, row in candidate_rows.items():
            candidates[name].append(row)
    output = []
    if not actuals:
        return output
    mase_scale = float(np.mean(np.abs(np.diff(values[:first])))) if first > 1 else 0.0
    for name, rows in candidates.items():
        metrics = evaluate_forecasts(actuals, rows, mase_scale)
        metrics["model_name"] = name
        output.append(metrics)
    return output


def reconcile_bottom_up(
    bottom_level: dict[str, list[float]],
    parent_by_child: dict[str, str],
) -> dict[str, list[float]]:
    reconciled = {name: list(values) for name, values in bottom_level.items()}
    for child, parent in parent_by_child.items():
        if child not in bottom_level:
            continue
        child_values = bottom_level[child]
        if parent not in reconciled:
            reconciled[parent] = [0.0] * len(child_values)
        if len(reconciled[parent]) != len(child_values):
            raise ValueError("Hierarchy series must use the same forecast horizon.")
        reconciled[parent] = [
            left + right for left, right in zip(reconciled[parent], child_values)
        ]
    return reconciled


def target_dates(as_of: date, horizon: int) -> list[str]:
    return [(as_of + timedelta(days=offset)).isoformat() for offset in range(1, horizon + 1)]
