# Fictional demo

The demo is a reproducible showcase of the **real** Finance Tracker application, not a mockup or a masking layer. The database contains invented financial history for five accounts and three fictional securities, with synthetic prices and **no real financial records**.

## Run it

From the repository root, install dependencies and launch:

**Linux / macOS**

```bash
uv sync --frozen
uv run python scripts/run_demo.py
```

**Windows (PowerShell or terminal)**

```powershell
uv sync --frozen
uv run python scripts/run_demo.py
```

The launcher is written in Python and works on **Linux, macOS, and Windows**; no `.ps1` or `.sh` script is required.

Open http://localhost:8502. Exit using Ctrl+C.

To generate the dataset again from source:

```bash
uv run python scripts/run_demo.py --rebuild
```

To use a different port:

```bash
uv run python scripts/run_demo.py --port 8503
```

## Where does it put the data?

The launcher copies only application code, Alembic migrations, static assets, and the demo generator into `data/demo_runtime/`. It creates *separate* `config/accounts.yaml` and `data/demo.db` files **inside that workspace**, then launches Streamlit using that workspace's code and database.

Your existing `config/accounts.yaml`, `data/finance.db`, real statements, and environment variables are not modified. The launcher starts Streamlit on `127.0.0.1`, without Caddy or a Docker port mapping. It also rejects an existing runtime directory unless it has the demo marker. The `--rebuild` option replaces **only** a marked demo workspace.

Because `data/` is Git-ignored and excluded from Docker builds, the generated database is not committed or included in the production image. Commit `demo/demo_accounts.yaml`, the two Python scripts, and the README instead.

## Source files

- `demo/demo_accounts.yaml` — exclusively invented account configuration
- `scripts/create_demo_database.py` — deterministic Alembic-backed seed generator, with overwrite protection
- `scripts/run_demo.py` — isolated workspace and Streamlit launcher

The generated records represent a fixed 2025–2026 period, so historical screenshots are repeatable. Values may differ from current live market data because **no real securities are used**.

## Boundaries

The demo isolation protects the local financial data used by this launcher. Finance Tracker still contains optional network-capable market-data functionality; the demo is not a guarantee of offline operation. Do not use the demo for real financial imports or persist sensitive information in its database.
