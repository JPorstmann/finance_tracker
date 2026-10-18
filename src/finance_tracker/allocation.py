import json

import pandas as pd


ASSET_CLASS_LABELS = {
    "equity": "Equity",
    "bond": "Bonds",
    "commodity": "Commodities",
    "cash": "Cash",
    "money_market": "Money Market",
    "real_estate": "Real Estate",
    "crypto": "Crypto",
    "other": "Other",
}


def _normalize_instrument_allocation(
    metadata: pd.Series,
) -> dict[str, float]:
    """
    Build normalized asset allocation for one instrument.

    Args:
        metadata: Instrument metadata row.

    Returns:
        Asset-class weights summing to one.
    """
    raw = json.loads(
        metadata.get("asset_classes_json") or "{}"
    )

    primary_class = (
        metadata.get("primary_asset_class")
        or "other"
    )

    equity = max(
        0.0,
        float(raw.get("stockPosition", 0.0))
        + float(raw.get("preferredPosition", 0.0))
        + float(raw.get("convertiblePosition", 0.0)),
    )

    bond = max(
        0.0,
        float(raw.get("bondPosition", 0.0)),
    )

    cash = max(
        0.0,
        float(raw.get("cashPosition", 0.0)),
    )

    other = max(
        0.0,
        float(raw.get("otherPosition", 0.0)),
    )

    allocation = {
        "equity": equity,
        "bond": bond,
        "cash": cash,
        "other": other,
    }

    total = sum(allocation.values())

    if total <= 0:
        return {
            primary_class: 1.0,
        }

    allocation = {
        key: value / total
        for key, value in allocation.items()
        if value > 0
    }

    # Yahoo often exposes commodity ETCs and swap ETFs entirely as "other".
    if (
        primary_class not in {"other", "equity", "bond", "cash"}
        and allocation.get("other", 0.0) >= 0.8
    ):
        other_weight = allocation.pop("other")

        allocation[primary_class] = (
            allocation.get(primary_class, 0.0)
            + other_weight
        )

    return allocation

def calculate_asset_allocation(
    holdings: pd.DataFrame,
    metadata: pd.DataFrame,
) -> pd.DataFrame:
    """
    Calculate underlying portfolio asset allocation.

    Args:
        holdings: Valued holdings containing instrument_id and market_value.
        metadata: Cached metadata for portfolio instruments.

    Returns:
        Asset-class allocation by market value.
    """
    if holdings.empty:
        return pd.DataFrame()

    merged = holdings.merge(
        metadata,
        on="instrument_id",
        how="left",
    )

    values: dict[str, float] = {}

    for _, row in merged.iterrows():
        market_value = float(row["market_value"])

        if market_value <= 0:
            continue

        allocation = _normalize_instrument_allocation(
            row
        )

        for asset_class, weight in allocation.items():
            values[asset_class] = (
                values.get(asset_class, 0.0)
                + market_value * weight
            )

    if not values:
        return pd.DataFrame()

    total_value = sum(values.values())

    result = pd.DataFrame(
        [
            {
                "asset_class": asset_class,
                "label": ASSET_CLASS_LABELS.get(
                    asset_class,
                    asset_class.replace("_", " ").title(),
                ),
                "market_value": market_value,
                "allocation": market_value / total_value * 100,
            }
            for asset_class, market_value in values.items()
        ]
    )

    return (
        result
        .sort_values(
            "market_value",
            ascending=False,
        )
        .reset_index(drop=True)
    )