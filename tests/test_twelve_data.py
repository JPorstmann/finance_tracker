import os

from finance_tracker.paths import TEST_FINANCE_DB
from finance_tracker.environment import load_environment
load_environment()

os.environ["FINANCE_DB_URL"] = f"sqlite:///{TEST_FINANCE_DB.as_posix()}"

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.twelve_data import (
    get_daily_prices,
    get_latest_price,
)


def main() -> None:
    """
    Test Twelve Data price access for resolved instruments.
    """
    with engine.connect() as connection:
        instruments = connection.execute(
            text(
                """
                SELECT
                    id,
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
        print()
        print("=" * 80)
        print(instrument["name"])
        print(
            f"{instrument['ticker']}:"
            f"{instrument['exchange']}"
        )

        try:
            latest_price = get_latest_price(
                symbol=instrument["ticker"],
                exchange=instrument["exchange"],
            )

            print(f"Latest price: {latest_price:.4f}")

        except Exception as exc:
            print(f"Latest price failed: {exc}")


if __name__ == "__main__":
    main()