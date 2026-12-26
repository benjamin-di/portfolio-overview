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

    # Explicit returns still take precedence when supplied by a caller.
    book.daily_performance = load_book(Path(__file__).parent / "fixtures").daily_performance
    twr = evaluate(book).performance["period_twr"]["twr"]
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


def test_ibkr_accruals_issues_nav_check_unrealized_and_futures_risk_notional():
    from datetime import date, timedelta
    from decimal import Decimal

    import pandas as pd

    book = load_book(DEMO_DIR)
    days = []
    cur = date(2026, 2, 16)
    while len(days) < 75:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    rows = [
        {
            "Date": d,
            "ISIN": "FUT_SYNTH_01",
            "Ticker": "ESU6",
            "Bloomberg": "ESU6",
            "Asset class": "Future",
            "Currency": "USD",
            "Close local": 5000.0 * (1.0 + 0.008 * ((i % 7) - 3)),
            "Source": "synthetic",
        }
        for i, d in enumerate(days)
    ]
    book.lots, book.cash, book.credit_facilities = [], [], []
    book.market_history = pd.DataFrame(rows)
    book.config = type(book.config)(**{**book.config.__dict__, "valuation_date": days[-1]})
    book.broker_snapshots = [
        {
            "account": "IBKR_FULL",
            "end": days[-1].isoformat(),
            "base_currency": "USD",
            "nav": {
                "total": Decimal("16250.00"),
                "cash": Decimal("10000.00"),
                "stock": Decimal("5000.00"),
                "bonds": Decimal("0"),
                "interestAccruals": Decimal("500.00"),
                "dividendAccruals": Decimal("750.00"),
            },
            "accruals": {
                "dividendAccruals": {"USD": Decimal("750.00")},
                "interestAccruals": {"USD": Decimal("500.00")},
            },
            "broker_accruals": {"USD": Decimal("500.00")},
            "issues": [{"code": "fx_rates_derived", "message": "IBKR closing FX table was blank"}],
            "positions": [
                {
                    "isin": "SYNTH_BRK_EQ",
                    "symbol": "SBEQ",
                    "name": "Synthetic Broker Equity",
                    "asset": "STK",
                    "ccy": "USD",
                    "qty": Decimal("100"),
                    "price": Decimal("50"),
                    "value": Decimal("5000"),
                    "fx": Decimal("1"),
                    "accrued": None,
                    "cost": Decimal("4200"),
                },
                {
                    "isin": "FUT_SYNTH_01",
                    "symbol": "ESU6",
                    "name": "Synthetic Index Future",
                    "asset": "FUT",
                    "ccy": "USD",
                    "qty": Decimal("2"),
                    "price": Decimal("5000"),
                    "value": Decimal("500000"),
                    "nav_value": Decimal("0"),
                    "notional_value": Decimal("500000"),
                    "fx": Decimal("1"),
                    "accrued": None,
                    "cost": None,
                },
            ],
            "cash": [{"ccy": "USD", "balance": Decimal("10000"), "fx": Decimal("1")}],
        }
    ]
    report = evaluate(book)
    # 1. IBKR dividendAccruals (750) + broker_accruals (500) reconcile exactly to nav.total (16,250).
    assert report.nav == pytest.approx(16250.0, abs=1e-6)
    assert sum(report.allocation_by_nav.values()) == pytest.approx(report.nav, abs=1e-6)
    # 2. Broker issues forwarded; no nav mismatch finding.
    codes = {f["code"] for f in report.findings}
    assert "fx_rates_derived" in codes
    assert "broker_nav_mismatch" not in codes
    # 3. Broker equity unrealized_base populated; futures notional_base preserved & enters FHS market risk.
    eq = next(p for p in report.positions if p.isin == "SYNTH_BRK_EQ")
    assert eq.unrealized_base == pytest.approx(800.0, abs=1e-6)
    fut = next(p for p in report.positions if p.isin == "FUT_SYNTH_01")
    assert fut.mv_base == pytest.approx(0.0)
    assert fut.notional_base == pytest.approx(500000.0)
    assert report.market_risk is not None
    assert report.market_risk.get("covered_securities", 0.0) >= 500000.0 - 1.0

    # 4. If nav.total diverges, broker_nav_mismatch finding is emitted.
    book.broker_snapshots[0]["nav"]["total"] = Decimal("99999.00")
    report_bad = evaluate(book)
    assert any(f["code"] == "broker_nav_mismatch" for f in report_bad.findings)


