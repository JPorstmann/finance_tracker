from sqlalchemy import text
from sqlalchemy.engine import Connection

from finance_tracker.instruments import (
    load_unresolved_instruments,
    update_instrument_mapping,
)
from finance_tracker.market_data.deka import resolve_isins as resolve_deka_isins
from finance_tracker.market_data.openfigi import resolve_isins as resolve_openfigi_isins


def _record_mapping_review(
    connection: Connection,
    instrument_id: int,
    message: str,
) -> None:
    """Create or refresh a mapping review using the active transaction."""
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
    """Resolve an existing mapping review using the active transaction."""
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


def _apply_deka_mapping(
    connection: Connection,
    instrument: dict,
    deka_match: dict,
) -> None:
    """Configure one exact-ISIN Deka mapping."""
    update_instrument_mapping(
        connection=connection,
        instrument_id=int(instrument["id"]),
        figi=None,
        ticker=None,
        exchange=None,
        mic_code=None,
        currency=deka_match["currency"],
        price_provider="deka",
        price_lookup_key=instrument["isin"],
        mapping_status="confirmed",
    )

    _resolve_mapping_review(
        connection=connection,
        instrument_id=int(instrument["id"]),
    )


def resolve_unmapped_instruments(
    connection: Connection,
) -> int:
    """
    Resolve unresolved instruments using Deka and OpenFIGI.

    Deka-branded funds are first checked against Deka's official price list by
    exact ISIN. Remaining instruments use OpenFIGI/Yahoo, with Deka retained as
    a fallback when OpenFIGI cannot provide a usable mapping.
    """
    instruments = [
        dict(instrument)
        for instrument in load_unresolved_instruments(connection)
    ]

    if not instruments:
        return 0

    resolved_count = 0
    deka_named = [
        instrument
        for instrument in instruments
        if str(instrument["name"] or "").lower().startswith("deka-")
    ]

    try:
        deka_matches = resolve_deka_isins(
            [
                instrument["isin"]
                for instrument in deka_named
            ]
        ) if deka_named else {}
    except RuntimeError:
        deka_matches = {}

    remaining = []

    for instrument in instruments:
        isin = instrument["isin"]
        deka_match = deka_matches.get(isin)

        if deka_match is not None:
            _apply_deka_mapping(
                connection=connection,
                instrument=instrument,
                deka_match=deka_match,
            )
            resolved_count += 1
        else:
            remaining.append(instrument)

    if not remaining:
        return resolved_count

    openfigi = resolve_openfigi_isins(
        [
            instrument["isin"]
            for instrument in remaining
        ]
    )

    deka_fallback = []

    for instrument in remaining:
        instrument_id = int(instrument["id"])
        isin = instrument["isin"]
        candidates = openfigi.get(isin, [])

        if len(candidates) != 1:
            deka_fallback.append(instrument)
            continue

        candidate = candidates[0]
        ticker = candidate.get("ticker")
        exchange = candidate.get("exchCode")
        figi = candidate.get("figi")

        if ticker is None or exchange is None:
            deka_fallback.append(instrument)
            continue

        update_instrument_mapping(
            connection=connection,
            instrument_id=instrument_id,
            figi=figi,
            ticker=ticker,
            exchange=exchange,
            mic_code=None,
            currency=instrument["currency"] or "EUR",
            price_provider="yahoo",
            price_lookup_key=None,
            mapping_status="auto_resolved",
        )

        _resolve_mapping_review(
            connection=connection,
            instrument_id=instrument_id,
        )
        resolved_count += 1

    if not deka_fallback:
        return resolved_count

    try:
        fallback_matches = resolve_deka_isins(
            [
                instrument["isin"]
                for instrument in deka_fallback
            ]
        )
    except RuntimeError:
        fallback_matches = {}

    for instrument in deka_fallback:
        instrument_id = int(instrument["id"])
        isin = instrument["isin"]
        deka_match = fallback_matches.get(isin)

        if deka_match is not None:
            _apply_deka_mapping(
                connection=connection,
                instrument=instrument,
                deka_match=deka_match,
            )
            resolved_count += 1
            continue

        _record_mapping_review(
            connection=connection,
            instrument_id=instrument_id,
            message=(
                "Neither OpenFIGI nor the Deka price list returned a usable "
                f"mapping for {isin}."
            ),
        )

    return resolved_count
