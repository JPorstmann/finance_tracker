from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.holdings import reconstruct_holdings
from finance_tracker.market_data.price_cache import load_cached_price_on_or_before
from finance_tracker.valuation import (
    build_broker_value_history,
    value_broker_account_at_date,
)


EXTERNAL_CASH_FLOW_TYPES = {
    "deposit",
    "withdrawal",
}


INCOME_TRANSACTION_TYPES = {
    "distribution",
    "dividend",
    "income",
    "interest",
}


def build_broker_income_cost_history(
    transactions: pd.DataFrame,
) -> pd.DataFrame:
    """
    Aggregate broker income, fees, and taxes by month.

    The supplied transaction DataFrame is expected to already reflect the
    selected dashboard date range.

    Args:
        transactions: Broker transactions in the selected date range.

    Returns:
        Monthly income and cost history with signed values.
    """
    if transactions.empty:
        return pd.DataFrame(
            columns=[
                "date",
                "income",
                "fees",
                "taxes",
                "net_income",
            ]
        )

    data = transactions.copy()
    data["booking_date"] = pd.to_datetime(data["booking_date"])
    data["transaction_type"] = data["transaction_type"].fillna("").str.lower()
    data["transaction_subtype"] = data["transaction_subtype"].fillna("").str.lower()
    data["amount"] = pd.to_numeric(data["amount"], errors="coerce").fillna(0.0)

    fee_values = pd.to_numeric(
        data.get("fees", pd.Series(index=data.index, dtype=float)),
        errors="coerce",
    ).fillna(0.0)

    data["income_value"] = 0.0
    data["fee_value"] = 0.0
    data["tax_value"] = 0.0

    income_mask = data["transaction_type"].isin(INCOME_TRANSACTION_TYPES)
    data.loc[income_mask, "income_value"] = data.loc[income_mask, "amount"]

    explicit_fee_mask = fee_values.ne(0.0)
    data.loc[explicit_fee_mask, "fee_value"] = -fee_values.loc[explicit_fee_mask].abs()

    standalone_fee_mask = data["transaction_type"].eq("fee") & ~explicit_fee_mask
    data.loc[standalone_fee_mask, "fee_value"] = data.loc[standalone_fee_mask, "amount"]

    tax_mask = (
        data["transaction_type"].eq("tax")
        | data["transaction_subtype"].str.contains("tax", na=False)
    )
    data.loc[tax_mask, "tax_value"] = data.loc[tax_mask, "amount"]

    data["month"] = data["booking_date"].dt.to_period("M")

    monthly = (
        data.groupby("month", as_index=False)[
            [
                "income_value",
                "fee_value",
                "tax_value",
            ]
        ]
        .sum()
        .rename(
            columns={
                "income_value": "income",
                "fee_value": "fees",
                "tax_value": "taxes",
            }
        )
    )

    monthly["net_income"] = (
        monthly["income"]
        + monthly["fees"]
        + monthly["taxes"]
    )
    monthly["date"] = monthly["month"].dt.to_timestamp()

    return monthly[
        [
            "date",
            "income",
            "fees",
            "taxes",
            "net_income",
        ]
    ].reset_index(drop=True)


def _to_date(value: str | date) -> date:
    """Convert a database date value to a date."""
    if isinstance(value, date):
        return value

    return date.fromisoformat(str(value))


def _load_cash_anchor(
    account_id: int,
    target_date: date,
) -> dict | None:
    """
    Load the latest reliable cash anchor on or before a target date.

    Official broker snapshots are preferred. If no snapshot exists, a zero
    starting balance is accepted only when the first imported broker
    transaction is a positive deposit.

    Args:
        account_id: Broker account database ID.
        target_date: Requested valuation date.

    Returns:
        Cash anchor information, or None if no reliable anchor exists.
    """
    with engine.connect() as connection:
        snapshot = connection.execute(
            text(
                """
                SELECT
                    date,
                    cash_value
                FROM broker_snapshots
                WHERE account_id = :account_id
                  AND date <= :target_date
                ORDER BY date DESC
                LIMIT 1
                """
            ),
            {
                "account_id": account_id,
                "target_date": target_date.isoformat(),
            },
        ).mappings().first()

        if snapshot is not None:
            return {
                "anchor_date": _to_date(snapshot["date"]),
                "cash_value": float(snapshot["cash_value"] or 0.0),
                "source": "official_snapshot",
                "include_anchor_date": False,
            }

        first_transaction = connection.execute(
            text(
                """
                SELECT
                    booking_date,
                    transaction_type,
                    amount
                FROM broker_transactions
                WHERE account_id = :account_id
                ORDER BY booking_date, id
                LIMIT 1
                """
            ),
            {"account_id": account_id},
        ).mappings().first()

    if first_transaction is None:
        return None

    first_date = _to_date(first_transaction["booking_date"])
    first_type = str(first_transaction["transaction_type"] or "").lower()
    first_amount = float(first_transaction["amount"] or 0.0)

    if first_date > target_date:
        return None

    if first_type != "deposit" or first_amount <= 0:
        return None

    return {
        "anchor_date": first_date,
        "cash_value": 0.0,
        "source": "transaction_start",
        "include_anchor_date": True,
    }


