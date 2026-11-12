"""End-to-end synthetic broker portfolio regression (no user data/network).

Exercises production holdings, cash reconstruction, price-cache valuation and
external-flow accounting against one independent, hand-calculated ledger.
The existing tests/conftest.py::accounting_engine fixture supplies a temporary
SQLite database and patches holdings and broker_analytics database engines.
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from finance_tracker import broker_analytics, valuation
from finance_tracker.holdings import reconstruct_holdings
from finance_tracker.market_data.price_cache import upsert_cached_price

from .conftest import insert_broker_transaction


AS_OF = date(2026, 3, 31)


@pytest.fixture()
def synthetic_portfolio(accounting_engine, monkeypatch: pytest.MonkeyPatch):
    """Seed a self-contained two-security portfolio with known closing NAV.

    External funding: 10,000 + 400 - 300 = 10,100 EUR
    Cash: 10,000 - 1,000 - 500 + 40 - 10 - 5 + 260 - 300 + 400 = 8,885
    Holdings: 8 shares A @ 130 = 1,040; 5 shares B @ 120 = 600
    Cost basis: A 800; B 500; unrealized gain = 340
    Total: 8,885 + 1,640 = 10,525 EUR
    Investor profit: 10,525 - 10,100 = 425 EUR
    """
    monkeypatch.setattr(valuation, "engine", accounting_engine)

    with accounting_engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO instruments (id, isin, name, instrument_type, currency)
            VALUES (2, 'TEST00000002', 'Synthetic Fund', 'etf', 'EUR')
        """))
        connection.execute(text("""
            CREATE TABLE security_prices (
                id INTEGER PRIMARY KEY,
                instrument_id INTEGER NOT NULL,
                price_date DATE NOT NULL,
                price REAL NOT NULL,
                currency TEXT NOT NULL,
                source TEXT NOT NULL,
                retrieved_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(instrument_id, price_date, source)
            )
        """))
        for instrument_id, price in ((1, 130.0), (2, 120.0)):
            upsert_cached_price(
                connection, instrument_id, AS_OF, price, "EUR", "yahoo"
            )

    ledger = [
        # booking_date, type, cash movement, quantity, instrument
        ("2026-01-01", "deposit", 10000.0, None, None),
        ("2026-01-05", "buy", -1000.0, 10.0, 1),
        ("2026-01-06", "buy", -500.0, 5.0, 2),
        ("2026-02-01", "dividend", 40.0, None, None),
        ("2026-02-02", "fee", -10.0, None, None),
        ("2026-02-03", "tax", -5.0, None, None),
        ("2026-02-04", "sell", 260.0, -2.0, 1),
        ("2026-03-01", "withdrawal", -300.0, None, None),
        ("2026-03-05", "deposit", 400.0, None, None),
    ]
    for booking_date, transaction_type, amount, quantity, instrument_id in ledger:
        insert_broker_transaction(
            accounting_engine,
            booking_date=booking_date,
            transaction_type=transaction_type,
            amount=amount,
            quantity=quantity,
            instrument_id=instrument_id,
        )
    return accounting_engine


def test_portfolio_has_exactly_the_expected_synthetic_transactions(synthetic_portfolio):
    with synthetic_portfolio.connect() as connection:
        count, signed_cash = connection.execute(text("""
            SELECT COUNT(*), SUM(amount) FROM broker_transactions
            WHERE account_id = 1
        """)).one()
    assert count == 9
    assert signed_cash == pytest.approx(8885.0)


def test_holdings_quantities_and_cost_basis_after_partial_sale(synthetic_portfolio):
    holdings = reconstruct_holdings(account_id=1, as_of_date=AS_OF, strict=True)
    assert set(holdings["instrument_id"]) == {1, 2}
    by_id = holdings.set_index("instrument_id")
    assert by_id.loc[1, "quantity"] == pytest.approx(8.0)
    assert by_id.loc[1, "cost_basis"] == pytest.approx(800.0)
    assert by_id.loc[1, "average_cost"] == pytest.approx(100.0)
    assert by_id.loc[2, "quantity"] == pytest.approx(5.0)
    assert by_id.loc[2, "cost_basis"] == pytest.approx(500.0)
    assert by_id.loc[2, "average_cost"] == pytest.approx(100.0)
    assert holdings["cost_basis"].sum() == pytest.approx(1300.0)


