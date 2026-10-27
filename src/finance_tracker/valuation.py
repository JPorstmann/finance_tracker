from datetime import date

import pandas as pd
from sqlalchemy import text

from finance_tracker.corporate_actions import apply_quantity_corporate_actions
from finance_tracker.db import engine
from finance_tracker.holdings import reconstruct_holdings
from finance_tracker.market_data.price_cache import load_cached_price_on_or_before

MAX_ESTIMATED_BUY_PRICE_AGE_DAYS = 14


def _load_first_broker_transaction_date(
    account_id: int,
) -> date | None:
    """
    Load the earliest known transaction date for a broker account.

    Args:
        account_id: Broker account database ID.

    Returns:
        Earliest broker transaction date or None.
    """
    with engine.connect() as connection:
        value = connection.execute(
            text(
                """
                SELECT MIN(booking_date)
                FROM broker_transactions
                WHERE account_id = :account_id
                """
            ),
            {
                "account_id": account_id,
            },
        ).scalar_one_or_none()

    if value is None:
        return None

    return date.fromisoformat(str(value))


def _load_first_broker_snapshot_date(
    account_id: int,
) -> date | None:
    """Load the earliest broker snapshot date for an account."""
    with engine.connect() as connection:
        value = connection.execute(
            text(
                """
                SELECT MIN(date)
                FROM broker_snapshots
                WHERE account_id = :account_id
                """
            ),
            {"account_id": account_id},
        ).scalar_one_or_none()

    if value is None:
        return None

    return date.fromisoformat(str(value))


def _load_latest_cached_price(
    instrument_id: int,
) -> dict | None:
    """Load the latest cached price from the configured provider."""
    with engine.connect() as connection:
        row = connection.execute(
            text(
                """
                SELECT
                    security_prices.price_date,
                    security_prices.price,
                    security_prices.currency,
                    security_prices.source
                FROM security_prices
                JOIN instruments
                    ON instruments.id = security_prices.instrument_id
                WHERE security_prices.instrument_id = :instrument_id
                  AND security_prices.source = COALESCE(
                      instruments.price_provider,
                      'yahoo'
                  )
                ORDER BY security_prices.price_date DESC
                LIMIT 1
                """
            ),
            {"instrument_id": instrument_id},
        ).mappings().first()

    if row is None:
        return None

    return {
        "price_date": date.fromisoformat(str(row["price_date"])),
        "price": float(row["price"]),
        "currency": row["currency"],
        "source": row["source"],
    }


def _load_estimated_contribution_buys(
    account_id: int,
    snapshot_date: date,
    snapshot_positions: pd.DataFrame,
    valuation_date: date,
) -> tuple[dict[int, float], float]:
    """
    Estimate purchased fund quantities from retirement contributions.

    Contributions are allocated using the latest exact snapshot allocation.
    A contribution is reconstructed only if every allocation component has a
    cached price no more than 14 days old on the contribution date.

    Args:
        account_id: Broker account database ID.
        snapshot_date: Latest exact snapshot date.
        snapshot_positions: Positions from the exact snapshot.
        valuation_date: Requested valuation date.

    Returns:
        Estimated quantities by instrument ID and unreconstructed contribution value.
    """
    if snapshot_positions.empty:
        return {}, 0.0

    positions = snapshot_positions.copy()

    if "market_value" not in positions.columns:
        return {}, 0.0

    positions["market_value"] = pd.to_numeric(
        positions["market_value"],
        errors="coerce",
    )

    positions = positions[
        positions["market_value"].notna()
        & (positions["market_value"] > 0)
    ].copy()

    if positions.empty:
        return {}, 0.0

    total_snapshot_value = float(
        positions["market_value"].sum()
    )

    positions["allocation"] = (
        positions["market_value"]
        / total_snapshot_value
    )

    with engine.connect() as connection:
        contributions = connection.execute(
            text(
                """
                SELECT
                    booking_date,
                    amount
                FROM broker_transactions
                WHERE account_id = :account_id
                  AND booking_date > :snapshot_date
                  AND booking_date <= :valuation_date
                  AND transaction_type = 'deposit'
                  AND transaction_subtype = 'external_flow_only'
                ORDER BY booking_date, id
                """
            ),
            {
                "account_id": account_id,
                "snapshot_date": snapshot_date.isoformat(),
                "valuation_date": valuation_date.isoformat(),
            },
        ).mappings().all()

        estimated_quantities: dict[int, float] = {}
        unreconstructed_value = 0.0

        for contribution in contributions:
            contribution_date = date.fromisoformat(
                str(contribution["booking_date"])
            )

            contribution_amount = float(
                contribution["amount"]
            )

            estimated_buys = []
            usable = True

            for position in positions.itertuples(index=False):
                instrument_id = int(position.instrument_id)

                price = load_cached_price_on_or_before(
                    connection=connection,
                    instrument_id=instrument_id,
                    target_date=contribution_date,
                )

                if price is None:
                    usable = False
                    break

                price_age = (
                    contribution_date
                    - price["price_date"]
                ).days

                if (
                    price_age < 0
                    or price_age > MAX_ESTIMATED_BUY_PRICE_AGE_DAYS
                ):
                    usable = False
                    break

                allocated_amount = (
                    contribution_amount
                    * float(position.allocation)
                )

                price_value = float(price["price"])

                if price_value <= 0:
                    usable = False
                    break

                estimated_quantity = allocated_amount / price_value

                estimated_buys.append(
                    (
                        instrument_id,
                        estimated_quantity,
                    )
                )

            if not usable:
                unreconstructed_value += contribution_amount
                continue

            for instrument_id, quantity in estimated_buys:
                estimated_quantities[instrument_id] = (
                    estimated_quantities.get(
                        instrument_id,
                        0.0,
                    )
                    + quantity
                )

    return estimated_quantities, unreconstructed_value


