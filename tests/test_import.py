import os
from pathlib import Path

# Use a separate database for the integration test.
TEST_DB = Path("data/test_finance.db")
os.environ["FINANCE_DB_URL"] = f"sqlite:///{TEST_DB.as_posix()}"

from sqlalchemy import text

from finance_tracker.config import sync_accounts
from finance_tracker.db import engine, init_db
from finance_tracker.importer import scan_new_files


def main() -> None:
    """
    Create a test database and import configured account statements.
    """
    # Start with a clean test database.
    if TEST_DB.exists():
        TEST_DB.unlink()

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

    print(f"Accounts:       {len(accounts)}")
    print(f"Files imported: {imported_files}")
    print(f"Transactions:   {transactions}")
    print(f"Snapshots:      {snapshots}")

    print("\nAccounts:")
    for account in accounts:
        print(f"  {account['id']}: {account['name']} ({account['key']})")

    print("\nImported files:")
    for source_file in source_files:
        print(
            f"  Account {source_file['account_id']}: "
            f"{source_file['filename']}"
        )


if __name__ == "__main__":
    main()