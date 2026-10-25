from __future__ import annotations

import csv
import io
import re
import ssl
from datetime import date, datetime
from urllib.request import Request, urlopen

import certifi

import pandas as pd


DEKA_PRICE_CSV_URL = (
    "https://www.deka.de/privatkunden-functions/pflichtseiten/fondspreise"
    "?action=exportCsv&service=fondspreislisteExportController&typ=inVertrieb"
)

ISIN_PATTERN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")


def _decode_response(data: bytes) -> str:
    """Decode the Deka CSV response."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue

    raise RuntimeError("Unable to decode Deka price CSV.")


def _find_header_line(lines: list[str]) -> int:
    """Find the CSV header row."""
    for index, line in enumerate(lines[:20]):
        if "ISIN" in line.upper():
            return index

    raise RuntimeError("Could not find the Deka CSV header.")


def _detect_delimiter(header: str) -> str:
    """Detect the CSV delimiter."""
    try:
        return csv.Sniffer().sniff(
            header,
            delimiters=";\t,",
        ).delimiter
    except csv.Error:
        return ";"


def _normalize_column(value: str) -> str:
    """Normalize a CSV column name for matching."""
    value = value.lower().strip()
    value = value.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    value = value.replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", "", value)


def _find_column(
    columns: list[str],
    aliases: tuple[str, ...],
) -> str | None:
    """Find a source column using normalized aliases."""
    normalized = {
        column: _normalize_column(column)
        for column in columns
    }

    for alias in aliases:
        alias_value = _normalize_column(alias)

        for column, value in normalized.items():
            if value == alias_value:
                return column

    for alias in aliases:
        alias_value = _normalize_column(alias)

        for column, value in normalized.items():
            if alias_value in value:
                return column

    return None


def _parse_number(value: object) -> float | None:
    """Parse a German-formatted price."""
    if value is None:
        return None

    text = str(value).strip()

    if not text or text.lower() in {"n.v.", "nv", "nan", "-"}:
        return None

    text = (
        text.replace("EUR", "")
        .replace("USD", "")
        .replace(" ", "")
        .replace(".", "")
        .replace(",", ".")
    )

    try:
        return float(text)
    except ValueError:
        return None


def _parse_date(value: object) -> date | None:
    """Parse the Deka valuation date."""
    if value is None:
        return None

    text = str(value).strip()

    for format_string in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, format_string).date()
        except ValueError:
            continue

    return None


def _download_csv() -> str:
    """
    Download the current official Deka fund-price CSV.

    Python uses the certifi CA bundle explicitly so Windows/Python certificate
    store differences do not break certificate verification.

    Returns:
        Decoded CSV content.
    """
    request = Request(
        DEKA_PRICE_CSV_URL,
        headers={
            "User-Agent": "finance-tracker/1.0",
            "Accept": "text/csv,text/plain,*/*",
        },
    )
    ssl_context = ssl.create_default_context(
        cafile=certifi.where(),
    )

    try:
        with urlopen(
            request,
            timeout=20,
            context=ssl_context,
        ) as response:
            return _decode_response(response.read())
    except Exception as exc:
        raise RuntimeError(
            f"Unable to download Deka fund prices: {exc}"
        ) from exc


def parse_price_csv(csv_text: str) -> pd.DataFrame:
    """
    Parse the official Deka price export.

    The Rücknahmepreis is used as the valuation price.
    """
    lines = csv_text.splitlines()
    header_index = _find_header_line(lines)
    usable_text = "\n".join(lines[header_index:])
    delimiter = _detect_delimiter(lines[header_index])

    frame = pd.read_csv(
        io.StringIO(usable_text),
        sep=delimiter,
        dtype=str,
        keep_default_na=False,
    )

    columns = frame.columns.tolist()
    isin_column = _find_column(columns, ("ISIN",))
    name_column = _find_column(
        columns,
        ("Fondsname", "Fonds", "Name", "Bezeichnung"),
    )
    price_column = _find_column(
        columns,
        (
            "Rücknahmepreis",
            "Ruecknahmepreis",
            "Rücknahme Preis",
            "Ruecknahme Preis",
        ),
    )
    currency_column = _find_column(
        columns,
        ("Whrg", "Währung", "Waehrung", "Currency"),
    )
    date_column = _find_column(
        columns,
        ("Datum", "Preisdatum", "Bewertungsdatum"),
    )

    required = {
        "ISIN": isin_column,
        "Rücknahmepreis": price_column,
        "Währung": currency_column,
        "Datum": date_column,
    }
    missing = [
        label
        for label, column in required.items()
        if column is None
    ]

    if missing:
        raise RuntimeError(
            "Deka CSV is missing required column(s): "
            + ", ".join(missing)
        )

    result = pd.DataFrame(
        {
            "isin": frame[isin_column].astype(str).str.strip().str.upper(),
            "name": (
                frame[name_column].astype(str).str.strip()
                if name_column is not None
                else ""
            ),
            "price": frame[price_column].map(_parse_number),
            "currency": frame[currency_column].astype(str).str.strip().str.upper(),
            "price_date": frame[date_column].map(_parse_date),
        }
    )

    valid_isin = result["isin"].map(
        lambda value: bool(ISIN_PATTERN.fullmatch(value))
    )

    result = result[
        valid_isin
        & result["price"].notna()
        & result["price_date"].notna()
    ].copy()

    if result.empty:
        raise RuntimeError("Deka CSV did not contain usable fund prices.")

    return (
        result.sort_values("price_date")
        .drop_duplicates(subset=["isin"], keep="last")
        .reset_index(drop=True)
    )


def fetch_price_table() -> pd.DataFrame:
    """Download and parse the latest Deka price table."""
    return parse_price_csv(_download_csv())


def lookup_price(
    price_table: pd.DataFrame,
    isin: str,
) -> dict | None:
    """Look up one fund by ISIN."""
    matches = price_table[
        price_table["isin"].eq(isin.upper())
    ]

    if matches.empty:
        return None

    row = matches.iloc[-1]

    return {
        "isin": row["isin"],
        "name": row["name"],
        "price": float(row["price"]),
        "currency": row["currency"] or "EUR",
        "date": row["price_date"],
    }


def resolve_isins(
    isins: list[str],
    price_table: pd.DataFrame | None = None,
) -> dict[str, dict]:
    """Resolve ISINs available in the Deka price list."""
    table = price_table if price_table is not None else fetch_price_table()
    resolved = {}

    for isin in isins:
        price = lookup_price(
            price_table=table,
            isin=isin,
        )

        if price is not None:
            resolved[isin] = price

    return resolved
