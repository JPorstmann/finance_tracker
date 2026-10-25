import re
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pdfplumber

from finance_tracker.extractors.scalable_quarterly import QuarterlyStatementResult


ISIN_PATTERN = re.compile(r"\b([A-Z]{2}[A-Z0-9]{9}\d)\b")
ISIN_DETAIL_PATTERN = re.compile(
    r"ISIN:\s*([A-Z]{2}[A-Z0-9]{9}\d)\s+Unterdepot:\s*([A-Z0-9]+)",
    re.IGNORECASE,
)
END_DATE_PATTERN = re.compile(
    r"Wert\s+in\s+EUR\s+per\s+(\d{2}\.\d{2}\.\d{4})",
    re.IGNORECASE,
)
START_DATE_PATTERN = re.compile(
    r"Wertentwicklung\s+in\s+EUR\s+seit\s+(\d{2}\.\d{2}\.\d{4})",
    re.IGNORECASE,
)
POSITION_DATE_PATTERN = re.compile(
    r"Bestand\s+am\s+(\d{2}\.\d{2}\.\d{4})",
    re.IGNORECASE,
)
TRAILING_DATES_PATTERN = re.compile(
    r"(\d{2}\.\d{2}\.\d{4})\s+(\d{2}\.\d{2}\.\d{4})\s*$"
)

TRANSACTION_COLUMNS = [
    "booking_date",
    "value_date",
    "transaction_type",
    "transaction_subtype",
    "description",
    "isin",
    "instrument_name",
    "quantity",
    "amount",
    "fees",
    "raw_detail",
    "parse_status",
    "parse_message",
]

POSITION_COLUMNS = [
    "isin",
    "name",
    "quantity",
    "statement_price",
    "market_value",
    "currency",
]

FEE_COLUMNS = [
    "fee_type",
    "description",
    "amount",
    "currency",
]

INCOME_COLUMNS = [
    "income_type",
    "description",
    "amount",
    "currency",
]

CASHFLOW_COLUMNS = [
    "flow_type",
    "description",
    "amount",
    "currency",
]

TRADE_COLUMNS = [
    "trade_at",
    "transaction_type",
    "execution_venue",
    "isin",
    "name",
    "quantity",
    "unit_price",
    "fx_rate",
    "total_amount",
    "fee",
    "currency",
]

PERFORMANCE_COLUMNS = [
    "period_label",
    "valuation_date",
    "market_value",
    "net_flow",
    "portfolio_return_period",
    "portfolio_return_since_start",
    "benchmark_return_period",
    "benchmark_return_since_start",
]


def _parse_date(value: str) -> date:
    """Parse a German statement date."""
    return datetime.strptime(value, "%d.%m.%Y").date()


def _parse_number(value: str | None) -> float | None:
    """
    Parse a German-formatted number.

    Args:
        value: Statement number.

    Returns:
        Parsed float or None.
    """
    if value is None:
        return None

    cleaned = (
        str(value)
        .replace("EUR", "")
        .replace("%", "")
        .replace("+", "")
        .replace(" ", "")
        .strip()
    )

    if not cleaned or cleaned == "-":
        return None

    cleaned = cleaned.replace(".", "").replace(",", ".")

    try:
        return float(cleaned)
    except ValueError:
        return None


def _extract_text(pdf_path: Path) -> str:
    """
    Extract statement text from all PDF pages.

    Args:
        pdf_path: Deka quarterly statement.

    Returns:
        Combined PDF text.
    """
    parts = []

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text()

            if text:
                parts.append(text)

    return "\n".join(parts)


def _statement_period(text: str) -> tuple[date, date]:
    """
    Determine statement start and end dates.

    Args:
        text: Full statement text.

    Returns:
        Start and end date.

    Raises:
        ValueError: If the statement period cannot be determined.
    """
    end_match = END_DATE_PATTERN.search(text)
    start_match = START_DATE_PATTERN.search(text)

    position_dates = [
        _parse_date(value)
        for value in POSITION_DATE_PATTERN.findall(text)
    ]

    end_date = (
        _parse_date(end_match.group(1))
        if end_match is not None
        else max(position_dates, default=None)
    )
    start_date = (
        _parse_date(start_match.group(1))
        if start_match is not None
        else min(position_dates, default=None)
    )

    if start_date is None or end_date is None:
        raise ValueError("Could not determine Deka quarterly statement period.")

    return start_date, end_date


def _security_blocks(text: str) -> list[dict]:
    """
    Split statement detail pages into security/subdepot blocks.

    Args:
        text: Full statement text.

    Returns:
        Security blocks with ISIN, name, subdepot, and text lines.
    """
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
    ]
    blocks = []

    for index, line in enumerate(lines):
        match = ISIN_DETAIL_PATTERN.search(line)

        if match is None:
            continue

        isin, subdepot = match.groups()
        name = lines[index - 1] if index > 0 else isin

        end_index = len(lines)

        for candidate_index in range(index + 1, len(lines)):
            if ISIN_DETAIL_PATTERN.search(lines[candidate_index]):
                end_index = candidate_index - 1
                break

        blocks.append(
            {
                "isin": isin.upper(),
                "subdepot": subdepot,
                "name": name,
                "lines": lines[index + 1:end_index + 1],
            }
        )

    return blocks