def test_holdings_as_of_date_do_not_include_future_sale(synthetic_portfolio):
    prior = reconstruct_holdings(1, as_of_date=date(2026, 2, 3), strict=True)
    by_id = prior.set_index("instrument_id")
    assert by_id.loc[1, "quantity"] == pytest.approx(10.0)
    assert by_id.loc[1, "cost_basis"] == pytest.approx(1000.0)
    after = reconstruct_holdings(1, as_of_date=date(2026, 2, 4), strict=True)
    assert after.set_index("instrument_id").loc[1, "quantity"] == pytest.approx(8.0)


@pytest.mark.parametrize(
    ("as_of", "expected_cash"),
    [
        (date(2026, 1, 1), 10000.0),
        (date(2026, 1, 6), 8500.0),
        (date(2026, 2, 3), 8525.0),
        (date(2026, 2, 4), 8785.0),
        (date(2026, 3, 1), 8485.0),
        (AS_OF, 8885.0),
    ],
)
def test_cash_ledger_reconciles_at_each_checkpoint(
    synthetic_portfolio, as_of, expected_cash
):
    result = broker_analytics.reconstruct_broker_cash(1, as_of)
    assert result["complete"] is True
    assert result["source"] == "transaction_start"
    assert result["cash_value"] == pytest.approx(expected_cash)


def test_market_valuation_uses_cached_prices_without_network(synthetic_portfolio):
    result = valuation.value_broker_account_at_date(1, AS_OF)
    assert result is not None
    assert result["complete"] is True
    assert result["position_count"] == 2
    assert result["missing_prices"] == 0
    assert result["market_value"] == pytest.approx(1640.0)


def test_full_portfolio_nav_and_cash_reconcile(synthetic_portfolio):
    result = broker_analytics.value_broker_total_at_date(1, AS_OF)
    assert result is not None
    assert result["complete"] is True
    assert result["securities_value"] == pytest.approx(1640.0)
    assert result["cash_value"] == pytest.approx(8885.0)
    assert result["total_value"] == pytest.approx(10525.0)
    assert result["total_value"] == pytest.approx(
        result["securities_value"] + result["cash_value"]
    )


def test_only_deposits_and_withdrawals_are_external_flows(synthetic_portfolio):
    flows = broker_analytics._load_external_cash_flows(
        account_id=1,
        start_date=date(2026, 1, 1),
        end_date=AS_OF,
        include_start=True,
    )
    assert flows == [
        (date(2026, 1, 1), -10000.0),
        (date(2026, 3, 1), 300.0),
        (date(2026, 3, 5), -400.0),
    ]
    assert -sum(amount for _, amount in flows) == pytest.approx(10100.0)


def test_profit_reconciles_from_independent_accounting_components(synthetic_portfolio):
    nav = broker_analytics.value_broker_total_at_date(1, AS_OF)
    assert nav is not None
    # 340 unrealized + 60 realized + 40 dividends - 10 fee - 5 tax.
    realized_gain = 260.0 - (2.0 * 100.0)
    components = 340.0 + realized_gain + 40.0 - 10.0 - 5.0
    investor_profit = nav["total_value"] - 10100.0
    assert investor_profit == pytest.approx(425.0)
    assert investor_profit == pytest.approx(components)


def test_missing_second_instrument_price_marks_valuation_incomplete(synthetic_portfolio):
    with synthetic_portfolio.begin() as connection:
        connection.execute(text("DELETE FROM security_prices WHERE instrument_id = 2"))
    result = broker_analytics.value_broker_total_at_date(1, AS_OF)
    assert result is not None
    assert result["complete"] is False
    assert result["missing_prices"] == 1
    assert result["securities_value"] == pytest.approx(1040.0)
    assert result["cash_value"] == pytest.approx(8885.0)
    # Partial valuation must not be mistaken for a fully reconciled NAV.
