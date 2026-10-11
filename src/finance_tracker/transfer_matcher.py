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

    return date.fromisoformat(value)


def _card_matches(card_reference: str | None, full_card_number: str | None) -> bool:
    """Check a card reference only when both values are available."""
    if not card_reference or not full_card_number:
        return False

    return card_reference_matches(card_reference, full_card_number)


def _identifier_match(source: dict, destination: dict) -> tuple[float, str] | None:
    """
    Check whether transaction metadata identifies the opposite account.

    Args:
        source: Outgoing transaction.
        destination: Incoming transaction.

    Returns:
        Confidence and match method, or None if no identifier matches.
    """
    if source["counterparty_iban"] and source["counterparty_iban"] == destination["account_iban"]:
        return 1.0, "source_iban"

    if destination["counterparty_iban"] and destination["counterparty_iban"] == source["account_iban"]:
        return 1.0, "destination_iban"

    if _card_matches(source["counterparty_card_number"], destination["account_card_number"]):
        return 1.0, "source_card"

    if _card_matches(destination["counterparty_card_number"], source["account_card_number"]):
        return 1.0, "destination_card"

    return None


def _date_confidence(date_difference: int) -> tuple[float, str]:
    """Return confidence for a transfer matched only by amount and date."""
    if date_difference == 0:
        return 0.80, "amount+same_day"

    if date_difference == 1:
        return 0.75, "amount+1_day"

    return 0.70, "amount+2_days"


def _load_transactions() -> list[dict]:
    """Load transactions together with their own account identifiers."""
    with engine.connect() as connection:
        rows = connection.execute(
            text("""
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
                JOIN accounts ON transactions.account_id = accounts.id
                ORDER BY transactions.date, transactions.id
            """)
        ).mappings().all()

    return [dict(row) for row in rows]


def _store_transfer(
    source_transaction_id: int,
    destination_transaction_id: int,
    amount: float,
    confidence: float,
    match_method: str,
) -> bool:
    """Store a transfer candidate unless the pair already exists."""
    with engine.begin() as connection:
        result = connection.execute(
            text("""
                INSERT OR IGNORE INTO transfers (
                    source_transaction_id,
                    destination_transaction_id,
                    amount,
                    confidence,
                    match_method,
                    status
                )
                VALUES (
                    :source_transaction_id,
                    :destination_transaction_id,
                    :amount,
                    :confidence,
                    :match_method,
                    'pending'
                )
            """),
            {
                "source_transaction_id": source_transaction_id,
                "destination_transaction_id": destination_transaction_id,
                "amount": amount,
                "confidence": confidence,
                "match_method": match_method,
            },
        )

    return result.rowcount > 0


def find_transfer_candidates() -> int:
    """
    Find transfers between owned accounts and store new candidates.

    Strong matches use known IBANs or card numbers. If no identifier is
    available, a unique opposite transaction with matching amount and a
    booking-date difference of at most two days is considered.

    Returns:
        Number of newly created transfer candidates.
    """
    transactions = _load_transactions()

    outgoing = [transaction for transaction in transactions if transaction["amount"] < 0]
    incoming = [transaction for transaction in transactions if transaction["amount"] > 0]

    created = 0

    for source in outgoing:
        source_date = _to_date(source["date"])

        candidates = []

        for destination in incoming:
            if source["account_id"] == destination["account_id"]:
                continue

            amount_difference = abs(abs(source["amount"]) - destination["amount"])

            if amount_difference > AMOUNT_TOLERANCE:
                continue

            destination_date = _to_date(destination["date"])
            date_difference = abs((destination_date - source_date).days)

            if date_difference > MAX_DATE_DIFFERENCE_DAYS:
                continue

            candidates.append((destination, date_difference))

        if not candidates:
            continue

        # Prefer explicit account identifiers over amount/date matching.
        identifier_matches = []

        for destination, date_difference in candidates:
            match = _identifier_match(source, destination)

            if match is not None:
                confidence, match_method = match
                identifier_matches.append((destination, confidence, match_method))

        if identifier_matches:
            for destination, confidence, match_method in identifier_matches:
                created += _store_transfer(
                    source_transaction_id=source["id"],
                    destination_transaction_id=destination["id"],
                    amount=abs(source["amount"]),
                    confidence=confidence,
                    match_method=match_method,
                )

            continue

        # Only create a weak amount/date match if exactly one plausible destination exists.
        if len(candidates) == 1:
            destination, date_difference = candidates[0]
            confidence, match_method = _date_confidence(date_difference)

            created += _store_transfer(
                source_transaction_id=source["id"],
                destination_transaction_id=destination["id"],
                amount=abs(source["amount"]),
                confidence=confidence,
                match_method=match_method,
            )

    return created

def set_transfer_status(transfer_id: int, status: str) -> None:
    """
    Update the review status of a transfer candidate.

    Args:
        transfer_id: Database ID of the transfer.
        status: New status: pending, confirmed, or rejected.

    Raises:
        ValueError: If the supplied status is invalid.
    """
    valid_statuses = {"pending", "confirmed", "rejected"}

    if status not in valid_statuses:
        raise ValueError(f"Invalid transfer status: {status}")

    with engine.begin() as connection:
        connection.execute(
            text("""
                UPDATE transfers
                SET status = :status
                WHERE id = :transfer_id
            """),
            {
                "transfer_id": transfer_id,
                "status": status,
            },
        )


if __name__ == "__main__":
    created = find_transfer_candidates()
    print(f"Created {created} transfer candidates.")