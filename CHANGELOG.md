# Changelog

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
