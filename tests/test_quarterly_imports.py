import os

from sqlalchemy import text

from finance_tracker.paths import TEST_FINANCE_DB


os.environ["FINANCE_DB_URL"] = f"sqlite:///{TEST_FINANCE_DB.as_posix()}"

from finance_tracker.db import engine
from finance_tracker.importer import scan_new_files
from finance_tracker.config import sync_accounts


def main() -> None:
    sync_accounts()
    """Test quarterly broker statement database import."""
    imported_files = scan_new_files()

    print(f"Imported files: {imported_files}")

    with engine.connect() as connection:
        snapshots = connection.execute(
            text(
                """
                SELECT
                    id,
                    account_id,
                    date,
                    securities_value,
                    cash_value,
                    total_value,
                    source
                FROM broker_snapshots
                WHERE source = 'statement'
                ORDER BY date
                """
            )
        ).mappings().all()

        print(f"Quarterly snapshots: {len(snapshots)}")

        for snapshot in snapshots:
            snapshot_id = snapshot["id"]

            position_count = connection.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM broker_snapshot_positions
                    WHERE broker_snapshot_id = :snapshot_id
                    """
                ),
                {"snapshot_id": snapshot_id},
            ).scalar_one()

            fee_count = connection.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM broker_snapshot_fees
                    WHERE broker_snapshot_id = :snapshot_id
                    """
                ),
                {"snapshot_id": snapshot_id},
            ).scalar_one()

            income_count = connection.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM broker_snapshot_income
                    WHERE broker_snapshot_id = :snapshot_id
                    """
                ),
                {"snapshot_id": snapshot_id},
            ).scalar_one()

            cashflow_count = connection.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM broker_snapshot_cashflows
                    WHERE broker_snapshot_id = :snapshot_id
                    """
                ),
                {"snapshot_id": snapshot_id},
            ).scalar_one()

            trade_count = connection.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM broker_snapshot_trades
                    WHERE broker_snapshot_id = :snapshot_id
                    """
                ),
                {"snapshot_id": snapshot_id},
            ).scalar_one()

            performance_count = connection.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM broker_snapshot_performance
                    WHERE broker_snapshot_id = :snapshot_id
                    """
                ),
                {"snapshot_id": snapshot_id},
            ).scalar_one()

            print()
            print(f"Snapshot date: {snapshot['date']}")
            print(f"Securities value: {snapshot['securities_value']:.2f} €")
            print(f"Cash value: {snapshot['cash_value']:.2f} €")
            print(f"Total value: {snapshot['total_value']:.2f} €")
            print(f"Positions: {position_count}")
            print(f"Fees: {fee_count}")
            print(f"Income: {income_count}")
            print(f"Cashflows: {cashflow_count}")
            print(f"Trades: {trade_count}")
            print(f"Performance rows: {performance_count}")


if __name__ == "__main__":
    main()