def _parse_position_line(
    line: str,
    expected_date: date,
) -> tuple[float, float, float] | None:
    """
    Parse a Deka 'Bestand am' line.

    Args:
        line: Extracted statement line.
        expected_date: Required position date.

    Returns:
        Market value, unit price, and quantity if parsable.
    """
    date_match = POSITION_DATE_PATTERN.search(line)

    if date_match is None:
        return None

    position_date = _parse_date(date_match.group(1))

    if position_date != expected_date:
        return None

    remainder = line[date_match.end():].strip()
    number_tokens = re.findall(r"[+-]?\d[\d.]*,\d+", remainder)
    values = [
        value
        for token in number_tokens
        if (value := _parse_number(token)) is not None
    ]

    if len(values) < 3:
        return None

    return float(values[0]), float(values[1]), float(values[2])


def _extract_raw_positions(
    blocks: list[dict],
    end_date: date,
) -> pd.DataFrame:
    """
    Extract quarter-end positions before subdepot aggregation.

    Args:
        blocks: Security detail blocks.
        end_date: Statement end date.

    Returns:
        Raw position rows.
    """
    rows = []

    for block in blocks:
        position = None

        for line in block["lines"]:
            position = _parse_position_line(
                line=line,
                expected_date=end_date,
            )

            if position is not None:
                break

        if position is None:
            continue

        market_value, statement_price, quantity = position

        rows.append(
            {
                "isin": block["isin"],
                "name": block["name"],
                "quantity": quantity,
                "statement_price": statement_price,
                "market_value": market_value,
                "currency": "EUR",
            }
        )

    return pd.DataFrame(rows, columns=POSITION_COLUMNS)


