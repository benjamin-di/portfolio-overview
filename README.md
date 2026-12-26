# Portfolio Overview

**See your Interactive Brokers account and investments held elsewhere in one Excel workbook.** Import an IBKR Flex XML statement, add outside holdings and check what each return covers. Build the report locally without a brokerage login. The same figures are available as JSON.

[Explore a sample report](https://github.com/benjamin-di/portfolio-overview/blob/v0.8.2/docs/sample-report.md) · [Import an IBKR statement](https://github.com/benjamin-di/portfolio-overview/blob/v0.8.2/docs/ibkr-import.md) · [How the calculations work](https://github.com/benjamin-di/portfolio-overview/blob/v0.8.2/docs/calculations.md)

![Summary worksheet from the manual demo showing $290,015.73 in net assets, monthly securities returns, currency exposure and one-day market risk](https://raw.githubusercontent.com/benjamin-di/portfolio-overview/v0.8.2/docs/portfolio-overview.png)

*In this synthetic portfolio, a euro loan offsets part of the euro exposure. A 10% fall in the euro would still reduce net assets by **$15,051.57** if other prices and exchange rates stayed fixed.*

## Try it offline

Use Python 3.11.5 or newer. Once installed, the demos work without a network connection, brokerage account or API key.

```bash
python -m pip install portfolio-overview
portfolio-overview demo --out report
```

Open **`report/portfolio-overview-2026-06-05.xlsx`**. The **Summary** sheet shows how $323,015.73 in assets and $33,000 in borrowing leave $290,015.73 in net assets. Follow the numbers into **Accounts**, **Holdings** and **Allocation & FX**.

Each demo also writes `portfolio-report.json` and editable synthetic files under `inputs/`. Choose a new output folder each time. The demo refuses to overwrite an existing folder.

## What if you hold investments outside IBKR?

```bash
portfolio-overview demo --scenario ibkr --out broker
portfolio-overview demo --scenario mixed --out mixed
```

The broker demo reconciles a statement with a **$951** closing balance. The mixed demo adds ten shares held elsewhere, worth **$1,020**. The combined net asset value (NAV) is **$1,971**.

The statement reports a **1.17%** return for September 8. The outside shares earned **2.00%** over September 7–8. The workbook shows each return with its dates and holdings. Neither describes the whole portfolio.

[See what changes when you double the outside holding](https://github.com/benjamin-di/portfolio-overview/blob/v0.8.2/docs/sample-report.md#double-the-outside-holding).

## Use your own data

- **With IBKR**, follow the [Flex XML guide](https://github.com/benjamin-di/portfolio-overview/blob/v0.8.2/docs/ibkr-import.md) to check one account against its statement before adding other holdings. Entering the same position twice inflates NAV.
- **Without IBKR**, start with the [manual input files](https://github.com/benjamin-di/portfolio-overview/tree/v0.8.2/examples/demo-portfolio). Supply your own holdings, cash, prices and FX rates. Financing, income and bond terms are optional.

Keep statements, inputs and reports private. Only the optional `fetch` command sends ticker and currency queries to Yahoo Finance. Check the [calculation reference](https://github.com/benjamin-di/portfolio-overview/blob/v0.8.2/docs/calculations.md) for validation flags, risk estimates and optional callable bond analytics.

## Use Python

After running the first demo, evaluate the same files in a notebook or script.

```python
from pathlib import Path

from portfolio_overview import evaluate, load_book, render_workbook

book = load_book(Path("report/inputs"))
report = evaluate(book)
print(f"NAV ({report.base_currency}): {report.nav:,.2f}")  # NAV (USD): 290,015.73
render_workbook(report, Path("python-report.xlsx"))
```

`evaluate` accepts a `PortfolioBook` and returns a `PortfolioReport`. Use `report.to_dict()` to work with its fields directly.

[PyPI](https://pypi.org/project/portfolio-overview/) · [Changelog](https://github.com/benjamin-di/portfolio-overview/blob/v0.8.2/CHANGELOG.md) · [MIT license](https://github.com/benjamin-di/portfolio-overview/blob/v0.8.2/LICENSE)
