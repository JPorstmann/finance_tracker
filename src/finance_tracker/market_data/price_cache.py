from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

from finance_tracker.market_data.yahoo import (
    get_daily_prices,
    get_price_on_or_after,
)


PRICE_SOURCE = "yahoo"


def upsert_cached_price(
    connection: Connection,
    instrument_id: int,
    price_date: date,
    price: float,
    currency: str,
    source: str,
) -> None:
    """Insert or update one cached security price."""
    connection.execute(
        text(
            """
            INSERT INTO security_prices (
                instrument_id,
                price_date,
                price,
                currency,
                source
            )
            VALUES (
                :instrument_id,
                :price_date,
                :price,
                :currency,
                :source
            )
            ON CONFLICT (
                instrument_id,
                price_date,
                source
            )
            DO UPDATE SET
                price = excluded.price,
                currency = excluded.currency,
                retrieved_at = CURRENT_TIMESTAMP
            """
        ),
        {
            "instrument_id": instrument_id,
            "price_date": price_date.isoformat(),
            "price": price,
            "currency": currency,
            "source": source,
        },
    )


def _upsert_price(
    connection: Connection,
    instrument_id: int,
    price_date: date,
    price: float,
    currency: str,
) -> None:
    """Cache one Yahoo price."""
    upsert_cached_price(
        connection=connection,
        instrument_id=instrument_id,
        price_date=price_date,
        price=price,
        currency=currency,
        source=PRICE_SOURCE,
    )


def _load_cached_date_range(
    connection: Connection,
    instrument_id: int,
) -> tuple[date | None, date | None]:
    """
    Load the earliest and latest cached Yahoo price dates.

    Args:
        connection: Active database connection.
        instrument_id: Database instrument ID.

    Returns:
        Earliest and latest cached dates.
    """
    row = connection.execute(
        text(
            """
            SELECT
                MIN(price_date) AS earliest_date,
                MAX(price_date) AS latest_date
            FROM security_prices
            WHERE instrument_id = :instrument_id
              AND source = :source
            """
        ),
        {
            "instrument_id": instrument_id,
            "source": PRICE_SOURCE,
        },
    ).mappings().one()

    earliest = row["earliest_date"]
    latest = row["latest_date"]

    return (
        date.fromisoformat(str(earliest)) if earliest is not None else None,
        date.fromisoformat(str(latest)) if latest is not None else None,
    )


def _cache_price_range(
    connection: Connection,
    instrument_id: int,
    ticker: str | None,
    exchange: str | None,
    price_lookup_key: str | None,
    start_date: date,
    end_date: date,
    currency: str,
) -> int:
    """
    Retrieve and cache one continuous Yahoo price range.

    Missing Yahoo history is treated as an empty result rather than an error.

    Args:
        connection: Active database connection.
        instrument_id: Database instrument ID.
        ticker: OpenFIGI ticker.
        exchange: OpenFIGI exchange code.
        price_lookup_key: Explicit Yahoo Finance symbol override.
        start_date: Inclusive start date.
        end_date: Inclusive end date.
        currency: Trading currency.

    Returns:
        Number of fetched price rows.
    """
    if start_date > end_date:
        return 0

    try:
        prices = get_daily_prices(
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
            start_date=start_date,
            end_date=end_date,
        )
    except RuntimeError:
        return 0

    for row in prices.itertuples(index=False):
        _upsert_price(
            connection=connection,
            instrument_id=instrument_id,
            price_date=row.date,
            price=float(row.price),
            currency=currency,
        )

    return len(prices)

def _cache_earliest_available_price(
    connection: Connection,
    instrument_id: int,
    ticker: str | None,
    exchange: str | None,
    price_lookup_key: str | None,
    target_date: date,
    currency: str,
) -> int:
    """
    Cache Yahoo's first available price on or after a target date.

    Args:
        connection: Active database connection.
        instrument_id: Database instrument ID.
        ticker: OpenFIGI ticker.
        exchange: OpenFIGI exchange code.
        price_lookup_key: Explicit Yahoo Finance symbol override.
        target_date: Requested historical date.
        currency: Trading currency.

    Returns:
        One if a price was cached, otherwise zero.
    """
    try:
        result = get_price_on_or_after(
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
            target_date=target_date,
        )
    except RuntimeError:
        return 0

    _upsert_price(
        connection=connection,
        instrument_id=instrument_id,
        price_date=result["date"],
        price=result["price"],
        currency=currency,
    )

    return 1

def cache_price_history(
    connection: Connection,
    instrument_id: int,
    ticker: str | None,
    exchange: str | None,
    price_lookup_key: str | None,
    start_date: date,
    end_date: date,
    currency: str = "EUR",
) -> int:
    """
    Retrieve and cache missing Yahoo historical prices.

    Existing cached data is reused. Missing history before the earliest cached price
    and after the latest cached price is fetched separately.

    If Yahoo has no data for an older requested range, the earliest available
    Yahoo price is cached instead.

    Args:
        connection: Active database connection.
        instrument_id: Database instrument ID.
        ticker: OpenFIGI ticker.
        exchange: OpenFIGI exchange code.
        price_lookup_key: Explicit Yahoo Finance symbol override.
        start_date: Requested inclusive history start date.
        end_date: Requested inclusive history end date.
        currency: Trading currency.

    Returns:
        Number of newly fetched or fallback-cached price rows.
    """
    earliest_cached, latest_cached = _load_cached_date_range(
        connection=connection,
        instrument_id=instrument_id,
    )

    if earliest_cached is None or latest_cached is None:
        fetched_rows = _cache_price_range(
            connection=connection,
            instrument_id=instrument_id,
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
            start_date=start_date,
            end_date=end_date,
            currency=currency,
        )

        if fetched_rows > 0:
            return fetched_rows

        return _cache_earliest_available_price(
            connection=connection,
            instrument_id=instrument_id,
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
            target_date=start_date,
            currency=currency,
        )

    fetched_rows = 0

    if start_date < earliest_cached:
        left_end = earliest_cached - timedelta(days=1)

        left_rows = _cache_price_range(
            connection=connection,
            instrument_id=instrument_id,
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
            start_date=start_date,
            end_date=left_end,
            currency=currency,
        )

        fetched_rows += left_rows

        if left_rows == 0:
            fetched_rows += _cache_earliest_available_price(
                connection=connection,
                instrument_id=instrument_id,
                ticker=ticker,
                exchange=exchange,
                price_lookup_key=price_lookup_key,
                target_date=start_date,
                currency=currency,
            )

    if end_date > latest_cached:
        right_start = latest_cached + timedelta(days=1)

        fetched_rows += _cache_price_range(
            connection=connection,
            instrument_id=instrument_id,
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
            start_date=right_start,
            end_date=end_date,
            currency=currency,
        )

    return fetched_rows