def test_mwr_works_with_opening_nav_only_and_allocation_by_nav_reconciles():
    from dataclasses import replace
    from datetime import date

    from portfolio_overview.schema import CashFlow

    book = load_book(DEMO_DIR)
    book.lots[1] = replace(book.lots[1], cost_basis_base=None)
    base_report = evaluate(book)
    assert sum(base_report.allocation_by_nav.values()) == pytest.approx(base_report.nav, abs=1e-6)
    assert any(f["code"] == "cost_basis_fx_approximated" for f in base_report.findings)

    # Supply opening_nav without expected_period_pnl -> MWR still computes cleanly.
    book.config = type(book.config)(
        **{**book.config.__dict__, "opening_nav": base_report.nav - 5000.0, "expected_period_pnl": None}
    )
    book.cash_flows = [CashFlow(id="cf-1", date=date(2026, 3, 15), kind="external_equity", amount_base=1000.0)]
    report = evaluate(book)
    assert report.performance["mwr"]["period"] is not None
    assert report.performance["mwr"]["annual_xirr"] is not None
    assert "modified_dietz" not in report.performance


def test_init_and_fetch_handles_gbp_pence_weekends_fx_and_bloomberg_preservation(tmp_path: Path, monkeypatch):
    from datetime import date

    import pandas as pd
    from eod_market_data import store as eod_store
    from eod_market_data.providers import yfinance as eod_yf

    from portfolio_overview import fetch as fetch_mod

    # 1. init_portfolio creates a valid starter directory and refuses overwrite without --force.
    root = tmp_path / "starter"
    assert main(["init", str(root)]) == 0
    assert (root / "portfolio.yaml").exists()
    with pytest.raises(FileExistsError):
        fetch_mod.init_portfolio(root, force=False)

    # 2. Configure a GBp-quoted UK equity (ccy=GBP) + existing Bloomberg code in market-history.csv.
    (root / "portfolio.yaml").write_text(
        'base_currency: USD\nvaluation_date: "2026-06-05"\nanchor_date: "2026-05-01"\n',
        encoding="utf-8",
    )
    (root / "lots.yaml").write_text(
        "lots:\n"
        "  - account: Acct1\n"
        "    name: UK Pharma\n"
        "    isin: SYNTH_UK01\n"
        "    ticker: UKP.L\n"
        "    ccy: GBP\n"
        "    asset_class: Equity\n"
        "    qty: 100\n"
        "    avg_cost_local: 12.0\n",
        encoding="utf-8",
    )
    (root / "cash.yaml").write_text("cash: []\n", encoding="utf-8")
    # Seed an existing row with Bloomberg="UKP LN" to prove fetch preserves it without duplicating.
    eod_store.write_history_df(
        pd.DataFrame(
            [
                {
                    "Date": date(2026, 6, 4),
                    "ISIN": "SYNTH_UK01",
                    "Ticker": "UKP.L",
                    "Bloomberg": "UKP LN",
                    "Name": "UK Pharma",
                    "Asset class": "Equity",
                    "Currency": "GBP",
                    "Close local": 12.5,
                    "Source": "manual",
                }
            ]
        ),
        root / "market-history.csv",
    )

    monkeypatch.setattr(fetch_mod, "_yf_quote_currency", lambda t: "GBp" if t == "UKP.L" else "USD")

    def fake_fetch_prices(tkr, start, end):
        # Include a Sunday bar (2026-05-31) that MUST be stripped, plus GBp pence prices (1300 GBp -> 13.0 GBP).
        return pd.DataFrame(
            {"Close": [1250.0, 1280.0, 1300.0], "Volume": [100.0, 200.0, 300.0]},
            index=[date(2026, 5, 31), date(2026, 6, 4), date(2026, 6, 5)],
        )

    def fake_fetch_fx(pair, start, end):
        return pd.Series(
            [0.80, 0.80, 0.80],
            index=[date(2026, 5, 31), date(2026, 6, 4), date(2026, 6, 5)],
        )

    monkeypatch.setattr(eod_yf, "fetch_prices", fake_fetch_prices)
    monkeypatch.setattr(eod_yf, "fetch_fx", fake_fetch_fx)

    res = fetch_mod.fetch_market_data(root, start=date(2026, 5, 1), end=date(2026, 6, 5))
    assert res["fetched_securities"] == 1
    assert res["fetched_fx"] == 1
    assert any("Auto-scaled UKP.L" in w for w in res["warnings"])

    df = eod_store.read_history_df(root / "market-history.csv")
    # Weekend bar stripped; no duplicate (Date, ISIN) rows; Bloomberg preserved; FX Asset class == "FX".
    assert all(d.weekday() < 5 for d in df["Date"])
    uk_rows = df[df["ISIN"] == "SYNTH_UK01"]
    assert set(uk_rows["Bloomberg"]) == {"UKP LN"}
    assert len(uk_rows[uk_rows["Date"] == date(2026, 6, 5)]) == 1
    assert float(uk_rows[uk_rows["Date"] == date(2026, 6, 5)].iloc[0]["Close local"]) == pytest.approx(13.0)
    fx_rows = df[df["Asset class"] == "FX"]
    assert set(fx_rows["Ticker"]) == {"USDGBP=X"}

    # Evaluate the fetched directory end-to-end: 100 shares * £13.0 * (1/0.80 USD/GBP) = $1,625.00
    report = evaluate(load_book(root))
    assert report.nav == pytest.approx(1625.0, abs=1e-6)


