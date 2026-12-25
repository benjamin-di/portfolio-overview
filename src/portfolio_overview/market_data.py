"""Pre-indexed, date-normalized market history query layer (`MarketHistory`).

Centralizes Date coercion, listing disambiguation, O(log N) FX lookup, and
`fhs-market-risk` FX pair normalization so `valuation`, `performance`, and `risk`
never duplicate DataFrame filtering or scan full history per day.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import date
from typing import Any

import pandas as pd


def _coerce_date(val: Any) -> date | None:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    if isinstance(val, date) and not hasattr(val, "hour"):
        return val
    try:
        ts = pd.Timestamp(val)
        return None if pd.isna(ts) else ts.date()
    except (TypeError, ValueError):
        return None


def _parse_fx_pair(isin: str, ticker: str) -> tuple[str, str] | None:
    """Extract `(lhs, rhs)` currency codes from `FX:LHS/RHS`, `FX:LHSRHS=X`, or `LHSRHS=X`."""
    if isin.startswith("FX:"):
        body = isin[3:].strip().upper()
        if "/" in body:
            lhs, rhs = body.split("/", 1)
            if len(lhs) == 3 and len(rhs) == 3:
                return lhs, rhs
        if body.endswith("=X") and len(body) == 8:
            return body[:3], body[3:6]
    tkr = ticker.strip().upper()
    if tkr.endswith("=X") and len(tkr) == 8:
        return tkr[:3], tkr[3:6]
    return None


def _build_fx_series(sub: pd.DataFrame, *, invert: bool) -> tuple[list[date], list[float]]:
    ordered = sub.sort_values("Date").drop_duplicates(subset=["Date"], keep="last")
    dates: list[date] = []
    rates: list[float] = []
    for d, raw in zip(ordered["Date"], ordered["Close local"], strict=True):
        if d is None:
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(val) or val <= 0:
            continue
        dates.append(d)
        rates.append((1.0 / val) if invert else val)
    return dates, rates


class MarketHistory:
    """Immutable, pre-indexed view over `PortfolioBook.market_history`."""

    def __init__(self, df: pd.DataFrame | None, base_currency: str) -> None:
        self.base_currency = base_currency.upper()
        self._empty_df = pd.DataFrame()
        if df is None or df.empty:
            self.df = self._empty_df
            self._by_isin: dict[str, pd.DataFrame] = {}
            self._by_ticker: dict[str, pd.DataFrame] = {}
            self._fx_direct: dict[str, tuple[list[date], list[float]]] = {}
            self._fx_inverse: dict[str, tuple[list[date], list[float]]] = {}
            return

        norm = df.copy()
        if "Date" in norm.columns:
            norm["Date"] = [_coerce_date(v) for v in norm["Date"]]
            norm = norm[norm["Date"].notna()].copy()
        self.df = norm

        self._by_isin = {}
        if "ISIN" in norm.columns:
            for key, grp in norm.groupby("ISIN", sort=False):
                self._by_isin[str(key)] = grp.sort_values("Date")

        self._by_ticker = {}
        if "Ticker" in norm.columns:
            for key, grp in norm.groupby("Ticker", sort=False):
                if pd.notna(key) and str(key):
                    self._by_ticker[str(key)] = grp.sort_values("Date")

        # Index FX pairs: direct (`CCY/BASE` or `CCYBASE=X`) and inverse (`BASE/CCY` or `BASECCY=X`).
        self._fx_direct = {}
        self._fx_inverse = {}
        if "Close local" in norm.columns and "Date" in norm.columns:
            direct_frames: dict[str, list[pd.DataFrame]] = {}
            inverse_frames: dict[str, list[pd.DataFrame]] = {}
            isin_col = (
                norm["ISIN"].fillna("").astype(str) if "ISIN" in norm.columns else pd.Series("", index=norm.index)
            )
            tkr_col = (
                norm["Ticker"].fillna("").astype(str) if "Ticker" in norm.columns else pd.Series("", index=norm.index)
            )
            pairs = [_parse_fx_pair(i, t) for i, t in zip(isin_col, tkr_col, strict=True)]
            fx_indices_by_pair: dict[tuple[str, str], list[int]] = {}
            for pos, pair in enumerate(pairs):
                if pair is not None:
                    fx_indices_by_pair.setdefault(pair, []).append(pos)
            for (lhs, rhs), positions in fx_indices_by_pair.items():
                sub = norm.iloc[positions]
                if rhs == self.base_currency and lhs != self.base_currency:
                    direct_frames.setdefault(lhs, []).append(sub)
                elif lhs == self.base_currency and rhs != self.base_currency:
                    inverse_frames.setdefault(rhs, []).append(sub)
            for ccy, frames in direct_frames.items():
                dates, rates = _build_fx_series(pd.concat(frames, ignore_index=True), invert=False)
                if dates:
                    self._fx_direct[ccy] = (dates, rates)
            for ccy, frames in inverse_frames.items():
                dates, rates = _build_fx_series(pd.concat(frames, ignore_index=True), invert=True)
                if dates:
                    self._fx_inverse[ccy] = (dates, rates)

    @property
    def is_empty(self) -> bool:
        return self.df.empty

    def series_for(
        self,
        isin: str,
        ticker: str = "",
        ccy: str = "",
        *,
        as_of: date | None = None,
    ) -> pd.DataFrame:
        """Return listing-disambiguated series sorted ascending by Date.

        Precedence: `(ISIN, Ticker/Bloomberg)` -> `(ISIN, Currency)` -> `ISIN` -> `Ticker`.
        """
        if self.df.empty:
            return self._empty_df
        by_isin = self._by_isin.get(isin, self._empty_df)
        if as_of is not None and not by_isin.empty:
            by_isin = by_isin[by_isin["Date"] <= as_of]

        sub = self._empty_df
        if not by_isin.empty and ticker:
            t_mask = pd.Series(False, index=by_isin.index)
            if "Ticker" in by_isin.columns:
                t_mask = t_mask | (by_isin["Ticker"] == ticker)
            if "Bloomberg" in by_isin.columns:
                t_mask = t_mask | (by_isin["Bloomberg"] == ticker)
            if t_mask.any():
                sub = by_isin[t_mask]
        if sub.empty and not by_isin.empty and ccy and "Currency" in by_isin.columns:
            c_sub = by_isin[by_isin["Currency"].astype(str).str.upper() == ccy.upper()]
            if not c_sub.empty:
                sub = c_sub
        if sub.empty:
            sub = by_isin
        if sub.empty and ticker:
            by_tkr = self._by_ticker.get(ticker, self._empty_df)
            if as_of is not None and not by_tkr.empty:
                by_tkr = by_tkr[by_tkr["Date"] <= as_of]
            sub = by_tkr
        return sub

    def latest_price(
        self,
        isin: str,
        ticker: str,
        ccy: str,
        as_of: date,
    ) -> tuple[float | None, str | None, pd.DataFrame]:
        """Return `(close_local, obs_date_iso, series_df)` on or before `as_of`."""
        sub = self.series_for(isin, ticker, ccy, as_of=as_of)
        if sub.empty:
            return None, None, self._empty_df
        row = sub.iloc[-1]
        val = float(row["Close local"])
        obs = row["Date"]
        obs_str = obs.isoformat() if isinstance(obs, date) else str(obs)
        return (val if math.isfinite(val) else None), obs_str, sub

    def latest_fx(self, ccy: str, as_of: date) -> tuple[float, str | None]:
        """Return `(base_per_unit, obs_date_iso)` in O(log N) via binary search."""
        ccy_u = ccy.upper()
        if ccy_u == self.base_currency:
            return 1.0, as_of.isoformat()

        direct = self._fx_direct.get(ccy_u)
        if direct is not None:
            dates, rates = direct
            idx = bisect_right(dates, as_of) - 1
            if idx >= 0:
                return rates[idx], dates[idx].isoformat()

        inv = self._fx_inverse.get(ccy_u)
        if inv is not None:
            dates, rates = inv
            idx = bisect_right(dates, as_of) - 1
            if idx >= 0:
                return rates[idx], dates[idx].isoformat()

        raise ValueError(f"Missing FX rate for {ccy_u}/{self.base_currency} on or before {as_of}")

    def bloomberg_for(self, isin: str, ticker: str = "", ccy: str = "") -> str:
        """Resolve the `Bloomberg` identifier matching `(isin, ticker, ccy)`."""
        if self.df.empty or "Bloomberg" not in self.df.columns:
            return ticker
        sub = self.series_for(isin, ticker, ccy)
        if sub.empty:
            return ticker
        vals = [str(v).strip() for v in sub["Bloomberg"].dropna().tolist() if str(v).strip()]
        return vals[-1] if vals else ticker

    def series_for_benchmark(self, key: str) -> pd.DataFrame:
        """Return ascending, date-deduplicated series matching `key` on `ISIN`, `Ticker`, or `Bloomberg`."""
        if self.df.empty:
            return self._empty_df
        mask = pd.Series(False, index=self.df.index)
        if "ISIN" in self.df.columns:
            mask = mask | (self.df["ISIN"] == key)
        if "Ticker" in self.df.columns:
            mask = mask | (self.df["Ticker"] == key)
        if "Bloomberg" in self.df.columns:
            mask = mask | (self.df["Bloomberg"] == key)
        sub = self.df[mask]
        if sub.empty:
            return self._empty_df
        return sub.sort_values("Date").drop_duplicates(subset=["Date"], keep="last")

    def to_risk_dataframe(self) -> pd.DataFrame:
        """Normalize history for `fhs-market-risk`: ensure `Asset class == 'FX'` and `{BASE}{CCY}=X` rows."""
        if self.df.empty or "Close local" not in self.df.columns:
            return self.df
        out = self.df.copy()
        if "Asset class" not in out.columns:
            out["Asset class"] = ""
        existing_tickers = set(out["Ticker"].dropna().astype(str)) if "Ticker" in out.columns else set()
        isin_col = out["ISIN"].fillna("").astype(str) if "ISIN" in out.columns else pd.Series("", index=out.index)
        tkr_col = out["Ticker"].fillna("").astype(str) if "Ticker" in out.columns else pd.Series("", index=out.index)

        # Ensure all FX rows carry Asset class == "FX" and synthesize missing `{BASE}{CCY}=X` inverse rows.
        fx_positions_by_pair: dict[tuple[str, str], list[int]] = {}
        fx_row_positions: list[int] = []
        for pos, (i, t) in enumerate(zip(isin_col, tkr_col, strict=True)):
            pair = _parse_fx_pair(i, t)
            if pair is not None:
                fx_row_positions.append(pos)
                fx_positions_by_pair.setdefault(pair, []).append(pos)

        if fx_row_positions:
            ac_idx = out.columns.get_loc("Asset class")
            for pos in fx_row_positions:
                cur_ac = str(out.iat[pos, ac_idx] or "").strip()
                if not cur_ac or cur_ac.lower() == "nan":
                    out.iat[pos, ac_idx] = "FX"

        extra_rows: list[pd.DataFrame] = []
        for (lhs, rhs), positions in fx_positions_by_pair.items():
            if rhs == self.base_currency and lhs != self.base_currency:
                target_ticker = f"{self.base_currency}{lhs}=X"
                if target_ticker not in existing_tickers:
                    inv = out.iloc[positions].copy()
                    vals = pd.to_numeric(inv["Close local"], errors="coerce")
                    inv["Close local"] = 1.0 / vals
                    inv["Ticker"] = target_ticker
                    inv["ISIN"] = f"FX:{self.base_currency}/{lhs}"
                    inv["Asset class"] = "FX"
                    if "Bloomberg" in inv.columns:
                        inv["Bloomberg"] = f"{self.base_currency}{lhs}"
                    extra_rows.append(inv)
                    existing_tickers.add(target_ticker)
        if not extra_rows:
            return out
        return pd.concat([out, *extra_rows], ignore_index=True)
