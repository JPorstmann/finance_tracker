from hashlib import sha256
from pathlib import Path
from typing import Callable

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

from finance_tracker.db import engine
from finance_tracker.extractors import (
    deka_quarterly,
    dkb,
    dkb_credit_card,
    scalable,
    scalable_quarterly,
    scalable_tagesgeld,
    sparkasse,
)
from finance_tracker.extractors.scalable_quarterly import (
    QuarterlyStatementResult,
)
from finance_tracker.import_errors import (
    record_import_error,
    resolve_import_error,
)
from finance_tracker.instruments import (
    get_or_create_instrument,
)
from finance_tracker.paths import (
    resolve_project_path,
)


ExtractorResult = (
    pd.DataFrame
    | tuple[pd.DataFrame, pd.DataFrame]
    | QuarterlyStatementResult
)

Extractor = Callable[
    [str | Path],
    ExtractorResult,
]


EXTRACTORS: dict[str, Extractor] = {
    "sparkasse": sparkasse.extract_data,
    "dkb": dkb.extract_data,
    "dkb_credit_card": dkb_credit_card.extract_data,
    "scalable": scalable.extract_data,
    "scalable_quarterly": scalable_quarterly.extract_data,
    "deka_quarterly": deka_quarterly.extract_data,
    "scalable_tagesgeld": scalable_tagesgeld.extract_data,
}


def file_hash(
    path: str | Path,
) -> str:
    """
    Calculate the SHA-256 hash of a file.

    Args:
        path: Path to the source file.

    Returns:
        SHA-256 hash as a hexadecimal string.
    """
    return sha256(
        Path(path).read_bytes()
    ).hexdigest()


def _value_or_none(
    value,
):
    """
    Convert pandas missing values to None.

    Args:
        value: Value originating from a DataFrame row.

    Returns:
        Original value or None if missing.
    """
    if pd.isna(
        value
    ):
        return None

    return value


