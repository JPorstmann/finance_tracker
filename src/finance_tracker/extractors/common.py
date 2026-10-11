import re
import pandas as pd

IBAN_PATTERN = re.compile(r"\bDE\d{2}(?:\s?[A-Z0-9]{4}){4}\s?[A-Z0-9]{2}\b",flags=re.IGNORECASE)
FULL_CARD_PATTERN = re.compile(r"\b(?:\d[ -]?){13,19}\b")
MASKED_CARD_PATTERN = re.compile(r"\b(?:\d|X)[\dX -]{11,22}(?:\d|X)\b", flags=re.IGNORECASE)


def extract_iban(text: str) -> str | None:
    """
    Extract and normalize a German IBAN.

    Args:
        text: Transaction description.

    Returns:
        IBAN without whitespace, or None if no IBAN is found.
    """
    match = IBAN_PATTERN.search(text)

    if match is None:
        return None

    return re.sub(r"\s+", "", match.group(0)).upper()


def extract_card_reference(text: str) -> str | None:
    """
    Extract and normalize a full or masked card reference.

    Args:
        text: Transaction description.

    Returns:
        Card reference without spaces or separators, or None if none is found.
    """
    masked_match = MASKED_CARD_PATTERN.search(text)

    if masked_match is not None:
        reference = re.sub(r"[\s-]", "", masked_match.group(0)).upper()

        if "X" in reference:
            return reference

    full_match = FULL_CARD_PATTERN.search(text)

    if full_match is None:
        return None

    card_number = re.sub(r"\D", "", full_match.group(0))
    return card_number if 13 <= len(card_number) <= 19 else None


def card_reference_matches(card_reference: str, full_card_number: str) -> bool:
    """
    Check whether a masked or full card reference matches a known card number.

    Args:
        card_reference: Full or masked card reference from a transaction.
        full_card_number: Known full card number.

    Returns:
        True if all visible digits match the known card number.
    """
    reference = re.sub(r"[\s-]", "", card_reference).upper()
    full_number = re.sub(r"\D", "", full_card_number)

    if len(reference) != len(full_number):
        return False

    return all(
        reference_char == "X" or reference_char == full_char
        for reference_char, full_char in zip(reference, full_number)
    )

def add_transaction_metadata(transaction_df: pd.DataFrame) -> pd.DataFrame:
    """
    Add normalized transaction metadata.

    Args:
        transaction_df: Extracted transaction data.

    Returns:
        Transaction DataFrame with standardized metadata columns.
    """
    transaction_df["counterparty_iban"] = transaction_df["Erläuterung"].apply(extract_iban)
    transaction_df["counterparty_card_number"] = transaction_df["Erläuterung"].apply(extract_card_reference)
    transaction_df["counterparty_reference"] = None

    return transaction_df