def value_broker_account(
    account_id: int,
) -> tuple[pd.DataFrame, dict]:
    """
    Value the current holdings of a broker account.

    Current holdings are reconstructed from broker transactions and valued
    using the latest cached prices from each instrument's configured provider.

    Args:
        account_id: Broker account database ID.

    Returns:
        Valued holdings and account-level valuation summary.

    Raises:
        RuntimeError: If a required market price is unavailable.
    """
    holdings = reconstruct_holdings(
        account_id=account_id,
        strict=False,
    )

    if holdings.empty:
        return holdings, {
            "cost_basis": 0.0,
            "market_value": 0.0,
            "unrealized_gain": 0.0,
            "unrealized_gain_pct": 0.0,
        }

    valued_rows = []

    for holding in holdings.itertuples(index=False):
        price = _load_latest_cached_price(
            instrument_id=int(holding.instrument_id),
        )

        if price is None:
            raise RuntimeError(
                f"No cached market price available for {holding.name} "
                f"({holding.isin})."
            )

        quantity = float(holding.quantity)
        cost_basis = float(holding.cost_basis)
        latest_price = float(price["price"])

        market_value = quantity * latest_price
        unrealized_gain = market_value - cost_basis

        unrealized_gain_pct = (
            unrealized_gain / cost_basis * 100
            if cost_basis
            else 0.0
        )

        valued_rows.append(
            {
                "instrument_id": int(holding.instrument_id),
                "isin": holding.isin,
                "name": holding.name,
                "quantity": quantity,
                "cost_basis": cost_basis,
                "average_cost": float(holding.average_cost),
                "latest_price": latest_price,
                "price_date": price["price_date"],
                "market_value": market_value,
                "unrealized_gain": unrealized_gain,
                "unrealized_gain_pct": unrealized_gain_pct,
                "history_complete": bool(holding.history_complete),
            }
        )

    valued_holdings = pd.DataFrame(valued_rows)

    total_cost_basis = float(valued_holdings["cost_basis"].sum())
    total_market_value = float(valued_holdings["market_value"].sum())
    total_unrealized_gain = total_market_value - total_cost_basis

    total_unrealized_gain_pct = (
        total_unrealized_gain / total_cost_basis * 100
        if total_cost_basis
        else 0.0
    )

    summary = {
        "cost_basis": total_cost_basis,
        "market_value": total_market_value,
        "unrealized_gain": total_unrealized_gain,
        "unrealized_gain_pct": total_unrealized_gain_pct,
    }

    return valued_holdings, summary


