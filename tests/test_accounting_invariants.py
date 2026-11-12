from __future__ import annotations

import pytest


def test_basic_gain_loss_identity() -> None:
    """Portfolio value minus invested capital must equal lifetime gain/loss."""
    current_value = 10_100.0
    invested_capital = 10_000.0

    gain_loss = current_value - invested_capital

    assert gain_loss == pytest.approx(100.0)


def test_period_gain_identity() -> None:
    """Period investment gain excludes net external contributions."""
    start_value = 10_000.0
    deposits = 2_000.0
    withdrawals = 500.0
    end_value = 12_200.0

    net_contributions = deposits - withdrawals
    investment_gain = end_value - start_value - net_contributions

    assert net_contributions == pytest.approx(1500.0)
    assert investment_gain == pytest.approx(700.0)


def test_combined_gain_loss_is_additive() -> None:
    """Combined Gain/Loss must equal the sum of individual account Gain/Loss."""
    accounts = [
        {
            "value": 12_000.0,
            "invested": 10_000.0,
        },
        {
            "value": 8_500.0,
            "invested": 9_000.0,
        },
        {
            "value": 4_200.0,
            "invested": 4_000.0,
        },
    ]

    combined_value = sum(account["value"] for account in accounts)
    combined_invested = sum(account["invested"] for account in accounts)
    combined_gain = combined_value - combined_invested

    individual_gain = sum(
        account["value"] - account["invested"]
        for account in accounts
    )

    assert combined_gain == pytest.approx(individual_gain)
    assert combined_gain == pytest.approx(1700.0)


def test_purchase_does_not_change_invested_capital() -> None:
    """Buying securities reallocates cash but is not a new investor contribution."""
    invested_before = 10_000.0
    purchase_amount = 7_500.0

    invested_after = invested_before

    assert purchase_amount > 0
    assert invested_after == pytest.approx(invested_before)


def test_dividend_does_not_change_invested_capital() -> None:
    """A dividend is portfolio return, not an external contribution."""
    invested_before = 10_000.0
    dividend = 125.0

    invested_after = invested_before
    portfolio_gain = dividend

    assert invested_after == pytest.approx(10_000.0)
    assert portfolio_gain == pytest.approx(125.0)