def test_derived_daily_twr_benchmark_fx_and_analytics_without_daily_perf_json(tmp_path: Path):
    from datetime import date, timedelta

    import pandas as pd

    from portfolio_overview.schema import IncomeEvent, Lot

    book = load_book(DEMO_DIR)
    book.daily_performance = []  # Force built-in derivation!

    # Build 65 weekday sessions with a carried USD lot, a mid-period EUR buy, a mid-period sold lot, and a dividend.
    days = []
    cur = date(2025, 12, 31)
    while len(days) < 66:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)

    rows = []
    for i, d in enumerate(days):
        rows.append(
            {
                "Date": d,
                "ISIN": "SYNTH_EQ_US01",
                "Ticker": "SGT.US",
                "Bloomberg": "SGT US",
                "Asset class": "Equity ETF",
                "Currency": "USD",
                "Close local": 100.0 * (1.0 + 0.001 * i),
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
                "Close local": 50.0 * (1.0 + 0.0005 * i),
                "Source": "synthetic",
            }
        )
        rows.append(
            {
                "Date": d,
                "ISIN": "SYNTH_SOLD",
                "Ticker": "SLD.US",
                "Bloomberg": "SLD US",
                "Asset class": "Equity",
                "Currency": "USD",
                "Close local": 200.0 * (1.0 + 0.002 * i),
                "Source": "synthetic",
            }
        )
        rows.append(
            {
                "Date": d,
                "ISIN": "FX:USDEUR=X",
                "Ticker": "USDEUR=X",
                "Bloomberg": "USDEUR",
                "Asset class": "FX",
                "Currency": "EUR",
                "Close local": 0.90 - 0.0005 * i,  # EUR appreciates vs USD
                "Source": "synthetic",
            }
        )
    book.lots = [
        Lot(
            account="Acct1",
            name="Tech ETF",
            isin="SYNTH_EQ_US01",
            ticker="SGT.US",
            ccy="USD",
            asset_class="Equity ETF",
            qty=100.0,
            avg_cost_local=95.0,
            issuer="ETF Sponsor",
        ),
        Lot(
            account="Acct1",
            name="Euro Bank",
            isin="SYNTH_EQ_EU01",
            ticker="SEB.EU",
            ccy="EUR",
            asset_class="Equity",
            qty=200.0,
            cost_date=days[20],
            avg_cost_local=50.5,
            issuer="Euro Bank AG",
        ),
        Lot(
            account="Acct1",
            name="Sold Equity",
            isin="SYNTH_SOLD",
            ticker="SLD.US",
            ccy="USD",
            asset_class="Equity",
            qty=50.0,
            sold_date=days[35],
            avg_cost_local=190.0,
            sell_price_local=215.0,
            issuer="Sold Corp",
        ),
    ]
    book.cash = []
    book.credit_facilities = []
    book.income = [
        IncomeEvent(
            date=days[40], account="Acct1", isin="SYNTH_EQ_US01", amount_base=250.0, kind="dividend", ccy="USD"
        ),
        IncomeEvent(date=days[41], account="Acct1", isin="", amount_base=50.0, kind="interest", ccy="USD"),
    ]
    book.market_history = pd.DataFrame(rows)
    book.config = type(book.config)(
        **{
            **book.config.__dict__,
            "valuation_date": days[-1],
            "anchor_date": days[0],
            "benchmarks": {"Euro Bank Bench": "SYNTH_EQ_EU01"},
        }
    )

    report = evaluate(book)
    assert report.performance["series_source"] == "derived_manual_securities_sleeve"
    assert report.performance["daily_sessions"] == 65
    ptwr = report.performance["period_twr"]
    assert ptwr["twr"] is not None and ptwr["twr"] > 0
    contrib_sum = sum(ptwr["isin_contribution_pp"].values())
    assert contrib_sum == pytest.approx(100.0 * ptwr["twr"], abs=1e-9)
    # Benchmark returns include EUR->USD FX appreciation (so benchmark return > local return).
    assert "Euro Bank Bench" in (report.performance.get("benchmarks") or {})

    # Concentration: normalized over securities (sum(w)==1), ETF excluded from issuer HHI, issuer HHI=1.0 for 1 non-ETF.
    assert report.concentration is not None
    assert report.concentration["securities_count"] == 2
    assert 0.5 <= report.concentration["security_hhi"] <= 1.0
    assert report.concentration["issuer_hhi"] == pytest.approx(1.0)
    assert report.concentration["classified_issuer_coverage"] == pytest.approx(1.0)

    # Income summary captures both received events.
    assert report.income_summary is not None
    assert report.income_summary["total_base"] == pytest.approx(300.0)

    # Workbook renders all new tabs cleanly and preserves Summary!B5 == nav.
    xlsx = render_workbook(report, tmp_path / "full.xlsx")
    wb = load_workbook(xlsx, data_only=True)
    assert wb["Summary"]["B5"].value == pytest.approx(report.nav, abs=1e-6)
    assert "Concentration & Income" in wb.sheetnames
    assert "Findings" in wb.sheetnames
    pr_text = "\n".join(str(c.value or "") for row in wb["Performance & Risk"].iter_rows() for c in row)
    assert "Monthly Returns" in pr_text
    assert "Benchmark Comparison" in pr_text
    assert "Market Risk (EWMA Filtered Historical Simulation)" in pr_text


