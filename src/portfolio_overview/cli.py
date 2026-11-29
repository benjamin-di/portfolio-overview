"""CLI for `portfolio-overview` (`validate` and `build`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .engine import evaluate
from .loaders import load_book
from .workbook import render_workbook


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="portfolio-overview", description="Multi-custodian portfolio overview CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Load and validate a portfolio directory")
    p_val.add_argument("directory", type=Path, help="Path to portfolio data directory")

    p_build = sub.add_parser("build", help="Evaluate portfolio and write JSON report + Excel workbook")
    p_build.add_argument("directory", type=Path, help="Path to portfolio data directory")
    p_build.add_argument("--out", type=Path, default=Path("out"), help="Output directory (default: ./out)")

    args = parser.parse_args(argv)
    book = load_book(args.directory)
    report = evaluate(book)

    if args.command == "validate":
        print(
            f"OK: {report.valuation_date} | NAV {report.base_currency} {report.nav:,.2f} "
            f"| {len(report.accounts)} accounts | {len(report.positions)} positions "
            f"| {len(report.findings)} findings"
        )
        return 0

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "portfolio-report.json"
    xlsx_path = out_dir / f"portfolio-overview-{report.valuation_date}.xlsx"
    json_path.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
    render_workbook(report, xlsx_path)
    print(f"Wrote {json_path}")
    print(f"Wrote {xlsx_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
