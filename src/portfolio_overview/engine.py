"""Pure Layer-2 portfolio evaluation orchestrator (`PortfolioBook` -> `PortfolioReport`)."""

from __future__ import annotations

from datetime import date

from .analytics import concentration_metrics, summarize_income
from .bonds import summarize_bonds
from .market_data import MarketHistory
from .performance import evaluate_performance
from .risk import evaluate_risk
from .schema import SCHEMA_VERSION, PortfolioBook, PortfolioReport
from .valuation import evaluate_balances


def _infer_valuation_date(book: PortfolioBook, history: MarketHistory) -> date:
    if book.config.valuation_date is not None:
        return book.config.valuation_date
    candidates: list[date] = []
    if not history.is_empty and "Date" in history.df.columns:
        candidates.append(max(history.df["Date"]))
    for c in book.cash:
        if c.as_of is not None:
            candidates.append(c.as_of)
    for snap in book.broker_snapshots:
        as_of = snap.get("end") or snap.get("to_date") or snap.get("accounting_date")
        if as_of:
            try:
                candidates.append(date.fromisoformat(str(as_of)[:10]))
            except ValueError:
                continue
    if not candidates:
        raise ValueError("Cannot infer valuation_date: set config.valuation_date or provide dated inputs")
    return max(candidates)


def evaluate(book: PortfolioBook) -> PortfolioReport:
    """Evaluate a `PortfolioBook` into a reconciled, base-currency-agnostic `PortfolioReport`."""
    cfg = book.config
    base_ccy = cfg.base_currency.upper()
    history = MarketHistory(book.market_history, base_ccy)
    val_date = _infer_valuation_date(book, history)
    anchor_date = cfg.anchor_date or date(val_date.year - 1, 12, 31)

    bal = evaluate_balances(book, val_date, history=history)
    ccy_sens, risk_out = evaluate_risk(
        bal.positions,
        bal.cash_for_risk,
        bal.facilities,
        bal.fx_components,
        bal.nav,
        history,
        val_date,
        cfg,
        bal.findings,
    )
    bond_out = summarize_bonds(bal.bond_summary_rows)
    perf_out = evaluate_performance(
        book,
        bal.nav,
        anchor_date,
        val_date,
        history=history,
        positions=bal.positions,
        deduplicated_snapshots=bal.deduplicated_snapshots,
        findings=bal.findings,
    )
    conc_out = concentration_metrics(bal.positions, bal.nav)
    inc_out = summarize_income(
        book.income,
        val_date=val_date,
        has_broker_snapshots=bool(bal.deduplicated_snapshots),
    )

    return PortfolioReport(
        schema_version=SCHEMA_VERSION,
        base_currency=base_ccy,
        valuation_date=val_date.isoformat(),
        anchor_date=anchor_date.isoformat(),
        nav=bal.nav,
        gross_assets=bal.gross_assets,
        total_debt=bal.total_debt,
        accounts=bal.accounts,
        positions=bal.positions,
        allocation_by_exposure=bal.allocation_by_exposure,
        allocation_by_theme=bal.allocation_by_theme,
        allocation_by_nav=bal.allocation_by_nav,
        currency_sensitivity=ccy_sens,
        market_risk=risk_out,
        bond_analytics=bond_out,
        performance=perf_out,
        credit_facilities=bal.facilities,
        findings=bal.findings,
        concentration=conc_out,
        income_summary=inc_out,
    )
