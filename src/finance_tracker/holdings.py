from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import text

from finance_tracker.corporate_actions import (
    apply_quantity_corporate_actions,
)
from finance_tracker.db import engine


QUANTITY_EPSILON = 1e-9


def load_broker_transactions(
    account_id: int,
    as_of_date: date | None = None,
    after_date: date | None = None,
) -> pd.DataFrame:
    """
    Load instrument-related broker transactions.

    Args:
        account_id: Broker account database ID.
        as_of_date: Optional inclusive upper date bound.
        after_date: Optional exclusive lower date bound.

    Returns:
        Chronologically ordered transaction DataFrame.
    """
    query = """
        SELECT
            broker_transactions.id,
            broker_transactions.booking_date,
            broker_transactions.transaction_type,
            broker_transactions.quantity,
            broker_transactions.amount,
            broker_transactions.fees,
            broker_transactions.instrument_id,
            instruments.isin,
            instruments.name
        FROM broker_transactions
        JOIN instruments
            ON broker_transactions.instrument_id = instruments.id
        WHERE broker_transactions.account_id = :account_id
          AND broker_transactions.parse_status = 'parsed'
          AND broker_transactions.instrument_id IS NOT NULL
    """

    params: dict[str, object] = {
        "account_id": account_id,
    }

    if after_date is not None:
        query += """
            AND broker_transactions.booking_date > :after_date
        """

        params["after_date"] = (
            after_date.isoformat()
        )

    if as_of_date is not None:
        query += """
            AND broker_transactions.booking_date <= :as_of_date
        """

        params["as_of_date"] = (
            as_of_date.isoformat()
        )

    query += """
        ORDER BY
            broker_transactions.booking_date,
            broker_transactions.id
    """

    with engine.connect() as connection:
        return pd.read_sql(
            text(query),
            connection,
            params=params,
            parse_dates=[
                "booking_date",
            ],
        )


