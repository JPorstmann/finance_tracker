from datetime import date

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.yahoo import (
    build_yahoo_symbol,
    get_latest_price,
)


VALID_ISSUE_TYPES = {
    "mapping",
    "price",
    "metadata",
}


def record_ticker_review(
    instrument_id: int,
    issue_type: str,
    attempted_symbol: str | None,
    error_message: str | None,
) -> None:
    """
    Create or refresh a ticker review item.

    Args:
        instrument_id: Instrument database ID.
        issue_type: Mapping, price, or metadata failure.
        attempted_symbol: Yahoo symbol that was attempted.
        error_message: Failure explanation.
    """
    if issue_type not in VALID_ISSUE_TYPES:
        raise ValueError(f"Invalid ticker review issue type: {issue_type}")

    with engine.begin() as connection:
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
                    :issue_type,
                    'pending',
                    :attempted_symbol,
                    :error_message,
                    CURRENT_TIMESTAMP,
                    CURRENT_TIMESTAMP
                )
                ON CONFLICT (instrument_id, issue_type)
                DO UPDATE SET
                    status = 'pending',
                    attempted_symbol = excluded.attempted_symbol,
                    error_message = excluded.error_message,
                    updated_at = CURRENT_TIMESTAMP,
                    resolved_at = NULL
                """
            ),
            {
                "instrument_id": instrument_id,
                "issue_type": issue_type,
                "attempted_symbol": attempted_symbol,
                "error_message": error_message,
            },
        )


def resolve_ticker_review(
    instrument_id: int,
    issue_type: str | None = None,
) -> None:
    """
    Mark ticker review items as resolved.

    Args:
        instrument_id: Instrument database ID.
        issue_type: Optional single issue type to resolve.
    """
    query = """
        UPDATE ticker_reviews
        SET
            status = 'resolved',
            updated_at = CURRENT_TIMESTAMP,
            resolved_at = CURRENT_TIMESTAMP
        WHERE instrument_id = :instrument_id
          AND status = 'pending'
    """
    params: dict[str, object] = {
        "instrument_id": instrument_id,
    }

    if issue_type is not None:
        query += " AND issue_type = :issue_type"
        params["issue_type"] = issue_type

    with engine.begin() as connection:
        connection.execute(
            text(query),
            params,
        )


def dismiss_ticker_review(
    review_id: int,
) -> None:
    """
    Dismiss one ticker review without modifying the instrument mapping.

    Args:
        review_id: Ticker review database ID.
    """
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                UPDATE ticker_reviews
                SET
                    status = 'dismissed',
                    updated_at = CURRENT_TIMESTAMP,
                    resolved_at = CURRENT_TIMESTAMP
                WHERE id = :review_id
                  AND status = 'pending'
                """
            ),
            {"review_id": review_id},
        )


