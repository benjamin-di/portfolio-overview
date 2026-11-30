"""Modular, data-driven Excel workbook renderer over `PortfolioReport`."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .schema import PortfolioReport

_HDR_FILL = PatternFill(start_color="1F3864", end_color="1F3864", fill_type="solid")
_HDR_FONT = Font(color="FFFFFF", bold=True, size=10)
_TITLE_FONT = Font(color="1F3864", bold=True, size=14)
_SUBTITLE_FONT = Font(color="1F3864", bold=True, size=11)
_BOLD_FONT = Font(bold=True, size=10)


def _style_header(ws, row_idx: int, col_count: int) -> None:
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = _HDR_FILL
        cell.font = _HDR_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _autofit(ws) -> None:
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 3, 10), 48)


def _section_title(ws, title: str) -> None:
    ws.append([])
    ws.append([title])
    ws.cell(row=ws.max_row, column=1).font = _SUBTITLE_FONT


def render_workbook(report: PortfolioReport, output_path: Path | str) -> Path:
    """Render a complete, modular Excel workbook strictly from `PortfolioReport`."""
    wb = Workbook()
    ccy = report.base_currency
    num_fmt = "#,##0.00;(#,##0.00);0.00"
    pct_fmt = "0.00%"
    ratio_fmt = "0.00"

    # 1. Summary tab (B5 is always Net Asset Value)
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = f"Portfolio Overview ({ccy})"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = f"Valuation Date: {report.valuation_date}  |  Anchor: {report.anchor_date}"
    kpis: list[tuple[str, object, str]] = [
        ("Net Asset Value (NAV)", report.nav, num_fmt),
        ("Gross Assets", report.gross_assets, num_fmt),
        ("Total Debt", report.total_debt, num_fmt),
        ("Accounts", len(report.accounts), "#,##0"),
        ("Positions", len(report.positions), "#,##0"),
    ]
    mwr = report.performance.get("mwr") or {}
    if mwr.get("period") is not None:
        kpis.append(("Total-Portfolio MWR (Period)", mwr["period"], pct_fmt))
    if mwr.get("annual_xirr") is not None:
        kpis.append(("Total-Portfolio XIRR (Annualised)", mwr["annual_xirr"], pct_fmt))
    twr_val = (report.performance.get("period_twr") or {}).get("twr")
    if twr_val is not None:
        src = report.performance.get("series_source", "provided")
        twr_label = (
            "Securities-Sleeve Linked TWR (Derived)"
            if src == "derived_manual_securities_sleeve"
            else "Period Linked TWR"
        )
        kpis.append((twr_label, twr_val, pct_fmt))
    if report.findings:
        kpis.append(("Data Quality Findings", len(report.findings), "#,##0"))

    ws.append([])
    ws.append(["Metric", f"Value ({ccy})"])
    _style_header(ws, 4, 2)
    for label, val, fmt in kpis:
        ws.append([label, val])
        ws.cell(row=ws.max_row, column=2).number_format = fmt
    _autofit(ws)

    # 2. Accounts tab
    ws_acct = wb.create_sheet("Accounts")
    ws_acct.append(
        [
            "Account",
            f"Securities ({ccy})",
            f"Cash ({ccy})",
            f"Accruals ({ccy})",
            f"Debt ({ccy})",
            f"NAV ({ccy})",
            "Weight",
            "Accounting Dates",
        ]
    )
    _style_header(ws_acct, 1, 8)
    for a in report.accounts:
        ws_acct.append(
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
        )
        for col in range(2, 7):
            ws_acct.cell(row=ws_acct.max_row, column=col).number_format = num_fmt
        ws_acct.cell(row=ws_acct.max_row, column=7).number_format = pct_fmt
    ws_acct.append(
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
    for col in range(1, 8):
        ws_acct.cell(row=ws_acct.max_row, column=col).font = _BOLD_FONT
    for col in range(2, 7):
        ws_acct.cell(row=ws_acct.max_row, column=col).number_format = num_fmt
    ws_acct.cell(row=ws_acct.max_row, column=7).number_format = pct_fmt
    _autofit(ws_acct)

    # 3. Holdings tab
    ws_pos = wb.create_sheet("Holdings")
    ws_pos.append(
        [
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
    )
    _style_header(ws_pos, 1, 14)
    for p in sorted(report.positions, key=lambda x: (-x.mv_base, x.account, x.name)):
        ws_pos.append(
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
        )
        for col in (8, 9, 10, 11, 12, 13):
            ws_pos.cell(row=ws_pos.max_row, column=col).number_format = num_fmt
    _autofit(ws_pos)

    # 4. Allocation & FX tab (100% NAV reconciliation + FX shocks)
    ws_alloc = wb.create_sheet("Allocation & FX")
    ws_alloc.append(["NAV Component", f"Value ({ccy})", "Weight of NAV"])
    _style_header(ws_alloc, 1, 3)
    alloc_rows = report.allocation_by_nav or report.allocation_by_exposure
    for label, val in alloc_rows.items():
        ws_alloc.append([label, val, (val / report.nav) if report.nav > 0 else None])
        ws_alloc.cell(row=ws_alloc.max_row, column=2).number_format = num_fmt
        ws_alloc.cell(row=ws_alloc.max_row, column=3).number_format = pct_fmt
    ws_alloc.append(["Total NAV", sum(alloc_rows.values()), 1.0 if report.nav > 0 else None])
    for col in range(1, 4):
        ws_alloc.cell(row=ws_alloc.max_row, column=col).font = _BOLD_FONT
    ws_alloc.cell(row=ws_alloc.max_row, column=2).number_format = num_fmt
    ws_alloc.cell(row=ws_alloc.max_row, column=3).number_format = pct_fmt

    if report.currency_sensitivity and report.currency_sensitivity.get("rows"):
        shock_pct = float(report.currency_sensitivity.get("shock", 0.10)) * 100.0
        _section_title(ws_alloc, f"Economic Currency Exposure & ±{shock_pct:.0f}% FX Shocks")
        hdr_row = ws_alloc.max_row + 1
        ws_alloc.append(
            [
                "Currency",
                f"Assets ({ccy})",
                f"Liabilities ({ccy})",
                f"Net ({ccy})",
                "Weight",
                f"+{shock_pct:.0f}% FX ({ccy})",
                f"-{shock_pct:.0f}% FX ({ccy})",
            ]
        )
        _style_header(ws_alloc, hdr_row, 7)
        for r in report.currency_sensitivity["rows"]:
            up_val = r.get("shock_up", r.get("up"))
            dn_val = r.get("shock_down", r.get("down"))
            ws_alloc.append([r["ccy"], r["assets"], r["liabilities"], r["net"], r["weight"], up_val, dn_val])
            for col in (2, 3, 4, 6, 7):
                ws_alloc.cell(row=ws_alloc.max_row, column=col).number_format = num_fmt
            ws_alloc.cell(row=ws_alloc.max_row, column=5).number_format = pct_fmt
    _autofit(ws_alloc)

    # 5. Performance & Risk tab (complete surface of evaluate() outputs)
    ws_pr = wb.create_sheet("Performance & Risk")
    ws_pr.append(["Metric", "Value"])
    _style_header(ws_pr, 1, 2)
    perf = report.performance
    ws_pr.append(["Series Source", str(perf.get("series_source", "provided"))])
    if perf.get("coverage_pct") is not None:
        ws_pr.append(["Sleeve Coverage", perf["coverage_pct"]])
        ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
    ws_pr.append(["Daily Performance Sessions", perf.get("daily_sessions", 0)])

    period_twr = perf.get("period_twr") or {}
    if period_twr.get("twr") is not None:
        ws_pr.append(["Period Linked TWR", period_twr["twr"]])
        ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
    if mwr.get("period") is not None:
        ws_pr.append(["MWR (Period)", mwr["period"]])
        ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
    if mwr.get("annual_xirr") is not None:
        ws_pr.append(["MWR (Annualised XIRR)", mwr["annual_xirr"]])
        ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
    md = perf.get("modified_dietz") or {}
    if md.get("value") is not None:
        ws_pr.append(["Modified Dietz", md["value"]])
        ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt

    risk_stats = perf.get("risk") or {}
    for label, key, fmt in (
        ("Annualised TWR", "annualised_twr", pct_fmt),
        ("Annualised Volatility (Arithmetic)", "annualised_volatility", pct_fmt),
        ("Annualised Volatility (Log)", "annualised_log_volatility", pct_fmt),
        ("Downside Semi-Deviation", "downside_semi_deviation", pct_fmt),
        ("Max Drawdown", "max_drawdown", pct_fmt),
        ("Max Drawdown Duration (Days)", "max_drawdown_duration_days", "#,##0"),
        ("Longest Recovery (Days)", "longest_recovery_days", "#,##0"),
        ("Sharpe Ratio", "sharpe_ratio", ratio_fmt),
        ("Sortino Ratio", "sortino_ratio", ratio_fmt),
        ("Calmar Ratio", "calmar_ratio", ratio_fmt),
    ):
        if risk_stats.get(key) is not None:
            ws_pr.append([label, risk_stats[key]])
            ws_pr.cell(row=ws_pr.max_row, column=2).number_format = fmt

    # Monthly returns sub-table (accurate period label across single or multiple calendar years)
    monthly = perf.get("monthly") or {}
    months = monthly.get("months") or []
    if months:
        _section_title(ws_pr, "Monthly Returns")
        hdr_row = ws_pr.max_row + 1
        ws_pr.append(["Month", "TWR", "Sessions"])
        _style_header(ws_pr, hdr_row, 3)
        for m in months:
            ws_pr.append([m["month"], m.get("twr"), m.get("sessions")])
            if m.get("twr") is not None:
                ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
        years = {str(m["month"])[:4] for m in months}
        comp_label = "YTD Linked TWR" if len(years) == 1 else "Compounded Period TWR"
        if monthly.get("ytd_twr") is not None:
            ws_pr.append([comp_label, monthly["ytd_twr"], sum(int(m.get("sessions") or 0) for m in months)])
            for col in range(1, 4):
                ws_pr.cell(row=ws_pr.max_row, column=col).font = _BOLD_FONT
            ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt

    # Benchmarks sub-table
    benchmarks = perf.get("benchmarks") or {}
    if benchmarks:
        _section_title(ws_pr, f"Benchmark Comparison ({ccy})")
        hdr_row = ws_pr.max_row + 1
        ws_pr.append(["Benchmark", "Active Return", "Beta", "Correlation", "Tracking Error", "Info Ratio", "Sessions"])
        _style_header(ws_pr, hdr_row, 7)
        for b_label, b_stats in benchmarks.items():
            ws_pr.append(
                [
                    b_label,
                    b_stats.get("active_return"),
                    b_stats.get("beta"),
                    b_stats.get("correlation"),
                    b_stats.get("tracking_error"),
                    b_stats.get("information_ratio"),
                    b_stats.get("sessions"),
                ]
            )
            for col in (2, 5):
                if ws_pr.cell(row=ws_pr.max_row, column=col).value is not None:
                    ws_pr.cell(row=ws_pr.max_row, column=col).number_format = pct_fmt
            for col in (3, 4, 6):
                if ws_pr.cell(row=ws_pr.max_row, column=col).value is not None:
                    ws_pr.cell(row=ws_pr.max_row, column=col).number_format = ratio_fmt

    # Market Risk (EWMA FHS VaR/ES + Euler contributions + Backtest)
    mr = report.market_risk
    if mr is not None:
        _section_title(ws_pr, "Market Risk (EWMA Filtered Historical Simulation)")
        ws_pr.append(["Market Risk Status", str(mr.get("status", "Calculated"))])
        if mr.get("scope"):
            ws_pr.append(["Scope", str(mr["scope"])])
        if mr.get("securities_coverage") is not None:
            ws_pr.append(["Securities Coverage", mr["securities_coverage"]])
            ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
        if mr.get("observations") is not None:
            ws_pr.append(["Joint Observations", mr["observations"]])
        if mr.get("volatility_annual_nav") is not None:
            ws_pr.append(["Annualised Portfolio Volatility (NAV)", mr["volatility_annual_nav"]])
            ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
        if mr.get("backtest_status"):
            ws_pr.append(["Walk-Forward Backtest", str(mr["backtest_status"])])

        metrics = sorted(
            mr.get("metrics") or [],
            key=lambda x: (str(x.get("method", "")), int(x.get("horizon_days", 0)), float(x.get("confidence", 0.0))),
        )
        if metrics:
            hdr_row = ws_pr.max_row + 1
            ws_pr.append(
                ["Method", "Horizon (D)", "Confidence", f"VaR ({ccy})", "VaR (% NAV)", f"ES ({ccy})", "ES (% NAV)"]
            )
            _style_header(ws_pr, hdr_row, 7)
            for m in metrics:
                ws_pr.append(
                    [
                        m["method"],
                        m["horizon_days"],
                        m["confidence"],
                        m["var"],
                        m["var_nav"],
                        m["es"],
                        m["es_nav"],
                    ]
                )
                ws_pr.cell(row=ws_pr.max_row, column=3).number_format = pct_fmt
                ws_pr.cell(row=ws_pr.max_row, column=4).number_format = num_fmt
                ws_pr.cell(row=ws_pr.max_row, column=5).number_format = pct_fmt
                ws_pr.cell(row=ws_pr.max_row, column=6).number_format = num_fmt
                ws_pr.cell(row=ws_pr.max_row, column=7).number_format = pct_fmt

        contribs = mr.get("contributions") or []
        if contribs:
            _section_title(ws_pr, "Top Euler 97.5% 1D ES Risk Contributors")
            hdr_row = ws_pr.max_row + 1
            ws_pr.append(["Factor", "Kind", f"ES ({ccy})", "ES (% NAV)"])
            _style_header(ws_pr, hdr_row, 4)
            for c_row in contribs[:15]:
                ws_pr.append([c_row["name"], c_row["kind"], c_row["es"], c_row["es_nav"]])
                ws_pr.cell(row=ws_pr.max_row, column=3).number_format = num_fmt
                ws_pr.cell(row=ws_pr.max_row, column=4).number_format = pct_fmt
    _autofit(ws_pr)

    # 6. Conditional Concentration & Income tab
    if report.concentration or report.income_summary:
        ws_ci = wb.create_sheet("Concentration & Income")
        if report.concentration:
            c = report.concentration
            ws_ci.append(["Concentration Metric", "Value"])
            _style_header(ws_ci, 1, 2)
            for label, val, fmt in (
                ("Distinct Securities (ISIN)", c["securities_count"], "#,##0"),
                ("Security HHI (Securities Basis)", c["security_hhi"], "0.0000"),
                ("Security Effective N", c["security_effective_n"], ratio_fmt),
                ("Top-5 Share of Securities", c["top5_share_of_securities"], pct_fmt),
                ("Top-10 Share of Securities", c["top10_share_of_securities"], pct_fmt),
                ("Top-5 Share of NAV", c["top5_share_of_nav"], pct_fmt),
                ("Top-10 Share of NAV", c["top10_share_of_nav"], pct_fmt),
                ("Classified Non-ETF Issuer Coverage", c["classified_issuer_coverage"], pct_fmt),
                ("Issuer HHI (Classified Non-ETF)", c["issuer_hhi"], "0.0000"),
                ("Issuer Effective N", c["issuer_effective_n"], ratio_fmt),
            ):
                if val is not None:
                    ws_ci.append([label, val])
                    ws_ci.cell(row=ws_ci.max_row, column=2).number_format = fmt
        if report.income_summary:
            inc = report.income_summary
            if ws_ci.max_row > 1:
                _section_title(ws_ci, "Recorded Income Summary")
            hdr_row = ws_ci.max_row + (1 if ws_ci.max_row > 1 else 0)
            ws_ci.append(["Income Breakdown", f"Amount ({ccy})"])
            _style_header(ws_ci, hdr_row if hdr_row > 0 else 1, 2)
            ws_ci.append([f"Total Recorded ({inc['start_date']} to {inc['end_date']})", inc["total_base"]])
            ws_ci.cell(row=ws_ci.max_row, column=1).font = _BOLD_FONT
            ws_ci.cell(row=ws_ci.max_row, column=2).font = _BOLD_FONT
            ws_ci.cell(row=ws_ci.max_row, column=2).number_format = num_fmt
            for kind, amt in inc["by_kind"].items():
                ws_ci.append([f"  Kind: {kind}", amt])
                ws_ci.cell(row=ws_ci.max_row, column=2).number_format = num_fmt
            ws_ci.append(["Scope", inc["scope_note"]])
        _autofit(ws_ci)

    # 7. Conditional Bonds tab
    if report.bond_analytics and report.bond_analytics.get("bonds"):
        ws_b = wb.create_sheet("Bonds")
        has_ytw = any("ytw" in b for b in report.bond_analytics["bonds"])
        headers = [
            "Name",
            "ISIN",
            "Nominal",
            "Clean",
            "Dirty",
            "Current Yield (%)",
            "YTC (%)",
            "Yrs to Call",
            "Mod Dur",
        ]
        if has_ytw:
            headers.extend(["YTP (%)", "YTW (%)"])
        ws_b.append(headers)
        _style_header(ws_b, 1, len(headers))
        for b in report.bond_analytics["bonds"]:
            row = [
                b["name"],
                b["isin"],
                b["nominal"],
                b["clean"],
                b["dirty"],
                b["current_yield"],
                b["ytc"],
                b["yrs_to_call"],
                b["modified_duration"],
            ]
            if has_ytw:
                row.extend([b.get("ytp"), b.get("ytw")])
            ws_b.append(row)
            for col in range(3, len(headers) + 1):
                if ws_b.cell(row=ws_b.max_row, column=col).value is not None:
                    ws_b.cell(row=ws_b.max_row, column=col).number_format = num_fmt
        summary = report.bond_analytics.get("summary")
        if isinstance(summary, dict):
            ws_b.append([])
            ws_b.append(
                [
                    "Portfolio Bond Summary",
                    "",
                    summary.get("total_nominal"),
                    "",
                    "",
                    summary.get("clean_mv_current_yield"),
                    summary.get("dv01_weighted_ytc"),
                    "",
                    summary.get("weighted_modified_duration"),
                ]
            )
            for col in range(1, 10):
                ws_b.cell(row=ws_b.max_row, column=col).font = _BOLD_FONT
            for col in (3, 6, 7, 9):
                if ws_b.cell(row=ws_b.max_row, column=col).value is not None:
                    ws_b.cell(row=ws_b.max_row, column=col).number_format = num_fmt
        _autofit(ws_b)

    # 8. Conditional Credit Facilities tab
    if report.credit_facilities:
        ws_cf = wb.create_sheet("Credit Facilities")
        ws_cf.append(
            [
                "Account",
                "Name",
                "CCY",
                "Principal (Local)",
                f"Principal ({ccy})",
                f"Accrued ({ccy})",
                "Rate",
                "Maturity",
            ]
        )
        _style_header(ws_cf, 1, 8)
        for f in report.credit_facilities:
            ws_cf.append(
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
            )
            for col in (4, 5, 6):
                ws_cf.cell(row=ws_cf.max_row, column=col).number_format = num_fmt
            if f["rate"] is not None:
                ws_cf.cell(row=ws_cf.max_row, column=7).number_format = pct_fmt
        _autofit(ws_cf)

    # 9. Conditional Data Quality / Findings tab
    if report.findings:
        ws_f = wb.create_sheet("Findings")
        ws_f.append(["Code", "Account", "ISIN", "Source", "Message"])
        _style_header(ws_f, 1, 5)
        for f_row in report.findings:
            ws_f.append(
                [
                    str(f_row.get("code", "")),
                    str(f_row.get("account", "")),
                    str(f_row.get("isin", "")),
                    str(f_row.get("source", "")),
                    str(f_row.get("message", "")),
                ]
            )
        _autofit(ws_f)

    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dest)
    return dest
