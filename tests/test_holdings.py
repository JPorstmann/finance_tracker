import os

import pandas as pd

from finance_tracker.paths import TEST_FINANCE_DB


os.environ["FINANCE_DB_URL"] = (
    f"sqlite:///{TEST_FINANCE_DB.as_posix()}"
)

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.holdings import reconstruct_holdings


def _load_broker_accounts() -> list[dict]:
    """
    Load broker accounts from the test database.

    Returns:
        Broker account rows.
    """
    with engine.connect() as connection:
        return connection.execute(
            text(
                """
                SELECT
                    id,
                    key,
                    name
                FROM accounts
                WHERE account_type = 'broker'
                ORDER BY id
                """
            )
        ).mappings().all()


def _validate_holdings(
    account_name: str,
    holdings: pd.DataFrame,
) -> None:
    """
    Validate reconstructed holding consistency.

    Args:
        account_name: Broker account display name.
        holdings: Reconstructed holdings DataFrame.
    """
    if holdings.empty:
        return

    assert holdings["instrument_id"].notna().all(), (
        f"Missing instrument ID for {account_name}"
    )

    assert holdings["isin"].notna().all(), (
        f"Missing ISIN for {account_name}"
    )

    assert (holdings["quantity"] > 0).all(), (
        f"Non-positive quantity found for {account_name}"
    )

    assert (holdings["cost_basis"] >= 0).all(), (
        f"Negative cost basis found for {account_name}"
    )

    assert (holdings["average_cost"] >= 0).all(), (
        f"Negative average cost found for {account_name}"
    )


def _print_holdings(
    account_name: str,
    holdings: pd.DataFrame,
) -> None:
    """
    Print reconstructed holdings.

    Args:
        account_name: Broker account display name.
        holdings: Reconstructed holdings DataFrame.
    """
    print()
    print(account_name)
    print("=" * len(account_name))

    if holdings.empty:
        print("No holdings reconstructed.")
        return

    for holding in holdings.itertuples(index=False):
        print(
            f"{holding.name} | "
            f"{holding.isin} | "
            f"Qty: {holding.quantity:.6f} | "
            f"Cost basis: {holding.cost_basis:.2f} € | "
            f"Avg cost: {holding.average_cost:.4f} €"
        )


def main() -> None:
    """
    Test broker holding reconstruction.
    """
    if not TEST_FINANCE_DB.exists():
        raise FileNotFoundError(
            f"Test database not found: {TEST_FINANCE_DB}\n"
            "Run tests/test_import.py first."
        )

    broker_accounts = _load_broker_accounts()

    if not broker_accounts:
        raise RuntimeError(
            "No broker accounts found in the test database."
        )

    print("Broker holding reconstruction")
    print("=============================")

    for account in broker_accounts:
        holdings = reconstruct_holdings(
            account_id=account["id"],
        )

        _validate_holdings(
            account_name=account["name"],
            holdings=holdings,
        )

        _print_holdings(
            account_name=account["name"],
            holdings=holdings,
        )

    print()
    print("Holding reconstruction completed successfully.")


if __name__ == "__main__":
    main()