"""Layer-2 performance analytics (linked TWR, derived sleeve TWR, risk stats, benchmarks, MWR, Modified Dietz)."""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import date, timedelta
from functools import cache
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

from .market_data import MarketHistory
from .performance_scope import ManualHistory, add_performance_scope
from .schema import Finding, Lot, PortfolioBook, PositionValuation, make_finding
from .valuation import classify_exposure, deduplicate_broker_snapshots


def _adjusted_price_map(sub: pd.DataFrame) -> dict[date, float]:
    """Return `{date: split_adjusted_local_close}` from a sorted price frame."""
    if sub.empty:
        return {}
    dedup = sub.sort_values("Date").drop_duplicates(subset=["Date"], keep="last")
    divisors = (
        list(cumulative_split_divisors(dedup["Date"], dedup["Source"]))
        if "Source" in dedup.columns
        else [1.0] * len(dedup)
    )
    out: dict[date, float] = {}
    for d, raw, div in zip(dedup["Date"], dedup["Close local"], divisors, strict=True):
        raw_px = float(raw)
        if not math.isfinite(raw_px) or raw_px <= 0 or not math.isfinite(div) or div <= 0:
            continue
        if isinstance(d, str):
            d = date.fromisoformat(d[:10])
        out[d] = raw_px / div
    return out


def _price_on_or_before(px_map: dict[date, float], sorted_dates: list[date], target: date) -> float | None:
    idx = bisect_right(sorted_dates, target) - 1
    return px_map[sorted_dates[idx]] if idx >= 0 else None


def _next_weekday(d: date) -> date:
    cur = d
    while cur.weekday() >= 5:
        cur += timedelta(days=1)
    return cur


def _extract_benchmark_returns(
    history: MarketHistory | pd.DataFrame | None,
    benchmarks: dict[str, str],
    base_currency: str = "",
    findings: list[Finding] | None = None,
) -> dict[str, dict[str, float]]:
    """Derive daily simple return maps `{date_iso: ret}` in `base_currency` for each configured benchmark."""
    if history is None or not benchmarks:
        return {}
    base_u = base_currency.upper()
    hist = history if isinstance(history, MarketHistory) else MarketHistory(history, base_u or "USD")
    if hist.is_empty:
        return {}

    out: dict[str, dict[str, float]] = {}
    for label, key in benchmarks.items():
        sub = hist.series_for_benchmark(key)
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
                    fx_rate, _ = hist.latest_fx(row_ccy, d)
                    px = px * fx_rate
                except ValueError:
                    missing_fx = True
                    continue
            if prev_px is not None:
                rets[d.isoformat()] = px / prev_px - 1.0
            prev_px = px
        if missing_fx and findings is not None:
            findings.append(
                make_finding(
                    "benchmark_fx_missing",
                    f"Benchmark '{label}' ({key}) had missing FX to {base_u} on some dates",
                )
            )
        if rets:
            out[label] = rets
    return out


