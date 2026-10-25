from datetime import date

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.deka import (
    fetch_price_table as fetch_deka_price_table,
    lookup_price as lookup_deka_price,
)
from finance_tracker.market_data.metadata import (
    fetch_yahoo_metadata,
    metadata_refresh_required,
    upsert_instrument_metadata,
)
from finance_tracker.market_data.price_cache import (
    cache_price_history,
    upsert_cached_price,
)
from finance_tracker.market_data.ticker_review import (
    record_ticker_review,
    resolve_ticker_review,
)
from finance_tracker.market_data.yahoo import build_yahoo_symbol


DEFAULT_PRICE_START_DATE = date(2022, 1, 1)


def _build_attempted_symbol(
    ticker: str | None,
    exchange: str | None,
    price_lookup_key: str | None,
) -> str | None:
    """Build the Yahoo symbol used for a market-data request."""
    try:
        return build_yahoo_symbol(
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
        )
    except ValueError:
        return None


def _count_cached_prices(
    instrument_id: int,
    source: str,
) -> int:
    """Count cached prices for one instrument and provider."""
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM security_prices
                    WHERE instrument_id = :instrument_id
                      AND source = :source
                    """
                ),
                {
                    "instrument_id": instrument_id,
                    "source": source,
                },
            ).scalar_one()
        )


def _load_deka_table():
    """Load Deka prices without making a provider outage fatal."""
    try:
        return fetch_deka_price_table()
    except RuntimeError:
        return None


def _switch_to_deka(
    instrument: dict,
    deka_price: dict,
) -> None:
    """Switch an instrument to the Deka price provider."""
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                UPDATE instruments
                SET
                    currency = COALESCE(:currency, currency),
                    price_provider = 'deka',
                    price_lookup_key = :isin,
                    mapping_status = 'confirmed'
                WHERE id = :instrument_id
                """
            ),
            {
                "instrument_id": int(instrument["id"]),
                "isin": instrument["isin"],
                "currency": deka_price["currency"],
            },
        )

        upsert_cached_price(
            connection=connection,
            instrument_id=int(instrument["id"]),
            price_date=deka_price["date"],
            price=deka_price["price"],
            currency=deka_price["currency"],
            source="deka",
        )

    resolve_ticker_review(
        instrument_id=int(instrument["id"]),
        issue_type="mapping",
    )
    resolve_ticker_review(
        instrument_id=int(instrument["id"]),
        issue_type="price",
    )


def _cache_deka_price(
    instrument: dict,
    deka_table,
) -> int:
    """Cache the current Deka Rücknahmepreis for one instrument."""
    if deka_table is None:
        record_ticker_review(
            instrument_id=int(instrument["id"]),
            issue_type="price",
            attempted_symbol=instrument["isin"],
            error_message="Deka price service is currently unavailable.",
        )
        return 0

    result = lookup_deka_price(
        price_table=deka_table,
        isin=instrument["price_lookup_key"] or instrument["isin"],
    )

    if result is None:
        record_ticker_review(
            instrument_id=int(instrument["id"]),
            issue_type="price",
            attempted_symbol=instrument["isin"],
            error_message="ISIN is not present in the current Deka price list.",
        )
        return 0

    with engine.begin() as connection:
        upsert_cached_price(
            connection=connection,
            instrument_id=int(instrument["id"]),
            price_date=result["date"],
            price=result["price"],
            currency=result["currency"],
            source="deka",
        )

    resolve_ticker_review(
        instrument_id=int(instrument["id"]),
        issue_type="price",
    )
    return 1


def _try_deka_fallback(
    instrument: dict,
    deka_table,
) -> int:
    """Try an exact-ISIN Deka fallback after a Yahoo price failure."""
    if deka_table is None:
        return 0

    result = lookup_deka_price(
        price_table=deka_table,
        isin=instrument["isin"],
    )

    if result is None:
        return 0

    _switch_to_deka(
        instrument=instrument,
        deka_price=result,
    )
    return 1


def sync_market_prices(
    start_date: date = DEFAULT_PRICE_START_DATE,
    end_date: date | None = None,
) -> int:
    """
    Cache market prices using each instrument's configured provider.

    Yahoo retains historical caching. Deka caches the latest official
    Rücknahmepreis. Failed Yahoo lookups try an exact-ISIN Deka fallback.
    """
    end_date = end_date or date.today()

    query = text(
        """
        SELECT
            id,
            isin,
            name,
            ticker,
            exchange,
            currency,
            price_provider,
            price_lookup_key
        FROM instruments
        WHERE mapping_status IN (
            'auto_resolved',
            'confirmed'
        )
        ORDER BY id
        """
    )

    with engine.connect() as connection:
        instruments = [
            dict(row)
            for row in connection.execute(query).mappings().all()
        ]

    deka_table = None
    deka_loaded = False
    cached_rows = 0

    for instrument in instruments:
        provider = str(instrument["price_provider"] or "yahoo").lower()
        instrument_id = int(instrument["id"])

        if provider == "yahoo" and str(instrument["name"] or "").lower().startswith("deka-"):
            if not deka_loaded:
                deka_table = _load_deka_table()
                deka_loaded = True

            if deka_table is not None:
                deka_price = lookup_deka_price(
                    price_table=deka_table,
                    isin=instrument["isin"],
                )

                if deka_price is not None:
                    _switch_to_deka(
                        instrument=instrument,
                        deka_price=deka_price,
                    )
                    cached_rows += 1
                    continue

        if provider == "deka":
            if not deka_loaded:
                deka_table = _load_deka_table()
                deka_loaded = True

            cached_rows += _cache_deka_price(
                instrument=instrument,
                deka_table=deka_table,
            )
            continue

        if provider != "yahoo":
            record_ticker_review(
                instrument_id=instrument_id,
                issue_type="price",
                attempted_symbol=instrument["price_lookup_key"],
                error_message=f"Unsupported price provider: {provider}",
            )
            continue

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
            fetched_rows = 0
            yahoo_error = str(exc)
        else:
            yahoo_error = "Yahoo returned no usable price history."

        cached_rows += fetched_rows

        if _count_cached_prices(instrument_id, "yahoo") > 0:
            resolve_ticker_review(
                instrument_id=instrument_id,
                issue_type="price",
            )
            continue

        if not deka_loaded:
            deka_table = _load_deka_table()
            deka_loaded = True

        fallback_rows = _try_deka_fallback(
            instrument=instrument,
            deka_table=deka_table,
        )
        cached_rows += fallback_rows

        if fallback_rows:
            continue

        record_ticker_review(
            instrument_id=instrument_id,
            issue_type="price",
            attempted_symbol=attempted_symbol,
            error_message=yahoo_error,
        )

    return cached_rows


def sync_instrument_metadata() -> int:
    """
    Refresh Yahoo metadata for instruments using the Yahoo provider.

    Deka-priced instruments are skipped because Yahoo metadata is not required
    for their valuation.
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
          AND COALESCE(price_provider, 'yahoo') = 'yahoo'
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
