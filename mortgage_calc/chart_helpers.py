"""Interpolation and axis mapping for chart tooltips."""

from __future__ import annotations

import math


def interp_by_loan_year(xs: list[float], ys: list[float], x: float) -> float:
    """Linear interpolation along loan year; xs must be sorted. x is clamped to the span of xs."""
    if not xs or not ys or len(xs) != len(ys):
        return float("nan")
    n = len(xs)
    if n == 1:
        return float(ys[0])
    lo, hi = float(xs[0]), float(xs[-1])
    xc = max(lo, min(hi, float(x)))
    for i in range(n - 1):
        x0, x1 = float(xs[i]), float(xs[i + 1])
        if x0 <= xc <= x1:
            if x1 == x0:
                return float(ys[i])
            t = (xc - x0) / (x1 - x0)
            return float(ys[i] + t * (ys[i + 1] - ys[i]))
    return float(ys[-1])


def snap_chart_t_to_payment_month(t: float) -> float:
    """
    Snap continuous chart time (loan-year units) to the end of the current
    payment month: same grid as ``loan_year_month_from_chart_t`` (ceil(t*12)/12).
    """
    t = float(t)
    cum = max(1, int(math.ceil(t * 12 - 1e-9)))
    return cum / 12.0


def step_post_series_index(t: float, n: int) -> int:
    """
    Index into per-loan-year arrays for a step plot with ``where='post'`` and
    x-knots at loan years 1, 2, … (value for year k is constant on [k, k+1)).
    """
    if n <= 0:
        return 0
    if t < 1.0 - 1e-9:
        return 0
    i = int(math.floor(t + 1e-9)) - 1
    return max(0, min(n - 1, i))


def loan_year_month_from_chart_t(t: float) -> tuple[int, int, int]:
    """
    Map interpolated chart x-axis (loan year; k = end of loan year k) to
    (display_loan_year 1..N, month 1..12, cumulative_payment_month 1..).
    """
    t = float(t)
    ip = math.floor(t + 1e-12)
    frac = t - ip
    if frac < 1e-9:
        disp_y = max(1, int(ip))
        disp_m = 12
    else:
        disp_y = int(ip) + 1
        disp_m = min(12, max(1, int(math.ceil(frac * 12 - 1e-9))))
    cum_pay_mo = max(1, int(math.ceil(t * 12 - 1e-9)))
    return disp_y, disp_m, cum_pay_mo
