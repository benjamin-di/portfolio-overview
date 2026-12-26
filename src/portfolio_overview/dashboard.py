"""Single-page, native Excel summary. Detail sheets retain all accounts and periods."""

from __future__ import annotations

from typing import Any

from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from .schema import PortfolioReport

NAVY = "102C45"
TEAL = "08786F"
INK = "153650"
SLATE = "496479"
PALE = "EDF3F7"
MINT = "DEF4EE"
WHITE = "FFFFFF"
AMBER = "94440E"
MONEY = "#,##0.00;[Red](#,##0.00);0.00"
PERCENT = "0.00%;[Red](0.00%);0.00%"
RETURN = "+0.00%;[Red]-0.00%;0.00%"


def _band(
    ws: Worksheet,
    row: int,
    start: int,
    end: int,
    value: Any,
    *,
    bg: str = WHITE,
    fg: str = INK,
    size: int = 11,
    bold: bool = False,
    fmt: str | None = None,
    right: bool = False,
) -> None:
    if start != end:
        ws.merge_cells(start_row=row, end_row=row, start_column=start, end_column=end)
    cell = ws.cell(row, start, value if value is not None else "—")
    cell.fill = PatternFill("solid", fgColor=bg)
    cell.font = Font(name="Calibri", color=fg, size=size, bold=bold)
    cell.alignment = Alignment(horizontal="right" if right else "left", indent=1, vertical="center", shrink_to_fit=True)
    if fmt:
        cell.number_format = fmt
    ws.row_dimensions[row].height = max(ws.row_dimensions[row].height or 0, size + 10)


def _section(ws: Worksheet, row: int, left: str, right: str) -> None:
    for col, title in ((2, left), (10, right)):
        _band(ws, row, col, col + 7, title, bg=NAVY, fg=WHITE, bold=True)


def _table_row(
    ws: Worksheet, row: int, col: int, values: tuple, *, header: bool = False, striped: bool = False
) -> None:
    for value, span, fmt in values:
        _band(
            ws,
            row,
            col,
            col + span - 1,
            value,
            fmt=fmt if not header else None,
            right=bool(fmt),
            bg=PALE if header or striped else WHITE,
            fg=SLATE if header else INK,
            size=10 if header else 11,
            bold=header or fmt == RETURN,
        )
        col += span


def _returns(ws: Worksheet, r: PortfolioReport) -> int:
    perf = r.performance
    _band(ws, 7, 2, 17, "Performance by source", bg=NAVY, fg=WHITE, bold=True)

    def line(row, source, period, pnl, twr, scope, header=False):
        _table_row(
            ws,
            row,
            2,
            ((source, 4, None), (period, 4, None), (pnl, 2, MONEY), (twr, 2, RETURN), (scope, 4, None)),
            header=header,
            striped=row % 2 == 0,
        )

    line(8, "Source", "Period", "P&L", "TWR", "Scope", True)
    row = 9
    supplied = perf.get("series_source") == "provided"
    broker = perf.get("broker_periods", [])
    if perf.get("daily_sessions") or r.performance.get("manual_coverage") or not broker:
        result = perf.get("period_twr") or {}
        dates = f"{perf['series_start']} to {perf['series_end']}" if perf.get("series_start") else None
        line(
            row,
            "Supplied series" if supplied else "Derived from holdings",
            dates,
            result.get("pnl"),
            result.get("twr"),
            "Unverified scope" if supplied else "Manual securities",
        )
        row += 1
    for item in broker[:4]:
        dates = f"{item['start']} to {item['end']}" if item.get("start") else "Unavailable"
        line(row, "Broker statement", dates, item.get("pnl"), item["twr"], item["account"])
        row += 1
    if len(broker) > 4:
        _band(
            ws,
            row,
            2,
            17,
            f"Showing 4 of {len(broker)} statements. See Performance & Risk for every account.",
            fg=SLATE,
        )
        row += 1
    c = perf.get("manual_coverage")
    if c:
        fraction = f"{c['value_fraction']:.1%}" if c["value_fraction"] is not None else "n/a"
        text = (
            f"Manual coverage    {c['covered_positions']} of {c['total_positions']} closing positions"
            f"     /     {r.base_currency} {c['covered_value']:,.2f} of {c['total_value']:,.2f}"
            f" in gross securities ({fraction})"
        )
        _band(ws, row, 2, 17, text, bg=MINT, fg=TEAL, bold=True, size=10)
        row += 1
    if len(broker) == 1 and "closing" in broker[0]:
        item = broker[0]
        text = (
            f"Statement NAV    {item['opening']:,.2f} opening    +    {item['funding']:,.2f} net funding"
            f"    +    {item['pnl']:,.2f} P&L    =    {item['closing']:,.2f} closing"
        )
        _band(ws, row, 2, 17, text, bg=MINT, fg=TEAL, bold=True, size=10)
        row += 1
    note = perf.get("scope_note", "")
    if any(item["twr"] is None and item["reason"] != note for item in broker):
        note += " Missing returns explained in Performance & Risk."
    _band(ws, row, 2, 17, note, fg=SLATE if perf.get("full_performance") else AMBER, size=10)
    row += 1
    mwr = perf.get("mwr") or {}
    if mwr:
        for col, key, label in ((2, "period", "Portfolio MWR"), (10, "annual_xirr", "Annualised XIRR")):
            _band(ws, row, col, col + 4, label, bg=PALE)
            _band(ws, row, col + 5, col + 7, mwr.get(key), fmt=RETURN, bg=PALE, right=True)
        row += 1
    return row


