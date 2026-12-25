"""Versioned input (`PortfolioBook`) and output (`PortfolioReport`) data contracts."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Literal, TypedDict

import pandas as pd

SCHEMA_VERSION = 1

FindingSeverity = Literal["info", "warning", "error"]


class Finding(TypedDict, total=False):
    code: str
    severity: FindingSeverity
    message: str
    account: str
    isin: str
    source: str


def make_finding(
    code: str,
    message: str,
    *,
    severity: FindingSeverity = "warning",
    account: str | None = None,
    isin: str | None = None,
    source: str | None = None,
) -> Finding:
    out: Finding = {"code": code, "severity": severity, "message": message}
    if account:
        out["account"] = account
    if isin:
        out["isin"] = isin
    if source:
        out["source"] = source
    return out


@dataclass(frozen=True)
class PortfolioConfig:
    base_currency: str = "EUR"
    valuation_date: date | None = None
    anchor_date: date | None = None
    display_timezone: str = "UTC"
    themes: dict[str, str] = field(default_factory=dict)
    exposure_overrides: dict[str, str] = field(default_factory=dict)
    product_currency_overrides: dict[str, str] = field(default_factory=dict)
    benchmarks: dict[str, str] = field(default_factory=dict)
    fx_shock: float = 0.10
    fx_materiality: float = 0.01
    risk_free_rate: float = 0.0
    opening_nav: float | None = None
    expected_period_pnl: float | None = None
    reset_swap_rates: dict[str, float] = field(default_factory=dict)
    market_tickers: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Lot:
    account: str
    name: str
    isin: str
    ccy: str
    asset_class: str
    qty: float
    ticker: str = ""
    lot_id: str = ""
    is_bond: bool = False
    cost_date: date | None = None
    sold_date: date | None = None
    avg_cost_local: float = 0.0
    cost_basis_base: float | None = None
    sell_price_local: float | None = None
    # Fetch-only price scaling divisor (applied by `portfolio-overview fetch`, never re-applied in `evaluate`).
    price_divisor: float = 1.0
    country: str = "Unclassified"
    sector: str = "Unclassified"
    issuer: str = "Unclassified"
    theme: str = ""
    economic_ccy: str = ""
    earmarked: bool = False


@dataclass(frozen=True)
class CashBalance:
    account: str
    name: str
    ccy: str
    balance_local: float
    as_of: date | None = None
    accrued_base: float = 0.0
    facility: str = "current"


@dataclass(frozen=True)
class CreditFacility:
    account: str
    name: str
    ccy: str
    principal_local: float
    as_of: date | None = None
    accrued_base: float = 0.0
    rate: float | None = None
    maturity: date | None = None


@dataclass(frozen=True)
class CashFlow:
    id: str
    date: date
    kind: str
    amount_base: float
    account: str = ""
    note: str = ""


@dataclass(frozen=True)
class IncomeEvent:
    date: date
    account: str
    isin: str
    amount_base: float
    kind: str = "dividend"
    ccy: str = ""
    status: str = "received"


@dataclass
class PortfolioBook:
    config: PortfolioConfig
    lots: list[Lot] = field(default_factory=list)
    cash: list[CashBalance] = field(default_factory=list)
    credit_facilities: list[CreditFacility] = field(default_factory=list)
    cash_flows: list[CashFlow] = field(default_factory=list)
    income: list[IncomeEvent] = field(default_factory=list)
    bond_terms: dict[str, dict[str, Any]] = field(default_factory=dict)
    broker_snapshots: list[dict[str, Any]] = field(default_factory=list)
    market_history: pd.DataFrame | None = None
    daily_performance: list[dict[str, Any]] = field(default_factory=list)
    benchmark_returns: dict[str, dict[str, float]] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION


@dataclass(frozen=True)
class PositionValuation:
    account: str
    name: str
    isin: str
    ccy: str
    economic_ccy: str
    asset_class: str
    exposure_class: str
    qty: float
    price_local: float | None
    price_date: str | None
    fx_base_per_unit: float
    mv_local: float
    mv_base: float
    accrued_base: float
    cost_basis_base: float | None
    unrealized_base: float | None
    is_bond: bool = False
    earmarked: bool = False
    country: str = "Unclassified"
    sector: str = "Unclassified"
    issuer: str = "Unclassified"
    theme: str = "Unclassified"
    source: str = "manual"
    bond_yield: dict[str, Any] | None = None
    notional_base: float | None = None
    ticker: str = ""


@dataclass(frozen=True)
class AccountSummary:
    account: str
    securities_base: float
    cash_base: float
    accruals_base: float
    debt_base: float
    nav_base: float
    weight: float | None
    accounting_dates: list[str] = field(default_factory=list)


@dataclass
class ValuationResult:
    """Internal typed handoff from `valuation.evaluate_balances` to downstream stages."""

    nav: float
    gross_assets: float
    total_debt: float
    accounts: list[AccountSummary]
    positions: list[PositionValuation]
    allocation_by_exposure: dict[str, float]
    allocation_by_theme: dict[str, float]
    allocation_by_nav: dict[str, float]
    fx_components: list[dict[str, Any]]
    bond_summary_rows: list[dict[str, Any]]
    facilities: list[dict[str, Any]]
    cash_for_risk: list[dict[str, Any]]
    deduplicated_snapshots: list[dict[str, Any]]
    findings: list[Finding]


@dataclass
class PortfolioReport:
    schema_version: int
    base_currency: str
    valuation_date: str
    anchor_date: str
    nav: float
    gross_assets: float
    total_debt: float
    accounts: list[AccountSummary]
    positions: list[PositionValuation]
    allocation_by_exposure: dict[str, float]
    allocation_by_theme: dict[str, float]
    currency_sensitivity: dict[str, Any] | None
    market_risk: dict[str, Any] | None
    bond_analytics: dict[str, Any] | None
    performance: dict[str, Any]
    credit_facilities: list[dict[str, Any]]
    findings: list[Finding] = field(default_factory=list)
    allocation_by_nav: dict[str, float] = field(default_factory=dict)
    concentration: dict[str, Any] | None = None
    income_summary: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
