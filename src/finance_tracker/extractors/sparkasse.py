import re
from pathlib import Path

import pandas as pd
import pdfplumber

from finance_tracker.extractors.common import add_transaction_metadata


TRANSACTION_PATTERN = re.compile(
    r"(?:(\d{2}\.\d{2}\.\d{4}))?(.*)\s+(-?[\d.]+,\d{2})$"
)

SPLIT_DATE_PREFIX_PATTERN = re.compile(
    r"^(\d)\s+(\d\.\d{2}\.\d{4})"
)


def _normalize_date_prefix(line: str) -> str:
    """
    Repair whitespace inserted inside a transaction date.

    Sparkasse PDF text extraction can occasionally split the two-digit day,
    for example ``2 0.01.2026`` instead of ``20.01.2026``.

    Args:
        line: Extracted PDF text line.

    Returns:
        Line with a repaired date prefix when necessary.
    """
    match = SPLIT_DATE_PREFIX_PATTERN.match(line)

    if match is None:
        return line

    first_digit, remaining_date = match.groups()

    repaired_date = (
        f"{first_digit}{remaining_date}"
    )

    return (
        repaired_date
        + line[match.end():]
    )


def extract_data(
    path: str | Path,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Extract transaction and balance data from a Sparkasse account statement.

    Args:
        path: Path to the PDF statement.

    Returns:
        Transaction DataFrame and balance DataFrame.
    """
    rows = []

    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text()

            if not page_text:
                continue

            lines = page_text.splitlines()

            # Skip pages without the transaction table.
            if "Datum Erläuterung Betrag EUR" not in lines:
                continue

            table_start = (
                lines.index(
                    "Datum Erläuterung Betrag EUR"
                )
                + 1
            )

            lines = lines[
                table_start:
            ]

            for line in lines:
                # Stop once the transaction table ends.
                if line.startswith(
                    (
                        "Der Kontostand",
                        "Anzahl Anlagen",
                    )
                ):
                    break

                line = _normalize_date_prefix(
                    line
                )

                match = TRANSACTION_PATTERN.match(
                    line
                )

                if match:
                    rows.append(
                        [
                            match.group(1) or "",
                            match.group(2).strip(),
                            match.group(3),
                        ]
                    )

                elif rows:
                    # Append wrapped description lines.
                    rows[-1][1] += (
                        "\n"
                        + line.strip()
                    )

    df = pd.DataFrame(
        rows,
        columns=[
            "Datum",
            "Erläuterung",
            "Betrag EUR",
        ],
    )

    if df.empty:
        return (
            df.copy(),
            df.copy(),
        )

    # Extract dates from balance descriptions.
    balance_dates = (
        df["Erläuterung"].str.extract(
            r"Kontostand am "
            r"(\d{2}\.\d{2}\.\d{4})",
            expand=False,
        )
    )

    df.loc[
        balance_dates.notna(),
        "Datum",
    ] = balance_dates

    # Convert columns to usable data types.
    df["Datum"] = pd.to_datetime(
        df["Datum"],
        format="%d.%m.%Y",
    )

    df["Betrag EUR"] = (
        df["Betrag EUR"]
        .str.replace(
            ".",
            "",
            regex=False,
        )
        .str.replace(
            ",",
            ".",
            regex=False,
        )
        .astype(float)
    )

    balance_mask = (
        df["Erläuterung"]
        .str.startswith(
            "Kontostand am"
        )
    )

    transaction_df = df[
        ~balance_mask
    ].copy()

    balance_df = df[
        balance_mask
    ].copy()

    transaction_df = (
        add_transaction_metadata(
            transaction_df
        )
    )

    return (
        transaction_df,
        balance_df,
    )