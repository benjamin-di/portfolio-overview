"""CLI for `portfolio-overview` (`init`, `fetch`, `validate`, and `build`)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .engine import evaluate
from .fetch import DEFAULT_LOOKBACK_DAYS, fetch_market_data, init_portfolio
from .loaders import load_book
from .workbook import render_workbook


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="portfolio-overview", description="Multi-custodian portfolio overview CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Scaffold a starter portfolio directory")
    p_init.add_argument("directory", type=Path, help="Target portfolio directory to create")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing portfolio.yaml")

    p_fetch = sub.add_parser("fetch", help="Fetch EOD security prices & FX pairs into market-history.csv (Yahoo)")
    p_fetch.add_argument("directory", type=Path, help="Path to portfolio data directory")
    p_fetch.add_argument("--start", default=None, help="Start date YYYY-MM-DD (default: ~3Y lookback or anchor_date)")
    p_fetch.add_argument("--end", default=None, help="End date YYYY-MM-DD (default: latest completed reporting day)")
    p_fetch.add_argument(
        "--lookback-days",
        type=int,
        default=DEFAULT_LOOKBACK_DAYS,
        help=f"Default lookback calendar days (default: {DEFAULT_LOOKBACK_DAYS})",
    )

    p_val = sub.add_parser("validate", help="Load and validate a portfolio directory")
    p_val.add_argument("directory", type=Path, help="Path to portfolio data directory")

    p_build = sub.add_parser("build", help="Evaluate portfolio and write JSON report + Excel workbook")
    p_build.add_argument("directory", type=Path, help="Path to portfolio data directory")
    p_build.add_argument("--out", type=Path, default=Path("out"), help="Output directory (default: ./out)")

    args = parser.parse_args(argv)

    if args.command == "init":
        root = init_portfolio(args.directory, force=args.force)
        print(f"Initialized starter portfolio in {root}")
        print(f"Next: portfolio-overview fetch {root} && portfolio-overview build {root} --out ./out")
        return 0

    if args.command == "fetch":
        res = fetch_market_data(
            args.directory,
            start=date.fromisoformat(args.start) if args.start else None,
            end=date.fromisoformat(args.end) if args.end else None,
            lookback_days=args.lookback_days,
        )
        print(
            f"Fetched {res['fetched_securities']} security + {res['fetched_fx']} FX series "
            f"({res['start']}..{res['end']}) -> {res['history_path']} ({res['total_rows']} total rows)"
        )
        for w in res["warnings"]:
            print(f"  warning: {w}", file=sys.stderr)
        return 0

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
