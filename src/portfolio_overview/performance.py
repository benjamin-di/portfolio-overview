"""Layer-2 performance analytics (linked TWR, risk stats, monthly heatmap, benchmarks, Modified Dietz)."""

from __future__ import annotations

import math
from datetime import date
from typing import Any

import pandas as pd
from eod_market_data.splits import cumulative_split_divisors
from portfolio_twr import (
    PerformanceUnavailable,
    benchmark_statistics,
    linked_twr,
    modified_dietz,
    monthly_returns,
    period_mwr,
    risk_statistics,
)

from .schema import PortfolioBook


def _extract_benchmark_returns(
    history: pd.DataFrame | None,
    benchmarks: dict[str, str],
) -> dict[str, dict[str, float]]:
    """Derive daily simple return maps `{date_iso: ret}` for each configured benchmark from `market_history`."""
    if history is None or history.empty or not benchmarks:
        return {}
    out: dict[str, dict[str, float]] = {}
    for label, key in benchmarks.items():
        mask = history["ISIN"] == key
        if "Ticker" in history.columns:
            mask = mask | (history["Ticker"] == key)
        if "Bloomberg" in history.columns:
            mask = mask | (history["Bloomberg"] == key)
        sub = history[mask].sort_values("Date").drop_duplicates(subset=["Date"], keep="last")
        if len(sub) < 2:
            continue
        divisors = (
            list(cumulative_split_divisors(sub["Date"], sub["Source"])) if "Source" in sub.columns else [1.0] * len(sub)
        )
        rets: dict[str, float] = {}
        prev_px: float | None = None
        for (_, row), div in zip(sub.iterrows(), divisors, strict=True):
            raw_px = float(row["Close local"])
            if not math.isfinite(raw_px) or raw_px <= 0 or not math.isfinite(div) or div <= 0:
                continue
            px = raw_px / div
            if prev_px is not None:
                rets[str(row["Date"])] = px / prev_px - 1.0
            prev_px = px
        if rets:
            out[label] = rets
    return out


def evaluate_performance(book: PortfolioBook, nav: float, anchor_date: date, val_date: date) -> dict[str, Any]:
    cfg = book.config
    sorted_perf = sorted(book.daily_performance, key=lambda r: str(r["date"]))
    out: dict[str, Any] = {"daily_sessions": len(sorted_perf)}

    if sorted_perf:
        out["risk"] = risk_statistics(sorted_perf, rf_annual=cfg.risk_free_rate)
        out["monthly"] = monthly_returns(sorted_perf)
        first_day = date.fromisoformat(str(sorted_perf[0]["date"]))
        last_day = date.fromisoformat(str(sorted_perf[-1]["date"]))
        try:
            out["period_twr"] = linked_twr(sorted_perf, first_day, last_day)
        except PerformanceUnavailable as exc:
            out["period_twr"] = {"twr": None, "reason": str(exc)}

        bench_series = dict(_extract_benchmark_returns(book.market_history, cfg.benchmarks))
        bench_series.update(book.benchmark_returns)
        if bench_series:
            out["benchmarks"] = {
                label: benchmark_statistics(sorted_perf, series) for label, series in bench_series.items()
            }

    # Optional Money-Weighted Return (XIRR / period MWR) when opening_nav is supplied.
    if cfg.opening_nav is not None:
        ext_flows = [
            {
                "id": f.id,
                "date": f.date.isoformat(),
                "kind": f.kind,
                "amount": f.amount_base,
            }
            for f in book.cash_flows
            if f.kind == "external_equity" and anchor_date < f.date <= val_date
        ]
        mwr_annual, mwr_period = period_mwr(cfg.opening_nav, nav, anchor_date, val_date, ext_flows)
        out["mwr"] = {"period": mwr_period, "annual_xirr": mwr_annual}

        # Optional reconciled Modified Dietz when expected_period_pnl is also supplied.
        if cfg.expected_period_pnl is not None:
            try:
                out["modified_dietz"] = modified_dietz(
                    cfg.opening_nav,
                    nav,
                    anchor_date,
                    val_date,
                    ext_flows,
                    cfg.expected_period_pnl,
                    amount_key="amount",
                    currency_label=cfg.base_currency,
                )
            except PerformanceUnavailable as exc:
                out["modified_dietz"] = {"value": None, "reason": str(exc)}

    return out
