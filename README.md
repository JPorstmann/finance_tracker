# Finance Tracker

A local personal-finance application for importing bank and broker statements, tracking balances and investments, reconstructing portfolio history, calculating investment performance, and projecting future portfolio values.

The application is designed to run locally. Financial statements and the SQLite database remain on the user's machine unless the user explicitly stores or backs them up elsewhere.

## Features

- PDF statement import with SHA-256 duplicate detection
- Cash-account transaction and balance tracking
- Broker transaction import and holdings reconstruction
- Official and reconstructed portfolio snapshots
- Securities valuation using cached market prices
- Broker cash reconstruction
- Internal-transfer matching between owned accounts
- Income, fee, and tax tracking
- Money-weighted investment performance
- Combined broker portfolio overview
- Stacked historical broker-account visualization
- 5%, 7%, and 10% investment-growth scenarios
- Adjustable forecast horizon from 5 to 25 years
- Inflation-adjusted future savings contributions
- Persistent forecast snapshots for later actual-vs-predicted comparison
- Import-error tracking
- Local SQLite database
- Docker support

---

## Technology

The application currently uses:

- Python
- Streamlit
- SQLite
- SQLAlchemy
- pandas
- Plotly
- pdfplumber
- PyYAML
- Alembic
- `uv`
- Docker / Docker Compose

---

# Supported account and statement types

The parser is statement-format specific. An `extractor` determines how a PDF is interpreted, while `account_type` determines how the account is treated by the application.

| Extractor | Supported statement type | Typical `account_type` |
|---|---|---|
| `sparkasse` | Sparkasse checking / savings statements | `checking`, `savings` |
| `dkb` | DKB checking-account statements | `checking` |
| `dkb_credit_card` | DKB credit-card statements | `credit_card` |
| `scalable` | Scalable Capital broker account statements | `broker` |
| `scalable_quarterly` | Scalable Capital quarterly portfolio reports | `broker` |
| `scalable_tagesgeld` | Scalable Capital savings / cash statements | `savings` |
| `deka_quarterly` | Deka investment / quarterly reports | `broker` |
| `manual` | Accounts maintained through manual snapshots | typically `broker` |

Statement formats can change over time. An extractor that works with one provider's current PDF format is not intended to parse arbitrary PDFs from another bank or broker.

---

# Installation

## Requirements

Recommended local environment:

- Python compatible with the project configuration
- `uv`
- Git
- optional: Docker Desktop

Clone the repository:

```bash
git clone <repository-url>
cd finance_tracker
```

Install dependencies:

```bash
uv sync
```

Initialize or upgrade the database if migrations are present:

```bash
uv run alembic upgrade head
```

Start the application:

```bash
uv run streamlit run app.py
```

---

# Docker

Build and start the application:

```bash
docker compose up -d --build
```

Force a clean rebuild:

```bash
docker compose build --no-cache
docker compose up -d
```

Check container status:

```bash
docker compose ps
```

Follow logs:

```bash
docker compose logs -f finance
```

After changing application code, the normal rebuild command is:

```bash
docker compose up -d --build
```

Do not normally access the same SQLite database simultaneously from both a local Streamlit process and the Docker container.

If working directly on the database, stop the application container first:

```bash
docker compose stop finance
```

---

# Project data

The default database is:

```text
data/finance.db
```

Raw statements are normally stored below:

```text
data/raw/
```

For example:

```text
data/
├── finance.db
└── raw/
    ├── bank_giro/
    ├── bank_savings/
    ├── broker_main/
    └── credit_card/
```

Raw financial documents and the SQLite database should normally be excluded from public Git repositories.

---

# Account configuration

Accounts are configured in:

```text
config/accounts.yaml
```

The configuration has two top-level sections:

```yaml
institutions:
  ...

accounts:
  ...
```

## Example `accounts.yaml`

The following example contains fictional data only:

```yaml
institutions:
  example_bank:
    name: Example Bank
    bic: EXAMPLEBICXXX

  example_broker:
    name: Example Broker
    bic: null


accounts:
  main_checking:
    institution: example_bank
    name: Main Checking Account
    account_type: checking
    currency: EUR
    raw_folder: data/raw/main_checking
    iban: DE00123456780000123456
    extractor: sparkasse

  savings:
    institution: example_bank
    name: Savings Account
    account_type: savings
    currency: EUR
    raw_folder: data/raw/savings
    iban: DE00123456780000654321
    extractor: sparkasse

  investment_account:
    institution: example_broker
    name: Investment Account
    account_type: broker
    currency: EUR
    raw_folder: data/raw/investment_account
    iban: null
    extractor: scalable
```

