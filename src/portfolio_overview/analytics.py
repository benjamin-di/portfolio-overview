"""Pure executive analytics over evaluated positions and recorded income."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from typing import Any

from .schema import IncomeEvent, PositionValuation

_ETF_CLASSES = {"Equity ETF", "Commodity ETF", "Commodity ETC", "Bond ETF", "ETF"}
_ISSUER_COVERAGE_MIN = 0.80


def concentration_metrics(positions: Sequence[PositionValuation], nav: float) -> dict[str, Any] | None:
    """Security-level and classified-issuer concentration (HHI, Effective N, Top-5 / Top-10).

    Security weights are strictly normalized over positive-MV securities (`sum(w) == 1.0`) so
    HHI and Effective N remain mathematically valid regardless of cash drag or leverage.
    Issuer HHI excludes `"Unclassified"` and broad ETF/ETC sponsors, and is suppressed when
    classified non-ETF issuer coverage is below 80% of non-ETF securities MV.
    """
    by_sec_raw: dict[str, float] = defaultdict(float)
    by_issuer_raw: dict[str, float] = defaultdict(float)
    non_etf_total = 0.0
    classified_issuer_total = 0.0
    futures_notional_abs = 0.0

    for p in positions:
        if p.asset_class in ("Future", "Futures") and p.notional_base is not None:
            futures_notional_abs += abs(p.notional_base)
        mv = float(p.mv_base or 0.0)
        if mv <= 0.0:
            continue
        sec_key = p.isin or p.name or "unknown"
        by_sec_raw[sec_key] += mv

        if p.asset_class not in _ETF_CLASSES:
            non_etf_total += mv
            raw_issuer = (p.issuer or "").strip()
            if raw_issuer and raw_issuer.lower() != "unclassified":
                by_issuer_raw[raw_issuer] += mv
                classified_issuer_total += mv

    total_sec = sum(by_sec_raw.values())
    if total_sec <= 0.0:
        return None

    sec_vals = sorted(by_sec_raw.values(), reverse=True)
    sec_w = [v / total_sec for v in sec_vals]
    sec_hhi = sum(w * w for w in sec_w)
    top5_base = sum(sec_vals[:5])
    top10_base = sum(sec_vals[:10])

    issuer_cov = (classified_issuer_total / non_etf_total) if non_etf_total > 0 else 0.0
    if non_etf_total > 0 and issuer_cov >= _ISSUER_COVERAGE_MIN and classified_issuer_total > 0:
        iss_w = [v / classified_issuer_total for v in by_issuer_raw.values()]
        iss_hhi: float | None = sum(w * w for w in iss_w)
        iss_eff_n: float | None = (1.0 / iss_hhi) if iss_hhi > 0 else None
    else:
        iss_hhi = None
        iss_eff_n = None

    return {
        "securities_count": len(by_sec_raw),
        "total_securities_base": total_sec,
        "security_hhi": sec_hhi,
        "security_effective_n": (1.0 / sec_hhi) if sec_hhi > 0 else None,
        "top5_share_of_securities": top5_base / total_sec,
        "top10_share_of_securities": top10_base / total_sec,
        "top5_share_of_nav": (top5_base / nav) if nav > 0 else None,
        "top10_share_of_nav": (top10_base / nav) if nav > 0 else None,
        "classified_issuer_coverage": issuer_cov,
        "issuers_count": len(by_issuer_raw),
        "issuer_hhi": iss_hhi,
        "issuer_effective_n": iss_eff_n,
        "futures_gross_notional_base": futures_notional_abs if futures_notional_abs > 0 else 0.0,
    }


def summarize_income(
    income: Sequence[IncomeEvent],
    *,
    val_date: date | None = None,
    has_broker_snapshots: bool = False,
) -> dict[str, Any] | None:
    """Summarize recorded `status == 'received'` income events on or before `val_date`."""
    received = [ev for ev in income if ev.status.lower() == "received" and (val_date is None or ev.date <= val_date)]
    if not received:
        return None

    by_kind: dict[str, float] = defaultdict(float)
    by_ccy: dict[str, float] = defaultdict(float)
    by_account: dict[str, float] = defaultdict(float)
    dates = sorted(ev.date for ev in received)

    total = 0.0
    for ev in received:
        amt = float(ev.amount_base)
        total += amt
        by_kind[ev.kind] += amt
        by_ccy[(ev.ccy or "UNKNOWN").upper()] += amt
        by_account[ev.account] += amt

    scope_note = (
        "Includes recorded income.yaml receipts only; broker snapshot cash transactions are not aggregated."
        if has_broker_snapshots
        else "Recorded income.yaml receipts."
    )
    return {
        "count": len(received),
        "total_base": total,
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "by_kind": dict(sorted(by_kind.items(), key=lambda kv: -kv[1])),
        "by_currency": dict(sorted(by_ccy.items(), key=lambda kv: -kv[1])),
        "by_account": dict(sorted(by_account.items(), key=lambda kv: -kv[1])),
        "scope_note": scope_note,
    }