def reconstruct_broker_cash(
    account_id: int,
    target_date: date,
) -> dict:
    """
    Reconstruct broker cash at a historical date.

    Args:
        account_id: Broker account database ID.
        target_date: Requested valuation date.

    Returns:
        Cash reconstruction summary.
    """
    anchor = _load_cash_anchor(
        account_id=account_id,
        target_date=target_date,
    )

    if anchor is None:
        return {
            "date": target_date,
            "cash_value": None,
            "complete": False,
            "source": "unavailable",
            "anchor_date": None,
        }

    comparison = ">=" if anchor["include_anchor_date"] else ">"

    query = text(
        f"""
        SELECT COALESCE(SUM(amount), 0.0)
        FROM broker_transactions
        WHERE account_id = :account_id
          AND booking_date {comparison} :anchor_date
          AND booking_date <= :target_date
        """
    )

    with engine.connect() as connection:
        cash_movement = float(
            connection.execute(
                query,
                {
                    "account_id": account_id,
                    "anchor_date": anchor["anchor_date"].isoformat(),
                    "target_date": target_date.isoformat(),
                },
            ).scalar_one()
        )

    return {
        "date": target_date,
        "cash_value": float(anchor["cash_value"]) + cash_movement,
        "complete": True,
        "source": anchor["source"],
        "anchor_date": anchor["anchor_date"],
    }


def value_broker_total_at_date(
    account_id: int,
    valuation_date: date,
) -> dict | None:
    """
    Value broker securities and cash at a historical date.

    Args:
        account_id: Broker account database ID.
        valuation_date: Requested valuation date.

    Returns:
        Total broker valuation, or None if securities cannot be valued.
    """
    securities = value_broker_account_at_date(
        account_id=account_id,
        valuation_date=valuation_date,
    )

    if securities is None:
        return None

    cash = reconstruct_broker_cash(
        account_id=account_id,
        target_date=valuation_date,
    )

    securities_value = float(securities["market_value"])
    cash_value = cash["cash_value"]
    total_value = (
        securities_value + float(cash_value)
        if cash_value is not None
        else securities_value
    )

    return {
        **securities,
        "securities_value": securities_value,
        "cash_value": cash_value,
        "total_value": total_value,
        "cash_complete": bool(cash["complete"]),
        "cash_source": cash["source"],
        "cash_anchor_date": cash["anchor_date"],
        "complete": bool(securities["complete"] and cash["complete"]),
    }


