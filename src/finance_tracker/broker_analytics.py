from datetime import date

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.market_data.price_cache import (
    load_cached_price_on_or_before,
)
from finance_tracker.performance_basis import (
    get_performance_basis,
)
from finance_tracker.valuation import (
    build_broker_value_history,
    load_unreconciled_invested_contributions,
    reconstruct_broker_holdings_at_date,
    value_broker_account_at_date,
)


INCOME_TRANSACTION_TYPES = {
    "distribution",
    "dividend",
    "income",
    "interest",
}


def _to_date(
    value: str | date,
) -> date:
    """Convert a database date value to a date."""
    if isinstance(
        value,
        date,
    ):
        return value

    return date.fromisoformat(
        str(value)
    )


def _load_account_key(
    account_id: int,
) -> str:
    """Load an account key by database ID."""
    with engine.connect() as connection:
        value = connection.execute(
            text(
                """
                SELECT key
                FROM accounts
                WHERE id = :account_id
                """
            ),
            {
                "account_id": account_id,
            },
        ).scalar_one()

    return str(
        value
    )


def load_latest_broker_data_date(
    account_id: int,
    requested_end: date,
) -> date | None:
    """
    Return the newest known broker state date.

    Both transactions and snapshots are considered. The returned date never
    exceeds the requested dashboard end date.

    Args:
        account_id: Broker account ID.
        requested_end: Requested dashboard end date.

    Returns:
        Latest available broker date.
    """
    with engine.connect() as connection:
        transaction_date = connection.execute(
            text(
                """
                SELECT MAX(booking_date)
                FROM broker_transactions
                WHERE account_id = :account_id
                  AND booking_date <= :requested_end
                """
            ),
            {
                "account_id": account_id,
                "requested_end": requested_end.isoformat(),
            },
        ).scalar_one_or_none()

        snapshot_date = connection.execute(
            text(
                """
                SELECT MAX(date)
                FROM broker_snapshots
                WHERE account_id = :account_id
                  AND date <= :requested_end
                """
            ),
            {
                "account_id": account_id,
                "requested_end": requested_end.isoformat(),
            },
        ).scalar_one_or_none()

    candidates = [
        _to_date(
            value
        )
        for value in (
            transaction_date,
            snapshot_date,
        )
        if value is not None
    ]

    if not candidates:
        return None

    return max(
        candidates
    )


