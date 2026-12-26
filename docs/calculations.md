# How to read your portfolio report

The workbook and `portfolio-report.json` come from the same evaluation. Start with the valuation date and base currency on **Summary**. A return may cover a shorter period or fewer investments than the balance above it.

## Net assets and valuation

**Accounts** adds securities, cash, accruals and signed debt for each account. The report includes borrowing as a negative amount. In the [manual demo](../examples/demo-portfolio), $323,015.73 in gross assets less $33,000 in debt gives **$290,015.73** in net asset value (NAV).

Portfolio Overview uses the latest eligible broker snapshot for each account and adds manual balances. Check accounting dates in **Accounts**. Stale balances can still count toward NAV. A manual holding without a price may be valued at cost. Review **Findings** when present.

### Input files

Keep the files you need beside `portfolio.yaml`. The [manual examples](../examples/demo-portfolio) illustrate the file formats. For a broker import, follow the [Flex guide](ibkr-import.md).

| Input | Use |
|---|---|
| `ibkr-flex/*.xml` | Local statements for one configured IBKR account |
| `lots.yaml` and `cash.yaml` | Manually entered securities and cash outside the import |
| `market-history.csv` | Closing prices and exchange rates |
| `financing.yaml` | Credit facilities, including principal and accrued interest |
| `income.yaml` | Income events such as coupons and dividends |
| `bonds.yaml` | Coupon schedules and call terms |
| `cash-flows.yaml` | Dated cash flows for money-weighted returns |
| `daily-performance.json` | An optional daily series supplied by the user |

Supply a direct or inverse FX pair between each foreign currency and the reporting currency. For GBP holdings reported in EUR, use GBP/EUR or EUR/GBP. Two pairs against USD are insufficient. If you change the reporting currency, convert any amounts already expressed in the base currency.

You can provide local prices and FX rates for offline calculations. The optional `portfolio-overview fetch my-portfolio` command queries Yahoo Finance for tickers and currency pairs and updates `market-history.csv`.

## Returns and coverage

A time-weighted return (TWR) measures investment performance over the stated period. Check the source before comparing it with another return.

| Source | What it covers | Where to look in `performance` |
|---|---|---|
| Broker statement | One account over its statement period | `broker_periods` |
| Derived daily series | Eligible manual securities, including applicable received income | `period_twr` and `manual_coverage` |
| Supplied daily series | The investments behind the user's series, with unverified coverage | `period_twr` and `series_source` |

**Broker returns.** Opening NAV + net funding + profit or loss should equal closing NAV. The return comes from the statement. A current, reconciled period is required. A missing or invalid TWR appears as `null` with a reason. A genuine zero appears as 0.00%. Check **Performance & Risk** for the account, dates and amounts.

**Daily returns.** Check `series_source`, `series_start` and `series_end`. The derived series links daily returns using prices, FX, lot activity and qualifying income. It excludes cash, debt, earmarked lots and broker positions. If you supply `daily-performance.json`, it takes precedence over the derived series and stays fixed when holdings change. Broker returns remain separate in both cases.

**Manual coverage.** The [mixed example](sample-report.md) covers one of three positions but 62.2% of gross securities value. These fractions answer different questions.

- `position_fraction` divides the number of covered closing positions by all closing positions. Every open lot in a grouped holding must have contributed.
- `value_fraction` compares the sum of absolute covered closing market values with the sum for all closing securities. It excludes cash and debt. A zero denominator gives `null`.
- Sold lots can contribute during the period without appearing at the close. The legacy `coverage_pct` uses eligible lots and broker positions for the derived series. For supplied data it cannot establish coverage.

**Money-weighted returns.** Set `opening_nav` in `portfolio.yaml` and record external equity flows with `kind: external_equity` in `cash-flows.yaml`. The calculation uses flows after the anchor date through the valuation date. Look for `mwr.period` and `mwr.annual_xirr`. Supplying `expected_period_pnl` as well enables a Modified Dietz calculation.

## Validation for automated reports

`validate` writes findings to standard error. A completed evaluation normally exits 0 even when findings exist. Input and evaluation failures can still stop the command.

| Flag | When validation returns 1 |
|---|---|
| `--strict` | At least one warning or error. Informational notices alone pass. |
| `--require-full-performance` | `performance.full_performance` is false. Check `performance.scope_note` for the reason. |

You can combine the flags. The performance check accepts either of these cases.

- One current, reconciled broker account with a valid reported return and no added manual positions, balances, income or flows.
- A manual securities return with all relevant lots contributing, positive gross closing securities value and complete weekday marks for the period, including the required opening prices and FX. Carried marks, even on a market holiday, fail this conservative check. Manual cash and debt remain outside the return.

Mixed portfolios, multiple broker accounts and supplied series fail the performance check. The mixed demo passes `--strict` alone. Its informational finding explains why there is no consolidated return.

## Currency exposure and market risk

**Allocation & FX** shows the effect of moving one currency while holding other prices and exchange rates fixed. In the manual demo, $150,515.73 of net euro exposure multiplied by a 10% decline gives a **$15,051.57 loss**. The euro liability offsets part of the exposure.

**Performance & Risk** uses overlapping price and FX history for one-day and ten-day estimates. The manual demo uses 279 joint observations before filtering. The one-day estimates below use filtered historical simulation at 97.5% confidence.

- **Value at risk (VaR)** of $4,001.37, the estimated loss threshold exceeded in the worst 2.5% of outcomes.
- **Expected shortfall** of $4,505.69, the estimated average loss in that tail.

The sample contains few extreme losses. Review the coverage, excluded exposures and walk-forward backtest before interpreting the results. A single statement does not provide enough market history for these estimates.

## Reproduce the manual example

Start with the [README demo](../README.md#try-it-offline). In `report/inputs/lots.yaml` increase the euro equity quantity from `2000` to `3000` and its `cost_basis_base` from `48400.0` to `72600.0` to keep cost per share constant. Rebuild with unchanged prices.

```bash
portfolio-overview validate report/inputs --strict
portfolio-overview build report/inputs --out revised-manual
```

NAV rises by **$28,600** (1,000 shares × €26 × 1.10 USD/EUR). The manual securities return changes from **14.39%** to **16.16%**.

## Optional callable bond analytics

```bash
python -m pip install "portfolio-overview[bonds]"
portfolio-overview demo --out bond-report
```

The **Bonds** sheet shows a 6.75% yield to first call for the sample bond, along with modified duration and years to call. The position's `bond_yield` object in JSON includes `dv01_per_100`. Yield to perpetuity and yield to worst require reset assumptions.

The underlying libraries can also be used independently. See [eod-market-data](https://pypi.org/project/eod-market-data/), [ibkr-flex-accounting](https://pypi.org/project/ibkr-flex-accounting/), [portfolio-twr](https://pypi.org/project/portfolio-twr/), [fhs-market-risk](https://pypi.org/project/fhs-market-risk/) and [callable-bond-analytics](https://pypi.org/project/callable-bond-analytics/).
