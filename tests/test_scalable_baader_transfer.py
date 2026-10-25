from __future__ import annotations

import argparse
from pathlib import Path

from finance_tracker.scalable_baader_transfer import extract_transfer_statement


def run_extraction_test(
    pdf_path: Path,
) -> None:
    """Run database-free validation of a transfer statement."""
    statement = extract_transfer_statement(
        pdf_path
    )

    assert statement.positions, (
        "No positions extracted."
    )

    isins = [
        position.isin
        for position in statement.positions
    ]

    assert len(isins) == len(set(isins)), (
        "Duplicate ISINs extracted."
    )

    assert all(
        position.quantity > 0
        for position in statement.positions
    ), "All extracted quantities must be positive."

    assert all(
        position.name
        for position in statement.positions
    ), "Every position requires a security name."

    assert all(
        position.wkn
        for position in statement.positions
    ), "Every position requires a WKN."

    print(
        f"Transfer date: "
        f"{statement.transfer_date:%d.%m.%Y}"
    )
    print(
        f"Positions: {len(statement.positions)}"
    )
    print()

    for position in statement.positions:
        print(
            f"{position.isin} | "
            f"{position.wkn:>6} | "
            f"{position.quantity:>10.3f} | "
            f"{position.name}"
        )

    print()
    print("General PDF extraction validation passed.")


def main() -> None:
    """Parse command-line arguments and run the extraction test."""
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "pdf",
        type=Path,
        help="Path to the Baader transfer PDF.",
    )

    args = parser.parse_args()

    run_extraction_test(
        pdf_path=args.pdf,
    )


if __name__ == "__main__":
    main()



# def main() -> None:
#     """Parse command-line arguments and run the extraction test."""
#     # parser = argparse.ArgumentParser()
#     # parser.add_argument("pdf", type=Path, help="Path to the Baader transfer PDF.")
#     # args = parser.parse_args()
#     sample_file = Path("C:\\Users\\jpors\\Downloads\\20251212 Transfer in - Transfer out Baader Bank.pdf")
#     print(sample_file)
#     run_extraction_test(sample_file, None)
#
#
# if __name__ == "__main__":
#     main()
