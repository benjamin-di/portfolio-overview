"""Derived daily performance with multiple lots per listing."""

from datetime import date
from unittest.mock import patch

import pandas as pd

from portfolio_overview import Lot, PortfolioBook, PortfolioConfig
from portfolio_overview.market_data import MarketHistory
from portfolio_overview.performance import derive_daily_performance
from portfolio_overview.performance_scope import ManualHistory

ANCHOR, DAY_ONE, DAY_TWO = (date(2026, 1, day) for day in (5, 6, 7))


def test_shared_prices_keep_lot_specific_split_exclusions_and_coverage():
    lots = [
        Lot("a", "Held", "X", "EUR", "Equity", 2),
        Lot("b", "Sold", "X", "EUR", "Equity", 3, sold_date=DAY_TWO),
        Lot("c", "Other", "X", "EUR", "Equity", 1),
        Lot("a", "Missing", "Y", "EUR", "Equity", 1),
        Lot("b", "Missing", "Y", "EUR", "Equity", 2),
    ]
    frame = pd.DataFrame(
        [
            (ANCHOR, "X", 100, "synthetic"),
            (DAY_ONE, "X", 90, "synthetic"),
            (DAY_ONE, "X", 52, "synthetic; split event 2"),
            (DAY_TWO, "X", float("nan"), "synthetic"),
            (date(2026, 1, 8), "X", 26, "synthetic; split event 2"),
        ],
        columns=["Date", "ISIN", "Close local", "Source"],
    )
    book = PortfolioBook(PortfolioConfig(), lots, market_history=frame)
    history = MarketHistory(frame, "EUR")
    findings = []
    audit = ManualHistory()
    with patch.object(history, "series_for", wraps=history.series_for) as lookup:
        rows, coverage = derive_daily_performance(book, ANCHOR, DAY_TWO, findings, history=history, audit=audit)

    assert coverage == 2 / 5
    assert findings == [
        {
            "code": "derived_twr_partial_coverage",
            "severity": "info",
            "message": (
                "Manual TWR excludes some inputs (Sold (X): sold lot crosses split-annotated history; "
                "Missing (Y): insufficient price history; Missing (Y): insufficient price history)"
            ),
        }
    ]
    assert rows == [
        {
            "date": day.isoformat(),
            "pnl": pnl,
            "basis": basis,
            "isin": {"X": pnl},
            "groups": {"Listed equities": {"pnl": pnl, "basis": basis}},
            "estimated": False,
        }
        for day, pnl, basis in [(DAY_ONE, 6, 150), (DAY_TWO, 0, 156)]
    ]
    assert audit.participants == {lots[0], lots[2]}
    assert not audit.complete  # Day two carries the previous close.
    assert lookup.call_count == 2  # One lookup per listing, including missing history.


def test_prices_distinguish_ticker_and_currency_and_refresh_between_calls():
    lots = [
        Lot("a", "First", "X", "EUR", "Equity", 1, "A"),
        Lot("a", "Second", "X", "EUR", "Equity", 1, "B"),
        Lot("a", "Domestic", "Y", "EUR", "Equity", 1),
        Lot("a", "Foreign", "Y", "USD", "Equity", 1),
    ]
    frame = pd.DataFrame(
        [
            (day, isin, ticker, ccy, price)
            for isin, ticker, ccy, prices in [
                ("X", "A", "EUR", [10, 11, 12]),
                ("X", "B", "EUR", [20, 22, 26]),
                ("Y", "C", "EUR", [30, 34, 35]),
                ("Y", "D", "USD", [40, 50, 60]),
                ("FX:USD/EUR", "", "EUR", [0.5, 0.5, 0.5]),
            ]
            for day, price in zip((ANCHOR, DAY_ONE, DAY_TWO), prices)
        ],
        columns=["Date", "ISIN", "Ticker", "Currency", "Close local"],
    )
    book = PortfolioBook(PortfolioConfig(), lots, market_history=frame)
    rows, coverage = derive_daily_performance(book, ANCHOR, DAY_TWO)
    assert coverage == 1
    assert [row["isin"] for row in rows] == [{"X": 3, "Y": 9}, {"X": 5, "Y": 6}]
    assert [row["basis"] for row in rows] == [80, 92]

    frame.loc[(frame["Ticker"] == "A") & (frame["Date"] == DAY_TWO), "Close local"] = 15
    updated, _ = derive_daily_performance(book, ANCHOR, DAY_TWO)
    assert updated[-1]["isin"] == {"X": 8, "Y": 6}
