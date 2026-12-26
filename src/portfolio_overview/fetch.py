"""Opt-in network market-data fetcher (`portfolio-overview fetch`) and starter scaffolder (`init`).

`evaluate(book)` remains 100% pure and zero-network; all network IO is isolated in this module.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf
from eod_market_data import calendar as market_calendar
from eod_market_data import store as eod_store
from eod_market_data.providers import yfinance as eod_yf

from .loaders import load_book
from .valuation import deduplicate_broker_snapshots

DEFAULT_LOOKBACK_DAYS = 1100  # ~3 years so FHS VaR (>=80) and walk-forward backtest (>=140) work out of the box.

_STARTER_PORTFOLIO_YAML = """\
base_currency: USD
# valuation_date: "2026-06-05"   # Optional: defaults to latest completed reporting day in market-history.csv
anchor_date: "{anchor}"
display_timezone: UTC
fx_shock: 0.10
fx_materiality: 0.01
risk_free_rate: 0.03
# benchmarks:
#   S&P 500: SPY
# market_tickers:
#   US0378331005: AAPL
"""

_STARTER_LOTS_YAML = """\
lots:
  - account: MainBroker
    name: Vanguard S&P 500 ETF
    isin: US9229083632
    ticker: VOO
    ccy: USD
    asset_class: Equity ETF
    qty: 100
    avg_cost_local: 450.0
    country: United States
    sector: Broad Market
    issuer: Vanguard
"""

_STARTER_CASH_YAML = """\
cash:
  - account: MainBroker
    name: MainBroker USD Cash
    ccy: USD
    balance_local: 10000.0
