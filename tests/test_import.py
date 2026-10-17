import os
from pathlib import Path

from finance_tracker.paths import TEST_FINANCE_DB

# Use a separate database for the integration test.
TEST_FINANCE_DB.parent.mkdir(parents=True, exist_ok=True)

os.environ["FINANCE_DB_URL"] = f"sqlite:///{TEST_FINANCE_DB.as_posix()}"

from sqlalchemy import text

from finance_tracker.config import sync_accounts
from finance_tracker.db import engine, init_db
from finance_tracker.importer import scan_new_files


def main() -> None:
    """
    Create a test database and import configured account statements.
    """
    # Start with a clean test database.
    if TEST_FINANCE_DB.exists():
        TEST_FINANCE_DB.unlink()

    init_db()
    sync_accounts()

    imported_files = scan_new_files()

    with engine.connect() as connection:
        accounts = connection.execute(
            text("SELECT id, key, name, iban FROM accounts")
        ).mappings().all()

        source_files = connection.execute(
            text("SELECT account_id, filename FROM source_files")
        ).mappings().all()

        transactions = connection.execute(
            text("SELECT COUNT(*) FROM transactions")
        ).scalar_one()

        snapshots = connection.execute(
            text("SELECT COUNT(*) FROM account_snapshots")
        ).scalar_one()

        broker_transactions = connection.execute(
            text("SELECT COUNT(*) FROM broker_transactions")
        ).scalar_one()

        instruments = connection.execute(
            text("SELECT COUNT(*) FROM instruments")
        ).scalar_one()

        broker_snapshots = connection.execute(
            text("SELECT COUNT(*) FROM broker_snapshots")
        ).scalar_one()

        broker_rows = connection.execute(
            text(
                """
                SELECT
                    broker_transactions.id,
                    broker_transactions.transaction_type,
                    broker_transactions.quantity,
                    broker_transactions.amount,
                    instruments.isin,
                    instruments.name
                FROM broker_transactions
                LEFT JOIN instruments
                    ON broker_transactions.instrument_id = instruments.id
                ORDER BY broker_transactions.booking_date,
                         broker_transactions.id
                """
            )
        ).mappings().all()

        duplicate_isins = connection.execute(
            text(
                """
                SELECT isin, COUNT(*) AS count
                FROM instruments
                GROUP BY isin
                HAVING COUNT(*) > 1
                """
            )
        ).mappings().all()

        assert not duplicate_isins, f"Duplicate instruments found: {duplicate_isins}"

    print(f"Accounts:       {len(accounts)}")
    print(f"Files imported: {imported_files}")
    print(f"Transactions:   {transactions}")
    print(f"Snapshots:      {snapshots}")
    print(f"Broker tx:      {broker_transactions}")
    print(f"Instruments:    {instruments}")
    print(f"Broker snaps:   {broker_snapshots}")

    print("\nAccounts:")
    for account in accounts:
        print(f"  {account['id']}: {account['name']} ({account['key']})")

    print("\nBroker transactions:")
    for row in broker_rows:
        print(
            f"  {row['transaction_type']}: "
            f"{row['quantity']} | "
            f"{row['amount']} € | "
            f"{row['isin']} | "
            f"{row['name']}"
        )

    print("\nImported files:")
    for source_file in source_files:
        print(
            f"  Account {source_file['account_id']}: "
            f"{source_file['filename']}"
        )


if __name__ == "__main__":
    main()