def _normalize_extractor_output(
    transaction_df: pd.DataFrame,
    balance_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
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

    return (
        transaction_df,
        balance_df,
    )


def _insert_source_file(
    connection: Connection,
    account_id: int,
    path: Path,
    source_hash: str,
) -> int:
    """
    Insert a source statement and return its database ID.

    Args:
        connection: Active database connection.
        account_id: Database account ID.
        path: Source statement.
        source_hash: SHA-256 hash.

    Returns:
        Source-file database ID.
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
        raise RuntimeError(
            f"Unable to create source file entry for "
            f"{path.name}"
        )

    return int(
        result.lastrowid
    )


def _is_correction_statement(
    path: Path,
) -> bool:
    """
    Return whether a broker statement is explicitly a correction.

    Args:
        path: Statement path.

    Returns:
        True for correction statements.
    """
    return (
        "correction"
        in path.name.lower()
    )


def _broker_statement_period(
    transaction_df: pd.DataFrame,
) -> tuple[str, str] | None:
    """
    Determine the booking-date coverage of a broker statement.

    Args:
        transaction_df: Extracted broker transactions.

    Returns:
        ISO start/end dates or None.
    """
    if (
        transaction_df.empty
        or "booking_date"
        not in transaction_df.columns
    ):
        return None

    dates = pd.to_datetime(
        transaction_df[
            "booking_date"
        ],
        errors="coerce",
    ).dropna()

    if dates.empty:
        return None

    return (
        dates.min().date().isoformat(),
        dates.max().date().isoformat(),
    )


def _supersede_previous_broker_statement(
    connection: Connection,
    account_id: int,
    source_file_id: int,
    path: Path,
    transaction_df: pd.DataFrame,
) -> None:
    """
    Remove economic rows superseded by an explicit correction.

    The original source_files row remains for auditability. Only its
    broker transactions and dependent transfer matches are removed.

    Args:
        connection: Active database connection.
        account_id: Broker account ID.
        source_file_id: New correction source-file ID.
        path: Correction PDF path.
        transaction_df: Extracted correction transactions.
    """
    if not _is_correction_statement(
        path
    ):
        return

    period = _broker_statement_period(
        transaction_df
    )

    if period is None:
        return

    start_date, end_date = period

    replaced_source_ids = connection.execute(
        text(
            """
            SELECT
                sf.id
            FROM source_files sf
            JOIN broker_transactions bt
                ON bt.source_file_id = sf.id
            WHERE sf.account_id = :account_id
              AND sf.id != :source_file_id
              AND LOWER(sf.filename)
                  NOT LIKE '%correction%'
            GROUP BY
                sf.id
            HAVING MIN(bt.booking_date) = :start_date
               AND MAX(bt.booking_date) = :end_date
            """
        ),
        {
            "account_id": account_id,
            "source_file_id": source_file_id,
            "start_date": start_date,
            "end_date": end_date,
        },
    ).scalars().all()

    for replaced_source_id in replaced_source_ids:
        connection.execute(
            text(
                """
                DELETE FROM transfers
                WHERE source_broker_transaction_id IN (
                    SELECT id
                    FROM broker_transactions
                    WHERE source_file_id =
                        :source_file_id
                )
                OR destination_broker_transaction_id IN (
                    SELECT id
                    FROM broker_transactions
                    WHERE source_file_id =
                        :source_file_id
                )
                """
            ),
            {
                "source_file_id": int(
                    replaced_source_id
                ),
            },
        )

        connection.execute(
            text(
                """
                DELETE FROM broker_transactions
                WHERE source_file_id =
                    :source_file_id
                """
            ),
            {
                "source_file_id": int(
                    replaced_source_id
                ),
            },
        )


def _insert_transactions(
    connection: Connection,
    account_id: int,
    source_file_id: int,
    transaction_df: pd.DataFrame,
) -> None:
    """
    Insert normal bank transactions.

    Args:
        connection: Active database connection.
        account_id: Database account ID.
        source_file_id: Source statement ID.
        transaction_df: Normalized bank transactions.
    """
    for row in transaction_df.itertuples(
        index=False
    ):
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
                "counterparty_iban": _value_or_none(
                    row.counterparty_iban
                ),
                "counterparty_card_number": _value_or_none(
                    row.counterparty_card_number
                ),
                "counterparty_reference": _value_or_none(
                    row.counterparty_reference
                ),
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
        account_id: Database account ID.
        source_file_id: Source statement ID.
        balance_df: Normalized account snapshots.
    """
    for row in balance_df.itertuples(
        index=False
    ):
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
    Insert brokerage transactions and referenced instruments.

    Args:
        connection: Active database connection.
        account_id: Broker account ID.
        source_file_id: Source statement ID.
        transaction_df: Extracted broker transactions.
    """
    for row in transaction_df.itertuples(
        index=False
    ):
        instrument_id = None

        isin = _value_or_none(
            row.isin
        )

        instrument_name = _value_or_none(
            row.instrument_name
        )

        if (
            isin is not None
            and instrument_name is not None
        ):
            instrument_id = get_or_create_instrument(
                connection=connection,
                isin=isin,
                name=instrument_name,
            )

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
                "booking_date": (
                    row.booking_date.date()
                ),
                "value_date": (
                    row.value_date.date()
                    if pd.notna(
                        row.value_date
                    )
                    else None
                ),
                "transaction_type": (
                    row.transaction_type
                ),
                "transaction_subtype": _value_or_none(
                    row.transaction_subtype
                ),
                "description": row.description,
                "quantity": _value_or_none(
                    row.quantity
                ),
                "amount": row.amount,
                "fees": _value_or_none(
                    row.fees
                ),
                "raw_detail": _value_or_none(
                    row.raw_detail
                ),
                "parse_status": row.parse_status,
                "parse_message": _value_or_none(
                    row.parse_message
                ),
            },
        )


def _import_bank_statement(
    connection: Connection,
    account_id: int,
    source_file_id: int,
    result: pd.DataFrame,
) -> None:
    """
    Extract and insert a normal bank statement.

    Args:
        connection: Active database connection.
        account_id: Database account ID.
        source_file_id: Source statement ID.
        result: Bank extractor result.
    """
    if not isinstance(
        result,
        tuple,
    ):
        raise TypeError(
            "Bank extractor must return transaction "
            "and balance DataFrames."
        )

    transaction_df, balance_df = result

    (
        transaction_df,
        balance_df,
    ) = _normalize_extractor_output(
        transaction_df,
        balance_df,
    )

    _insert_transactions(
        connection=connection,
        account_id=account_id,
        source_file_id=source_file_id,
        transaction_df=transaction_df,
    )

    _insert_snapshots(
        connection=connection,
        account_id=account_id,
        source_file_id=source_file_id,
        balance_df=balance_df,
    )


def _import_broker_statement(
    connection: Connection,
    account_id: int,
    source_file_id: int,
    result: pd.DataFrame,
) -> None:
    """
    Insert a normal brokerage statement.

    Args:
        connection: Active database connection.
        account_id: Broker account ID.
        source_file_id: Source statement ID.
        result: Broker transaction DataFrame.
    """
    if not isinstance(
        result,
        pd.DataFrame,
    ):
        raise TypeError(
            "Broker extractor must return "
            "a transaction DataFrame."
        )

    _insert_broker_transactions(
        connection=connection,
        account_id=account_id,
        source_file_id=source_file_id,
        transaction_df=result,
    )


def _insert_quarterly_statement(
    connection: Connection,
    account_id: int,
    source_file_id: int,
    result: QuarterlyStatementResult,
) -> None:
    """
    Insert one quarterly broker statement.

    Args:
        connection: Active database connection.
        account_id: Broker account ID.
        source_file_id: Source statement ID.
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
                source_file_id =
                    excluded.source_file_id,
                securities_value =
                    excluded.securities_value,
                cash_value =
                    excluded.cash_value,
                total_value =
                    excluded.total_value
            """
        ),
        {
            "account_id": account_id,
            "source_file_id": source_file_id,
            "date": snapshot[
                "date"
            ].isoformat(),
            "securities_value": snapshot[
                "securities_value"
            ],
            "cash_value": snapshot[
                "cash_value"
            ],
            "total_value": snapshot[
                "total_value"
            ],
            "source": snapshot[
                "source"
            ],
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
            "date": snapshot[
                "date"
            ].isoformat(),
            "source": snapshot[
                "source"
            ],
        },
    ).scalar_one()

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
                WHERE broker_snapshot_id =
                    :snapshot_id
                """
            ),
            {
                "snapshot_id": snapshot_id,
            },
        )

    for row in result.positions.itertuples(
        index=False
    ):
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
                "statement_price": (
                    row.statement_price
                ),
                "market_value": row.market_value,
                "currency": row.currency,
            },
        )

    for row in result.fees.itertuples(
        index=False
    ):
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

    for row in result.income.itertuples(
        index=False
    ):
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

    for row in result.cashflows.itertuples(
        index=False
    ):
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

    for row in result.trades.itertuples(
        index=False
    ):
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
                "transaction_type": (
                    row.transaction_type
                ),
                "execution_venue": (
                    row.execution_venue
                ),
                "instrument_id": instrument_id,
                "quantity": row.quantity,
                "unit_price": _value_or_none(
                    row.unit_price
                ),
                "fx_rate": _value_or_none(
                    row.fx_rate
                ),
                "total_amount": _value_or_none(
                    row.total_amount
                ),
                "fee": _value_or_none(
                    row.fee
                ),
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

    for row in result.performance.itertuples(
        index=False
    ):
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
                    if pd.notna(
                        row.valuation_date
                    )
                    else None
                ),
                "market_value": _value_or_none(
                    row.market_value
                ),
                "net_flow": _value_or_none(
                    row.net_flow
                ),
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


