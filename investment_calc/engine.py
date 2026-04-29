"""Portfolio growth with scheduled monthly contributions by plan year."""

from __future__ import annotations

from typing import Any


def contribution_for_month(rules: list[dict[str, Any]], plan_year_1based: int) -> float:
    total = 0.0
    for rule in rules:
        try:
            start = int(rule["start"])
            amt = float(rule["amount"])
        except (KeyError, TypeError, ValueError):
            continue
        raw_end = rule.get("end")
        if raw_end is None:
            in_range = plan_year_1based >= start
        else:
            try:
                end = int(raw_end)
            except (TypeError, ValueError):
                continue
            in_range = start <= plan_year_1based <= end
        if in_range and amt > 0:
            total += amt
    return total


def _monthly_rate(annual_fraction: float) -> float:
    if annual_fraction <= -1.0:
        return 0.0
    return (1.0 + annual_fraction) ** (1.0 / 12.0) - 1.0


def simulate(
    starting_balance: float,
    annual_return_fraction: float,
    horizon_months: int,
    rules: list[dict[str, Any]],
) -> list[dict[str, float]]:
    """
    Month order: apply growth on start-of-month balance, then add contribution.
    Returns one row per month through horizon.
    """
    r_m = _monthly_rate(annual_return_fraction)
    balance = max(0.0, float(starting_balance))
    start0 = balance
    cum_contrib = 0.0
    rows: list[dict[str, float]] = []

    for month in range(1, int(horizon_months) + 1):
        plan_year = (month - 1) // 12 + 1
        contrib = contribution_for_month(rules, plan_year)
        balance_start = balance
        growth = balance_start * r_m
        balance_after_growth = balance_start + growth
        balance_end = balance_after_growth + contrib
        cum_contrib += contrib
        money_in = start0 + cum_contrib
        gain = balance_end - money_in
        rows.append(
            {
                "month": float(month),
                "plan_year": float(plan_year),
                "balance_start": balance_start,
                "growth": growth,
                "contribution": contrib,
                "balance_end": balance_end,
                "cum_contrib": cum_contrib,
                "money_in": money_in,
                "gain": gain,
            }
        )
        balance = balance_end

    return rows


def yearly_series(
    schedule: list[dict[str, float]],
    starting_balance: float,
) -> tuple[list[int], list[float], list[float], list[float], list[float], list[float]]:
    """
    Per plan year: end balance, cumulative contributions (deposits after t=0),
    cumulative gain, total contributed during that year, money_in at year-end.
    """
    if not schedule:
        return [], [], [], [], [], []
    by_year: dict[int, list[dict[str, float]]] = {}
    for row in schedule:
        y = int(row["plan_year"])
        by_year.setdefault(y, []).append(row)
    years_sorted = sorted(by_year.keys())
    start0 = float(starting_balance)

    years: list[int] = []
    balance_end: list[float] = []
    cum_contrib_out: list[float] = []
    cum_gain_out: list[float] = []
    yearly_contrib: list[float] = []
    money_in_out: list[float] = []

    for y in years_sorted:
        rows = by_year[y]
        last = rows[-1]
        years.append(y)
        balance_end.append(float(last["balance_end"]))
        cc = float(last["cum_contrib"])
        cum_contrib_out.append(cc)
        cum_gain_out.append(float(last["gain"]))
        yearly_contrib.append(sum(float(r["contribution"]) for r in rows))
        money_in_out.append(start0 + cc)

    return years, balance_end, cum_contrib_out, cum_gain_out, yearly_contrib, money_in_out
