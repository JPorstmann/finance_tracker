import re
from pathlib import Path

import pandas as pd
import pdfplumber

from finance_tracker.extractors.common import add_transaction_metadata

def extract_data(path: str | Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Extract transaction and balance data from a DKB credit card statement.

    Args:
        path: Path to the PDF statement.

    Returns:
        Transaction DataFrame and balance DataFrame.
    """
    rows = []
    statement_start = None
    statement_end = None

    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            lines = page.extract_text().splitlines()

            for line in lines:
                period_match = re.search(
                    r"Ihre Abrechnung vom (\d{2}\.\d{2}\.\d{4}) "
                    r"bis (\d{2}\.\d{2}\.\d{4})",
                    line,
                )

                if period_match:
                    statement_start = period_match.group(1)
                    statement_end = period_match.group(2)

                # Match booking date, description and signed EUR amount.
                match = re.match(
                    r"(?:\d{2}\.\d{2}\.\d{2}\s+)?"
                    r"(\d{2}\.\d{2}\.\d{2})?\s*"
                    r"(.*?)\s+"
                    r"([\d.]+,\d{2})\s*([+-])$",
                    line,
                )

                if match:
                    date, description, amount, sign = match.groups()
                    amount = ("-" if sign == "-" else "") + amount

                    rows.append([
                        date or "",
                        description.strip(),
                        amount,
                    ])

                elif rows:
                    # Append wrapped description lines.
                    rows[-1][1] += "\n" + line.strip()

    df = pd.DataFrame(
        rows,
        columns=["Datum", "Erläuterung", "Betrag EUR"],
    )

    # Assign statement-period dates to opening and closing balances
    opening_mask = df["Erläuterung"].str.startswith("Saldo letzte Abrechnung")
    closing_mask = df["Erläuterung"].str.startswith("Neuer Saldo")

    df.loc[opening_mask, "Datum"] = statement_start
    df.loc[closing_mask, "Datum"] = statement_end

    transaction_dates = pd.to_datetime(
        df["Datum"],
        format="%d.%m.%y",
        errors="coerce",
    )

    balance_dates = pd.to_datetime(
        df["Datum"],
        format="%d.%m.%Y",
        errors="coerce",
    )

    df["Datum"] = transaction_dates.fillna(balance_dates)
    df["Betrag EUR"] = (
        df["Betrag EUR"]
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False)
        .astype(float)
    )

    balance_mask = df["Erläuterung"].str.startswith(
        ("Saldo letzte Abrechnung", "Neuer Saldo")
    )

    transaction_df = df[~balance_mask].copy()
    balance_df = df[balance_mask].copy()

    transaction_df = add_transaction_metadata(transaction_df)

    return transaction_df, balance_df