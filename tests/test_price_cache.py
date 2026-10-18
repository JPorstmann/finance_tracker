import os
from datetime import date

from sqlalchemy import text

from finance_tracker.paths import TEST_FINANCE_DB


os.environ["FINANCE_DB_URL"] = f"sqlite:///{TEST_FINANCE_DB.as_posix()}"

from finance_tracker.db import engine
from finance_tracker.market_data.price_cache import cache_price_history


DEFAULT_START_DATE = date(2022, 1, 1)


def main() -> None:
    """Populate the Yahoo price cache for all resolved instruments."""
    with engine.connect() as connection:
        instruments = connection.execute(
            text(
                """
                SELECT
                    id,
                    isin,
                    name,
                    ticker,
                    exchange,
                    currency,
                    price_lookup_key
                FROM instruments
                WHERE mapping_status IN (
                    'auto_resolved',
                    'confirmed'
                )
                ORDER BY name
                """
            )
        ).mappings().all()

    if not instruments:
        raise RuntimeError("No resolved instruments found. Run test_openfigi.py first.")

    print(f"Resolved instruments: {len(instruments)}")
    print()

    for instrument in instruments:
        try:
            with engine.begin() as connection:
                cached_rows = cache_price_history(
                    connection=connection,
                    instrument_id=instrument["id"],
                    ticker=instrument["ticker"],
                    exchange=instrument["exchange"],
                    price_lookup_key=instrument["price_lookup_key"],
                    start_date=DEFAULT_START_DATE,
                    end_date=date.today(),
                    currency=instrument["currency"] or "EUR",
                )

            with engine.connect() as connection:
                cache_range = connection.execute(
                    text(
                        """
                        SELECT
                            MIN(price_date) AS earliest_date,
                            MAX(price_date) AS latest_date,
                            COUNT(*) AS price_count
                        FROM security_prices
                        WHERE instrument_id = :instrument_id
                          AND source = 'yahoo'
                        """
                    ),
                    {"instrument_id": instrument["id"]},
                ).mappings().one()

            print(instrument["name"])
            print(f"  ISIN: {instrument['isin']}")
            print(f"  Ticker: {instrument['ticker']} / {instrument['exchange']}")
            print(f"  Yahoo override: {instrument['price_lookup_key']}")
            print(f"  Newly cached rows: {cached_rows}")
            print(f"  Cached range: {cache_range['earliest_date']} -> {cache_range['latest_date']}")
            print(f"  Cached prices: {cache_range['price_count']}")
            print()

        except Exception as exc:
            print(instrument["name"])
            print(f"  ISIN: {instrument['isin']}")
            print(f"  Price caching failed: {exc}")
            print()


if __name__ == "__main__":
    main()