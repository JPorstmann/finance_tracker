import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine


VALID_TRANSACTION_TYPES = {
    "buy",
    "sell",
    "deposit",
    "withdrawal",
    "distribution",
    "dividend",
    "income",
    "interest",
    "fee",
    "tax",
    "other",
}

INSTRUMENT_REFERENCE_TYPES = {
    "buy",
    "sell",
    "distribution",
    "dividend",
}

QUANTITY_REQUIRED_TYPES = {
    "buy",
    "sell",
}


def load_broker_transaction_qa_queue() -> pd.DataFrame:
    """
    Load broker transactions that require manual review.

    Returns:
        Unclassified or partially parsed broker transactions.
    """
    query = text(
        """
        SELECT
            broker_transactions.id,
            broker_transactions.account_id,
            accounts.name AS account_name,
            broker_transactions.source_file_id,
            source_files.filename,
            broker_transactions.booking_date,
            broker_transactions.value_date,
            broker_transactions.transaction_type,
            broker_transactions.transaction_subtype,
            broker_transactions.description,
            broker_transactions.instrument_id,
            instruments.isin,
            instruments.name AS instrument_name,
            broker_transactions.quantity,
            broker_transactions.amount,
            broker_transactions.fees,
            broker_transactions.raw_detail,
            broker_transactions.parse_status,
            broker_transactions.parse_message
        FROM broker_transactions
        JOIN accounts
            ON broker_transactions.account_id = accounts.id
        LEFT JOIN source_files
            ON broker_transactions.source_file_id = source_files.id
        LEFT JOIN instruments
            ON broker_transactions.instrument_id = instruments.id
        WHERE broker_transactions.parse_status IN ('partial', 'unclassified')
        ORDER BY
            broker_transactions.booking_date DESC,
            broker_transactions.id DESC
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            parse_dates=[
                "booking_date",
                "value_date",
            ],
        )


def load_recent_manual_reviews(
    limit: int = 50,
) -> pd.DataFrame:
    """
    Load recently manually reviewed broker transactions.

    Args:
        limit: Maximum number of rows to return.

    Returns:
        Recently reviewed broker transactions.
    """
    query = text(
        """
        SELECT
            broker_transactions.id,
            accounts.name AS account_name,
            broker_transactions.booking_date,
            broker_transactions.transaction_type,
            broker_transactions.transaction_subtype,
            broker_transactions.description,
            instruments.isin,
            instruments.name AS instrument_name,
            broker_transactions.quantity,
            broker_transactions.amount,
            broker_transactions.parse_message
        FROM broker_transactions
        JOIN accounts
            ON broker_transactions.account_id = accounts.id
        LEFT JOIN instruments
            ON broker_transactions.instrument_id = instruments.id
        WHERE broker_transactions.parse_status = 'parsed'
          AND broker_transactions.parse_message LIKE 'Manual review:%'
        ORDER BY broker_transactions.id DESC
        LIMIT :limit
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            params={"limit": limit},
            parse_dates=["booking_date"],
        )


