import os

from finance_tracker.environment import load_environment
from finance_tracker.paths import TEST_FINANCE_DB


load_environment()

os.environ["FINANCE_DB_URL"] = (
    f"sqlite:///{TEST_FINANCE_DB.as_posix()}"
)

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.twelve_data_resolver import (
    analyze_symbol,
)


def _load_instruments() -> list[dict]:
    """
    Load market-mapped instruments from the test database.

    Returns:
        Resolved instruments.
    """
    with engine.connect() as connection:
        return connection.execute(
            text(
                """
                SELECT
                    id,
                    isin,
                    name,
                    ticker,
                    exchange,
                    figi
                FROM instruments
                WHERE mapping_status IN (
                    'auto_resolved',
                    'confirmed'
                )
                ORDER BY name
                """
            )
        ).mappings().all()


def _print_candidate(
    index: int,
    candidate: dict,
) -> None:
    """
    Print one Twelve Data candidate.

    Args:
        index: Candidate ranking position.
        candidate: Twelve Data candidate.
    """
    access = candidate.get("access") or {}

    print(
        f"{index:>2}. "
        f"{candidate.get('symbol')} | "
        f"{candidate.get('instrument_name')} | "
        f"{candidate.get('exchange')} | "
        f"{candidate.get('mic_code')} | "
        f"{candidate.get('currency')} | "
        f"{candidate.get('instrument_type')} | "
        f"Plan: {access.get('plan')} | "
        f"Score: {candidate.get('score', 0):.1f}"
    )


def main() -> None:
    """
    Analyze Twelve Data symbol coverage for mapped instruments.
    """
    instruments = _load_instruments()

    if not instruments:
        print("No mapped instruments found.")
        return

    for instrument in instruments:
        print()
        print("=" * 100)
        print(instrument["name"])
        print(f"ISIN: {instrument['isin']}")
        print(
            f"OpenFIGI: "
            f"{instrument['ticker']} / "
            f"{instrument['exchange']}"
        )
        print("=" * 100)

        try:
            candidates = analyze_symbol(
                symbol=instrument["ticker"],
                instrument_name=instrument["name"],
            )

        except Exception as exc:
            print(f"Symbol search failed: {exc}")
            continue

        if not candidates:
            print("No Twelve Data candidates found.")
            continue

        for index, candidate in enumerate(
            candidates[:10],
            start=1,
        ):
            _print_candidate(
                index=index,
                candidate=candidate,
            )

        best = candidates[0]
        best_access = best.get("access") or {}

        print()
        print(
            "Best candidate: "
            f"{best.get('symbol')} | "
            f"{best.get('mic_code')} | "
            f"{best.get('currency')} | "
            f"Plan: {best_access.get('plan')}"
        )


if __name__ == "__main__":
    main()