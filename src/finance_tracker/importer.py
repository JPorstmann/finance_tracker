from hashlib import sha256
from pathlib import Path
from typing import Callable

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

from finance_tracker.db import engine
from finance_tracker.extractors import (
    deka_quarterly, dkb, dkb_credit_card, scalable, scalable_quarterly, sparkasse, scalable_tagesgeld)
from finance_tracker.extractors.scalable_quarterly import QuarterlyStatementResult
from finance_tracker.instruments import get_or_create_instrument
from finance_tracker.import_errors import record_import_error, resolve_import_error
from finance_tracker.paths import resolve_project_path


ExtractorResult = pd.DataFrame | tuple[pd.DataFrame, pd.DataFrame] | QuarterlyStatementResult
Extractor = Callable[[str | Path], ExtractorResult]

EXTRACTORS: dict[str, Extractor] = {
    "sparkasse": sparkasse.extract_data,
    "dkb": dkb.extract_data,
    "dkb_credit_card": dkb_credit_card.extract_data,
    "scalable": scalable.extract_data,
    "scalable_quarterly": scalable_quarterly.extract_data,
    "deka_quarterly": deka_quarterly.extract_data,
    "scalable_tagesgeld": scalable_tagesgeld.extract_data,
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


def _insert_snapshots(connection: Connection,
                      account_id: int,
                      source_file_id: int,
                      balance_df: pd.DataFrame,) -> None:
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


def _insert_broker_transactions(connection: Connection,
                                account_id: int,
                                source_file_id: int,
                                transaction_df: pd.DataFrame,) -> None:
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


def _import_bank_statement(connection: Connection, account_id: int, source_file_id: int, result: pd.DataFrame) -> None:
    """
    Extract and insert a normal bank statement.

    Args:
        connection: Active database connection.
        account_id: Database ID of the account.
        source_file_id: Database ID of the source statement.
        result: Configured bank statement extractor.
    """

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
                             account_id: int,
                             source_file_id: int,
                             result: pd.DataFrame) -> None:
    """
    Extract and insert a brokerage statement.

    Args:
        connection: Active database connection.
        account_id: Database ID of the broker account.
        source_file_id: Database ID of the source statement.
        result: Configured brokerage statement extractor.
    """

    if not isinstance(result, pd.DataFrame):
        raise TypeError("Broker extractor must return a transaction DataFrame.")

    _insert_broker_transactions(connection=connection,
                                account_id=account_id,
                                source_file_id=source_file_id,
                                transaction_df=result)


