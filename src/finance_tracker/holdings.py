from datetime import date

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine


def load_broker_transactions(
    account_id: int,
    as_of_date: date | None = None,
) -> pd.DataFrame:
    """
    Load instrument-related transactions for a broker account.

    Args:
        account_id: Database ID of the broker account.
        as_of_date: Optional inclusive reconstruction date.

    Returns:
        Chronologically ordered broker transaction DataFrame.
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

    params = {
        "account_id": account_id,
    }

    if as_of_date is not None:
        query += """
            AND broker_transactions.booking_date <= :as_of_date
        """
        params["as_of_date"] = as_of_date.isoformat()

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
            parse_dates=["booking_date"],
        )


def _create_holding(transaction) -> dict:
    """
    Create an empty holding state for an instrument.

    Args:
        transaction: Broker transaction row.

    Returns:
        Initial holding state.
    """
    return {
        "instrument_id": int(transaction.instrument_id),
        "isin": transaction.isin,
        "name": transaction.name,
        "quantity": 0.0,
        "cost_basis": 0.0,
        "history_complete": True,
        "history_issue": None,
    }


def _mark_incomplete(
    holding: dict,
    message: str,
) -> None:
    """
    Mark a holding as having incomplete transaction history.

    Args:
        holding: Holding state.
        message: Description of the reconstruction problem.
    """
    holding["history_complete"] = False
    holding["history_issue"] = message

    # Quantity and cost basis cannot be considered reliable anymore.
    holding["quantity"] = float("nan")
    holding["cost_basis"] = float("nan")


def reconstruct_holdings(
    account_id: int,
    as_of_date: date | None = None,
    strict: bool = True,
) -> pd.DataFrame:
    """
    Reconstruct broker holdings from buy and sell transactions.

    Average acquisition cost is used when reducing a position through sales.

    In strict mode, inconsistent transaction history raises an exception.
    In non-strict mode, affected instruments are marked as incomplete and
    retained in the result without calculated quantity or cost basis.

    Args:
        account_id: Database ID of the broker account.
        as_of_date: Optional inclusive reconstruction date.
        strict: Raise on incomplete transaction history when True.

    Returns:
        DataFrame containing reconstructed holdings.

    Raises:
        ValueError: If transaction history is inconsistent in strict mode.
    """
    transactions = load_broker_transactions(
        account_id=account_id,
        as_of_date=as_of_date,
    )

    holdings: dict[int, dict] = {}

    for transaction in transactions.itertuples(index=False):
        if transaction.transaction_type not in {"buy", "sell"}:
            continue

        if pd.isna(transaction.quantity):
            continue

        instrument_id = int(transaction.instrument_id)

        if instrument_id not in holdings:
            holdings[instrument_id] = _create_holding(transaction)

        holding = holdings[instrument_id]

        # Once history is known to be incomplete, further reconstruction for
        # this instrument would create false precision.
        if not holding["history_complete"]:
            continue

        quantity = float(transaction.quantity)
        amount = float(transaction.amount)

        if transaction.transaction_type == "buy":
            holding["quantity"] += quantity
            holding["cost_basis"] += abs(amount)
            continue

        sold_quantity = abs(quantity)
        current_quantity = holding["quantity"]

        if current_quantity <= 0:
            message = (
                f"Cannot sell {sold_quantity} units of {transaction.isin}: "
                "no reconstructed holding exists."
            )

            if strict:
                raise ValueError(message)

            _mark_incomplete(
                holding=holding,
                message=message,
            )
            continue

        if sold_quantity > current_quantity + 1e-9:
            message = (
                f"Cannot sell {sold_quantity} units of {transaction.isin}: "
                f"only {current_quantity} units are reconstructed."
            )

            if strict:
                raise ValueError(message)

            _mark_incomplete(
                holding=holding,
                message=message,
            )
            continue

        average_cost = (
            holding["cost_basis"] / current_quantity
        )

        holding["quantity"] -= sold_quantity
        holding["cost_basis"] -= (
            sold_quantity * average_cost
        )

    result = pd.DataFrame(
        holdings.values()
    )

    if result.empty:
        return result

    complete_mask = result["history_complete"]

    result.loc[
        complete_mask & (result["quantity"].abs() < 1e-9),
        "quantity",
    ] = 0.0

    result.loc[
        complete_mask & (result["cost_basis"].abs() < 1e-9),
        "cost_basis",
    ] = 0.0

    # Remove fully closed positions only when their history is complete.
    result = result[
        (~result["history_complete"])
        | (result["quantity"] > 0)
    ].copy()

    result["average_cost"] = float("nan")

    valid_cost_mask = (
        result["history_complete"]
        & result["quantity"].notna()
        & (result["quantity"] > 0)
    )

    result.loc[
        valid_cost_mask,
        "average_cost",
    ] = (
        result.loc[valid_cost_mask, "cost_basis"]
        / result.loc[valid_cost_mask, "quantity"]
    )

    return result.sort_values(
        "name"
    ).reset_index(drop=True)