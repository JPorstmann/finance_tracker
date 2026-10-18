import os
from datetime import date

from finance_tracker.paths import TEST_FINANCE_DB


os.environ["FINANCE_DB_URL"] = (
    f"sqlite:///{TEST_FINANCE_DB.as_posix()}"
)

from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.holdings import reconstruct_holdings
from finance_tracker.market_data.price_cache import cache_price_history
from finance_tracker.valuation import value_broker_account


def _load_broker_accounts() -> list[dict]:
    """
    Load broker accounts from the test database.

    Returns:
        Broker account rows.
    """
    with engine.connect() as connection:
        return connection.execute(
            text(
                """
                SELECT
                    id,
                    key,
                    name
                FROM accounts
                WHERE account_type = 'broker'
                ORDER BY id
                """
            )
        ).mappings().all()


def _load_instrument(
    instrument_id: int,
) -> dict:
    """
    Load market-data information for an instrument.

    Args:
        instrument_id: Database instrument ID.

    Returns:
        Instrument row.
    """
    with engine.connect() as connection:
        instrument = connection.execute(
            text(
                """
                SELECT
                    id,
                    isin,
                    name,
                    ticker,
                    exchange,
                    currency,
                    mapping_status
                FROM instruments
                WHERE id = :instrument_id
                """
            ),
            {
                "instrument_id": instrument_id,
            },
        ).mappings().first()

    if instrument is None:
        raise RuntimeError(
            f"Instrument {instrument_id} not found."
        )

    return dict(instrument)


def _load_first_transaction_date(
    instrument_id: int,
) -> date:
    """
    Load the earliest broker transaction date for an instrument.

    Args:
        instrument_id: Database instrument ID.

    Returns:
        Earliest transaction date.
    """
    with engine.connect() as connection:
        value = connection.execute(
            text(
                """
                SELECT MIN(booking_date)
                FROM broker_transactions
                WHERE instrument_id = :instrument_id
                """
            ),
            {
                "instrument_id": instrument_id,
            },
        ).scalar_one_or_none()

    if value is None:
        raise RuntimeError(
            f"No broker transactions found for instrument {instrument_id}."
        )

    return date.fromisoformat(str(value))


def _load_earliest_cached_price_date(
    instrument_id: int,
) -> date | None:
    """
    Load the earliest cached Yahoo price date.

    Args:
        instrument_id: Database instrument ID.

    Returns:
        Earliest cached price date.
    """
    with engine.connect() as connection:
        value = connection.execute(
            text(
                """
                SELECT MIN(price_date)
                FROM security_prices
                WHERE instrument_id = :instrument_id
                  AND source = 'yahoo'
                """
            ),
            {
                "instrument_id": instrument_id,
            },
        ).scalar_one_or_none()

    if value is None:
        return None

    return date.fromisoformat(str(value))


def _update_price_cache(
    instrument_id: int,
) -> None:
    """
    Update Yahoo price cache for an instrument.

    Args:
        instrument_id: Database instrument ID.
    """
    instrument = _load_instrument(
        instrument_id=instrument_id,
    )

    first_transaction_date = _load_first_transaction_date(
        instrument_id=instrument_id,
    )

    with engine.begin() as connection:
        cached_rows = cache_price_history(
            connection=connection,
            instrument_id=instrument_id,
            ticker=instrument["ticker"],
            exchange=instrument["exchange"],
            start_date=first_transaction_date,
            end_date=date.today(),
            currency=instrument["currency"] or "EUR",
            price_lookup_key=instrument["price_lookup_key"],
        )

    earliest_price_date = _load_earliest_cached_price_date(
        instrument_id=instrument_id,
    )

    print(
        f"  {instrument['name']} | "
        f"First transaction: {first_transaction_date} | "
        f"Earliest Yahoo price: {earliest_price_date} | "
        f"Cached rows: {cached_rows}"
    )


def _print_valuation(
    account_name: str,
    holdings,
    summary: dict,
) -> None:
    """
    Print current broker account valuation.

    Args:
        account_name: Broker account display name.
        holdings: Valued holdings DataFrame.
        summary: Account valuation summary.
    """
    print()
    print(account_name)
    print("=" * len(account_name))

    for holding in holdings.itertuples(index=False):
        print(
            f"{holding.name} | "
            f"Qty: {holding.quantity:.6f} | "
            f"Avg cost: {holding.average_cost:.4f} € | "
            f"Latest: {holding.latest_price:.4f} € | "
            f"Value: {holding.market_value:.2f} € | "
            f"P/L: {holding.unrealized_gain:+.2f} € "
            f"({holding.unrealized_gain_pct:+.2f} %) | "
            f"Price date: {holding.price_date}"
        )

    print()
    print(
        f"Total cost basis: "
        f"{summary['cost_basis']:.2f} €"
    )
    print(
        f"Total market value: "
        f"{summary['market_value']:.2f} €"
    )
    print(
        f"Total unrealized P/L: "
        f"{summary['unrealized_gain']:+.2f} € "
        f"({summary['unrealized_gain_pct']:+.2f} %)"
    )


def main() -> None:
    """
    Test broker portfolio valuation.
    """
    if not TEST_FINANCE_DB.exists():
        raise FileNotFoundError(
            f"Test database not found: {TEST_FINANCE_DB}\n"
            "Run tests/test_import.py first."
        )

    broker_accounts = _load_broker_accounts()

    if not broker_accounts:
        raise RuntimeError(
            "No broker accounts found in the test database."
        )

    print("Broker portfolio valuation")
    print("==========================")

    for account in broker_accounts:
        holdings = reconstruct_holdings(
            account_id=account["id"],
        )

        if holdings.empty:
            print(f"\n{account['name']}: no holdings.")
            continue

        print()
        print(f"Updating price cache for {account['name']}...")

        for instrument_id in holdings["instrument_id"].unique():
            _update_price_cache(
                instrument_id=int(instrument_id),
            )

        valued_holdings, summary = value_broker_account(
            account_id=account["id"],
        )

        _print_valuation(
            account_name=account["name"],
            holdings=valued_holdings,
            summary=summary,
        )

    print()
    print("Portfolio valuation completed successfully.")


if __name__ == "__main__":
    main()