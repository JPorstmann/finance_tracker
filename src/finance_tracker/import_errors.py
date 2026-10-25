import traceback
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine


def record_import_error(
    account_id: int,
    filename: str,
    file_path: str,
    source_hash: str | None,
    extractor_name: str,
    error: Exception,
) -> None:
    """Create or refresh a persistent statement-import error."""
    error_type = type(error).__name__
    error_message = str(error) or repr(error)
    traceback_text = "".join(
        traceback.format_exception(
            type(error),
            error,
            error.__traceback__,
        )
    )

    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO import_errors (
                    account_id,
                    filename,
                    file_path,
                    source_hash,
                    extractor,
                    error_type,
                    error_message,
                    traceback,
                    status,
                    first_seen,
                    last_seen,
                    occurrence_count
                )
                VALUES (
                    :account_id,
                    :filename,
                    :file_path,
                    :source_hash,
                    :extractor,
                    :error_type,
                    :error_message,
                    :traceback,
                    'pending',
                    CURRENT_TIMESTAMP,
                    CURRENT_TIMESTAMP,
                    1
                )
                ON CONFLICT (account_id, file_path)
                DO UPDATE SET
                    filename = excluded.filename,
                    source_hash = excluded.source_hash,
                    extractor = excluded.extractor,
                    error_type = excluded.error_type,
                    error_message = excluded.error_message,
                    traceback = excluded.traceback,
                    status = 'pending',
                    last_seen = CURRENT_TIMESTAMP,
                    resolved_at = NULL,
                    occurrence_count = import_errors.occurrence_count + 1
                """
            ),
            {
                "account_id": account_id,
                "filename": filename,
                "file_path": file_path,
                "source_hash": source_hash,
                "extractor": extractor_name,
                "error_type": error_type,
                "error_message": error_message,
                "traceback": traceback_text,
            },
        )


def resolve_import_error(
    account_id: int,
    file_path: str,
) -> None:
    """Resolve a prior import error after the file imports successfully."""
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                UPDATE import_errors
                SET
                    status = 'resolved',
                    resolved_at = CURRENT_TIMESTAMP,
                    last_seen = CURRENT_TIMESTAMP
                WHERE account_id = :account_id
                  AND file_path = :file_path
                  AND status = 'pending'
                """
            ),
            {
                "account_id": account_id,
                "file_path": file_path,
            },
        )


def load_open_import_errors() -> pd.DataFrame:
    """Load unresolved statement-import errors."""
    query = text(
        """
        SELECT
            import_errors.id,
            import_errors.account_id,
            accounts.name AS account_name,
            import_errors.filename,
            import_errors.file_path,
            import_errors.source_hash,
            import_errors.extractor,
            import_errors.error_type,
            import_errors.error_message,
            import_errors.traceback,
            import_errors.first_seen,
            import_errors.last_seen,
            import_errors.occurrence_count
        FROM import_errors
        JOIN accounts
            ON import_errors.account_id = accounts.id
        WHERE import_errors.status = 'pending'
        ORDER BY import_errors.last_seen DESC, import_errors.id DESC
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            parse_dates=["first_seen", "last_seen"],
        )


def load_recent_resolved_import_errors(limit: int = 50) -> pd.DataFrame:
    """Load recently resolved statement-import errors."""
    query = text(
        """
        SELECT
            import_errors.id,
            accounts.name AS account_name,
            import_errors.filename,
            import_errors.extractor,
            import_errors.error_type,
            import_errors.occurrence_count,
            import_errors.resolved_at
        FROM import_errors
        JOIN accounts
            ON import_errors.account_id = accounts.id
        WHERE import_errors.status = 'resolved'
        ORDER BY import_errors.resolved_at DESC
        LIMIT :limit
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            params={"limit": limit},
            parse_dates=["resolved_at"],
        )


def count_open_import_errors() -> int:
    """Count unresolved statement-import errors."""
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM import_errors
                    WHERE status = 'pending'
                    """
                )
            ).scalar_one()
        )


def file_still_exists(file_path: str) -> bool:
    """Return whether the errored statement still exists."""
    return Path(file_path).is_file()