def value_broker_account_at_date(
    account_id: int,
    valuation_date: date,
) -> dict | None:
    """
    Value broker holdings at a historical date.

    Official snapshot values are used exactly on snapshot dates. For later
    dates, official snapshot quantities are used as reconstruction anchors.
    Without an available snapshot, holdings are reconstructed from transactions.

    Args:
        account_id: Broker account database ID.
        valuation_date: Historical valuation date.

    Returns:
        Historical valuation summary or None if no holdings can be valued.
    """
    snapshot_anchor = _load_snapshot_anchor(
        account_id=account_id,
        valuation_date=valuation_date,
    )

    if snapshot_anchor is not None:
        (
            snapshot_date,
            official_securities_value,
            snapshot_positions,
        ) = snapshot_anchor

        if valuation_date == snapshot_date:
            position_count = len(snapshot_positions)

            return {
                "date": valuation_date,
                "market_value": official_securities_value,
                "position_count": position_count,
                "valued_positions": position_count,
                "missing_prices": 0,
                "incomplete_histories": 0,
                "complete": True,
                "source": "official_snapshot",
            }

        holdings = _reconstruct_holdings_from_snapshot(
            account_id=account_id,
            snapshot_date=snapshot_date,
            snapshot_positions=snapshot_positions,
            valuation_date=valuation_date,
        )

        valuation_source = "snapshot_anchored"

    else:
        holdings = reconstruct_holdings(
            account_id=account_id,
            as_of_date=valuation_date,
            strict=False,
        )

        valuation_source = "transactions"

    if holdings.empty:
        return None

    holdings = holdings[
        holdings["quantity"].notna()
        & (holdings["quantity"] > 0)
    ].copy()

    if holdings.empty:
        return None

    market_value = 0.0
    valued_positions = 0
    missing_prices = 0
    incomplete_histories = 0

    with engine.connect() as connection:
        for holding in holdings.itertuples(index=False):
            history_complete = getattr(
                holding,
                "history_complete",
                False,
            )

            if not bool(history_complete):
                incomplete_histories += 1

            price = load_cached_price_on_or_before(
                connection=connection,
                instrument_id=int(holding.instrument_id),
                target_date=valuation_date,
            )

            if price is None:
                missing_prices += 1
                continue

            quantity = float(holding.quantity)
            market_value += quantity * float(price["price"])

            valued_positions += 1

    position_count = len(holdings)

    if valued_positions == 0:
        if snapshot_anchor is None:
            return None

        return {
            "date": valuation_date,
            "market_value": official_securities_value,
            "position_count": position_count,
            "valued_positions": 0,
            "missing_prices": position_count,
            "incomplete_histories": incomplete_histories,
            "complete": False,
            "source": "official_snapshot_fallback",
            "anchor_date": snapshot_date,
        }

    complete = (
        missing_prices == 0
        and incomplete_histories == 0
        and valued_positions == position_count
    )

    return {
        "date": valuation_date,
        "market_value": market_value,
        "position_count": position_count,
        "valued_positions": valued_positions,
        "missing_prices": missing_prices,
        "incomplete_histories": incomplete_histories,
        "complete": complete,
        "source": valuation_source,
    }


def _create_monthly_valuation_dates(
    start_date: date,
    end_date: date,
) -> list[date]:
    """
    Create month-end valuation dates and include the requested end date.

    Args:
        start_date: Inclusive history start date.
        end_date: Inclusive history end date.

    Returns:
        Ordered historical valuation dates.
    """
    if start_date > end_date:
        return []

    periods = pd.period_range(
        start=start_date,
        end=end_date,
        freq="M",
    )

    valuation_dates = []

    for period in periods:
        month_end = period.end_time.date()

        if start_date <= month_end <= end_date:
            valuation_dates.append(month_end)

    if end_date not in valuation_dates:
        valuation_dates.append(end_date)

    return sorted(set(valuation_dates))

