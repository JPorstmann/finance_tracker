import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import pdfplumber


DATE_PATTERN = r"\d{2}\.\d{2}\.\d{4}"
AMOUNT_PATTERN = r"[+-]?\d[\d.,]*"

PERIOD_PATTERN = re.compile(
    rf"Period\s+({DATE_PATTERN})\s*-\s*({DATE_PATTERN})",
    re.IGNORECASE,
)

BALANCE_PATTERN = re.compile(
    rf"Balance\s+on\s+({DATE_PATTERN})\s+({AMOUNT_PATTERN})\s+EUR",
    re.IGNORECASE,
)

TRANSACTION_PATTERN = re.compile(
    rf"^({DATE_PATTERN})\s+"
    rf"({DATE_PATTERN})\s+"
    rf"(.+?)\s+"
    rf"({AMOUNT_PATTERN})\s+EUR$",
    re.IGNORECASE,
)

TRANSACTION_COLUMNS = [
    "Datum",
    "Erläuterung",
    "Betrag EUR",
    "counterparty_iban",
    "counterparty_card_number",
    "counterparty_reference",
]

BALANCE_COLUMNS = [
    "Datum",
    "Erläuterung",
    "Betrag EUR",
]


def _parse_date(value: str) -> pd.Timestamp:
    """
    Parse a statement date.

    Args:
        value: Date formatted as DD.MM.YYYY.

    Returns:
        Parsed pandas timestamp.
    """
    return pd.Timestamp(
        datetime.strptime(
            value,
            "%d.%m.%Y",
        )
    )


def _parse_amount(value: str) -> float:
    """
    Parse a statement monetary amount.

    The statement uses a decimal point, e.g. 291.54 EUR.

    Args:
        value: Monetary value from the statement.

    Returns:
        Parsed amount.
    """
    cleaned = (
        value.strip()
        .replace(" ", "")
        .replace(",", "")
    )

    return float(cleaned)


def _extract_text(pdf_path: Path) -> str:
    """
    Extract text from all pages of a cash-account statement.

    Args:
        pdf_path: Statement PDF.

    Returns:
        Combined extracted text.
    """
    pages = []

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text(
                x_tolerance=2,
                y_tolerance=3,
            )

            if text:
                pages.append(text)

    return "\n".join(pages)


def _extract_period(text: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """
    Extract the statement period.

    Args:
        text: Extracted PDF text.

    Returns:
        Start and end date.

    Raises:
        ValueError: If the statement period cannot be found.
    """
    match = PERIOD_PATTERN.search(text)

    if match is None:
        raise ValueError(
            "Could not determine cash-account statement period."
        )

    return (
        _parse_date(match.group(1)),
        _parse_date(match.group(2)),
    )


def _extract_transactions(text: str) -> pd.DataFrame:
    """
    Extract listed account transactions.

    Booking date is used as the transaction date. Value date is intentionally
    not persisted because the generic cash transaction schema has no separate
    value-date field.

    Args:
        text: Extracted PDF text.

    Returns:
        Transaction DataFrame.
    """
    rows = []

    for raw_line in text.splitlines():
        line = " ".join(
            raw_line.split()
        )
        match = TRANSACTION_PATTERN.match(line)

        if match is None:
            continue

        booking_date, _, description, amount = match.groups()

        rows.append(
            {
                "Datum": _parse_date(booking_date),
                "Erläuterung": description.strip(),
                "Betrag EUR": _parse_amount(amount),
                "counterparty_iban": None,
                "counterparty_card_number": None,
                "counterparty_reference": None,
            }
        )

    return pd.DataFrame(
        rows,
        columns=TRANSACTION_COLUMNS,
    )


def _extract_closing_balance(
    text: str,
    period_end: pd.Timestamp,
) -> pd.DataFrame:
    """
    Extract only the authoritative closing balance.

    The opening balance is deliberately ignored because first-day bookings can
    already be reflected in that balance. Keeping only the closing balance
    avoids ambiguous same-day snapshot semantics.

    Args:
        text: Extracted PDF text.
        period_end: Statement period end date.

    Returns:
        One-row closing-balance DataFrame.

    Raises:
        ValueError: If no matching closing balance is found.
    """
    balances = []

    for date_text, amount_text in BALANCE_PATTERN.findall(text):
        balances.append(
            (
                _parse_date(date_text),
                _parse_amount(amount_text),
            )
        )

    exact = [
        balance
        for balance in balances
        if balance[0].date() == period_end.date()
    ]

    if exact:
        balance_date, value = exact[-1]
    elif balances:
        balance_date, value = max(
            balances,
            key=lambda item: item[0],
        )
    else:
        raise ValueError(
            "Could not find a closing balance in the cash-account statement."
        )

    if balance_date.date() != period_end.date():
        raise ValueError(
            "Latest balance date does not match the statement period end."
        )

    return pd.DataFrame(
        [
            {
                "Datum": balance_date,
                "Erläuterung": "Closing balance",
                "Betrag EUR": value,
            }
        ],
        columns=BALANCE_COLUMNS,
    )


def extract_data(
    pdf_path: str | Path,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Extract transactions and closing balance from a monthly cash statement.

    Quarterly interest summaries are intentionally unsupported because monthly
    statements already contain the underlying interest bookings.

    Args:
        pdf_path: Path to the monthly cash-account statement.

    Returns:
        Transaction and closing-balance DataFrames.

    Raises:
        ValueError: If required statement structure is missing.
    """
    pdf_path = Path(pdf_path)
    text = _extract_text(pdf_path)

    if "Cash Account Statement" not in text:
        raise ValueError(
            "Document is not a supported Cash Account Statement."
        )

    _, period_end = _extract_period(text)

    transactions = _extract_transactions(text)
    balances = _extract_closing_balance(
        text=text,
        period_end=period_end,
    )

    return transactions, balances
