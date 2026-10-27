from __future__ import annotations

from datetime import date


CORPORATE_ACTIONS = {
    "IE00B3YCGJ38": [
        {
            "date": date(2025, 12, 15),
            "type": "split",
            "ratio": 100.0,
            "source": "issuer-confirmed",
            "note": "Invesco S&P 500 UCITS ETF 100-for-1 split",
        },
    ],
    "US22788C1053": [
        {
            "date": date(2026, 7, 2),
            "type": "split",
            "ratio": 4.0,
            "source": "issuer-confirmed",
            "note": "CrowdStrike Holdings 4-for-1 stock split",
        },
    ],
}


def get_corporate_actions(
    isin: str,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict]:
    """
    Return configured corporate actions for an instrument.

    Args:
        isin: Instrument ISIN.
        start_date: Optional exclusive lower date bound.
        end_date: Optional inclusive upper date bound.

    Returns:
        Matching corporate actions ordered by date.
    """
    actions = list(
        CORPORATE_ACTIONS.get(
            isin,
            [],
        )
    )

    if start_date is not None:
        actions = [
            action
            for action in actions
            if action["date"] > start_date
        ]

    if end_date is not None:
        actions = [
            action
            for action in actions
            if action["date"] <= end_date
        ]

    return sorted(
        actions,
        key=lambda action: action["date"],
    )


def apply_quantity_corporate_actions(
    isin: str,
    quantity: float,
    start_date: date,
    end_date: date,
) -> float:
    """
    Apply quantity-changing corporate actions.

    Args:
        isin: Instrument ISIN.
        quantity: Quantity before the corporate actions.
        start_date: Exclusive starting date.
        end_date: Inclusive ending date.

    Returns:
        Adjusted quantity.
    """
    adjusted_quantity = float(
        quantity
    )

    actions = get_corporate_actions(
        isin=isin,
        start_date=start_date,
        end_date=end_date,
    )

    for action in actions:
        if action["type"] == "split":
            adjusted_quantity *= float(
                action["ratio"]
            )
            continue

        raise ValueError(
            f"Unsupported corporate action type: "
            f"{action['type']}"
        )

    return adjusted_quantity