The keys such as:

```yaml
main_checking:
investment_account:
```

are stable internal identifiers. They should not be changed casually once data has been imported.

### Required account fields

```yaml
institution:
name:
account_type:
raw_folder:
extractor:
```

Optional/common fields:

```yaml
currency:
iban:
```

`currency` defaults to `EUR` if omitted.

---

# Adding an account

1. Add the institution to `institutions` if it does not already exist.
2. Add an entry below `accounts`.
3. Create the configured `raw_folder`.
4. Place the supported PDF statements into that folder.
5. Start the application or run the import scan.

Example directory:

```text
data/raw/investment_account/
```

The importer scans configured folders and stores imported source-file metadata in the database.

---

# Import behavior

## Duplicate detection

Each imported PDF is identified by its SHA-256 hash.

If a document has already been imported, the same document is not imported again even if it has been renamed.

Conceptually:

$$
H = \operatorname{SHA256}(\text{file bytes})
$$

`H` is stored with the imported source file.

This prevents accidental duplicate imports.

---

## Import errors

Statement-specific failures are recorded in the import-error queue rather than terminating the complete folder scan.

Examples include:

- unsupported PDF layout
- malformed dates
- missing required fields
- incompatible statement format
- database insertion errors

This allows one problematic document to be investigated without preventing other statements from importing.

---

## Correction statements

Broker correction statements are treated as replacement statements rather than additional transactions.

For a correction covering the same statement period:

1. the old source document remains recorded for audit purposes;
2. economic rows belonging to the superseded statement are removed;
3. transactions from the correction become authoritative.

The application deliberately does **not** globally deduplicate broker transactions based only on amount, date, quantity, or description because legitimate transactions can be identical.

---

# Cash accounts

Cash-account statements provide:

- transactions;
- official account balances;
- statement dates.

Imported balances are stored as account snapshots.

A transaction amount is signed:

$$
A_i > 0
$$

for incoming funds and

$$
A_i < 0
$$

for outgoing funds.

For running transaction plots, the cumulative movement can be expressed as:

$$
C_n = \sum_{i=1}^{n} A_i
$$

Official statement balances remain preferable to reconstructing long-term balances solely from transaction totals.

---

# Broker accounts

Broker accounts contain both securities and cash.

The account value at time $t$ is:

$$
V_t = S_t + C_t
$$

where:

- $V_t$ = total portfolio value;
- $S_t$ = securities value;
- $C_t$ = broker cash.

---

## Securities value

For each instrument $j$:

$$
S_{j,t} = q_{j,t} P_{j,t}
$$

where:

- $q_{j,t}$ = quantity held;
- $P_{j,t}$ = latest available price on or before valuation date $t$.

Total securities value is:

$$
S_t = \sum_{j=1}^{N} q_{j,t}P_{j,t}
$$

Corporate actions such as stock splits must be applied to historical quantities before valuation.

---

# Broker holdings reconstruction

Where an official portfolio snapshot exists, it acts as an anchor.

Subsequent broker transactions are replayed from that point to reconstruct later holdings.

Conceptually:

$$
q_{j,t} = q_{j,a} + \sum_{i=a+1}^{t}\Delta q_{j,i}
$$

where $a$ is the snapshot anchor date.

If no snapshot exists but complete transaction history exists from account creation, holdings can be reconstructed from zero.

---

# Broker cash reconstruction

A reliable broker cash snapshot is used as the preferred cash anchor.

Cash at time $t$ is reconstructed as:

$$
C_t = C_a + \sum_{i=a+1}^{t} A_i
$$

where:

- $C_a$ = known cash at anchor date $a$;
- $A_i$ = cash effect of subsequent broker transactions.

Purchases, sales, distributions, taxes, fees, deposits, and withdrawals therefore all affect broker cash.

Internal transfers between owned accounts also affect the cash balance of each account, even though they do not represent new external investment capital.

---

# External contributions

Investment performance distinguishes between:

- external investor cash flows;
- internal portfolio activity.

External flows include genuine deposits and withdrawals.

Internal activity includes, for example:

- security purchases;
- security sales;
- dividends;
- distributions;
- fees;
- taxes;
- transfers between the user's own accounts.

Internal transfers are therefore excluded from performance contribution calculations.

Net external contribution is:

$$
C_{\mathrm{net}} = C_{\mathrm{deposit}} - C_{\mathrm{withdrawal}}
$$

---

# Invested capital

Where a known historical invested-capital basis exists:

$$ 
I_t = I_a + C_{\mathrm{net},a\rightarrow t}
$$

where:

