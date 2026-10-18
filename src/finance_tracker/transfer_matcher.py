from datetime import date, datetime

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.extractors.common import card_reference_matches


MAX_DATE_DIFFERENCE_DAYS = 5
AMOUNT_TOLERANCE = 0.01

BROKER_TRANSFER_TYPES = {
    "deposit",
    "withdrawal",
}


def _to_date(value: str | date | datetime) -> date:
    """Convert a database date value to a date."""
    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    return date.fromisoformat(value)


def _card_matches(
    card_reference: str | None,
    full_card_number: str | None,
) -> bool:
    """Check a card reference only when both values are available."""
    if not card_reference or not full_card_number:
        return False

    return card_reference_matches(
        card_reference,
        full_card_number,
    )


def _identifier_match(
    source: dict,
    destination: dict,
) -> tuple[float, str] | None:
    """
    Check whether transaction metadata identifies the opposite account.

    Broker transactions generally do not contain owned-account identifiers,
    so identifier matching naturally applies only where the metadata exists.

    Args:
        source: Outgoing transaction.
        destination: Incoming transaction.

    Returns:
        Confidence and match method, or None.
    """
    if (
        source["counterparty_iban"]
        and source["counterparty_iban"] == destination["account_iban"]
    ):
        return 1.0, "source_iban"

    if (
        destination["counterparty_iban"]
        and destination["counterparty_iban"] == source["account_iban"]
    ):
        return 1.0, "destination_iban"

    if _card_matches(
        source["counterparty_card_number"],
        destination["account_card_number"],
    ):
        return 1.0, "source_card"

    if _card_matches(
        destination["counterparty_card_number"],
        source["account_card_number"],
    ):
        return 1.0, "destination_card"

    return None


def _date_confidence(
    date_difference: int,
    broker_match: bool = False,
) -> tuple[float, str]:
    """
    Return confidence for a transfer matched by amount and date.

    Args:
        date_difference: Difference between booking dates in days.
        broker_match: Whether one endpoint belongs to a broker account.

    Returns:
        Confidence and match method.
    """
    prefix = "broker_" if broker_match else ""

    if date_difference == 0:
        return 0.80, f"{prefix}amount+same_day"

    if date_difference == 1:
        return 0.75, f"{prefix}amount+1_day"

    if date_difference == 2:
        return 0.70, f"{prefix}amount+2_days"

    if date_difference == 3:
        return 0.65, f"{prefix}amount+3_days"

    if date_difference == 4:
        return 0.60, f"{prefix}amount+4_days"

    return 0.55, f"{prefix}amount+5_days"


def _load_cash_transactions() -> list[dict]:
    """
    Load regular account transactions as transfer endpoints.

    Returns:
        Normalized cash-account transaction rows.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT
                    transactions.id,
                    transactions.account_id,
                    transactions.date,
                    transactions.amount,
                    transactions.description,
                    transactions.counterparty_iban,
                    transactions.counterparty_card_number,
                    accounts.iban AS account_iban,
                    accounts.card_number AS account_card_number
                FROM transactions
                JOIN accounts
                    ON transactions.account_id = accounts.id
                ORDER BY transactions.date, transactions.id
                """
            )
        ).mappings().all()

    return [
        {
            "endpoint_type": "cash",
            "id": row["id"],
            "account_id": row["account_id"],
            "date": row["date"],
            "amount": float(row["amount"]),
            "description": row["description"],
            "counterparty_iban": row["counterparty_iban"],
            "counterparty_card_number": row["counterparty_card_number"],
            "account_iban": row["account_iban"],
            "account_card_number": row["account_card_number"],
        }
        for row in rows
    ]


def _load_broker_transactions() -> list[dict]:
    """
    Load broker cash movements that can represent owned-account transfers.

    Returns:
        Normalized broker transaction rows.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT
                    broker_transactions.id,
                    broker_transactions.account_id,
                    broker_transactions.booking_date,
                    broker_transactions.amount,
                    broker_transactions.description,
                    broker_transactions.transaction_type
                FROM broker_transactions
                WHERE broker_transactions.transaction_type IN (
                    'deposit',
                    'withdrawal'
                )
                  AND broker_transactions.amount IS NOT NULL
                ORDER BY
                    broker_transactions.booking_date,
                    broker_transactions.id
                """
            )
        ).mappings().all()

    return [
        {
            "endpoint_type": "broker",
            "id": row["id"],
            "account_id": row["account_id"],
            "date": row["booking_date"],
            "amount": float(row["amount"]),
            "description": row["description"],
            "counterparty_iban": None,
            "counterparty_card_number": None,
            "account_iban": None,
            "account_card_number": None,
        }
        for row in rows
    ]


def _load_transfer_endpoints() -> list[dict]:
    """
    Load all transactions that may participate in owned-account transfers.

    Returns:
        Cash and broker transfer endpoints.
    """
    return (
        _load_cash_transactions()
        + _load_broker_transactions()
    )


def _endpoint_columns(
    endpoint: dict,
    prefix: str,
) -> dict:
    """
    Build transfer-table endpoint values.

    Args:
        endpoint: Normalized transfer endpoint.
        prefix: Source or destination.

    Returns:
        Transfer-table column values.
    """
    if endpoint["endpoint_type"] == "cash":
        return {
            f"{prefix}_transaction_id": endpoint["id"],
            f"{prefix}_broker_transaction_id": None,
        }

    return {
        f"{prefix}_transaction_id": None,
        f"{prefix}_broker_transaction_id": endpoint["id"],
    }


