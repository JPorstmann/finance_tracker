from pathlib import Path
import sys

from finance_tracker.extractors import scalable_tagesgeld


def main() -> None:
    sample_file = Path(__file__).parent.parent / "data" / "raw" / "scalable_tagesgeld" / "20260902 Monthly account statement Tagesgeld Scalable Capital.pdf"
    print(sample_file)
    transactions, balances = scalable_tagesgeld.extract_data(sample_file)

    print("Transactions")
    print(transactions.to_string(index=False))

    print("\nClosing balance")
    print(balances.to_string(index=False))


if __name__ == "__main__":
    main()
