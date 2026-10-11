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


def load_transactions(
    account_id: int,
    end_date: str | None = None,
) -> pd.DataFrame:
    """
    Load account transactions required to calculate the selected period.

    Args:
        account_id: Database ID of the account.
        end_date: Optional inclusive end date in YYYY-MM-DD format.

    Returns:
        Transaction DataFrame ordered by date.
    """
    query = """
        SELECT date, description, amount
        FROM transactions
        WHERE account_id = :account_id
    """

    params = {"account_id": account_id}

    if end_date is not None:
        query += " AND date <= :end_date"
        params["end_date"] = end_date

    query += " ORDER BY date, id"

    with engine.connect() as connection:
        return pd.read_sql(
            text(query),
            connection,
            params=params,
            parse_dates=["date"],
        )


def load_balances(
    account_id: int,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """
    Load balance snapshots required for the selected period.

    The latest snapshot at or before the selected start date is retained so the
    account plot can calculate the opening balance correctly.

    Args:
        account_id: Database ID of the account.
        start_date: Optional inclusive start date in YYYY-MM-DD format.
        end_date: Optional inclusive end date in YYYY-MM-DD format.

    Returns:
        Balance DataFrame ordered by date.
    """
    query = """
        SELECT date, value
        FROM account_snapshots
        WHERE account_id = :account_id
    """

    params = {"account_id": account_id}

    if end_date is not None:
        query += " AND date <= :end_date"
        params["end_date"] = end_date

    query += " ORDER BY date"

    with engine.connect() as connection:
        balance_df = pd.read_sql(
            text(query),
            connection,
            params=params,
            parse_dates=["date"],
        )

    if balance_df.empty or start_date is None:
        return balance_df

    start_timestamp = pd.Timestamp(start_date)

    previous_snapshot = balance_df[balance_df["date"] <= start_timestamp].tail(1)
    later_snapshots = balance_df[balance_df["date"] > start_timestamp]

    return (
        pd.concat([previous_snapshot, later_snapshots])
        .drop_duplicates()
        .sort_values("date")
        .reset_index(drop=True)
    )

def load_pending_transfers() -> pd.DataFrame:
    """Load transfers awaiting review."""
    return load_transfers("pending")

def load_confirmed_transfers() -> pd.DataFrame:
    """Load confirmed transfers."""
    return load_transfers("confirmed")

def load_rejected_transfers() -> pd.DataFrame:
    """Load rejected transfers."""
    return load_transfers("rejected")

def load_transfers(status: str) -> pd.DataFrame:
    """
    Load transfers with the selected review status.

    Args:
        status: Transfer status to load.

    Returns:
        Transfer DataFrame.
    """
    valid_statuses = {"pending", "confirmed", "rejected"}

    if status not in valid_statuses:
        raise ValueError(f"Invalid transfer status: {status}")

    query = text("""
        SELECT
            transfers.id,
            transfers.amount,
            transfers.confidence,
            transfers.match_method,

            source.date AS source_date,
            source.description AS source_description,
            source.amount AS source_amount,
            source_account.name AS source_account,

            destination.date AS destination_date,
            destination.description AS destination_description,
            destination.amount AS destination_amount,
            destination_account.name AS destination_account

        FROM transfers

        JOIN transactions AS source
            ON transfers.source_transaction_id = source.id

        JOIN accounts AS source_account
            ON source.account_id = source_account.id

        JOIN transactions AS destination
            ON transfers.destination_transaction_id = destination.id

        JOIN accounts AS destination_account
            ON destination.account_id = destination_account.id

        WHERE transfers.status = :status

        ORDER BY source.date DESC, transfers.id DESC
    """)

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            params={"status": status},
            parse_dates=["source_date", "destination_date"],
        )

def load_transfer_flows(start_date: str | None = None, end_date: str | None = None) -> pd.DataFrame:
    """
    Aggregate confirmed transfers between owned accounts.

    Args:
        start_date: Optional inclusive start date in YYYY-MM-DD format.
        end_date: Optional inclusive end date in YYYY-MM-DD format.

    Returns:
        Aggregated transfer flows.
    """
    query = """
        SELECT
            source_account.id AS source_account_id,
            source_account.name AS source_account,
            destination_account.id AS destination_account_id,
            destination_account.name AS destination_account,
            COUNT(transfers.id) AS transfer_count,
            SUM(transfers.amount) AS total_amount

        FROM transfers

        JOIN transactions AS source
            ON transfers.source_transaction_id = source.id

        JOIN accounts AS source_account
            ON source.account_id = source_account.id

        JOIN transactions AS destination
            ON transfers.destination_transaction_id = destination.id

        JOIN accounts AS destination_account
            ON destination.account_id = destination_account.id

        WHERE transfers.status = 'confirmed'
    """

    params = {}

    if start_date is not None:
        query += " AND source.date >= :start_date"
        params["start_date"] = start_date

    if end_date is not None:
        query += " AND source.date <= :end_date"
        params["end_date"] = end_date

    query += """
        GROUP BY
            source_account.id,
            source_account.name,
            destination_account.id,
            destination_account.name

        ORDER BY total_amount DESC
    """

    with engine.connect() as connection:
        return pd.read_sql(text(query), connection, params=params)