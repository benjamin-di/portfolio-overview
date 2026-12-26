"""Describe each return's scope without combining independent time series."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .schema import Finding, Lot, PortfolioBook, PositionValuation


@dataclass
class ManualHistory:
    participants: set[Lot] = field(default_factory=set)
    complete: bool = True


def _number(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError
    result = float(value)
    if not math.isfinite(result):
        raise ValueError
    return result


def _broker_period(snap: dict[str, Any], currency: str, day: date, findings: list[Finding]) -> dict[str, Any]:
    """Only carry validated, public scalar fields from the selected statement."""
    account = str(snap.get("account_name") or snap.get("account") or "Broker")
    row: dict[str, Any] = {"account": account, "source": "broker_reported", "twr": None}
    period = snap.get("period")
    controls = snap.get("controls")
    if not isinstance(period, dict) or not isinstance(controls, list) or "broker_nav_bridge" not in controls:
        return dict(row, reason="Missing statement period or NAV reconciliation")
    if not snap.get("account") or period.get("account", snap["account"]) != snap["account"]:
        return dict(row, reason="Account could not be verified")
    if str(snap.get("base_currency")).upper() != currency:
        return dict(row, reason="Statement currency does not match")
    if any(f.get("account") == account and f["code"] == "broker_nav_mismatch" for f in findings):
        return dict(row, reason="Broker NAV mismatch")
    try:
        start, end = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
        if start > end or start.isoformat() != snap["start"] or end.isoformat() != snap["end"]:
            return dict(row, reason="Inconsistent statement dates")
        if end != day:
            return dict(row, reason=f"Statement ends {end}, outside the valuation date")
        amounts = {key: _number(period[key]) for key in ("opening", "closing", "funding", "pnl")}
        close = amounts["closing"]
        if (
            abs(close - _number(snap["nav"]["total"])) > 0.01
            or abs(close - amounts["opening"] - amounts["funding"] - amounts["pnl"]) > 0.01
        ):
            return dict(row, reason="Statement balances do not reconcile")
    except (ValueError, OverflowError, TypeError, KeyError):
        return dict(row, reason="Invalid period or incomplete statement balances")
    row.update(amounts, start=start.isoformat(), end=end.isoformat())
    try:
        row["twr"] = _number(period.get("twr"))
    except (ValueError, OverflowError, TypeError):
        row["reason"] = "Missing or invalid broker return"
    return row


def add_performance_scope(
    out: dict[str, Any],
    book: PortfolioBook,
    snapshots: list[dict[str, Any]],
    positions: list[PositionValuation],
    findings: list[Finding],
    history: ManualHistory,
    anchor: date,
    day: date,
) -> None:
    periods = [_broker_period(s, book.config.base_currency.upper(), day, findings) for s in snapshots]
    out.update(broker_periods=periods, manual_coverage=None, full_performance=False)
    if out["series_source"] == "provided":
        out["scope_note"] = "Supplied daily series. Position coverage is unknown."
        return

    participants = history.participants
    relevant = []
    total = 0.0
    if book.lots:
        relevant = [
            lot
            for lot in book.lots
            if abs(lot.qty) >= 1e-12
            and (lot.cost_date is None or lot.cost_date <= day)
            and (lot.sold_date is None or lot.sold_date > anchor)
        ]
        # Each open lot in a grouped holding must actually contribute to the linked series.
        excluded = {
            (lot.account, lot.isin, lot.ccy.upper(), lot.earmarked)
            for lot in relevant
            if lot not in participants and (lot.sold_date is None or lot.sold_date > day)
        }
        covered = [
            p
            for p in positions
            if p.source == "manual"
            and (p.account, p.isin, p.ccy, p.earmarked) not in excluded
            and (out.get("period_twr") or {}).get("twr") is not None
        ]
        total = sum(abs(p.mv_base) for p in positions)
        value = sum(abs(p.mv_base) for p in covered)
        out["manual_coverage"] = {
            "covered_positions": len(covered),
            "total_positions": len(positions),
            "position_fraction": len(covered) / len(positions) if positions else None,
            "covered_value": value,
            "total_value": total,
            "value_fraction": value / total if total else None,
        }

    if any(f["code"] == "broker_snapshot_after_valuation" for f in findings):
        note = "A broker account has only future statements."
    elif book.broker_snapshots:
        if len(periods) != 1 or book.lots or book.cash or book.credit_facilities or book.income or book.cash_flows:
            note = "Separate scopes. No consolidated return."
        elif periods[0]["twr"] is None:
            note = periods[0]["reason"]
        else:
            out["full_performance"] = True
            note = "Broker-reported return for the statement period."
    elif (out.get("period_twr") or {}).get("twr") is None:
        note = "Return unavailable. Check daily prices, FX and opening values."
    elif not history.complete or not all(lot in participants for lot in relevant):
        note = "Missing weekday prices, FX or excluded lots. Cash and debt excluded."
    elif not total or any(
        f["code"] in {"stale_market_price", "missing_market_price", "unadjusted_split"} for f in findings
    ):
        note = "Incomplete closing prices or market values. Check holdings."
    else:
        out["full_performance"] = True
        note = "Manual securities only. Cash and debt excluded."
    out["scope_note"] = note
