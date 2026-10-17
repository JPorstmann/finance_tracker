import os

from finance_tracker.paths import TEST_FINANCE_DB


os.environ["FINANCE_DB_URL"] = f"sqlite:///{TEST_FINANCE_DB.as_posix()}"

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.openfigi import resolve_isins
from finance_tracker.market_data.resolver import resolve_unmapped_instruments


def _load_unresolved_instruments() -> list[dict]:
    """
    Load unresolved instruments from the test database.

    Returns:
        Instruments requiring market-data resolution.
    """
    with engine.connect() as connection:
        return connection.execute(
            text(
                """
                SELECT
                    id,
                    isin,
                    name
                FROM instruments
                WHERE mapping_status = 'unresolved'
                ORDER BY name
                """
            )
        ).mappings().all()


def main() -> None:
    """
    Test OpenFIGI instrument resolution.
    """
    instruments = _load_unresolved_instruments()

    if not instruments:
        print("No unresolved instruments found.")
        return

    isins = [
        instrument["isin"]
        for instrument in instruments
    ]

    results = resolve_isins(isins)

    print("\nOpenFIGI candidates:")

    for instrument in instruments:
        isin = instrument["isin"]
        candidates = results.get(isin, [])

        print()
        print("=" * 80)
        print(instrument["name"])
        print(f"ISIN: {isin}")
        print("=" * 80)

        if not candidates:
            print("No OpenFIGI candidates found.")
            continue

        for index, candidate in enumerate(candidates, start=1):
            print(
                f"{index:>2}. "
                f"{candidate.get('name')} | "
                f"Ticker: {candidate.get('ticker')} | "
                f"Exchange: {candidate.get('exchCode')} | "
                f"FIGI: {candidate.get('figi')} | "
                f"Type: {candidate.get('securityType2')}"
            )

    # Persist automatically resolved mappings.
    with engine.begin() as connection:
        resolved_count = resolve_unmapped_instruments(connection)

    print(f"\nResolved instruments: {resolved_count}")

    # Read mappings back from the database.
    with engine.connect() as connection:
        mappings = connection.execute(
            text(
                """
                SELECT
                    isin,
                    name,
                    ticker,
                    exchange,
                    figi,
                    price_provider,
                    price_lookup_key,
                    mapping_status
                FROM instruments
                ORDER BY name
                """
            )
        ).mappings().all()

    print("\nStored instrument mappings:")

    for mapping in mappings:
        print(
            f"{mapping['name']} | "
            f"{mapping['isin']} | "
            f"{mapping['ticker']}:{mapping['exchange']} | "
            f"{mapping['mapping_status']}"
        )


if __name__ == "__main__":
    main()