def test_balances_that_cannot_describe_the_valuation_date_are_reported():
    from dataclasses import replace
    from datetime import timedelta

    book = load_book(DEMO_DIR)
    val_date = book.config.valuation_date

    def codes(cash_age, snapshot_age):
        book.cash = [replace(book.cash[0], balance_local=100.0, as_of=val_date - timedelta(days=cash_age))]
        book.broker_snapshots = [
            {
                "account": "SYNTH_BROKER",
                "end": (val_date - timedelta(days=snapshot_age)).isoformat(),
                "cash": [{"ccy": book.config.base_currency, "balance": 50.0}],
            }
        ]
        report = evaluate(book)
        return report.nav, [
            f["code"] for f in report.findings if f["code"] in ("stale_balance", "balance_after_valuation")
        ]

    fresh_nav, fresh = codes(31, 7)
    assert fresh == []
    old_nav, old = codes(32, 8)
    assert old == ["stale_balance", "stale_balance"]
    assert old_nav == pytest.approx(fresh_nav)  # reported, never silently dropped or changed
    assert codes(-1, 0)[1] == ["balance_after_valuation"]

    # A date in another format is a finding too; the balance still counts, as it always did.
    book.broker_snapshots[0]["end"] = val_date.strftime("%d/%m/%Y")
    book.cash[0] = replace(book.cash[0], as_of=val_date)
    report = evaluate(book)
    assert [f["code"] for f in report.findings if "balance" in f["code"]] == ["unreadable_balance_date"]
    assert report.nav == pytest.approx(fresh_nav)