def build_broker_income_cost_history(
    transactions: pd.DataFrame,
) -> pd.DataFrame:
    """
    Aggregate broker income, fees and taxes by month.

    Args:
        transactions: Broker transactions.

    Returns:
        Monthly income/cost DataFrame.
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

    data["booking_date"] = pd.to_datetime(
        data["booking_date"]
    )

    data["transaction_type"] = (
        data["transaction_type"]
        .fillna("")
        .str.lower()
    )

    data["transaction_subtype"] = (
        data["transaction_subtype"]
        .fillna("")
        .str.lower()
    )

    data["amount"] = pd.to_numeric(
        data["amount"],
        errors="coerce",
    ).fillna(
        0.0
    )

    fee_values = pd.to_numeric(
        data.get(
            "fees",
            pd.Series(
                index=data.index,
                dtype=float,
            ),
        ),
        errors="coerce",
    ).fillna(
        0.0
    )

    data["income_value"] = 0.0
    data["fee_value"] = 0.0
    data["tax_value"] = 0.0

    income_mask = data[
        "transaction_type"
    ].isin(
        INCOME_TRANSACTION_TYPES
    )

    data.loc[
        income_mask,
        "income_value",
    ] = data.loc[
        income_mask,
        "amount",
    ]

    explicit_fee_mask = fee_values.ne(
        0.0
    )

    data.loc[
        explicit_fee_mask,
        "fee_value",
    ] = -fee_values.loc[
        explicit_fee_mask
    ].abs()

    standalone_fee_mask = (
        data["transaction_type"].eq(
            "fee"
        )
        & ~explicit_fee_mask
    )

    data.loc[
        standalone_fee_mask,
        "fee_value",
    ] = data.loc[
        standalone_fee_mask,
        "amount",
    ]

    tax_mask = (
        data["transaction_type"].eq(
            "tax"
        )
        | data["transaction_subtype"].str.contains(
            "tax",
            na=False,
        )
    )

    data.loc[
        tax_mask,
        "tax_value",
    ] = data.loc[
        tax_mask,
        "amount",
    ]

    data["month"] = data[
        "booking_date"
    ].dt.to_period(
        "M"
    )

    monthly = (
        data.groupby(
            "month",
            as_index=False,
        )[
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

    monthly["date"] = monthly[
        "month"
    ].dt.to_timestamp()

    return monthly[
        [
            "date",
            "income",
            "fees",
            "taxes",
            "net_income",
        ]
    ].reset_index(
        drop=True
    )


def _load_cash_anchor(
    account_id: int,
    target_date: date,
) -> dict | None:
    """
    Load the latest reliable cash anchor.

    Args:
        account_id: Broker account ID.
        target_date: Requested valuation date.

    Returns:
        Cash-anchor metadata.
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
                "anchor_date": _to_date(
                    snapshot["date"]
                ),
                "cash_value": float(
                    snapshot["cash_value"]
                    or 0.0
                ),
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
            {
                "account_id": account_id,
            },
        ).mappings().first()

    if first_transaction is None:
        return None

    first_date = _to_date(
        first_transaction["booking_date"]
    )

    first_type = str(
        first_transaction["transaction_type"]
        or ""
    ).lower()

    first_amount = float(
        first_transaction["amount"]
        or 0.0
    )

    if first_date > target_date:
        return None

    if (
        first_type != "deposit"
        or first_amount <= 0
    ):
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
        account_id: Broker account ID.
        target_date: Valuation date.

    Returns:
        Cash reconstruction.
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

    comparison = (
        ">="
        if anchor["include_anchor_date"]
        else ">"
    )

    query = text(
        f"""
        SELECT COALESCE(
            SUM(amount),
            0.0
        )
        FROM broker_transactions
        WHERE account_id = :account_id
          AND booking_date {comparison} :anchor_date
          AND booking_date <= :target_date
          AND (
              transaction_subtype IS NULL
              OR transaction_subtype != 'external_flow_only'
          )
        """
    )

    with engine.connect() as connection:
        cash_movement = float(
            connection.execute(
                query,
                {
                    "account_id": account_id,
                    "anchor_date": (
                        anchor["anchor_date"].isoformat()
                    ),
                    "target_date": target_date.isoformat(),
                },
            ).scalar_one()
        )

    return {
        "date": target_date,
        "cash_value": (
            float(
                anchor["cash_value"]
            )
            + cash_movement
        ),
        "complete": True,
        "source": anchor["source"],
        "anchor_date": anchor["anchor_date"],
    }


def _load_unreconciled_invested_contributions(
    account_id: int,
    valuation_date: date,
) -> float:
    """Return retirement contribution bridge value."""
    return load_unreconciled_invested_contributions(
        account_id=account_id,
        valuation_date=valuation_date,
    )


