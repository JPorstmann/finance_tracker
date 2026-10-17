import os
from datetime import date

from finance_tracker.paths import TEST_FINANCE_DB


os.environ["FINANCE_DB_URL"] = (
    f"sqlite:///{TEST_FINANCE_DB.as_posix()}"
)

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.yahoo import (
    build_yahoo_symbol,
    get_daily_prices,
    get_latest_price,
)


def main() -> None:
    """
    Test Yahoo Finance coverage for resolved instruments.
    """
    with engine.connect() as connection:
        instruments = connection.execute(
            text(
                """
                SELECT
                    isin,
                    name,
                    ticker,
                    exchange
                FROM instruments
                WHERE mapping_status IN (
                    'auto_resolved',
                    'confirmed'
                )
                ORDER BY name
                """
            )
        ).mappings().all()

    for instrument in instruments:
        yahoo_symbol = build_yahoo_symbol(
            ticker=instrument["ticker"],
            exchange=instrument["exchange"],
        )

        print()
        print("=" * 80)
        print(instrument["name"])
        print(f"ISIN: {instrument['isin']}")
        print(
            f"OpenFIGI: "
            f"{instrument['ticker']} / "
            f"{instrument['exchange']}"
        )
        print(f"Yahoo: {yahoo_symbol}")

        try:
            latest_price = get_latest_price(
                ticker=instrument["ticker"],
                exchange=instrument["exchange"],
            )

            print(f"Latest price: {latest_price:.4f}")

            history = get_daily_prices(
                ticker=instrument["ticker"],
                exchange=instrument["exchange"],
                start_date=date(2022, 1, 1),
                end_date=date.today(),
            )

            print(
                f"History: {history['date'].min()} "
                f"to {history['date'].max()} "
                f"({len(history)} rows)"
            )

        except Exception as exc:
            print(f"Yahoo Finance failed: {exc}")


if __name__ == "__main__":
    main()