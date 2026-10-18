from datetime import date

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


def load_transfers(
    status: str,
) -> pd.DataFrame:
    """
    Load transfers with the selected review status.

    Args:
        status: Transfer status to load.

    Returns:
        Transfer DataFrame.
    """
    valid_statuses = {
        "pending",
        "confirmed",
        "rejected",
    }

    if status not in valid_statuses:
        raise ValueError(
            f"Invalid transfer status: {status}"
        )

    query = text(
        """
        SELECT
            transfers.id,
            transfers.amount,
            transfers.confidence,
            transfers.match_method,

            COALESCE(
                source_cash.date,
                source_broker.booking_date
            ) AS source_date,

            COALESCE(
                source_cash.description,
                source_broker.description
            ) AS source_description,

            COALESCE(
                source_cash.amount,
                source_broker.amount
            ) AS source_amount,

            source_account.name AS source_account,

            COALESCE(
                destination_cash.date,
                destination_broker.booking_date
            ) AS destination_date,

            COALESCE(
                destination_cash.description,
                destination_broker.description
            ) AS destination_description,

            COALESCE(
                destination_cash.amount,
                destination_broker.amount
            ) AS destination_amount,

            destination_account.name AS destination_account

        FROM transfers

        LEFT JOIN transactions AS source_cash
            ON transfers.source_transaction_id = source_cash.id

        LEFT JOIN broker_transactions AS source_broker
            ON transfers.source_broker_transaction_id = source_broker.id

        JOIN accounts AS source_account
            ON source_account.id = COALESCE(
                source_cash.account_id,
                source_broker.account_id
            )

        LEFT JOIN transactions AS destination_cash
            ON transfers.destination_transaction_id = destination_cash.id

        LEFT JOIN broker_transactions AS destination_broker
            ON transfers.destination_broker_transaction_id = destination_broker.id

        JOIN accounts AS destination_account
            ON destination_account.id = COALESCE(
                destination_cash.account_id,
                destination_broker.account_id
            )

        WHERE transfers.status = :status

        ORDER BY
            source_date DESC,
            transfers.id DESC
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            params={"status": status},
            parse_dates=[
                "source_date",
                "destination_date",
            ],
        )

def load_transfer_flows(
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """
    Aggregate confirmed transfers between owned accounts.

    Args:
        start_date: Optional inclusive start date.
        end_date: Optional inclusive end date.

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

        LEFT JOIN transactions AS source_cash
            ON transfers.source_transaction_id = source_cash.id

        LEFT JOIN broker_transactions AS source_broker
            ON transfers.source_broker_transaction_id = source_broker.id

        JOIN accounts AS source_account
            ON source_account.id = COALESCE(
                source_cash.account_id,
                source_broker.account_id
            )

        LEFT JOIN transactions AS destination_cash
            ON transfers.destination_transaction_id = destination_cash.id

        LEFT JOIN broker_transactions AS destination_broker
            ON transfers.destination_broker_transaction_id = destination_broker.id

        JOIN accounts AS destination_account
            ON destination_account.id = COALESCE(
                destination_cash.account_id,
                destination_broker.account_id
            )

        WHERE transfers.status = 'confirmed'
    """

    params = {}

    if start_date is not None:
        query += """
            AND COALESCE(
                source_cash.date,
                source_broker.booking_date
            ) >= :start_date
        """
        params["start_date"] = start_date

    if end_date is not None:
        query += """
            AND COALESCE(
                source_cash.date,
                source_broker.booking_date
            ) <= :end_date
        """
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
        return pd.read_sql(
            text(query),
            connection,
            params=params,
        )

def load_data_date_range() -> tuple[date | None, date | None]:
    """
    Load the complete date range available in the database.

    Returns:
        Earliest and latest available dates.
    """
    query = text(
        """
        SELECT
            MIN(date) AS start_date,
            MAX(date) AS end_date
        FROM (
            SELECT date FROM transactions
            UNION ALL
            SELECT date FROM account_snapshots
            UNION ALL
            SELECT booking_date AS date FROM broker_transactions
            UNION ALL
            SELECT date FROM broker_snapshots
        )
        """
    )

    with engine.connect() as connection:
        row = connection.execute(query).mappings().one()

    start_date = pd.to_datetime(row["start_date"]).date() if row["start_date"] else None
    end_date = pd.to_datetime(row["end_date"]).date() if row["end_date"] else None

    return start_date, end_date


def load_broker_snapshots(account_id: int) -> pd.DataFrame:
    """
    Load official broker snapshots for an account.

    Args:
        account_id: Database ID of the broker account.

    Returns:
        Broker snapshot DataFrame ordered by date.
    """
    query = text(
        """
        SELECT
            id,
            date,
            securities_value,
            cash_value,
            total_value,
            source
        FROM broker_snapshots
        WHERE account_id = :account_id
        ORDER BY date
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            params={"account_id": account_id},
            parse_dates=["date"],
        )