- $I_a$ = invested capital at the known anchor;
- $C_{\mathrm{net},a\rightarrow t}$ = net external contributions after that anchor.

If no historical invested-capital basis exists, a reliable portfolio snapshot can instead define a performance-period capital basis:

$$
I_t^{\mathrm{period}} = V_a + C_{\mathrm{net},a\rightarrow t}
$$

This represents capital associated with the measured performance period rather than necessarily lifetime contributions since account inception.

---

# Gain / Loss

When invested capital is known:

$$
G_t = V_t - I_t
$$

where:

- $G_t$ = gain or loss;
- $V_t$ = current portfolio value;
- $I_t$ = invested capital.

For the broker overview:

$$
V_{\mathrm{total}} = \sum_{k=1}^{K}V_k
$$

$$
I_{\mathrm{total}} = \sum_{k=1}^{K}I_k
$$

and therefore:

$$
G_{\mathrm{total}} = \sum_{k=1}^{K}G_k =  V_{\mathrm{total}} - I_{\mathrm{total}}
$$

The combined Gain / Loss should therefore reconcile with the sum of the individual broker accounts.

---

# Simple return

Where applicable:

$$
R_{\mathrm{simple}} = \frac{G_t}{I_t}
$$

or as a percentage:

$$
R_{\mathrm{simple},\%} = 100 \frac{G_t}{I_t}
$$

Simple return does not account for the timing of contributions.

---

# Money-weighted return

Money-weighted return is calculated using XIRR.

The discount rate $r$ solves:

$$
\sum_{i=0}^{N}
\frac{CF_i}
{(1+r)^{(t_i-t_0)/365}}
=
0
$$

From the investor's perspective:

- opening portfolio value is negative;
- external deposits are negative;
- external withdrawals are positive;
- closing portfolio value is positive.

For example:

$$
CF_0=-V_0
$$

$$
CF_i=-D_i
$$

for deposits,

$$
CF_i=+W_i
$$

for withdrawals, and

$$
CF_N=+V_N
$$

for the final portfolio value.

The reported MWR is the annualized solution $r$.

### Important

Individual account MWR values cannot be added or meaningfully averaged.

Combined broker MWR is calculated from the combined portfolio valuation and combined dated external cash flows.

---

# Income and costs

Income includes applicable transaction types such as:

- dividends;
- distributions;
- interest;
- other classified investment income.

Fees and taxes are tracked separately.

A simplified net-income representation is:

$$
N = I + T - F
$$

where:

- $I$ = investment income;
- $T$ = signed tax transactions;
- $F$ = fees.

Taxes can include refunds, so tax values are not necessarily always negative.

---

# Partial valuations

Historical or current market prices may not exist for every instrument.

A portfolio valuation is marked as partial when one or more positions cannot be valued reliably.

For a partial valuation:

$$
V_{\mathrm{known}} = \sum_{j\in\mathrm{priced}} q_jP_j + C
$$

The true portfolio value is:

$$
V_{\mathrm{true}} = V_{\mathrm{known}} + \sum_{j\in\mathrm{unpriced}}q_jP_j
$$

The second term is unknown.

Therefore, Gain / Loss and MWR derived from a partial closing valuation should be interpreted as approximate and can underestimate the true result.

---

# Historical broker overview

Broker-account history is displayed as a stacked portfolio chart.

For each date:

$$
V_{\mathrm{portfolio},t} = \sum_{k=1}^{K} V_{k,t}
$$

Each stacked layer represents one investment account, making the contribution of individual accounts visible while retaining the total portfolio trend.

---

# Investment forecast

The broker overview includes forward projections for:

- $5\%$ annual return;
- $7\%$ annual return;
- $10\%$ annual return.

The forecast horizon is selectable in five-year increments:

```text
5
10
15
20
25 years
```

Forecast points are calculated monthly.

The projection starts from the latest usable portfolio value.

---

## Average monthly savings rate

For each investment account, the application calculates the average external monthly contribution using up to the previous 12 available months.

Months without contributions count as zero.

For $N$ available months:

$$
\bar C = \frac{1}{N} \sum_{m=1}^{N}C_m
$$

where $C_m$ is the sum of qualifying external deposits during month $m$.

Internal transfers are excluded.

If fewer than 12 months of history exist, all available months are used.

The portfolio-level savings rate is:

$$
\bar C_{\mathrm{total}} = \sum_{k=1}^{K} \bar C_k
$$

---

# Inflation-adjusted savings

Future savings contributions increase by a default inflation assumption of:

$$
i=0.02
$$

or $2\%$ per year.

For base monthly contribution $\bar C$, the monthly contribution during forecast year $y$ is:

$$
C_y = \bar C(1+i)^y
$$

For forecast month $m$:

$$
y = \left\lfloor \frac{m-1}{12} \right\rfloor
$$

and therefore:

$$
C_m = \bar C (1+i)^{\left\lfloor \frac{m-1}{12} \right\rfloor}
$$

The contribution amount changes once every 12 forecast months.

---

# Monthly investment return

An annual return assumption $r_a$ is converted to an equivalent compounded monthly rate:

$$
r_m = (1+r_a)^{1/12}-1
$$

For example, the three current scenarios use:

$$
r_a\in \{0.05,\,0.07,\,0.10\}
$$

---

# Forecast recurrence

Let:

- $V_0$ = current account value;
- $r_m$ = monthly investment return;
- $C_m$ = inflation-adjusted monthly contribution.

The forecast evolves monthly according to:

$$
V_m = V_{m-1}(1+r_m) + C_m
$$

The current implementation therefore assumes that each month's existing portfolio first receives that month's investment return and the contribution is then added.

This recurrence is evaluated for every month up to the chosen horizon.

For a 5-year forecast:

$$
M=60
$$

For a 25-year forecast:

$$
M=300
$$

---

# Combined portfolio forecast

Each investment account is projected independently.

For scenario $r$:

$$
V_{\mathrm{portfolio},m}^{(r)}
=
\sum_{k=1}^{K}
V_{k,m}^{(r)}
$$

The overview therefore shows only three aggregate projection lines:

- 5% scenario;
- 7% scenario;
- 10% scenario.

This avoids cluttering the overview with three forecast curves for every individual account.

---

# Forecast interpretation

The forecast is a deterministic scenario calculation, not a statistical prediction.

It assumes:

- constant long-term nominal return within each scenario;
- constant contribution behavior except for the 2% annual escalation;
- no explicit future tax model;
- no future fee model beyond their indirect effect on the assumed return;
- no withdrawals unless reflected in a future recalculation;
- no market-volatility model;
- no sequence-of-returns simulation.

A 7% scenario therefore means:

> "What happens if the portfolio compounds at an effective nominal annual return of 7% while contributions continue according to the defined assumptions?"

It does **not** mean that the application estimates a 7% return as the most likely outcome.

---

# Forecast snapshots

The current forecast is always recalculated from the latest available portfolio data.

Saving a forecast snapshot does not freeze or replace the live forecast.

A saved snapshot stores:

- snapshot date;
- selected forecast horizon;
- inflation assumption;
- savings lookback period;
- account values;
- calculated average monthly savings;
- all monthly projected values;
- each return scenario.

This allows an old forecast to be compared with later actual results.

---

## Actual vs. historical forecast

The default comparison uses the saved 7% base scenario.

If a historical snapshot predicted portfolio value:

$$
V_{\mathrm{predicted},t}
$$

and the actual portfolio later has value:

$$
V_{\mathrm{actual},t}
$$

then the absolute difference is:

$$
\Delta V_t = V_{\mathrm{actual},t} - V_{\mathrm{predicted},t}
$$

and the percentage difference is:

$$
\Delta V_{t,\%} = 100 \frac{V_{\mathrm{actual},t} - V_{\mathrm{predicted},t}}{V_{\mathrm{predicted},t} }
$$

A positive value means the actual portfolio is ahead of the saved base forecast.

Because every monthly forecast point is stored, comparison does not need to wait until the complete forecast horizon has elapsed.

---

# Internal transfers

Transfers between the user's own accounts require special treatment.

Example:

```text
Checking account  ->  Broker account
```

This is:

- an outflow from the cash account;
- an inflow into broker cash;
- but not necessarily new wealth when calculating total personal assets.

Similarly, broker-to-broker or broker-to-savings movements should not automatically count as new external investment contributions.

The transfer matcher is used to identify corresponding account movements.

Run it manually with:

```bash
uv run python -m finance_tracker.transfer_matcher
```

---

# Market data

Broker valuations use locally cached security prices.

Historical valuation uses the latest cached price available on or before the requested date.

If:

$$
t_p \le t_v
$$

where:

- $t_p$ = available price date;
- $t_v$ = requested valuation date,

the latest suitable $t_p$ is selected.

Missing prices cause a valuation to be marked partial rather than silently assigning an artificial price.

---

# Data dates

The application distinguishes between:

- the current calendar date;
- the latest imported account activity;
- the latest official snapshot;
- the latest available security price.

The broker state should not be advanced beyond the latest imported transaction/snapshot date merely because newer market prices exist.

