from hashlib import sha256
from pathlib import Path
from typing import Callable

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

from finance_tracker.db import engine
from finance_tracker.extractors import dkb, dkb_credit_card, scalable, sparkasse
from finance_tracker.instruments import get_or_create_instrument
from finance_tracker.paths import resolve_project_path


ExtractorResult = pd.DataFrame | tuple[pd.DataFrame, pd.DataFrame]
Extractor = Callable[[str | Path], ExtractorResult]

EXTRACTORS: dict[str, Extractor] = {
    "sparkasse": sparkasse.extract_data,
    "dkb": dkb.extract_data,
    "dkb_credit_card": dkb_credit_card.extract_data,
    "scalable": scalable.extract_data,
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


def _value_or_none(value):
    """
    Convert pandas missing values to None.

    Args:
        value: Value originating from a DataFrame row.

    Returns:
        Original value or None if the value is missing.
    """
    return None if pd.isna(value) else value


def _normalize_extractor_output(transaction_df: pd.DataFrame,
                                balance_df: pd.DataFrame,) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Rename bank extractor columns to the internal database format.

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


def _insert_source_file(connection: Connection,
                        account_id: int,
                        path: Path,
                        source_hash: str,) -> int:
    """
    Insert a source statement and return its database ID.

    Args:
        connection: Active database connection.
        account_id: Database ID of the account.
        path: Path to the source statement.
        source_hash: SHA-256 hash of the source file.

    Returns:
        Database ID of the inserted source file.
    """
    result = connection.execute(
        text(
            """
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
            """
        ),
        {
            "account_id": account_id,
            "filename": path.name,
            "sha256": source_hash,
        },
    )

    if result.lastrowid is None:
        raise RuntimeError(f"Unable to create source file entry for {path.name}")

    return int(result.lastrowid)


def _insert_transactions(connection: Connection,
                         account_id: int,
                         source_file_id: int,
                         transaction_df: pd.DataFrame) -> None:
    """
    Insert normal bank transactions.

    Args:
        connection: Active database connection.
        account_id: Database ID of the account.
        source_file_id: Database ID of the source statement.
        transaction_df: Normalized bank transactions.
    """
    for row in transaction_df.itertuples(index=False):
        connection.execute(
            text(
                """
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
                """
            ),
            {
                "account_id": account_id,
                "source_file_id": source_file_id,
                "date": row.date.date(),
                "description": row.description,
                "amount": row.amount,
                "counterparty_iban": _value_or_none(row.counterparty_iban),
                "counterparty_card_number": _value_or_none(row.counterparty_card_number),
                "counterparty_reference": _value_or_none(row.counterparty_reference),
            },
        )


def _insert_snapshots(
    connection: Connection,
    account_id: int,
    source_file_id: int,
    balance_df: pd.DataFrame,
) -> None:
    """
    Insert normal account balance snapshots.

    Args:
        connection: Active database connection.
        account_id: Database ID of the account.
        source_file_id: Database ID of the source statement.
        balance_df: Normalized account balance snapshots.
    """
    for row in balance_df.itertuples(index=False):
        connection.execute(
            text(
                """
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
                """
            ),
            {
                "account_id": account_id,
                "source_file_id": source_file_id,
                "date": row.date.date(),
                "value": row.value,
            },
        )


def _insert_broker_transactions(
    connection: Connection,
    account_id: int,
    source_file_id: int,
    transaction_df: pd.DataFrame,
) -> None:
    """
    Insert brokerage transactions and resolve referenced instruments.

    Args:
        connection: Active database connection.
        account_id: Database ID of the broker account.
        source_file_id: Database ID of the source statement.
        transaction_df: Extracted brokerage transactions.
    """
    for row in transaction_df.itertuples(index=False):
        instrument_id = None

        isin = _value_or_none(row.isin)
        instrument_name = _value_or_none(row.instrument_name)

        if isin is not None and instrument_name is not None:
            instrument_id = get_or_create_instrument(connection=connection, isin=isin, name=instrument_name)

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
                    :instrument_id,
                    :booking_date,
                    :value_date,
                    :transaction_type,
                    :transaction_subtype,
                    :description,
                    :quantity,
                    :amount,
                    :fees,
                    :raw_detail,
                    :parse_status,
                    :parse_message
                )
                """
            ),
            {
                "account_id": account_id,
                "source_file_id": source_file_id,
                "instrument_id": instrument_id,
                "booking_date": row.booking_date.date(),
                "value_date": row.value_date.date() if pd.notna(row.value_date) else None,
                "transaction_type": row.transaction_type,
                "transaction_subtype": _value_or_none(row.transaction_subtype),
                "description": row.description,
                "quantity": _value_or_none(row.quantity),
                "amount": row.amount,
                "fees": _value_or_none(row.fees),
                "raw_detail": _value_or_none(row.raw_detail),
                "parse_status": row.parse_status,
                "parse_message": _value_or_none(row.parse_message),
            },
        )


def _import_bank_statement(connection: Connection,
                           path: Path,
                           account_id: int,
                           source_file_id: int,
                           extractor: Extractor) -> None:
    """
    Extract and insert a normal bank statement.

    Args:
        connection: Active database connection.
        path: Path to the statement PDF.
        account_id: Database ID of the account.
        source_file_id: Database ID of the source statement.
        extractor: Configured bank statement extractor.
    """
    result = extractor(path)

    if not isinstance(result, tuple):
        raise TypeError("Bank extractor must return transaction and balance DataFrames.")

    transaction_df, balance_df = result

    transaction_df, balance_df = _normalize_extractor_output(transaction_df, balance_df)

    _insert_transactions(connection=connection,
                         account_id=account_id,
                         source_file_id=source_file_id,
                         transaction_df=transaction_df)

    _insert_snapshots(connection=connection,
                      account_id=account_id,
                      source_file_id=source_file_id,
                      balance_df=balance_df)


def _import_broker_statement(connection: Connection,
                             path: Path,
                             account_id: int,
                             source_file_id: int,
                             extractor: Extractor) -> None:
    """
    Extract and insert a brokerage statement.

    Args:
        connection: Active database connection.
        path: Path to the statement PDF.
        account_id: Database ID of the broker account.
        source_file_id: Database ID of the source statement.
        extractor: Configured brokerage statement extractor.
    """
    result = extractor(path)

    if not isinstance(result, pd.DataFrame):
        raise TypeError("Broker extractor must return a transaction DataFrame.")

    _insert_broker_transactions(connection=connection,
                                account_id=account_id,
                                source_file_id=source_file_id,
                                transaction_df=result)


def import_file(path: str | Path, account_id: int, account_type: str, extractor_name: str) -> bool:
    """
    Import one account statement.

    Args:
        path: Path to the statement PDF.
        account_id: Database ID of the account.
        account_type: Configured account type.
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
            text(
                """
                SELECT id
                FROM source_files
                WHERE sha256 = :sha256
                """
            ),
            {"sha256": source_hash},
        ).scalar_one_or_none()

        if existing_file is not None:
            return False

        source_file_id = _insert_source_file(connection=connection,
                                             account_id=account_id,
                                             path=path,
                                             source_hash=source_hash)

        extractor = EXTRACTORS[extractor_name]

        if account_type == "broker":
            _import_broker_statement(connection=connection,
                                     path=path,
                                     account_id=account_id,
                                     source_file_id=source_file_id,
                                     extractor=extractor)
        else:
            _import_bank_statement(connection=connection,
                                   path=path,
                                   account_id=account_id,
                                   source_file_id=source_file_id,
                                   extractor=extractor)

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
            text(
                """
                SELECT
                    id,
                    account_type,
                    raw_folder,
                    extractor
                FROM accounts
                """
            )
        ).mappings().all()

    for account in accounts:
        raw_folder = resolve_project_path(account["raw_folder"])

        if not raw_folder.exists():
            continue

        for path in sorted(raw_folder.glob("*.pdf")):
            imported = import_file(path=path,
                                   account_id=account["id"],
                                   account_type=account["account_type"],
                                   extractor_name=account["extractor"], )

            if imported:
                imported_files += 1

    return imported_files