def value_broker_total_at_date(
    account_id: int,
    valuation_date: date,
) -> dict | None:
    """
    Value broker securities and cash at a historical date.

    Partial securities valuation is retained rather than discarded.

    Args:
        account_id: Broker account ID.
        valuation_date: Requested valuation date.

    Returns:
        Total account valuation.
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

    securities_value = float(
        securities["market_value"]
    )

    cash_value = cash["cash_value"]

    unreconciled_contributions = (
        _load_unreconciled_invested_contributions(
            account_id=account_id,
            valuation_date=valuation_date,
        )
    )

    securities_value += unreconciled_contributions

    total_value = (
        securities_value
        + float(
            cash_value
        )
        if cash_value is not None
        else securities_value
    )

    securities_complete = bool(
        securities.get(
            "complete",
            False,
        )
    )

    cash_complete = bool(
        cash["complete"]
    )

    missing_prices = int(
        securities.get(
            "missing_prices",
            0,
        )
        or 0
    )

    position_count = int(
        securities.get(
            "position_count",
            0,
        )
        or 0
    )

    valued_positions = int(
        securities.get(
            "valued_positions",
            position_count - missing_prices,
        )
        or 0
    )

    complete = bool(
        securities_complete
        and cash_complete
        and unreconciled_contributions == 0
    )

    return {
        **securities,
        "securities_value": securities_value,
        "cash_value": cash_value,
        "total_value": total_value,
        "unreconciled_contributions": (
            unreconciled_contributions
        ),
        "cash_complete": cash_complete,
        "cash_source": cash["source"],
        "cash_anchor_date": cash["anchor_date"],
        "position_count": position_count,
        "valued_positions": valued_positions,
        "missing_prices": missing_prices,
        "complete": complete,
    }


def build_broker_total_value_history(
    account_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> pd.DataFrame:
    """
    Build broker history including reconstructed cash.

    Args:
        account_id: Broker account ID.
        start_date: Optional start.
        end_date: Optional end.

    Returns:
        Historical account valuations.
    """
    history = build_broker_value_history(
        account_id=account_id,
        start_date=start_date,
        end_date=end_date,
    )

    if history.empty:
        return history

    rows = []

    for row in history.to_dict(
        "records"
    ):
        valuation_date = pd.Timestamp(
            row["date"]
        ).date()

        cash = reconstruct_broker_cash(
            account_id=account_id,
            target_date=valuation_date,
        )

        securities_value = float(
            row["market_value"]
        )

        cash_value = cash["cash_value"]

        unreconciled_contributions = (
            _load_unreconciled_invested_contributions(
                account_id=account_id,
                valuation_date=valuation_date,
            )
        )

        securities_value += unreconciled_contributions

        total_value = (
            securities_value
            + float(
                cash_value
            )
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
                "unreconciled_contributions": (
                    unreconciled_contributions
                ),
                "cash_complete": bool(
                    cash["complete"]
                ),
                "cash_source": cash["source"],
                "complete": bool(
                    row["complete"]
                    and cash["complete"]
                    and unreconciled_contributions == 0
                ),
            }
        )

    return (
        pd.DataFrame(
            rows
        )
        .sort_values(
            "date"
        )
        .reset_index(
            drop=True
        )
    )


def _load_external_cash_flows(
    account_id: int,
    start_date: date,
    end_date: date,
    include_start: bool,
) -> list[tuple[date, float]]:
    """
    Load true investor cash flows.

    Internal transfers are excluded.

    Args:
        account_id: Broker account ID.
        start_date: Start date.
        end_date: End date.
        include_start: Include flows on start date.

    Returns:
        XIRR-sign cash flows.
    """
    comparison = (
        ">="
        if include_start
        else ">"
    )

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
          AND transaction_type IN (
              'deposit',
              'withdrawal'
          )
          AND COALESCE(
              transaction_subtype,
              ''
          ) != 'internal_transfer_candidate'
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
        transaction_type = str(
            row["transaction_type"]
            or ""
        ).lower()

        amount = abs(
            float(
                row["amount"]
                or 0.0
            )
        )

        if transaction_type == "deposit":
            investor_cash_flow = -amount

        else:
            investor_cash_flow = amount

        cash_flows.append(
            (
                _to_date(
                    row["booking_date"]
                ),
                investor_cash_flow,
            )
        )

    return cash_flows


def _sum_external_contributions(
    account_id: int,
    start_date: date,
    end_date: date,
    include_start: bool,
) -> tuple[float, float, float]:
    """
    Return deposits, withdrawals and net contributions.

    Args:
        account_id: Broker account ID.
        start_date: Flow start.
        end_date: Flow end.
        include_start: Include start-date transactions.

    Returns:
        Deposits, withdrawals and net contribution.
    """
    flows = _load_external_cash_flows(
        account_id=account_id,
        start_date=start_date,
        end_date=end_date,
        include_start=include_start,
    )

    deposits = -sum(
        value
        for _, value in flows
        if value < 0
    )

    withdrawals = sum(
        value
        for _, value in flows
        if value > 0
    )

    net_contributions = (
        deposits
        - withdrawals
    )

    return (
        float(
            deposits
        ),
        float(
            withdrawals
        ),
        float(
            net_contributions
        ),
    )


def _xnpv(
    rate: float,
    cash_flows: list[
        tuple[date, float]
    ],
) -> float:
    """Calculate XNPV."""
    first_date = cash_flows[
        0
    ][0]

    return sum(
        value
        / (
            1.0
            + rate
        )
        ** (
            (
                flow_date
                - first_date
            ).days
            / 365.0
        )
        for flow_date, value
        in cash_flows
    )


def _xirr(
    cash_flows: list[
        tuple[date, float]
    ],
) -> float | None:
    """Calculate annualized XIRR by bisection."""
    if not cash_flows:
        return None

    values = [
        value
        for _, value
        in cash_flows
    ]

    if (
        not any(
            value < 0
            for value in values
        )
        or not any(
            value > 0
            for value in values
        )
    ):
        return None

    low = -0.9999
    high = 1.0

    low_value = _xnpv(
        low,
        cash_flows,
    )

    high_value = _xnpv(
        high,
        cash_flows,
    )

    while (
        low_value
        * high_value
        > 0
        and high < 1_000_000
    ):
        high *= 2.0

        high_value = _xnpv(
            high,
            cash_flows,
        )

    if (
        low_value
        * high_value
        > 0
    ):
        return None

    for _ in range(
        200
    ):
        midpoint = (
            low
            + high
        ) / 2.0

        midpoint_value = _xnpv(
            midpoint,
            cash_flows,
        )

        if abs(
            midpoint_value
        ) < 1e-8:
            return midpoint

        if (
            low_value
            * midpoint_value
            <= 0
        ):
            high = midpoint
            high_value = midpoint_value

        else:
            low = midpoint
            low_value = midpoint_value

    return (
        low
        + high
    ) / 2.0


def _load_first_snapshot_date(
    account_id: int,
    start_date: date,
    end_date: date,
) -> date | None:
    """Load first snapshot inside a selected period."""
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

    if value is None:
        return None

    return _to_date(
        value
    )


def _select_performance_anchor(
    account_id: int,
    start_date: date,
    end_date: date,
    configured_basis: dict | None,
) -> tuple[
    date,
    float | None,
    str | None,
]:
    """
    Select a usable valuation anchor.

    Args:
        account_id: Broker account ID.
        start_date: Requested start.
        end_date: Requested end.
        configured_basis: Optional configured basis.

    Returns:
        Effective date, opening portfolio value and source.
    """
    start_valuation = value_broker_total_at_date(
        account_id=account_id,
        valuation_date=start_date,
    )

    if start_valuation is not None:
        return (
            start_date,
            float(
                start_valuation["total_value"]
            ),
            (
                "selected_start"
                if start_valuation["complete"]
                else "selected_start_partial"
            ),
        )

    if (
        configured_basis is not None
        and start_date
        <= configured_basis["date"]
        <= end_date
    ):
        return (
            configured_basis["date"],
            float(
                configured_basis[
                    "opening_portfolio_value"
                ]
            ),
            "configured_basis",
        )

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

        if snapshot_valuation is not None:
            return (
                snapshot_date,
                float(
                    snapshot_valuation["total_value"]
                ),
                (
                    "official_snapshot"
                    if snapshot_valuation["complete"]
                    else "official_snapshot_partial"
                ),
            )

    return (
        start_date,
        None,
        None,
    )


def _calculate_invested_capital(
    account_id: int,
    account_key: str,
    end_date: date,
    effective_start: date,
    start_value: float,
) -> tuple[
    float,
    str,
]:
    """
    Calculate an invested-capital basis.

    A configured historical capital basis takes priority. Otherwise the
    selected reliable valuation anchor is treated as the period capital basis.

    Args:
        account_id: Broker account ID.
        account_key: Account key.
        end_date: Performance end.
        effective_start: Performance start.
        start_value: Opening portfolio value.

    Returns:
        Invested capital and scope.
    """
    configured_basis = get_performance_basis(
        account_key
    )

    if (
        configured_basis is not None
        and configured_basis["date"] <= end_date
    ):
        (
            _,
            _,
            net_contributions,
        ) = _sum_external_contributions(
            account_id=account_id,
            start_date=configured_basis["date"],
            end_date=end_date,
            include_start=False,
        )

        invested_capital = (
            float(
                configured_basis[
                    "opening_invested_capital"
                ]
            )
            + net_contributions
        )

        return (
            float(
                invested_capital
            ),
            "known_historical_basis",
        )

    (
        _,
        _,
        period_net_contributions,
    ) = _sum_external_contributions(
        account_id=account_id,
        start_date=effective_start,
        end_date=end_date,
        include_start=False,
    )

    invested_capital = (
        start_value
        + period_net_contributions
    )

    return (
        float(
            invested_capital
        ),
        "performance_period",
    )


def calculate_broker_performance(
    account_id: int,
    start_date: date,
    end_date: date,
) -> dict:
    """
    Calculate broker performance from a reliable valuation anchor.

    Invested capital is calculated independently of current market-price
    completeness. Gain/loss and MWR are calculated whenever an opening and
    closing portfolio value exist, but are flagged as partial when price
    coverage is incomplete.

    Args:
        account_id: Broker account ID.
        start_date: Requested start date.
        end_date: Requested end date.

    Returns:
        Performance summary.
    """
    if start_date > end_date:
        raise ValueError(
            "start_date must not be after end_date."
        )

    account_key = _load_account_key(
        account_id
    )

    configured_basis = get_performance_basis(
        account_key
    )

    (
        effective_start,
        start_value,
        start_source,
    ) = _select_performance_anchor(
        account_id=account_id,
        start_date=start_date,
        end_date=end_date,
        configured_basis=configured_basis,
    )

    end_valuation = value_broker_total_at_date(
        account_id=account_id,
        valuation_date=end_date,
    )

    if start_value is None:
        return {
            "available": False,
            "capital_available": False,
            "requested_start_date": start_date,
            "effective_start_date": effective_start,
            "end_date": end_date,
            "reason": (
                "No opening valuation anchor is available "
                "for the selected period."
            ),
        }

    invested_capital, capital_scope = (
        _calculate_invested_capital(
            account_id=account_id,
            account_key=account_key,
            end_date=end_date,
            effective_start=effective_start,
            start_value=start_value,
        )
    )

    (
        deposits,
        withdrawals,
        net_contributions,
    ) = _sum_external_contributions(
        account_id=account_id,
        start_date=effective_start,
        end_date=end_date,
        include_start=False,
    )

    base_result = {
        "capital_available": True,
        "requested_start_date": start_date,
        "effective_start_date": effective_start,
        "end_date": end_date,
        "start_source": start_source,
        "start_value": float(
            start_value
        ),
        "deposits": deposits,
        "withdrawals": withdrawals,
        "net_contributions": net_contributions,
        "invested_capital": invested_capital,
        "invested_capital_scope": capital_scope,
    }

    if end_valuation is None:
        return {
            **base_result,
            "available": False,
            "complete": False,
            "reason": (
                "Invested capital is available, but no closing "
                "portfolio valuation exists."
            ),
        }

    end_value = float(
        end_valuation["total_value"]
    )

    end_complete = bool(
        end_valuation.get(
            "complete",
            False,
        )
    )

    start_valuation = value_broker_total_at_date(
        account_id=account_id,
        valuation_date=effective_start,
    )

    start_complete = bool(
        (
            start_valuation is not None
            and start_valuation.get(
                "complete",
                False,
            )
        )
        or start_source == "configured_basis"
    )

    performance_complete = bool(
        start_complete
        and end_complete
    )

    period_investment_gain = (
        end_value
        - start_value
        - net_contributions
    )

    gain_loss = (
        end_value
        - invested_capital
    )

    simple_return = (
        gain_loss
        / invested_capital
        * 100.0
        if invested_capital != 0
        else None
    )

    external_flows = _load_external_cash_flows(
        account_id=account_id,
        start_date=effective_start,
        end_date=end_date,
        include_start=False,
    )

    xirr_flows = [
        (
            effective_start,
            -start_value,
        )
    ]

    xirr_flows.extend(
        external_flows
    )

    xirr_flows.append(
        (
            end_date,
            end_value,
        )
    )

    money_weighted_return = _xirr(
        xirr_flows
    )

    return {
        **base_result,
        "available": True,
        "complete": performance_complete,
        "end_value": end_value,
        "securities_value": float(
            end_valuation["securities_value"]
        ),
        "cash_value": (
            float(
                end_valuation["cash_value"]
            )
            if end_valuation["cash_value"] is not None
            else None
        ),
        "position_count": int(
            end_valuation.get(
                "position_count",
                0,
            )
            or 0
        ),
        "valued_positions": int(
            end_valuation.get(
                "valued_positions",
                0,
            )
            or 0
        ),
        "missing_prices": int(
            end_valuation.get(
                "missing_prices",
                0,
            )
            or 0
        ),
        "investment_gain": float(
            period_investment_gain
        ),
        "gain_loss": float(
            gain_loss
        ),
        "simple_return_pct": (
            float(
                simple_return
            )
            if simple_return is not None
            else None
        ),
        "money_weighted_return_pct": (
            money_weighted_return
            * 100.0
            if money_weighted_return is not None
            else None
        ),
    }


def load_current_broker_holdings(
    account_id: int,
    valuation_date: date,
) -> pd.DataFrame:
    """
    Reconstruct and value holdings at a requested date.

    Args:
        account_id: Broker account ID.
        valuation_date: Valuation date.

    Returns:
        Valued holdings.
    """
    positions = reconstruct_broker_holdings_at_date(
        account_id=account_id,
        valuation_date=valuation_date,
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
            "history_complete",
        )
        if column in positions.columns
    ]

    positions = positions[
        keep_columns
    ].copy()

    positions = positions[
        positions["quantity"].notna()
        & (
            positions["quantity"]
            .astype(float)
            .abs()
            > 1e-12
        )
    ].copy()

    if positions.empty:
        return pd.DataFrame()

    valued_rows = []

    with engine.connect() as connection:
        for row in positions.itertuples(
            index=False
        ):
            price = load_cached_price_on_or_before(
                connection=connection,
                instrument_id=int(
                    row.instrument_id
                ),
                target_date=valuation_date,
            )

            latest_price = (
                float(
                    price["price"]
                )
                if price is not None
                else None
            )

            quantity = float(
                row.quantity
            )

            market_value = (
                quantity
                * latest_price
                if latest_price is not None
                else None
            )

            valued_rows.append(
                {
                    "instrument_id": int(
                        row.instrument_id
                    ),
                    "isin": getattr(
                        row,
                        "isin",
                        None,
                    ),
                    "name": getattr(
                        row,
                        "name",
                        None,
                    ),
                    "ticker": getattr(
                        row,
                        "ticker",
                        None,
                    ),
                    "quantity": quantity,
                    "latest_price": latest_price,
                    "market_value": market_value,
                    "price_date": (
                        price["price_date"]
                        if price is not None
                        else None
                    ),
                    "history_complete": bool(
                        getattr(
                            row,
                            "history_complete",
                            False,
                        )
                    ),
                }
            )

    return pd.DataFrame(
        valued_rows
    )


def build_broker_overview_history(
    account_ids: list[int],
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """Build combined broker-account value history."""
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

        histories.append(
            current
        )

    if not histories:
        return pd.DataFrame()

    combined = pd.concat(
        histories,
        ignore_index=True,
    )

    combined["date"] = pd.to_datetime(
        combined["date"]
    ).dt.date

    grouped = (
        combined.groupby(
            "date",
            as_index=False,
        )
        .agg(
            securities_value=(
                "securities_value",
                "sum",
            ),
            cash_value=(
                "cash_value",
                "sum",
            ),
            total_value=(
                "total_value",
                "sum",
            ),
            account_count=(
                "account_id",
                "nunique",
            ),
            complete=(
                "complete",
                "all",
            ),
        )
        .sort_values(
            "date"
        )
        .reset_index(
            drop=True
        )
    )

    grouped["complete"] = (
        grouped["complete"]
        & grouped["account_count"].eq(
            len(
                account_ids
            )
        )
    )

    return grouped


def calculate_broker_overview_performance(
    account_ids: list[int],
    start_date: date,
    end_date: date,
) -> dict:
    """
    Calculate combined performance across all broker accounts.

    A common performance start is selected across all accounts. Partial
    valuations are retained so incomplete market-price coverage does not
    suppress otherwise usable portfolio performance.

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
            "capital_available": False,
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

    capital_available = all(
        result.get(
            "capital_available",
            False,
        )
        for result in individual
    )

    performance_available = all(
        result.get(
            "available",
            False,
        )
        for result in individual
    )

    invested_capital = None

    if capital_available:
        invested_capital = sum(
            float(
                result["invested_capital"]
            )
            for result in individual
        )

    if not performance_available:
        return {
            "available": False,
            "capital_available": capital_available,
            "invested_capital": invested_capital,
            "reason": (
                "Not all broker accounts have a usable "
                "closing portfolio valuation."
            ),
        }

    effective_start = max(
        result["effective_start_date"]
        for result in individual
    )

    start_values = []
    end_values = []
    securities_values = []
    cash_values = []
    external_flows = []
    complete = True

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
        ):
            return {
                "available": False,
                "capital_available": capital_available,
                "invested_capital": invested_capital,
                "reason": (
                    "A combined opening or closing "
                    "portfolio valuation is unavailable."
                ),
            }

        start_values.append(
            float(
                start_valuation["total_value"]
            )
        )

        end_values.append(
            float(
                end_valuation["total_value"]
            )
        )

        securities_values.append(
            float(
                end_valuation["securities_value"]
            )
        )

        cash_values.append(
            float(
                end_valuation["cash_value"]
                or 0.0
            )
        )

        complete = bool(
            complete
            and start_valuation.get(
                "complete",
                False,
            )
            and end_valuation.get(
                "complete",
                False,
            )
        )

        external_flows.extend(
            _load_external_cash_flows(
                account_id=account_id,
                start_date=effective_start,
                end_date=end_date,
                include_start=False,
            )
        )

    start_value = sum(
        start_values
    )

    end_value = sum(
        end_values
    )

    deposits = -sum(
        value
        for _, value in external_flows
        if value < 0
    )

    withdrawals = sum(
        value
        for _, value in external_flows
        if value > 0
    )

    net_contributions = (
        deposits
        - withdrawals
    )

    investment_gain = (
        end_value
        - start_value
        - net_contributions
    )

    gain_loss = (
        end_value
        - invested_capital
        if invested_capital is not None
        else None
    )

    simple_return = (
        gain_loss
        / invested_capital
        * 100.0
        if (
            gain_loss is not None
            and invested_capital
        )
        else None
    )

    xirr_flows = [
        (
            effective_start,
            -start_value,
        )
    ]

    xirr_flows.extend(
        external_flows
    )

    xirr_flows.append(
        (
            end_date,
            end_value,
        )
    )

    money_weighted_return = _xirr(
        xirr_flows
    )

    return {
        "available": True,
        "capital_available": capital_available,
        "complete": complete,
        "requested_start_date": start_date,
        "effective_start_date": effective_start,
        "end_date": end_date,
        "start_value": float(
            start_value
        ),
        "end_value": float(
            end_value
        ),
        "securities_value": float(
            sum(
                securities_values
            )
        ),
        "cash_value": float(
            sum(
                cash_values
            )
        ),
        "deposits": float(
            deposits
        ),
        "withdrawals": float(
            withdrawals
        ),
        "net_contributions": float(
            net_contributions
        ),
        "investment_gain": float(
            investment_gain
        ),
        "gain_loss": (
            float(
                gain_loss
            )
            if gain_loss is not None
            else None
        ),
        "invested_capital": (
            float(
                invested_capital
            )
            if invested_capital is not None
            else None
        ),
        "simple_return_pct": (
            float(
                simple_return
            )
            if simple_return is not None
            else None
        ),
        "money_weighted_return_pct": (
            money_weighted_return
            * 100.0
            if money_weighted_return is not None
            else None
        ),
    }