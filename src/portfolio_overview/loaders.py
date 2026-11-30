"""Load a `PortfolioBook` from plain YAML/CSV files plus optional IBKR Flex XML."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from eod_market_data import store as eod_store
from ibkr_flex_accounting import account as ibkr_account

from .schema import (
    CashBalance,
    CashFlow,
    CreditFacility,
    IncomeEvent,
    Lot,
    PortfolioBook,
    PortfolioConfig,
)


def _opt_date(val: Any) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val)[:10])


def _load_yaml(path: Path) -> Any:
    if not path.exists():
        return None
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_book(directory: Path | str) -> PortfolioBook:
    """Load a self-contained portfolio directory into a validated `PortfolioBook`."""
    root = Path(directory)
    if not root.is_dir():
        raise FileNotFoundError(f"Portfolio directory not found: {root}")

    raw_cfg = _load_yaml(root / "portfolio.yaml") or {}
    config = PortfolioConfig(
        base_currency=str(raw_cfg.get("base_currency", "EUR")).upper(),
        valuation_date=_opt_date(raw_cfg.get("valuation_date")),
        anchor_date=_opt_date(raw_cfg.get("anchor_date")),
        display_timezone=str(raw_cfg.get("display_timezone", "UTC")),
        themes=dict(raw_cfg.get("themes") or {}),
        exposure_overrides=dict(raw_cfg.get("exposure_overrides") or {}),
        product_currency_overrides=dict(raw_cfg.get("product_currency_overrides") or {}),
        benchmarks=dict(raw_cfg.get("benchmarks") or {}),
        fx_shock=float(raw_cfg.get("fx_shock", 0.10)),
        fx_materiality=float(raw_cfg.get("fx_materiality", 0.01)),
        risk_free_rate=float(raw_cfg.get("risk_free_rate", 0.0)),
        opening_nav=float(raw_cfg["opening_nav"]) if raw_cfg.get("opening_nav") is not None else None,
        expected_period_pnl=(
            float(raw_cfg["expected_period_pnl"]) if raw_cfg.get("expected_period_pnl") is not None else None
        ),
        reset_swap_rates={str(k): float(v) for k, v in (raw_cfg.get("reset_swap_rates") or {}).items()},
        market_tickers=dict(raw_cfg.get("market_tickers") or {}),
    )

    raw_lots = _load_yaml(root / "lots.yaml") or {}
    lot_items = raw_lots.get("lots", raw_lots) if isinstance(raw_lots, dict) else raw_lots
    lots = [
        Lot(
            account=str(item["account"]),
            name=str(item["name"]),
            isin=str(item["isin"]),
            ccy=str(item["ccy"]).upper(),
            asset_class=str(item.get("asset_class", "Equity")),
            qty=float(item["qty"]),
            ticker=str(item.get("ticker") or item.get("bloomberg") or ""),
            lot_id=str(item.get("lot_id") or ""),
            is_bond=bool(item.get("is_bond", str(item.get("asset_class", "")) == "Bond")),
            cost_date=_opt_date(item.get("cost_date")),
            sold_date=_opt_date(item.get("sold_date")),
            avg_cost_local=float(item.get("avg_cost_local", 0.0)),
            cost_basis_base=(float(item["cost_basis_base"]) if item.get("cost_basis_base") is not None else None),
            sell_price_local=(float(item["sell_price_local"]) if item.get("sell_price_local") is not None else None),
            price_divisor=float(item.get("price_divisor", 1.0)),
            country=str(item.get("country") or "Unclassified"),
            sector=str(item.get("sector") or "Unclassified"),
            issuer=str(item.get("issuer") or "Unclassified"),
            theme=str(item.get("theme") or ""),
            economic_ccy=str(item.get("economic_ccy") or ""),
            earmarked=bool(item.get("earmarked", False)),
        )
        for item in (lot_items or [])
    ]

    raw_cash = _load_yaml(root / "cash.yaml") or {}
    cash_items = raw_cash.get("cash", raw_cash) if isinstance(raw_cash, dict) else raw_cash
    cash = [
        CashBalance(
            account=str(item["account"]),
            name=str(item.get("name") or f"{item['account']} {item['ccy']}"),
            ccy=str(item["ccy"]).upper(),
            balance_local=float(item["balance_local"]),
            as_of=_opt_date(item.get("as_of")),
            accrued_base=float(item.get("accrued_base", 0.0)),
            facility=str(item.get("facility", "current")),
        )
        for item in (cash_items or [])
    ]

    raw_fac = _load_yaml(root / "financing.yaml") or {}
    fac_items = raw_fac.get("credit_facilities", raw_fac) if isinstance(raw_fac, dict) else raw_fac
    facilities = [
        CreditFacility(
            account=str(item["account"]),
            name=str(item.get("name") or f"{item['account']} Credit"),
            ccy=str(item["ccy"]).upper(),
            principal_local=float(item["principal_local"]),
            as_of=_opt_date(item.get("as_of")),
            accrued_base=float(item.get("accrued_base", 0.0)),
            rate=float(item["rate"]) if item.get("rate") is not None else None,
            maturity=_opt_date(item.get("maturity")),
        )
        for item in (fac_items or [])
    ]

    raw_flows = _load_yaml(root / "cash-flows.yaml") or {}
    flow_items = raw_flows.get("flows", raw_flows) if isinstance(raw_flows, dict) else raw_flows
    flows = [
        CashFlow(
            id=str(item["id"]),
            date=date.fromisoformat(str(item["date"])[:10]),
            kind=str(item.get("kind", "external_equity")),
            amount_base=float(item["amount_base"]),
            account=str(item.get("account") or ""),
            note=str(item.get("note") or ""),
        )
        for item in (flow_items or [])
    ]

    raw_inc = _load_yaml(root / "income.yaml") or {}
    inc_items = raw_inc.get("income", raw_inc) if isinstance(raw_inc, dict) else raw_inc
    income = [
        IncomeEvent(
            date=date.fromisoformat(str(item["date"])[:10]),
            account=str(item["account"]),
            isin=str(item.get("isin") or ""),
            amount_base=float(item["amount_base"]),
            kind=str(item.get("kind", "dividend")),
            ccy=str(item.get("ccy") or config.base_currency).upper(),
            status=str(item.get("status", "received")),
        )
        for item in (inc_items or [])
    ]

    raw_bonds = _load_yaml(root / "bonds.yaml") or {}
    bond_items = raw_bonds.get("bonds", raw_bonds) if isinstance(raw_bonds, dict) else raw_bonds
    bond_terms: dict[str, dict[str, Any]] = {}
    if isinstance(bond_items, list):
        for item in bond_items:
            bond_terms[str(item["isin"])] = dict(item)
    elif isinstance(bond_items, dict):
        for k, v in bond_items.items():
            bond_terms[str(k)] = dict(v)

    history: pd.DataFrame | None = None
    hist_path = root / "market-history.csv"
    if hist_path.exists():
        try:
            history = eod_store.read_history_df(hist_path)
        except Exception:
            history = pd.read_csv(hist_path)
        if "Date" in history.columns:
            history["Date"] = pd.to_datetime(history["Date"]).dt.date

    daily_perf: list[dict[str, Any]] = []
    perf_path = root / "daily-performance.json"
    if perf_path.exists():
        daily_perf = json.loads(perf_path.read_text(encoding="utf-8"))

    broker_snapshots: list[dict[str, Any]] = []
    flex_dir = root / "ibkr-flex"
    flex_cfg = raw_cfg.get("ibkr_flex") or {}
    if flex_dir.is_dir():
        account_id = str(flex_cfg.get("account") or "")
        query_name = str(flex_cfg.get("query_name") or "Portfolio Accounting")
        for xml_path in sorted(flex_dir.glob("*.xml")):
            if not account_id:
                raise ValueError("ibkr-flex/*.xml present but portfolio.yaml is missing ibkr_flex.account")
            parsed = ibkr_account.parse(
                xml_path.read_bytes(),
                account=account_id,
                query_name=query_name,
                source=str(xml_path.name),
                base_currency=config.base_currency,
            )
            broker_snapshots.append(parsed)

    return PortfolioBook(
        config=config,
        lots=lots,
        cash=cash,
        credit_facilities=facilities,
        cash_flows=flows,
        income=income,
        bond_terms=bond_terms,
        broker_snapshots=broker_snapshots,
        market_history=history,
        daily_performance=daily_perf,
    )
