# Privacy and security

Finance Tracker is a **local-first** application. Its default SQLite database, imported statements, account configuration and reports are stored in local directories controlled by the user.

## What stays local by default

- Financial PDFs and imported transaction history in `data/`
- SQLite database at `data/finance.db` unless configured otherwise
- Private account definitions in `config/accounts.yaml`
- Optional API credentials in environment variables or a local `.env` file

## Network access

The dashboard is local, but **security-price and instrument-metadata lookup can use external providers**. Requests may include security identifiers, symbols or other lookup metadata. Review your network and provider settings if strict offline operation is required. The app is not marketed as an offline-only tool.

## Recommended precautions

- Do not commit account configuration, databases, raw statements, `.env` or credentials to Git.
- Do not publish screenshots containing real balances, account IDs, filenames, transaction descriptions or IBANs.
- Back up the database and account configuration securely and separately from Git.
- Keep Docker's published web port bound to `127.0.0.1` for local access; do not expose it to the internet without proper security controls.
- Treat downloaded PDFs and manually edited database records as potentially sensitive.

## Limitations

This is a personal finance dashboard, not a banking integration, trading platform, tax engine or professionally audited accounting system. Imported statement completeness and external price availability affect reported values. Forecast scenarios are illustrative and are not investment advice.
