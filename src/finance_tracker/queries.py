import pandas as pd
from sqlalchemy import text
from finance_tracker.db import engine

def load_accounts() -> pd.DataFrame:
    """
    Load all configured accounts from the database.

    Returns:
        DataFrame containing the account information.
    """
    with engine.connect() as connection:
        return pd.read_sql(
            text("""
                SELECT
                    accounts.id,
                    accounts.name,
                    accounts.account_type,
                    accounts.currency,
                    institutions.name AS institution
                FROM accounts
                JOIN institutions
                    ON accounts.institution_id = institutions.id
                ORDER BY accounts.id
            """),
            connection,
        )


def load_transactions(account_id: int) -> pd.DataFrame:
    """
    Load all transactions for an account.

    Args:
        account_id: Database ID of the account.

    Returns:
        DataFrame containing the account transactions.
    """
    with engine.connect() as connection:
        return pd.read_sql(
            text("""
                SELECT
                    date,
                    description,
                    amount
                FROM transactions
                WHERE account_id = :account_id
                ORDER BY date, id
            """),
            connection,
            params={"account_id": account_id},
            parse_dates=["date"],
        )


def load_balances(account_id: int) -> pd.DataFrame:
    """
    Load all balance snapshots for an account.

    Args:
        account_id: Database ID of the account.

    Returns:
        DataFrame containing the account balance snapshots.
    """
    with engine.connect() as connection:
        return pd.read_sql(
            text("""
                SELECT
                    date,
                    value
                FROM account_snapshots
                WHERE account_id = :account_id
                ORDER BY date
            """),
            connection,
            params={"account_id": account_id},
            parse_dates=["date"],
        )