def _allocation(ws: Worksheet, r: PortfolioReport, row: int) -> int:
    fx = r.currency_sensitivity or {}
    currencies = sorted(fx.get("rows", []), key=lambda x: abs(x["net"]), reverse=True)
    accounts = sorted(r.accounts, key=lambda a: abs(a.nav_base), reverse=True)
    _section(ws, row, "Account allocation", "Net currency exposure")
    _table_row(ws, row + 1, 2, (("Account", 3, None), ("Net assets", 3, MONEY), ("Weight", 2, PERCENT)), header=True)
    shock = fx.get("shock", 0)
    _table_row(
        ws,
        row + 1,
        10,
        (("Currency", 2, None), ("Net value", 3, MONEY), (f"FX down {shock:.0%}", 3, MONEY)),
        header=True,
    )
    row += 2
    for i, a in enumerate(accounts[:5]):
        _table_row(
            ws,
            row + i,
            2,
            ((a.account, 3, None), (a.nav_base, 3, MONEY), (a.weight if r.nav > 0 else None, 2, PERCENT)),
            striped=bool(i % 2),
        )
    for i, x in enumerate(currencies[:5]):
        _table_row(
            ws, row + i, 10, ((x["ccy"], 2, None), (x["net"], 3, MONEY), (x["down"], 3, MONEY)), striped=bool(i % 2)
        )
    if not currencies:
        _band(ws, row, 10, 17, "Currency breakdown unavailable", fg=SLATE)
    count = max(len(accounts), len(currencies), 1)
    row += min(count, 5)
    if count > 5:
        _band(ws, row, 2, 17, "Top five by absolute value. See Accounts and Allocation & FX for all rows.", fg=SLATE)
        row += 1
    return row


def _monthly_chart(ws: Worksheet, detail: Worksheet, first: int, count: int, row: int) -> None:
    chart = BarChart()
    chart.type = "col"
    chart.height = 4.65
    chart.width = 12.8
    chart.legend = None
    chart.gapWidth = 55
    chart.y_axis.numFmt = "0.0%"
    chart.x_axis.tickLblPos = "low"
    last = first + count - 1
    start = max(first, last - 5)
    chart.add_data(Reference(detail, min_col=2, min_row=start, max_row=last))
    chart.set_categories(Reference(detail, min_col=1, min_row=start, max_row=last))
    chart.series[0].graphicalProperties.solidFill = TEAL
    chart.series[0].graphicalProperties.line.noFill = True
    chart.series[0].invertIfNegative = False
    ws.add_chart(chart, f"B{row}")


