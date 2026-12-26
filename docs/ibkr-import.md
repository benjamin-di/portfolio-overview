# From IBKR Flex XML to Excel

Start with one Interactive Brokers account. Match its closing net asset value (NAV) to the statement before adding anything held elsewhere.

Portfolio Overview reads local XML. You can practice with a synthetic statement without logging in to IBKR. Keep real XML, configuration files and generated reports in a private directory.

## 1. Choose a statement

Install Portfolio Overview with Python 3.11.5 or newer.

```bash
python -m pip install portfolio-overview
```

**To practice**, run the broker demo in a new directory. It writes the [sample XML](../examples/demo-ibkr/ibkr-flex/2026-09-08-ibkr-flex.xml) under `broker/inputs/ibkr-flex/` and a completed report under `broker/`. Use that XML in step 3 to reproduce the report yourself.

```bash
portfolio-overview demo --scenario ibkr --out broker
```

**For your own account**, open **Performance & Reports → Flex Queries** in IBKR Client Portal. Create an **Activity Flex Query** for a single account and export one statement in XML format.

- Include **Open Positions** at summary level, **Cash Report** with currency details, **Equity Summary in Base** and **Conversion Rates**.
- Include **Change in NAV** for funding, profit and the broker's time-weighted return. Include interest and open dividend accruals where applicable.
- Check the [XML sections and format settings](https://github.com/benjamin-di/ibkr-flex-accounting/blob/main/docs/flex-query-setup.md#required-xml-sections) before downloading the file. Use `yyyyMMdd` dates, `HHmmss` times and a semicolon between date and time.

The linked guide also covers automated collection. For a local import, all settings go in `portfolio.yaml`. You can skip the collector configuration, query ID and token.

## 2. Create an empty portfolio

Run the following command in a private working directory. Use a fresh folder for each account. Plain `init` adds a sample holding and cash balance that would inflate your total.

```bash
portfolio-overview init my-portfolio --empty
```

Replace the contents of `my-portfolio/portfolio.yaml` with the settings below for the practice import. For a real statement, substitute all four values.

```yaml
base_currency: USD
valuation_date: "2026-09-08"
ibkr_flex:
  account: "SYNTH_BROKER"
  query_name: "Portfolio Accounting"
```

| Setting | Where to look in the XML |
|---|---|
| `base_currency` | The currency in `EquitySummaryInBase` |
| `valuation_date` | The statement's `toDate`, written here as `YYYY-MM-DD` |
| `account` | The `accountId` on `FlexStatement` |
| `query_name` | The exact `queryName` on `FlexQueryResponse` |

## 3. Add the XML and check the result

Create `my-portfolio/ibkr-flex/` and copy the chosen XML file into it. Use a lowercase `.xml` extension. Start with one file. The practice folder should look like this.

```text
my-portfolio/
├── portfolio.yaml
└── ibkr-flex/
    └── 2026-09-08-ibkr-flex.xml
```

```bash
portfolio-overview validate my-portfolio --strict
portfolio-overview build my-portfolio --out my-reports
```

Read any warnings or errors before relying on the report. For the practice import, expect **one account, two positions and $951 in NAV**. Open `my-reports/portfolio-overview-2026-09-08.xlsx`.

1. In **Accounts**, check securities, cash and accruals against the statement. The sample has $620 + $320 + $11 = $951.
2. In **Performance & Risk**, check that $940 opening NAV plus $0 net funding and $11 profit reaches the same $951. The broker reports a 1.17% return.
3. For an automated check, inspect `performance.broker_periods` in `my-reports/portfolio-report.json`. A missing return has a reason and a null `twr`. A reported zero remains zero.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Query or account mismatch | Match the exact query name and account ID. Use one Activity statement per file for the configured account. |
| Missing section or invalid generation timestamp | Check the query sections and export format, then download fresh XML. |
| Unexpected currency or NAV mismatch | Match the base currency to the statement. Check conversion rates, cash and accrual sections before adding outside balances. |
| No broker balance | Check the directory and extension. A statement ending after the valuation date is excluded. |
| Balance present but return blank | Check **Performance & Risk** for the reason. The latest eligible balance may be older than the valuation date. The return needs a reconciled period ending on that date and a reported TWR. |
| NAV too high | Look for starter data or a manual position or cash balance already included in the XML. |

If you keep several exports together, every file must parse for the same account and query. The latest eligible statement supplies the balance. The report does not link successive statement returns.

## 4. Add holdings outside IBKR

Place `lots.yaml` and `market-history.csv` next to `portfolio.yaml` for outside investments. Use `cash.yaml` for separate cash balances. Add only assets absent from the broker statement. Keep the statement currency as your reporting currency and supply the necessary FX rates for manual holdings.

[Work through the mixed portfolio](sample-report.md) · [Check coverage and validation](calculations.md) · [Back to Portfolio Overview](../README.md)