def load_latest_broker_snapshot(account_id: int) -> dict | None:
    """
    Load the latest official broker snapshot.

    Args:
        account_id: Database ID of the broker account.

    Returns:
        Latest broker snapshot or None.
    """
    query = text(
        """
        SELECT
            id,
            date,
            securities_value,
            cash_value,
            total_value,
            source
        FROM broker_snapshots
        WHERE account_id = :account_id
        ORDER BY date DESC
        LIMIT 1
        """
    )

    with engine.connect() as connection:
        row = connection.execute(
            query,
            {"account_id": account_id},
        ).mappings().first()

    return dict(row) if row is not None else None


def load_broker_snapshot_positions(snapshot_id: int) -> pd.DataFrame:
    """
    Load official positions from a broker snapshot.

    Args:
        snapshot_id: Broker snapshot database ID.

    Returns:
        Official snapshot positions.
    """
    query = text(
        """
        SELECT
            instruments.id AS instrument_id,
            instruments.isin,
            instruments.name,
            instruments.ticker,
            broker_snapshot_positions.quantity,
            broker_snapshot_positions.statement_price,
            broker_snapshot_positions.market_value,
            broker_snapshot_positions.currency
        FROM broker_snapshot_positions
        JOIN instruments
            ON instruments.id = broker_snapshot_positions.instrument_id
        WHERE broker_snapshot_positions.broker_snapshot_id = :snapshot_id
        ORDER BY broker_snapshot_positions.market_value DESC
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            params={"snapshot_id": snapshot_id},
        )


def load_broker_transactions(
    account_id: int,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """
    Load broker transactions for an account.

    Args:
        account_id: Database ID of the broker account.
        start_date: Optional inclusive start date.
        end_date: Optional inclusive end date.

    Returns:
        Broker transaction DataFrame.
    """
    query = """
        SELECT
            broker_transactions.booking_date,
            broker_transactions.transaction_type,
            broker_transactions.transaction_subtype,
            broker_transactions.description,
            broker_transactions.quantity,
            broker_transactions.amount,
            broker_transactions.fees,
            instruments.isin,
            instruments.name
        FROM broker_transactions
        LEFT JOIN instruments
            ON instruments.id = broker_transactions.instrument_id
        WHERE broker_transactions.account_id = :account_id
    """

    params = {"account_id": account_id}

    if start_date is not None:
        query += " AND broker_transactions.booking_date >= :start_date"
        params["start_date"] = start_date

    if end_date is not None:
        query += " AND broker_transactions.booking_date <= :end_date"
        params["end_date"] = end_date

    query += """
        ORDER BY
            broker_transactions.booking_date DESC,
            broker_transactions.id DESC
    """

    with engine.connect() as connection:
        return pd.read_sql(
            text(query),
            connection,
            params=params,
            parse_dates=["booking_date"],
        )


def load_instrument_metadata(
    instrument_ids: list[int] | None = None,
) -> pd.DataFrame:
    """
    Load cached instrument metadata.

    Args:
        instrument_ids: Optional instrument IDs to restrict the result.

    Returns:
        Cached instrument metadata.
    """
    query = """
        SELECT
            instrument_metadata.instrument_id,
            instrument_metadata.yahoo_symbol,
            instrument_metadata.quote_type,
            instrument_metadata.category,
            instrument_metadata.fund_family,
            instrument_metadata.long_name,
            instrument_metadata.currency,
            instrument_metadata.primary_asset_class,
            instrument_metadata.asset_classes_json,
            instrument_metadata.sector_weightings_json,
            instrument_metadata.metadata_status,
            instrument_metadata.retrieved_at
        FROM instrument_metadata
    """

    params = {}

    if instrument_ids:
        placeholders = []

        for index, instrument_id in enumerate(instrument_ids):
            key = f"instrument_id_{index}"
            placeholders.append(f":{key}")
            params[key] = instrument_id

        query += (
            " WHERE instrument_metadata.instrument_id IN ("
            + ", ".join(placeholders)
            + ")"
        )

    query += " ORDER BY instrument_metadata.instrument_id"

    with engine.connect() as connection:
        return pd.read_sql(
            text(query),
            connection,
            params=params,
            parse_dates=["retrieved_at"],
        )