def test_multicurrency_bond_summary_weights_in_base_currency_and_renders_duration(tmp_path: Path):
    from datetime import date

    import pandas as pd

    from portfolio_overview.schema import Lot

    book = load_book(DEMO_DIR)
    # Add a 10M JPY (~$66.7k) 1.0% bond alongside the existing 100k EUR (~$109.5k) 6.5% AT1.
    book.lots.append(
        Lot(
            account="CustodianBeta",
            name="Synthetic JPY Bond",
            isin="SYNTH_JPY_BOND",
            ticker="SJPY.JP",
            ccy="JPY",
            asset_class="Bond",
            is_bond=True,
            qty=10_000_000.0,
            avg_cost_local=100.0,
        )
    )
    book.bond_terms["SYNTH_JPY_BOND"] = {
        "isin": "SYNTH_JPY_BOND",
        "name": "Synthetic JPY Bond",
        "coupon": 0.01,
        "frequency": 2,
        "pay_anchors": [[5, 15], [11, 15]],
        "day_count": "ACT/ACT",
        "payment_convention": "Following",
        "payment_calendar": "TARGET",
        "settlement_days": 2,
        "first_call": "2030-05-15",
        "call_price": 100.0,
    }
    extra = pd.DataFrame(
        [
            {
                "Date": date(2026, 6, 5),
                "ISIN": "SYNTH_JPY_BOND",
                "Ticker": "SJPY.JP",
                "Bloomberg": "SJPY JP",
                "Asset class": "Bond",
                "Currency": "JPY",
                "Close local": 100.0,
                "Source": "synthetic",
            },
            {
                "Date": date(2026, 6, 5),
                "ISIN": "FX:USDJPY=X",
                "Ticker": "USDJPY=X",
                "Bloomberg": "USDJPY",
                "Asset class": "FX",
                "Currency": "JPY",
                "Close local": 150.0,
                "Source": "synthetic",
            },
        ]
    )
    book.market_history = pd.concat([book.market_history, extra], ignore_index=True)

    report = evaluate(book)
    assert report.bond_analytics is not None
    summary = report.bond_analytics["summary"]
    # Base-weighted current yield is ~4.44% (not ~1.05% from raw JPY nominal dominance).
    assert 4.0 < summary["clean_mv_current_yield"] < 5.0
    assert 4.0 < summary["dv01_weighted_ytc"] < 5.0
    assert summary["weighted_modified_duration"] is not None
    assert summary["weighted_modified_duration"] > 2.0

    # Workbook Bonds summary row populates Mod Dur and base nominal cleanly.
    xlsx = render_workbook(report, tmp_path / "bonds.xlsx")
    wb = load_workbook(xlsx, data_only=True)
    ws_b = wb["Bonds"]
    summary_row = next(r for r in ws_b.iter_rows(values_only=True) if r and r[0] == "Portfolio Bond Summary")
    assert summary_row[4] == pytest.approx(summary["total_nominal_base"], abs=1e-4)
    assert summary_row[10] == pytest.approx(summary["weighted_modified_duration"], abs=1e-4)


def test_broker_snapshot_bond_analytics_and_unreadable_or_future_dates():
    book = load_book(DEMO_DIR)
    base_nav = evaluate(book).nav

    # 1. "31/05/2026" is lexicographically > "2026-06-05" but must NOT be silently dropped.
    book.broker_snapshots = [
        {
            "account": "IBKR_DDMMYYYY",
            "end": "31/05/2026",
            "positions": [],
            "cash": [{"ccy": "USD", "balance": 5000.0, "fx": 1.0}],
        },
        {
            "account": "IBKR_FUTURE_ONLY",
            "end": "2026-06-10",
            "positions": [],
            "cash": [{"ccy": "USD", "balance": 9999.0, "fx": 1.0}],
        },
        {
            "account": "IBKR_BOND",
            "end": "2026-06-05",
            "positions": [
                {
                    "isin": "SYNTH_AT1_01",
                    "symbol": "SAT1",
                    "name": "Broker AT1",
                    "asset": "BOND",
                    "ccy": "EUR",
                    "qty": 50000.0,
                    "price": 99.5,
                    "value": 49750.0,
                    "fx": 1.10,
                    "accrued": 188.0,
                }
            ],
            "cash": [],
        },
    ]
    report = evaluate(book)
    codes = {(f["code"], f.get("account")) for f in report.findings}
    assert ("unreadable_balance_date", "IBKR_DDMMYYYY") in codes
    assert ("broker_snapshot_after_valuation", "IBKR_FUTURE_ONLY") in codes
    assert "IBKR_DDMMYYYY" in {a.account for a in report.accounts}
    assert "IBKR_FUTURE_ONLY" not in {a.account for a in report.accounts}
    # IBKR_BOND bond position gets bond_yield and enters bond_analytics.
    brk_bond = next(p for p in report.positions if p.account == "IBKR_BOND")
    assert brk_bond.bond_yield is not None and brk_bond.bond_yield["ytc"] is not None
    assert report.bond_analytics is not None and len(report.bond_analytics["bonds"]) == 2
    assert report.nav == pytest.approx(base_nav + 5000.0 + (49750.0 + 188.0) * 1.10, abs=1e-4)


