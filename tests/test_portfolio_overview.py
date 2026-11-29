"""Synthetic unit and end-to-end CLI/workbook tests for `portfolio-overview`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from portfolio_overview import SCHEMA_VERSION, evaluate, load_book, render_workbook
from portfolio_overview.cli import main

DEMO_DIR = Path(__file__).resolve().parents[1] / "examples" / "demo-portfolio"


def test_demo_portfolio_evaluates_and_reconciles_to_nav():
    book = load_book(DEMO_DIR)
    report = evaluate(book)

    assert report.schema_version == SCHEMA_VERSION
    assert report.base_currency == "USD"
    assert report.valuation_date == "2026-06-05"
    assert len(report.accounts) == 3
    assert len(report.positions) == 3
    assert len(report.credit_facilities) == 1

    # Strict NAV reconciliation across accounts, gross/debt identity, and FX sensitivity.
    acct_sum = sum(a.nav_base for a in report.accounts)
    assert acct_sum == pytest.approx(report.nav, abs=1e-6)
    assert report.gross_assets + report.total_debt == pytest.approx(report.nav, abs=1e-6)
    assert report.currency_sensitivity is not None
    assert abs(report.currency_sensitivity["reconciliation"]) < 0.01

    # Market risk engine runs cleanly without KeyError / market_risk_unavailable finding.
    assert report.market_risk is not None
    assert not any(f.get("code") == "market_risk_unavailable" for f in report.findings)
    # Fresh marks on historical val_date must not emit bogus wall-clock staleness findings.
    assert not any(f.get("code") == "stale_market_price" for f in report.findings)

    # Callable bond analytics populated with percentage-scaled current_yield (~6.53%) and YTC.
    assert report.bond_analytics is not None
    assert len(report.bond_analytics["bonds"]) == 1
    assert report.bond_analytics["bonds"][0]["current_yield"] == pytest.approx(6.5 / 99.5 * 100.0, abs=0.05)
    assert report.bond_analytics["summary"]["clean_mv_current_yield"] == pytest.approx(6.5 / 99.5 * 100.0, abs=0.05)
    assert report.bond_analytics["summary"]["dv01_weighted_ytc"] > 0.0

    # Performance linked TWR populated from daily-performance.json.
    twr = report.performance["period_twr"]["twr"]
    assert twr is not None
    assert twr == pytest.approx((1 + 1200 / 250000) * (1 + 2500 / 251200) - 1, abs=1e-12)


def test_workbook_rendering_and_cli_roundtrip(tmp_path: Path):
    assert main(["validate", str(DEMO_DIR)]) == 0
    assert main(["build", str(DEMO_DIR), "--out", str(tmp_path)]) == 0

    json_path = tmp_path / "portfolio-report.json"
    xlsx_path = tmp_path / "portfolio-overview-2026-06-05.xlsx"
    assert json_path.exists()
    assert xlsx_path.exists()

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["base_currency"] == "USD"
    assert data["nav"] > 0

    wb = load_workbook(xlsx_path, data_only=True)
    assert set(
        ["Summary", "Accounts", "Holdings", "Allocation & FX", "Performance & Risk", "Bonds", "Credit Facilities"]
    ).issubset(set(wb.sheetnames))
    assert wb["Summary"]["B5"].value == pytest.approx(data["nav"], abs=1e-6)


def test_workbook_omits_conditional_tabs_when_empty(tmp_path: Path):
    book = load_book(DEMO_DIR)
    book.credit_facilities = []
    book.bond_terms = {}
    book.lots = [lot for lot in book.lots if not lot.is_bond]
    report = evaluate(book)
    assert report.bond_analytics is None
    assert report.credit_facilities == []

    xlsx = render_workbook(report, tmp_path / "minimal.xlsx")
    wb = load_workbook(xlsx)
    assert "Bonds" not in wb.sheetnames
    assert "Credit Facilities" not in wb.sheetnames
    assert "Summary" in wb.sheetnames


def test_missing_fx_rate_raises_clearly():
    book = load_book(DEMO_DIR)
    book.market_history = book.market_history[book.market_history["ISIN"] != "FX:GBP/USD"].copy()
    with pytest.raises(ValueError, match="Missing FX rate for GBP/USD"):
        evaluate(book)


def test_broker_snapshot_ibkr_parse_shape_and_cash_list():
    book = load_book(DEMO_DIR)
    book.broker_snapshots = [
        {
            "account": "IBKR_SYNTH",
            "end": "2026-06-05",
            "positions": [
                {
                    "isin": "SYNTH_BRK_01",
                    "symbol": "SBRK",
                    "name": "Synthetic Broker Equity",
                    "asset": "STK",
                    "ccy": "USD",
                    "qty": 100.0,
                    "price": 50.0,
                    "value": 5000.0,
                    "fx": 1.0,
                    "accrued": None,
                    "cost": 4500.0,
                }
            ],
            "cash": [{"ccy": "USD", "amount": 2500.0, "fx": 1.0}],
        }
    ]
    report = evaluate(book)
    ibkr_acct = next(a for a in report.accounts if a.account == "IBKR_SYNTH")
    assert ibkr_acct.securities_base == pytest.approx(5000.0)
    assert ibkr_acct.cash_base == pytest.approx(2500.0)
    assert ibkr_acct.nav_base == pytest.approx(7500.0)
    assert report.gross_assets + report.total_debt == pytest.approx(report.nav, abs=1e-6)
    assert report.currency_sensitivity is not None
    assert abs(report.currency_sensitivity["reconciliation"]) < 0.01


def test_optional_bonds_extra_import_error_preserves_nav(monkeypatch):
    import builtins

    book = load_book(DEMO_DIR)
    report_with_bonds = evaluate(book)

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "callable_bond_analytics":
            raise ImportError("simulated missing [bonds] extra")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    report = evaluate(book)
    assert report.bond_analytics is None
    bond_pos = next(p for p in report.positions if p.is_bond)
    assert bond_pos.bond_yield is not None
    assert "portfolio-overview[bonds]" in bond_pos.bond_yield["status"]
    # Pure-Python ACT/ACT ICMA fallback keeps NAV identical even without QuantLib.
    assert report.nav == pytest.approx(report_with_bonds.nav, abs=1e-4)


def test_broker_snapshots_deduplicates_latest_per_account():
    book = load_book(DEMO_DIR)
    book.broker_snapshots = [
        {
            "account": "IBKR_DUP",
            "end": "2026-06-04",
            "positions": [],
            "cash": [{"ccy": "USD", "balance": 1000.0, "fx": 1.0}],
        },
        {
            "account": "IBKR_DUP",
            "end": "2026-06-05",
            "positions": [],
            "cash": [{"ccy": "USD", "balance": 1250.0, "fx": 1.0}],
        },
        {
            "account": "IBKR_DUP",
            "end": "2026-06-06",  # after val_date -> ignored
            "positions": [],
            "cash": [{"ccy": "USD", "balance": 9999.0, "fx": 1.0}],
        },
    ]
    report = evaluate(book)
    acct = next(a for a in report.accounts if a.account == "IBKR_DUP")
    assert acct.nav_base == pytest.approx(1250.0)


def test_dual_listed_isin_disambiguation_and_lot_aggregation():
    from datetime import date

    import pandas as pd

    from portfolio_overview.schema import Lot

    book = load_book(DEMO_DIR)
    # Two lots of the SAME ISIN in different currencies/tickers, plus a second lot of the same (account, isin, ccy).
    book.lots = [
        Lot(
            account="Acct1",
            name="Dual ETF USD",
            isin="SYNTH_DUAL01",
            ticker="DUAL.US",
            ccy="USD",
            asset_class="Equity ETF",
            qty=10,
        ),
        Lot(
            account="Acct1",
            name="Dual ETF USD",
            isin="SYNTH_DUAL01",
            ticker="DUAL.US",
            ccy="USD",
            asset_class="Equity ETF",
            qty=5,
        ),
        Lot(
            account="Acct1",
            name="Dual ETF EUR",
            isin="SYNTH_DUAL01",
            ticker="DUAL.EU",
            ccy="EUR",
            asset_class="Equity ETF",
            qty=20,
        ),
    ]
    book.market_history = pd.DataFrame(
        [
            {
                "Date": date(2026, 6, 5),
                "ISIN": "SYNTH_DUAL01",
                "Ticker": "DUAL.US",
                "Bloomberg": "DUAL US",
                "Currency": "USD",
                "Close local": 100.0,
                "Source": "synthetic",
            },
            {
                "Date": date(2026, 6, 5),
                "ISIN": "SYNTH_DUAL01",
                "Ticker": "DUAL.EU",
                "Bloomberg": "DUAL EU",
                "Currency": "EUR",
                "Close local": 90.0,
                "Source": "synthetic",
            },
            # Native eod-market-data inverse FX ticker USDEUR=X (units of EUR per 1 USD = 0.80 -> 1.25 USD/EUR)
            {
                "Date": date(2026, 6, 5),
                "ISIN": "FX:USDEUR=X",
                "Ticker": "USDEUR=X",
                "Bloomberg": "USDEUR",
                "Currency": "EUR",
                "Close local": 0.80,
                "Source": "synthetic",
            },
            {
                "Date": date(2026, 6, 5),
                "ISIN": "FX:USDGBP=X",
                "Ticker": "USDGBP=X",
                "Bloomberg": "USDGBP",
                "Currency": "GBP",
                "Close local": 0.80,
                "Source": "synthetic",
            },
        ]
    )
    report = evaluate(book)
    # 2 aggregated positions (USD qty=15 @ 100 = 1500 USD; EUR qty=20 @ 90 * 1.25 = 2250 USD)
    assert len(report.positions) == 2
    by_ccy = {p.ccy: p for p in report.positions}
    assert by_ccy["USD"].qty == pytest.approx(15.0)
    assert by_ccy["USD"].mv_base == pytest.approx(1500.0)
    assert by_ccy["EUR"].mv_base == pytest.approx(2250.0)


def test_benchmarks_ytp_from_reset_and_modified_dietz():
    from datetime import date

    from portfolio_overview.schema import CashFlow

    book = load_book(DEMO_DIR)
    base_report = evaluate(book)
    book.config = type(book.config)(
        **{
            **book.config.__dict__,
            "benchmarks": {"Global Tech": "SYNTH_EQ_US01"},
            "reset_swap_rates": {"SYNTH_AT1_01": 0.025},
            "opening_nav": base_report.nav - 5000.0,
            "expected_period_pnl": 4000.0,
        }
    )
    book.cash_flows = [CashFlow(id="cf-1", date=date(2026, 3, 15), kind="external_equity", amount_base=1000.0)]
    report = evaluate(book)
    assert "Global Tech" in (report.performance.get("benchmarks") or {})
    assert report.performance["modified_dietz"]["value"] is not None
    assert report.bond_analytics is not None
    assert "ytw" in report.bond_analytics["bonds"][0]


def test_market_risk_resolves_bloomberg_and_inverse_fx_over_70_sessions():
    from datetime import date, timedelta

    import pandas as pd

    book = load_book(DEMO_DIR)
    # Build 75 weekday sessions of synthetic history for SGT US, SEB GY, SAT1 GY and inverse FX:EUR/USD, FX:GBP/USD.
    days = []
    cur = date(2026, 2, 16)
    while len(days) < 75:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    rows = []
    for i, d in enumerate(days):
        w = 1.0 + 0.005 * ((i % 7) - 3)
        rows.append(
            {
                "Date": d,
                "ISIN": "SYNTH_EQ_US01",
                "Ticker": "SGT.US",
                "Bloomberg": "SGT US",
                "Asset class": "Equity ETF",
                "Currency": "USD",
                "Close local": 200.0 * w,
                "Source": "synthetic",
            }
        )
        rows.append(
            {
                "Date": d,
                "ISIN": "SYNTH_EQ_EU01",
                "Ticker": "SEB.EU",
                "Bloomberg": "SEB GY",
                "Asset class": "Equity",
                "Currency": "EUR",
                "Close local": 25.0 * w,
                "Source": "synthetic",
            }
        )
        rows.append(
            {
                "Date": d,
                "ISIN": "SYNTH_AT1_01",
                "Ticker": "SAT1.EU",
                "Bloomberg": "SAT1 GY",
                "Asset class": "Bond",
                "Currency": "EUR",
                "Close local": 99.0 + 0.1 * ((i % 5) - 2),
                "Source": "synthetic",
            }
        )
        rows.append(
            {
                "Date": d,
                "ISIN": "FX:EUR/USD",
                "Ticker": "EURUSD=X",
                "Bloomberg": "EURUSD",
                "Asset class": "FX",
                "Currency": "USD",
                "Close local": 1.10 + 0.002 * ((i % 5) - 2),
                "Source": "synthetic",
            }
        )
        rows.append(
            {
                "Date": d,
                "ISIN": "FX:GBP/USD",
                "Ticker": "GBPUSD=X",
                "Bloomberg": "GBPUSD",
                "Asset class": "FX",
                "Currency": "USD",
                "Close local": 1.25 + 0.002 * ((i % 5) - 2),
                "Source": "synthetic",
            }
        )
    book.market_history = pd.DataFrame(rows)
    book.config = type(book.config)(
        **{**book.config.__dict__, "valuation_date": days[-1]},
    )
    report = evaluate(book)
    assert report.market_risk is not None
    assert report.market_risk.get("observations", 0) >= 60
    assert report.market_risk.get("securities_coverage", 0.0) > 0.99


def test_broker_snapshot_futures_uses_nav_value_zero():
    book = load_book(DEMO_DIR)
    book.broker_snapshots = [
        {
            "account": "IBKR_FUT",
            "end": "2026-06-05",
            "positions": [
                {
                    "isin": "FUT_SYNTH_01",
                    "symbol": "ESU6",
                    "name": "Synthetic Index Future",
                    "asset": "FUT",
                    "ccy": "USD",
                    "qty": 2.0,
                    "price": 5000.0,
                    "value": 500000.0,
                    "nav_value": "0",
                    "notional_value": "500000.0",
                    "fx": 1.0,
                    "accrued": None,
                }
            ],
            "cash": [{"ccy": "USD", "balance": 10000.0, "fx": 1.0}],
        }
    ]
    report = evaluate(book)
    fut_acct = next(a for a in report.accounts if a.account == "IBKR_FUT")
    assert fut_acct.securities_base == pytest.approx(0.0)
    assert fut_acct.nav_base == pytest.approx(10000.0)


def test_split_and_staleness_findings_and_split_adjusted_benchmarks():
    from datetime import date

    from portfolio_overview.bonds import evaluate_bond
    from portfolio_overview.performance import _extract_benchmark_returns

    book = load_book(DEMO_DIR)
    # Inject an unadjusted split annotation on SYNTH_EQ_US01 and make SYNTH_EQ_EU01 stale (drop 2026-06-05 mark).
    hist = book.market_history.copy()
    mask_split = (hist["ISIN"] == "SYNTH_EQ_US01") & (hist["Date"] == date(2026, 6, 5))
    hist.loc[mask_split, "Source"] = "yahoo; split event 2"
    hist.loc[mask_split, "Close local"] = hist.loc[mask_split, "Close local"] / 2.0
    hist = hist[~((hist["ISIN"] == "SYNTH_EQ_EU01") & (hist["Date"] == date(2026, 6, 5)))].copy()
    book.market_history = hist

    report = evaluate(book)
    codes = {(f["code"], f["isin"]) for f in report.findings}
    assert ("unadjusted_split", "SYNTH_EQ_US01") in codes
    assert ("stale_market_price", "SYNTH_EQ_EU01") in codes

    # Benchmark return extraction adjusts for the 2:1 split instead of reporting a ~-50% crash.
    rets = _extract_benchmark_returns(hist, {"Tech": "SYNTH_EQ_US01"})
    assert abs(rets["Tech"]["2026-06-05"]) < 0.15

    # Malformed bond terms must degrade gracefully instead of raising.
    bad = evaluate_bond({"coupon": 0.05}, 100.0, date(2026, 6, 5))
    assert bad["ytc"] is None
    assert bad["accrued"] == pytest.approx(0.0)
    assert "Unavailable:" in bad["status"]
