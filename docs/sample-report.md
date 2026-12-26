# One balance, two returns

**September 8, 2026 · USD · Synthetic portfolio**

Your IBKR statement closes at $951. You own ten more shares at another broker, worth $102 each. Your total net assets are **$1,971**. Which return did you earn?

| Investment | Closing value | Return | Period |
|---|---:|---:|---|
| IBKR account | $951 | 1.17% | Sep 8 |
| Outside shares | $1,020 | 2.00% | Sep 7–8 |
| **Net assets** | **$1,971** | — | — |

The balances share a closing date, so you can add them. The returns cover different dates and investments. Averaging them would give a misleading portfolio return.

## Check the broker balance two ways

The [Flex statement](../examples/demo-ibkr/ibkr-flex/2026-09-08-ibkr-flex.xml) lets you check the closing value from both the day's activity and the assets on hand.

| Workbook sheet | Calculation | Closing NAV |
|---|---|---:|
| Performance & Risk | $940 opening + $0 net funding + $11 profit | $951 |
| Accounts | $620 securities + $320 cash + $11 accruals | $951 |

The two $11 figures happen to match. Profit measures a change over the period. Accruals are part of the closing balance. Adding the profit to the closing balance again would double count it.

## Check which holdings earned 2%

The [outside shares](../examples/demo-manual-addition/lots.yaml) rose from $100 to $102 in the [price history](../examples/demo-manual-addition/market-history.csv). Ten shares earned **$20**. This is the only position in the manual return calculation.

- **By count**, the return covers one of three closing positions.
- **By value**, it covers $1,020 of $1,640 in securities, or **62.2%**. Cash and accruals explain why this denominator differs from $1,971.
- **By source**, IBKR reports its own time-weighted return of 1.17%. Portfolio Overview derives the 2.00% return from the outside holding.

The **Findings** sheet flags the separate coverage as informational. The short price history also explains why the monthly chart and one-day risk estimates are unavailable.

## Check the currency exposure

The broker holds €100 in stock, €100 in cash and €5 in accrued dividends. At $1.20 per euro, the total euro exposure is $246. A 10% fall in the euro would reduce net assets by **$24.60**, holding prices and other rates fixed. The outside shares are in dollars, so they leave this amount unchanged.

## Double the outside holding

If you already ran the mixed demo, use its `mixed/inputs/` folder. Otherwise, run these commands in a fresh directory with Python 3.11.5 or newer.

```bash
python -m pip install portfolio-overview
portfolio-overview demo --scenario mixed --out mixed
```

Open `mixed/portfolio-overview-2026-09-08.xlsx` to check the starting figures. In `mixed/inputs/lots.yaml` change `qty` from `10` to `20` and `cost_basis_base` from `1000.0` to `2000.0`. This keeps the cost per share constant. Rebuild with the same prices.

```bash
portfolio-overview build mixed/inputs --out revised
```

| Result | 10 shares | 20 shares |
|---|---:|---:|
| IBKR closing value | $951 | $951 |
| Outside shares | $1,020 | $2,040 |
| **Net assets** | **$1,971** | **$2,991** |
| Profit on outside shares | $20 | $40 |
| Manual share of securities value | 62.2% | 76.7% |

The outside profit doubles, but each share still rose 2%. Compare the two workbooks or inspect `performance.broker_periods`, `performance.period_twr` and `performance.manual_coverage` in each folder's `portfolio-report.json`.

[Import your own IBKR statement](ibkr-import.md) · [Read the calculations](calculations.md) · [Back to Portfolio Overview](../README.md)
