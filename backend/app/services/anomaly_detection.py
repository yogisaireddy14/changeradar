"""Dependency-free robust univariate anomaly detection for telemetry streams."""
from __future__ import annotations
from statistics import median


def robust_anomaly(values: list[float], current: float, threshold: float = 3.5,
                   min_samples: int = 8) -> dict:
    clean = [float(value) for value in values if value is not None]
    if len(clean) < min_samples:
        return {"anomalous": False, "score": None, "method": "insufficient_baseline",
                "baseline_samples": len(clean)}
    center = median(clean)
    deviations = [abs(value - center) for value in clean]
    mad = median(deviations)
    if mad > 0:
        score = 0.6745 * abs(float(current) - center) / mad
        method = "median_absolute_deviation"
    else:
        # A stable/constant baseline has zero MAD. Any material deviation is
        # meaningful; use a tiny scale relative to the baseline magnitude.
        scale = max(abs(center) * 0.01, 1e-9)
        score = abs(float(current) - center) / scale
        method = "constant_baseline_deviation"
    return {
        "anomalous": score >= threshold,
        "score": round(float(score), 4),
        "method": method,
        "baseline_median": center,
        "baseline_samples": len(clean),
        "threshold": threshold,
    }
