"""Pure, zero-network, base-currency-agnostic portfolio evaluation engine."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date
from typing import Any

import pandas as pd
from fhs_market_risk import build_market_risk, product_currency
from fhs_market_risk import sensitivity as fx_sensitivity
from portfolio_twr import (
    PerformanceUnavailable,
    benchmark_statistics,
    linked_twr,
    monthly_returns,
    risk_statistics,
)

from .schema import (
    SCHEMA_VERSION,
    AccountSummary,
    PortfolioBook,
    PortfolioReport,
    PositionValuation,
)


def classify_exposure(
    asset_class: str, isin: str = "", name: str = "", sector: str = "", overrides: dict[str, str] | None = None
) -> str:
    if overrides and isin in overrides:
        return overrides[isin]
    if asset_class in ("Future", "Futures"):
        return "Futures"
    if asset_class in ("Equity", "Equity ETF"):
        return "Listed equities"
    if asset_class == "Private Equity":
        return "Private equity"
    if asset_class == "Bond":
        return "Bank AT1" if "AT1" in name.upper() else "Other fixed income"
    if asset_class in ("Commodity ETC", "Commodity ETF"):
        return "Gold" if sector.lower() == "gold" or "gold" in name.lower() else "Other commodities"
    return "Unclassified"


def _latest_fx(history: pd.DataFrame | None, ccy: str, base_currency: str, as_of: date) -> tuple[float, str | None]:
    if ccy == base_currency:
        return 1.0, as_of.isoformat()
    if history is None or history.empty:
        raise ValueError(f"Missing FX rate for {ccy}/{base_currency} on or before {as_of}")
    # Support canonical eod-market-data FX rows (ISIN="FX:USD/EUR" or Ticker="USDEUR=X" / Currency==ccy).
    fx_isin = f"FX:{ccy}/{base_currency}"
    sub = history[(history["ISIN"] == fx_isin) & (history["Date"] <= as_of)].sort_values("Date")
    if not sub.empty:
        row = sub.iloc[-1]
        val = float(row["Close local"])
        if math.isfinite(val) and val > 0:
            return val, str(row["Date"])
    inv_isin = f"FX:{base_currency}/{ccy}"
    sub_inv = history[(history["ISIN"] == inv_isin) & (history["Date"] <= as_of)].sort_values("Date")
    if not sub_inv.empty:
        row = sub_inv.iloc[-1]
        val = float(row["Close local"])
        if math.isfinite(val) and val > 0:
            return 1.0 / val, str(row["Date"])
    raise ValueError(f"Missing FX rate for {ccy}/{base_currency} on or before {as_of}")


def _latest_price(history: pd.DataFrame | None, isin: str, ticker: str, as_of: date) -> tuple[float | None, str | None]:
    if history is None or history.empty:
        return None, None
    mask = history["Date"] <= as_of
    sub = history[mask & (history["ISIN"] == isin)].sort_values("Date")
    if sub.empty and ticker and "Ticker" in history.columns:
        sub = history[mask & (history["Ticker"] == ticker)].sort_values("Date")
    if sub.empty:
        return None, None
    row = sub.iloc[-1]
    val = float(row["Close local"])
    return (val if math.isfinite(val) else None), str(row["Date"])


def _resolve_bloomberg(history: pd.DataFrame, isin: str, ticker: str = "") -> str:
    """Resolve the `Bloomberg` column value matching `isin` (disambiguated by `ticker` if present)."""
    if "Bloomberg" not in history.columns or "ISIN" not in history.columns:
        return ticker
    sub = history[history["ISIN"] == isin]
    if sub.empty:
        return ticker
    if ticker and "Ticker" in sub.columns:
        by_t = sub[sub["Ticker"] == ticker]
        if not by_t.empty:
            sub = by_t
    vals = sub["Bloomberg"].dropna().astype(str).tolist()
    return vals[-1] if vals else ticker


def _normalize_history_for_risk(history: pd.DataFrame, base_currency: str) -> pd.DataFrame:
    """Ensure `fhs-market-risk` sees `{base_currency}{ccy}=X` FX rows even when callers supply inverse pairs."""
    if "ISIN" not in history.columns or "Close local" not in history.columns:
        return history
    existing_tickers = set(history["Ticker"].dropna().astype(str)) if "Ticker" in history.columns else set()
    extra_rows: list[pd.DataFrame] = []
    fx_mask = history["ISIN"].astype(str).str.startswith("FX:")
    for fx_isin, grp in history[fx_mask].groupby("ISIN"):
        pair = str(fx_isin)[3:]
        if "/" not in pair:
            continue
        lhs, rhs = pair.split("/", 1)
        if rhs == base_currency and lhs != base_currency:
            target_ticker = f"{base_currency}{lhs}=X"
            if target_ticker not in existing_tickers:
                inv = grp.copy()
                vals = pd.to_numeric(inv["Close local"], errors="coerce")
                inv["Close local"] = 1.0 / vals
                inv["Ticker"] = target_ticker
                inv["ISIN"] = f"FX:{base_currency}/{lhs}"
                if "Bloomberg" in inv.columns:
                    inv["Bloomberg"] = f"{base_currency}{lhs}"
                extra_rows.append(inv)
                existing_tickers.add(target_ticker)
    if not extra_rows:
        return history
    return pd.concat([history, *extra_rows], ignore_index=True)


def _infer_valuation_date(book: PortfolioBook) -> date:
    if book.config.valuation_date is not None:
        return book.config.valuation_date
    candidates: list[date] = []
    if book.market_history is not None and not book.market_history.empty and "Date" in book.market_history.columns:
        candidates.append(max(book.market_history["Date"]))
    for c in book.cash:
        if c.as_of is not None:
            candidates.append(c.as_of)
    for snap in book.broker_snapshots:
        as_of = snap.get("end") or snap.get("to_date") or snap.get("accounting_date")
        if as_of:
            candidates.append(date.fromisoformat(str(as_of)[:10]))
    if not candidates:
        raise ValueError("Cannot infer valuation_date: set config.valuation_date or provide dated inputs")
    return max(candidates)


def _compute_bond_yield(terms: dict[str, Any], clean: float, price_date: date) -> dict[str, Any]:
    try:
        from callable_bond_analytics import calculate
    except ImportError:
        return {"ytc": None, "status": "Unavailable: install portfolio-overview[bonds] for QuantLib bond analytics"}
    try:
        res = calculate(terms, clean, price_date)
        return {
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
        return {"ytc": None, "status": f"Unavailable: {exc}"}


def evaluate(book: PortfolioBook) -> PortfolioReport:
    """Evaluate a `PortfolioBook` into a reconciled, base-currency-agnostic `PortfolioReport`."""
    cfg = book.config
    base_ccy = cfg.base_currency.upper()
    val_date = _infer_valuation_date(book)
    anchor_date = cfg.anchor_date or date(val_date.year - 1, 12, 31)
    findings: list[dict[str, Any]] = []

    accounts_map: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"securities": 0.0, "cash": 0.0, "accruals": 0.0, "debt": 0.0, "dates": set()}
    )
    positions: list[PositionValuation] = []
    fx_components: list[dict[str, Any]] = []
    bond_summary_rows: list[dict[str, Any]] = []

    # 1. Evaluate manual lots (active on val_date).
    for lot in book.lots:
        if lot.sold_date is not None and lot.sold_date <= val_date:
            continue
        if lot.cost_date is not None and lot.cost_date > val_date:
            continue
        if abs(lot.qty) < 1e-12:
            continue
        px, px_date = _latest_price(book.market_history, lot.isin, lot.ticker, val_date)
        if px is None:
            px = lot.avg_cost_local if lot.avg_cost_local > 0 else 0.0
            findings.append(
                {
                    "code": "missing_market_price",
                    "account": lot.account,
                    "isin": lot.isin,
                    "message": f"No market price for {lot.name} ({lot.isin}) on or before {val_date}; using cost mark",
                }
            )
        fx_rate, _ = _latest_fx(book.market_history, lot.ccy, base_ccy, val_date)
        scale = 0.01 if lot.is_bond else 1.0
        mv_local = lot.qty * px * scale
        mv_base = mv_local * fx_rate

        bond_yield: dict[str, Any] | None = None
        accrued_base = 0.0
        if lot.is_bond and lot.isin in book.bond_terms and px > 0:
            terms = book.bond_terms[lot.isin]
            b_date = date.fromisoformat(px_date) if px_date else val_date
            bond_yield = _compute_bond_yield(terms, px, b_date)
            if bond_yield.get("accrued") is not None:
                accrued_base = lot.qty * (float(bond_yield["accrued"]) / 100.0) * fx_rate
            if bond_yield.get("ytc") is not None:
                bond_summary_rows.append(
                    {
                        "name": lot.name,
                        "isin": lot.isin,
                        "nominal": lot.qty,
                        "clean": float(bond_yield["clean"]),
                        "dirty": float(bond_yield["dirty"]),
                        "current_yield": float(bond_yield["current_yield"]) * 100.0,
                        "ytc": float(bond_yield["ytc"]) * 100.0,
                        "yrs_to_call": float(bond_yield["years_to_call"]),
                        "modified_duration": float(bond_yield["modified_duration"]),
                    }
                )

        cost_base = (
            lot.cost_basis_base
            if lot.cost_basis_base is not None
            else (lot.qty * lot.avg_cost_local * scale * fx_rate if lot.avg_cost_local > 0 else None)
        )
        unrealized = (mv_base - cost_base) if cost_base is not None else None
        theme = lot.theme or cfg.themes.get(lot.isin, "Unclassified")
        exp_cls = classify_exposure(lot.asset_class, lot.isin, lot.name, lot.sector, cfg.exposure_overrides)
        econ_ccy = product_currency(
            lot.isin,
            lot.ccy,
            metadata={"economic_ccy": lot.economic_ccy} if lot.economic_ccy else None,
            overrides=cfg.product_currency_overrides,
        )

        pos = PositionValuation(
            account=lot.account,
            name=lot.name,
            isin=lot.isin,
            ccy=lot.ccy,
            economic_ccy=econ_ccy,
            asset_class=lot.asset_class,
            exposure_class=exp_cls,
            qty=lot.qty,
            price_local=px,
            price_date=px_date,
            fx_base_per_unit=fx_rate,
            mv_local=mv_local,
            mv_base=mv_base,
            accrued_base=accrued_base,
            cost_basis_base=cost_base,
            unrealized_base=unrealized,
            is_bond=lot.is_bond,
            country=lot.country,
            sector=lot.sector,
            issuer=lot.issuer,
            theme=theme,
            source="manual",
            bond_yield=bond_yield,
        )
        positions.append(pos)
        acct = accounts_map[lot.account]
        acct["securities"] += mv_base
        acct["accruals"] += accrued_base
        if px_date:
            acct["dates"].add(px_date)
        fx_components.append({"ccy": econ_ccy, "value": mv_base})
        if abs(accrued_base) > 1e-9:
            fx_components.append({"ccy": lot.ccy, "value": accrued_base})

    # 2. Evaluate optional broker snapshots (supports both ibkr_account.parse() and generic dicts).
    broker_cash_for_risk: list[dict[str, Any]] = []
    for snap in book.broker_snapshots:
        acct_name = str(snap.get("account_name") or snap.get("account") or "Broker")
        acct = accounts_map[acct_name]
        snap_date = str(snap.get("end") or snap.get("to_date") or snap.get("accounting_date") or val_date.isoformat())[
            :10
        ]
        acct["dates"].add(snap_date)
        for bp in snap.get("positions") or []:
            qty = float(bp.get("qty", 0.0))
            if abs(qty) < 1e-12:
                continue
            ccy = str(bp.get("ccy", base_ccy)).upper()
            raw_fx = bp.get("market_fx") if bp.get("market_fx") is not None else bp.get("fx")
            fx_rate = (
                float(raw_fx) if raw_fx is not None else _latest_fx(book.market_history, ccy, base_ccy, val_date)[0]
            )
            if bp.get("nav_value") is not None:
                mv_local = float(bp["nav_value"])
                mv_base = mv_local * fx_rate
            elif bp.get("market_value") is not None:
                mv_base = float(bp["market_value"])
                mv_local = mv_base / fx_rate if fx_rate else 0.0
            elif bp.get("value") is not None:
                mv_local = float(bp["value"])
                mv_base = mv_local * fx_rate
            else:
                mv_local = 0.0
                mv_base = 0.0
            raw_accrued = bp.get("accrued")
            accrued_base = float(raw_accrued) * fx_rate if raw_accrued is not None else 0.0
            isin = str(bp.get("isin") or bp.get("symbol") or "")
            name = str(bp.get("name") or bp.get("symbol") or isin)
            asset_cls = "Bond" if bp.get("asset") == "BOND" else ("Future" if bp.get("asset") == "FUT" else "Equity")
            econ_ccy = product_currency(isin, ccy, overrides=cfg.product_currency_overrides)
            exp_cls = classify_exposure(asset_cls, isin, name, "", cfg.exposure_overrides)
            positions.append(
                PositionValuation(
                    account=acct_name,
                    name=name,
                    isin=isin,
                    ccy=ccy,
                    economic_ccy=econ_ccy,
                    asset_class=asset_cls,
                    exposure_class=exp_cls,
                    qty=qty,
                    price_local=float(bp["price"]) if bp.get("price") is not None else None,
                    price_date=snap_date,
                    fx_base_per_unit=fx_rate,
                    mv_local=mv_local,
                    mv_base=mv_base,
                    accrued_base=accrued_base,
                    cost_basis_base=float(bp["cost"]) * fx_rate if bp.get("cost") is not None else None,
                    unrealized_base=None,
                    is_bond=asset_cls == "Bond",
                    theme=cfg.themes.get(isin, "Unclassified"),
                    source="broker_snapshot",
                )
            )
            acct["securities"] += mv_base
            acct["accruals"] += accrued_base
            fx_components.append({"ccy": econ_ccy, "value": mv_base})
            if abs(accrued_base) > 1e-9:
                fx_components.append({"ccy": ccy, "value": accrued_base})
        raw_cash = snap.get("cash") or {}
        if isinstance(raw_cash, dict):
            cash_entries = [(str(k).upper(), float(v), None) for k, v in raw_cash.items()]
        else:
            cash_entries = [
                (
                    str(item["ccy"]).upper(),
                    float(item.get("amount", item.get("balance", 0.0))),
                    float(item["fx"]) if item.get("fx") is not None else None,
                )
                for item in raw_cash
            ]
        for c_ccy, amount_local, snap_fx in cash_entries:
            fx_rate = snap_fx if snap_fx is not None else _latest_fx(book.market_history, c_ccy, base_ccy, val_date)[0]
            amt_base = amount_local * fx_rate
            acct["cash"] += amt_base
            fx_components.append({"ccy": c_ccy, "value": amt_base})
            broker_cash_for_risk.append({"account": acct_name, "ccy": c_ccy, "mv": amt_base})

    # 3. Evaluate manual cash balances.
    for cash_row in book.cash:
        fx_rate, _ = _latest_fx(book.market_history, cash_row.ccy, base_ccy, val_date)
        mv_base = cash_row.balance_local * fx_rate
        acct = accounts_map[cash_row.account]
        acct["cash"] += mv_base
        acct["accruals"] += cash_row.accrued_base
        if cash_row.as_of:
            acct["dates"].add(cash_row.as_of.isoformat())
        fx_components.append({"ccy": cash_row.ccy, "value": mv_base + cash_row.accrued_base})

    # 4. Evaluate credit facilities (0, 1, or N — replaces singular LOMBARD).
    facilities_out: list[dict[str, Any]] = []
    for fac in book.credit_facilities:
        fx_rate, _ = _latest_fx(book.market_history, fac.ccy, base_ccy, val_date)
        # Principal is stored as a signed liability (negative) or positive debt converted to negative.
        signed_local = -abs(fac.principal_local)
        debt_base = signed_local * fx_rate
        acct = accounts_map[fac.account]
        acct["debt"] += debt_base
        acct["accruals"] += fac.accrued_base
        if fac.as_of:
            acct["dates"].add(fac.as_of.isoformat())
        fx_components.append({"ccy": fac.ccy, "value": debt_base + fac.accrued_base})
        facilities_out.append(
            {
                "account": fac.account,
                "name": fac.name,
                "ccy": fac.ccy,
                "principal_local": signed_local,
                "principal_base": debt_base,
                "accrued_base": fac.accrued_base,
                "rate": fac.rate,
                "maturity": fac.maturity.isoformat() if fac.maturity else None,
                "as_of": fac.as_of.isoformat() if fac.as_of else None,
            }
        )

    # 5. Consolidate account NAVs and totals.
    account_rows: list[AccountSummary] = []
    nav = 0.0
    gross_assets = 0.0
    total_debt = 0.0
    for name, a in sorted(accounts_map.items()):
        acct_nav = a["securities"] + a["cash"] + a["accruals"] + a["debt"]
        nav += acct_nav
        gross_assets += a["securities"] + max(a["cash"], 0.0) + max(a["accruals"], 0.0)
        total_debt += a["debt"] + min(a["cash"], 0.0) + min(a["accruals"], 0.0)
        account_rows.append(
            AccountSummary(
                account=name,
                securities_base=a["securities"],
                cash_base=a["cash"],
                accruals_base=a["accruals"],
                debt_base=a["debt"],
                nav_base=acct_nav,
                weight=None,
                accounting_dates=sorted(a["dates"]),
            )
        )
    account_rows = [
        AccountSummary(
            account=a.account,
            securities_base=a.securities_base,
            cash_base=a.cash_base,
            accruals_base=a.accruals_base,
            debt_base=a.debt_base,
            nav_base=a.nav_base,
            weight=(a.nav_base / nav) if nav > 0 else None,
            accounting_dates=a.accounting_dates,
        )
        for a in sorted(account_rows, key=lambda r: (-r.nav_base, r.account))
    ]

    # 6. Allocation views.
    alloc_exposure: dict[str, float] = defaultdict(float)
    alloc_theme: dict[str, float] = defaultdict(float)
    for p in positions:
        alloc_exposure[p.exposure_class] += p.mv_base
        alloc_theme[p.theme] += p.mv_base

    # 7. Currency sensitivity via fhs-market-risk (base-currency-agnostic).
    ccy_sens: dict[str, Any] | None = None
    if nav > 0 and fx_components:
        ccy_sens = fx_sensitivity(
            fx_components,
            nav,
            base_currency=base_ccy,
            shock=cfg.fx_shock,
            materiality=cfg.fx_materiality,
        )

    # 8. Market risk via fhs-market-risk (optional if history has sufficient lookback).
    risk_out: dict[str, Any] | None = None
    if book.market_history is not None and not book.market_history.empty and nav > 0:
        try:
            hist_for_risk = _normalize_history_for_risk(book.market_history, base_ccy)
            lot_tickers = {(lot.account, lot.isin): lot.ticker for lot in book.lots}
            risk_positions = [
                {
                    "account": p.account,
                    "isin": p.isin,
                    "bloomberg": _resolve_bloomberg(hist_for_risk, p.isin, lot_tickers.get((p.account, p.isin), "")),
                    "name": p.name,
                    "ccy": p.ccy,
                    "asset_class": p.asset_class,
                    "mv": p.mv_base,
                    "risk_class": p.exposure_class,
                }
                for p in positions
            ]
            risk_cash = [
                {
                    "account": c.account,
                    "ccy": c.ccy,
                    "mv": c.balance_local * _latest_fx(book.market_history, c.ccy, base_ccy, val_date)[0],
                }
                for c in book.cash
            ] + broker_cash_for_risk
            risk_liab = [{"account": f["account"], "ccy": f["ccy"], "mv": f["principal_base"]} for f in facilities_out]
            risk_out = build_market_risk(
                risk_positions,
                risk_cash,
                risk_liab,
                nav,
                hist_for_risk,
                [],
                val_date,
                base_currency=base_ccy,
            )
        except Exception as exc:
            findings.append({"code": "market_risk_unavailable", "message": str(exc)})

    # 9. Callable bond portfolio summary (when callable-bond-analytics is installed & bonds present).
    bond_out: dict[str, Any] | None = None
    if bond_summary_rows:
        try:
            from callable_bond_analytics import portfolio_yield_summary

            bond_out = {
                "summary": portfolio_yield_summary(bond_summary_rows),
                "bonds": bond_summary_rows,
            }
        except ImportError:
            bond_out = {"summary": None, "bonds": bond_summary_rows}

    # 10. Performance via portfolio-twr (linked TWR, risk stats, monthly, benchmarks).
    sorted_perf = sorted(book.daily_performance, key=lambda r: str(r["date"]))
    perf_out: dict[str, Any] = {"daily_sessions": len(sorted_perf)}
    if sorted_perf:
        perf_out["risk"] = risk_statistics(sorted_perf, rf_annual=cfg.risk_free_rate)
        perf_out["monthly"] = monthly_returns(sorted_perf)
        first_day = date.fromisoformat(str(sorted_perf[0]["date"]))
        last_day = date.fromisoformat(str(sorted_perf[-1]["date"]))
        try:
            perf_out["period_twr"] = linked_twr(sorted_perf, first_day, last_day)
        except PerformanceUnavailable as exc:
            perf_out["period_twr"] = {"twr": None, "reason": str(exc)}
        if book.benchmark_returns:
            perf_out["benchmarks"] = {
                label: benchmark_statistics(sorted_perf, series) for label, series in book.benchmark_returns.items()
            }

    return PortfolioReport(
        schema_version=SCHEMA_VERSION,
        base_currency=base_ccy,
        valuation_date=val_date.isoformat(),
        anchor_date=anchor_date.isoformat(),
        nav=nav,
        gross_assets=gross_assets,
        total_debt=total_debt,
        accounts=account_rows,
        positions=positions,
        allocation_by_exposure=dict(sorted(alloc_exposure.items(), key=lambda kv: -kv[1])),
        allocation_by_theme=dict(sorted(alloc_theme.items(), key=lambda kv: -kv[1])),
        currency_sensitivity=ccy_sens,
        market_risk=risk_out,
        bond_analytics=bond_out,
        performance=perf_out,
        credit_facilities=facilities_out,
        findings=findings,
    )
