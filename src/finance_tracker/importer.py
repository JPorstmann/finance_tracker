from hashlib import sha256
from pathlib import Path
from typing import Callable

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.extractors import dkb, dkb_credit_card, sparkasse


Extractor = Callable[[str | Path], tuple[pd.DataFrame, pd.DataFrame]]

EXTRACTORS: dict[str, Extractor] = {
    "sparkasse": sparkasse.extract_data,
    "dkb": dkb.extract_data,
    "dkb_credit_card": dkb_credit_card.extract_data,
}


def file_hash(path: str | Path) -> str:
    """
    Calculate the SHA-256 hash of a file.

    Args:
        path: Path to the source file.

    Returns:
        SHA-256 hash as a hexadecimal string.
    """
    return sha256(Path(path).read_bytes()).hexdigest()


def _normalize_extractor_output(
    transaction_df: pd.DataFrame,
    balance_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Rename extractor columns to the internal database format.

    Args:
        transaction_df: Extracted transaction data.
        balance_df: Extracted balance data.

    Returns:
        Normalized transaction and balance DataFrames.
    """
    transaction_df = transaction_df.rename(
        columns={
            "Datum": "date",
            "Erläuterung": "description",
            "Betrag EUR": "amount",
        }
    )

    balance_df = balance_df.rename(
        columns={
            "Datum": "date",
            "Erläuterung": "description",
            "Betrag EUR": "value",
        }
    )

    return transaction_df, balance_df


def import_file(path: str | Path, account_id: int, extractor_name: str) -> bool:
    """
    Import transactions and balance snapshots from one statement.

    Args:
        path: Path to the statement PDF.
        account_id: Database ID of the account.
        extractor_name: Name of the extractor used for the statement.

    Returns:
        True if the file was imported, False if it was already known.

    Raises:
        ValueError: If the configured extractor does not exist.
    """
    path = Path(path)

    if extractor_name not in EXTRACTORS:
        raise ValueError(f"Unknown extractor: {extractor_name}")

    source_hash = file_hash(path)

    with engine.begin() as connection:
        existing_file = connection.execute(
            text("SELECT id FROM source_files WHERE sha256 = :sha256"),
            {"sha256": source_hash},
        ).scalar_one_or_none()

        if existing_file is not None:
            return False

        transaction_df, balance_df = EXTRACTORS[extractor_name](path)
        transaction_df, balance_df = _normalize_extractor_output(transaction_df, balance_df)

        result = connection.execute(
            text("""
                INSERT INTO source_files (account_id, filename, sha256)
                VALUES (:account_id, :filename, :sha256)
            """),
            {
                "account_id": account_id,
                "filename": path.name,
                "sha256": source_hash,
            },
        )

        source_file_id = result.lastrowid

        for row in transaction_df.itertuples(index=False):
            connection.execute(
                text("""
                    INSERT INTO transactions (
                        account_id,
                        source_file_id,
                        date,
                        description,
                        amount,
                        counterparty_iban,
                        counterparty_card_number,
                        counterparty_reference
                    )
                    VALUES (
                        :account_id,
                        :source_file_id,
                        :date,
                        :description,
                        :amount,
                        :counterparty_iban,
                        :counterparty_card_number,
                        :counterparty_reference
                    )
                """),
                {
                    "account_id": account_id,
                    "source_file_id": source_file_id,
                    "date": row.date.date(),
                    "description": row.description,
                    "amount": row.amount,
                    "counterparty_iban": row.counterparty_iban,
                    "counterparty_card_number": row.counterparty_card_number,
                    "counterparty_reference": row.counterparty_reference,
                },
            )

        for row in balance_df.itertuples(index=False):
            connection.execute(
                text("""
                    INSERT INTO account_snapshots (
                        account_id,
                        source_file_id,
                        date,
                        value
                    )
                    VALUES (
                        :account_id,
                        :source_file_id,
                        :date,
                        :value
                    )
                """),
                {
                    "account_id": account_id,
                    "source_file_id": source_file_id,
                    "date": row.date.date(),
                    "value": row.value,
                },
            )

    return True


def scan_new_files() -> int:
    """
    Scan all configured account folders and import new PDF statements.

    Returns:
        Number of newly imported files.
    """
    imported_files = 0

    with engine.connect() as connection:
        accounts = connection.execute(
            text("""
                SELECT id, raw_folder, extractor
                FROM accounts
            """)
        ).mappings().all()

    for account in accounts:
        raw_folder = Path(account["raw_folder"])

        if not raw_folder.exists():
            continue

        for path in sorted(raw_folder.glob("*.pdf")):
            imported = import_file(
                path=path,
                account_id=account["id"],
                extractor_name=account["extractor"],
            )

            if imported:
                imported_files += 1

    return imported_files