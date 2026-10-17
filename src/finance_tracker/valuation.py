from datetime import date

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.holdings import reconstruct_holdings


def _load_latest_price(
    instrument_id: int,
) -> dict:
    """
    Load the latest cached Yahoo price for an instrument.

    Args:
        instrument_id: Database instrument ID.

    Returns:
        Latest cached price information.

    Raises:
        RuntimeError: If no cached price exists.
    """
    with engine.connect() as connection:
        row = connection.execute(
            text(
                """
                SELECT
                    price_date,
                    price,
                    currency,
                    source
                FROM security_prices
                WHERE instrument_id = :instrument_id
                  AND source = 'yahoo'
                ORDER BY price_date DESC
                LIMIT 1
                """
            ),
            {
                "instrument_id": instrument_id,
            },
        ).mappings().first()

    if row is None:
        raise RuntimeError(
            f"No cached price found for instrument {instrument_id}."
        )

    return {
        "price_date": date.fromisoformat(str(row["price_date"])),
        "price": float(row["price"]),
        "currency": row["currency"],
        "source": row["source"],
    }


def value_broker_account(
    account_id: int,
) -> tuple[pd.DataFrame, dict]:
    """
    Calculate the current market value of a broker account.

    Args:
        account_id: Database ID of the broker account.

    Returns:
        Valued holdings DataFrame and account valuation summary.
    """
    holdings = reconstruct_holdings(
        account_id=account_id,
    )

    if holdings.empty:
        return holdings.copy(), {
            "cost_basis": 0.0,
            "market_value": 0.0,
            "unrealized_gain": 0.0,
            "unrealized_gain_pct": 0.0,
        }

    valued = holdings.copy()

    latest_prices = []
    price_dates = []
    market_values = []
    unrealized_gains = []
    unrealized_gain_percentages = []

    for holding in valued.itertuples(index=False):
        price = _load_latest_price(
            instrument_id=int(holding.instrument_id),
        )

        latest_price = price["price"]
        market_value = holding.quantity * latest_price
        unrealized_gain = market_value - holding.cost_basis

        if holding.cost_basis > 0:
            unrealized_gain_pct = (
                unrealized_gain / holding.cost_basis
            ) * 100.0
        else:
            unrealized_gain_pct = 0.0

        latest_prices.append(latest_price)
        price_dates.append(price["price_date"])
        market_values.append(market_value)
        unrealized_gains.append(unrealized_gain)
        unrealized_gain_percentages.append(
            unrealized_gain_pct
        )

    valued["latest_price"] = latest_prices
    valued["price_date"] = price_dates
    valued["market_value"] = market_values
    valued["unrealized_gain"] = unrealized_gains
    valued["unrealized_gain_pct"] = unrealized_gain_percentages

    total_cost_basis = float(
        valued["cost_basis"].sum()
    )

    total_market_value = float(
        valued["market_value"].sum()
    )

    total_unrealized_gain = (
        total_market_value - total_cost_basis
    )

    if total_cost_basis > 0:
        total_unrealized_gain_pct = (
            total_unrealized_gain / total_cost_basis
        ) * 100.0
    else:
        total_unrealized_gain_pct = 0.0

    summary = {
        "cost_basis": total_cost_basis,
        "market_value": total_market_value,
        "unrealized_gain": total_unrealized_gain,
        "unrealized_gain_pct": total_unrealized_gain_pct,
    }

    return valued, summary