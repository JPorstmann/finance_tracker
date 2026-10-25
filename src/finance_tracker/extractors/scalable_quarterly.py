import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pdfplumber


REPORT_PERIOD_PATTERN = re.compile(
    r"Berichtszeitraum:\s*"
    r"(\d{2}\.\d{2}\.\d{4})\s*-\s*"
    r"(\d{2}\.\d{2}\.\d{4})"
)

ISIN_PATTERN = re.compile(r"\b([A-Z]{2}[A-Z0-9]{9}\d)\b")

ISIN_LINE_PATTERN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")

GERMAN_MONTHS = {
    "Jan": 1,
    "Feb": 2,
    "Mär": 3,
    "Apr": 4,
    "Mai": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Okt": 10,
    "Nov": 11,
    "Dez": 12,
}

PERFORMANCE_DATE_PATTERN = re.compile(
    r"^(\d{1,2})\.([A-Za-zÄÖÜäöü]{3})\.(\d{4})$"
)

TRADE_DATETIME_PATTERN = re.compile(
    r"(\d{2}\.\d{2}\.\d{4})"
    r"(?:\s+(\d{2}:\d{2}))?"
)


@dataclass
class QuarterlyStatementResult:
    """Normalized data extracted from a quarterly broker statement."""

    snapshot: dict
    positions: pd.DataFrame
    fees: pd.DataFrame
    income: pd.DataFrame
    cashflows: pd.DataFrame
    trades: pd.DataFrame
    performance: pd.DataFrame
    transactions: pd.DataFrame = field(default_factory=pd.DataFrame)


def _clean_cell(value: str | None) -> str:
    """
    Normalize extracted PDF table text.

    Args:
        value: Extracted table cell.

    Returns:
        Normalized cell text.
    """
    if value is None:
        return ""

    return " ".join(
        str(value).replace("\n", " ").split()
    )


def _parse_number(value: str | None,) -> float | None:
    """
    Parse a German-formatted numeric value.

    Args:
        value: Numeric statement value.

    Returns:
        Parsed float or None.
    """
    if value is None:
        return None

    value = _clean_cell(value)

    if not value or value == "-":
        return None

    value = (
        value
        .replace("EUR", "")
        .replace("%", "")
        .replace("+", "")
        .replace(" ", "")
        .strip()
    )

    value = value.replace(".", "")
    value = value.replace(",", ".")

    try:
        return float(value)
    except ValueError:
        return None


def _extract_pdf(pdf_path: Path,) -> tuple[str, list[list[list[str]]]]:
    """
    Extract full text and tables from a PDF.

    Table cell line breaks are preserved because some Scalable statement
    fields contain multiple semantic values within one PDF cell.

    Args:
        pdf_path: Quarterly statement PDF.

    Returns:
        Full statement text and page tables.
    """
    text_parts = []
    page_tables = []

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text()

            if text:
                text_parts.append(text)

            tables = []

            for table in page.extract_tables():
                normalized = [[cell if cell is not None else "" for cell in row] for row in table if row]

                if normalized:
                    tables.append(normalized)

            page_tables.append(tables)

    return "\n".join(text_parts), page_tables


def _extract_report_period(text: str,) -> tuple[date, date]:
    """
    Extract the quarterly report period.

    Args:
        text: Full statement text.

    Returns:
        Report start and end date.

    Raises:
        ValueError: If the report period cannot be found.
    """
    match = REPORT_PERIOD_PATTERN.search(text)

    if match is None:
        raise ValueError(
            "Could not determine Berichtszeitraum."
        )

    start_value, end_value = match.groups()

    return (datetime.strptime(start_value,"%d.%m.%Y",).date(),
            datetime.strptime(end_value,"%d.%m.%Y",).date())


def _find_header_index(rows: list[list[str]], required_terms: set[str],) -> int | None:
    """
    Find a table header containing all required terms.

    Args:
        rows: Extracted table rows.
        required_terms: Terms expected in the header.

    Returns:
        Header row index or None.
    """
    for index, row in enumerate(rows):
        header = " ".join(row).lower()

        if all(term.lower() in header for term in required_terms):
            return index

    return None


