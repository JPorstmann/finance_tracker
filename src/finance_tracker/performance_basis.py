from __future__ import annotations

from datetime import date


PERFORMANCE_BASES = {
    "scalable_broker": {
        "date": date(2025, 12, 5),
        "opening_portfolio_value": 21785.77,
        "opening_invested_capital": 14717.62,
        "note": (
            "Official Scalable migration-date value and known "
            "pre-migration total earnings."
        ),
    },
}


def get_performance_basis(
    account_key: str,
) -> dict | None:
    """
    Return an optional account-specific performance opening basis.

    Args:
        account_key: Configured account key.

    Returns:
        Performance basis or None.
    """
    basis = PERFORMANCE_BASES.get(
        account_key
    )

    if basis is None:
        return None

    return dict(
        basis
    )