def load_instrument_choices() -> pd.DataFrame:
    """
    Load instruments that can be assigned during transaction review.

    Returns:
        Existing instruments sorted by display name.
    """
    query = text(
        """
        SELECT
            id,
            isin,
            name,
            ticker,
            exchange
        FROM instruments
        ORDER BY name, isin
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(query, connection)


def _validate_manual_review(
    transaction_type: str,
    instrument_id: int | None,
    quantity: float | None,
) -> None:
    """
    Validate a proposed broker transaction correction.

    Args:
        transaction_type: Corrected transaction type.
        instrument_id: Optional assigned instrument ID.
        quantity: Optional corrected quantity.

    Raises:
        ValueError: If the correction is incomplete or invalid.
    """
    if transaction_type not in VALID_TRANSACTION_TYPES:
        raise ValueError(f"Unsupported transaction type: {transaction_type}")

    if transaction_type == "other":
        raise ValueError("A reviewed transaction cannot remain classified as 'other'.")

    if transaction_type in INSTRUMENT_REFERENCE_TYPES and instrument_id is None:
        raise ValueError(
            f"Transaction type '{transaction_type}' requires an instrument."
        )

    if transaction_type in QUANTITY_REQUIRED_TYPES:
        if quantity is None or abs(quantity) <= 1e-12:
            raise ValueError(
                f"Transaction type '{transaction_type}' requires a non-zero quantity."
            )

        if transaction_type == "buy" and quantity < 0:
            raise ValueError("Buy quantity must be positive.")

        if transaction_type == "sell" and quantity > 0:
            raise ValueError("Sell quantity must be negative.")


def resolve_broker_transaction(
    transaction_id: int,
    transaction_type: str,
    transaction_subtype: str | None = None,
    instrument_id: int | None = None,
    quantity: float | None = None,
) -> None:
    """
    Apply a manual correction and mark a broker transaction as parsed.

    Args:
        transaction_id: Broker transaction database ID.
        transaction_type: Corrected normalized transaction type.
        transaction_subtype: Optional normalized subtype.
        instrument_id: Optional instrument assignment.
        quantity: Optional corrected signed quantity.
    """
    transaction_type = transaction_type.strip().lower()
    subtype = transaction_subtype.strip() if transaction_subtype else None

    _validate_manual_review(
        transaction_type=transaction_type,
        instrument_id=instrument_id,
        quantity=quantity,
    )

    with engine.begin() as connection:
        existing = connection.execute(
            text(
                """
                SELECT id
                FROM broker_transactions
                WHERE id = :transaction_id
                  AND parse_status IN ('partial', 'unclassified')
                """
            ),
            {"transaction_id": transaction_id},
        ).scalar_one_or_none()

        if existing is None:
            raise ValueError(
                "The transaction no longer requires review or does not exist."
            )

        connection.execute(
            text(
                """
                UPDATE broker_transactions
                SET
                    transaction_type = :transaction_type,
                    transaction_subtype = :transaction_subtype,
                    instrument_id = :instrument_id,
                    quantity = :quantity,
                    parse_status = 'parsed',
                    parse_message = :parse_message
                WHERE id = :transaction_id
                """
            ),
            {
                "transaction_id": transaction_id,
                "transaction_type": transaction_type,
                "transaction_subtype": subtype,
                "instrument_id": instrument_id,
                "quantity": quantity,
                "parse_message": "Manual review: corrected in transaction QA.",
            },
        )


def dismiss_broker_transaction_issue(
    transaction_id: int,
) -> None:
    """
    Accept a parsed row as-is and remove it from the QA queue.

    This is intended for partial rows whose missing optional information does
    not affect portfolio accounting.

    Args:
        transaction_id: Broker transaction database ID.
    """
    with engine.begin() as connection:
        row = connection.execute(
            text(
                """
                SELECT
                    transaction_type,
                    instrument_id,
                    quantity
                FROM broker_transactions
                WHERE id = :transaction_id
                  AND parse_status = 'partial'
                """
            ),
            {"transaction_id": transaction_id},
        ).mappings().first()

        if row is None:
            raise ValueError(
                "Only partially parsed transactions can be accepted as-is."
            )

        transaction_type = str(row["transaction_type"] or "").lower()

        if transaction_type in QUANTITY_REQUIRED_TYPES:
            raise ValueError(
                "Buy and sell transactions must be fully corrected before review can close."
            )

        connection.execute(
            text(
                """
                UPDATE broker_transactions
                SET
                    parse_status = 'parsed',
                    parse_message = :parse_message
                WHERE id = :transaction_id
                """
            ),
            {
                "transaction_id": transaction_id,
                "parse_message": "Manual review: accepted as-is.",
            },
        )


def reopen_broker_transaction_review(
    transaction_id: int,
) -> None:
    """
    Reopen a manually reviewed transaction.

    Args:
        transaction_id: Broker transaction database ID.
    """
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                UPDATE broker_transactions
                SET
                    parse_status = 'partial',
                    parse_message = 'Manual review reopened.'
                WHERE id = :transaction_id
                  AND parse_status = 'parsed'
                  AND parse_message LIKE 'Manual review:%'
                """
            ),
            {"transaction_id": transaction_id},
        )
