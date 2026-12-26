"""First-run contracts for the installed CLI and the example data."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from openpyxl import load_workbook

from portfolio_overview import evaluate, load_book
from portfolio_overview.cli import main

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "demo-portfolio"


def test_demo_is_offline_and_editable(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("unexpected network connection")

    monkeypatch.setattr("socket.socket.connect", offline)
    monkeypatch.chdir(tmp_path)
    assert main(["demo", "--out", "report"]) == 0
    out = tmp_path / "report"
    data = json.loads((out / "portfolio-report.json").read_text())
    assert data["nav"] == pytest.approx(290015.73, abs=0.01)
    assert data["performance"]["series_source"] == "derived_manual_securities_sleeve"
    assert data["performance"]["daily_sessions"] > 100
    assert data["income_summary"]["total_base"] == 4025
    assert data["performance"]["period_twr"]["twr"] == pytest.approx(0.1439, abs=0.00005)
    risk = data["market_risk"]
    assert risk["securities_coverage"] == pytest.approx(1)
    assert risk["observations"] >= 250
    assert risk["metrics"] and risk["contributions"] and risk["backtest"]
    book = load_book(out / "inputs")
    assert not book.daily_performance
    assert evaluate(book).performance["period_twr"]["twr"] == data["performance"]["period_twr"]["twr"]
    book.lots[1] = replace(book.lots[1], qty=3000)
    changed = evaluate(book)
    assert changed.nav - data["nav"] == pytest.approx(28600)
    assert changed.performance["period_twr"]["twr"] == pytest.approx(0.1616, abs=0.00005)
    wb = load_workbook(out / "portfolio-overview-2026-06-05.xlsx", data_only=True)
    assert "Bonds" in wb.sheetnames
    assert wb["Summary"]["B5"].value == pytest.approx(data["nav"])
    assert main(["demo", "--out", "report"]) != 0
    assert json.loads((out / "portfolio-report.json").read_text()) == data


def test_demo_refuses_existing_directory(tmp_path):
    original = tmp_path / "portfolio-report.json"
    original.write_text("existing")
    assert main(["demo", "--out", str(tmp_path)]) != 0
    assert original.read_text() == "existing"
    assert not (tmp_path / "inputs").exists()


def test_validate_strict_and_diagnostics(tmp_path, capsys):
    (tmp_path / "portfolio.yaml").write_text('base_currency: USD\nvaluation_date: "2026-06-05"\n')
    (tmp_path / "lots.yaml").write_text(
        "lots:\n  - {account: Example, name: Fund, isin: SYNTH, ccy: USD, qty: 3, avg_cost_local: 100}\n"
    )
    args = ["validate", str(tmp_path)]
    assert main(args) == 0
    assert "missing_market_price" in capsys.readouterr().err
    assert main([*args, "--strict"]) == 1
    assert "OK:" not in capsys.readouterr().out
    (tmp_path / "lots.yaml").unlink()
    assert main([*args, "--strict"]) == 0
    assert main(["validate", str(tmp_path / "missing")]) != 0
    assert "Portfolio directory not found" in capsys.readouterr().err


def test_init_empty_and_overwrite_protection(tmp_path):
    assert main(["init", str(tmp_path), "--empty"]) == 0
    assert not (tmp_path / "lots.yaml").exists()
    assert not (tmp_path / "cash.yaml").exists()
    assert (tmp_path / "portfolio.yaml").exists()
    (tmp_path / "portfolio.yaml").unlink()
    (tmp_path / "cash.yaml").write_text("cash: []")
    assert main(["init", str(tmp_path)]) != 0
    assert (tmp_path / "cash.yaml").read_text() == "cash: []"
    assert not (tmp_path / "lots.yaml").exists()


def test_workbook_shows_downside_risk(tmp_path):
    assert main(["build", str(SAMPLE), "--out", str(tmp_path)]) == 0
    report = json.loads((tmp_path / "portfolio-report.json").read_text())
    wb = load_workbook(next(tmp_path.glob("*.xlsx")), data_only=True)
    rows = {row[0]: row[1] for row in wb["Performance & Risk"].values}
    assert rows["Downside Semi-Deviation"] == pytest.approx(report["performance"]["risk"]["annualised_semi_deviation"])


def test_init_keeps_broker_imports_separate(tmp_path):
    (tmp_path / "ibkr-flex").mkdir()
    assert main(["init", str(tmp_path)]) != 0
    assert main(["init", str(tmp_path), "--empty"]) == 0
    assert not (tmp_path / "lots.yaml").exists()
    assert not (tmp_path / "cash.yaml").exists()


def test_validate_reports_missing_dates_and_allows_info(tmp_path, capsys):
    assert main(["init", str(tmp_path)]) == 0
    assert main(["validate", str(tmp_path)]) == 1
    assert "Cannot infer valuation_date" in capsys.readouterr().err
    assert main(["demo", "--out", str(tmp_path / "demo")]) == 0
    inputs = tmp_path / "demo" / "inputs"
    lots = inputs / "lots.yaml"
    lots.write_text("\n".join(line for line in lots.read_text().splitlines() if "cost_basis_base:" not in line))
    assert main(["validate", str(inputs), "--strict"]) == 0
    assert "info: cost_basis_fx_approximated" in capsys.readouterr().err