def import_file(
    path: str | Path,
    account_id: int,
    account_type: str,
    extractor_name: str,
) -> bool:
    """
    Import one account statement.

    Args:
        path: Statement PDF.
        account_id: Account ID.
        account_type: Account type.
        extractor_name: Configured extractor.

    Returns:
        True if newly imported.
    """
    path = Path(
        path
    )

    if extractor_name not in EXTRACTORS:
        raise ValueError(
            f"Unknown extractor: "
            f"{extractor_name}"
        )

    source_hash = file_hash(
        path
    )

    with engine.begin() as connection:
        existing_file = connection.execute(
            text(
                """
                SELECT id
                FROM source_files
                WHERE sha256 = :sha256
                """
            ),
            {
                "sha256": source_hash,
            },
        ).scalar_one_or_none()

        if existing_file is not None:
            return False

        source_file_id = _insert_source_file(
            connection=connection,
            account_id=account_id,
            path=path,
            source_hash=source_hash,
        )

        extractor = EXTRACTORS[
            extractor_name
        ]

        results = extractor(
            path
        )

        if isinstance(
            results,
            QuarterlyStatementResult,
        ):
            _insert_quarterly_statement(
                connection=connection,
                account_id=account_id,
                source_file_id=source_file_id,
                result=results,
            )

            return True

        if account_type == "broker":
            if isinstance(
                results,
                pd.DataFrame,
            ):
                _supersede_previous_broker_statement(
                    connection=connection,
                    account_id=account_id,
                    source_file_id=source_file_id,
                    path=path,
                    transaction_df=results,
                )

            _import_broker_statement(
                connection=connection,
                account_id=account_id,
                source_file_id=source_file_id,
                result=results,
            )

        else:
            _import_bank_statement(
                connection=connection,
                account_id=account_id,
                source_file_id=source_file_id,
                result=results,
            )

    return True