def _load_latest_snapshot(
    account_id: int,
    as_of_date: date,
) -> tuple[date, pd.DataFrame] | None:
    """
    Load the latest broker snapshot on or before a date.

    Args:
        account_id: Broker account database ID.
        as_of_date: Inclusive snapshot upper bound.

    Returns:
        Snapshot date and positions, or None.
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
                  AND date <= :as_of_date
                ORDER BY date DESC
                LIMIT 1
                """
            ),
            {
                "account_id": account_id,
                "as_of_date": (
                    as_of_date.isoformat()
                ),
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
                    broker_snapshot_positions.quantity
                FROM broker_snapshot_positions
                JOIN instruments
                    ON instruments.id =
                       broker_snapshot_positions.instrument_id
                WHERE
                    broker_snapshot_positions.broker_snapshot_id =
                    :snapshot_id
                """
            ),
            connection,
            params={
                "snapshot_id": int(
                    snapshot["id"]
                ),
            },
        )

    snapshot_date = date.fromisoformat(
        str(snapshot["date"])
    )

    return (
        snapshot_date,
        positions,
    )


def _create_transaction_holding(
    transaction,
) -> dict:
    """Create an empty transaction-derived holding."""
    return {
        "instrument_id": int(
            transaction.instrument_id
        ),
        "isin": transaction.isin,
        "name": transaction.name,
        "quantity": 0.0,
        "cost_basis": 0.0,
        "average_cost": float("nan"),
        "history_complete": True,
        "history_issue": None,
        "quantity_source": "transactions",
        "cost_basis_complete": True,
    }


def _create_snapshot_holding(
    row,
) -> dict:
    """Create an authoritative quantity state from a snapshot."""
    return {
        "instrument_id": int(
            row.instrument_id
        ),
        "isin": row.isin,
        "name": row.name,
        "quantity": float(
            row.quantity
        ),
        "cost_basis": float("nan"),
        "average_cost": float("nan"),
        "history_complete": True,
        "history_issue": None,
        "quantity_source": "snapshot",
        "cost_basis_complete": False,
    }


def _load_instrument_identity(
    instrument_id: int,
) -> dict:
    """Load ISIN and name for an instrument ID."""
    with engine.connect() as connection:
        row = connection.execute(
            text(
                """
                SELECT
                    id,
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

    return dict(
        row
    )


def _apply_corporate_actions(
    holdings: dict[int, dict],
    start_date: date,
    end_date: date,
) -> None:
    """Apply corporate actions to all open holdings."""
    if end_date <= start_date:
        return

    for holding in holdings.values():
        quantity = holding[
            "quantity"
        ]

        if pd.isna(quantity):
            continue

        holding["quantity"] = (
            apply_quantity_corporate_actions(
                isin=holding["isin"],
                quantity=float(
                    quantity
                ),
                start_date=start_date,
                end_date=end_date,
            )
        )


def _apply_transaction(
    holdings: dict[int, dict],
    transaction,
    strict: bool,
) -> None:
    """
    Apply one buy or sell transaction.

    Scalable extraction already stores buys as positive quantities and
    sells as negative quantities.
    """
    if transaction.transaction_type not in {
        "buy",
        "sell",
    }:
        return

    if pd.isna(
        transaction.quantity
    ):
        return

    instrument_id = int(
        transaction.instrument_id
    )

    if instrument_id not in holdings:
        identity = _load_instrument_identity(
            instrument_id
        )

        holdings[instrument_id] = {
            "instrument_id": instrument_id,
            "isin": identity["isin"],
            "name": identity["name"],
            "quantity": 0.0,
            "cost_basis": 0.0,
            "average_cost": float("nan"),
            "history_complete": True,
            "history_issue": None,
            "quantity_source": "transactions",
            "cost_basis_complete": True,
        }

    holding = holdings[
        instrument_id
    ]

    signed_quantity = float(
        transaction.quantity
    )

    if transaction.transaction_type == "buy":
        holding["quantity"] += (
            signed_quantity
        )

        if holding[
            "cost_basis_complete"
        ]:
            holding["cost_basis"] += abs(
                float(
                    transaction.amount
                )
            )

        return

    sold_quantity = abs(
        signed_quantity
    )

    current_quantity = float(
        holding["quantity"]
    )

    if (
        current_quantity
        + QUANTITY_EPSILON
        < sold_quantity
    ):
        message = (
            f"Cannot sell {sold_quantity} units "
            f"of {holding['isin']}: only "
            f"{current_quantity} reconstructed."
        )

        if strict:
            raise ValueError(
                message
            )

        holding[
            "history_complete"
        ] = False

        holding[
            "history_issue"
        ] = message

        return

    if (
        holding["cost_basis_complete"]
        and current_quantity > 0
    ):
        average_cost = (
            float(
                holding["cost_basis"]
            )
            / current_quantity
        )

        holding["cost_basis"] -= (
            sold_quantity
            * average_cost
        )

    holding["quantity"] -= (
        sold_quantity
    )


def _finalize_holdings(
    holdings: dict[int, dict],
) -> pd.DataFrame:
    """Convert holding state to the public DataFrame."""
    rows = []

    for holding in holdings.values():
        quantity = float(
            holding["quantity"]
        )

        if abs(
            quantity
        ) < QUANTITY_EPSILON:
            quantity = 0.0

        if quantity <= 0:
            continue

        row = dict(
            holding
        )

        row["quantity"] = quantity

        if (
            row[
                "cost_basis_complete"
            ]
            and pd.notna(
                row["cost_basis"]
            )
            and quantity > 0
        ):
            row["average_cost"] = (
                float(
                    row["cost_basis"]
                )
                / quantity
            )

        else:
            row["cost_basis"] = (
                float("nan")
            )

            row["average_cost"] = (
                float("nan")
            )

        rows.append(
            row
        )

    if not rows:
        return pd.DataFrame()

    return (
        pd.DataFrame(
            rows
        )
        .sort_values(
            "name"
        )
        .reset_index(
            drop=True
        )
    )


def _reconstruct_from_transactions(
    account_id: int,
    as_of_date: date,
    strict: bool,
) -> pd.DataFrame:
    """Reconstruct holdings without a snapshot anchor."""
    transactions = load_broker_transactions(
        account_id=account_id,
        as_of_date=as_of_date,
    )

    if transactions.empty:
        return pd.DataFrame()

    holdings: dict[int, dict] = {}

    current_date = (
        transactions.iloc[0][
            "booking_date"
        ].date()
    )

    for transaction in transactions.itertuples(
        index=False
    ):
        transaction_date = (
            transaction.booking_date.date()
        )

        if transaction_date > current_date:
            _apply_corporate_actions(
                holdings=holdings,
                start_date=current_date,
                end_date=transaction_date,
            )

            current_date = (
                transaction_date
            )

        if (
            int(
                transaction.instrument_id
            )
            not in holdings
        ):
            holdings[
                int(
                    transaction.instrument_id
                )
            ] = _create_transaction_holding(
                transaction
            )

        _apply_transaction(
            holdings=holdings,
            transaction=transaction,
            strict=strict,
        )

    if current_date < as_of_date:
        _apply_corporate_actions(
            holdings=holdings,
            start_date=current_date,
            end_date=as_of_date,
        )

    return _finalize_holdings(
        holdings
    )


def _reconstruct_from_snapshot(
    account_id: int,
    snapshot_date: date,
    snapshot_positions: pd.DataFrame,
    as_of_date: date,
    strict: bool,
) -> pd.DataFrame:
    """Reconstruct holdings forward from an exact snapshot."""
    holdings = {
        int(
            row.instrument_id
        ): _create_snapshot_holding(
            row
        )
        for row in snapshot_positions.itertuples(
            index=False
        )
    }

    transactions = load_broker_transactions(
        account_id=account_id,
        as_of_date=as_of_date,
        after_date=snapshot_date,
    )

    current_date = (
        snapshot_date
    )

    for transaction in transactions.itertuples(
        index=False
    ):
        transaction_date = (
            transaction.booking_date.date()
        )

        if transaction_date > current_date:
            _apply_corporate_actions(
                holdings=holdings,
                start_date=current_date,
                end_date=transaction_date,
            )

            current_date = (
                transaction_date
            )

        _apply_transaction(
            holdings=holdings,
            transaction=transaction,
            strict=strict,
        )

    if current_date < as_of_date:
        _apply_corporate_actions(
            holdings=holdings,
            start_date=current_date,
            end_date=as_of_date,
        )

    return _finalize_holdings(
        holdings
    )


def reconstruct_holdings(
    account_id: int,
    as_of_date: date | None = None,
    strict: bool = True,
) -> pd.DataFrame:
    """
    Reconstruct broker holdings at a requested date.

    The latest broker snapshot on or before the valuation date is preferred
    as an exact quantity anchor. Transactions and corporate actions are then
    replayed forward from that snapshot.

    If no snapshot exists, reconstruction starts from broker transactions.

    Args:
        account_id: Broker account database ID.
        as_of_date: Optional inclusive valuation date.
        strict: Raise on inconsistent sales when True.

    Returns:
        Reconstructed holdings.
    """
    target_date = (
        as_of_date
        or date.today()
    )

    snapshot = _load_latest_snapshot(
        account_id=account_id,
        as_of_date=target_date,
    )

    if snapshot is None:
        return _reconstruct_from_transactions(
            account_id=account_id,
            as_of_date=target_date,
            strict=strict,
        )

    (
        snapshot_date,
        snapshot_positions,
    ) = snapshot

    return _reconstruct_from_snapshot(
        account_id=account_id,
        snapshot_date=snapshot_date,
        snapshot_positions=snapshot_positions,
        as_of_date=target_date,
        strict=strict,
    )