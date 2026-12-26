"""Modular, data-driven Excel workbook renderer over `PortfolioReport`."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .dashboard import write_summary
from .schema import PortfolioReport

_HDR_FILL = PatternFill(start_color="1F3864", end_color="1F3864", fill_type="solid")
_HDR_FONT = Font(color="FFFFFF", bold=True, size=10)
_TITLE_FONT = Font(color="1F3864", bold=True, size=14)
_SUBTITLE_FONT = Font(color="1F3864", bold=True, size=11)
_BOLD_FONT = Font(bold=True, size=10)

_NUM_FMT = "#,##0.00;(#,##0.00);0.00"
_PCT_FMT = "0.00%"
_RATIO_FMT = "0.00"
_INT_FMT = "#,##0"


def _style_header(ws: Any, row_idx: int, col_count: int) -> None:
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = _HDR_FILL
        cell.font = _HDR_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _autofit(ws: Any) -> None:
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 3, 10), 48)


def _section_title(ws: Any, title: str) -> None:
    ws.append([])
    ws.append([title])
    ws.cell(row=ws.max_row, column=1).font = _SUBTITLE_FONT


def _format_row(ws: Any, row_idx: int, col_formats: Mapping[int, str], *, bold: bool = False, cols: int = 0) -> None:
    if bold:
        for col in range(1, cols + 1):
            ws.cell(row=row_idx, column=col).font = _BOLD_FONT
    for col, fmt in col_formats.items():
        cell = ws.cell(row=row_idx, column=col)
        if cell.value is not None:
            cell.number_format = fmt


def _write_table(
    ws: Any,
    headers: Sequence[str],
    rows: Iterable[Sequence[Any]],
    col_formats: Mapping[int, str] | None = None,
) -> None:
    ws.append(list(headers))
    _style_header(ws, ws.max_row, len(headers))
    fmts = col_formats or {}
    for row in rows:
        ws.append(list(row))
        if fmts:
            _format_row(ws, ws.max_row, fmts)


def _write_accounts(wb: Workbook, report: PortfolioReport) -> None:
    ccy = report.base_currency
    ws = wb.create_sheet("Accounts")
    headers = [
        "Account",
        f"Securities ({ccy})",
        f"Cash ({ccy})",
        f"Accruals ({ccy})",
        f"Debt ({ccy})",
        f"NAV ({ccy})",
        "Weight",
        "Accounting Dates",
    ]
    rows = [
        [
            a.account,
            a.securities_base,
            a.cash_base,
            a.accruals_base,
            a.debt_base,
            a.nav_base,
            a.weight,
            ", ".join(a.accounting_dates),
        ]
        for a in report.accounts
    ]
    fmts = {2: _NUM_FMT, 3: _NUM_FMT, 4: _NUM_FMT, 5: _NUM_FMT, 6: _NUM_FMT, 7: _PCT_FMT}
    _write_table(ws, headers, rows, fmts)
    ws.append(
        [
            "Total",
            sum(a.securities_base for a in report.accounts),
            sum(a.cash_base for a in report.accounts),
            sum(a.accruals_base for a in report.accounts),
            sum(a.debt_base for a in report.accounts),
            report.nav,
            1.0 if report.nav > 0 else None,
            "",
        ]
    )
    _format_row(ws, ws.max_row, fmts, bold=True, cols=7)
    _autofit(ws)


def _write_holdings(wb: Workbook, report: PortfolioReport) -> None:
    ccy = report.base_currency
    ws = wb.create_sheet("Holdings")
    headers = [
        "Account",
        "Name",
        "ISIN",
        "Asset Class",
        "Exposure",
        "Theme",
        "CCY",
        "Qty",
        "Price (Local)",
        f"MV ({ccy})",
        f"Accrued ({ccy})",
        f"Cost ({ccy})",
        f"Unrealized ({ccy})",
        "Price Date",
    ]
    rows = [
        [
            p.account,
            p.name,
            p.isin,
            p.asset_class,
            p.exposure_class,
            p.theme,
            p.ccy,
            p.qty,
            p.price_local,
            p.mv_base,
            p.accrued_base,
            p.cost_basis_base,
            p.unrealized_base,
            p.price_date or "",
        ]
        for p in sorted(report.positions, key=lambda x: (-x.mv_base, x.account, x.name))
    ]
    _write_table(ws, headers, rows, {col: _NUM_FMT for col in (8, 9, 10, 11, 12, 13)})
    _autofit(ws)


def _write_allocation_and_fx(wb: Workbook, report: PortfolioReport) -> None:
    ccy = report.base_currency
    ws = wb.create_sheet("Allocation & FX")
    alloc_rows = report.allocation_by_nav or report.allocation_by_exposure
    _write_table(
        ws,
        ["NAV Component", f"Value ({ccy})", "Weight of NAV"],
        [[label, val, (val / report.nav) if report.nav > 0 else None] for label, val in alloc_rows.items()],
        {2: _NUM_FMT, 3: _PCT_FMT},
    )
    ws.append(["Total NAV", sum(alloc_rows.values()), 1.0 if report.nav > 0 else None])
    _format_row(ws, ws.max_row, {2: _NUM_FMT, 3: _PCT_FMT}, bold=True, cols=3)

    if report.currency_sensitivity and report.currency_sensitivity.get("rows"):
        shock_pct = float(report.currency_sensitivity.get("shock", 0.10)) * 100.0
        _section_title(ws, f"Economic Currency Exposure & ±{shock_pct:.0f}% FX Shocks")
        fx_rows = [
            [
                r["ccy"],
                r["assets"],
                r["liabilities"],
                r["net"],
                r["weight"],
                r.get("shock_up", r.get("up")),
                r.get("shock_down", r.get("down")),
            ]
            for r in report.currency_sensitivity["rows"]
        ]
        _write_table(
            ws,
            [
                "Currency",
                f"Assets ({ccy})",
                f"Liabilities ({ccy})",
                f"Net ({ccy})",
                "Weight",
                f"+{shock_pct:.0f}% FX ({ccy})",
                f"-{shock_pct:.0f}% FX ({ccy})",
            ],
            fx_rows,
            {2: _NUM_FMT, 3: _NUM_FMT, 4: _NUM_FMT, 5: _PCT_FMT, 6: _NUM_FMT, 7: _NUM_FMT},
        )
    _autofit(ws)


def _write_performance_and_risk(wb: Workbook, report: PortfolioReport) -> int:
    ccy = report.base_currency
    ws = wb.create_sheet("Performance & Risk")
    ws.append(["Metric", "Value"])
    _style_header(ws, 1, 2)

    perf = report.performance
    mwr = perf.get("mwr") or {}
    ws.append(["Series Source", str(perf.get("series_source", "provided"))])
    ws.append(["Scope", perf.get("scope_note")])
    if perf.get("series_start"):
        ws.append(["Series dates", f"{perf['series_start']} to {perf['series_end']}"])
    coverage = perf.get("manual_coverage")
    if coverage:
        for label, key, fmt in (
            ("Manual share of closing positions", "position_fraction", _PCT_FMT),
            ("Manual share of gross securities", "value_fraction", _PCT_FMT),
            (f"Covered securities ({ccy})", "covered_value", _NUM_FMT),
            (f"All gross securities ({ccy})", "total_value", _NUM_FMT),
        ):
            ws.append([label, coverage[key]])
            _format_row(ws, ws.max_row, {2: fmt})
    series = "Supplied series" if perf.get("series_source") == "provided" else "Manual securities"
    ws.append(["Daily Performance Sessions", perf.get("daily_sessions", 0)])

    period_twr = perf.get("period_twr") or {}
    for label, val, fmt in (
        (f"{series} linked TWR", period_twr.get("twr"), _PCT_FMT),
        (f"{series} P&L ({ccy})", period_twr.get("pnl"), _NUM_FMT),
        ("MWR (Period)", mwr.get("period"), _PCT_FMT),
        ("MWR (Annualised XIRR)", mwr.get("annual_xirr"), _PCT_FMT),
        ("Modified Dietz", (perf.get("modified_dietz") or {}).get("value"), _PCT_FMT),
    ):
        if val is not None:
            ws.append([label, val])
            ws.cell(row=ws.max_row, column=2).number_format = fmt

    risk_stats = perf.get("risk") or {}
    for label, key, fmt in (
        ("Annualised TWR", "annualised_twr", _PCT_FMT),
        ("Annualised Volatility (Arithmetic)", "annualised_volatility", _PCT_FMT),
        ("Annualised Volatility (Log)", "annualised_log_volatility", _PCT_FMT),
        ("Downside Semi-Deviation", "annualised_semi_deviation", _PCT_FMT),
        ("Max Drawdown", "max_drawdown", _PCT_FMT),
        ("Max Drawdown Duration (Days)", "max_drawdown_duration_days", _INT_FMT),
        ("Longest Recovery (Days)", "longest_recovery_days", _INT_FMT),
        ("Sharpe Ratio", "sharpe_ratio", _RATIO_FMT),
        ("Sortino Ratio", "sortino_ratio", _RATIO_FMT),
        ("Calmar Ratio", "calmar_ratio", _RATIO_FMT),
    ):
        if risk_stats.get(key) is not None:
            ws.append([label, risk_stats[key]])
            ws.cell(row=ws.max_row, column=2).number_format = fmt

    monthly = perf.get("monthly") or {}
    months = monthly.get("months") or []
    month_start = 0
    if months:
        _section_title(ws, f"Monthly Returns ({series})")
        month_start = ws.max_row + 2
        _write_table(
            ws,
            ["Month", "TWR", "Sessions"],
            [[m["month"], m.get("twr"), m.get("sessions")] for m in months],
            {2: _PCT_FMT},
        )
        years = {str(m["month"])[:4] for m in months}
        comp_label = "YTD Linked TWR" if len(years) == 1 else "Compounded Period TWR"
        if monthly.get("ytd_twr") is not None:
            ws.append([comp_label, monthly["ytd_twr"], sum(int(m.get("sessions") or 0) for m in months)])
            _format_row(ws, ws.max_row, {2: _PCT_FMT}, bold=True, cols=3)

    benchmarks = perf.get("benchmarks") or {}
    if benchmarks:
        _section_title(ws, f"Benchmark Comparison ({ccy})")
        _write_table(
            ws,
            ["Benchmark", "Active Return", "Beta", "Correlation", "Tracking Error", "Info Ratio", "Sessions"],
            [
                [
                    b_label,
                    b_stats.get("active_return"),
                    b_stats.get("beta"),
                    b_stats.get("correlation"),
                    b_stats.get("tracking_error"),
                    b_stats.get("information_ratio"),
                    b_stats.get("sessions"),
                ]
                for b_label, b_stats in benchmarks.items()
            ],
            {2: _PCT_FMT, 3: _RATIO_FMT, 4: _RATIO_FMT, 5: _PCT_FMT, 6: _RATIO_FMT},
        )

    if perf.get("broker_periods"):
        _section_title(ws, f"Broker-reported account returns ({ccy})")
        _write_table(
            ws,
            [
                "Account",
                "From",
                "Through",
                "Opening NAV",
                "Net funding",
                "P&L",
                "Closing NAV",
                "TWR",
                "Unavailable reason",
            ],
            [
                [
                    p.get(key)
                    for key in ("account", "start", "end", "opening", "funding", "pnl", "closing", "twr", "reason")
                ]
                for p in perf["broker_periods"]
            ],
            {4: _NUM_FMT, 5: _NUM_FMT, 6: _NUM_FMT, 7: _NUM_FMT, 8: _PCT_FMT},
        )

    mr = report.market_risk
    if mr is not None:
        _section_title(ws, "Market Risk (EWMA Filtered Historical Simulation)")
        ws.append(["Market Risk Status", str(mr.get("status", "Calculated"))])
        if mr.get("scope"):
            ws.append(["Scope", str(mr["scope"])])
        if mr.get("securities_coverage") is not None:
            ws.append(["Securities Coverage", mr["securities_coverage"]])
            ws.cell(row=ws.max_row, column=2).number_format = _PCT_FMT
        if mr.get("observations") is not None:
            ws.append(["Joint Observations", mr["observations"]])
        if mr.get("volatility_annual_nav") is not None:
            ws.append(["Annualised Portfolio Volatility (NAV)", mr["volatility_annual_nav"]])
            ws.cell(row=ws.max_row, column=2).number_format = _PCT_FMT
        if mr.get("backtest_status"):
            ws.append(["Walk-Forward Backtest", str(mr["backtest_status"])])

        metrics = sorted(
            mr.get("metrics") or [],
            key=lambda x: (str(x.get("method", "")), int(x.get("horizon_days", 0)), float(x.get("confidence", 0.0))),
        )
        if metrics:
            _write_table(
                ws,
                ["Method", "Horizon (D)", "Confidence", f"VaR ({ccy})", "VaR (% NAV)", f"ES ({ccy})", "ES (% NAV)"],
                [
                    [m["method"], m["horizon_days"], m["confidence"], m["var"], m["var_nav"], m["es"], m["es_nav"]]
                    for m in metrics
                ],
                {3: _PCT_FMT, 4: _NUM_FMT, 5: _PCT_FMT, 6: _NUM_FMT, 7: _PCT_FMT},
            )

        contribs = mr.get("contributions") or []
        if contribs:
            _section_title(ws, "Top Euler 97.5% 1D ES Risk Contributors")
            _write_table(
                ws,
                ["Factor", "Kind", f"ES ({ccy})", "ES (% NAV)"],
                [[c_row["name"], c_row["kind"], c_row["es"], c_row["es_nav"]] for c_row in contribs[:15]],
                {3: _NUM_FMT, 4: _PCT_FMT},
            )
    _autofit(ws)
    return month_start


def _write_concentration_and_income(wb: Workbook, report: PortfolioReport) -> None:
    if not (report.concentration or report.income_summary):
        return
    ccy = report.base_currency
    ws = wb.create_sheet("Concentration & Income")
    if report.concentration:
        c = report.concentration
        ws.append(["Concentration Metric", "Value"])
        _style_header(ws, 1, 2)
        for label, val, fmt in (
            ("Distinct Securities (ISIN)", c["securities_count"], _INT_FMT),
            ("Security HHI (Securities Basis)", c["security_hhi"], "0.0000"),
            ("Security Effective N", c["security_effective_n"], _RATIO_FMT),
            ("Top-5 Share of Securities", c["top5_share_of_securities"], _PCT_FMT),
            ("Top-10 Share of Securities", c["top10_share_of_securities"], _PCT_FMT),
            ("Top-5 Share of NAV", c["top5_share_of_nav"], _PCT_FMT),
            ("Top-10 Share of NAV", c["top10_share_of_nav"], _PCT_FMT),
            ("Classified Non-ETF Issuer Coverage", c["classified_issuer_coverage"], _PCT_FMT),
            ("Issuer HHI (Classified Non-ETF)", c["issuer_hhi"], "0.0000"),
            ("Issuer Effective N", c["issuer_effective_n"], _RATIO_FMT),
        ):
            if val is not None:
                ws.append([label, val])
                ws.cell(row=ws.max_row, column=2).number_format = fmt
    if report.income_summary:
        inc = report.income_summary
        if ws.max_row > 1:
            _section_title(ws, "Recorded Income Summary")
        ws.append(["Income Breakdown", f"Amount ({ccy})"])
        _style_header(ws, ws.max_row, 2)
        ws.append([f"Total Recorded ({inc['start_date']} to {inc['end_date']})", inc["total_base"]])
        _format_row(ws, ws.max_row, {2: _NUM_FMT}, bold=True, cols=2)
        for kind, amt in inc["by_kind"].items():
            ws.append([f"  Kind: {kind}", amt])
            ws.cell(row=ws.max_row, column=2).number_format = _NUM_FMT
        ws.append(["Scope", inc["scope_note"]])
    _autofit(ws)


def _write_bonds(wb: Workbook, report: PortfolioReport) -> None:
    if not (report.bond_analytics and report.bond_analytics.get("bonds")):
        return
    ccy = report.base_currency
    ws = wb.create_sheet("Bonds")
    bonds = report.bond_analytics["bonds"]
    has_ytw = any("ytw" in b for b in bonds)
    headers = [
        "Name",
        "ISIN",
        "CCY",
        "Nominal (Local)",
        f"Nominal ({ccy})",
        "Clean",
        "Dirty",
        "Current Yield (%)",
        "YTC (%)",
        "Yrs to Call",
        "Mod Dur",
    ]
    if has_ytw:
        headers.extend(["YTP (%)", "YTW (%)"])
    rows = []
    for b in bonds:
        row = [
            b["name"],
            b["isin"],
            b.get("ccy", ""),
            b["nominal"],
            b.get("nominal_base", b["nominal"]),
            b["clean"],
            b["dirty"],
            b["current_yield"],
            b["ytc"],
            b["yrs_to_call"],
            b["modified_duration"],
        ]
        if has_ytw:
            row.extend([b.get("ytp"), b.get("ytw")])
        rows.append(row)
    _write_table(ws, headers, rows, {col: _NUM_FMT for col in range(4, len(headers) + 1)})

    summary = report.bond_analytics.get("summary")
    if isinstance(summary, dict):
        ws.append([])
        ws.append(
            [
                "Portfolio Bond Summary",
                "",
                ccy,
                "",
                summary.get("total_nominal_base", summary.get("total_nominal")),
                "",
                "",
                summary.get("clean_mv_current_yield"),
                summary.get("dv01_weighted_ytc"),
                summary.get("dirty_mv_yrs_to_call"),
                summary.get("weighted_modified_duration"),
            ]
        )
        _format_row(
            ws, ws.max_row, {5: _NUM_FMT, 8: _NUM_FMT, 9: _NUM_FMT, 10: _NUM_FMT, 11: _NUM_FMT}, bold=True, cols=11
        )
    _autofit(ws)


def _write_credit_facilities(wb: Workbook, report: PortfolioReport) -> None:
    if not report.credit_facilities:
        return
    ccy = report.base_currency
    ws = wb.create_sheet("Credit Facilities")
    _write_table(
        ws,
        [
            "Account",
            "Name",
            "CCY",
            "Principal (Local)",
            f"Principal ({ccy})",
            f"Accrued ({ccy})",
            "Rate",
            "Maturity",
        ],
        [
            [
                f["account"],
                f["name"],
                f["ccy"],
                f["principal_local"],
                f["principal_base"],
                f["accrued_base"],
                f["rate"],
                f["maturity"] or "",
            ]
            for f in report.credit_facilities
        ],
        {4: _NUM_FMT, 5: _NUM_FMT, 6: _NUM_FMT, 7: _PCT_FMT},
    )
    _autofit(ws)


def _write_findings(wb: Workbook, report: PortfolioReport) -> None:
    if not report.findings:
        return
    ws = wb.create_sheet("Findings")
    _write_table(
        ws,
        ["Severity", "Code", "Account", "ISIN", "Source", "Message"],
        [
            [
                str(f_row.get("severity", "warning")),
                str(f_row.get("code", "")),
                str(f_row.get("account", "")),
                str(f_row.get("isin", "")),
                str(f_row.get("source", "")),
                str(f_row.get("message", "")),
            ]
            for f_row in report.findings
        ],
    )
    _autofit(ws)


def render_workbook(report: PortfolioReport, output_path: Path | str) -> Path:
    """Render a complete, modular Excel workbook strictly from `PortfolioReport`."""
    wb = Workbook()
    wb.active.title = "Summary"
    _write_accounts(wb, report)
    _write_holdings(wb, report)
    _write_allocation_and_fx(wb, report)
    month_start = _write_performance_and_risk(wb, report)
    write_summary(wb.active, report, wb["Performance & Risk"], month_start)
    _write_concentration_and_income(wb, report)
    _write_bonds(wb, report)
    _write_credit_facilities(wb, report)
    _write_findings(wb, report)

    # All report values are precomputed. Preserve imported labels literally,
    # including text that Excel would otherwise interpret as a formula or error.
    for sheet in wb:
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"

    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dest)
    return dest
