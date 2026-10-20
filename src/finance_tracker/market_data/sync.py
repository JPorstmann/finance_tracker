from datetime import date, timedelta

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.metadata import (
    fetch_yahoo_metadata,
    metadata_refresh_required,
    upsert_instrument_metadata,
)
from finance_tracker.market_data.price_cache import cache_price_history
from finance_tracker.market_data.ticker_review import (
    record_ticker_review,
    resolve_ticker_review,
)
from finance_tracker.market_data.yahoo import build_yahoo_symbol


DEFAULT_PRICE_START_DATE = date(2022, 1, 1)
MAX_PRICE_AGE_DAYS = 7


def _build_attempted_symbol(
    ticker: str | None,
    exchange: str | None,
    price_lookup_key: str | None,
) -> str | None:
    """
    Build the Yahoo symbol used for a market-data request.

    Args:
        ticker: Instrument ticker.
        exchange: OpenFIGI exchange code.
        price_lookup_key: Explicit Yahoo symbol override.

    Returns:
        Yahoo symbol or None if no symbol can be constructed.
    """
    try:
        return build_yahoo_symbol(
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
        )
    except ValueError:
        return None


def _load_cached_price_state(
    instrument_id: int,
) -> tuple[int, date | None]:
    """
    Load Yahoo price-cache count and newest cached date.

    Args:
        instrument_id: Instrument database ID.

    Returns:
        Cached row count and latest cached price date.
    """
    with engine.connect() as connection:
        row = connection.execute(
            text(
                """
                SELECT
                    COUNT(*) AS price_count,
                    MAX(price_date) AS latest_price_date
                FROM security_prices
                WHERE instrument_id = :instrument_id
                  AND source = 'yahoo'
                """
            ),
            {"instrument_id": instrument_id},
        ).mappings().one()

    latest = row["latest_price_date"]

    return (
        int(row["price_count"]),
        date.fromisoformat(str(latest)) if latest is not None else None,
    )


def _price_cache_is_current(
    latest_price_date: date | None,
    requested_end_date: date,
) -> bool:
    """
    Check whether cached Yahoo data is recent enough.

    A seven-day tolerance avoids false failures around weekends and market
    holidays while still surfacing stale or broken symbols.

    Args:
        latest_price_date: Newest cached Yahoo price date.
        requested_end_date: Requested sync end date.

    Returns:
        True if the cache is sufficiently current.
    """
    if latest_price_date is None:
        return False

    threshold = requested_end_date - timedelta(days=MAX_PRICE_AGE_DAYS)

    return latest_price_date >= threshold


def sync_market_prices(
    start_date: date = DEFAULT_PRICE_START_DATE,
    end_date: date | None = None,
) -> int:
    """
    Cache Yahoo price history for all resolved instruments.

    Failed, empty, or stale Yahoo lookups are added to the ticker review queue.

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
        instrument_id = int(instrument["id"])
        attempted_symbol = _build_attempted_symbol(
            ticker=instrument["ticker"],
            exchange=instrument["exchange"],
            price_lookup_key=instrument["price_lookup_key"],
        )

        try:
            with engine.begin() as connection:
                fetched_rows = cache_price_history(
                    connection=connection,
                    instrument_id=instrument_id,
                    ticker=instrument["ticker"],
                    exchange=instrument["exchange"],
                    price_lookup_key=instrument["price_lookup_key"],
                    start_date=start_date,
                    end_date=end_date,
                    currency=instrument["currency"] or "EUR",
                )
        except Exception as exc:
            record_ticker_review(
                instrument_id=instrument_id,
                issue_type="price",
                attempted_symbol=attempted_symbol,
                error_message=str(exc),
            )
            continue

        cached_rows += fetched_rows
        cached_count, latest_price_date = _load_cached_price_state(
            instrument_id
        )

        if cached_count == 0:
            record_ticker_review(
                instrument_id=instrument_id,
                issue_type="price",
                attempted_symbol=attempted_symbol,
                error_message="Yahoo returned no usable price history.",
            )
            continue

        if not _price_cache_is_current(
            latest_price_date=latest_price_date,
            requested_end_date=end_date,
        ):
            record_ticker_review(
                instrument_id=instrument_id,
                issue_type="price",
                attempted_symbol=attempted_symbol,
                error_message=(
                    "Yahoo price cache is stale. Latest cached price: "
                    f"{latest_price_date}."
                ),
            )
            continue

        resolve_ticker_review(
            instrument_id=instrument_id,
            issue_type="price",
        )

    return cached_rows


def sync_instrument_metadata() -> int:
    """
    Refresh stale or missing Yahoo metadata for resolved instruments.

    Failed Yahoo metadata lookups are added to the ticker review queue.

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
        instrument_id = int(instrument["id"])

        with engine.connect() as connection:
            refresh_required = metadata_refresh_required(
                connection=connection,
                instrument_id=instrument_id,
            )

        if not refresh_required:
            resolve_ticker_review(
                instrument_id=instrument_id,
                issue_type="metadata",
            )
            continue

        attempted_symbol = _build_attempted_symbol(
            ticker=instrument["ticker"],
            exchange=instrument["exchange"],
            price_lookup_key=instrument["price_lookup_key"],
        )

        try:
            metadata = fetch_yahoo_metadata(
                ticker=instrument["ticker"],
                exchange=instrument["exchange"],
                price_lookup_key=instrument["price_lookup_key"],
                instrument_name=instrument["name"],
            )
        except Exception as exc:
            record_ticker_review(
                instrument_id=instrument_id,
                issue_type="metadata",
                attempted_symbol=attempted_symbol,
                error_message=str(exc),
            )
            continue

        try:
            with engine.begin() as connection:
                upsert_instrument_metadata(
                    connection=connection,
                    instrument_id=instrument_id,
                    metadata=metadata,
                )
        except Exception as exc:
            record_ticker_review(
                instrument_id=instrument_id,
                issue_type="metadata",
                attempted_symbol=attempted_symbol,
                error_message=f"Metadata cache update failed: {exc}",
            )
            continue

        resolve_ticker_review(
            instrument_id=instrument_id,
            issue_type="metadata",
        )
        refreshed += 1

    return refreshed