def write_summary(ws: Worksheet, r: PortfolioReport, detail: Worksheet, month_start: int) -> None:
    # Mark the right edge for readers that crop trailing merged cells on export.
    ws["R1"] = " "
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_properties.tabColor = TEAL
    for col in range(1, 19):
        ws.column_dimensions[get_column_letter(col)].width = 2 if col in (1, 18) else 9
    _band(ws, 1, 2, 11, "Portfolio overview", bg=NAVY, fg=WHITE, bold=True, size=21)
    _band(ws, 1, 12, 17, f"{r.base_currency}    /    {r.valuation_date}", bg=NAVY, fg=WHITE, right=True, size=13)
    _band(
        ws,
        2,
        2,
        11,
        f"Accounts    {len(r.accounts)}       /       Positions    {len(r.positions)}",
        bg=NAVY,
        fg="C8DEE9",
        size=10,
    )
    flags = sum(f["severity"] in {"warning", "error"} for f in r.findings)
    quality = (
        f"Warnings and errors    {flags}      /      Notices    {len(r.findings) - flags}"
        if r.findings
        else "No data quality findings"
    )
    _band(ws, 2, 12, 17, quality, bg=NAVY, fg="FFD29C" if flags else "94E2CF", right=True, size=10)
    ws.row_dimensions[3].height = 6
    for col, label, val, fmt in (
        (2, "NET ASSETS", r.nav, MONEY),
        (6, "GROSS ASSETS", r.gross_assets, MONEY),
        (10, "DEBT", r.total_debt, MONEY),
        (14, "RECORDED INCOME", (r.income_summary or {}).get("total_base"), MONEY),
    ):
        bg = MINT if col == 2 else PALE
        _band(ws, 4, col, col + 3, label, bg=bg, fg=TEAL if col == 2 else SLATE, bold=True, size=10)
        _band(ws, 5, col, col + 3, val, bg=bg, fg=TEAL if col == 2 else INK, bold=True, size=17, fmt=fmt)
    ws.row_dimensions[6].height = 7
    row = _returns(ws, r)
    ws.row_dimensions[row].height = 7
    row = _allocation(ws, r, row + 1)
    ws.row_dimensions[row].height = 7
    row += 1
    months = (r.performance.get("monthly") or {}).get("months") or []
    scope = "supplied series" if r.performance.get("series_source") == "provided" else "manual securities"
    show_chart = len(months) >= 2 and all(m.get("twr") is not None for m in months[-6:])
    _section(
        ws, row, f"Monthly TWR   /   {scope}" if show_chart else "Monthly returns", "One-day market risk   /   97.5%"
    )
    row += 1
    for i in range(7):
        ws.row_dimensions[row + i].height = 21
    if show_chart:
        _monthly_chart(ws, detail, month_start, len(months), row)
    else:
        _band(ws, row, 2, 9, "Chart requires at least two monthly returns.", fg=SLATE, size=10)
    risk = r.market_risk or {}
    metric = next(
        (
            m
            for m in risk.get("metrics", [])
            if m["method"] == "Filtered historical" and m["horizon_days"] == 1 and m["confidence"] == 0.975
        ),
        None,
    )
    if metric and risk.get("status") == "Indicative" and metric.get("var") is not None and metric.get("es") is not None:
        for i, (label, value, fmt) in enumerate(
            (
                ("Value at risk", metric["var"], MONEY),
                ("Expected shortfall", metric["es"], MONEY),
                ("Securities coverage", risk.get("securities_coverage"), PERCENT),
                ("Joint observations", risk.get("observations"), "#,##0"),
            )
        ):
            _table_row(ws, row + i, 10, ((label, 5, None), (value, 3, fmt)), striped=bool(i % 2))
        _band(ws, row + 4, 10, 17, "Filtered historical simulation", fg=SLATE, size=10)
        _band(ws, row + 5, 10, 17, (metric.get("status") or risk["status"]).replace("; ", "  /  "), fg=AMBER, size=10)
    else:
        _band(ws, row, 10, 17, "Unavailable. Check price and FX history.", fg=SLATE, size=10)
    row += 7 if show_chart else (6 if metric else 2)
    _band(
        ws,
        row,
        2,
        17,
        f"All amounts in {r.base_currency}     /     See Performance & Risk for calculation details.",
        bg=PALE,
        fg=SLATE,
        size=10,
    )
    ws.print_area = f"A1:R{row}"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = ws.page_setup.fitToHeight = 1
