# Finance Tracker

**A private, self-hosted dashboard for your bank accounts and investment portfolio.**

Import supported PDF statements, follow account balances and portfolio performance, and explore long-term investment scenarios — without uploading your financial documents to a hosted finance service.

Built with **Python · Streamlit · SQLite · Plotly**. Runs locally on your computer or with Docker Compose.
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

## Quick start

**Requirements:** Git, [uv](https://docs.astral.sh/uv/) and **Python 3.14** (installed automatically by uv if configured to do so). For the container option, Docker with Compose is required.

```bash
git clone https://github.com/JPorstmann/finance_tracker.git
cd finance_tracker
uv sync --frozen
```

Configure accounts using the **fictional example**:

```bash
cp config/accounts.example.yaml config/accounts.yaml
```

On Windows PowerShell, use `Copy-Item config/accounts.example.yaml config/accounts.yaml` instead. Edit `config/accounts.yaml` to match your institutions, extractors and statement folders. Keep stable account keys unchanged once data is imported.

Initialize the database and start the app:

```bash
uv run alembic upgrade head
uv run streamlit run app.py
```

Open the address Streamlit prints in your terminal (typically `http://localhost:8501`). Place supported PDF statements in the `raw_folder` configured for each account, then run the application's import action.

### Docker

After creating `config/accounts.yaml` as above:

```bash
docker compose up -d --build
```

With the included Caddy configuration, open **http://finance.localhost**. Port **80** on the host must be free. Docker starts Alembic before Streamlit; the SQLite file and statements remain under the mounted `data/` directory. To check startup, run `docker compose logs -f finance`.

Avoid opening the same SQLite database from local Streamlit and the Docker app at the same time.

## Your data and privacy

- Financial documents, imported transactions and the default SQLite database (`data/finance.db`) are stored locally.
- `config/accounts.yaml`, `.env` and `data/` are private and should never be committed or included in screenshots.
- **Market-data features may contact external providers** to retrieve security prices or metadata. Local storage does not mean the app never uses the network.
- Keep regular backups of `data/` and your private configuration; this is **not** a tax, trading or brokerage service.

See [Privacy & security](docs/PRIVACY.md) for limitations and handling recommendations.

## Documentation

- [Technical reference](docs/TECHNICAL_REFERENCE.md) — imports, accounting calculations, forecasts, limitations and troubleshooting
- [Screenshot guidelines](docs/SCREENSHOTS.md) — preparing safe examples for the public README
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## Development

```bash
uv sync --frozen
uv run pytest tests -q
```

Finance Tracker is being prepared for **v1.0.0**. Supported features and outputs depend on the completeness of imported statements, snapshots and price data. Forecast scenarios are illustrations, not investment predictions.
