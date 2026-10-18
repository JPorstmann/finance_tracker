from datetime import date

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.price_cache import cache_price_history
from finance_tracker.market_data.metadata import (
    fetch_yahoo_metadata,
    metadata_refresh_required,
    upsert_instrument_metadata,
)


DEFAULT_PRICE_START_DATE = date(2022, 1, 1)


def sync_market_prices(
    start_date: date = DEFAULT_PRICE_START_DATE,
    end_date: date | None = None,
) -> int:
    """
    Cache Yahoo price history for all resolved instruments.

    Args:
        start_date: Earliest requested Yahoo price date.
        end_date: Latest requested Yahoo price date.

    Returns:
        Number of newly cached price rows.
    """
    end_date = end_date or date.today()

    query = text(
        """
        SELECT
            id,
            ticker,
            exchange,
            currency,
            price_lookup_key
        FROM instruments
        WHERE mapping_status IN (
            'auto_resolved',
            'confirmed'
        )
          AND (
              price_lookup_key IS NOT NULL
              OR (
                  ticker IS NOT NULL
                  AND exchange IS NOT NULL
              )
          )
        ORDER BY id
        """
    )

    with engine.connect() as connection:
        instruments = connection.execute(query).mappings().all()

    cached_rows = 0

    for instrument in instruments:
        with engine.begin() as connection:
            cached_rows += cache_price_history(
                connection=connection,
                instrument_id=int(instrument["id"]),
                ticker=instrument["ticker"],
                exchange=instrument["exchange"],
                price_lookup_key=instrument["price_lookup_key"],
                start_date=start_date,
                end_date=end_date,
                currency=instrument["currency"] or "EUR",
            )

    return cached_rows

def sync_instrument_metadata() -> int:
    """
    Refresh stale or missing Yahoo metadata for resolved instruments.

    Returns:
        Number of metadata records refreshed.
    """
    query = text(
        """
        SELECT
            id,
            name,
            ticker,
            exchange,
            price_lookup_key
        FROM instruments
        WHERE mapping_status IN (
            'auto_resolved',
            'confirmed'
        )
          AND (
              price_lookup_key IS NOT NULL
              OR (
                  ticker IS NOT NULL
                  AND exchange IS NOT NULL
              )
          )
        ORDER BY id
        """
    )

    with engine.connect() as connection:
        instruments = connection.execute(query).mappings().all()

    refreshed = 0

    for instrument in instruments:
        with engine.connect() as connection:
            refresh_required = metadata_refresh_required(
                connection=connection,
                instrument_id=int(instrument["id"]),
            )

        if not refresh_required:
            continue

        try:
            metadata = fetch_yahoo_metadata(
                ticker=instrument["ticker"],
                exchange=instrument["exchange"],
                price_lookup_key=instrument["price_lookup_key"],
                instrument_name=instrument["name"],
            )
        except Exception:
            continue

        with engine.begin() as connection:
            upsert_instrument_metadata(
                connection=connection,
                instrument_id=int(instrument["id"]),
                metadata=metadata,
            )

        refreshed += 1

    return refreshed