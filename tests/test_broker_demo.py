"""Packaged synthetic IBKR broker demo and manual-addition overlay contracts."""

from __future__ import annotations

import shutil
from decimal import Decimal
from importlib.metadata import distribution

import pytest

from portfolio_overview import evaluate, load_book


def _installed_demo_dir(rel_path: str):
    return distribution("portfolio-overview").locate_file(rel_path)


def test_demo_ibkr_packaged_snapshot_and_evaluation(tmp_path):
    source = _installed_demo_dir("portfolio_overview/demo_ibkr")
    ibkr_dir = shutil.copytree(source, tmp_path / "demo_ibkr")

    assert (ibkr_dir / "portfolio.yaml").is_file()
    xml_files = sorted((ibkr_dir / "ibkr-flex").glob("*.xml"))
    assert len(xml_files) == 1

    book = load_book(ibkr_dir)
    assert len(book.broker_snapshots) == 1
    assert not book.lots

    snap = book.broker_snapshots[0]
    assert snap["account"] == "SYNTH_BROKER"
    assert snap["base_currency"] == "USD"
    assert snap["start"] == "2026-09-08"
    assert snap["end"] == "2026-09-08"
    assert snap["issues"] == []

    period = snap["period"]
    assert period is not None
    assert Decimal(period["opening"]) == Decimal("940")
    assert Decimal(period["closing"]) == Decimal("951")
    assert Decimal(period["funding"]) == Decimal("0")
    assert Decimal(period["pnl"]) == Decimal("11")
    assert Decimal(period["twr"]) == Decimal("0.0117")

    perf = snap["performance"]
    assert perf["mtm"] is not None
    assert Decimal(perf["mtm"]["total"]["totalWithAccruals"]) == Decimal("11")
    assert perf["realized_unrealized"] is not None
    assert Decimal(perf["realized_unrealized"]["total"]["totalRealizedPnl"]) == Decimal("0")
    assert Decimal(perf["realized_unrealized"]["total"]["totalUnrealizedPnl"]) == Decimal("62")
    assert Decimal(perf["account_bridge"]["other_account_adjustments"]) == Decimal("0")

    report = evaluate(book)
    assert report.base_currency == "USD"
    assert report.valuation_date == "2026-09-08"
    assert report.nav == pytest.approx(951.0)
    assert report.gross_assets == pytest.approx(951.0)
    assert report.total_debt == pytest.approx(0.0)
    assert report.findings == []

    assert len(report.accounts) == 1
    acct = report.accounts[0]
    assert acct.account == "SYNTH_BROKER"
    assert acct.nav_base == pytest.approx(951.0)
    assert acct.accounting_dates == ["2026-09-08"]

    assert len(report.positions) == 2
    assert {p.source for p in report.positions} == {"broker_snapshot"}
    assert {p.price_date for p in report.positions} == {"2026-09-08"}
    by_symbol = {p.ticker: p for p in report.positions}
    assert by_symbol["SYNTH_A"].mv_base == pytest.approx(500.0)
    assert by_symbol["SYNTH_B"].mv_base == pytest.approx(120.0)

    assert report.currency_sensitivity is not None
    assert abs(report.currency_sensitivity["reconciliation"]) < 0.01
    eur_row = next(r for r in report.currency_sensitivity["rows"] if r["ccy"] == "EUR")
    assert eur_row["net"] == pytest.approx(246.0)


def test_demo_ibkr_with_manual_addition_overlay(tmp_path):
    ibkr_source = _installed_demo_dir("portfolio_overview/demo_ibkr")
    addition_source = _installed_demo_dir("portfolio_overview/demo_manual_addition")

    ibkr_dir = shutil.copytree(ibkr_source, tmp_path / "demo_ibkr")
    addition_dir = shutil.copytree(addition_source, tmp_path / "demo_manual_addition")

    addition_files = sorted(p.relative_to(addition_dir).as_posix() for p in addition_dir.rglob("*") if p.is_file())
    assert addition_files == ["lots.yaml", "market-history.csv"]

    mixed_dir = shutil.copytree(ibkr_dir, tmp_path / "mixed")
    shutil.copytree(addition_dir, mixed_dir, dirs_exist_ok=True)

    book = load_book(mixed_dir)
    assert len(book.broker_snapshots) == 1
    assert len(book.lots) == 1
    assert book.broker_snapshots[0]["issues"] == []
    assert Decimal(book.broker_snapshots[0]["period"]["pnl"]) == Decimal("11")
    assert Decimal(book.broker_snapshots[0]["period"]["twr"]) == Decimal("0.0117")

    report = evaluate(book)
    assert report.base_currency == "USD"
    assert report.valuation_date == "2026-09-08"
    assert report.nav == pytest.approx(1971.0)
    assert report.gross_assets == pytest.approx(1971.0)
    assert report.total_debt == pytest.approx(0.0)

    by_account = {a.account: a for a in report.accounts}
    assert set(by_account) == {"SYNTH_BROKER", "SYNTH_EXTERNAL"}
    assert by_account["SYNTH_BROKER"].nav_base == pytest.approx(951.0)
    assert by_account["SYNTH_EXTERNAL"].nav_base == pytest.approx(1020.0)
    assert by_account["SYNTH_BROKER"].accounting_dates == ["2026-09-08"]
    assert by_account["SYNTH_EXTERNAL"].accounting_dates == ["2026-09-08"]

    sources = {p.source for p in report.positions}
    assert sources == {"broker_snapshot", "manual"}
    manual_positions = [p for p in report.positions if p.source == "manual"]
    broker_positions = [p for p in report.positions if p.source == "broker_snapshot"]
    assert len(manual_positions) == 1
    assert len(broker_positions) == 2
    assert manual_positions[0].qty == pytest.approx(10.0)
    assert manual_positions[0].price_local == pytest.approx(102.0)
    assert manual_positions[0].mv_base == pytest.approx(1020.0)
    assert manual_positions[0].price_date == "2026-09-08"

    assert report.performance["series_source"] == "derived_manual_securities_sleeve"
    assert report.performance["daily_sessions"] == 2
    assert report.performance["period_twr"]["twr"] == pytest.approx(0.02, abs=1e-9)

    broker_warnings = [
        f
        for f in report.findings
        if (f.get("source") == "broker_snapshot" or f.get("account") == "SYNTH_BROKER")
        and f.get("severity") in {"warning", "error"}
    ]
    assert broker_warnings == []
