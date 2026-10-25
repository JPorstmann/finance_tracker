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


def _normalize_asset_class(value: object) -> str:
    """
    Normalize a possibly missing asset-class value.

    Args:
        value: Raw asset-class value.

    Returns:
        Normalized asset-class key.
    """
    if not isinstance(value, str):
        return "other"

    normalized = value.strip().lower()

    return normalized or "other"


def _load_asset_classes_json(value: object) -> dict:
    """
    Parse Yahoo asset-class metadata safely.

    Args:
        value: Raw JSON value from instrument metadata.

    Returns:
        Parsed metadata dictionary.
    """
    if not isinstance(value, (str, bytes, bytearray)) or not value:
        return {}

    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return {}

    return parsed if isinstance(parsed, dict) else {}


def _safe_float(value: object) -> float:
    """
    Convert a metadata value to float.

    Args:
        value: Raw numeric value.

    Returns:
        Numeric value or zero when unavailable.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0

    if pd.isna(number):
        return 0.0

    return number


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
    raw = _load_asset_classes_json(
        metadata.get("asset_classes_json")
    )
    primary_class = _normalize_asset_class(
        metadata.get("primary_asset_class")
    )

    equity = max(
        0.0,
        _safe_float(raw.get("stockPosition"))
        + _safe_float(raw.get("preferredPosition"))
        + _safe_float(raw.get("convertiblePosition")),
    )

    bond = max(
        0.0,
        _safe_float(raw.get("bondPosition")),
    )

    cash = max(
        0.0,
        _safe_float(raw.get("cashPosition")),
    )

    other = max(
        0.0,
        _safe_float(raw.get("otherPosition")),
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

    if metadata.empty:
        merged = holdings.copy()
        merged["asset_classes_json"] = None
        merged["primary_asset_class"] = "other"
    else:
        merged = holdings.merge(
            metadata,
            on="instrument_id",
            how="left",
        )

    values: dict[str, float] = {}

    for _, row in merged.iterrows():
        market_value = _safe_float(
            row.get("market_value")
        )

        if market_value <= 0:
            continue

        allocation = _normalize_instrument_allocation(
            row
        )

        for asset_class, weight in allocation.items():
            normalized_class = _normalize_asset_class(
                asset_class
            )

            values[normalized_class] = (
                values.get(normalized_class, 0.0)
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