This avoids combining future market prices with holdings that have not yet incorporated later purchases or sales.

---

# Database

The default database is SQLite:

```text
data/finance.db
```

Important tables include:

```text
institutions
accounts
source_files
transactions
account_snapshots

instruments
broker_transactions
security_prices
broker_snapshots
broker_snapshot_positions

transfers
import_errors

broker_forecast_snapshots
broker_forecast_snapshot_accounts
broker_forecast_snapshot_points
```

The forecast tables preserve historical forecasts independently from the live portfolio calculation.

---

# Backups

The database contains the application's complete imported financial history.

Back it up before:

- manual SQL changes;
- schema migrations;
- large importer changes;
- transaction cleanup.

Example on PowerShell:

```powershell
Copy-Item data\finance.db data\finance_backup.db
```

The database file should not normally be committed to Git.

---

# Updating account configuration

`sync_accounts()` adds configured institutions and accounts that do not yet exist.

Account keys should therefore be treated as permanent identifiers.

Changing a YAML key does not automatically migrate existing financial records to a differently named account.

---

# Quarterly broker reports

Quarterly statements can provide authoritative valuation anchors containing:

- portfolio value;
- securities value;
- cash;
- quantities;
- statement prices;
- fees;
- income;
- cash flows;
- trades;
- performance information.

These snapshots are especially useful when complete transaction history is unavailable.

The database supports:

```text
quarterly_folder
quarterly_extractor
```

for broker accounts.

If the local version of `sync_accounts()` does not yet synchronize these optional YAML fields, they must be configured separately or support should be added to the synchronization function before relying on YAML-only quarterly configuration.

---

# Manual snapshots

Some investment accounts cannot be fully reconstructed from supported PDF formats.

Such accounts can use manually entered snapshots.

Manual snapshots provide authoritative values without requiring artificial transaction history.

This is preferable to inventing historical purchases or cash flows that are not documented.

---

# Development

Syntax-check a modified module:

```bash
uv run python -m py_compile src/finance_tracker/<module>.py
```

Run the application locally:

```bash
uv run streamlit run app.py
```

Run an extractor test directly:

```bash
uv run python tests/<extractor_test>.py
```

Rebuild Docker:

```bash
docker compose up -d --build
```

---

# Troubleshooting

## A statement is not imported

Check:

1. the PDF is inside the configured `raw_folder`;
2. the configured extractor matches the document format;
3. the PDF has not already been imported under the same SHA-256 hash;
4. the file appears in `import_errors`;
5. the extractor works when run directly against that PDF.

---

## A broker value is marked partial

Typical causes:

- missing historical price;
- unresolved instrument mapping;
- incomplete transaction history;
- unavailable cash anchor.

Inspect the affected holdings and market-data details before manually correcting the database.

---

## Cash does not match the broker website

Check whether the most recent statement contains all purchases funded by the latest deposits.

A deposit imported at the end of one statement period may remain as broker cash until the purchase appears in the following statement.

The reconstructed cash can therefore correctly represent the latest imported ledger while differing from the broker's more recent live balance.

---

## Gain / Loss does not equal simple transaction profit

Gain / Loss is based on portfolio value and invested capital:

$$
G=V-I
$$

It is not simply:

$$
\text{sales} - \text{purchases}
$$

because the portfolio may still contain unrealized holdings, distributions, fees, taxes, and cash.

---

## Combined MWR does not equal the average account MWR

This is expected.

MWR depends on both the size and timing of cash flows.

Therefore:

$$
R_{\mathrm{combined}} \ne \frac{1}{K} \sum_{k=1}^{K}R_k
$$

in general.

The combined value must be solved from the portfolio's combined XIRR cash-flow equation.

---

# Privacy and security

Financial PDFs, account identifiers, IBANs, transaction histories, and the SQLite database are sensitive information.

Recommended practices:

- keep `data/` outside version control;
- do not commit `finance.db`;
- do not commit real account configuration to a public repository;
- use a sanitized example configuration for documentation;
- back up the database separately;
- restrict access to raw statement directories;
- review files before sharing logs or screenshots.

A public repository should contain only fictional sample account details.

---

# Current limitations

The application is intentionally statement-driven.

It is not currently intended to be:

- a real-time brokerage API;
- a trading platform;
- an accounting system;
- a tax-return engine;
- a guaranteed source of broker-exact performance numbers;
- a probabilistic investment forecasting engine.

Results depend on:

- imported statement completeness;
- correct transaction classification;
- reliable account snapshots;
- instrument mapping;
- available market prices.

For financial decisions, calculated values should be treated as analytical aids and reconciled against authoritative bank or broker records where appropriate.