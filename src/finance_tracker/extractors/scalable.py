import re
from pathlib import Path

import pandas as pd
import pdfplumber


TRANSACTION_PATTERN = re.compile(
    r"^(\d{2}\.\d{2}\.\d{4})\s+"
    r"(\d{2}\.\d{2}\.\d{4})\s+"
    r"(.+?)\s+"
    r"([+-]?[\d.,]+)\s+EUR$"
)

INSTRUMENT_PATTERN = re.compile(
    r"^([\d.,]+)\s+pcs\.\s+(.+?)\s+\(([A-Z]{2}[A-Z0-9]{10})\)$"
)

INSTRUMENT_REFERENCE_PATTERN = re.compile(
    r"^(.+?)\s+\(([A-Z]{2}[A-Z0-9]{10})\)$"
)

TRANSACTION_TYPES = {
    "Buy of a financial instrument": ("buy", None),
    "Sell of a financial instrument": ("sell", None),
    "Direct debit": ("deposit", None),
    "Scalable Capital Wealth Fee": ("fee", "wealth_fee"),
    "US Withholding Tax": ("tax", "us_withholding"),
    "Corporate Action Distributions": ("distribution", None),
    "Capital gains tax deducted or refunded on client level": ("tax", "capital_gains"),
    "Vorabpauschale": ("tax", "vorabpauschale"),
}

INSTRUMENT_QUANTITY_TYPES = {
    "buy",
    "sell",
}

INSTRUMENT_REFERENCE_TYPES = {
    "distribution",
}




def _parse_amount(value: str) -> float:
    """
    Convert a statement amount to float.

    Args:
        value: Amount string from the PDF.

    Returns:
        Parsed numeric amount.
    """
    return float(value.replace(",", ""))


def _parse_quantity(value: str) -> float:
    """
    Convert an instrument quantity to float.

    Args:
        value: Quantity string from the PDF.

    Returns:
        Parsed quantity.
    """
    return float(value.replace(",", ""))


def _classify_transaction(
    description: str,
    amount: float,
) -> tuple[str, str | None]:
    """
    Map a statement description to transaction type and subtype.

    Args:
        description: Transaction description from the statement.
        amount: Signed transaction amount.

    Returns:
        Transaction type and optional subtype.
    """
    if description == "Cash transfer":
        transaction_type = "deposit" if amount > 0 else "withdrawal"
        return transaction_type, "internal_transfer_candidate"

    return TRANSACTION_TYPES.get(description, ("other", None))


def _extract_lines(pdf_path: Path) -> list[str]:
    """
    Extract non-empty text lines from all PDF pages.

    Args:
        pdf_path: Path to the statement PDF.

    Returns:
        Extracted text lines.
    """
    lines = []

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text()

            if not text:
                continue

            lines.extend(line.strip() for line in text.splitlines() if line.strip())

    return lines


def _finalize_transaction(
    transaction: dict | None,
    pending_detail_lines: list[str],
) -> None:
    """
    Finalize parsing metadata for a transaction.

    Args:
        transaction: Current transaction dictionary.
        pending_detail_lines: Unparsed detail lines belonging to the transaction.
    """
    if transaction is None:
        return

    if pending_detail_lines:
        transaction["raw_detail"] = " ".join(pending_detail_lines)

    if transaction["transaction_type"] == "other":
        transaction["parse_status"] = "unclassified"
        transaction["parse_message"] = f"Unknown transaction description: {transaction['description']}"
        return

    if transaction["transaction_type"] in INSTRUMENT_QUANTITY_TYPES:
        if transaction["instrument_name"] is None or transaction["quantity"] is None:
            transaction["parse_status"] = "partial"
            transaction["parse_message"] = "Instrument details could not be parsed."
            return

    if transaction["transaction_type"] in INSTRUMENT_REFERENCE_TYPES:
        if transaction["instrument_name"] is None:
            transaction["parse_status"] = "partial"
            transaction["parse_message"] = "Instrument reference could not be parsed."
            return

    transaction["parse_status"] = "parsed"
    transaction["parse_message"] = None


def extract_data(pdf_path: Path) -> pd.DataFrame:
    """
    Extract brokerage transactions from a Scalable Capital statement.

    Args:
        pdf_path: Path to the statement PDF.

    Returns:
        DataFrame containing normalized brokerage transactions.
    """
    lines = _extract_lines(pdf_path)

    transactions = []
    current_transaction = None
    pending_detail_lines = []

    for line in lines:
        transaction_match = TRANSACTION_PATTERN.match(line)

        if transaction_match is not None:
            _finalize_transaction(current_transaction, pending_detail_lines)

            booking_date, value_date, description, amount = transaction_match.groups()
            parsed_amount = _parse_amount(amount)
            transaction_type, transaction_subtype = _classify_transaction(
                description=description,
                amount=parsed_amount,
            )

            current_transaction = {
                "booking_date": booking_date,
                "value_date": value_date,
                "transaction_type": transaction_type,
                "transaction_subtype": transaction_subtype,
                "description": description,
                "instrument_name": None,
                "isin": None,
                "quantity": None,
                "amount": parsed_amount,
                "fees": None,
                "raw_detail": None,
                "parse_status": None,
                "parse_message": None,
            }

            transactions.append(current_transaction)
            pending_detail_lines = []
            continue

        if current_transaction is None:
            continue

        if current_transaction["transaction_type"] in INSTRUMENT_QUANTITY_TYPES:
            pending_detail_lines.append(line)

            combined_line = " ".join(pending_detail_lines)
            instrument_match = INSTRUMENT_PATTERN.match(combined_line)

            if instrument_match is None:
                continue

            quantity, instrument_name, isin = instrument_match.groups()
            parsed_quantity = _parse_quantity(quantity)

            if current_transaction["transaction_type"] == "sell":
                parsed_quantity *= -1

            current_transaction["quantity"] = parsed_quantity
            current_transaction["instrument_name"] = instrument_name
            current_transaction["isin"] = isin
            current_transaction["raw_detail"] = combined_line

            pending_detail_lines = []
            continue

        if current_transaction["transaction_type"] in INSTRUMENT_REFERENCE_TYPES:
            pending_detail_lines.append(line)

            combined_line = " ".join(pending_detail_lines)
            instrument_match = INSTRUMENT_REFERENCE_PATTERN.match(combined_line)

            if instrument_match is None:
                continue

            instrument_name, isin = instrument_match.groups()

            current_transaction["instrument_name"] = instrument_name
            current_transaction["isin"] = isin
            current_transaction["raw_detail"] = combined_line

            pending_detail_lines = []

    _finalize_transaction(current_transaction, pending_detail_lines)

    transaction_df = pd.DataFrame(transactions)

    if transaction_df.empty:
        return transaction_df

    transaction_df["booking_date"] = pd.to_datetime(
        transaction_df["booking_date"],
        format="%d.%m.%Y",
    )

    transaction_df["value_date"] = pd.to_datetime(
        transaction_df["value_date"],
        format="%d.%m.%Y",
    )

    return transaction_df