def _extract_positions(page_tables: list[list[list[list[str]]]],) -> tuple[pd.DataFrame, float | None]:
    """
    Extract statement positions and account cash balance.

    The IBAN itself is deliberately ignored.

    Args:
        page_tables: Tables grouped by PDF page.

    Returns:
        Position DataFrame and cash balance if available.
    """
    positions = []
    cash_value = None

    for tables in page_tables:
        for rows in tables:
            header_index = _find_header_index(
                rows,
                {
                    "isin",
                    "bezeichnung",
                    "menge",
                    "kurs",
                    "marktwert",
                },
            )

            if header_index is not None:
                header = [
                    cell.lower()
                    for cell in rows[header_index]
                ]

                isin_index = next((index for index, value in enumerate(header) if "isin" in value), None)
                name_index = next((index for index, value in enumerate(header) if "bezeichnung" in value), None)
                quantity_index = next((index for index, value in enumerate(header) if "menge" in value), None)
                price_index = next((index for index, value in enumerate(header) if "kurs" in value), None)
                market_value_index = next((index for index, value in enumerate(header) if "marktwert" in value), None)

                required = {isin_index, name_index, quantity_index, price_index, market_value_index}

                if None in required:
                    continue

                for row in rows[header_index + 1:]:
                    if len(row) <= max(required):
                        continue

                    isin_match = ISIN_PATTERN.search(row[isin_index])

                    if isin_match is None:
                        continue

                    quantity = _parse_number(row[quantity_index])
                    statement_price = _parse_number(row[price_index])
                    market_value = _parse_number(row[market_value_index])

                    if quantity is None or statement_price is None or market_value is None:
                        continue

                    positions.append(
                        {
                            "isin": isin_match.group(1),
                            "name": _clean_cell(row[name_index]),
                            "quantity": quantity,
                            "statement_price": statement_price,
                            "market_value": market_value,
                            "currency": "EUR",
                        }
                    )

            cash_header_index = _find_header_index(rows, {"konto", "kontostand"})

            if cash_header_index is not None:
                header = [cell.lower() for cell in rows[cash_header_index]]

                balance_index = next((index for index, value in enumerate(header) if "kontostand" in value), None)

                if balance_index is None:
                    continue

                for row in rows[cash_header_index + 1:]:
                    if len(row) <= balance_index:
                        continue

                    value = _parse_number(row[balance_index])

                    if value is not None:
                        cash_value = value
                        break

    return pd.DataFrame(positions), cash_value


def _extract_performance(page_tables: list[list[list[list[str]]]],) -> pd.DataFrame:
    """
    Extract portfolio performance rows.

    Args:
        page_tables: Tables grouped by PDF page.

    Returns:
        Performance DataFrame.
    """
    performance = []

    for tables in page_tables:
        for rows in tables:
            if not _table_contains_terms(
                rows,
                {
                    "marktwert",
                    "zu-/abgänge",
                    "zeitgewichtete rendite",
                    "benchmark",
                },
                header_rows=2,
            ):
                continue

            for row in rows[2:]:
                if len(row) < 7:
                    continue

                label = _clean_cell(row[0])

                if not label:
                    continue

                market_value = _parse_number(row[1])
                net_flow = _parse_number(row[2])
                portfolio_period = _parse_number(row[3])
                portfolio_since_start = _parse_number(row[4])
                benchmark_period = _parse_number(row[5])
                benchmark_since_start = _parse_number(row[6])

                if all(
                    value is None
                    for value in (
                        market_value,
                        net_flow,
                        portfolio_period,
                        portfolio_since_start,
                        benchmark_period,
                        benchmark_since_start,
                    )
                ):
                    continue

                performance.append(
                    {
                        "period_label": label,
                        "valuation_date": _parse_performance_date(label),
                        "market_value": market_value,
                        "net_flow": net_flow,
                        "portfolio_return_period": portfolio_period,
                        "portfolio_return_since_start": portfolio_since_start,
                        "benchmark_return_period": benchmark_period,
                        "benchmark_return_since_start": benchmark_since_start,
                    }
                )

    return pd.DataFrame(performance)


def _classify_summary_row(description: str) -> tuple[str | None, str | None]:
    """
    Classify quarterly summary rows.

    Args:
        description: Statement row description.

    Returns:
        Section name and normalized type.
    """
    normalized = _normalize_text(description)

    fee_mapping = {
        "vorgetragenerverrechnungspostenambeginndesberichtszeitraums": "carried_fee_opening",
        "gesamtbetragderimberichtszeitraumangefallenengebührenundentgelte": "fees_total",
        "vergütungdesvermögensverwalters": "management_fee",
        "vonderdepotbankinrechnunggestellteprovisionen": "custodian_fee",
        "vorgetragenerverrechnungspostenamendedesberichtszeitraums": "carried_fee_closing",
    }

    income_mapping = {
        "zinsen": "interest",
        "ausschüttungen": "distribution",
        "sonstigezahlungen": "other_income",
        "gesamtbetragderzahlungenimberichtszeitraum": "income_total",
    }

    cashflow_mapping = {
        "einzahlungen": "deposit",
        "auszahlungen": "withdrawal",
        "steuernundsteuererstattungen": "tax",
        "gesamtbetragderzuundabgängeimberichtszeitraum": "cashflow_total",
    }

    for label, value in fee_mapping.items():
        if label in normalized:
            return "fees", value

    for label, value in income_mapping.items():
        if label in normalized:
            return "income", value

    for label, value in cashflow_mapping.items():
        if label in normalized:
            return "cashflows", value

    return None, None


