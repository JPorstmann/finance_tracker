# Finance Tracker

**A private, self-hosted dashboard for bank accounts and investments.**

Explore account balances, investment performance, allocations, and long-term portfolio scenarios. Import supported PDF statements and keep your financial records on your own computer.

**Python · Streamlit · SQLite · Plotly · Docker**

## Preview

#### Sample overview of all available accounts
![Finance Tracker overview with synthetic accounts](docs/images/overview.png)

#### Sample overview of investment accounts with forecast
![Finance Tracker overview with synthetic accounts](docs/images/forecast.png)

#### Sample overview of investment accounts with forecast
![Finance Tracker overview with synthetic accounts](docs/images/broker_account.png)
## What you can do

- **One view of your finances:** Track checking, savings, credit-card and supported broker accounts.
- **Import statements:** Read supported bank and broker PDFs, detect duplicate files and review import errors.
- **Understand your portfolio:** Reconstruct holdings and broker cash, review allocation, income, fees, taxes and money-weighted returns.
- **Follow history:** Compare historical account and broker values, including transfers between your own accounts.
- **Explore scenarios:** Project portfolio values at 5%, 7% and 10% annual returns, with selectable horizons from **1–5, 10, 15, 20 or 25 years**. Select **Current** for history without a forecast; save snapshots for later comparison.

### Supported statement formats

| Institution / type | Supported input |
|---|---|
| Sparkasse | Checking and savings statements |
| DKB | Checking and credit-card statements |
| Scalable Capital | Brokerage statements, quarterly reports and savings/cash statements |
| Deka | Quarterly investment reports |
| Manually maintained investment accounts | Manual snapshots / contribution matching |

**Important:** PDF extraction is format-specific. Support for one provider's statement does not guarantee support for every version of its PDF.

## Try the demo — no financial statements required

The demo runs the **real application** with five fictional accounts, transaction history, and synthetic investment prices. It generates an isolated database under `data/demo_runtime/` and **does not use your personal accounts or database**.

Requires [uv](https://docs.astral.sh/uv/) and Python 3.14 (uv can install a suitable Python version).

**Linux / macOS (terminal):**

```bash
uv sync --frozen
uv run python scripts/run_demo.py
```

**Windows (PowerShell or terminal):**

```powershell
uv sync --frozen
uv run python scripts/run_demo.py
```

`run_demo.py` is a **cross-platform Python launcher**, not a PowerShell script. The command is identical on Linux and Windows.

Open **http://localhost:8502**. Stop with Ctrl+C. Run with `--rebuild` to regenerate the fictional dataset, or `--port 8503` if port 8502 is in use.

[Demo setup and safety details](docs/DEMO.md)

## Install with your own data

Prerequisites: Git, [uv](https://docs.astral.sh/uv/), and Python 3.14. For containers, Docker Compose is required.

**Linux / macOS:**

```bash
git clone https://github.com/JPorstmann/finance_tracker.git
cd finance_tracker
uv sync --frozen
cp config/accounts.example.yaml config/accounts.yaml
# Edit config/accounts.yaml with your accounts and statement folders.
uv run alembic upgrade head
uv run streamlit run app.py
```

**Windows (PowerShell):**

```powershell
git clone <YOUR-REPOSITORY-URL>
cd finance_tracker
uv sync --frozen
Copy-Item config/accounts.example.yaml config/accounts.yaml
# Edit config/accounts.yaml with your accounts and statement folders.
uv run alembic upgrade head
uv run streamlit run app.py
```

Streamlit normally opens at **http://localhost:8501**. Put statements in each account's configured `raw_folder` and use the import controls in the app.

**Docker:** After creating `config/accounts.yaml`, run `docker compose up -d --build` and visit **http://finance.localhost**. The default standalone Caddy service requires host port 80 to be free. Docker applies Alembic migrations before starting Streamlit.

## Your data and privacy

Financial records and the SQLite database are local. **Market-data lookups can contact external services** to resolve prices and security metadata. Never commit `data/`, private `config/accounts.yaml`, or `.env`. Back up your private data separately from Git.

[Privacy and security](docs/PRIVACY.md) · [Technical reference](docs/TECHNICAL_REFERENCE.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

Forecasts are illustrative scenarios, not investment advice. Finance Tracker is not a brokerage, bank, or tax service.
