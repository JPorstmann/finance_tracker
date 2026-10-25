from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pdfplumber


POSITION_START_PATTERN = re.compile(
    r"^(?:Nominale|Quantity)\s+ISIN:\s*"
    r"([A-Z]{2}[A-Z0-9]{9}\d)\s+WKN:\s*(\S+)",
    re.IGNORECASE,
)

QUANTITY_NAME_PATTERN = re.compile(
    r"^(STK|Units)\s+([\d.,]+)\s+(.+)$",
    re.IGNORECASE,
)

GERMAN_DATE_PATTERN = re.compile(
    r"\b(?:Handelstag|Valuta):\s*(\d{2}\.\d{2}\.\d{4})\b",
    re.IGNORECASE,
)

ENGLISH_DATE_PATTERN = re.compile(
    r"\b(?:Trade Date|Valuta Date):\s*(\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)

POSITION_END_PREFIXES = (
    "Verwahrart:",
    "Lagerstelle:",
    "Lagerland:",
    "Safekeeping:",
    "Depository:",
    "Place of Custody:",
    "Nominale ",
    "Quantity ",
    "Depotauslieferung",
    "Delivery from Sec. Account",
    "Fortsetzung:",
    "Continuation:",
)


@dataclass(frozen=True)
class TransferPosition:
    """One security transferred from the former custody account."""

    isin: str
    wkn: str
    name: str
    quantity: float


@dataclass(frozen=True)
class TransferStatement:
    """Parsed Scalable/Baader custody-transfer statement."""

    transfer_date: date
    positions: tuple[TransferPosition, ...]


def _parse_quantity(
    value: str,
    unit_label: str,
) -> float:
    """
    Parse a German or English security quantity.

    German statements use decimal commas, while English statements use
    decimal points.

    Args:
        value: Raw quantity text.
        unit_label: Quantity label, e.g. STK or Units.

    Returns:
        Parsed quantity.
    """
    if unit_label.lower() == "stk":
        normalized = value.replace(".", "").replace(",", ".")
    else:
        normalized = value.replace(",", "")

    return float(normalized)


def _extract_dates(text: str) -> set[date]:
    """Extract German and English transfer dates from page text."""
    dates = set()

    for match in GERMAN_DATE_PATTERN.finditer(text):
        dates.add(
            datetime.strptime(
                match.group(1),
                "%d.%m.%Y",
            ).date()
        )

    for match in ENGLISH_DATE_PATTERN.finditer(text):
        dates.add(
            datetime.strptime(
                match.group(1),
                "%Y-%m-%d",
            ).date()
        )

    return dates


def _extract_page_positions(
    text: str,
) -> list[TransferPosition]:
    """Extract all transferred positions from one PDF page."""
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
    ]

    positions = []
    index = 0

    while index < len(lines):
        start_match = POSITION_START_PATTERN.match(
            lines[index]
        )

        if start_match is None:
            index += 1
            continue

        isin = start_match.group(1).upper()
        wkn = start_match.group(2)

        if index + 1 >= len(lines):
            raise ValueError(
                f"Missing quantity line after ISIN {isin}."
            )

        quantity_match = QUANTITY_NAME_PATTERN.match(
            lines[index + 1]
        )

        if quantity_match is None:
            raise ValueError(
                f"Unable to read quantity/name after ISIN {isin}: "
                f"{lines[index + 1]}"
            )

        unit_label = quantity_match.group(1)
        quantity = _parse_quantity(
            value=quantity_match.group(2),
            unit_label=unit_label,
        )

        name_parts = [
            quantity_match.group(3).strip()
        ]

        next_index = index + 2

        while next_index < len(lines):
            current = lines[next_index]

            if current.startswith(POSITION_END_PREFIXES):
                break

            if POSITION_START_PATTERN.match(current):
                break

            name_parts.append(current)
            next_index += 1

        name = " ".join(name_parts).strip()

        positions.append(
            TransferPosition(
                isin=isin,
                wkn=wkn,
                name=name,
                quantity=quantity,
            )
        )

        index = next_index

    return positions


def extract_transfer_statement(
    pdf_path: str | Path,
) -> TransferStatement:
    """
    Extract a German or English Scalable/Baader transfer statement.

    Args:
        pdf_path: Path to the transfer-out PDF.

    Returns:
        Parsed transfer date and security positions.

    Raises:
        ValueError: If the PDF contains no positions or inconsistent dates.
    """
    pdf_path = Path(pdf_path)

    positions = []
    dates = set()

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""

            positions.extend(
                _extract_page_positions(text)
            )

            dates.update(
                _extract_dates(text)
            )

    if not positions:
        raise ValueError(
            "No transferred securities were found in the PDF."
        )

    if len(dates) != 1:
        raise ValueError(
            "Expected one common transfer date, found: "
            f"{sorted(dates)}"
        )

    isins = [
        position.isin
        for position in positions
    ]

    if len(isins) != len(set(isins)):
        raise ValueError(
            "Duplicate ISINs found in transfer statement."
        )

    return TransferStatement(
        transfer_date=next(iter(dates)),
        positions=tuple(positions),
    )