def _extract_summary_sections(page_tables: list[list[list[list[str]]]]
                              ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Extract fees, income and account cashflow summaries.

    Args:
        page_tables: Tables grouped by PDF page.

    Returns:
        Fee, income and cashflow DataFrames.
    """
    fees = []
    income = []
    cashflows = []

    for tables in page_tables:
        for rows in tables:
            for row in rows:
                if not row:
                    continue

                description = _clean_cell(row[0])

                if not description:
                    continue

                amount = _find_amount_in_row(row)

                if amount is None:
                    continue

                section, normalized_type = _classify_summary_row(
                    description
                )

                if section is None:
                    continue

                record = {
                    "description": description,
                    "amount": amount,
                    "currency": "EUR",
                }

                if section == "fees":
                    record["fee_type"] = normalized_type
                    fees.append(record)

                elif section == "income":
                    record["income_type"] = normalized_type
                    income.append(record)

                elif section == "cashflows":
                    record["flow_type"] = normalized_type
                    cashflows.append(record)

    return (
        pd.DataFrame(fees),
        pd.DataFrame(income),
        pd.DataFrame(cashflows),
    )

def _parse_trade_datetime(value: str,) -> datetime | None:
    """
    Parse statement trade date and optional time.

    Args:
        value: Trade date/time cell.

    Returns:
        Parsed datetime or None.
    """
    match = TRADE_DATETIME_PATTERN.search(value)

    if match is None:
        return None

    date_value, time_value = match.groups()

    format_value = "%d.%m.%Y"
    raw_value = date_value

    if time_value:
        format_value += " %H:%M"
        raw_value += f" {time_value}"

    return datetime.strptime(
        raw_value,
        format_value,
    )


def _extract_trades(page_tables: list[list[list[list[str]]]]) -> pd.DataFrame:
    """
    Extract trades listed in the quarterly statement.

    Args:
        page_tables: Tables grouped by PDF page.

    Returns:
        Quarterly trade DataFrame.
    """
    trades = []

    for tables in page_tables:
        for rows in tables:
            if not _table_contains_terms(
                rows,
                {
                    "handelstag",
                    "kauf/verkauf",
                    "bezeichnung",
                    "menge",
                    "stückpreis",
                    "gesamtentgelt",
                },
                header_rows=2,
            ):
                continue

            for row in rows[2:]:
                if len(row) < 7:
                    continue

                trade_at = _parse_trade_datetime(_clean_cell(row[0]))

                if trade_at is None:
                    continue

                isin = _extract_isin_from_lines(row[3])

                if isin is None:
                    continue

                action_lines = str(row[1]).splitlines()

                transaction_label = (action_lines[0].strip() if action_lines else "")

                execution_venue = (action_lines[1].strip() if len(action_lines) > 1 else None)

                if transaction_label.lower() == "kauf":
                    transaction_type = "buy"
                elif transaction_label.lower() == "verkauf":
                    transaction_type = "sell"
                else:
                    transaction_type = "other"

                quantity = _parse_number(row[4])

                if quantity is None:
                    continue

                if transaction_type == "sell":
                    quantity *= -1

                price_values = _parse_multiline_numbers(row[5])

                unit_price = (price_values[0] if price_values else None)

                fx_rate = (price_values[1] if len(price_values) > 1 else None)

                amount_values = _parse_multiline_numbers(row[6])

                total_amount = (amount_values[0] if amount_values else None)

                fee = (amount_values[1] if len(amount_values) > 1 else None)

                detail_lines = str(row[3]).splitlines()

                name = (detail_lines[0].strip() if detail_lines else "")

                trades.append(
                    {
                        "trade_at": trade_at,
                        "transaction_type": transaction_type,
                        "execution_venue": execution_venue,
                        "isin": isin,
                        "name": name,
                        "quantity": quantity,
                        "unit_price": unit_price,
                        "fx_rate": fx_rate,
                        "total_amount": total_amount,
                        "fee": fee,
                        "currency": "EUR",
                    }
                )

    return pd.DataFrame(trades)


def _table_contains_terms(rows: list[list[str]], required_terms: set[str], header_rows: int = 3) -> bool:
    """
    Check whether the first table rows contain required terms.

    Args:
        rows: Extracted table rows.
        required_terms: Terms identifying the table.
        header_rows: Number of leading rows to inspect.

    Returns:
        True if all required terms are present.
    """
    header = _normalize_text(
        " ".join(
            cell
            for row in rows[:header_rows]
            for cell in row
            if cell
        )
    )

    return all(
        _normalize_text(term) in header
        for term in required_terms
    )


def _find_amount_in_row(row: list[str]) -> float | None:
    """
    Find the rightmost numeric amount in a table row.

    Args:
        row: Extracted PDF table row.

    Returns:
        Parsed amount or None.
    """
    for cell in reversed(row):
        value = _parse_number(cell)

        if value is not None:
            return value

    return None


def _parse_performance_date(value: str,) -> date | None:
    """
    Parse a German abbreviated statement date.

    Args:
        value: Statement date such as '30.Jun.2026'.

    Returns:
        Parsed date or None.
    """
    match = PERFORMANCE_DATE_PATTERN.match(
        _clean_cell(value)
    )

    if match is None:
        return None

    day, month_name, year = match.groups()

    month = GERMAN_MONTHS.get(month_name)

    if month is None:
        return None

    return date(int(year), month, int(day))


def _normalize_text(value: str | None) -> str:
    """
    Normalize extracted PDF text for matching.

    Args:
        value: Extracted PDF text.

    Returns:
        Lowercase alphanumeric text without whitespace or punctuation.
    """
    if value is None:
        return ""

    return re.sub(
        r"[^a-z0-9äöüß]",
        "",
        str(value).lower(),
    )


def _parse_multiline_numbers(value: str | None) -> list[float]:
    """
    Parse numeric values from a multiline table cell.

    Args:
        value: Extracted multiline cell.

    Returns:
        Parsed numeric values in source order.
    """
    if not value:
        return []

    values = []

    for part in str(value).splitlines():
        parsed = _parse_number(part)

        if parsed is not None:
            values.append(parsed)

    return values


def _extract_isin_from_lines(value: str | None) -> str | None:
    """
    Extract an ISIN from a multiline PDF cell.

    Args:
        value: Extracted PDF table cell.

    Returns:
        ISIN or None.
    """
    if not value:
        return None

    for line in str(value).splitlines():
        candidate = line.strip()

        if ISIN_LINE_PATTERN.fullmatch(candidate):
            return candidate

    return None


def extract_data(pdf_path: str | Path) -> QuarterlyStatementResult:
    """
    Extract a Scalable Capital quarterly statement.

    Args:
        pdf_path: Path to quarterly statement PDF.

    Returns:
        Normalized quarterly statement data.

    Raises:
        ValueError: If required statement information cannot be extracted.
    """
    pdf_path = Path(pdf_path)

    text, page_tables = _extract_pdf(pdf_path)

    report_start, report_end = _extract_report_period(text)

    positions, cash_value = _extract_positions(page_tables)

    performance = _extract_performance(page_tables)

    fees, income, cashflows = _extract_summary_sections(page_tables)

    trades = _extract_trades(page_tables)

    if positions.empty:
        raise ValueError(
            "No portfolio positions found in quarterly statement."
        )

    securities_value = float(
        positions["market_value"].sum()
    )

    total_value = None

    if not performance.empty:
        matching = performance[
            performance["valuation_date"] == report_end
        ]

        if not matching.empty:
            market_value = matching.iloc[-1]["market_value"]

            if pd.notna(market_value):
                total_value = float(market_value)

    if total_value is None and cash_value is not None:
        total_value = securities_value + cash_value

    if total_value is None:
        raise ValueError(
            "Could not determine total portfolio value."
        )

    if cash_value is None:
        cash_value = total_value - securities_value

    snapshot = {
        "period_start": report_start,
        "date": report_end,
        "securities_value": securities_value,
        "cash_value": float(cash_value),
        "total_value": float(total_value),
        "source": "statement",
    }

    return QuarterlyStatementResult(
        snapshot=snapshot,
        positions=positions,
        fees=fees,
        income=income,
        cashflows=cashflows,
        trades=trades,
        performance=performance,
    )