def _aggregate_positions(positions: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregate identical ISINs across Deka subdepots.

    Args:
        positions: Raw subdepot positions.

    Returns:
        One row per ISIN.
    """
    if positions.empty:
        return positions.copy()

    data = positions.copy()
    data["weighted_price"] = data["statement_price"] * data["quantity"]

    grouped = (
        data.groupby(
            ["isin", "name", "currency"],
            as_index=False,
        )
        .agg(
            quantity=("quantity", "sum"),
            market_value=("market_value", "sum"),
            weighted_price=("weighted_price", "sum"),
        )
    )

    grouped["statement_price"] = (
        grouped["weighted_price"] / grouped["quantity"]
    )

    return grouped[
        POSITION_COLUMNS
    ].reset_index(drop=True)


def _parse_transaction_line(line: str) -> dict | None:
    """
    Parse a Deka savings-plan or reinvestment line.

    Args:
        line: Extracted statement line.

    Returns:
        Parsed statement activity or None.
    """
    normalized = " ".join(line.split())
    lower = normalized.lower()

    if lower.startswith("lastschrifteinzug"):
        activity_type = "contribution"
        label = "Lastschrifteinzug"
    elif lower.startswith("ausschüttung / kauf aus ertrag"):
        activity_type = "reinvestment"
        label = "Ausschüttung / Kauf aus Ertrag"
    elif lower.startswith("ausschuettung / kauf aus ertrag"):
        activity_type = "reinvestment"
        label = "Ausschüttung / Kauf aus Ertrag"
    else:
        return None

    date_match = TRAILING_DATES_PATTERN.search(normalized)

    if date_match is None:
        return None

    booking_date = _parse_date(date_match.group(1))
    value_date = _parse_date(date_match.group(2))

    prefix = normalized[:date_match.start()].strip()
    number_tokens = re.findall(r"[+-]?\d[\d.]*,\d+", prefix)
    values = [
        value
        for token in number_tokens
        if (value := _parse_number(token)) is not None
    ]

    if len(values) < 3:
        return None

    amount = abs(float(values[-3]))
    unit_price = float(values[-2])
    quantity = abs(float(values[-1]))

    return {
        "activity_type": activity_type,
        "label": label,
        "booking_date": booking_date,
        "value_date": value_date,
        "amount": amount,
        "unit_price": unit_price,
        "quantity": quantity,
        "raw_detail": normalized,
    }


def _transaction_row(
    *,
    booking_date: date,
    value_date: date,
    transaction_type: str,
    transaction_subtype: str,
    description: str,
    amount: float,
    isin: str | None = None,
    instrument_name: str | None = None,
    quantity: float | None = None,
    raw_detail: str | None = None,
) -> dict:
    """Build one normalized broker transaction row."""
    return {
        "booking_date": pd.Timestamp(booking_date),
        "value_date": pd.Timestamp(value_date),
        "transaction_type": transaction_type,
        "transaction_subtype": transaction_subtype,
        "description": description,
        "isin": isin,
        "instrument_name": instrument_name,
        "quantity": quantity,
        "amount": amount,
        "fees": None,
        "raw_detail": raw_detail,
        "parse_status": "parsed",
        "parse_message": None,
    }


def _extract_activity(
    blocks: list[dict],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Extract broker transactions and quarterly validation rows.

    Args:
        blocks: Security detail blocks.

    Returns:
        Broker transactions, income, cashflows, and trades.
    """
    transactions = []
    income = []
    cashflows = []
    trades = []

    for block in blocks:
        for line in block["lines"]:
            activity = _parse_transaction_line(line)

            if activity is None:
                continue

            isin = block["isin"]
            name = block["name"]
            amount = activity["amount"]
            quantity = activity["quantity"]
            booking_date = activity["booking_date"]
            value_date = activity["value_date"]
            raw_detail = activity["raw_detail"]

            if activity["activity_type"] == "contribution":
                transactions.append(
                    _transaction_row(
                        booking_date=booking_date,
                        value_date=value_date,
                        transaction_type="deposit",
                        transaction_subtype="automatic_contribution",
                        description="Lastschrifteinzug",
                        amount=amount,
                        raw_detail=raw_detail,
                    )
                )
                transactions.append(
                    _transaction_row(
                        booking_date=booking_date,
                        value_date=value_date,
                        transaction_type="buy",
                        transaction_subtype="savings_plan",
                        description=f"Kauf {name}",
                        amount=-amount,
                        isin=isin,
                        instrument_name=name,
                        quantity=quantity,
                        raw_detail=raw_detail,
                    )
                )
                cashflows.append(
                    {
                        "flow_type": "deposit",
                        "description": f"Lastschrifteinzug {name}",
                        "amount": amount,
                        "currency": "EUR",
                    }
                )

            else:
                transactions.append(
                    _transaction_row(
                        booking_date=booking_date,
                        value_date=value_date,
                        transaction_type="distribution",
                        transaction_subtype="reinvestment",
                        description=f"Ausschüttung {name}",
                        amount=amount,
                        isin=isin,
                        instrument_name=name,
                        raw_detail=raw_detail,
                    )
                )
                transactions.append(
                    _transaction_row(
                        booking_date=booking_date,
                        value_date=value_date,
                        transaction_type="buy",
                        transaction_subtype="reinvestment",
                        description=f"Wiederanlage {name}",
                        amount=-amount,
                        isin=isin,
                        instrument_name=name,
                        quantity=quantity,
                        raw_detail=raw_detail,
                    )
                )
                income.append(
                    {
                        "income_type": "distribution",
                        "description": f"Ausschüttung / Kauf aus Ertrag {name}",
                        "amount": amount,
                        "currency": "EUR",
                    }
                )

            trades.append(
                {
                    "trade_at": datetime.combine(
                        booking_date,
                        datetime.min.time(),
                    ),
                    "transaction_type": "buy",
                    "execution_venue": None,
                    "isin": isin,
                    "name": name,
                    "quantity": quantity,
                    "unit_price": activity["unit_price"],
                    "fx_rate": None,
                    "total_amount": amount,
                    "fee": None,
                    "currency": "EUR",
                }
            )

    return (
        pd.DataFrame(transactions, columns=TRANSACTION_COLUMNS),
        pd.DataFrame(income, columns=INCOME_COLUMNS),
        pd.DataFrame(cashflows, columns=CASHFLOW_COLUMNS),
        pd.DataFrame(trades, columns=TRADE_COLUMNS),
    )


def extract_data(
    pdf_path: str | Path,
) -> QuarterlyStatementResult:
    """
    Extract a Deka quarterly depot statement.

    Subdepots are intentionally aggregated by ISIN. Monthly savings-plan debits
    are represented as both an external deposit and a security purchase so
    broker cash and holdings can be reconstructed between quarterly anchors.

    Args:
        pdf_path: Path to the Deka quarterly statement PDF.

    Returns:
        Normalized quarterly statement data.

    Raises:
        ValueError: If required position or period data is unavailable.
    """
    pdf_path = Path(pdf_path)
    text = _extract_text(pdf_path)
    period_start, period_end = _statement_period(text)
    blocks = _security_blocks(text)

    if not blocks:
        raise ValueError("No Deka security detail blocks found.")

    raw_positions = _extract_raw_positions(
        blocks=blocks,
        end_date=period_end,
    )
    positions = _aggregate_positions(raw_positions)

    if positions.empty:
        raise ValueError("No Deka quarter-end positions found.")

    transactions, income, cashflows, trades = _extract_activity(blocks)

    securities_value = float(positions["market_value"].sum())

    snapshot = {
        "period_start": period_start,
        "date": period_end,
        "securities_value": securities_value,
        "cash_value": 0.0,
        "total_value": securities_value,
        "source": "statement",
    }

    return QuarterlyStatementResult(
        snapshot=snapshot,
        positions=positions,
        fees=pd.DataFrame(columns=FEE_COLUMNS),
        income=income,
        cashflows=cashflows,
        trades=trades,
        performance=pd.DataFrame(columns=PERFORMANCE_COLUMNS),
        transactions=transactions,
    )
