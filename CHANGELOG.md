# Changelog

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