def derive_daily_performance(
    book: PortfolioBook,
    anchor_date: date,
    val_date: date,
    findings: list[Finding] | None = None,
    *,
    history: MarketHistory | None = None,
    deduplicated_snapshots: list[dict[str, Any]] | None = None,
    audit: ManualHistory | None = None,
) -> tuple[list[dict[str, Any]], float | None]:
    """Synthesize daily securities-sleeve TWR rows from `book.lots` + received `book.income` + `market_history`.

    Strict invariants:
    - Produces contiguous `weekday_sessions(start, val_date)` so `portfolio_twr.linked_twr` never fails on holidays.
    - Excludes earmarked lots, unpriced lots, and sold lots that pre-date an unadjusted split in `market_history`.
    - Emits `derived_twr_partial_coverage` when broker snapshots exist or any manual lot is excluded.
    - Includes only `status == "received"` income events matching a covered lot's ISIN (rolling weekend receipts forward
      to the next weekday session `<= val_date`).
    """
    cfg = book.config
    base_ccy = cfg.base_currency.upper()
    hist = history if history is not None else MarketHistory(book.market_history, base_ccy)
    if hist.is_empty or not book.lots:
        return [], None

    audit = audit if audit is not None else ManualHistory()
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

    @cache
    def _listing_prices(isin: str, ticker: str, ccy: str) -> tuple[dict[date, float], list[date], bool]:
        """Share price history within this derivation, keeping eligibility and valuation per lot."""
        sub = hist.series_for(isin, ticker, ccy, as_of=val_date)
        prices = _adjusted_price_map(sub)
        has_split = "Source" in sub.columns and has_unadjusted_split(sub["Source"])
        return prices, sorted(prices), has_split

    covered: list[dict[str, Any]] = []
    excluded_reasons: list[str] = []
    for lot in eligible:
        px_map, sorted_dates, has_split = _listing_prices(lot.isin, lot.ticker, lot.ccy)
        if len(px_map) < 2:
            excluded_reasons.append(f"{lot.name} ({lot.isin}): insufficient price history")
            continue
        if lot.sold_date is not None and has_split:
            excluded_reasons.append(f"{lot.name} ({lot.isin}): sold lot crosses split-annotated history")
            continue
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
    first_weekday = _next_weekday(anchor_date + timedelta(days=1))
    if first_weekday > val_date:
        return [], None

    start_day = first_weekday
    for entry in covered:
        lot = entry["lot"]
        if lot.cost_date is None or lot.cost_date <= anchor_date:
            first_px_date = entry["dates"][0]
            next_wd = _next_weekday(first_px_date + timedelta(days=1))
            if next_wd > start_day:
                start_day = next_wd

    all_sessions = list(weekday_sessions(start_day, val_date))
    if len(all_sessions) < 2:
        return [], None

    def _fx_on(ccy: str, d: date) -> float | None:
        try:
            rate, observed = hist.latest_fx(ccy, d)
            if observed != d.isoformat():
                audit.complete = False
            return rate
        except ValueError:
            return None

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

    if sessions[0] != first_weekday:
        audit.complete = False

    # Filter received income strictly to covered lot ISINs, rolling weekend receipts to the next weekday <= val_date.
    covered_isins = {entry["lot"].isin for entry in covered}
    inc_by_day_isin: dict[tuple[date, str], float] = {}
    for ev in book.income:
        if ev.status.lower() == "received" and ev.isin and ev.isin in covered_isins and ev.date <= val_date:
            eff_day = _next_weekday(ev.date)
            if eff_day <= val_date:
                inc_by_day_isin[(eff_day, ev.isin)] = inc_by_day_isin.get((eff_day, ev.isin), 0.0) + float(
                    ev.amount_base
                )

    # Seed opening values on prior_weekday(sessions[0]) for carried lots.
    seed_date = prior_weekday(sessions[0])
    prev_val: dict[int, float] = {}
    for idx, entry in enumerate(covered):
        lot = entry["lot"]
        if lot.cost_date is None or lot.cost_date <= seed_date:
            if seed_date not in entry["px_map"]:
                audit.complete = False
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
            if d not in entry["px_map"] or fx_d is None:
                audit.complete = False
            if fx_d is None or px_d is None:
                continue

            if idx not in prev_val:
                # Newly purchased lot entering the sleeve on cost_date (or first priced day).
                if lot.cost_basis_base is not None and lot.cost_basis_base > 0:
                    open_base = float(lot.cost_basis_base)
                elif lot.avg_cost_local > 0:
                    open_base = lot.qty * lot.avg_cost_local * entry["scale"] * fx_d
                else:
                    audit.complete = False
                    # Without cost basis, seed at close and begin return tracking next session.
                    prev_val[idx] = lot.qty * px_d * entry["scale"] * fx_d
                    continue
            else:
                open_base = prev_val[idx]

            if sd is not None and sd == d:
                end_px = lot.sell_price_local if lot.sell_price_local is not None else px_d
                close_base = lot.qty * end_px * entry["scale"] * fx_d
            else:
                close_base = lot.qty * px_d * entry["scale"] * fx_d

            audit.participants.add(lot)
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

    # Coverage calculation using deduplicated broker snapshots (prevents multi-date XML inflation).
    active_snaps = (
        deduplicated_snapshots
        if deduplicated_snapshots is not None
        else deduplicate_broker_snapshots(book.broker_snapshots, val_date)
    )
    coverage_pct = len(covered) / len(eligible) if eligible else 0.0
    if active_snaps:
        broker_pos_cnt = sum(len(s.get("positions") or []) for s in active_snaps)
        total_cnt = len(eligible) + broker_pos_cnt
        coverage_pct = len(covered) / total_cnt if total_cnt > 0 else 0.0
    if (excluded_reasons or active_snaps) and findings is not None:
        detail = "; ".join(excluded_reasons[:3])
        if active_snaps:
            detail = "broker snapshot positions excluded from manual-lot sleeve" + (f"; {detail}" if detail else "")
        findings.append(
            make_finding(
                "derived_twr_partial_coverage",
                f"Manual TWR excludes some inputs ({detail})",
                severity="info",
            )
        )

    return rows, coverage_pct


def evaluate_performance(
    book: PortfolioBook,
    nav: float,
    anchor_date: date,
    val_date: date,
    *,
    positions: list[PositionValuation],
    history: MarketHistory | None = None,
    deduplicated_snapshots: list[dict[str, Any]] | None = None,
    findings: list[Finding] | None = None,
) -> dict[str, Any]:
    cfg = book.config
    base_ccy = cfg.base_currency.upper()
    hist = history if history is not None else MarketHistory(book.market_history, base_ccy)

    audit = ManualHistory()
    if book.daily_performance:
        sorted_perf = sorted(book.daily_performance, key=lambda r: str(r["date"]))
        series_source = "provided"
        coverage_pct: float | None = 1.0
    else:
        sorted_perf, coverage_pct = derive_daily_performance(
            book,
            anchor_date,
            val_date,
            findings=findings,
            history=hist,
            deduplicated_snapshots=deduplicated_snapshots,
            audit=audit,
        )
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
        out.update(series_start=first_day.isoformat(), series_end=last_day.isoformat())
        try:
            out["period_twr"] = linked_twr(sorted_perf, first_day, last_day)
        except PerformanceUnavailable as exc:
            out["period_twr"] = {"twr": None, "reason": str(exc)}

        bench_series = dict(_extract_benchmark_returns(hist, cfg.benchmarks, base_currency=base_ccy, findings=findings))
        bench_series.update(book.benchmark_returns)
        if bench_series:
            out["benchmarks"] = {
                label: benchmark_statistics(sorted_perf, series) for label, series in bench_series.items()
            }

    snapshots = (
        deduplicated_snapshots
        if deduplicated_snapshots is not None
        else deduplicate_broker_snapshots(book.broker_snapshots, val_date)
    )
    add_performance_scope(out, book, snapshots, positions, findings or [], audit, anchor_date, val_date)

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