def _insert_quarterly_statement(connection: Connection,
                                account_id: int,
                                source_file_id: int,
                                result: QuarterlyStatementResult,) -> None:
    """
    Insert one quarterly broker statement.

    Args:
        connection: Active database connection.
        account_id: Broker account ID.
        source_file_id: Imported source file ID.
        result: Extracted quarterly statement.
    """
    snapshot = result.snapshot

    connection.execute(
        text(
            """
            INSERT INTO broker_snapshots (
                account_id,
                source_file_id,
                date,
                securities_value,
                cash_value,
                total_value,
                source
            )
            VALUES (
                :account_id,
                :source_file_id,
                :date,
                :securities_value,
                :cash_value,
                :total_value,
                :source
            )
            ON CONFLICT (
                account_id,
                date,
                source
            )
            DO UPDATE SET
                source_file_id = excluded.source_file_id,
                securities_value = excluded.securities_value,
                cash_value = excluded.cash_value,
                total_value = excluded.total_value
            """
        ),
        {
            "account_id": account_id,
            "source_file_id": source_file_id,
            "date": snapshot["date"].isoformat(),
            "securities_value": snapshot["securities_value"],
            "cash_value": snapshot["cash_value"],
            "total_value": snapshot["total_value"],
            "source": snapshot["source"],
        },
    )

    snapshot_id = connection.execute(
        text(
            """
            SELECT id
            FROM broker_snapshots
            WHERE account_id = :account_id
              AND date = :date
              AND source = :source
            """
        ),
        {
            "account_id": account_id,
            "date": snapshot["date"].isoformat(),
            "source": snapshot["source"],
        },
    ).scalar_one()

    # A re-imported/revised statement replaces its detail rows.
    for table in (
        "broker_snapshot_positions",
        "broker_snapshot_fees",
        "broker_snapshot_income",
        "broker_snapshot_cashflows",
        "broker_snapshot_trades",
        "broker_snapshot_performance",
    ):
        connection.execute(
            text(
                f"""
                DELETE FROM {table}
                WHERE broker_snapshot_id = :snapshot_id
                """
            ),
            {
                "snapshot_id": snapshot_id,
            },
        )

    for row in result.positions.itertuples(index=False):
        instrument_id = get_or_create_instrument(
            connection=connection,
            isin=row.isin,
            name=row.name,
        )

        connection.execute(
            text(
                """
                INSERT INTO broker_snapshot_positions (
                    broker_snapshot_id,
                    instrument_id,
                    quantity,
                    statement_price,
                    market_value,
                    currency
                )
                VALUES (
                    :broker_snapshot_id,
                    :instrument_id,
                    :quantity,
                    :statement_price,
                    :market_value,
                    :currency
                )
                """
            ),
            {
                "broker_snapshot_id": snapshot_id,
                "instrument_id": instrument_id,
                "quantity": row.quantity,
                "statement_price": row.statement_price,
                "market_value": row.market_value,
                "currency": row.currency,
            },
        )

    for row in result.fees.itertuples(index=False):
        connection.execute(
            text(
                """
                INSERT INTO broker_snapshot_fees (
                    broker_snapshot_id,
                    fee_type,
                    description,
                    amount,
                    currency
                )
                VALUES (
                    :broker_snapshot_id,
                    :fee_type,
                    :description,
                    :amount,
                    :currency
                )
                """
            ),
            {
                "broker_snapshot_id": snapshot_id,
                "fee_type": row.fee_type,
                "description": row.description,
                "amount": row.amount,
                "currency": row.currency,
            },
        )

    for row in result.income.itertuples(index=False):
        connection.execute(
            text(
                """
                INSERT INTO broker_snapshot_income (
                    broker_snapshot_id,
                    income_type,
                    description,
                    amount,
                    currency
                )
                VALUES (
                    :broker_snapshot_id,
                    :income_type,
                    :description,
                    :amount,
                    :currency
                )
                """
            ),
            {
                "broker_snapshot_id": snapshot_id,
                "income_type": row.income_type,
                "description": row.description,
                "amount": row.amount,
                "currency": row.currency,
            },
        )

    for row in result.cashflows.itertuples(index=False):
        connection.execute(
            text(
                """
                INSERT INTO broker_snapshot_cashflows (
                    broker_snapshot_id,
                    flow_type,
                    description,
                    amount,
                    currency
                )
                VALUES (
                    :broker_snapshot_id,
                    :flow_type,
                    :description,
                    :amount,
                    :currency
                )
                """
            ),
            {
                "broker_snapshot_id": snapshot_id,
                "flow_type": row.flow_type,
                "description": row.description,
                "amount": row.amount,
                "currency": row.currency,
            },
        )

    for row in result.trades.itertuples(index=False):
        instrument_id = get_or_create_instrument(
            connection=connection,
            isin=row.isin,
            name=row.name,
        )

        connection.execute(
            text(
                """
                INSERT INTO broker_snapshot_trades (
                    broker_snapshot_id,
                    trade_at,
                    transaction_type,
                    execution_venue,
                    instrument_id,
                    quantity,
                    unit_price,
                    fx_rate,
                    total_amount,
                    fee,
                    currency
                )
                VALUES (
                    :broker_snapshot_id,
                    :trade_at,
                    :transaction_type,
                    :execution_venue,
                    :instrument_id,
                    :quantity,
                    :unit_price,
                    :fx_rate,
                    :total_amount,
                    :fee,
                    :currency
                )
                """
            ),
            {
                "broker_snapshot_id": snapshot_id,
                "trade_at": row.trade_at.isoformat(),
                "transaction_type": row.transaction_type,
                "execution_venue": row.execution_venue,
                "instrument_id": instrument_id,
                "quantity": row.quantity,
                "unit_price": _value_or_none(row.unit_price),
                "fx_rate": _value_or_none(row.fx_rate),
                "total_amount": _value_or_none(row.total_amount),
                "fee": _value_or_none(row.fee),
                "currency": row.currency,
            },
        )

    if not result.transactions.empty:
        _insert_broker_transactions(
            connection=connection,
            account_id=account_id,
            source_file_id=source_file_id,
            transaction_df=result.transactions,
        )

    for row in result.performance.itertuples(index=False):
        connection.execute(
            text(
                """
                INSERT INTO broker_snapshot_performance (
                    broker_snapshot_id,
                    period_label,
                    valuation_date,
                    market_value,
                    net_flow,
                    portfolio_return_period,
                    portfolio_return_since_start,
                    benchmark_return_period,
                    benchmark_return_since_start
                )
                VALUES (
                    :broker_snapshot_id,
                    :period_label,
                    :valuation_date,
                    :market_value,
                    :net_flow,
                    :portfolio_return_period,
                    :portfolio_return_since_start,
                    :benchmark_return_period,
                    :benchmark_return_since_start
                )
                """
            ),
            {
                "broker_snapshot_id": snapshot_id,
                "period_label": row.period_label,
                "valuation_date": (
                    row.valuation_date.isoformat()
                    if pd.notna(row.valuation_date)
                    else None
                ),
                "market_value": _value_or_none(row.market_value),
                "net_flow": _value_or_none(row.net_flow),
                "portfolio_return_period": _value_or_none(
                    row.portfolio_return_period
                ),
                "portfolio_return_since_start": _value_or_none(
                    row.portfolio_return_since_start
                ),
                "benchmark_return_period": _value_or_none(
                    row.benchmark_return_period
                ),
                "benchmark_return_since_start": _value_or_none(
                    row.benchmark_return_since_start
                ),
            },
        )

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
        results = extractor(path)

        if isinstance(results, QuarterlyStatementResult):
            _insert_quarterly_statement(connection=connection,
                                        account_id=account_id,
                                        source_file_id=source_file_id,
                                        result=results)
            return True

        if account_type == "broker":
            _import_broker_statement(connection=connection,
                                     account_id=account_id,
                                     source_file_id=source_file_id,
                                     result=results)
        else:
            _import_bank_statement(connection=connection,
                                   account_id=account_id,
                                   source_file_id=source_file_id,
                                   result=results)

    return True


