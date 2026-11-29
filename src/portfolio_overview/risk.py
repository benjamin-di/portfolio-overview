"""Market risk (EWMA FHS VaR/ES) and FX translation sensitivity via `fhs-market-risk`."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from fhs_market_risk import build_market_risk
from fhs_market_risk import sensitivity as fx_sensitivity

from .schema import PortfolioConfig, PositionValuation


def resolve_bloomberg(history: pd.DataFrame, isin: str, ticker: str = "", ccy: str = "") -> str:
    """Resolve `Bloomberg` column matching `isin` (disambiguated by `ticker` and `ccy`)."""
    if "Bloomberg" not in history.columns or "ISIN" not in history.columns:
        return ticker
    sub = history[history["ISIN"] == isin]
    if sub.empty:
        return ticker
    if ticker and "Ticker" in sub.columns:
        by_t = sub[sub["Ticker"] == ticker]
        if not by_t.empty:
            sub = by_t
    if ccy and "Currency" in sub.columns:
        by_c = sub[sub["Currency"].astype(str).str.upper() == ccy.upper()]
        if not by_c.empty:
            sub = by_c
    vals = sub["Bloomberg"].dropna().astype(str).tolist()
    return vals[-1] if vals else ticker


def normalize_history_for_risk(history: pd.DataFrame, base_currency: str) -> pd.DataFrame:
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


def evaluate_risk(
    positions: list[PositionValuation],
    cash_for_risk: list[dict[str, Any]],
    facilities: list[dict[str, Any]],
    fx_components: list[dict[str, Any]],
    nav: float,
    history: pd.DataFrame | None,
    val_date: date,
    cfg: PortfolioConfig,
    lot_tickers: dict[tuple[str, str, str], str],
    findings: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    base_ccy = cfg.base_currency.upper()
    ccy_sens = (
        fx_sensitivity(
            fx_components,
            nav,
            base_currency=base_ccy,
            shock=cfg.fx_shock,
            materiality=cfg.fx_materiality,
        )
        if nav > 0 and fx_components
        else None
    )

    risk_out: dict[str, Any] | None = None
    if history is not None and not history.empty and nav > 0:
        try:
            hist_for_risk = normalize_history_for_risk(history, base_ccy)
            risk_positions = [
                {
                    "account": p.account,
                    "isin": p.isin,
                    "bloomberg": resolve_bloomberg(
                        hist_for_risk, p.isin, lot_tickers.get((p.account, p.isin, p.ccy), ""), p.ccy
                    ),
                    "name": p.name,
                    "ccy": p.ccy,
                    "asset_class": p.asset_class,
                    "mv": p.mv_base,
                    "notional": p.notional_base,
                    "risk_class": p.exposure_class,
                }
                for p in positions
            ]
            risk_liab = [{"account": f["account"], "ccy": f["ccy"], "mv": f["principal_base"]} for f in facilities]
            risk_out = build_market_risk(
                risk_positions,
                cash_for_risk,
                risk_liab,
                nav,
                hist_for_risk,
                [],
                val_date,
                base_currency=base_ccy,
            )
        except Exception as exc:
            findings.append({"code": "market_risk_unavailable", "message": str(exc)})
    return ccy_sens, risk_out
