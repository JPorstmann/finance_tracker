from datetime import date

from sqlalchemy import text

from finance_tracker.broker_analytics import (
    build_broker_total_value_history,
    calculate_broker_performance,
    reconstruct_broker_cash,
)
from finance_tracker.db import engine


def main() -> None:
    """Smoke-test cash reconstruction and performance for all broker accounts."""
    with engine.connect() as connection:
        accounts = connection.execute(
            text(
                """
                SELECT
                    id,
                    name
                FROM accounts
                WHERE account_type = 'broker'
                ORDER BY id
                """
            )
        ).mappings().all()

    today = date.today()
    start_date = date(today.year, 1, 1)

    for account in accounts:
        account_id = int(account["id"])
        print()
        print("=" * 80)
        print(account["name"])

        cash = reconstruct_broker_cash(
            account_id=account_id,
            target_date=today,
        )
        print(f"Cash: {cash}")

        history = build_broker_total_value_history(account_id=account_id, start_date=start_date, end_date=today)

        if history.empty:
            print("History: unavailable")
        else:
            print("History:")
            print(
                history[
                    [
                        "date",
                        "securities_value",
                        "cash_value",
                        "total_value",
                        "complete",
                    ]
                ].to_string(index=False)
            )

        performance = calculate_broker_performance(account_id=account_id,start_date=start_date,end_date=today)
        print(f"Performance: {performance}")


if __name__ == "__main__":
    main()
