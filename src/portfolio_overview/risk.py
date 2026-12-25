"""Market risk (EWMA FHS VaR/ES) and FX translation sensitivity via `fhs-market-risk`."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from fhs_market_risk import build_market_risk
from fhs_market_risk import sensitivity as fx_sensitivity

from .market_data import MarketHistory
from .schema import Finding, PortfolioConfig, PositionValuation, make_finding


def resolve_bloomberg(history: pd.DataFrame, isin: str, ticker: str = "", ccy: str = "") -> str:
    """Resolve `Bloomberg` column matching `isin` (disambiguated by `ticker` and `ccy`)."""
    return MarketHistory(history, "USD").bloomberg_for(isin, ticker, ccy)


def normalize_history_for_risk(history: pd.DataFrame, base_currency: str) -> pd.DataFrame:
    """Ensure `fhs-market-risk` sees `{base_currency}{ccy}=X` FX rows even when callers supply inverse pairs."""
    return MarketHistory(history, base_currency).to_risk_dataframe()


def evaluate_risk(
    positions: list[PositionValuation],
    cash_for_risk: list[dict[str, Any]],
    facilities: list[dict[str, Any]],
    fx_components: list[dict[str, Any]],
    nav: float,
    history: MarketHistory | pd.DataFrame | None,
    val_date: date,
    cfg: PortfolioConfig,
    findings: list[Finding],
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

    hist = history if isinstance(history, MarketHistory) else MarketHistory(history, base_ccy)
    risk_out: dict[str, Any] | None = None
    if not hist.is_empty and nav > 0:
        try:
            hist_for_risk = hist.to_risk_dataframe()
            risk_positions = [
                {
                    "account": p.account,
                    "isin": p.isin,
                    "bloomberg": hist.bloomberg_for(p.isin, p.ticker, p.ccy),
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
            findings.append(make_finding("market_risk_unavailable", str(exc)))
    return ccy_sens, risk_out
