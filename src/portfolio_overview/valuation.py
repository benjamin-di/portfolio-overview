"""Valuation, FX conversion, lot aggregation, broker snapshot reconciliation, and market-data hygiene."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

import pandas as pd
from eod_market_data import calendar as market_calendar
from eod_market_data import splits as market_splits
from fhs_market_risk import product_currency

from .bonds import accrued_interest_per_100, evaluate_bond
from .market_data import MarketHistory
from .schema import AccountSummary, Finding, PortfolioBook, PositionValuation, ValuationResult, make_finding

MAX_BALANCE_AGE_DAYS = 31  # monthly statements are normal for cash and credit lines
MAX_BROKER_AGE_DAYS = 7


def _balance_date_finding(account: str, label: str, as_of: date | str, val_date: date, limit: int) -> Finding | None:
    """A balance is used as recorded; say so when its date cannot describe the valuation date."""
    if isinstance(as_of, str):
        try:
            as_of = date.fromisoformat(as_of)
        except ValueError:
            return make_finding(
                "unreadable_balance_date",
                f"{account}: {label} has an unreadable date ({as_of!r}); it is included unchanged",
                account=account,
            )
    age = (val_date - as_of).days
    if age < 0:
        code, text = "balance_after_valuation", f"is dated {as_of}, after the {val_date} valuation"
    elif age > limit:
        code, text = "stale_balance", f"is {age} days old ({as_of}) at the {val_date} valuation"
    else:
        return None
    return make_finding(code, f"{account}: {label} {text}; it is included unchanged", account=account)


def classify_exposure(
    asset_class: str,
    isin: str = "",
    name: str = "",
    sector: str = "",
    overrides: dict[str, str] | None = None,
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


def latest_fx(history: pd.DataFrame | None, ccy: str, base_currency: str, as_of: date) -> tuple[float, str | None]:
    """Return `(base_per_unit, obs_date)` supporting both `FX:CCY/BASE` and `eod-market-data` `BASECCY=X`."""
    return MarketHistory(history, base_currency).latest_fx(ccy, as_of)


def latest_price(
    history: pd.DataFrame | None,
    isin: str,
    ticker: str,
    ccy: str,
    as_of: date,
) -> tuple[float | None, str | None, pd.DataFrame]:
    """Listing-disambiguated price lookup: `(ISIN, Ticker/Bloomberg)` -> `(ISIN, Currency)` -> `ISIN`."""
    return MarketHistory(history, "USD").latest_price(isin, ticker, ccy, as_of)


def deduplicate_broker_snapshots(
    snapshots: list[dict[str, Any]],
    val_date: date,
    findings: list[Finding] | None = None,
) -> list[dict[str, Any]]:
    """Keep the latest valid snapshot `<= val_date` per broker account without dropping unreadable/future accounts."""
    by_acct: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for snap in snapshots:
        acct = str(snap.get("account_name") or snap.get("account") or "Broker")
        by_acct[acct].append(snap)

    selected: list[dict[str, Any]] = []
    for acct, acct_snaps in by_acct.items():
        valid_le: list[tuple[tuple[date, str], dict[str, Any]]] = []
        valid_gt: list[tuple[tuple[date, str], dict[str, Any]]] = []
        unreadable: list[dict[str, Any]] = []
        for snap in acct_snaps:
            raw_d = str(snap.get("end") or snap.get("to_date") or snap.get("accounting_date") or val_date.isoformat())[
                :10
            ]
            gen = str(snap.get("generated_at") or "")
            try:
                parsed = date.fromisoformat(raw_d)
            except ValueError:
                unreadable.append(snap)
                continue
            if parsed <= val_date:
                valid_le.append(((parsed, gen), snap))
            else:
                valid_gt.append(((parsed, gen), snap))

        if valid_le:
            selected.append(max(valid_le, key=lambda item: item[0])[1])
        elif unreadable:
            selected.append(unreadable[-1])
        elif valid_gt and findings is not None:
            earliest_future = min(valid_gt, key=lambda item: item[0])[0][0]
            findings.append(
                make_finding(
                    "broker_snapshot_after_valuation",
                    f"{acct}: only broker snapshots dated after {val_date} (earliest {earliest_future}) exist; "
                    "account excluded from historical valuation",
                    account=acct,
                    source="broker_snapshot",
                )
            )
    return selected


def _bond_summary_row(
    *,
    name: str,
    isin: str,
    ccy: str,
    nominal_local: float,
    nominal_base: float,
    bond_yield: dict[str, Any],
) -> dict[str, Any]:
    return {
        "name": name,
        "isin": isin,
        "ccy": ccy,
        "nominal": nominal_local,
        "nominal_base": nominal_base,
        "clean": float(bond_yield["clean"]),
        "dirty": float(bond_yield["dirty"]),
        "current_yield": float(bond_yield["current_yield"]) * 100.0,
        "ytc": float(bond_yield["ytc"]) * 100.0,
        "yrs_to_call": float(bond_yield["years_to_call"]),
        "modified_duration": float(bond_yield["modified_duration"]),
        **(
            {"ytp": float(bond_yield["ytp"]) * 100.0, "ytw": float(bond_yield["ytw"]) * 100.0}
            if bond_yield.get("ytp") is not None
            else {}
        ),
    }


def _value_manual_lots(
    book: PortfolioBook,
    val_date: date,
    history: MarketHistory,
    accounts_map: dict[str, dict[str, Any]],
    fx_components: list[dict[str, Any]],
    bond_summary_rows: list[dict[str, Any]],
    positions: list[PositionValuation],
    findings: list[Finding],
) -> None:
    cfg = book.config
    base_ccy = cfg.base_currency.upper()

    grouped_lots: dict[tuple[str, str, str, bool], list[Any]] = defaultdict(list)
    for lot in book.lots:
        if lot.sold_date is not None and lot.sold_date <= val_date:
            continue
        if lot.cost_date is not None and lot.cost_date > val_date:
            continue
        if abs(lot.qty) < 1e-12:
            continue
        grouped_lots[(lot.account, lot.isin, lot.ccy.upper(), bool(lot.earmarked))].append(lot)

    for (acct_name, isin, ccy, earmarked), lots in grouped_lots.items():
        first = lots[0]
        total_qty = sum(item.qty for item in lots)
        ticker = next((item.ticker for item in lots if item.ticker), "")
        px, px_date, series_df = history.latest_price(isin, ticker, ccy, val_date)

        # Check eod-market-data split & calendar hygiene on observed series.
        if not series_df.empty and px_date:
            if "Source" in series_df.columns and market_splits.has_unadjusted_split(series_df["Source"]):
                findings.append(
                    make_finding(
                        "unadjusted_split",
                        f"Unadjusted split event detected in price series for {first.name} ({isin})",
                        account=acct_name,
                        isin=isin,
                    )
                )
            if ticker:
                src = str(series_df.iloc[-1]["Source"]) if "Source" in series_df.columns else ""
                try:
                    expected = market_calendar.expected_session_for_listing(
                        src,
                        ticker,
                        val_date + timedelta(days=1),
                    )
                    if expected is not None and date.fromisoformat(px_date) < expected:
                        findings.append(
                            make_finding(
                                "stale_market_price",
                                f"Stale mark for {first.name} ({ticker}): observed {px_date}, expected {expected}",
                                account=acct_name,
                                isin=isin,
                            )
                        )
                except (KeyError, ValueError):
                    expected = None

        if px is None:
            weighted_cost = (
                sum(item.qty * item.avg_cost_local for item in lots if item.avg_cost_local > 0) / total_qty
                if total_qty
                else 0.0
            )
            px = weighted_cost
            findings.append(
                make_finding(
                    "missing_market_price",
                    f"No market price for {first.name} ({isin}) on or before {val_date}; using cost mark",
                    account=acct_name,
                    isin=isin,
                )
            )

        fx_rate, _ = history.latest_fx(ccy, val_date)
        scale = 0.01 if first.is_bond else 1.0
        mv_local = total_qty * px * scale
        mv_base = mv_local * fx_rate

        bond_yield: dict[str, Any] | None = None
        accrued_base = 0.0
        if first.is_bond and isin in book.bond_terms and px > 0:
            terms = book.bond_terms[isin]
            b_date = date.fromisoformat(px_date) if px_date else val_date
            reset_rate = cfg.reset_swap_rates.get(isin)
            bond_yield = evaluate_bond(terms, px, b_date, reset_swap_rate=reset_rate)
            acc_per_100 = (
                float(bond_yield["accrued"])
                if bond_yield.get("accrued") is not None
                else accrued_interest_per_100(terms, b_date)
            )
            accrued_base = total_qty * (acc_per_100 / 100.0) * fx_rate
            if bond_yield.get("ytc") is not None:
                bond_summary_rows.append(
                    _bond_summary_row(
                        name=first.name,
                        isin=isin,
                        ccy=ccy,
                        nominal_local=total_qty,
                        nominal_base=total_qty * fx_rate,
                        bond_yield=bond_yield,
                    )
                )

        cost_parts = [
            item.cost_basis_base
            if item.cost_basis_base is not None
            else (item.qty * item.avg_cost_local * scale * fx_rate if item.avg_cost_local > 0 else None)
            for item in lots
        ]
        if ccy != base_ccy and any(item.cost_basis_base is None and item.avg_cost_local > 0 for item in lots):
            findings.append(
                make_finding(
                    "cost_basis_fx_approximated",
                    f"Cost basis for {first.name} ({isin}) translated from {ccy} at valuation-date FX; "
                    "historical FX gain/loss is not separated",
                    severity="info",
                    account=acct_name,
                    isin=isin,
                )
            )
        cost_base = sum(c for c in cost_parts if c is not None) if all(c is not None for c in cost_parts) else None
        unrealized = (mv_base - cost_base) if cost_base is not None else None
        theme = first.theme or cfg.themes.get(isin, "Unclassified")
        exp_cls = classify_exposure(first.asset_class, isin, first.name, first.sector, cfg.exposure_overrides)
        econ_ccy = product_currency(
            isin,
            ccy,
            metadata={"economic_ccy": first.economic_ccy} if first.economic_ccy else None,
            overrides=cfg.product_currency_overrides,
        )

        positions.append(
            PositionValuation(
                account=acct_name,
                name=first.name,
                isin=isin,
                ccy=ccy,
                economic_ccy=econ_ccy,
                asset_class=first.asset_class,
                exposure_class=exp_cls,
                qty=total_qty,
                price_local=px,
                price_date=px_date,
                fx_base_per_unit=fx_rate,
                mv_local=mv_local,
                mv_base=mv_base,
                accrued_base=accrued_base,
                cost_basis_base=cost_base,
                unrealized_base=unrealized,
                is_bond=first.is_bond,
                earmarked=earmarked,
                country=first.country,
                sector=first.sector,
                issuer=first.issuer,
                theme=theme,
                source="manual",
                bond_yield=bond_yield,
                ticker=ticker,
            )
        )
        acct = accounts_map[acct_name]
        acct["securities"] += mv_base
        acct["accruals"] += accrued_base
        if px_date:
            acct["dates"].add(px_date)
        fx_components.append({"ccy": econ_ccy, "value": mv_base})
        if abs(accrued_base) > 1e-9:
            fx_components.append({"ccy": ccy, "value": accrued_base})


def _value_broker_snapshots(
    book: PortfolioBook,
    val_date: date,
    history: MarketHistory,
    deduped_snapshots: list[dict[str, Any]],
    accounts_map: dict[str, dict[str, Any]],
    fx_components: list[dict[str, Any]],
    bond_summary_rows: list[dict[str, Any]],
    positions: list[PositionValuation],
    findings: list[Finding],
) -> list[dict[str, Any]]:
    cfg = book.config
    base_ccy = cfg.base_currency.upper()
    broker_cash_for_risk: list[dict[str, Any]] = []

    for snap in deduped_snapshots:
        acct_name = str(snap.get("account_name") or snap.get("account") or "Broker")
        acct = accounts_map[acct_name]
        snap_date = str(snap.get("end") or snap.get("to_date") or snap.get("accounting_date") or val_date.isoformat())[
            :10
        ]
        acct["dates"].add(snap_date)
        aged = _balance_date_finding(acct_name, "broker snapshot", snap_date, val_date, MAX_BROKER_AGE_DAYS)
        if aged:
            findings.append(aged)
        snap_fx_map = {str(k).upper(): float(v) for k, v in (snap.get("fx") or {}).items()}
        snap_sec_total = 0.0
        snap_cash_total = 0.0
        snap_accruals_total = 0.0

        def _snap_fx(c: str, _fx_map: dict[str, float] = snap_fx_map) -> float:
            if c == base_ccy:
                return 1.0
            if c in _fx_map:
                return _fx_map[c]
            return history.latest_fx(c, val_date)[0]

        for bp in snap.get("positions") or []:
            qty = float(bp.get("qty", 0.0))
            if abs(qty) < 1e-12:
                continue
            ccy = str(bp.get("ccy", base_ccy)).upper()
            raw_fx = bp.get("market_fx") if bp.get("market_fx") is not None else bp.get("fx")
            fx_rate = float(raw_fx) if raw_fx is not None else _snap_fx(ccy)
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
                mv_local = mv_base = 0.0
            notional_base = float(bp["notional_value"]) * fx_rate if bp.get("notional_value") is not None else None
            raw_accrued = bp.get("accrued")
            accrued_base = float(raw_accrued) * fx_rate if raw_accrued is not None else 0.0
            isin = str(bp.get("isin") or bp.get("symbol") or "")
            name = str(bp.get("name") or bp.get("symbol") or isin)
            asset_cls = "Bond" if bp.get("asset") == "BOND" else ("Future" if bp.get("asset") == "FUT" else "Equity")
            econ_ccy = product_currency(isin, ccy, overrides=cfg.product_currency_overrides)
            exp_cls = classify_exposure(asset_cls, isin, name, "", cfg.exposure_overrides)
            cost_base = float(bp["cost"]) * fx_rate if bp.get("cost") is not None else None
            unrealized = (mv_base - cost_base) if (cost_base is not None and asset_cls != "Future") else None
            price_local = float(bp["price"]) if bp.get("price") is not None else None

            bond_yield: dict[str, Any] | None = None
            if asset_cls == "Bond" and isin in book.bond_terms and price_local is not None and price_local > 0:
                try:
                    b_date = date.fromisoformat(snap_date)
                except ValueError:
                    b_date = val_date
                bond_yield = evaluate_bond(
                    book.bond_terms[isin],
                    price_local,
                    b_date,
                    reset_swap_rate=cfg.reset_swap_rates.get(isin),
                )
                if bond_yield.get("ytc") is not None:
                    bond_summary_rows.append(
                        _bond_summary_row(
                            name=name,
                            isin=isin,
                            ccy=ccy,
                            nominal_local=qty,
                            nominal_base=qty * fx_rate,
                            bond_yield=bond_yield,
                        )
                    )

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
                    price_local=price_local,
                    price_date=snap_date,
                    fx_base_per_unit=fx_rate,
                    mv_local=mv_local,
                    mv_base=mv_base,
                    accrued_base=accrued_base,
                    cost_basis_base=cost_base,
                    unrealized_base=unrealized,
                    is_bond=asset_cls == "Bond",
                    theme=cfg.themes.get(isin, "Unclassified"),
                    source="broker_snapshot",
                    bond_yield=bond_yield,
                    notional_base=notional_base,
                    ticker=str(bp.get("symbol") or ""),
                )
            )
            acct["securities"] += mv_base
            acct["accruals"] += accrued_base
            snap_sec_total += mv_base
            snap_accruals_total += accrued_base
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
            fx_rate = snap_fx if snap_fx is not None else _snap_fx(c_ccy)
            amt_base = amount_local * fx_rate
            acct["cash"] += amt_base
            snap_cash_total += amt_base
            fx_components.append({"ccy": c_ccy, "value": amt_base})
            broker_cash_for_risk.append({"account": acct_name, "ccy": c_ccy, "mv": amt_base})

        # Account-level broker accruals (dividend receivables + cash/margin interest accruals).
        raw_accruals = snap.get("accruals") or {}
        div_accruals = raw_accruals.get("dividendAccruals") if isinstance(raw_accruals, dict) else None
        if isinstance(div_accruals, dict):
            for c_ccy, amt_local in div_accruals.items():
                ccy_u = str(c_ccy).upper()
                amt_base = float(amt_local) * _snap_fx(ccy_u)
                if abs(amt_base) > 1e-9:
                    acct["accruals"] += amt_base
                    snap_accruals_total += amt_base
                    fx_components.append({"ccy": ccy_u, "value": amt_base})
        broker_accruals = snap.get("broker_accruals")
        if isinstance(broker_accruals, dict):
            for c_ccy, amt_local in broker_accruals.items():
                ccy_u = str(c_ccy).upper()
                amt_base = float(amt_local) * _snap_fx(ccy_u)
                if abs(amt_base) > 1e-9:
                    acct["accruals"] += amt_base
                    snap_accruals_total += amt_base
                    fx_components.append({"ccy": ccy_u, "value": amt_base})

        for issue in snap.get("issues") or []:
            if isinstance(issue, dict):
                findings.append(
                    make_finding(
                        str(issue.get("code") or "broker_issue"),
                        str(issue.get("message") or issue),
                        account=acct_name,
                        source="broker_snapshot",
                    )
                )

        snap_nav = snap.get("nav")
        if isinstance(snap_nav, dict) and snap_nav.get("total") is not None:
            reported_total = float(snap_nav["total"])
            computed_total = snap_sec_total + snap_cash_total + snap_accruals_total
            diff = computed_total - reported_total
            if abs(diff) > 1.0:
                findings.append(
                    make_finding(
                        "broker_nav_mismatch",
                        f"Computed {acct_name} NAV ({computed_total:,.2f} {base_ccy}) differs from "
                        f"broker reported total ({reported_total:,.2f} {base_ccy}) by {diff:+,.2f}",
                        severity="error",
                        account=acct_name,
                        source="broker_snapshot",
                    )
                )

    return broker_cash_for_risk


def _value_cash_facilities_and_income(
    book: PortfolioBook,
    val_date: date,
    history: MarketHistory,
    accounts_map: dict[str, dict[str, Any]],
    fx_components: list[dict[str, Any]],
    findings: list[Finding],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    base_ccy = book.config.base_currency.upper()
    manual_cash_for_risk: list[dict[str, Any]] = []
    for cash_row in book.cash:
        fx_rate, _ = history.latest_fx(cash_row.ccy, val_date)
        mv_base = cash_row.balance_local * fx_rate
        acct = accounts_map[cash_row.account]
        acct["cash"] += mv_base
        acct["accruals"] += cash_row.accrued_base
        if cash_row.as_of:
            acct["dates"].add(cash_row.as_of.isoformat())
            aged = _balance_date_finding(
                cash_row.account, f"{cash_row.ccy} cash", cash_row.as_of, val_date, MAX_BALANCE_AGE_DAYS
            )
            if aged and abs(mv_base) > 1.0:
                findings.append(aged)
        fx_components.append({"ccy": cash_row.ccy, "value": mv_base + cash_row.accrued_base})
        manual_cash_for_risk.append({"account": cash_row.account, "ccy": cash_row.ccy, "mv": mv_base})

    facilities_out: list[dict[str, Any]] = []
    for fac in book.credit_facilities:
        fx_rate, _ = history.latest_fx(fac.ccy, val_date)
        signed_local = -abs(fac.principal_local)
        debt_base = signed_local * fx_rate
        acct = accounts_map[fac.account]
        acct["debt"] += debt_base
        acct["accruals"] += fac.accrued_base
        if fac.as_of:
            acct["dates"].add(fac.as_of.isoformat())
            aged = _balance_date_finding(
                fac.account, f"{fac.ccy} credit balance", fac.as_of, val_date, MAX_BALANCE_AGE_DAYS
            )
            if aged and abs(debt_base) > 1.0:
                findings.append(aged)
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

    for inc in book.income:
        if inc.date <= val_date and inc.status.lower() in ("accrued", "receivable"):
            acct = accounts_map[inc.account]
            acct["accruals"] += inc.amount_base
            fx_components.append({"ccy": (inc.ccy or base_ccy).upper(), "value": inc.amount_base})

    return manual_cash_for_risk, facilities_out


def _rollup_accounts(
    accounts_map: dict[str, dict[str, Any]],
    positions: list[PositionValuation],
) -> tuple[float, float, float, list[AccountSummary], dict[str, float], dict[str, float], dict[str, float]]:
    nav = 0.0
    gross_assets = 0.0
    total_debt = 0.0
    raw_accts: list[AccountSummary] = []
    for name, a in sorted(accounts_map.items()):
        acct_nav = a["securities"] + a["cash"] + a["accruals"] + a["debt"]
        nav += acct_nav
        gross_assets += a["securities"] + max(a["cash"], 0.0) + max(a["accruals"], 0.0)
        total_debt += a["debt"] + min(a["cash"], 0.0) + min(a["accruals"], 0.0)
        raw_accts.append(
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
    accounts = [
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
        for a in sorted(raw_accts, key=lambda r: (-r.nav_base, r.account))
    ]

    alloc_exposure: dict[str, float] = defaultdict(float)
    alloc_theme: dict[str, float] = defaultdict(float)
    for p in positions:
        alloc_exposure[p.exposure_class] += p.mv_base
        alloc_theme[p.theme] += p.mv_base

    alloc_nav: dict[str, float] = dict(sorted(alloc_exposure.items(), key=lambda kv: -kv[1]))
    total_cash = sum(a.cash_base for a in accounts)
    total_accruals = sum(a.accruals_base for a in accounts)
    total_debt_fac = sum(a.debt_base for a in accounts)
    if abs(total_cash) > 1e-6:
        alloc_nav["Net cash"] = total_cash
    if abs(total_accruals) > 1e-6:
        alloc_nav["Accruals"] = total_accruals
    if abs(total_debt_fac) > 1e-6:
        alloc_nav["Debt"] = total_debt_fac

    return (
        nav,
        gross_assets,
        total_debt,
        accounts,
        dict(sorted(alloc_exposure.items(), key=lambda kv: -kv[1])),
        dict(sorted(alloc_theme.items(), key=lambda kv: -kv[1])),
        alloc_nav,
    )


def evaluate_balances(
    book: PortfolioBook,
    val_date: date,
    history: MarketHistory | None = None,
) -> ValuationResult:
    """Value aggregated manual lots, deduplicated broker snapshots, cash, facilities, and income."""
    hist = history if history is not None else MarketHistory(book.market_history, book.config.base_currency)
    findings: list[Finding] = []
    accounts_map: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"securities": 0.0, "cash": 0.0, "accruals": 0.0, "debt": 0.0, "dates": set()}
    )
    fx_components: list[dict[str, Any]] = []
    bond_summary_rows: list[dict[str, Any]] = []
    positions: list[PositionValuation] = []

    _value_manual_lots(book, val_date, hist, accounts_map, fx_components, bond_summary_rows, positions, findings)
    deduped_snapshots = deduplicate_broker_snapshots(book.broker_snapshots, val_date, findings=findings)
    broker_cash_for_risk = _value_broker_snapshots(
        book, val_date, hist, deduped_snapshots, accounts_map, fx_components, bond_summary_rows, positions, findings
    )
    manual_cash_for_risk, facilities_out = _value_cash_facilities_and_income(
        book, val_date, hist, accounts_map, fx_components, findings
    )
    nav, gross_assets, total_debt, accounts, alloc_exposure, alloc_theme, alloc_nav = _rollup_accounts(
        accounts_map, positions
    )

    return ValuationResult(
        nav=nav,
        gross_assets=gross_assets,
        total_debt=total_debt,
        accounts=accounts,
        positions=positions,
        allocation_by_exposure=alloc_exposure,
        allocation_by_theme=alloc_theme,
        allocation_by_nav=alloc_nav,
        fx_components=fx_components,
        bond_summary_rows=bond_summary_rows,
        facilities=facilities_out,
        cash_for_risk=manual_cash_for_risk + broker_cash_for_risk,
        deduplicated_snapshots=deduped_snapshots,
        findings=findings,
    )
