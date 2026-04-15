"""Pure loan math: payment, extra rules, amortization, yearly aggregates."""

from __future__ import annotations

from typing import Any


def monthly_payment(principal: float, annual_rate: float, term_months: int) -> float:
    if principal <= 0 or term_months <= 0:
        return 0.0
    if annual_rate <= 0:
        return principal / term_months
    r = annual_rate / 12.0
    factor = (1.0 + r) ** term_months
    return principal * (r * factor) / (factor - 1.0)


def extra_for_month(rules: list[dict[str, Any]], loan_year_1based: int) -> float:
    total = 0.0
    for rule in rules:
        try:
            start = int(rule["start"])
            amt = float(rule["amount"])
        except (KeyError, TypeError, ValueError):
            continue
        raw_end = rule.get("end")
        if raw_end is None:
            in_range = loan_year_1based >= start
        else:
            try:
                end = int(raw_end)
            except (TypeError, ValueError):
                continue
            in_range = start <= loan_year_1based <= end
        if in_range and amt > 0:
            total += amt
    return total


def amortize(
    principal: float,
    annual_rate: float,
    term_months: int,
    rules: list[dict[str, Any]],
) -> tuple[float, int, float, list[dict[str, float]]]:
    """
    Fixed standard payment; extra principal applied when rules match loan year.
    Returns: (scheduled_monthly_payment, months_to_payoff, total_interest_paid, schedule_rows)
    """
    pay = monthly_payment(principal, annual_rate, term_months)
    balance = principal
    total_interest = 0.0
    schedule: list[dict[str, float]] = []
    month = 0
    max_months = term_months * 4 + 12  # safety cap

    r = annual_rate / 12.0 if annual_rate > 0 else 0.0

    while balance > 1e-6 and month < max_months:
        month += 1
        loan_year = (month - 1) // 12 + 1
        extra = extra_for_month(rules, loan_year)

        interest = balance * r
        sched_principal = max(0.0, pay - interest)
        principal_part = sched_principal + extra
        if principal_part > balance:
            principal_part = balance
        new_balance = balance - principal_part
        total_interest += interest

        schedule.append(
            {
                "month": float(month),
                "balance_start": balance,
                "interest": interest,
                "scheduled_principal": sched_principal,
                "extra": extra,
                "principal_total": principal_part,
                "balance_end": new_balance,
            }
        )
        balance = new_balance

    return pay, month, total_interest, schedule


def yearly_series(
    schedule: list[dict[str, float]],
    annual_tax_and_insurance: float = 0.0,
    scheduled_monthly_payment: float = 0.0,
    escrow_monthly: float = 0.0,
    max_housing_dti_fraction: float | None = None,
) -> tuple[
    list[int],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float] | None,
]:
    """
    Per loan year: end-of-year outstanding, cumulative interest, cumulative principal,
    and total payments (interest + principal) during that year.

    If annual_tax_and_insurance > 0, each year's total payment includes a prorated share
    (months in that loan year / 12) of that annual amount (PITI-style cash outlay).

    When max_housing_dti_fraction is set (e.g. 0.28), the last return is per-year
    implied take-home income (annual), using the peak monthly housing payment in that year
    as a share of take-home: (scheduled P&I + extra + escrow) / DTI × 12; otherwise None.
    """
    if not schedule:
        return [], [], [], [], [], None
    by_year: dict[int, list[dict[str, float]]] = {}
    for row in schedule:
        y = int((int(row["month"]) - 1) // 12 + 1)
        by_year.setdefault(y, []).append(row)
    years_sorted = sorted(by_year.keys())
    cum_interest = 0.0
    cum_principal = 0.0
    years: list[int] = []
    outstanding: list[float] = []
    cum_i_out: list[float] = []
    cum_p_out: list[float] = []
    yearly_pay: list[float] = []
    yearly_implied_takehome: list[float] | None = (
        [] if max_housing_dti_fraction is not None and max_housing_dti_fraction > 0 else None
    )
    for y in years_sorted:
        rows = by_year[y]
        yi = sum(r["interest"] for r in rows)
        yp = sum(r["principal_total"] for r in rows)
        cum_interest += yi
        cum_principal += yp
        years.append(y)
        outstanding.append(float(rows[-1]["balance_end"]))
        cum_i_out.append(cum_interest)
        cum_p_out.append(cum_principal)
        mo_ct = len(rows)
        escrow_yr = annual_tax_and_insurance * (mo_ct / 12.0) if annual_tax_and_insurance > 0 else 0.0
        yearly_pay.append(yi + yp + escrow_yr)
        if yearly_implied_takehome is not None:
            dti = max_housing_dti_fraction
            assert dti is not None and dti > 0
            peak_mo = max(
                scheduled_monthly_payment + float(r["extra"]) + escrow_monthly
                for r in rows
            )
            yearly_implied_takehome.append((peak_mo / dti) * 12.0)
    return years, outstanding, cum_i_out, cum_p_out, yearly_pay, yearly_implied_takehome
