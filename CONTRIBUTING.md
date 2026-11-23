# Contributing

Thanks for considering a contribution to Finance Tracker.

Before submitting a change, open an issue describing the problem or proposed improvement. For new statement formats, provide **synthetic or thoroughly anonymized examples only**; never attach real bank statements, account numbers, card details or API credentials.

## Local checks

```bash
uv sync --frozen
uv run pytest tests -q
```

Keep changes focused, add regression tests for accounting or import behavior, and explain assumptions and limitations in the pull request. Do not commit `data/`, `config/accounts.yaml`, `.env`, credentials or generated reports.

Changes affecting the schema should use Alembic migrations. Avoid introducing dependencies or replacing existing behavior without a documented reason.
