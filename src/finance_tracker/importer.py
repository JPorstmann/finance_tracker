import hashlib
from pathlib import Path
from typing import Callable

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.extractors import dkb, sparkasse, dkb_credit_card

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
        path: Path to the file.

    Returns:
        SHA-256 hash as a hexadecimal string.
    """
    path = Path(path)

    return hashlib.sha256(path.read_bytes()).hexdigest()


def import_file(
    path: str | Path,
    account_id: int,
    extractor_name: str,
) -> bool:
    """
    Import a financial statement into the database.

    Args:
        path: Path to the financial statement.
        account_id: Database ID of the associated account.
        extractor_name: Name of the extractor used for the account.

    Returns:
        True if the file was imported, False if it already exists.

    Raises:
        ValueError: If the configured extractor is unknown.
    """
    path = Path(path)
    sha256 = file_hash(path)

    if extractor_name not in EXTRACTORS:
        raise ValueError(f"Unknown extractor: {extractor_name}")

    extractor = EXTRACTORS[extractor_name]

    with engine.begin() as connection:

        # Skip files that have already been imported.
        existing_file = connection.execute(
            text("""
                SELECT 1
                FROM source_files
                WHERE sha256 = :sha256
            """),
            {"sha256": sha256},
        ).first()

        if existing_file:
            return False

        # Register the source file.
        result = connection.execute(
            text("""
                INSERT INTO source_files (
                    account_id,
                    filename,
                    sha256
                )
                VALUES (
                    :account_id,
                    :filename,
                    :sha256
                )
            """),
            {
                "account_id": account_id,
                "filename": path.name,
                "sha256": sha256,
            },
        )

        source_file_id = result.lastrowid

        transaction_df, balance_df = extractor(path)

        # Store regular transactions.
        for date, row in transaction_df.set_index("Datum").iterrows():
            connection.execute(
                text("""
                    INSERT INTO transactions (
                        account_id,
                        source_file_id,
                        date,
                        description,
                        amount
                    )
                    VALUES (
                        :account_id,
                        :source_file_id,
                        :date,
                        :description,
                        :amount
                    )
                """),
                {
                    "account_id": account_id,
                    "source_file_id": source_file_id,
                    "date": date.date(),
                    "description": row["Erläuterung"],
                    "amount": row["Betrag EUR"],
                },
            )

        # Store account balance snapshots.
        for date, row in balance_df.set_index("Datum").iterrows():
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
                    "date": date.date(),
                    "value": row["Betrag EUR"],
                },
            )

    return True


def scan_new_files() -> int:
    """
    Scan configured account folders and import new PDF files.

    Returns:
        Number of newly imported files.
    """
    with engine.connect() as connection:
        accounts = connection.execute(
            text("""
                SELECT
                    id,
                    raw_folder,
                    extractor
                FROM accounts
            """)
        ).mappings().all()

    imported_files = 0

    for account in accounts:
        raw_folder = Path(account["raw_folder"])

        # Skip missing account folders.
        if not raw_folder.exists():
            continue

        for path in raw_folder.glob("*.pdf"):
            if import_file(
                path,
                account["id"],
                account["extractor"],
            ):
                imported_files += 1

    return imported_files