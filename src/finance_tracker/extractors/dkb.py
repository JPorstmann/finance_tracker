import re
from pathlib import Path

import pandas as pd
import pdfplumber

from finance_tracker.extractors.common import add_transaction_metadata

TRANSACTION_END_MARKERS = (
    "Ihr Dispositionskredit EUR:",
    "Gesamtumsatzsummen",
)

def _is_transaction_table_end(line: str) -> bool:
    """Return True if the line marks the end of the transaction table."""
    return any(line.startswith(marker) for marker in TRANSACTION_END_MARKERS)

def extract_data(path: str | Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Extract transaction and balance data from a DKB account statement.

    Args:
        path: Path to the PDF statement.

    Returns:
        Transaction DataFrame and balance DataFrame.
    """
    rows = []

    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            lines = page.extract_text().splitlines()

            header = "Datum Erläuterung Betrag Soll EUR Betrag Haben EUR"

            if header not in lines:
                continue

            lines = lines[lines.index(header) + 1:]

            for line in lines:
                if line.startswith(("Der Kontostand", "Anzahl Anlagen")):
                    break

                if _is_transaction_table_end(line):
                    break

                match = re.match(
                    r"(?:(\d{2}\.\d{2}\.\d{4}))?(.*?)\s+(-?[\d.]+,\d{2})$",
                    line,
                )

                if match:
                    rows.append([
                        match.group(1) or "",
                        match.group(2).strip(),
                        match.group(3),
                    ])

                elif rows:
                    # Append wrapped description lines.
                    rows[-1][1] += "\n" + line.strip()

    df = pd.DataFrame(
        rows,
        columns=["Datum", "Erläuterung", "Betrag EUR"],
    )

    # Extract dates from balance descriptions.
    balance_dates = df["Erläuterung"].str.extract(
        r"Kontostand am (\d{2}\.\d{2}\.\d{4})",
        expand=False,
    )

    df.loc[balance_dates.notna(), "Datum"] = balance_dates

    df["Datum"] = pd.to_datetime(
        df["Datum"],
        format="%d.%m.%Y",
    )

    df["Betrag EUR"] = (
        df["Betrag EUR"]
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False)
        .astype(float)
    )

    balance_mask = df["Erläuterung"].str.startswith("Kontostand am")

    transaction_df = df[~balance_mask].copy()
    balance_df = df[balance_mask].copy()

    transaction_df = add_transaction_metadata(transaction_df)

    return transaction_df, balance_df