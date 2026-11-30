"""Layer-2 performance analytics (linked TWR, derived sleeve TWR, risk stats, benchmarks, MWR, Modified Dietz)."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import pandas as pd
from eod_market_data.splits import cumulative_split_divisors, has_unadjusted_split
from portfolio_twr import (
    PerformanceUnavailable,
    benchmark_statistics,
    linked_twr,
    modified_dietz,
    monthly_returns,
    period_mwr,
    prior_weekday,
    risk_statistics,
    weekday_sessions,
)

from .schema import Lot, PortfolioBook
from .valuation import classify_exposure, latest_fx


def _series_for_instrument(
    history: pd.DataFrame,
    isin: str,
    ticker: str,
    ccy: str,
) -> pd.DataFrame:
    """Disambiguated price history sorted ascending by Date (unique per Date)."""
    by_isin = history[history["ISIN"] == isin]
    sub = pd.DataFrame()
    if not by_isin.empty and ticker:
        t_mask = pd.Series(False, index=by_isin.index)
        if "Ticker" in by_isin.columns:
            t_mask = t_mask | (by_isin["Ticker"] == ticker)
        if "Bloomberg" in by_isin.columns:
            t_mask = t_mask | (by_isin["Bloomberg"] == ticker)
        if t_mask.any():
            sub = by_isin[t_mask]
    if sub.empty and not by_isin.empty and ccy and "Currency" in by_isin.columns:
        c_sub = by_isin[by_isin["Currency"].astype(str).str.upper() == ccy.upper()]
        if not c_sub.empty:
            sub = c_sub
    if sub.empty:
        sub = by_isin
    if sub.empty and ticker and "Ticker" in history.columns:
        sub = history[history["Ticker"] == ticker]
    if sub.empty:
        return pd.DataFrame()
    return sub.sort_values("Date").drop_duplicates(subset=["Date"], keep="last")


def _adjusted_price_map(sub: pd.DataFrame) -> dict[date, float]:
    """Return `{date: split_adjusted_local_close}` from a sorted price frame."""
    if sub.empty:
        return {}
    divisors = (
        list(cumulative_split_divisors(sub["Date"], sub["Source"])) if "Source" in sub.columns else [1.0] * len(sub)
    )
    out: dict[date, float] = {}
    for (_, row), div in zip(sub.iterrows(), divisors, strict=True):
        raw_px = float(row["Close local"])
        if not math.isfinite(raw_px) or raw_px <= 0 or not math.isfinite(div) or div <= 0:
            continue
        d = row["Date"]
        if isinstance(d, str):
            d = date.fromisoformat(d[:10])
        out[d] = raw_px / div
    return out


def _price_on_or_before(px_map: dict[date, float], sorted_dates: list[date], target: date) -> float | None:
    lo, hi = 0, len(sorted_dates) - 1
    ans = -1
    while lo <= hi:
        mid = (lo + hi) // 2
        if sorted_dates[mid] <= target:
            ans = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return px_map[sorted_dates[ans]] if ans >= 0 else None


def _extract_benchmark_returns(
    history: pd.DataFrame | None,
    benchmarks: dict[str, str],
    base_currency: str = "",
    findings: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, float]]:
    """Derive daily simple return maps `{date_iso: ret}` in `base_currency` for each configured benchmark."""
    if history is None or history.empty or not benchmarks:
        return {}
    base_u = base_currency.upper()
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
        missing_fx = False
        for (_, row), div in zip(sub.iterrows(), divisors, strict=True):
            raw_px = float(row["Close local"])
            if not math.isfinite(raw_px) or raw_px <= 0 or not math.isfinite(div) or div <= 0:
                continue
            px = raw_px / div
            d = row["Date"]
            if isinstance(d, str):
                d = date.fromisoformat(d[:10])
            row_ccy = str(row["Currency"]).upper() if "Currency" in sub.columns and pd.notna(row["Currency"]) else ""
            if base_u and row_ccy and row_ccy != base_u:
                try:
                    fx_rate, _ = latest_fx(history, row_ccy, base_u, d)
                    px = px * fx_rate
                except ValueError:
                    missing_fx = True
                    continue
            if prev_px is not None:
                rets[d.isoformat()] = px / prev_px - 1.0
            prev_px = px
        if missing_fx and findings is not None:
            findings.append(
                {
                    "code": "benchmark_fx_missing",
                    "message": f"Benchmark '{label}' ({key}) had missing FX to {base_u} on some dates",
                }
            )
        if rets:
            out[label] = rets
    return out


def derive_daily_performance(
    book: PortfolioBook,
    anchor_date: date,
    val_date: date,
    findings: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], float | None]:
    """Synthesize daily securities-sleeve TWR rows from `book.lots` + received `book.income` + `market_history`.

    Strict invariants:
    - Produces contiguous `weekday_sessions(start, val_date)` so `portfolio_twr.linked_twr` never fails on holidays.
    - Excludes earmarked lots, unpriced lots, and sold lots that pre-date an unadjusted split in `market_history`.
    - Emits `derived_twr_partial_coverage` when `book.broker_snapshots` is non-empty or any manual lot is excluded.
    - Includes only `status == "received"` income events matching a covered lot's ISIN.
    """
    if book.market_history is None or book.market_history.empty or not book.lots:
        return [], None

    cfg = book.config
    base_ccy = cfg.base_currency.upper()
    history = book.market_history

    eligible: list[Lot] = []
    for lot in book.lots:
        if lot.earmarked or abs(lot.qty) < 1e-12:
            continue
        if lot.sold_date is not None and lot.sold_date <= anchor_date:
            continue
        if lot.cost_date is not None and lot.cost_date > val_date:
            continue
        eligible.append(lot)
    if not eligible:
        return [], None

    covered: list[dict[str, Any]] = []
    excluded_reasons: list[str] = []
    for lot in eligible:
        sub = _series_for_instrument(history, lot.isin, lot.ticker, lot.ccy)
        px_map = _adjusted_price_map(sub)
        if len(px_map) < 2:
            excluded_reasons.append(f"{lot.name} ({lot.isin}): insufficient price history")
            continue
        if lot.sold_date is not None and "Source" in sub.columns and has_unadjusted_split(sub["Source"]):
            excluded_reasons.append(f"{lot.name} ({lot.isin}): sold lot crosses split-annotated history")
            continue
        sorted_dates = sorted(px_map)
        exp_cls = classify_exposure(lot.asset_class, lot.isin, lot.name, lot.sector, cfg.exposure_overrides)
        covered.append(
            {
                "lot": lot,
                "px_map": px_map,
                "dates": sorted_dates,
                "exposure": exp_cls,
                "scale": 0.01 if lot.is_bond else 1.0,
            }
        )

    if not covered:
        return [], 0.0

    # Determine the earliest valid weekday session where carried lots have a prior close and FX exists.
    first_weekday = anchor_date + timedelta(days=1)
    while first_weekday.weekday() >= 5:
        first_weekday += timedelta(days=1)
    if first_weekday > val_date:
        return [], None

    # Ensure every carried lot has a price on or before prior_weekday(start_day).
    start_day = first_weekday
    for entry in covered:
        lot = entry["lot"]
        if lot.cost_date is None or lot.cost_date <= anchor_date:
            first_px_date = entry["dates"][0]
            next_wd = first_px_date + timedelta(days=1)
            while next_wd.weekday() >= 5:
                next_wd += timedelta(days=1)
            if next_wd > start_day:
                start_day = next_wd

    # Advance start_day if FX for any covered currency begins later.
    all_sessions = list(weekday_sessions(start_day, val_date))
    if len(all_sessions) < 2:
        return [], None

    fx_cache: dict[tuple[str, date], float | None] = {}

    def _fx_on(ccy: str, d: date) -> float | None:
        key = (ccy, d)
        if key not in fx_cache:
            try:
                fx_cache[key] = latest_fx(history, ccy, base_ccy, d)[0]
            except ValueError:
                fx_cache[key] = None
        return fx_cache[key]

    # Trim leading sessions until prior_weekday has FX for all covered currencies.
    covered_ccys = {entry["lot"].ccy.upper() for entry in covered}
    valid_start_idx = 0
    while valid_start_idx < len(all_sessions):
        prev_d = prior_weekday(all_sessions[valid_start_idx])
        if all(
            _fx_on(c, prev_d) is not None and _fx_on(c, all_sessions[valid_start_idx]) is not None for c in covered_ccys
        ):
            break
        valid_start_idx += 1
    sessions = all_sessions[valid_start_idx:]
    if len(sessions) < 2:
        return [], None

    # Filter received income strictly to covered lot ISINs.
    covered_isins = {entry["lot"].isin for entry in covered}
    inc_by_day_isin: dict[tuple[date, str], float] = {}
    for ev in book.income:
        if ev.status.lower() == "received" and ev.isin and ev.isin in covered_isins:
            inc_by_day_isin[(ev.date, ev.isin)] = inc_by_day_isin.get((ev.date, ev.isin), 0.0) + float(ev.amount_base)

    # Seed opening values on prior_weekday(sessions[0]) for carried lots.
    seed_date = prior_weekday(sessions[0])
    prev_val: dict[int, float] = {}
    for idx, entry in enumerate(covered):
        lot = entry["lot"]
        if lot.cost_date is None or lot.cost_date <= seed_date:
            px0 = _price_on_or_before(entry["px_map"], entry["dates"], seed_date)
            fx0 = _fx_on(lot.ccy.upper(), seed_date)
            if px0 is not None and fx0 is not None:
                prev_val[idx] = lot.qty * px0 * entry["scale"] * fx0

    rows: list[dict[str, Any]] = []
    for d in sessions:
        day_pnl = 0.0
        day_basis = 0.0
        by_isin: dict[str, float] = {}
        by_grp: dict[str, dict[str, float]] = {}
        active_isins_today: set[str] = set()

        for idx, entry in enumerate(covered):
            lot = entry["lot"]
            cd, sd = lot.cost_date, lot.sold_date
            if cd is not None and cd > d:
                continue
            if sd is not None and sd < d:
                continue
            ccy = lot.ccy.upper()
            fx_d = _fx_on(ccy, d)
            px_d = _price_on_or_before(entry["px_map"], entry["dates"], d)
            if fx_d is None or px_d is None:
                continue

            if idx not in prev_val:
                # Newly purchased lot entering the sleeve on cost_date (or first priced day).
                if lot.avg_cost_local > 0:
                    open_base = lot.qty * lot.avg_cost_local * entry["scale"] * fx_d
                else:
                    # Without avg_cost_local, seed at close and begin return tracking next session.
                    prev_val[idx] = lot.qty * px_d * entry["scale"] * fx_d
                    continue
            else:
                open_base = prev_val[idx]

            if sd is not None and sd == d:
                end_px = lot.sell_price_local if lot.sell_price_local is not None else px_d
                close_base = lot.qty * end_px * entry["scale"] * fx_d
            else:
                close_base = lot.qty * px_d * entry["scale"] * fx_d

            pnl = close_base - open_base
            day_pnl += pnl
            day_basis += open_base
            by_isin[lot.isin] = by_isin.get(lot.isin, 0.0) + pnl
            grp = by_grp.setdefault(entry["exposure"], {"pnl": 0.0, "basis": 0.0})
            grp["pnl"] += pnl
            grp["basis"] += open_base
            active_isins_today.add(lot.isin)

            if sd is not None and sd == d:
                prev_val.pop(idx, None)
            else:
                prev_val[idx] = close_base

        # Attribute received dividends/coupons only to ISINs with active capital today.
        for isin in active_isins_today:
            div = inc_by_day_isin.get((d, isin), 0.0)
            if abs(div) > 1e-12:
                day_pnl += div
                by_isin[isin] = by_isin.get(isin, 0.0) + div
                first_exp = next(e["exposure"] for e in covered if e["lot"].isin == isin)
                by_grp[first_exp]["pnl"] += div

        rows.append(
            {
                "date": d.isoformat(),
                "pnl": day_pnl,
                "basis": day_basis,
                "isin": by_isin,
                "groups": by_grp,
                "estimated": False,
            }
        )

    # Coverage calculation and partial-coverage disclosure.
    coverage_pct = len(covered) / len(eligible) if eligible else 0.0
    if book.broker_snapshots:
        # Broker snapshots are excluded from manual-lot derivation; cap coverage disclosure explicitly.
        broker_pos_cnt = sum(len(s.get("positions") or []) for s in book.broker_snapshots)
        total_cnt = len(eligible) + broker_pos_cnt
        coverage_pct = len(covered) / total_cnt if total_cnt > 0 else 0.0
    if (excluded_reasons or book.broker_snapshots) and findings is not None:
        detail = "; ".join(excluded_reasons[:3])
        if book.broker_snapshots:
            detail = "broker snapshot positions excluded from manual-lot sleeve" + (f"; {detail}" if detail else "")
        findings.append(
            {
                "code": "derived_twr_partial_coverage",
                "message": (f"Derived securities-sleeve TWR covers {coverage_pct:.0%} of positions ({detail})"),
            }
        )

    return rows, coverage_pct


def evaluate_performance(
    book: PortfolioBook,
    nav: float,
    anchor_date: date,
    val_date: date,
    *,
    findings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    cfg = book.config
    base_ccy = cfg.base_currency.upper()
    if book.daily_performance:
        sorted_perf = sorted(book.daily_performance, key=lambda r: str(r["date"]))
        series_source = "provided"
        coverage_pct: float | None = 1.0
    else:
        sorted_perf, coverage_pct = derive_daily_performance(book, anchor_date, val_date, findings=findings)
        series_source = "derived_manual_securities_sleeve" if sorted_perf else "none"

    out: dict[str, Any] = {
        "daily_sessions": len(sorted_perf),
        "series_source": series_source,
    }
    if coverage_pct is not None and sorted_perf:
        out["coverage_pct"] = coverage_pct

    if sorted_perf:
        out["risk"] = risk_statistics(sorted_perf, rf_annual=cfg.risk_free_rate)
        out["monthly"] = monthly_returns(sorted_perf)
        first_day = date.fromisoformat(str(sorted_perf[0]["date"]))
        last_day = date.fromisoformat(str(sorted_perf[-1]["date"]))
        try:
            out["period_twr"] = linked_twr(sorted_perf, first_day, last_day)
        except PerformanceUnavailable as exc:
            out["period_twr"] = {"twr": None, "reason": str(exc)}

        bench_series = dict(
            _extract_benchmark_returns(book.market_history, cfg.benchmarks, base_currency=base_ccy, findings=findings)
        )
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
                    currency_label=base_ccy,
                )
            except PerformanceUnavailable as exc:
                out["modified_dietz"] = {"value": None, "reason": str(exc)}

    return out
