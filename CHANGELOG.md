# Changelog

## [0.8.2] - 2026-12-26

### Changed

- Calculate daily returns faster for portfolios with multiple lots of the same listing. Each calculation reuses the adjusted price history while checking coverage and split dates for each lot.

### Upgrade

- Action required: none.
- Rollback: compatible with 0.8.1. Use the same holdings and history files.

## [0.8.1] - 2026-12-26

### Changed

- Start with a shorter README and a worked example that reconciles an IBKR statement with shares held elsewhere. Read the numbers without installing the package, then reproduce them with the mixed demo.
- Follow the Flex XML import guide to check balances and troubleshoot missing returns. The calculation reference explains coverage, currency exposure, risk and validation.

### Upgrade

- Action required: none.
- Rollback: compatible with 0.8.0. The input files, calculations and report formats are unchanged.

## [0.8.0] - 2026-12-26

### Changed

- Open the workbook on a one-page dashboard with net assets, allocation, FX shocks, monthly returns and one-day risk. Summary!B5 still holds numeric NAV.

### Added

- See broker-reported returns and reconciled statement amounts alongside separate manual or supplied returns. Check how many closing positions and how much gross securities value the manual calculation covers.
- Run the offline IBKR and mixed demos with `demo --scenario ibkr` and `demo --scenario mixed`. Use `validate --require-full-performance` to reject incomplete or separate performance scopes.

### Fixed

- Preserve imported spreadsheet labels as literal text, including labels that begin with an equals sign.

### Upgrade

- Action required: none.
- Rollback: compatible with 0.7.0. Keep the same input files and omit the new flags. The earlier workbook layout and JSON omit the new performance details.

## [0.7.0] - 2026-12-26

### Added

- Run `portfolio-overview demo --out report` to build a local workbook and JSON report from editable synthetic holdings, prices and income.
- Start personal imports with `init --empty` and use `validate --strict` to reject warnings and errors. Validation now lists findings on stderr.

### Fixed

- Show annualised downside semi-deviation in the workbook and protect existing holdings and cash files during initialization.

### Upgrade

- Action required: none.
- Rollback: compatible with 0.6.1. Omit the new commands and flags when using older versions.

## [0.6.1] - 2026-12-26

### Security

- Require Python `>=3.11.5` so `uv.lock` resolves `soupsieve 4.1.3` only, removing the vulnerable `soupsieve 2.10` fallback.

### Changed

- Declare `yfinance>=0.2,<2` explicitly and decompose `valuation.evaluate_balances` and `workbook.render_workbook` into focused helpers; add bond currency and base-nominal columns to the `Bonds` sheet.

### Added

- Pre-indexed, date-normalized `MarketHistory` query layer (`market_data.py`) unifying listing disambiguation, O(log N) binary-search FX lookups, and `fhs-market-risk` FX normalization (including non-slash `FX:CCYBASE=X` pairs).
- Typed `Finding` (`TypedDict`) with `severity` and `make_finding()`, internal `ValuationResult`, and `PositionValuation.ticker`.
- Callable bond analytics for broker-snapshot bonds when `isin` is present in `book.bond_terms`, plus base-currency `weighted_modified_duration` in `bond_analytics.summary` and the `Bonds` workbook summary row.

### Fixed

- Weight portfolio bond summary yields (`dv01_weighted_ytc`, `clean_mv_current_yield`, `total_nominal_base`) in base currency instead of mixing raw local face values across currencies.
- Parse ISO dates before deduplicating broker snapshots so non-ISO dates are never silently dropped and future-only accounts emit `broker_snapshot_after_valuation`.
- Roll weekend received dividends forward to the next weekday session in `derive_daily_performance`, compute `coverage_pct` from deduplicated broker snapshots, prefer `lot.cost_basis_base` on entry day, and bound `summarize_income` to `valuation_date`.

### Upgrade

- Action required: None (requires Python `>=3.11.5`).
- Rollback: Compatible with `0.5.0`.

## [0.5.0] - 2026-12-22

### Changed

- Require `eod-market-data[all]>=0.2.1`.

### Added

- Findings for balances that cannot describe the valuation date: `stale_balance` (cash and credit lines older than 31 days, broker snapshots older than 7 days), `balance_after_valuation` and `unreadable_balance_date`. The balances are still included unchanged.

### Upgrade

- Action required: None.
- Rollback: Compatible with 0.4.0.

## [0.4.0] - 2026-11-30

