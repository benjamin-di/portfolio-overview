# portfolio-overview

**Turn an Interactive Brokers Flex statement and holdings from other accounts into one Excel workbook and JSON report.** See what you own after borrowing, how much a currency move could cost and which investments earned each return.

Run the synthetic portfolio with Python 3.11.5 or newer. Once installed, the demo works offline without a brokerage account or API key.

```bash
python -m pip install portfolio-overview
portfolio-overview demo --out report
```

Open **`report/portfolio-overview-2026-06-05.xlsx`**. In this example, a euro loan offsets part of the portfolio’s euro exposure. A 10% fall in the euro would still cut net assets by **$15,051.57**, holding other prices and exchange rates fixed.

![Summary worksheet from the synthetic demo showing $290,015.73 in net assets, a 14.39% return on manual securities, currency exposure, monthly returns and one-day market risk](https://raw.githubusercontent.com/benjamin-di/portfolio-overview/v0.8.0/docs/portfolio-overview.png)

[PyPI](https://pypi.org/project/portfolio-overview/) · [Example files](https://github.com/benjamin-di/portfolio-overview/tree/main/examples) · [Changelog](https://github.com/benjamin-di/portfolio-overview/blob/main/CHANGELOG.md) · [MIT license](https://github.com/benjamin-di/portfolio-overview/blob/main/LICENSE)

## Try a statement or a mixed portfolio

```bash
portfolio-overview demo --scenario ibkr --out broker
portfolio-overview demo --scenario mixed --out combined
```

Each demo creates a new folder containing editable `inputs/`, a dated workbook and `portfolio-report.json`. Existing folders are left untouched.

| Demo | Synthetic inputs | What to check in Summary |
|---|---|---|
| Default | Two equities, a callable bond, cash, borrowing and price history | $323,015.73 in assets less $33,000 debt leaves **$290,015.73**. Manual securities earned **14.39%** from January 1 through June 5. |
| `ibkr` | [One Flex XML statement](https://github.com/benjamin-di/portfolio-overview/tree/main/examples/demo-ibkr) | $940 opening NAV + $0 net funding + $11 profit = **$951**. The broker reports **1.17%** for September 8. |
| `mixed` | The same statement plus ten shares held elsewhere | $951 + $1,020 = **$1,971**. The external holding earned **2.00%** on September 7–8. The broker return stays separate. |

**Why two returns?** The dates and holdings differ. In the mixed example, the manual calculation covers one of three positions and $1,020 of $1,640 in gross securities value (62.2%). Neither return describes the whole portfolio. The workbook shows both figures with their dates and never averages them.

### Change a holding and rebuild

In `report/inputs/lots.yaml`, increase the euro equity quantity from `2000` to `3000` and its `cost_basis_base` from `48400.0` to `72600.0` to keep cost per share constant.

```bash
portfolio-overview validate report/inputs --strict
portfolio-overview build report/inputs --out revised
```

NAV rises by **$28,600** (1,000 shares × €26 × 1.10 USD/EUR). The securities return changes to **16.16%** using the same prices, exchange rates and received income.

## Import your own IBKR statement

1. In IBKR Client Portal, open **Performance & Reports → Flex Queries**. Create an **Activity Flex Query** using the [XML sections and format settings](https://github.com/benjamin-di/ibkr-flex-accounting/blob/main/docs/flex-query-setup.md). Include **Change in NAV** for performance and funding. Download the XML for one account. This CLI reads local files and needs no token or query ID.
2. Create a private folder with `--empty`. Plain `init` adds a sample holding and cash balance that would inflate the total.

```bash
portfolio-overview init my-portfolio --empty
```

3. Edit `my-portfolio/portfolio.yaml`. Match the base currency, statement end date, account and query name to your export. For example, the broker demo uses these settings.

```yaml
base_currency: USD
valuation_date: "2026-09-08"
ibkr_flex:
  account: "SYNTH_BROKER"
  query_name: "Portfolio Accounting"
```

4. Create `my-portfolio/ibkr-flex/` and put the matching XML inside. To rehearse the import, copy the XML from `broker/inputs/ibkr-flex/` and use the settings above.

```bash
portfolio-overview validate my-portfolio --strict
portfolio-overview build my-portfolio --out my-reports
```

5. Compare **Accounts** with the closing statement and **Performance & Risk** with the statement’s opening NAV, funding, P&L, closing NAV and time-weighted return (TWR). The latest eligible statement for the configured account supplies the balances. A return requires a reconciled statement ending on the valuation date. A missing return appears as a dash, while a reported zero displays as 0.00%.

Keep XML, personal inputs and reports private. Add only holdings and balances **outside** the imported account. Manual entries are added to broker balances.

## Add other accounts or work entirely from local files

Use the [manual demo files](https://github.com/benjamin-di/portfolio-overview/tree/main/examples/demo-portfolio) as templates in the same folder as `portfolio.yaml`.

| Input | What it contributes |
|---|---|
| `lots.yaml`, `cash.yaml` | Securities and cash |
| `market-history.csv` | Closing prices and FX rates for valuation, performance and market risk |
| `financing.yaml`, `income.yaml` | Credit facilities, dividends, coupons and other receipts |
| `bonds.yaml` | Coupon schedules and call terms |

Supply a direct or inverse FX pair for each foreign currency against the reporting currency. For example, EUR reporting with GBP holdings requires GBP/EUR or EUR/GBP. Two separate USD pairs are insufficient. When changing base currency, also convert amounts already expressed in the base currency.

Use local files for offline calculations. Optionally run `portfolio-overview fetch my-portfolio` to query Yahoo Finance for security prices and FX pairs. This sends ticker and currency queries over the network.

## Check coverage before relying on a return

- **Broker statements** appear under `performance.broker_periods` with dates, account and a reason if unavailable.
- **Manual securities** use positions, price history, FX and received income. Cash, borrowing, earmarked lots and broker holdings are excluded. `performance.manual_coverage` compares contributing positions with closing positions by count and absolute market value. Sold lots can contribute to returns without appearing at the close. The legacy `coverage_pct` counts eligible lots and broker positions and is retained for compatibility.
- **Supplied returns** in `daily-performance.json` replace the manual series. Their scope is unverified and editing holdings leaves them unchanged. Check `series_source`, `series_start` and `series_end` alongside `period_twr`. Opening NAV and dated external cash flows support separate money-weighted returns and XIRR.

`validate` prints findings to stderr. A completed evaluation normally exits 0. Add `--strict` to exit 1 on warnings or errors. Review the **Findings** tab when present. A missing price can fall back to cost, and stale balances can still count toward NAV.

Add `--require-full-performance` to exit 1 unless `performance.full_performance` is true. It accepts one current, reconciled broker account with a reported return and no manual additions, or a manual securities return with all relevant lots contributing, positive gross closing value and weekday prices and FX from the opening mark onward. Carried marks, including on market holidays, fail this conservative check. Manual cash and debt remain outside the return. Mixed portfolios, multiple broker accounts and supplied series fail the check. The two flags can be combined.

## Risk and bonds

- **Risk.** With enough overlapping history, the report estimates one-day and ten-day value at risk and expected shortfall, identifies contributors and backtests the model. The default demo estimates one-day 97.5% VaR of **$4,001.37** and expected shortfall of **$4,505.69** using filtered historical simulation. The 279 joint observations contain few extreme losses. Check coverage and the walk-forward backtest before interpreting these estimates. A statement alone lacks the required history.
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