def reopen_ticker_review(
    review_id: int,
) -> None:
    """
    Reopen a resolved or dismissed ticker review.

    Args:
        review_id: Ticker review database ID.
    """
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                UPDATE ticker_reviews
                SET
                    status = 'pending',
                    updated_at = CURRENT_TIMESTAMP,
                    resolved_at = NULL
                WHERE id = :review_id
                """
            ),
            {"review_id": review_id},
        )


def load_ticker_review_queue() -> pd.DataFrame:
    """
    Load pending market-data review items.

    Returns:
        Pending ticker reviews with instrument and cache information.
    """
    query = text(
        """
        SELECT
            ticker_reviews.id AS review_id,
            ticker_reviews.issue_type,
            ticker_reviews.status,
            ticker_reviews.attempted_symbol,
            ticker_reviews.error_message,
            ticker_reviews.created_at,
            ticker_reviews.updated_at,
            instruments.id AS instrument_id,
            instruments.isin,
            instruments.name,
            instruments.ticker,
            instruments.exchange,
            instruments.price_lookup_key,
            instruments.price_provider,
            instruments.mapping_status,
            instrument_metadata.yahoo_symbol AS metadata_yahoo_symbol,
            instrument_metadata.metadata_status,
            instrument_metadata.retrieved_at AS metadata_retrieved_at,
            MIN(security_prices.price_date) AS first_price_date,
            MAX(security_prices.price_date) AS latest_price_date,
            COUNT(security_prices.id) AS cached_price_count
        FROM ticker_reviews
        JOIN instruments
            ON ticker_reviews.instrument_id = instruments.id
        LEFT JOIN instrument_metadata
            ON instruments.id = instrument_metadata.instrument_id
        LEFT JOIN security_prices
            ON instruments.id = security_prices.instrument_id
           AND security_prices.source = COALESCE(
               instruments.price_provider,
               'yahoo'
           )
        WHERE ticker_reviews.status = 'pending'
        GROUP BY
            ticker_reviews.id,
            ticker_reviews.issue_type,
            ticker_reviews.status,
            ticker_reviews.attempted_symbol,
            ticker_reviews.error_message,
            ticker_reviews.created_at,
            ticker_reviews.updated_at,
            instruments.id,
            instruments.isin,
            instruments.name,
            instruments.ticker,
            instruments.exchange,
            instruments.price_lookup_key,
            instruments.price_provider,
            instruments.mapping_status,
            instrument_metadata.yahoo_symbol,
            instrument_metadata.metadata_status,
            instrument_metadata.retrieved_at
        ORDER BY
            ticker_reviews.updated_at DESC,
            instruments.name
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            parse_dates=[
                "created_at",
                "updated_at",
                "metadata_retrieved_at",
                "first_price_date",
                "latest_price_date",
            ],
        )


