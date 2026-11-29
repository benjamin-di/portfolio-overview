# portfolio-overview

Data-contract, base-currency-agnostic multi-custodian portfolio valuation, performance, risk, bond analytics, and Excel workbook engine.

`portfolio-overview` composes five standalone financial libraries into a deterministic, zero-network functional core:

- [`eod-market-data`](https://pypi.org/project/eod-market-data/) — canonical EOD price/FX time-series store and calendar guards
- [`ibkr-flex-accounting`](https://pypi.org/project/ibkr-flex-accounting/) — optional Interactive Brokers Flex XML accounting snapshots
- [`fhs-market-risk`](https://pypi.org/project/fhs-market-risk/) — EWMA Filtered Historical Simulation VaR/ES, walk-forward backtesting, and FX sensitivity
- [`portfolio-twr`](https://pypi.org/project/portfolio-twr/) — linked daily TWR, geometric contribution attribution, drawdown/Sharpe/Sortino, and Modified Dietz
- [`callable-bond-analytics`](https://pypi.org/project/callable-bond-analytics/) (optional `[bonds]` extra) — QuantLib callable/perpetual bond YTC, YTP/YTW, Modified Duration, and DV01

## Architecture

No plugin registries or global state: every boundary is an immutable, versioned data contract.

```text
YAML / CSV / IBKR Flex XML (or your private bank ETL)
        │
        ▼
  PortfolioBook  (typed input IR, schema_version = 1)
        │
        ▼
  evaluate(book)  (pure functional core, zero network IO)
        │
        ▼
  PortfolioReport (typed output IR, base-currency-agnostic JSON)
        │
        ├──▶ render_workbook(report, out.xlsx)
        └──▶ Your downstream consumers (private bank controls, email, MCP)
```

## Installation

```bash
pip install portfolio-overview
# With QuantLib callable/AT1 bond analytics:
pip install "portfolio-overview[bonds]"
```

## Quick Start

```bash
portfolio-overview validate examples/demo-portfolio
portfolio-overview build examples/demo-portfolio --out ./out
```

Or from Python:

```python
from pathlib import Path
from portfolio_overview import evaluate, load_book, render_workbook

book = load_book(Path("examples/demo-portfolio"))
report = evaluate(book)
print(f"NAV ({report.base_currency}): {report.nav:,.2f}")
render_workbook(report, Path("out/portfolio-overview.xlsx"))
```

## License

MIT — see [LICENSE](LICENSE).
