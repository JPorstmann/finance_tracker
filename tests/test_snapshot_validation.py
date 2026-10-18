import os

from sqlalchemy import text

from finance_tracker.paths import TEST_FINANCE_DB


os.environ["FINANCE_DB_URL"] = f"sqlite:///{TEST_FINANCE_DB.as_posix()}"

from finance_tracker.db import engine
from finance_tracker.snapshot_validation import validate_snapshot


def _format_value(value: float) -> str:
    """
    Format a monetary value.

    Args:
        value: Numeric value.

    Returns:
        Formatted euro value.
    """
    return f"{value:.2f} €"


def main() -> None:
    """Test quarterly snapshot validation."""
    with engine.connect() as connection:
        snapshots = connection.execute(
            text(
                """
                SELECT
                    id,
                    date
                FROM broker_snapshots
                WHERE source = 'statement'
                ORDER BY date
                """
            )
        ).mappings().all()

    if not snapshots:
        raise RuntimeError("No quarterly statement snapshots found.")

    for snapshot in snapshots:
        comparison, summary = validate_snapshot(snapshot["id"])

        print()
        print("=" * 120)
        print(f"Snapshot date: {summary['snapshot_date']}")
        print("=" * 120)

        for row in comparison.itertuples(index=False):
            price_difference_pct = (
                f"{row.price_difference_pct:+.2f}%"
                if row.price_difference_pct == row.price_difference_pct
                else "N/A"
            )

            reconstructed_value = (
                f"{row.reconstructed_market_value:.2f} €"
                if row.reconstructed_market_value == row.reconstructed_market_value
                else "N/A"
            )

            print(
                f"{row.name} | "
                f"Qty official/reconstructed: {row.official_quantity} / {row.reconstructed_quantity} | "
                f"Qty: {row.quantity_status} | "
                f"Price official/Yahoo: {row.official_price} / {row.yahoo_price} | "
                f"Price: {row.price_status} ({price_difference_pct}) | "
                f"Value official/reconstructed: {row.official_market_value} / {reconstructed_value}"
            )

        print()
        print("Quantity validation")
        print("-------------------")
        print(f"Official positions: {summary['position_count']}")
        print(f"Comparable positions: {summary['comparable_positions']}")
        print(f"Position coverage: {summary['position_coverage_pct']:.1f}%")
        print(f"Quantity matches: {summary['quantity_matches']}")
        print(f"Quantity mismatches: {summary['quantity_mismatches']}")
        print(f"Incomplete histories: {summary['incomplete_histories']}")
        print(f"Official-only positions: {summary['official_only_positions']}")
        print(f"Reconstructed-only positions: {summary['reconstructed_only_positions']}")

        print()
        print("Price validation")
        print("----------------")
        print(f"Price matches: {summary['price_matches']}")
        print(f"Price warnings: {summary['price_warnings']}")
        print(f"Price mismatches: {summary['price_mismatches']}")
        print(f"Missing Yahoo prices: {summary['missing_prices']}")

        print()
        print("Value validation")
        print("----------------")
        print(f"Official securities value: {_format_value(summary['official_securities_value'])}")
        print(f"Comparable official value: {_format_value(summary['comparable_official_value'])}")
        print(f"Comparable value coverage: {summary['comparable_value_coverage_pct']:.1f}%")
        print(f"Reconstructed comparable value: {_format_value(summary['reconstructed_comparable_value'])}")
        print(f"Difference on comparable positions: {_format_value(summary['comparable_value_difference'])}")

        print()

        if summary["full_comparison_available"]:
            print("Full portfolio comparison: available")
            print(f"Full portfolio difference: {_format_value(summary['full_value_difference'])}")
        else:
            print("Full portfolio comparison: unavailable")
            print("Reason: transaction history does not fully reconstruct the official snapshot.")


if __name__ == "__main__":
    main()