"""


def init_portfolio(directory: Path | str, *, force: bool = False, empty: bool = False) -> Path:
    """Write configuration and, unless empty, starter holdings and cash."""
    root = Path(directory)
    starter = {} if empty else {"lots.yaml": _STARTER_LOTS_YAML, "cash.yaml": _STARTER_CASH_YAML}
    if not force:
        for name in ("portfolio.yaml", *starter):
            path = root / name
            if path.exists() or path.is_symlink():
                raise FileExistsError(f"{path} already exists (pass --force to overwrite)")
    if not empty and (root / "ibkr-flex").exists():
        raise ValueError("Use init --empty for a portfolio with IBKR Flex statements")
    root.mkdir(parents=True, exist_ok=True)
    today = market_calendar.completed_reporting_day(datetime.now(UTC))
    anchor = date(today.year - 1, 12, 31).isoformat()
    files = {"portfolio.yaml": _STARTER_PORTFOLIO_YAML.format(anchor=anchor), **starter}
    for name, content in files.items():
        with (root / name).open("w" if force else "x", encoding="utf-8") as handle:
            handle.write(content)
    return root


def _yf_quote_currency(yf_ticker: str) -> str | None:
    """Inspect Yahoo `fast_info.currency` to detect sub-unit quotes like GBp/GBX."""
    try:
        info = yf.Ticker(yf_ticker).fast_info
        raw = info.get("currency") if hasattr(info, "get") else getattr(info, "currency", None)
        return str(raw) if raw else None
    except Exception:
        return None


def _existing_bloomberg_map(existing: pd.DataFrame) -> dict[tuple[str, str, str], str]:
    """Preserve non-empty existing `Bloomberg` identifiers to avoid duplicate store keys."""
    out: dict[tuple[str, str, str], str] = {}
    if existing.empty or "Bloomberg" not in existing.columns:
        return out
    for _, row in existing.iterrows():
        bbg = str(row.get("Bloomberg") or "").strip()
        if not bbg or bbg.lower() == "nan":
            continue
        isin = str(row.get("ISIN") or "").strip()
        tkr = str(row.get("Ticker") or "").strip()
        ccy = str(row.get("Currency") or "").strip().upper()
        if isin:
            out[(isin, tkr, ccy)] = bbg
            out.setdefault((isin, "", ccy), bbg)
    return out


def _resolve_ticker_spec(
    isin: str,
    fallback_ticker: str,
    fallback_divisor: float,
    market_tickers: dict[str, Any],
) -> tuple[str, float]:
    spec = market_tickers.get(isin)
    if isinstance(spec, str):
        return spec.strip(), fallback_divisor
    if isinstance(spec, dict):
        tkr = str(spec.get("yf_ticker") or spec.get("ticker") or fallback_ticker).strip()
        div = float(spec.get("price_divisor", fallback_divisor))
        return tkr, div
    return fallback_ticker.strip(), fallback_divisor


def fetch_market_data(
    directory: Path | str,
    *,
    start: date | None = None,
    end: date | None = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
) -> dict[str, Any]:
    """Fetch daily EOD security prices and FX pairs into `<directory>/market-history.csv`.

    - Caps `end` at `eod_market_data.calendar.completed_reporting_day()` by default (no intraday bars).
    - Strips weekend bars (e.g. Yahoo Sunday FX rows).
    - Detects `GBp`/`GBX` quotes via Yahoo `fast_info.currency` and divides by 100 into `GBP`.
    - Always writes non-empty `Bloomberg` and exact `"Asset class": "FX"` for `fhs-market-risk` parity.
    - Refreshes the full lookback window per ticker (replacing prior `yfinance` rows for that ticker)
      so split-adjusted Yahoo series stay internally consistent without double-adjusting splits.
    """
    root = Path(directory)
    book = load_book(root)
    cfg = book.config
    base_ccy = cfg.base_currency.upper()

    end_date = end or cfg.valuation_date or market_calendar.completed_reporting_day(datetime.now(UTC))
    default_start = end_date - timedelta(days=max(lookback_days, 1))
    if cfg.anchor_date is not None and cfg.anchor_date < default_start:
        default_start = cfg.anchor_date
    start_date = start or default_start

    hist_path = root / "market-history.csv"
    existing = eod_store.read_history_df(hist_path)
    bbg_map = _existing_bloomberg_map(existing)

    warnings: list[str] = []
    qccy_cache: dict[str, str | None] = {}

    def _cached_qccy(tkr: str) -> str | None:
        if tkr not in qccy_cache:
            qccy_cache[tkr] = _yf_quote_currency(tkr)
        return qccy_cache[tkr]

    # 1. Collect security targets (manual lots + explicitly mapped broker positions + benchmarks).
    targets: dict[tuple[str, str, str], dict[str, Any]] = {}
    currencies: set[str] = {base_ccy}

    for lot in book.lots:
        if lot.sold_date is not None and lot.sold_date <= start_date:
            continue
        ccy = lot.ccy.upper()
        currencies.add(ccy)
        tkr, divisor = _resolve_ticker_spec(lot.isin, lot.ticker, lot.price_divisor, cfg.market_tickers)
        if not tkr:
            warnings.append(f"Skipped {lot.name} ({lot.isin}): no ticker or market_tickers mapping")
            continue
        targets[(lot.isin, tkr, ccy)] = {
            "isin": lot.isin,
            "ticker": tkr,
            "name": lot.name,
            "asset_class": lot.asset_class,
            "ccy": ccy,
            "price_divisor": divisor,
        }

    for snap in deduplicate_broker_snapshots(book.broker_snapshots, end_date):
        for bp in snap.get("positions") or []:
            ccy = str(bp.get("ccy") or base_ccy).upper()
            currencies.add(ccy)
            isin = str(bp.get("isin") or bp.get("symbol") or "")
            if isin in cfg.market_tickers:
                tkr, divisor = _resolve_ticker_spec(isin, "", 1.0, cfg.market_tickers)
                if tkr:
                    asset_cls = (
                        "Bond" if bp.get("asset") == "BOND" else ("Future" if bp.get("asset") == "FUT" else "Equity")
                    )
                    targets[(isin, tkr, ccy)] = {
                        "isin": isin,
                        "ticker": tkr,
                        "name": str(bp.get("name") or bp.get("symbol") or isin),
                        "asset_class": asset_cls,
                        "ccy": ccy,
                        "price_divisor": divisor,
                    }
            elif isin:
                warnings.append(
                    f"Skipped broker position {bp.get('name') or isin} ({isin}): "
                    "add explicit portfolio.yaml market_tickers mapping to fetch Yahoo history"
                )
        raw_cash = snap.get("cash") or {}
        if isinstance(raw_cash, dict):
            currencies.update(str(k).upper() for k in raw_cash)
        else:
            currencies.update(str(item["ccy"]).upper() for item in raw_cash)

    for c in book.cash:
        currencies.add(c.ccy.upper())
    for f in book.credit_facilities:
        currencies.add(f.ccy.upper())

    for label, key in cfg.benchmarks.items():
        if any(t["isin"] == key or t["ticker"] == key for t in targets.values()):
            continue
        tkr, divisor = _resolve_ticker_spec(key, key, 1.0, cfg.market_tickers)
        q_ccy = (_cached_qccy(tkr) or base_ccy).upper()
        if q_ccy in ("GBP", "GBX"):
            q_ccy = "GBP"
        currencies.add(q_ccy)
        targets[(key, tkr, q_ccy)] = {
            "isin": key,
            "ticker": tkr,
            "name": label,
            "asset_class": "Benchmark",
            "ccy": q_ccy,
            "price_divisor": divisor,
        }

    # 2. Fetch security histories.
    new_rows: list[dict[str, Any]] = []
    refreshed_keys: set[tuple[str, str]] = set()
    fetched_securities = 0

    for (isin, tkr, ccy), meta in sorted(targets.items()):
        divisor = float(meta["price_divisor"])
        raw_qccy = _cached_qccy(tkr)
        if raw_qccy in ("GBp", "GBX") and abs(divisor - 1.0) < 1e-12:
            divisor = 100.0
            warnings.append(f"Auto-scaled {tkr} ({isin}) from {raw_qccy} to GBP (÷ 100)")
        elif raw_qccy and raw_qccy.upper() != ccy and raw_qccy not in ("GBp", "GBX"):
            warnings.append(f"Currency mismatch for {tkr} ({isin}): Yahoo reports {raw_qccy}, lot expects {ccy}")

        df = eod_yf.fetch_prices(tkr, start_date, end_date)
        if df.empty:
            warnings.append(f"No Yahoo prices returned for {tkr} ({isin}) in {start_date}..{end_date}")
            continue
        bbg = bbg_map.get((isin, tkr, ccy)) or bbg_map.get((isin, "", ccy)) or tkr
        refreshed_keys.add((isin, bbg))
        fetched_securities += 1
        for d, row in df.iterrows():
            if not isinstance(d, date) or d.weekday() >= 5 or d > end_date:
                continue
            px = float(row["Close"])
            if not math.isfinite(px) or px <= 0:
                continue
            vol = float(row["Volume"]) if "Volume" in row and pd.notna(row["Volume"]) else 0.0
            new_rows.append(
                {
                    "Date": d,
                    "ISIN": isin,
                    "Ticker": tkr,
                    "Bloomberg": bbg,
                    "Name": meta["name"],
                    "Asset class": meta["asset_class"],
                    "Currency": ccy,
                    "Close local": px / divisor,
                    "Volume": vol,
                    "Source": "yfinance",
                    "Price basis": "yfinance close",
                }
            )

    # 3. Fetch FX pairs ({BASE}{CCY}=X = units of CCY per 1 BASE, matching eod-market-data & fhs-market-risk).
    fetched_fx = 0
    for ccy in sorted(currencies):
        if ccy == base_ccy:
            continue
        pair = f"{base_ccy}{ccy}=X"
        fx_isin = f"FX:{pair}"
        bbg = f"{base_ccy}{ccy}"
        series = eod_yf.fetch_fx(pair, start_date, end_date)
        if series.empty:
            warnings.append(f"No Yahoo FX returned for {pair} in {start_date}..{end_date}")
            continue
        refreshed_keys.add((fx_isin, bbg))
        fetched_fx += 1
        for d, val in series.items():
            if not isinstance(d, date) or d.weekday() >= 5 or d > end_date:
                continue
            rate = float(val)
            if not math.isfinite(rate) or rate <= 0:
                continue
            new_rows.append(
                {
                    "Date": d,
                    "ISIN": fx_isin,
                    "Ticker": pair,
                    "Bloomberg": bbg,
                    "Name": f"{base_ccy}/{ccy} FX",
                    "Asset class": "FX",
                    "Currency": ccy,
                    "Close local": rate,
                    "Volume": 0.0,
                    "Source": "yfinance",
                    "Price basis": "yfinance fx",
                }
            )

    # 4. Replace prior `yfinance` rows for refreshed (ISIN, Bloomberg) series while preserving non-yfinance rows.
    if new_rows:
        if not existing.empty:
            src_col = (
                existing["Source"].astype(str) if "Source" in existing.columns else pd.Series("", index=existing.index)
            )
            isin_col = (
                existing["ISIN"].astype(str) if "ISIN" in existing.columns else pd.Series("", index=existing.index)
            )
            bbg_col = (
                existing["Bloomberg"].fillna("").astype(str)
                if "Bloomberg" in existing.columns
                else pd.Series("", index=existing.index)
            )
            drop_mask = pd.Series(
                [
                    (s.startswith("yfinance") and (i, b) in refreshed_keys)
                    for s, i, b in zip(src_col, isin_col, bbg_col, strict=True)
                ],
                index=existing.index,
            )
            kept = existing[~drop_mask].copy()
            combined = pd.concat([kept, pd.DataFrame(new_rows)], ignore_index=True)
        else:
            combined = pd.DataFrame(new_rows)
        total_rows = eod_store.write_history_df(combined, hist_path)
    else:
        total_rows = len(existing)

    return {
        "history_path": str(hist_path),
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "fetched_securities": fetched_securities,
        "fetched_fx": fetched_fx,
        "written_rows": len(new_rows),
        "total_rows": total_rows,
        "warnings": warnings,
    }
