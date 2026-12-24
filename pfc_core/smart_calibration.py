"""Calibrate expected enjoyment, not probability of visiting."""
from math import sqrt

def calibration(pairs):
    errors = [observed - predicted for predicted, observed in pairs]
    n = len(errors)
    if not n:
        return {"n": 0, "bias": None, "mae": None, "rmse": None, "offset": 0.0}
    bias = sum(errors) / n
    return {"n": n, "bias": bias, "mae": sum(abs(e) for e in errors)/n,
            "rmse": sqrt(sum(e*e for e in errors)/n),
            "offset": max(-0.2, min(0.2, sum(errors)/(n+10)))}

def expected_enjoyment(utility, offset):
    return max(0.0, min(1.0, utility + offset))
