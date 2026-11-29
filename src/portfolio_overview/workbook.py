"""Modular, data-driven Excel workbook renderer over `PortfolioReport`."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .schema import PortfolioReport

_HDR_FILL = PatternFill(start_color="1F3864", end_color="1F3864", fill_type="solid")
_HDR_FONT = Font(color="FFFFFF", bold=True, size=10)
_TITLE_FONT = Font(color="1F3864", bold=True, size=14)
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
        ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 3, 10), 42)


def render_workbook(report: PortfolioReport, output_path: Path | str) -> Path:
    """Render a clean, modular Excel workbook strictly from `PortfolioReport`."""
    wb = Workbook()
    ccy = report.base_currency
    num_fmt = "#,##0.00;(#,##0.00);0.00"
    pct_fmt = "0.00%"

    # 1. Summary tab
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = f"Portfolio Overview ({ccy})"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = f"Valuation Date: {report.valuation_date}  |  Anchor: {report.anchor_date}"
    kpis = [
        ("Net Asset Value (NAV)", report.nav, num_fmt),
        ("Gross Assets", report.gross_assets, num_fmt),
        ("Total Debt", report.total_debt, num_fmt),
        ("Accounts", len(report.accounts), "#,##0"),
        ("Positions", len(report.positions), "#,##0"),
    ]
    twr_val = (report.performance.get("period_twr") or {}).get("twr")
    if twr_val is not None:
        kpis.append(("Period Linked TWR", twr_val, pct_fmt))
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

    # 4. Allocation & FX tab (100% NAV reconciliation)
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
        ws_alloc.append([])
        hdr_row = ws_alloc.max_row + 1
        ws_alloc.append(["Currency", f"Assets ({ccy})", f"Liabilities ({ccy})", f"Net ({ccy})", "Weight"])
        _style_header(ws_alloc, hdr_row, 5)
        for r in report.currency_sensitivity["rows"]:
            ws_alloc.append([r["ccy"], r["assets"], r["liabilities"], r["net"], r["weight"]])
            for col in (2, 3, 4):
                ws_alloc.cell(row=ws_alloc.max_row, column=col).number_format = num_fmt
            ws_alloc.cell(row=ws_alloc.max_row, column=5).number_format = pct_fmt
    _autofit(ws_alloc)

    # 5. Performance & Risk tab
    ws_pr = wb.create_sheet("Performance & Risk")
    ws_pr.append(["Metric", "Value"])
    _style_header(ws_pr, 1, 2)
    ws_pr.append(["Daily Performance Sessions", report.performance.get("daily_sessions", 0)])
    period_twr = report.performance.get("period_twr") or {}
    if period_twr.get("twr") is not None:
        ws_pr.append(["Period Linked TWR", period_twr["twr"]])
        ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
    risk_stats = report.performance.get("risk") or {}
    if risk_stats.get("annualised_volatility") is not None:
        ws_pr.append(["Annualised Volatility", risk_stats["annualised_volatility"]])
        ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
    if risk_stats.get("max_drawdown") is not None:
        ws_pr.append(["Max Drawdown", risk_stats["max_drawdown"]])
        ws_pr.cell(row=ws_pr.max_row, column=2).number_format = pct_fmt
    if report.market_risk is not None:
        ws_pr.append(["Market Risk Status", str(report.market_risk.get("status", "Calculated"))])
    _autofit(ws_pr)

    # 6. Conditional Bonds tab
    if report.bond_analytics and report.bond_analytics.get("bonds"):
        ws_b = wb.create_sheet("Bonds")
        ws_b.append(
            ["Name", "ISIN", "Nominal", "Clean", "Dirty", "Current Yield (%)", "YTC (%)", "Yrs to Call", "Mod Dur"]
        )
        _style_header(ws_b, 1, 9)
        for b in report.bond_analytics["bonds"]:
            ws_b.append(
                [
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
            )
            for col in range(3, 10):
                ws_b.cell(row=ws_b.max_row, column=col).number_format = num_fmt
        _autofit(ws_b)

    # 7. Conditional Credit Facilities tab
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

    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dest)
    return dest
