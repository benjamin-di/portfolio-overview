"""Bond accrual (pure-Python ACT/ACT ICMA fallback) and optional QuantLib callable/AT1 analytics."""

from __future__ import annotations

import calendar
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any


def _anchor_dates(anchor_md: Sequence[tuple[int, int]], lo_year: int, hi_year: int) -> list[date]:
    out: list[date] = []
    for y in range(lo_year, hi_year + 1):
        for mm, dd in anchor_md:
            day = min(int(dd), calendar.monthrange(y, int(mm))[1])
            out.append(date(y, int(mm), day))
    return sorted(set(out))


def _advance_weekdays(when: date, days: int) -> date:
    cur = when
    rem = max(0, int(days))
    while rem > 0:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            rem -= 1
    return cur


def accrued_interest_per_100(terms: Mapping[str, Any], price_date: date, default_lag: int = 2) -> float:
    """Pure-Python ACT/ACT ICMA accrued interest per 100 face value at T+lag settlement.

    Ensures portfolio NAV never jumps when the optional `[bonds]` QuantLib extra is absent.
    """
    rate = float(terms["coupon"])
    freq = int(terms["frequency"])
    anchors = [(int(a[0]), int(a[1])) for a in terms["pay_anchors"]]
    lag = int(terms.get("settlement_days", default_lag))
    settle = _advance_weekdays(price_date, lag)
    cands = _anchor_dates(anchors, settle.year - 2, settle.year + 2)
    prev_cpn = max(d for d in cands if d <= settle)
    next_cpn = min(d for d in cands if d > prev_cpn)
    period_days = (next_cpn - prev_cpn).days
    if period_days <= 0:
        return 0.0
    return (rate / freq * 100.0) * (settle - prev_cpn).days / period_days


def _safe_accrued(terms: Mapping[str, Any], price_date: date) -> float:
    try:
        return accrued_interest_per_100(terms, price_date)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return 0.0


def evaluate_bond(
    terms: Mapping[str, Any],
    clean: float,
    price_date: date,
    *,
    reset_swap_rate: float | None = None,
) -> dict[str, Any]:
    """Evaluate callable/perpetual bond yield, duration, DV01, and optional YTP/YTW via QuantLib."""
    try:
        from callable_bond_analytics import calculate, ytp_from_reset
    except ImportError:
        acc = _safe_accrued(terms, price_date)
        return {
            "ytc": None,
            "accrued": acc,
            "dirty": clean + acc,
            "clean": clean,
            "status": "Unavailable: install portfolio-overview[bonds] for QuantLib bond analytics",
        }
    try:
        res = calculate(terms, clean, price_date)
        out: dict[str, Any] = {
            "ytc": res["ytc"],
            "street_ytc": res["street_ytc"],
            "modified_duration": res["modified_duration"],
            "dv01_per_100": res["dv01_per_100"],
            "accrued": res["accrued"],
            "dirty": res["dirty"],
            "clean": res["clean"],
            "years_to_call": res["years_to_call"],
            "current_yield": res["current_yield"],
            "call": str(res["call"]),
            "settle": str(res["settle"]),
            "status": res["status"],
        }
    except Exception as exc:
        acc = _safe_accrued(terms, price_date)
        return {"ytc": None, "accrued": acc, "dirty": clean + acc, "clean": clean, "status": f"Unavailable: {exc}"}

    if reset_swap_rate is not None and terms.get("reset"):
        try:
            ytw = ytp_from_reset(terms, clean, price_date, reset_swap_rate=reset_swap_rate)
            out["ytp"] = ytw["ytp"]
            out["ytw"] = ytw["ytw"]
            out["reset_coupon"] = ytw["reset_coupon"]
            out["workout_regime"] = ytw["workout_regime"]
        except Exception as exc:
            out["ytp_status"] = f"Unavailable: {exc}"
    return out


def summarize_bonds(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    try:
        from callable_bond_analytics import portfolio_yield_summary

        return {"summary": portfolio_yield_summary(rows), "bonds": list(rows)}
    except ImportError:
        return {"summary": None, "bonds": list(rows)}