### Added
- `cli` / `fetch`: opt-in `portfolio-overview init <dir>` starter scaffolder and `portfolio-overview fetch <dir>` EOD Yahoo price/FX fetcher (auto-scaling GBp/GBX ÷ 100, preserving non-empty `Bloomberg`, exact `"Asset class": "FX"`, weekend stripping, `completed_reporting_day()` cap, 3-year default lookback, and explicit `config.market_tickers` mapping). `evaluate(book)` remains 100% pure and zero-network.
- `performance`: built-in securities-only daily TWR & geometric attribution builder (`derive_daily_performance`) when `daily-performance.json` is omitted, with `Lot.sell_price_local`, contiguous `weekday_sessions`, `coverage_pct`, and `derived_twr_partial_coverage` disclosure.
- `analytics`: ISIN-aggregated Security HHI / Effective N (normalized over securities weights), classified-only Issuer HHI (with 80% coverage gate), Top-5/Top-10 shares, and Recorded Income Summary scoped to `book.income`.
- `workbook`: complete rendering of EWMA FHS 1D/10D VaR & ES, Euler 97.5% ES contributors, walk-forward backtest, MWR/XIRR, Modified Dietz, Sharpe/Sortino/Calmar, monthly returns, benchmarks, FX up/down shocks, bond YTP/YTW & portfolio summary, `Concentration & Income`, and conditional `Findings` tab.

### Fixed
- Convert benchmark `Close local` returns to `base_currency` in `_extract_benchmark_returns` when benchmark `Currency != base_currency`.

### Upgrade
- Action required: None.
- Rollback: Pin `portfolio-overview==0.3.0`.

## [0.3.0] - 2026-11-30

### Added
- Wire `portfolio_twr.period_mwr` into `performance.py` whenever `config.opening_nav` is supplied (computing period MWR and ACT/365 annual XIRR without requiring `expected_period_pnl`).
- Add `notional_base` on `PositionValuation` and pass `"notional"` to `fhs-market-risk` so daily-settled futures enter VaR/ES at signed delta-equivalent notional instead of zero.
- Add 100%-NAV `allocation_by_nav` (securities by exposure class + Net cash, Accruals, Debt) and render it in the `Allocation & FX` workbook tab.

### Fixed
- Map IBKR Flex snapshot account-level accruals (`accruals.dividendAccruals`, `broker_accruals`), forward `snap.issues` into `report.findings`, and emit `broker_nav_mismatch` when computed account NAV diverges from `snap.nav.total`.
- Compute `unrealized_base` for broker snapshot positions when `cost_basis_base` is present (non-futures), and emit `cost_basis_fx_approximated` when manual non-base lots fall back to valuation-date FX on `avg_cost_local`.

### Upgrade
- Action required: None (`portfolio-twr>=0.2.0,<1`).
- Rollback: Pin `portfolio-overview==0.2.0`.

## [0.2.0] - 2026-11-29

### Added
- Wired `eod-market-data` directly (`store.read_history_df`, `splits.has_unadjusted_split`, `calendar.expected_session_for_listing`, native `BASECCY=X` FX pairs, and benchmark return extraction from `config.benchmarks`).
- Added pure-Python ACT/ACT ICMA bond accrued fallback (`bonds.accrued_interest_per_100`) so portfolio NAV is identical with or without the optional `[bonds]` QuantLib extra, plus `ytp_from_reset` when `config.reset_swap_rates` is supplied.
- Wired `portfolio_twr.modified_dietz` when `config.opening_nav` and `config.expected_period_pnl` are supplied, lot-to-position aggregation by `(account, isin, ccy)`, `lot.earmarked`, and receivable/accrued `income` claims.
- Split monolithic `engine.py` into composable pure Layer-2 modules: `valuation.py`, `bonds.py`, `risk.py`, `performance.py`, and `engine.py`.

### Fixed
- Deduplicate `broker_snapshots` by `(account, latest <= valuation_date)` so multiple Flex XML files in `ibkr-flex/` never double-count NAV.
- Disambiguate dual-listed ISINs in price lookup by `(ISIN, Ticker/Bloomberg)` and `(ISIN, Currency)`.

### Upgrade
- Action required: None.
- Rollback: Pin `portfolio-overview==0.1.0`.

## [0.1.0] - 2026-11-29

### Added
- `schema`: versioned `PortfolioConfig`, `PortfolioBook` input IR (accounts, lots, cash, credit facilities, cash flows, income, optional bond terms, broker snapshots, market history), and `PortfolioReport` output IR (`schema_version = 1`).
- `loaders`: `load_book()` for plain YAML/CSV directories plus optional IBKR Flex XML ingestion via `ibkr-flex-accounting`.
- `engine`: pure, zero-network, base-currency-agnostic `evaluate(book) -> PortfolioReport` composing `eod-market-data`, `ibkr-flex-accounting`, `fhs-market-risk`, `portfolio-twr`, and optional `callable-bond-analytics`.
- `workbook`: modular, data-driven `render_workbook(report, path)` generating Summary, Accounts, Holdings, Allocation & FX, Performance & Risk, and conditional Bonds / Credit Facilities tabs.
- `cli`: `portfolio-overview validate` and `portfolio-overview build` commands plus synthetic `examples/demo-portfolio/`.

### Upgrade
- Action required: None.
- Rollback: Uninstall `portfolio-overview` or revert to a prior local script.