def safe_import_file(
    path: str | Path,
    account_id: int,
    account_type: str,
    extractor_name: str,
) -> bool:
    """
    Import one statement without stopping a folder scan.

    Args:
        path: Statement PDF.
        account_id: Account ID.
        account_type: Account type.
        extractor_name: Extractor name.

    Returns:
        True if imported.
    """
    path = Path(
        path
    )

    try:
        imported = import_file(
            path=path,
            account_id=account_id,
            account_type=account_type,
            extractor_name=extractor_name,
        )

    except Exception as exc:
        try:
            source_hash = file_hash(
                path
            )

        except Exception:
            source_hash = None

        try:
            record_import_error(
                account_id=account_id,
                filename=path.name,
                file_path=str(
                    path.resolve()
                ),
                source_hash=source_hash,
                extractor_name=extractor_name,
                error=exc,
            )

        except Exception:
            pass

        return False

    resolve_import_error(
        account_id=account_id,
        file_path=str(
            path.resolve()
        ),
    )

    return imported


def scan_new_files() -> int:
    """
    Scan configured folders and import new files.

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
        if account[
            "extractor"
        ] == "manual":
            continue

        raw_folder = account.get(
            "raw_folder"
        )

        if raw_folder:
            imported_files += _scan_folder(
                folder=raw_folder,
                account_id=account["id"],
                account_type=account[
                    "account_type"
                ],
                extractor_name=account[
                    "extractor"
                ],
            )

        quarterly_folder = account.get(
            "quarterly_folder"
        )

        if quarterly_folder:
            quarterly_extractor = account.get(
                "quarterly_extractor"
            )

            if not quarterly_extractor:
                raise ValueError(
                    f"Account {account['id']} "
                    f"defines quarterly_folder but "
                    f"no quarterly_extractor."
                )

            imported_files += _scan_folder(
                folder=quarterly_folder,
                account_id=account["id"],
                account_type=account[
                    "account_type"
                ],
                extractor_name=quarterly_extractor,
            )

    return imported_files


def _scan_folder(
    folder: str | Path,
    account_id: int,
    account_type: str,
    extractor_name: str,
) -> int:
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
    folder_path = resolve_project_path(
        folder
    )

    if not folder_path.exists():
        return 0

    pdf_files = sorted(
        path
        for path in folder_path.iterdir()
        if path.is_file()
        and path.suffix.lower() == ".pdf"
    )

    imported_files = 0

    for path in pdf_files:
        imported = safe_import_file(
            path=path,
            account_id=account_id,
            account_type=account_type,
            extractor_name=extractor_name,
        )

        if imported:
            imported_files += 1

    return imported_files