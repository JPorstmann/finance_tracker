from datetime import date

import pandas as pd
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.holdings import reconstruct_holdings
from finance_tracker.market_data.price_cache import load_cached_price_on_or_before


QUANTITY_TOLERANCE = 1e-6

PRICE_MATCH_TOLERANCE_PCT = 0.5
PRICE_WARNING_TOLERANCE_PCT = 2.0


def _load_snapshot(snapshot_id: int) -> dict:
    """
    Load one official broker snapshot.

    Args:
        snapshot_id: Broker snapshot database ID.

    Returns:
        Broker snapshot row.

    Raises:
        RuntimeError: If the snapshot does not exist.
    """
    with engine.connect() as connection:
        snapshot = connection.execute(
            text(
                """
                SELECT
                    id,
                    account_id,
                    date,
                    securities_value,
                    cash_value,
                    total_value,
                    source
                FROM broker_snapshots
                WHERE id = :snapshot_id
                """
            ),
            {"snapshot_id": snapshot_id},
        ).mappings().first()

    if snapshot is None:
        raise RuntimeError(f"Broker snapshot {snapshot_id} not found.")

    return dict(snapshot)


def _load_snapshot_positions(snapshot_id: int) -> pd.DataFrame:
    """
    Load official positions belonging to a broker snapshot.

    Args:
        snapshot_id: Broker snapshot database ID.

    Returns:
        Official position DataFrame.
    """
    query = text(
        """
        SELECT
            broker_snapshot_positions.instrument_id,
            instruments.isin,
            instruments.name,
            broker_snapshot_positions.quantity AS official_quantity,
            broker_snapshot_positions.statement_price AS official_price,
            broker_snapshot_positions.market_value AS official_market_value
        FROM broker_snapshot_positions
        JOIN instruments
            ON instruments.id = broker_snapshot_positions.instrument_id
        WHERE broker_snapshot_positions.broker_snapshot_id = :snapshot_id
        ORDER BY instruments.name
        """
    )

    with engine.connect() as connection:
        return pd.read_sql(
            query,
            connection,
            params={"snapshot_id": snapshot_id},
        )


def _load_historical_price(
    instrument_id: int,
    snapshot_date: date,
) -> dict | None:
    """
    Load the latest cached Yahoo price on or before the snapshot date.

    Args:
        instrument_id: Database instrument ID.
        snapshot_date: Official snapshot date.

    Returns:
        Cached historical price or None.
    """
    with engine.connect() as connection:
        return load_cached_price_on_or_before(
            connection=connection,
            instrument_id=instrument_id,
            target_date=snapshot_date,
        )


def _quantity_status(
    official_quantity: float | None,
    reconstructed_quantity: float | None,
    history_complete: bool,
) -> str:
    """
    Classify quantity validation status.

    Args:
        official_quantity: Official statement quantity.
        reconstructed_quantity: Reconstructed quantity.
        history_complete: Whether transaction history is complete.

    Returns:
        Validation status.
    """
    if not history_complete:
        return "incomplete_history"

    if official_quantity is None:
        return "reconstructed_only"

    if reconstructed_quantity is None:
        return "official_only"

    if abs(official_quantity - reconstructed_quantity) <= QUANTITY_TOLERANCE:
        return "match"

    return "mismatch"


def _price_status(
    official_price: float | None,
    yahoo_price: float | None,
) -> tuple[str, float | None]:
    """
    Classify historical price agreement.

    Args:
        official_price: Price stated in the official statement.
        yahoo_price: Cached Yahoo closing price.

    Returns:
        Price status and percentage difference.
    """
    if official_price is None:
        return "no_official_price", None

    if yahoo_price is None:
        return "missing_yahoo_price", None

    if official_price == 0:
        return "invalid_official_price", None

    difference_pct = ((yahoo_price - official_price) / official_price) * 100
    absolute_difference_pct = abs(difference_pct)

    if absolute_difference_pct <= PRICE_MATCH_TOLERANCE_PCT:
        return "match", difference_pct

    if absolute_difference_pct <= PRICE_WARNING_TOLERANCE_PCT:
        return "warning", difference_pct

    return "mismatch", difference_pct


