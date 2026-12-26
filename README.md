# portfolio-overview

**Combine holdings, cash and borrowing across accounts in one Excel workbook and JSON report.** Import Interactive Brokers Flex statements alongside manually tracked positions. Measure returns and see how exchange rates affect your net assets from Python or the command line.

[PyPI](https://pypi.org/project/portfolio-overview/) · [Example inputs](https://github.com/benjamin-di/portfolio-overview/tree/main/examples/demo-portfolio) · [Changelog](https://github.com/benjamin-di/portfolio-overview/blob/main/CHANGELOG.md) · [MIT license](https://github.com/benjamin-di/portfolio-overview/blob/main/LICENSE)

## Try it offline

Install with Python 3.11.5 or newer, then run the demo in a new directory. After installation, the demo needs no network connection, brokerage account or API key.

```bash
python -m pip install portfolio-overview
portfolio-overview demo --out report
```

Open **`report/portfolio-overview-2026-06-05.xlsx`** or inspect **`report/portfolio-report.json`**. The demo also writes editable synthetic data to `report/inputs/`. It refuses to overwrite an existing directory.

### Inside the sample report

The portfolio holds a US equity fund, a euro stock, a callable bond and cash in three currencies. The euro credit line offsets part of the currency exposure. All amounts below are in USD as of June 5, 2026.

| Question | Demo result | Workbook tab |
|---|---:|---|
| What remains after borrowing? | $323,015.73 in assets − $33,000 debt = **$290,015.73** | Summary |
| How did the securities perform since December 31? | **+14.39%** time-weighted return | Performance & Risk |
| How much income was recorded? | $4,025.00 in dividends and coupons | Concentration & Income |
| What if the euro falls 10% against the dollar? | −$15,051.57 on net euro exposure | Allocation & FX |
| What is the estimated one-day loss at the 97.5th percentile? | $4,001.37 value at risk | Performance & Risk |
| How large are losses in that tail on average? | $4,505.69 expected shortfall | Performance & Risk |

The FX scenario holds other prices and exchange rates fixed. The risk estimates use filtered historical simulation with current exposures and 279 joint observations before filtering. The sample has few extreme observations. Check the coverage and walk-forward backtest before interpreting the estimates.

**Try a change.** In `report/inputs/lots.yaml`, increase the euro equity quantity from `2000` to `3000` and its `cost_basis_base` from `48400.0` to `72600.0` to keep the cost per share constant. Rebuild from the same prices.

```bash
portfolio-overview validate report/inputs --strict
portfolio-overview build report/inputs --out revised
```

NAV rises by **$28,600** (1,000 shares × €26 × 1.10 USD/EUR) and the securities return changes to **+16.16%**. The demo derives performance from the positions, price history, exchange rates and received income.

## Use your own portfolio

Start in a new private directory. **Use `--empty` for real imports.** Plain `init` includes a sample holding and cash balance. Any manual balances are added to imported broker balances, so entering a position twice will inflate the total.

```bash
portfolio-overview init my-portfolio --empty
```

This creates only `portfolio.yaml`. Set the base currency and valuation date there. Add the files you need, using the [sample directory](https://github.com/benjamin-di/portfolio-overview/tree/main/examples/demo-portfolio) as a reference.

| Input | What it contributes |
|---|---|
| `ibkr-flex/*.xml` | Local Interactive Brokers Flex accounting statements for the configured account |
| `lots.yaml`, `cash.yaml` | Securities and cash outside the imported statement |
| `market-history.csv` | Closing prices and FX rates for valuation, performance and market risk |
| `financing.yaml`, `income.yaml` | Credit facilities, dividends, coupons and other receipts |
| `bonds.yaml` | Coupon schedules and call terms for bond holdings |

### Import an IBKR Flex statement

Set `base_currency` to the statement's base currency. Add the following section to `portfolio.yaml` and replace the placeholders with the account and query name from the statement.

```yaml
ibkr_flex:
  account: "YOUR_ACCOUNT_ID"
  query_name: "Portfolio Accounting"
```

Put matching XML files in `my-portfolio/ibkr-flex/`. The loader selects the latest eligible snapshot for the account. Check the **Accounts** tab against the statement before adding external positions. Keep XML, inputs and generated reports out of public repositories.

### Prices and validation

Supply a direct or inverse FX pair for each foreign currency against the reporting currency. For example, EUR reporting with GBP holdings requires GBP/EUR or EUR/GBP. Two separate USD pairs are insufficient. When changing base currency, also convert amounts already expressed in the base currency.

Use local files for offline calculations. Optionally run `portfolio-overview fetch my-portfolio` to query Yahoo Finance for security prices and FX pairs. This sends ticker and currency queries over the network.

```bash
portfolio-overview validate my-portfolio --strict
portfolio-overview build my-portfolio --out my-reports
```

Validation lists findings on stderr. With `--strict`, warnings and errors return exit code 1. Informational notices still pass. By default, a completed evaluation returns 0 even when there are findings. Review the **Findings** tab when present. A missing market price can fall back to average cost, and stale balances can still count toward NAV.

## Understand the calculations

- **Performance.** The built-in time-weighted return covers eligible manually entered securities. Cash, debt and broker snapshots fall outside that calculation. Check coverage and attribution in the JSON report. If you supply `daily-performance.json`, it takes precedence and stays fixed when you edit holdings. Opening NAV and dated external cash flows support money-weighted returns and XIRR.
- **Risk.** With enough overlapping history, the report estimates one-day and ten-day value at risk and expected shortfall, identifies contributors and backtests the model. Excluded positions can still contribute to losses.
- **Callable bonds.** Install `python -m pip install "portfolio-overview[bonds]"` and run `portfolio-overview demo --out bond-report` for the optional **Bonds** tab. The sample bond yields 6.75% to first call. The tab also reports modified duration and years to call. In JSON, look for `dv01_per_100` under the position’s `bond_yield`. Yield to perpetuity and yield to worst require reset assumptions.

## Use Python

After running the demo, evaluate the same directory from a script or notebook.

```python
from pathlib import Path

from portfolio_overview import evaluate, load_book, render_workbook

book = load_book(Path("report/inputs"))
report = evaluate(book)
print(f"NAV ({report.base_currency}): {report.nav:,.2f}")  # NAV (USD): 290,015.73
render_workbook(report, Path("python-report.xlsx"))
```

`evaluate` takes a typed `PortfolioBook` and returns a `PortfolioReport` without network access. Construct a book from your own pipeline or use `report.to_dict()` for further analysis.

The underlying libraries also work independently — [eod-market-data](https://pypi.org/project/eod-market-data/), [ibkr-flex-accounting](https://pypi.org/project/ibkr-flex-accounting/), [portfolio-twr](https://pypi.org/project/portfolio-twr/), [fhs-market-risk](https://pypi.org/project/fhs-market-risk/) and [callable-bond-analytics](https://pypi.org/project/callable-bond-analytics/).
