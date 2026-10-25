from datetime import date, datetime

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.extractors.common import card_reference_matches


MAX_DATE_DIFFERENCE_DAYS = 5
AMOUNT_TOLERANCE = 0.01


def _to_date(value: str | date | datetime) -> date:
    """Convert a database date value to a date."""
    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    return date.fromisoformat(str(value))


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

    Broker transactions normally have no counterparty identifiers, so they
    naturally fall back to amount/date matching.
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
) -> tuple[float, str]:
    """Return confidence for a transfer matched only by amount and date."""
    if date_difference == 0:
        return 0.80, "amount+same_day"

    if date_difference == 1:
        return 0.75, "amount+1_day"

    if date_difference == 2:
        return 0.70, "amount+2_days"

    return 0.65, f"amount+{date_difference}_days"


def _load_transactions() -> list[dict]:
    """
    Load cash-account transactions and broker cash-flow transactions.

    Only broker deposits and withdrawals participate in transfer matching.
    Buy/sell/income rows are deliberately excluded.
    """
    with engine.connect() as connection:
        cash_rows = connection.execute(
            text(
                """
                SELECT
                    transactions.id,
                    'cash' AS transaction_source,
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
                """
            )
        ).mappings().all()

        broker_rows = connection.execute(
            text(
                """
                SELECT
                    broker_transactions.id,
                    'broker' AS transaction_source,
                    broker_transactions.account_id,
                    broker_transactions.booking_date AS date,
                    broker_transactions.amount,
                    broker_transactions.description,
                    NULL AS counterparty_iban,
                    NULL AS counterparty_card_number,
                    accounts.iban AS account_iban,
                    accounts.card_number AS account_card_number
                FROM broker_transactions
                JOIN accounts
                    ON broker_transactions.account_id = accounts.id
                WHERE broker_transactions.transaction_type IN (
                    'deposit',
                    'withdrawal'
                )
                  AND broker_transactions.parse_status = 'parsed'
                """
            )
        ).mappings().all()

    rows = [
        dict(row)
        for row in (*cash_rows, *broker_rows)
    ]

    return sorted(
        rows,
        key=lambda row: (
            _to_date(row["date"]),
            row["transaction_source"],
            int(row["id"]),
        ),
    )


def _transfer_columns_available() -> bool:
    """Check whether broker-side transfer reference columns exist."""
    with engine.connect() as connection:
        rows = connection.execute(
            text("PRAGMA table_info(transfers)")
        ).mappings().all()

    columns = {
        str(row["name"])
        for row in rows
    }

    return {
        "source_broker_transaction_id",
        "destination_broker_transaction_id",
    }.issubset(columns)


def _transfer_reference(
    transaction: dict,
    side: str,
) -> dict[str, int | None]:
    """Build cash/broker foreign-key values for one transfer side."""
    cash_key = f"{side}_transaction_id"
    broker_key = f"{side}_broker_transaction_id"

    if transaction["transaction_source"] == "broker":
        return {
            cash_key: None,
            broker_key: int(transaction["id"]),
        }

    return {
        cash_key: int(transaction["id"]),
        broker_key: None,
    }


def _transfer_exists(
    source: dict,
    destination: dict,
) -> bool:
    """Check whether the exact transaction pair already exists."""
    source_refs = _transfer_reference(source, "source")
    destination_refs = _transfer_reference(destination, "destination")

    with engine.connect() as connection:
        existing = connection.execute(
            text(
                """
                SELECT id
                FROM transfers
                WHERE source_transaction_id IS :source_transaction_id
                  AND source_broker_transaction_id IS :source_broker_transaction_id
                  AND destination_transaction_id IS :destination_transaction_id
                  AND destination_broker_transaction_id
                      IS :destination_broker_transaction_id
                LIMIT 1
                """
            ),
            {
                **source_refs,
                **destination_refs,
            },
        ).scalar_one_or_none()

    return existing is not None


def _store_transfer(
    source: dict,
    destination: dict,
    amount: float,
    confidence: float,
    match_method: str,
) -> bool:
    """Store a transfer candidate unless the exact pair already exists."""
    if _transfer_exists(
        source=source,
        destination=destination,
    ):
        return False

    source_refs = _transfer_reference(source, "source")
    destination_refs = _transfer_reference(destination, "destination")

    with engine.begin() as connection:
        result = connection.execute(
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
            {
                **source_refs,
                **destination_refs,
                "amount": amount,
                "confidence": confidence,
                "match_method": match_method,
            },
        )

    return result.rowcount > 0


def find_transfer_candidates() -> int:
    """
    Find transfers between cash and broker accounts.

    Cash transactions and broker deposit/withdrawal rows can both be sources or
    destinations. Strong identifier matches are preferred. Otherwise a unique
    amount/date match within five days becomes a pending transfer candidate.

    Returns:
        Number of newly created transfer candidates.

    Raises:
        RuntimeError: If the transfer table has not yet been extended for
            broker transaction references.
    """
    if not _transfer_columns_available():
        raise RuntimeError(
            "The transfers table does not contain broker transaction reference "
            "columns. Apply the broker-transfer migration before using this matcher."
        )

    transactions = _load_transactions()

    outgoing = [
        transaction
        for transaction in transactions
        if float(transaction["amount"]) < 0
    ]
    incoming = [
        transaction
        for transaction in transactions
        if float(transaction["amount"]) > 0
    ]

    created = 0

    for source in outgoing:
        source_date = _to_date(source["date"])
        candidates = []

        for destination in incoming:
            if source["account_id"] == destination["account_id"]:
                continue

            amount_difference = abs(
                abs(float(source["amount"]))
                - float(destination["amount"])
            )

            if amount_difference > AMOUNT_TOLERANCE:
                continue

            destination_date = _to_date(destination["date"])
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
                source=source,
                destination=destination,
            )

            if match is not None:
                confidence, match_method = match
                identifier_matches.append(
                    (
                        destination,
                        confidence,
                        match_method,
                    )
                )

        if identifier_matches:
            for destination, confidence, match_method in identifier_matches:
                created += int(
                    _store_transfer(
                        source=source,
                        destination=destination,
                        amount=abs(float(source["amount"])),
                        confidence=confidence,
                        match_method=match_method,
                    )
                )

            continue

        if len(candidates) == 1:
            destination, date_difference = candidates[0]
            confidence, match_method = _date_confidence(
                date_difference
            )

            created += int(
                _store_transfer(
                    source=source,
                    destination=destination,
                    amount=abs(float(source["amount"])),
                    confidence=confidence,
                    match_method=match_method,
                )
            )

    return created


def set_transfer_status(
    transfer_id: int,
    status: str,
) -> None:
    """Update the review status of a transfer candidate."""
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