def build_broker_total_value_history(
    account_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> pd.DataFrame:
    """
    Build broker history including reconstructed cash.

    The returned ``market_value`` column intentionally represents total account
    value so the existing broker history plot can continue to consume it.

    Args:
        account_id: Broker account database ID.
        start_date: Optional inclusive history start.
        end_date: Optional inclusive history end.

    Returns:
        Historical broker valuations.
    """
    history = build_broker_value_history(
        account_id=account_id,
        start_date=start_date,
        end_date=end_date,
    )

    if history.empty:
        return history

    rows = []

    for row in history.to_dict("records"):
        valuation_date = pd.Timestamp(row["date"]).date()
        cash = reconstruct_broker_cash(
            account_id=account_id,
            target_date=valuation_date,
        )

        securities_value = float(row["market_value"])
        cash_value = cash["cash_value"]
        total_value = (
            securities_value + float(cash_value)
            if cash_value is not None
            else securities_value
        )

        rows.append(
            {
                **row,
                "securities_value": securities_value,
                "cash_value": cash_value,
                "total_value": total_value,
                "market_value": total_value,
                "cash_complete": bool(cash["complete"]),
                "cash_source": cash["source"],
                "complete": bool(row["complete"] and cash["complete"]),
            }
        )

    return pd.DataFrame(rows).sort_values("date").reset_index(drop=True)


def _load_external_cash_flows(
    account_id: int,
    start_date: date,
    end_date: date,
    include_start: bool,
) -> list[tuple[date, float]]:
    """Load investor cash flows for money-weighted performance."""
    comparison = ">=" if include_start else ">"

    query = text(
        f"""
        SELECT
            booking_date,
            transaction_type,
            amount
        FROM broker_transactions
        WHERE account_id = :account_id
          AND booking_date {comparison} :start_date
          AND booking_date <= :end_date
          AND transaction_type IN ('deposit', 'withdrawal')
        ORDER BY booking_date, id
        """
    )

    with engine.connect() as connection:
        rows = connection.execute(
            query,
            {
                "account_id": account_id,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
        ).mappings().all()

    cash_flows = []

    for row in rows:
        transaction_type = str(row["transaction_type"] or "").lower()
        amount = abs(float(row["amount"] or 0.0))

        if transaction_type == "deposit":
            investor_cash_flow = -amount
        else:
            investor_cash_flow = amount

        cash_flows.append(
            (
                _to_date(row["booking_date"]),
                investor_cash_flow,
            )
        )

    return cash_flows


def _xnpv(
    rate: float,
    cash_flows: list[tuple[date, float]],
) -> float:
    """Calculate net present value for irregularly dated cash flows."""
    first_date = cash_flows[0][0]

    return sum(
        value / (1.0 + rate) ** ((flow_date - first_date).days / 365.0)
        for flow_date, value in cash_flows
    )


def _xirr(
    cash_flows: list[tuple[date, float]],
) -> float | None:
    """Calculate an annualized money-weighted return using bisection."""
    if not cash_flows:
        return None

    values = [value for _, value in cash_flows]

    if not any(value < 0 for value in values) or not any(value > 0 for value in values):
        return None

    low = -0.9999
    high = 1.0
    low_value = _xnpv(low, cash_flows)
    high_value = _xnpv(high, cash_flows)

    while low_value * high_value > 0 and high < 1_000_000:
        high *= 2.0
        high_value = _xnpv(high, cash_flows)

    if low_value * high_value > 0:
        return None

    for _ in range(200):
        midpoint = (low + high) / 2.0
        midpoint_value = _xnpv(midpoint, cash_flows)

        if abs(midpoint_value) < 1e-8:
            return midpoint

        if low_value * midpoint_value <= 0:
            high = midpoint
            high_value = midpoint_value
        else:
            low = midpoint
            low_value = midpoint_value

    return (low + high) / 2.0


def _load_first_transaction(
    account_id: int,
) -> dict | None:
    """Load the first broker transaction for an account."""
    with engine.connect() as connection:
        row = connection.execute(
            text(
                """
                SELECT
                    booking_date,
                    transaction_type,
                    amount
                FROM broker_transactions
                WHERE account_id = :account_id
                ORDER BY booking_date, id
                LIMIT 1
                """
            ),
            {"account_id": account_id},
        ).mappings().first()

    return dict(row) if row is not None else None


def _load_first_snapshot_date(
    account_id: int,
    start_date: date,
    end_date: date,
) -> date | None:
    """Load the first official snapshot inside a selected period."""
    with engine.connect() as connection:
        value = connection.execute(
            text(
                """
                SELECT MIN(date)
                FROM broker_snapshots
                WHERE account_id = :account_id
                  AND date >= :start_date
                  AND date <= :end_date
                """
            ),
            {
                "account_id": account_id,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
        ).scalar_one_or_none()

    return _to_date(value) if value is not None else None


def calculate_broker_performance(
    account_id: int,
    start_date: date,
    end_date: date,
) -> dict:
    """
    Calculate cash-flow-aware broker performance for a selected period.

    Money-weighted return is annualized XIRR. If the selected start predates a
    reliable valuation anchor, the period starts at the first usable official
    snapshot. For a complete transaction history beginning with a deposit, the
    account can instead be evaluated from inception with an opening value of
    zero.

    Args:
        account_id: Broker account database ID.
        start_date: Requested inclusive period start.
        end_date: Requested inclusive period end.

    Returns:
        Performance summary.
    """
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date.")

    first_transaction = _load_first_transaction(account_id)
    transaction_start = None
    transaction_history_from_zero = False

    if first_transaction is not None:
        transaction_start = _to_date(first_transaction["booking_date"])
        transaction_history_from_zero = (
            str(first_transaction["transaction_type"] or "").lower() == "deposit"
            and float(first_transaction["amount"] or 0.0) > 0
        )

    start_valuation = value_broker_total_at_date(
        account_id=account_id,
        valuation_date=start_date,
    )

    effective_start = start_date
    start_value = None
    include_start_flows = False
    start_source = None

    if start_valuation is not None and start_valuation["complete"]:
        start_value = float(start_valuation["total_value"])
        start_source = "selected_start"
    elif (
        transaction_history_from_zero
        and transaction_start is not None
        and start_date <= transaction_start <= end_date
    ):
        effective_start = transaction_start
        start_value = 0.0
        include_start_flows = True
        start_source = "transaction_inception"
    else:
        snapshot_date = _load_first_snapshot_date(
            account_id=account_id,
            start_date=start_date,
            end_date=end_date,
        )

        if snapshot_date is not None:
            snapshot_valuation = value_broker_total_at_date(
                account_id=account_id,
                valuation_date=snapshot_date,
            )

            if snapshot_valuation is not None and snapshot_valuation["complete"]:
                effective_start = snapshot_date
                start_value = float(snapshot_valuation["total_value"])
                start_source = "official_snapshot"

    end_valuation = value_broker_total_at_date(
        account_id=account_id,
        valuation_date=end_date,
    )

    if (
        start_value is None
        or end_valuation is None
        or not end_valuation["complete"]
    ):
        return {
            "available": False,
            "requested_start_date": start_date,
            "effective_start_date": effective_start,
            "end_date": end_date,
            "reason": "No complete cash and securities valuation is available for the period.",
        }

    end_value = float(end_valuation["total_value"])
    external_flows = _load_external_cash_flows(
        account_id=account_id,
        start_date=effective_start,
        end_date=end_date,
        include_start=include_start_flows,
    )

    deposits = -sum(value for _, value in external_flows if value < 0)
    withdrawals = sum(value for _, value in external_flows if value > 0)
    net_contributions = deposits - withdrawals
    investment_gain = end_value - start_value - net_contributions

    xirr_flows = []

    if start_value > 0:
        xirr_flows.append((effective_start, -start_value))

    xirr_flows.extend(external_flows)
    xirr_flows.append((end_date, end_value))

    money_weighted_return = _xirr(xirr_flows)

    invested_capital = None

    if transaction_history_from_zero and transaction_start is not None:
        inception_flows = _load_external_cash_flows(
            account_id=account_id,
            start_date=transaction_start,
            end_date=end_date,
            include_start=True,
        )
        inception_deposits = -sum(value for _, value in inception_flows if value < 0)
        inception_withdrawals = sum(value for _, value in inception_flows if value > 0)
        invested_capital = inception_deposits - inception_withdrawals

    return {
        "available": True,
        "requested_start_date": start_date,
        "effective_start_date": effective_start,
        "end_date": end_date,
        "start_source": start_source,
        "start_value": start_value,
        "end_value": end_value,
        "securities_value": float(end_valuation["securities_value"]),
        "cash_value": float(end_valuation["cash_value"]),
        "deposits": float(deposits),
        "withdrawals": float(withdrawals),
        "net_contributions": float(net_contributions),
        "investment_gain": float(investment_gain),
        "invested_capital": (
            float(invested_capital)
            if invested_capital is not None
            else None
        ),
        "money_weighted_return_pct": (
            money_weighted_return * 100.0
            if money_weighted_return is not None
            else None
        ),
    }


def load_current_broker_holdings(
    account_id: int,
    valuation_date: date,
) -> pd.DataFrame:
    """
    Reconstruct and value broker holdings at a requested date.

    Official snapshot quantities are used as an anchor when available. Later
    buy and sell quantities are then applied from the monthly transaction
    ledger. Without a snapshot, transaction-based holdings reconstruction is
    used.

    Args:
        account_id: Broker account database ID.
        valuation_date: Requested holdings date.

    Returns:
        Valued holdings at the requested date.
    """
    with engine.connect() as connection:
        snapshot = connection.execute(
            text(
                """
                SELECT
                    id,
                    date
                FROM broker_snapshots
                WHERE account_id = :account_id
                  AND date <= :valuation_date
                ORDER BY date DESC
                LIMIT 1
                """
            ),
            {
                "account_id": account_id,
                "valuation_date": valuation_date.isoformat(),
            },
        ).mappings().first()

        if snapshot is not None:
            snapshot_date = _to_date(snapshot["date"])

            positions = pd.read_sql(
                text(
                    """
                    SELECT
                        broker_snapshot_positions.instrument_id,
                        instruments.isin,
                        instruments.name,
                        instruments.ticker,
                        broker_snapshot_positions.quantity
                    FROM broker_snapshot_positions
                    JOIN instruments
                        ON broker_snapshot_positions.instrument_id = instruments.id
                    WHERE broker_snapshot_positions.broker_snapshot_id = :snapshot_id
                    """
                ),
                connection,
                params={"snapshot_id": snapshot["id"]},
            )

            later_quantities = pd.read_sql(
                text(
                    """
                    SELECT
                        broker_transactions.instrument_id,
                        SUM(broker_transactions.quantity) AS quantity_change
                    FROM broker_transactions
                    WHERE broker_transactions.account_id = :account_id
                      AND broker_transactions.booking_date > :snapshot_date
                      AND broker_transactions.booking_date <= :valuation_date
                      AND broker_transactions.instrument_id IS NOT NULL
                      AND broker_transactions.quantity IS NOT NULL
                    GROUP BY broker_transactions.instrument_id
                    """
                ),
                connection,
                params={
                    "account_id": account_id,
                    "snapshot_date": snapshot_date.isoformat(),
                    "valuation_date": valuation_date.isoformat(),
                },
            )

            if not later_quantities.empty:
                existing_ids = set(positions["instrument_id"].astype(int))
                new_ids = [
                    int(value)
                    for value in later_quantities["instrument_id"]
                    if int(value) not in existing_ids
                ]

                if new_ids:
                    placeholders = ", ".join(
                        f":instrument_{index}"
                        for index in range(len(new_ids))
                    )
                    params = {
                        f"instrument_{index}": instrument_id
                        for index, instrument_id in enumerate(new_ids)
                    }

                    new_instruments = pd.read_sql(
                        text(
                            f"""
                            SELECT
                                id AS instrument_id,
                                isin,
                                name,
                                ticker
                            FROM instruments
                            WHERE id IN ({placeholders})
                            """
                        ),
                        connection,
                        params=params,
                    )
                    new_instruments["quantity"] = 0.0
                    positions = pd.concat(
                        [positions, new_instruments],
                        ignore_index=True,
                    )

                positions = positions.merge(
                    later_quantities,
                    on="instrument_id",
                    how="left",
                )
                positions["quantity"] = (
                    positions["quantity"].astype(float)
                    + positions["quantity_change"].fillna(0.0).astype(float)
                )
                positions = positions.drop(columns=["quantity_change"])
        else:
            positions = reconstruct_holdings(
                account_id=account_id,
                as_of_date=valuation_date,
                strict=False,
            )

            if positions.empty:
                return pd.DataFrame()

            keep_columns = [
                column
                for column in (
                    "instrument_id",
                    "isin",
                    "name",
                    "ticker",
                    "quantity",
                )
                if column in positions.columns
            ]
            positions = positions[keep_columns].copy()

        if positions.empty:
            return positions

        positions = positions[
            positions["quantity"].notna()
            & (positions["quantity"].astype(float).abs() > 1e-12)
        ].copy()

        valued_rows = []

        for row in positions.itertuples(index=False):
            price = load_cached_price_on_or_before(
                connection=connection,
                instrument_id=int(row.instrument_id),
                target_date=valuation_date,
            )

            latest_price = float(price["price"]) if price is not None else None
            quantity = float(row.quantity)
            market_value = (
                quantity * latest_price
                if latest_price is not None
                else None
            )

            valued_rows.append(
                {
                    "instrument_id": int(row.instrument_id),
                    "isin": getattr(row, "isin", None),
                    "name": getattr(row, "name", None),
                    "ticker": getattr(row, "ticker", None),
                    "quantity": quantity,
                    "latest_price": latest_price,
                    "market_value": market_value,
                    "price_date": (
                        price["price_date"]
                        if price is not None
                        else None
                    ),
                }
            )

    return pd.DataFrame(valued_rows)


def build_broker_overview_history(
    account_ids: list[int],
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """
    Build combined broker-account value history.

    Args:
        account_ids: Broker account database IDs.
        start_date: Inclusive history start.
        end_date: Inclusive history end.

    Returns:
        Combined securities, cash, and total broker values by date.
    """
    histories = []

    for account_id in account_ids:
        history = build_broker_total_value_history(
            account_id=account_id,
            start_date=start_date,
            end_date=end_date,
        )

        if history.empty:
            continue

        current = history[
            [
                "date",
                "securities_value",
                "cash_value",
                "total_value",
                "complete",
            ]
        ].copy()
        current["account_id"] = account_id
        histories.append(current)

    if not histories:
        return pd.DataFrame()

    combined = pd.concat(histories, ignore_index=True)
    combined["cash_value"] = pd.to_numeric(
        combined["cash_value"],
        errors="coerce",
    )

    grouped = (
        combined.groupby("date", as_index=False)
        .agg(
            securities_value=("securities_value", "sum"),
            cash_value=("cash_value", "sum"),
            total_value=("total_value", "sum"),
            account_count=("account_id", "nunique"),
            complete=("complete", "all"),
        )
        .sort_values("date")
        .reset_index(drop=True)
    )

    grouped["complete"] = (
        grouped["complete"]
        & grouped["account_count"].eq(len(account_ids))
    )

    return grouped


def calculate_broker_overview_performance(
    account_ids: list[int],
    start_date: date,
    end_date: date,
) -> dict:
    """
    Calculate money-weighted performance across all broker accounts.

    A common reliable start date is selected across all accounts so transfers
    and contributions are evaluated against one combined portfolio.

    Args:
        account_ids: Broker account database IDs.
        start_date: Requested inclusive period start.
        end_date: Requested inclusive period end.

    Returns:
        Combined broker performance summary.
    """
    if not account_ids:
        return {
            "available": False,
            "reason": "No broker accounts are available.",
        }

    individual = [
        calculate_broker_performance(
            account_id=account_id,
            start_date=start_date,
            end_date=end_date,
        )
        for account_id in account_ids
    ]

    available = [
        result
        for result in individual
        if result.get("available")
    ]

    if len(available) != len(account_ids):
        return {
            "available": False,
            "reason": "Not all broker accounts have a complete performance period.",
        }

    effective_start = max(
        result["effective_start_date"]
        for result in available
    )

    start_values = []
    end_values = []
    securities_values = []
    cash_values = []
    external_flows = []

    for account_id in account_ids:
        start_valuation = value_broker_total_at_date(
            account_id=account_id,
            valuation_date=effective_start,
        )
        end_valuation = value_broker_total_at_date(
            account_id=account_id,
            valuation_date=end_date,
        )

        if (
            start_valuation is None
            or end_valuation is None
            or not start_valuation["complete"]
            or not end_valuation["complete"]
        ):
            return {
                "available": False,
                "reason": "A combined reliable start or end valuation is unavailable.",
            }

        start_values.append(float(start_valuation["total_value"]))
        end_values.append(float(end_valuation["total_value"]))
        securities_values.append(float(end_valuation["securities_value"]))
        cash_values.append(float(end_valuation["cash_value"]))

        external_flows.extend(
            _load_external_cash_flows(
                account_id=account_id,
                start_date=effective_start,
                end_date=end_date,
                include_start=False,
            )
        )

    start_value = sum(start_values)
    end_value = sum(end_values)
    deposits = -sum(value for _, value in external_flows if value < 0)
    withdrawals = sum(value for _, value in external_flows if value > 0)
    net_contributions = deposits - withdrawals
    investment_gain = end_value - start_value - net_contributions

    xirr_flows = [(effective_start, -start_value)]
    xirr_flows.extend(external_flows)
    xirr_flows.append((end_date, end_value))
    money_weighted_return = _xirr(xirr_flows)

    invested_capitals = [
        result.get("invested_capital")
        for result in available
    ]
    invested_capital = (
        sum(float(value) for value in invested_capitals)
        if all(value is not None for value in invested_capitals)
        else None
    )

    return {
        "available": True,
        "requested_start_date": start_date,
        "effective_start_date": effective_start,
        "end_date": end_date,
        "start_value": float(start_value),
        "end_value": float(end_value),
        "securities_value": float(sum(securities_values)),
        "cash_value": float(sum(cash_values)),
        "deposits": float(deposits),
        "withdrawals": float(withdrawals),
        "net_contributions": float(net_contributions),
        "investment_gain": float(investment_gain),
        "invested_capital": (
            float(invested_capital)
            if invested_capital is not None
            else None
        ),
        "money_weighted_return_pct": (
            money_weighted_return * 100.0
            if money_weighted_return is not None
            else None
        ),
    }