def validate_snapshot(snapshot_id: int) -> tuple[pd.DataFrame, dict]:
    """
    Compare an official quarterly snapshot with reconstructed holdings.

    All quantities and market values are evaluated as of the official snapshot date.

    Args:
        snapshot_id: Broker snapshot database ID.

    Returns:
        Position-level validation DataFrame and account-level summary.
    """
    snapshot = _load_snapshot(snapshot_id)
    snapshot_date = date.fromisoformat(str(snapshot["date"]))

    official = _load_snapshot_positions(snapshot_id)

    reconstructed = reconstruct_holdings(
        account_id=snapshot["account_id"],
        as_of_date=snapshot_date,
        strict=False,
    )

    if reconstructed.empty:
        reconstructed = pd.DataFrame(
            columns=[
                "instrument_id",
                "isin",
                "name",
                "quantity",
                "cost_basis",
                "average_cost",
                "history_complete",
                "history_issue",
            ]
        )

    reconstructed = reconstructed.rename(
        columns={
            "quantity": "reconstructed_quantity",
            "name": "reconstructed_name",
        }
    )

    comparison = official.merge(
        reconstructed[
            [
                "instrument_id",
                "reconstructed_name",
                "reconstructed_quantity",
                "history_complete",
                "history_issue",
            ]
        ],
        on="instrument_id",
        how="outer",
    )

    comparison["history_complete"] = comparison["history_complete"].fillna(True).astype(bool)

    comparison["name"] = comparison["name"].fillna(comparison["reconstructed_name"])
    comparison["name"] = comparison["name"].fillna(comparison["isin"])

    quantity_statuses = []
    quantity_differences = []

    yahoo_prices = []
    yahoo_price_dates = []
    price_statuses = []
    price_differences = []
    price_differences_pct = []

    reconstructed_values = []
    market_value_differences = []
    comparable_flags = []

    for row in comparison.itertuples(index=False):
        official_quantity = float(row.official_quantity) if pd.notna(row.official_quantity) else None
        reconstructed_quantity = float(row.reconstructed_quantity) if pd.notna(row.reconstructed_quantity) else None
        official_price = float(row.official_price) if pd.notna(row.official_price) else None
        official_market_value = float(row.official_market_value) if pd.notna(row.official_market_value) else None

        history_complete = bool(row.history_complete)

        quantity_status = _quantity_status(
            official_quantity=official_quantity,
            reconstructed_quantity=reconstructed_quantity,
            history_complete=history_complete,
        )

        quantity_statuses.append(quantity_status)

        if official_quantity is not None and reconstructed_quantity is not None:
            quantity_differences.append(reconstructed_quantity - official_quantity)
        else:
            quantity_differences.append(float("nan"))

        price = _load_historical_price(
            instrument_id=int(row.instrument_id),
            snapshot_date=snapshot_date,
        )

        if price is None:
            yahoo_price = None
            yahoo_price_date = None
        else:
            yahoo_price = float(price["price"])
            yahoo_price_date = price["price_date"]

        yahoo_prices.append(yahoo_price if yahoo_price is not None else float("nan"))
        yahoo_price_dates.append(yahoo_price_date)

        price_status, price_difference_pct = _price_status(
            official_price=official_price,
            yahoo_price=yahoo_price,
        )

        price_statuses.append(price_status)

        if official_price is not None and yahoo_price is not None:
            price_differences.append(yahoo_price - official_price)
        else:
            price_differences.append(float("nan"))

        price_differences_pct.append(
            price_difference_pct if price_difference_pct is not None else float("nan")
        )

        comparable = (
            official_quantity is not None
            and reconstructed_quantity is not None
            and official_market_value is not None
            and yahoo_price is not None
            and history_complete
        )

        comparable_flags.append(comparable)

        if comparable:
            reconstructed_market_value = reconstructed_quantity * yahoo_price
            reconstructed_values.append(reconstructed_market_value)
            market_value_differences.append(reconstructed_market_value - official_market_value)
        else:
            reconstructed_values.append(float("nan"))
            market_value_differences.append(float("nan"))

    comparison["quantity_status"] = quantity_statuses
    comparison["quantity_difference"] = quantity_differences

    comparison["yahoo_price"] = yahoo_prices
    comparison["yahoo_price_date"] = yahoo_price_dates
    comparison["price_status"] = price_statuses
    comparison["price_difference"] = price_differences
    comparison["price_difference_pct"] = price_differences_pct

    comparison["reconstructed_market_value"] = reconstructed_values
    comparison["market_value_difference"] = market_value_differences
    comparison["comparable"] = comparable_flags

    official_positions = comparison["official_quantity"].notna()
    comparable_positions = comparison["comparable"]

    comparable_official_value = float(
        comparison.loc[comparable_positions, "official_market_value"].sum()
    )

    reconstructed_comparable_value = float(
        comparison.loc[comparable_positions, "reconstructed_market_value"].sum()
    )

    comparable_value_difference = reconstructed_comparable_value - comparable_official_value

    official_securities_value = float(snapshot["securities_value"])

    comparable_value_coverage_pct = (
        comparable_official_value / official_securities_value * 100
        if official_securities_value != 0
        else 0.0
    )

    official_position_count = int(official_positions.sum())
    comparable_position_count = int(comparable_positions.sum())

    full_comparison_available = (
        comparable_position_count == official_position_count
        and int((comparison["quantity_status"] == "reconstructed_only").sum()) == 0
    )

    full_value_difference = (
        reconstructed_comparable_value - official_securities_value
        if full_comparison_available
        else None
    )

    summary = {
        "snapshot_id": snapshot_id,
        "snapshot_date": snapshot_date,
        "official_securities_value": official_securities_value,
        "official_cash_value": float(snapshot["cash_value"]),
        "official_total_value": float(snapshot["total_value"]),
        "position_count": official_position_count,
        "comparable_positions": comparable_position_count,
        "position_coverage_pct": (
            comparable_position_count / official_position_count * 100
            if official_position_count
            else 0.0
        ),
        "comparable_official_value": comparable_official_value,
        "reconstructed_comparable_value": reconstructed_comparable_value,
        "comparable_value_difference": comparable_value_difference,
        "comparable_value_coverage_pct": comparable_value_coverage_pct,
        "quantity_matches": int((comparison["quantity_status"] == "match").sum()),
        "quantity_mismatches": int((comparison["quantity_status"] == "mismatch").sum()),
        "incomplete_histories": int((comparison["quantity_status"] == "incomplete_history").sum()),
        "official_only_positions": int((comparison["quantity_status"] == "official_only").sum()),
        "reconstructed_only_positions": int((comparison["quantity_status"] == "reconstructed_only").sum()),
        "missing_prices": int((comparison["price_status"] == "missing_yahoo_price").sum()),
        "price_matches": int((comparison["price_status"] == "match").sum()),
        "price_warnings": int((comparison["price_status"] == "warning").sum()),
        "price_mismatches": int((comparison["price_status"] == "mismatch").sum()),
        "full_comparison_available": full_comparison_available,
        "full_value_difference": full_value_difference,
    }

    return comparison.sort_values("name").reset_index(drop=True), summary