def test_programmatic_string_dates_and_fx_without_slash_in_market_risk():
    from datetime import date, timedelta

    import pandas as pd

    book = load_book(DEMO_DIR)
    days = []
    cur = date(2026, 2, 16)
    while len(days) < 75:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    rows = []
    for i, d in enumerate(days):
        rows.append(
            {
                "Date": d.isoformat(),  # String dates instead of datetime.date!
                "ISIN": "SYNTH_EQ_EU01",
                "Ticker": "SEB.EU",
                "Bloomberg": "SEB GY",
                "Asset class": "Equity",
                "Currency": "EUR",
                "Close local": 25.0 * (1.0 + 0.005 * ((i % 7) - 3)),
                "Source": "synthetic",
            }
        )
        rows.append(
            {
                "Date": d.isoformat(),
                "ISIN": "FX:EURUSD=X",  # Inverse pair without slash
                "Ticker": "EURUSD=X",
                "Bloomberg": "EURUSD",
                "Asset class": "FX",
                "Currency": "USD",
                "Close local": 1.10 + 0.002 * ((i % 5) - 2),
                "Source": "synthetic",
            }
        )
    book.lots = [lot for lot in book.lots if lot.isin == "SYNTH_EQ_EU01"]
    book.cash = []
    book.credit_facilities = []
    book.market_history = pd.DataFrame(rows)
    book.config = type(book.config)(**{**book.config.__dict__, "valuation_date": None})

    report = evaluate(book)
    assert report.valuation_date == days[-1].isoformat()
    assert report.market_risk is not None
    assert report.market_risk.get("observations", 0) >= 60


def test_derived_twr_weekend_dividend_deduped_coverage_and_income_val_date_bound():
    from datetime import date

    import pandas as pd

    from portfolio_overview.schema import IncomeEvent

    days = [date(2026, 5, 29), date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 3), date(2026, 6, 4), date(2026, 6, 5)]

    def make_book():
        book = load_book(DEMO_DIR)
        book.daily_performance = []
        rows = []
        for d in days:
            for _, r in book.market_history[book.market_history["Date"] == date(2026, 6, 5)].iterrows():
                row = r.to_dict()
                row["Date"] = d
                rows.append(row)
        book.market_history = pd.DataFrame(rows)
        return book

    # 1. Weekend received dividend (Saturday 2026-05-30) rolls forward to Monday 2026-06-01 instead of being dropped.
    b_none = make_book()
    b_wknd = make_book()
    b_wknd.income = [
        IncomeEvent(date=date(2026, 5, 30), account="BrokerAlpha", isin="SYNTH_EQ_US01", amount_base=1000.0),
        # Future received income after valuation_date must be excluded from both TWR and income_summary.
        IncomeEvent(date=date(2026, 12, 31), account="BrokerAlpha", isin="SYNTH_EQ_US01", amount_base=9999.0),
    ]
    r_none = evaluate(b_none)
    r_wknd = evaluate(b_wknd)
    assert r_wknd.performance["period_twr"]["twr"] > r_none.performance["period_twr"]["twr"] + 0.002
    assert r_wknd.income_summary is not None
    assert r_wknd.income_summary["total_base"] == pytest.approx(1000.0)

    # 2. Multi-date snapshots for 1 broker account count 1 position (3/4 = 0.75), not 3 (3/6 = 0.50).
    b_cov = make_book()
    b_cov.broker_snapshots = [
        {
            "account": "IBKR",
            "end": d.isoformat(),
            "positions": [{"isin": "B1", "ccy": "USD", "qty": 1, "value": 100, "fx": 1}],
            "cash": [],
        }
        for d in (date(2026, 6, 3), date(2026, 6, 4), date(2026, 6, 5))
    ]
    r_cov = evaluate(b_cov)
    assert r_cov.performance["coverage_pct"] == pytest.approx(0.75)