def load_recent_ticker_reviews(
    limit: int = 50,
) -> pd.DataFrame:
    """
    Load recently closed ticker reviews.

    Args:
        limit: Maximum rows returned.

    Returns:
        Resolved and dismissed review records.
    """
    query = text(
        """
        SELECT
            ticker_reviews.id AS review_id,
            ticker_reviews.issue_type,
            ticker_reviews.status,
            ticker_reviews.attempted_symbol,
            ticker_reviews.error_message,
            ticker_reviews.resolved_at,
            instruments.id AS instrument_id,
            instruments.isin,
            instruments.name,
            instruments.price_lookup_key
        FROM ticker_reviews
        JOIN instruments
            ON ticker_reviews.instrument_id = instruments.id
        WHERE ticker_reviews.status IN ('resolved', 'dismissed')
        ORDER BY ticker_reviews.resolved_at DESC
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


def build_current_yahoo_symbol(
    ticker: str | None,
    exchange: str | None,
    price_lookup_key: str | None,
) -> str | None:
    """
    Build the currently configured Yahoo symbol.

    Args:
        ticker: Instrument ticker.
        exchange: OpenFIGI exchange code.
        price_lookup_key: Explicit Yahoo override.

    Returns:
        Current Yahoo symbol or None when it cannot be constructed.
    """
    try:
        return build_yahoo_symbol(
            ticker=ticker,
            exchange=exchange,
            price_lookup_key=price_lookup_key,
        )
    except (ValueError, RuntimeError):
        return None


def test_yahoo_symbol(
    yahoo_symbol: str,
) -> dict:
    """
    Test a manually supplied Yahoo Finance symbol.

    Args:
        yahoo_symbol: Explicit Yahoo symbol.

    Returns:
        Test result containing latest price.

    Raises:
        ValueError: If the symbol is empty.
        RuntimeError: If Yahoo has no usable data.
    """
    symbol = yahoo_symbol.strip()

    if not symbol:
        raise ValueError("Yahoo symbol must not be empty.")

    price = get_latest_price(
        ticker=symbol,
        exchange=None,
        price_lookup_key=symbol,
    )

    return {
        "symbol": symbol,
        "latest_price": float(price),
    }


def apply_yahoo_symbol_override(
    instrument_id: int,
    yahoo_symbol: str,
) -> dict:
    """
    Test and persist a Yahoo symbol override.

    Old Yahoo price and metadata cache rows are cleared because they may belong
    to the previously configured symbol.

    Args:
        instrument_id: Instrument database ID.
        yahoo_symbol: Explicit Yahoo Finance symbol.

    Returns:
        Successful Yahoo symbol test result.
    """
    result = test_yahoo_symbol(yahoo_symbol)
    symbol = result["symbol"]

    with engine.begin() as connection:
        instrument = connection.execute(
            text(
                """
                SELECT id
                FROM instruments
                WHERE id = :instrument_id
                """
            ),
            {"instrument_id": instrument_id},
        ).scalar_one_or_none()

        if instrument is None:
            raise ValueError(f"Instrument {instrument_id} does not exist.")

        connection.execute(
            text(
                """
                UPDATE instruments
                SET
                    price_lookup_key = :price_lookup_key,
                    price_provider = 'yahoo',
                    mapping_status = 'confirmed'
                WHERE id = :instrument_id
                """
            ),
            {
                "instrument_id": instrument_id,
                "price_lookup_key": symbol,
            },
        )

        connection.execute(
            text(
                """
                DELETE FROM security_prices
                WHERE instrument_id = :instrument_id
                  AND source = 'yahoo'
                """
            ),
            {"instrument_id": instrument_id},
        )

        connection.execute(
            text(
                """
                DELETE FROM instrument_metadata
                WHERE instrument_id = :instrument_id
                """
            ),
            {"instrument_id": instrument_id},
        )

        connection.execute(
            text(
                """
                UPDATE ticker_reviews
                SET
                    status = 'resolved',
                    updated_at = CURRENT_TIMESTAMP,
                    resolved_at = CURRENT_TIMESTAMP
                WHERE instrument_id = :instrument_id
                  AND status = 'pending'
                """
            ),
            {"instrument_id": instrument_id},
        )

    return result


def ensure_unresolved_mapping_reviews() -> int:
    """
    Add review items for unresolved instrument mappings.

    Returns:
        Number of unresolved instruments encountered.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT
                    id,
                    ticker,
                    exchange,
                    price_lookup_key
                FROM instruments
                WHERE mapping_status = 'unresolved'
                """
            )
        ).mappings().all()

    for row in rows:
        attempted_symbol = build_current_yahoo_symbol(
            ticker=row["ticker"],
            exchange=row["exchange"],
            price_lookup_key=row["price_lookup_key"],
        )

        record_ticker_review(
            instrument_id=int(row["id"]),
            issue_type="mapping",
            attempted_symbol=attempted_symbol,
            error_message="Instrument mapping could not be resolved automatically.",
        )

    return len(rows)


def ensure_failed_metadata_reviews() -> int:
    """
    Add review items for failed Yahoo metadata rows.

    Only instruments currently using Yahoo require Yahoo metadata review.

    Returns:
        Number of failed Yahoo metadata rows encountered.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT
                    instruments.id,
                    instruments.ticker,
                    instruments.exchange,
                    instruments.price_lookup_key,
                    instrument_metadata.yahoo_symbol
                FROM instruments
                JOIN instrument_metadata
                    ON instruments.id = instrument_metadata.instrument_id
                WHERE instrument_metadata.metadata_status = 'failed'
                  AND COALESCE(
                      instruments.price_provider,
                      'yahoo'
                  ) = 'yahoo'
                """
            )
        ).mappings().all()

    for row in rows:
        attempted_symbol = (
            row["yahoo_symbol"]
            or build_current_yahoo_symbol(
                ticker=row["ticker"],
                exchange=row["exchange"],
                price_lookup_key=row["price_lookup_key"],
            )
        )

        record_ticker_review(
            instrument_id=int(row["id"]),
            issue_type="metadata",
            attempted_symbol=attempted_symbol,
            error_message="Yahoo metadata retrieval failed.",
        )

    return len(rows)


def ensure_missing_price_reviews() -> int:
    """
    Add review items when a mapped instrument has no configured-provider price.

    Returns:
        Number of instruments without prices from their configured provider.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT
                    instruments.id,
                    instruments.isin,
                    instruments.ticker,
                    instruments.exchange,
                    instruments.price_lookup_key,
                    COALESCE(
                        instruments.price_provider,
                        'yahoo'
                    ) AS price_provider
                FROM instruments
                LEFT JOIN security_prices
                    ON instruments.id = security_prices.instrument_id
                   AND security_prices.source = COALESCE(
                       instruments.price_provider,
                       'yahoo'
                   )
                WHERE instruments.mapping_status IN (
                    'auto_resolved',
                    'confirmed'
                )
                GROUP BY
                    instruments.id,
                    instruments.isin,
                    instruments.ticker,
                    instruments.exchange,
                    instruments.price_lookup_key,
                    instruments.price_provider
                HAVING COUNT(security_prices.id) = 0
                """
            )
        ).mappings().all()

    for row in rows:
        provider = str(row["price_provider"]).lower()

        if provider == "yahoo":
            attempted_symbol = build_current_yahoo_symbol(
                ticker=row["ticker"],
                exchange=row["exchange"],
                price_lookup_key=row["price_lookup_key"],
            )
        else:
            attempted_symbol = (
                row["price_lookup_key"]
                or row["isin"]
            )

        record_ticker_review(
            instrument_id=int(row["id"]),
            issue_type="price",
            attempted_symbol=attempted_symbol,
            error_message=(
                f"No {provider} price data has been cached for this instrument."
            ),
        )

    return len(rows)


def resolve_obsolete_provider_reviews() -> int:
    """
    Resolve pending reviews that no longer apply to the configured provider.

    Mapping reviews are closed once an instrument is resolved. Price reviews
    are closed once the configured provider has cached data. Yahoo metadata
    reviews are closed when an instrument no longer uses Yahoo.

    Returns:
        Number of review rows resolved.
    """
    with engine.begin() as connection:
        result = connection.execute(
            text(
                """
                UPDATE ticker_reviews
                SET
                    status = 'resolved',
                    updated_at = CURRENT_TIMESTAMP,
                    resolved_at = CURRENT_TIMESTAMP
                WHERE status = 'pending'
                  AND (
                      (
                          issue_type = 'mapping'
                          AND instrument_id IN (
                              SELECT id
                              FROM instruments
                              WHERE mapping_status IN (
                                  'auto_resolved',
                                  'confirmed'
                              )
                          )
                      )
                      OR (
                          issue_type = 'price'
                          AND EXISTS (
                              SELECT 1
                              FROM instruments
                              JOIN security_prices
                                  ON instruments.id = security_prices.instrument_id
                                 AND security_prices.source = COALESCE(
                                     instruments.price_provider,
                                     'yahoo'
                                 )
                              WHERE instruments.id = ticker_reviews.instrument_id
                          )
                      )
                      OR (
                          issue_type = 'metadata'
                          AND instrument_id IN (
                              SELECT id
                              FROM instruments
                              WHERE COALESCE(
                                  price_provider,
                                  'yahoo'
                              ) <> 'yahoo'
                          )
                      )
                  )
                """
            )
        )

    return int(result.rowcount or 0)


def refresh_ticker_review_queue() -> int:
    """
    Refresh automatically detectable market-data review items.

    Obsolete reviews are resolved before current mapping, metadata, and price
    issues are detected.

    Returns:
        Total number of currently detected issues.
    """
    resolve_obsolete_provider_reviews()

    mapping_count = ensure_unresolved_mapping_reviews()
    metadata_count = ensure_failed_metadata_reviews()
    price_count = ensure_missing_price_reviews()

    return mapping_count + metadata_count + price_count