def _load_snapshot_value_history(
    account_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> pd.DataFrame:
    """
    Load broker snapshots as historical valuation points.

    This is used for accounts whose history is maintained through manual
    or statement snapshots rather than individual broker transactions.

    Args:
        account_id: Broker account database ID.
        start_date: Optional inclusive start date.
        end_date: Optional inclusive end date.

    Returns:
        Snapshot valuation history.
    """
    query = """
        SELECT
            broker_snapshots.id,
            broker_snapshots.date,
            broker_snapshots.securities_value,
            COUNT(broker_snapshot_positions.id) AS position_count
        FROM broker_snapshots
        LEFT JOIN broker_snapshot_positions
            ON broker_snapshot_positions.broker_snapshot_id = broker_snapshots.id
        WHERE broker_snapshots.account_id = :account_id
    """

    params = {
        "account_id": account_id,
    }

    if start_date is not None:
        query += " AND broker_snapshots.date >= :start_date"
        params["start_date"] = start_date.isoformat()

    if end_date is not None:
        query += " AND broker_snapshots.date <= :end_date"
        params["end_date"] = end_date.isoformat()

    query += """
        GROUP BY
            broker_snapshots.id,
            broker_snapshots.date,
            broker_snapshots.securities_value
        ORDER BY broker_snapshots.date
    """

    with engine.connect() as connection:
        snapshots = pd.read_sql(
            text(query),
            connection,
            params=params,
            parse_dates=["date"],
        )

        snapshots["date"] = snapshots["date"].dt.date

    if snapshots.empty:
        return pd.DataFrame()

    snapshots["market_value"] = pd.to_numeric(
        snapshots["securities_value"],
        errors="coerce",
    )

    snapshots["valued_positions"] = snapshots["position_count"]
    snapshots["missing_prices"] = 0
    snapshots["incomplete_histories"] = 0
    snapshots["complete"] = True
    snapshots["source"] = "official_snapshot"

    return snapshots[
        [
            "date",
            "market_value",
            "position_count",
            "valued_positions",
            "missing_prices",
            "incomplete_histories",
            "complete",
            "source",
        ]
    ]

def _load_snapshot_dates(
    account_id: int,
    start_date: date,
    end_date: date,
) -> list[date]:
    """Load exact snapshot dates inside a requested valuation range."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT date
                FROM broker_snapshots
                WHERE account_id = :account_id
                  AND date >= :start_date
                  AND date <= :end_date
                ORDER BY date
                """
            ),
            {
                "account_id": account_id,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
        ).scalars().all()

    return [date.fromisoformat(str(value)) for value in rows]


