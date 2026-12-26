"""Independent return scopes, denominator checks and first-run workflow."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from openpyxl import load_workbook

from portfolio_overview import evaluate, load_book, render_workbook
from portfolio_overview.cli import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize(
    ("scenario", "nav", "exit_code"), [("ibkr", 951, 0), ("mixed", 1971, 1), ("manual", 290015.73, 0)]
)
def test_offline_reports(tmp_path, monkeypatch, scenario, nav, exit_code):
    monkeypatch.setattr("socket.socket.connect", lambda *args: pytest.fail("unexpected network access"))
    out = tmp_path / scenario
    args = ["demo", "--scenario", scenario, "--out", str(out)]
    assert main(args) == 0
    report = json.loads((out / "portfolio-report.json").read_text())
    assert report["nav"] == pytest.approx(nav, abs=0.01)
    wb = load_workbook(next(out.glob("*.xlsx")), data_only=True)
    assert wb.active.title == "Summary"
    assert wb.active["B5"].value == pytest.approx(nav, abs=0.01)
    assert wb.active.page_setup.fitToWidth == 1
    cells = [c.value for row in wb.active for c in row]
    perf = report["performance"]
    if scenario == "manual":
        assert wb.active._charts and 4001.37 in [round(x, 2) for x in cells if isinstance(x, float)]
    else:
        (broker,) = perf["broker_periods"]
        assert (broker["opening"], broker["funding"], broker["pnl"], broker["closing"]) == (940, 0, 11, 951)
        assert broker["twr"] == 0.0117 and 0.0117 in cells
        assert "components" not in broker
        assert (broker["start"], broker["end"]) == ("2026-09-08",) * 2
        if scenario == "mixed":
            assert perf["period_twr"]["twr"] == pytest.approx(0.02)
            assert perf["period_twr"]["pnl"] == 20
            assert perf["series_start"] == "2026-09-07"
        else:
            assert "period_twr" not in perf
    assert main(["validate", str(out / "inputs"), "--strict"]) == 0
    assert main(["validate", str(out / "inputs"), "--require-full-performance"]) == exit_code
    assert main(args) == 1


def test_small_sleeve_has_its_own_denominators(tmp_path):
    assert main(["demo", "--scenario", "mixed", "--out", str(tmp_path / "mixed")]) == 0
    book = load_book(tmp_path / "mixed" / "inputs")
    book.lots[0] = replace(book.lots[0], qty=1, avg_cost_local=1, cost_basis_base=1)
    book.market_history["Close local"] = [1.0, 1.0, 2.0]
    r = evaluate(book)
    assert r.nav == 953 and r.performance["period_twr"]["twr"] == 1
    c = r.performance["manual_coverage"]
    assert c["position_fraction"] == pytest.approx(1 / 3)
    assert c["value_fraction"] == pytest.approx(2 / 622)
    assert c["covered_value"] == 2
    assert not r.performance["full_performance"]
    s = book.broker_snapshots[0]
    s["positions"] = []
    s["cash"] = {"USD": 940}
    r = evaluate(book)
    assert r.performance["manual_coverage"]["value_fraction"] == 1
    assert not r.performance["full_performance"]


@pytest.mark.parametrize("bad", [None, True, "", "NaN", "Infinity", {}, []])
def test_invalid_period_never_becomes_zero(bad):
    b = load_book(EXAMPLES / "demo-ibkr")
    b.broker_snapshots[0]["period"]["twr"] = bad
    perf = evaluate(b).performance
    assert perf["broker_periods"][0]["twr"] is None
    assert not perf["full_performance"]


def test_latest_correction_wins_and_zero_survives():
    b = load_book(EXAMPLES / "demo-ibkr")
    new = deepcopy(b.broker_snapshots[0])
    new.update(generated_at="2027", period={**new["period"], "twr": "0"})
    b.broker_snapshots.append(new)
    p = evaluate(b).performance
    assert len(p["broker_periods"]) == 1 and p["broker_periods"][0]["twr"] == 0
    assert p["full_performance"]
    b.config = replace(b.config, valuation_date=date(2026, 9, 9))
    p = evaluate(b).performance
    assert not p["full_performance"] and p["broker_periods"][0]["twr"] is None


@pytest.mark.parametrize(
    "changes", [{"end": "bad"}, {"base_currency": "EUR"}, {"controls": []}, {"nav": {"total": 900}}, {"period": None}]
)
def test_unverified_statement(changes):
    b = load_book(EXAMPLES / "demo-ibkr")
    b.broker_snapshots[0].update(changes)
    p = evaluate(b).performance
    assert p["broker_periods"][0]["reason"] and not p["full_performance"]


def test_external_series_and_earmarks_do_not_certify_coverage():
    b = load_book(EXAMPLES / "demo-portfolio")
    b.lots[0] = replace(b.lots[0], earmarked=True)
    p = evaluate(b).performance
    assert not p["full_performance"] and p["manual_coverage"]["covered_positions"] == 2
    b.daily_performance = load_book(Path(__file__).parent / "fixtures").daily_performance
    p = evaluate(b).performance
    assert p["series_source"] == "provided" and p["manual_coverage"] is None
    assert not p["full_performance"]


def test_workbook_preserves_untrusted_text(tmp_path):
    b = load_book(EXAMPLES / "demo-portfolio")
    b.lots[0] = replace(b.lots[0], account="=1+1", name="=2+2")
    wb = load_workbook(render_workbook(evaluate(b), tmp_path / "text.xlsx"))
    cells = [c for sheet in wb for row in sheet for c in row]
    assert all(c.data_type != "f" for c in cells)
    assert {"=1+1", "=2+2"} <= {c.value for c in cells}


@pytest.mark.parametrize("key", ["SYNTH_EQ_US01", "FX:EUR/USD"])
def test_carried_marks_do_not_certify_full_history(key):
    b = load_book(EXAMPLES / "demo-portfolio")
    prices = b.market_history
    b.market_history = prices[~((prices["ISIN"] == key) & (prices["Date"].astype(str) == "2026-06-04"))]
    assert not evaluate(b).performance["full_performance"]


def test_no_combined_return_for_two_accounts():
    b = load_book(EXAMPLES / "demo-ibkr")
    other = deepcopy(b.broker_snapshots[0])
    other["account"] = "SYNTH_SECOND"
    other["period"]["twr"] = "0"
    b.broker_snapshots.append(other)
    p = evaluate(b).performance
    assert [x["twr"] for x in p["broker_periods"]] == [0.0117, 0]
    assert "period_twr" not in p and not p["full_performance"]


def test_last_day_seed_cannot_cover_an_aggregated_holding():
    b = load_book(EXAMPLES / "demo-portfolio")
    b.lots.append(replace(b.lots[0], avg_cost_local=0, cost_basis_base=None, cost_date=b.config.valuation_date))
    p = evaluate(b).performance
    assert p["manual_coverage"]["covered_positions"] == 2
    assert not p["full_performance"]