def cache_price_for_date(
    connection: Connection,
    instrument_id: int,
    ticker: str | None,
    exchange: str | None,
    price_lookup_key: str | None,
    target_date: date,
    currency: str = "EUR",
) -> dict:
    """
    Retrieve and cache a price for a requested date.

    Yahoo's first available price is used if the requested date predates
    available history. If the requested date is later than available history,
    the latest available price is used.

    Args:
        connection: Active database connection.
        instrument_id: Database instrument ID.
        ticker: OpenFIGI ticker.
        exchange: OpenFIGI exchange code.
        price_lookup_key: Explicit Yahoo Finance symbol override.
        target_date: Requested valuation date.
        currency: Trading currency.

    Returns:
        Cached price information.
    """
    result = get_price_on_or_after(
        ticker=ticker,
        exchange=exchange,
        price_lookup_key=price_lookup_key,
        target_date=target_date,
    )

    _upsert_price(
        connection=connection,
        instrument_id=instrument_id,
        price_date=result["date"],
        price=result["price"],
        currency=currency,
    )

    return {
        "requested_date": target_date,
        "price_date": result["date"],
        "price": result["price"],
        "currency": currency,
        "source": PRICE_SOURCE,
    }

def _load_configured_price_source(
    connection: Connection,
    instrument_id: int,
) -> str:
    """Load the configured price provider for an instrument."""
    source = connection.execute(
        text(
            """
            SELECT price_provider
            FROM instruments
            WHERE id = :instrument_id
            """
        ),
        {"instrument_id": instrument_id},
    ).scalar_one_or_none()

    return str(source or PRICE_SOURCE)


def load_cached_price_on_or_after(
    connection: Connection,
    instrument_id: int,
    target_date: date,
) -> dict | None:
    """Load the first configured-provider price on or after a requested date."""
    source = _load_configured_price_source(
        connection=connection,
        instrument_id=instrument_id,
    )

    price = connection.execute(
        text(
            """
            SELECT
                price_date,
                price,
                currency,
                source
            FROM security_prices
            WHERE instrument_id = :instrument_id
              AND source = :source
              AND price_date >= :target_date
            ORDER BY price_date
            LIMIT 1
            """
        ),
        {
            "instrument_id": instrument_id,
            "source": source,
            "target_date": target_date.isoformat(),
        },
    ).mappings().first()

    if price is None:
        price = connection.execute(
            text(
                """
                SELECT
                    price_date,
                    price,
                    currency,
                    source
                FROM security_prices
                WHERE instrument_id = :instrument_id
                  AND source = :source
                ORDER BY price_date DESC
                LIMIT 1
                """
            ),
            {
                "instrument_id": instrument_id,
                "source": source,
            },
        ).mappings().first()

    if price is None:
        return None

    return {
        "price_date": date.fromisoformat(str(price["price_date"])),
        "price": float(price["price"]),
        "currency": price["currency"],
        "source": price["source"],
    }


def load_cached_price_on_or_before(
    connection: Connection,
    instrument_id: int,
    target_date: date,
) -> dict | None:
    """Load the latest configured-provider price on or before a requested date."""
    source = _load_configured_price_source(
        connection=connection,
        instrument_id=instrument_id,
    )

    price = connection.execute(
        text(
            """
            SELECT
                price_date,
                price,
                currency,
                source
            FROM security_prices
            WHERE instrument_id = :instrument_id
              AND source = :source
              AND price_date <= :target_date
            ORDER BY price_date DESC
            LIMIT 1
            """
        ),
        {
            "instrument_id": instrument_id,
            "source": source,
            "target_date": target_date.isoformat(),
        },
    ).mappings().first()

    if price is None:
        return None

    return {
        "price_date": date.fromisoformat(str(price["price_date"])),
        "price": float(price["price"]),
        "currency": price["currency"],
        "source": price["source"],
    }


def load_cached_price_history(
    connection: Connection,
    instrument_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> pd.DataFrame:
    """Load configured-provider cached prices for an instrument."""
    source = _load_configured_price_source(
        connection=connection,
        instrument_id=instrument_id,
    )

    query = """
        SELECT
            price_date,
            price,
            currency,
            source
        FROM security_prices
        WHERE instrument_id = :instrument_id
          AND source = :source
    """

    params = {
        "instrument_id": instrument_id,
        "source": source,
    }

    if start_date is not None:
        query += " AND price_date >= :start_date"
        params["start_date"] = start_date.isoformat()

    if end_date is not None:
        query += " AND price_date <= :end_date"
        params["end_date"] = end_date.isoformat()

    query += " ORDER BY price_date"

    return pd.read_sql(
        text(query),
        connection,
        params=params,
        parse_dates=["price_date"],
    )