def build_broker_value_history(
    account_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> pd.DataFrame:
    """
    Build reconstructed broker portfolio valuations.

    Exact snapshot dates are always included. Between snapshots, monthly
    valuations are reconstructed from the latest snapshot and later activity.

    Args:
        account_id: Broker account database ID.
        start_date: Optional inclusive history start date.
        end_date: Optional inclusive history end date.

    Returns:
        Historical portfolio valuation DataFrame.
    """
    first_transaction_date = _load_first_broker_transaction_date(account_id)
    first_snapshot_date = _load_first_broker_snapshot_date(account_id)

    available_starts = [
        value
        for value in (first_transaction_date, first_snapshot_date)
        if value is not None
    ]

    if not available_starts:
        return pd.DataFrame()

    history_end = end_date or date.today()
    first_available_date = min(available_starts)

    if history_end < first_available_date:
        return pd.DataFrame()

    history_start = max(
        start_date or first_available_date,
        first_available_date,
    )

    valuation_dates = _create_monthly_valuation_dates(
        start_date=history_start,
        end_date=history_end,
    )
    valuation_dates.extend(
        _load_snapshot_dates(
            account_id=account_id,
            start_date=history_start,
            end_date=history_end,
        )
    )
    valuation_dates = sorted(set(valuation_dates))

    rows = []

    for valuation_date in valuation_dates:
        valuation = value_broker_account_at_date(
            account_id=account_id,
            valuation_date=valuation_date,
        )

        if valuation is not None:
            rows.append(valuation)

    if not rows:
        return pd.DataFrame()

    return (
        pd.DataFrame(rows)
        .sort_values("date")
        .drop_duplicates(subset=["date"], keep="last")
        .reset_index(drop=True)
    )

def _load_snapshot_anchor(
    account_id: int,
    valuation_date: date,
) -> tuple[date, float, pd.DataFrame] | None:
    """
    Load the latest official portfolio snapshot on or before a valuation date.

    Args:
        account_id: Broker account database ID.
        valuation_date: Requested valuation date.

    Returns:
        Snapshot date, official securities value, and positions, or None.
    """
    with engine.connect() as connection:
        snapshot = connection.execute(
            text(
                """
                SELECT
                    id,
                    date,
                    securities_value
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

        if snapshot is None:
            return None

        positions = pd.read_sql(
            text(
                """
                SELECT
                    broker_snapshot_positions.instrument_id,
                    instruments.isin,
                    instruments.name,
                    broker_snapshot_positions.quantity,
                    broker_snapshot_positions.market_value
                FROM broker_snapshot_positions
                JOIN instruments
                    ON instruments.id = broker_snapshot_positions.instrument_id
                WHERE broker_snapshot_positions.broker_snapshot_id = :snapshot_id
                """
            ),
            connection,
            params={
                "snapshot_id": snapshot["id"],
            },
        )

    return (
        date.fromisoformat(str(snapshot["date"])),
        float(snapshot["securities_value"]),
        positions,
    )

def _load_instrument_isins(
    instrument_ids: set[int],
) -> dict[int, str]:
    """Load ISINs for a set of instrument IDs."""
    if not instrument_ids:
        return {}

    placeholders = ", ".join(
        f":instrument_{index}"
        for index in range(len(instrument_ids))
    )
    params = {
        f"instrument_{index}": instrument_id
        for index, instrument_id in enumerate(sorted(instrument_ids))
    }

    with engine.connect() as connection:
        rows = connection.execute(
            text(
                f"""
                SELECT
                    id,
                    isin
                FROM instruments
                WHERE id IN ({placeholders})
                """
            ),
            params,
        ).mappings().all()

    return {
        int(row["id"]): str(row["isin"])
        for row in rows
    }


def _apply_corporate_actions_to_quantities(
    quantity_by_instrument: dict[int, float],
    isin_by_instrument: dict[int, str],
    start_date: date,
    end_date: date,
) -> None:
    """Apply quantity-changing corporate actions in place."""
    if end_date <= start_date:
        return

    for instrument_id in list(quantity_by_instrument):
        isin = isin_by_instrument.get(instrument_id)

        if isin is None:
            continue

        quantity_by_instrument[instrument_id] = apply_quantity_corporate_actions(
            isin=isin,
            quantity=float(quantity_by_instrument[instrument_id]),
            start_date=start_date,
            end_date=end_date,
        )


def _reconstruct_holdings_from_snapshot(
    account_id: int,
    snapshot_date: date,
    snapshot_positions: pd.DataFrame,
    valuation_date: date,
) -> pd.DataFrame:
    """
    Reconstruct holdings forward from an authoritative snapshot.

    Snapshot quantities are treated as exact. Later transaction quantities are
    applied chronologically, with configured corporate actions applied between
    transaction dates. Scalable sell quantities are already stored as negative
    values, so quantities are added directly rather than negated a second time.

    Args:
        account_id: Broker account database ID.
        snapshot_date: Authoritative snapshot date.
        snapshot_positions: Positions reported by the snapshot.
        valuation_date: Requested valuation date.

    Returns:
        Reconstructed position quantities.
    """
    quantity_by_instrument = {
        int(row.instrument_id): float(row.quantity)
        for row in snapshot_positions.itertuples(index=False)
    }

    estimated_quantities, _ = _load_estimated_contribution_buys(
        account_id=account_id,
        snapshot_date=snapshot_date,
        snapshot_positions=snapshot_positions,
        valuation_date=valuation_date,
    )
    history_complete = not bool(estimated_quantities)

    for instrument_id, quantity in estimated_quantities.items():
        quantity_by_instrument[instrument_id] = (
            quantity_by_instrument.get(instrument_id, 0.0)
            + quantity
        )

    with engine.connect() as connection:
        trades = connection.execute(
            text(
                """
                SELECT
                    instrument_id,
                    booking_date,
                    transaction_type,
                    quantity
                FROM broker_transactions
                WHERE account_id = :account_id
                  AND booking_date > :snapshot_date
                  AND booking_date <= :valuation_date
                  AND instrument_id IS NOT NULL
                  AND quantity IS NOT NULL
                  AND transaction_type IN ('buy', 'sell')
                ORDER BY booking_date, id
                """
            ),
            {
                "account_id": account_id,
                "snapshot_date": snapshot_date.isoformat(),
                "valuation_date": valuation_date.isoformat(),
            },
        ).mappings().all()

    instrument_ids = set(quantity_by_instrument)
    instrument_ids.update(
        int(trade["instrument_id"])
        for trade in trades
    )
    isin_by_instrument = _load_instrument_isins(
        instrument_ids
    )

    current_date = snapshot_date

    for trade in trades:
        trade_date = date.fromisoformat(
            str(trade["booking_date"])
        )

        if trade_date > current_date:
            _apply_corporate_actions_to_quantities(
                quantity_by_instrument=quantity_by_instrument,
                isin_by_instrument=isin_by_instrument,
                start_date=current_date,
                end_date=trade_date,
            )
            current_date = trade_date

        instrument_id = int(
            trade["instrument_id"]
        )
        signed_quantity = float(
            trade["quantity"]
        )

        quantity_by_instrument[instrument_id] = (
            quantity_by_instrument.get(instrument_id, 0.0)
            + signed_quantity
        )

    if current_date < valuation_date:
        _apply_corporate_actions_to_quantities(
            quantity_by_instrument=quantity_by_instrument,
            isin_by_instrument=isin_by_instrument,
            start_date=current_date,
            end_date=valuation_date,
        )

    rows = []

    with engine.connect() as connection:
        for instrument_id, quantity in quantity_by_instrument.items():
            if quantity <= 1e-12:
                continue

            instrument = connection.execute(
                text(
                    """
                    SELECT
                        id AS instrument_id,
                        isin,
                        name
                    FROM instruments
                    WHERE id = :instrument_id
                    """
                ),
                {
                    "instrument_id": instrument_id,
                },
            ).mappings().one()

            rows.append(
                {
                    **dict(instrument),
                    "quantity": quantity,
                    "history_complete": history_complete,
                }
            )

    return pd.DataFrame(rows)

def reconstruct_broker_holdings_at_date(
    account_id: int,
    valuation_date: date,
) -> pd.DataFrame:
    """
    Reconstruct broker holdings at a requested date.

    Snapshot quantities are authoritative. Estimated retirement contribution
    purchases are applied only after the latest snapshot and disappear once a
    newer snapshot becomes the anchor.

    Args:
        account_id: Broker account database ID.
        valuation_date: Requested holdings date.

    Returns:
        Reconstructed holdings with quantities.
    """
    snapshot_anchor = _load_snapshot_anchor(
        account_id=account_id,
        valuation_date=valuation_date,
    )

    if snapshot_anchor is not None:
        snapshot_date, _, snapshot_positions = snapshot_anchor

        if valuation_date == snapshot_date:
            holdings = snapshot_positions.copy()
            holdings["history_complete"] = True
            return holdings

        return _reconstruct_holdings_from_snapshot(
            account_id=account_id,
            snapshot_date=snapshot_date,
            snapshot_positions=snapshot_positions,
            valuation_date=valuation_date,
        )

    return reconstruct_holdings(
        account_id=account_id,
        as_of_date=valuation_date,
        strict=False,
    )


def load_unreconciled_invested_contributions(
    account_id: int,
    valuation_date: date,
) -> float:
    """
    Return contribution value that could not be reconstructed into fund units.

    Args:
        account_id: Broker account database ID.
        valuation_date: Requested valuation date.

    Returns:
        Contribution value represented by the simple value bridge.
    """
    snapshot_anchor = _load_snapshot_anchor(
        account_id=account_id,
        valuation_date=valuation_date,
    )

    if snapshot_anchor is None:
        return 0.0

    snapshot_date, _, snapshot_positions = snapshot_anchor

    _, unreconstructed_value = _load_estimated_contribution_buys(
        account_id=account_id,
        snapshot_date=snapshot_date,
        snapshot_positions=snapshot_positions,
        valuation_date=valuation_date,
    )

    return unreconstructed_value
