from pathlib import Path
import sys

from finance_tracker.extractors.deka_quarterly import extract_data


def main() -> None:
    sample_file = Path(__file__).parent.parent / "data" / "raw" / "deka" / "quarterly" / "Deka_0242163525_Quartalsbericht_per_30_09_2026.PDF"
    print(sample_file)
    result = extract_data(sample_file)

    print("Snapshot")
    print(result.snapshot)

    print("\nPositions")
    print(result.positions.to_string(index=False))

    print("\nTransactions")
    print(result.transactions.to_string(index=False))

    print("\nIncome")
    print(result.income.to_string(index=False))

    print("\nCashflows")
    print(result.cashflows.to_string(index=False))

    print("\nTrades")
    print(result.trades.to_string(index=False))


if __name__ == "__main__":
    main()
