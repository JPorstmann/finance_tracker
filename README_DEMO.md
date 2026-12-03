# Finance Tracker — fictional screenshot demo

This package contains **100% invented financial data**. It is not a masked copy of private accounts. The database uses the `v1_0_0_baseline` Alembic schema from the provided repository snapshot and includes five fictional accounts, 276 bank/card transactions, 151 broker transactions, and 69 synthetic price observations.

## Recommended: use a separate clone

In PowerShell, **from inside your real** `finance_tracker` repository:

```powershell
git clone . ../finance_tracker_demo
cd ../finance_tracker_demo
```

Choose a destination that **does not already exist** and contains `demo` in its path. Never run this in your working private Finance Tracker checkout.

Unzip the demo package into that *new clone*, preserving its `data/`, `config/` and `scripts/` paths. Because this package includes a ready-made database, **do not run the generator first**.

Verify that `config/accounts.yaml` contains only fictional account names. Launch:

```powershell
.\scripts\start_demo.ps1
```

Open **http://localhost:8502**. Use the app's Overview, Broker Accounts, and Forecast screens for screenshots; the data is synthetic. Stop with Ctrl+C. The script clears `FINANCE_DB_URL` when it exits.

## Regenerate from source

To make the exact same data from scratch, in a **different fresh clean clone** with *no* `config/accounts.yaml` and *no* `data/demo.db`, copy `scripts/create_demo_database.py` into that clone and run:

```powershell
uv run python scripts/create_demo_database.py
.\scripts\start_demo.ps1
```

The generator intentionally refuses to overwrite an existing account configuration or database and initializes schema using Alembic. The demo is deterministic, with data from January 2025 to November 20, 2026.

## Privacy and implementation notes

- Do not copy the demo configuration over your actual `config/accounts.yaml`.
- Do not run `start_demo.ps1` against your main repository. It checks for demo account keys and the folder name.
- The demo's synthetic prices use the local `demo` provider and contain no real market data. The app may still have other network-capable functionality, so don't treat Demo Mode as a general offline/security sandbox.
- This database contains fictional identifiers (`DEMO...`), invented instrument names, and no personal details.
- The database and active config should stay Git-ignored; commit **screenshots only**, not the populated DB.
- The generator was checked against the repository uploaded earlier in our conversation. Recent application changes may require validation in your current working tree.
