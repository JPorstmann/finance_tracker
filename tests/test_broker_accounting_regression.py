from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from finance_tracker import broker_analytics
from finance_tracker.holdings import reconstruct_holdings

from .conftest import insert_broker_transaction


def test_holdings_reconstruction_uses_average_cost(accounting_engine) -> None:
    """A partial sale must preserve the average acquisition cost."""
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-01-02",
        transaction_type="buy",
        amount=-1000.0,
        quantity=10.0,
        instrument_id=1,
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-02-02",
        transaction_type="buy",
        amount=-600.0,
        quantity=5.0,
        instrument_id=1,
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-03-02",
        transaction_type="sell",
        amount=650.0,
        quantity=-5.0,
        instrument_id=1,
    )

    result = reconstruct_holdings(account_id=1)

    assert len(result) == 1

    holding = result.iloc[0]

    assert holding["quantity"] == pytest.approx(10.0)
    assert holding["cost_basis"] == pytest.approx(1066.6666666667)
    assert holding["average_cost"] == pytest.approx(106.6666666667)


def test_holdings_reconstruction_rejects_oversell(accounting_engine) -> None:
    """Strict reconstruction must fail if more units are sold than owned."""
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-01-02",
        transaction_type="buy",
        amount=-500.0,
        quantity=5.0,
        instrument_id=1,
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-02-02",
        transaction_type="sell",
        amount=700.0,
        quantity=-7.0,
        instrument_id=1,
    )

    with pytest.raises(ValueError, match=r"only 5\.0 reconstructed"):
        reconstruct_holdings(account_id=1, strict=True)


def test_cash_reconstruction_from_transaction_inception(accounting_engine) -> None:
    """All broker cash movements must reconcile from the opening deposit."""
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-01-01",
        transaction_type="deposit",
        amount=10000.0,
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-01-05",
        transaction_type="buy",
        amount=-9000.0,
        quantity=90.0,
        instrument_id=1,
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-02-01",
        transaction_type="dividend",
        amount=100.0,
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-02-02",
        transaction_type="fee",
        amount=-25.0,
    )

    result = broker_analytics.reconstruct_broker_cash(
        account_id=1,
        target_date=date(2026, 2, 2),
    )

    assert result["complete"] is True
    assert result["cash_value"] == pytest.approx(1075.0)
    assert result["source"] == "transaction_start"


def test_cash_reconstruction_uses_official_snapshot_anchor(accounting_engine) -> None:
    """Later cash must be reconstructed forward from an official snapshot."""
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-01-01",
        transaction_type="deposit",
        amount=10000.0,
    )

    with accounting_engine.begin() as connection:
        connection.exec_driver_sql(
            """
            INSERT INTO broker_snapshots (
                account_id,
                date,
                securities_value,
                cash_value,
                total_value,
                source
            )
            VALUES (
                1,
                '2026-03-31',
                9000.0,
                1000.0,
                10000.0,
                'statement'
            )
            """
        )

    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-04-05",
        transaction_type="dividend",
        amount=50.0,
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-04-06",
        transaction_type="fee",
        amount=-10.0,
    )

    result = broker_analytics.reconstruct_broker_cash(
        account_id=1,
        target_date=date(2026, 4, 6),
    )

    assert result["cash_value"] == pytest.approx(1040.0)
    assert result["source"] == "official_snapshot"
    assert result["anchor_date"] == date(2026, 3, 31)


def test_internal_transfer_candidate_is_not_external_performance_flow(
    accounting_engine,
) -> None:
    """Internal transfers must not alter invested capital or MWR cash flows."""
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-01-10",
        transaction_type="deposit",
        amount=1000.0,
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-02-10",
        transaction_type="deposit",
        amount=500.0,
        subtype="internal_transfer_candidate",
    )
    insert_broker_transaction(
        accounting_engine,
        booking_date="2026-03-10",
        transaction_type="withdrawal",
        amount=-200.0,
    )

    flows = broker_analytics._load_external_cash_flows(
        account_id=1,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 3, 31),
        include_start=True,
    )

    assert flows == [
        (date(2026, 1, 10), -1000.0),
        (date(2026, 3, 10), 200.0),
    ]


def test_income_cost_history_keeps_income_fees_and_tax_separate() -> None:
    """Income reporting must preserve the sign and category of each cash item."""
    transactions = pd.DataFrame(
        [
            {
                "booking_date": "2026-01-05",
                "transaction_type": "dividend",
                "transaction_subtype": None,
                "amount": 100.0,
                "fees": 0.0,
            },
            {
                "booking_date": "2026-01-06",
                "transaction_type": "buy",
                "transaction_subtype": None,
                "amount": -500.0,
                "fees": 5.0,
            },
            {
                "booking_date": "2026-01-07",
                "transaction_type": "tax",
                "transaction_subtype": "vorabpauschale",
                "amount": -20.0,
                "fees": 0.0,
            },
        ]
    )

    history = broker_analytics.build_broker_income_cost_history(transactions)

    assert len(history) == 1

    row = history.iloc[0]

    assert row["income"] == pytest.approx(100.0)
    assert row["fees"] == pytest.approx(-5.0)
    assert row["taxes"] == pytest.approx(-20.0)
    assert row["net_income"] == pytest.approx(75.0)


def test_xirr_returns_ten_percent_for_one_year_growth() -> None:
    """A 1000 EUR investment growing to 1100 EUR in one year is 10% MWR."""
    result = broker_analytics._xirr(
        [
            (date(2025, 1, 1), -1000.0),
            (date(2026, 1, 1), 1100.0),
        ]
    )

    assert result is not None
    assert result == pytest.approx(0.10, abs=1e-8)


def test_xirr_requires_positive_and_negative_cash_flows() -> None:
    """XIRR is undefined without at least one cash flow of each sign."""
    assert broker_analytics._xirr(
        [
            (date(2026, 1, 1), -1000.0),
            (date(2026, 2, 1), -100.0),
        ]
    ) is None
