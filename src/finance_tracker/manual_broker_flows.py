import hashlib
import re

from sqlalchemy import text
from sqlalchemy.engine import Connection

from finance_tracker.config import load_accounts_config
from finance_tracker.db import engine


EXTERNAL_FLOW_SUBTYPE = "external_flow_only"


def _normalize_match_text(value: str) -> str:
    """Normalize account references for robust description matching."""
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _get_or_create_synthetic_source_file(
    connection: Connection,
    account_id: int,
    account_key: str,
) -> int:
    """Return the synthetic source-file ID used for inferred external flows."""
    source_hash = hashlib.sha256(
        f"manual-broker-flow:{account_key}".encode("utf-8")
    ).hexdigest()

    connection.execute(
        text(
            """
            INSERT OR IGNORE INTO source_files (
                account_id,
                filename,
                sha256
            )
            VALUES (
                :account_id,
                :filename,
                :sha256
            )
            """
        ),
        {
            "account_id": account_id,
            "filename": f"manual_broker_flows_{account_key}",
            "sha256": source_hash,
        },
    )

    source_file_id = connection.execute(
        text(
            """
            SELECT id
            FROM source_files
            WHERE sha256 = :sha256
            """
        ),
        {"sha256": source_hash},
    ).scalar_one()

    return int(source_file_id)


def _flow_exists(
    connection: Connection,
    account_id: int,
    source_transaction_id: int,
) -> bool:
    """Check whether a synthetic flow already exists for a cash transaction."""
    marker = f"source_transaction_id={source_transaction_id}"

    existing = connection.execute(
        text(
            """
            SELECT id
            FROM broker_transactions
            WHERE account_id = :account_id
              AND transaction_subtype = :transaction_subtype
              AND raw_detail = :raw_detail
            LIMIT 1
            """
        ),
        {
            "account_id": account_id,
            "transaction_subtype": EXTERNAL_FLOW_SUBTYPE,
            "raw_detail": marker,
        },
    ).scalar_one_or_none()

    return existing is not None


def _sync_account_flows(
    connection: Connection,
    account_key: str,
    match_text: str,
) -> int:
    """Create synthetic broker deposits from matching outgoing cash transactions."""
    account = connection.execute(
        text(
            """
            SELECT id
            FROM accounts
            WHERE key = :account_key
              AND account_type = 'broker'
              AND extractor = 'manual'
            """
        ),
        {"account_key": account_key},
    ).mappings().first()

    if account is None:
        return 0

    normalized_match = _normalize_match_text(match_text)

    if len(normalized_match) < 6:
        raise ValueError(
            f"transfer_match_text for {account_key} is too short for reliable matching."
        )

    account_id = int(account["id"])

    source_file_id = _get_or_create_synthetic_source_file(
        connection=connection,
        account_id=account_id,
        account_key=account_key,
    )

    outgoing = connection.execute(
        text(
            """
            SELECT
                id,
                date,
                description,
                amount
            FROM transactions
            WHERE amount < 0
              AND description IS NOT NULL
            ORDER BY date, id
            """
        )
    ).mappings().all()

    created = 0

    for row in outgoing:
        description = str(row["description"] or "")

        if normalized_match not in _normalize_match_text(description):
            continue

        source_transaction_id = int(row["id"])

        if _flow_exists(
            connection=connection,
            account_id=account_id,
            source_transaction_id=source_transaction_id,
        ):
            continue

        connection.execute(
            text(
                """
                INSERT INTO broker_transactions (
                    account_id,
                    source_file_id,
                    instrument_id,
                    booking_date,
                    value_date,
                    transaction_type,
                    transaction_subtype,
                    description,
                    quantity,
                    amount,
                    fees,
                    raw_detail,
                    parse_status,
                    parse_message
                )
                VALUES (
                    :account_id,
                    :source_file_id,
                    NULL,
                    :booking_date,
                    :value_date,
                    'deposit',
                    :transaction_subtype,
                    :description,
                    NULL,
                    :amount,
                    NULL,
                    :raw_detail,
                    'parsed',
                    NULL
                )
                """
            ),
            {
                "account_id": account_id,
                "source_file_id": source_file_id,
                "booking_date": row["date"],
                "value_date": row["date"],
                "transaction_subtype": EXTERNAL_FLOW_SUBTYPE,
                "description": "Inferred retirement contribution",
                "amount": abs(float(row["amount"])),
                "raw_detail": f"source_transaction_id={source_transaction_id}",
            },
        )

        created += 1

    return created


def sync_manual_broker_flows() -> int:
    """Infer external flows for manual broker accounts from transaction descriptions."""
    config = load_accounts_config()
    created = 0

    with engine.begin() as connection:
        for account_key, account in config["accounts"].items():
            if account.get("extractor") != "manual":
                continue

            match_text = account.get("transfer_match_text")

            if not match_text:
                continue

            created += _sync_account_flows(
                connection=connection,
                account_key=account_key,
                match_text=str(match_text),
            )

    return created