def _transfer_exists(
    source: dict,
    destination: dict,
) -> bool:
    """
    Check whether a transfer candidate already exists.

    Args:
        source: Source endpoint.
        destination: Destination endpoint.

    Returns:
        True when the endpoint pair already exists.
    """
    source_columns = _endpoint_columns(source, "source")
    destination_columns = _endpoint_columns(
        destination,
        "destination",
    )

    params = {
        **source_columns,
        **destination_columns,
    }

    with engine.connect() as connection:
        existing = connection.execute(
            text(
                """
                SELECT id
                FROM transfers
                WHERE
                    (
                        source_transaction_id
                        IS :source_transaction_id
                    )
                  AND (
                        source_broker_transaction_id
                        IS :source_broker_transaction_id
                    )
                  AND (
                        destination_transaction_id
                        IS :destination_transaction_id
                    )
                  AND (
                        destination_broker_transaction_id
                        IS :destination_broker_transaction_id
                    )
                LIMIT 1
                """
            ),
            params,
        ).scalar_one_or_none()

    return existing is not None


def _store_transfer(
    source: dict,
    destination: dict,
    amount: float,
    confidence: float,
    match_method: str,
) -> bool:
    """
    Store a transfer candidate unless the endpoint pair already exists.

    Args:
        source: Outgoing transaction endpoint.
        destination: Incoming transaction endpoint.
        amount: Absolute transfer amount.
        confidence: Match confidence.
        match_method: Method used to identify the transfer.

    Returns:
        True if a new candidate was stored.
    """
    if _transfer_exists(source, destination):
        return False

    source_columns = _endpoint_columns(
        source,
        "source",
    )
    destination_columns = _endpoint_columns(
        destination,
        "destination",
    )

    params = {
        **source_columns,
        **destination_columns,
        "amount": amount,
        "confidence": confidence,
        "match_method": match_method,
    }

    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO transfers (
                    source_transaction_id,
                    source_broker_transaction_id,
                    destination_transaction_id,
                    destination_broker_transaction_id,
                    amount,
                    confidence,
                    match_method,
                    status
                )
                VALUES (
                    :source_transaction_id,
                    :source_broker_transaction_id,
                    :destination_transaction_id,
                    :destination_broker_transaction_id,
                    :amount,
                    :confidence,
                    :match_method,
                    'pending'
                )
                """
            ),
            params,
        )

    return True


def _is_broker_match(
    source: dict,
    destination: dict,
) -> bool:
    """
    Check whether a candidate involves a broker transaction.

    Args:
        source: Source endpoint.
        destination: Destination endpoint.

    Returns:
        True when at least one endpoint is a broker transaction.
    """
    return (
        source["endpoint_type"] == "broker"
        or destination["endpoint_type"] == "broker"
    )


def find_transfer_candidates() -> int:
    """
    Find transfers between all owned accounts and store new candidates.

    Cash-account transfers may use owned-account identifiers. Broker
    transfers are matched using amount, date, direction, and uniqueness.

    Returns:
        Number of newly created transfer candidates.
    """
    transactions = _load_transfer_endpoints()

    outgoing = [
        transaction
        for transaction in transactions
        if transaction["amount"] < 0
    ]

    incoming = [
        transaction
        for transaction in transactions
        if transaction["amount"] > 0
    ]

    created = 0

    for source in outgoing:
        source_date = _to_date(source["date"])

        candidates = []

        for destination in incoming:
            if source["account_id"] == destination["account_id"]:
                continue

            amount_difference = abs(
                abs(source["amount"]) - destination["amount"]
            )

            if amount_difference > AMOUNT_TOLERANCE:
                continue

            destination_date = _to_date(
                destination["date"]
            )

            date_difference = abs(
                (destination_date - source_date).days
            )

            if date_difference > MAX_DATE_DIFFERENCE_DAYS:
                continue

            candidates.append(
                (
                    destination,
                    date_difference,
                )
            )

        if not candidates:
            continue

        identifier_matches = []

        for destination, date_difference in candidates:
            match = _identifier_match(
                source,
                destination,
            )

            if match is None:
                continue

            confidence, match_method = match

            identifier_matches.append(
                (
                    destination,
                    confidence,
                    match_method,
                )
            )

        if identifier_matches:
            for (
                destination,
                confidence,
                match_method,
            ) in identifier_matches:
                created += _store_transfer(
                    source=source,
                    destination=destination,
                    amount=abs(source["amount"]),
                    confidence=confidence,
                    match_method=match_method,
                )

            continue

        if len(candidates) != 1:
            continue

        destination, date_difference = candidates[0]

        confidence, match_method = _date_confidence(
            date_difference=date_difference,
            broker_match=_is_broker_match(
                source,
                destination,
            ),
        )

        created += _store_transfer(
            source=source,
            destination=destination,
            amount=abs(source["amount"]),
            confidence=confidence,
            match_method=match_method,
        )

    return created


def set_transfer_status(
    transfer_id: int,
    status: str,
) -> None:
    """
    Update the review status of a transfer candidate.

    Args:
        transfer_id: Database ID of the transfer.
        status: New status: pending, confirmed, or rejected.

    Raises:
        ValueError: If the supplied status is invalid.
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

    with engine.begin() as connection:
        connection.execute(
            text(
                """
                UPDATE transfers
                SET status = :status
                WHERE id = :transfer_id
                """
            ),
            {
                "transfer_id": transfer_id,
                "status": status,
            },
        )


if __name__ == "__main__":
    created = find_transfer_candidates()
    print(
        f"Created {created} transfer candidates."
    )