from sqlalchemy import text
from sqlalchemy.engine import Connection

from finance_tracker.instruments import (
    load_unresolved_instruments,
    update_instrument_mapping,
)
from finance_tracker.market_data.openfigi import resolve_isins


def _record_mapping_review(
    connection: Connection,
    instrument_id: int,
    message: str,
) -> None:
    """
    Create or refresh a mapping review using the active transaction.

    Args:
        connection: Active database connection.
        instrument_id: Instrument database ID.
        message: Mapping failure explanation.
    """
    connection.execute(
        text(
            """
            INSERT INTO ticker_reviews (
                instrument_id,
                issue_type,
                status,
                attempted_symbol,
                error_message,
                created_at,
                updated_at
            )
            VALUES (
                :instrument_id,
                'mapping',
                'pending',
                NULL,
                :error_message,
                CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP
            )
            ON CONFLICT (instrument_id, issue_type)
            DO UPDATE SET
                status = 'pending',
                attempted_symbol = NULL,
                error_message = excluded.error_message,
                updated_at = CURRENT_TIMESTAMP,
                resolved_at = NULL
            """
        ),
        {
            "instrument_id": instrument_id,
            "error_message": message,
        },
    )


def _resolve_mapping_review(
    connection: Connection,
    instrument_id: int,
) -> None:
    """
    Resolve an existing mapping review using the active transaction.

    Args:
        connection: Active database connection.
        instrument_id: Instrument database ID.
    """
    connection.execute(
        text(
            """
            UPDATE ticker_reviews
            SET
                status = 'resolved',
                updated_at = CURRENT_TIMESTAMP,
                resolved_at = CURRENT_TIMESTAMP
            WHERE instrument_id = :instrument_id
              AND issue_type = 'mapping'
              AND status = 'pending'
            """
        ),
        {"instrument_id": instrument_id},
    )


def resolve_unmapped_instruments(
    connection: Connection,
) -> int:
    """
    Resolve unresolved instruments using OpenFIGI.

    Ambiguous or incomplete OpenFIGI results are added directly to the ticker
    review queue. Yahoo-specific symbol exceptions are no longer hard-coded;
    they are stored persistently as price_lookup_key overrides after review.

    Args:
        connection: Active database connection.

    Returns:
        Number of instruments successfully resolved.
    """
    instruments = load_unresolved_instruments(connection)

    if not instruments:
        return 0

    isins = [
        instrument["isin"]
        for instrument in instruments
    ]

    resolved = resolve_isins(isins)
    resolved_count = 0

    for instrument in instruments:
        instrument_id = int(instrument["id"])
        isin = instrument["isin"]
        candidates = resolved.get(isin, [])

        if len(candidates) != 1:
            _record_mapping_review(
                connection=connection,
                instrument_id=instrument_id,
                message=(
                    "OpenFIGI did not return exactly one unambiguous mapping "
                    f"for {isin}."
                ),
            )
            continue

        candidate = candidates[0]
        ticker = candidate.get("ticker")
        exchange = candidate.get("exchCode")
        figi = candidate.get("figi")

        if ticker is None or exchange is None:
            _record_mapping_review(
                connection=connection,
                instrument_id=instrument_id,
                message=(
                    "OpenFIGI returned a candidate without both ticker and "
                    f"exchange for {isin}."
                ),
            )
            continue

        update_instrument_mapping(
            connection=connection,
            instrument_id=instrument_id,
            figi=figi,
            ticker=ticker,
            exchange=exchange,
            mic_code=None,
            currency="EUR",
            price_provider="yahoo",
            price_lookup_key=None,
            mapping_status="auto_resolved",
        )

        _resolve_mapping_review(
            connection=connection,
            instrument_id=instrument_id,
        )

        resolved_count += 1

    return resolved_count