def safe_import_file(
    path: str | Path,
    account_id: int,
    account_type: str,
    extractor_name: str,
) -> bool:
    """
    Import one statement without allowing a file-specific failure to stop a scan.

    Errors from hashing, extraction, parsing, normalization, instrument handling,
    or database inserts are persisted in the import-error queue. The failed
    statement transaction is rolled back by import_file().

    Args:
        path: Path to the statement PDF.
        account_id: Database ID of the account.
        account_type: Configured account type.
        extractor_name: Name of the extractor used for the statement.

    Returns:
        True if the file was newly imported, otherwise False.
    """
    path = Path(path)

    try:
        imported = import_file(
            path=path,
            account_id=account_id,
            account_type=account_type,
            extractor_name=extractor_name,
        )
    except Exception as exc:
        try:
            source_hash = file_hash(path)
        except Exception:
            source_hash = None

        try:
            record_import_error(
                account_id=account_id,
                filename=path.name,
                file_path=str(path.resolve()),
                source_hash=source_hash,
                extractor_name=extractor_name,
                error=exc,
            )
        except Exception:
            # Error logging itself must never stop the remaining statement scan.
            pass

        return False

    resolve_import_error(
        account_id=account_id,
        file_path=str(path.resolve()),
    )

    return imported

def scan_new_files() -> int:
    """
    Scan configured account folders and import new files.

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
                    extractor,
                    quarterly_folder,
                    quarterly_extractor
                FROM accounts
                ORDER BY id
                """
            )
        ).mappings().all()

    for account in accounts:
        if account["extractor"] == "manual":
            continue

        raw_folder = account.get("raw_folder")

        if raw_folder:
            imported_files += _scan_folder(
                folder=raw_folder,
                account_id=account["id"],
                account_type=account["account_type"],
                extractor_name=account["extractor"],
            )

        quarterly_folder = account.get("quarterly_folder")

        if quarterly_folder:
            quarterly_extractor = account.get("quarterly_extractor")

            if not quarterly_extractor:
                raise ValueError(
                    f"Account {account['id']} defines quarterly_folder "
                    "but no quarterly_extractor."
                )

            imported_files += _scan_folder(
                folder=quarterly_folder,
                account_id=account["id"],
                account_type=account["account_type"],
                extractor_name=quarterly_extractor,
            )

    return imported_files

def _scan_folder(folder: str | Path, account_id: int, account_type: str, extractor_name: str) -> int:
    """
    Scan one configured folder and import new PDF files.

    Args:
        folder: Project-relative or absolute folder path.
        account_id: Database account ID.
        account_type: Account type.
        extractor_name: Extractor registry key.

    Returns:
        Number of newly imported files.
    """
    folder_path = resolve_project_path(folder)

    if not folder_path.exists():
        return 0

    imported_files = 0

    for path in sorted(folder_path.glob("*.pdf")):
        imported = safe_import_file(
            path=path,
            account_id=account_id,
            account_type=account_type,
            extractor_name=extractor_name,
        )

        if imported:
            imported_files += 1

    return imported_files