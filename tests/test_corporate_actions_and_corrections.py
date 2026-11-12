"""Synthetic stock-split and correction-statement regression tests.

Uses the isolated `accounting_engine` fixture from tests/conftest.py.
No production account files or databases are accessed.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import text

from finance_tracker import corporate_actions, holdings, importer
from finance_tracker.holdings import reconstruct_holdings

from .conftest import insert_broker_transaction


@pytest.fixture
def synthetic_split(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid depending on changes to the real issuer action registry."""
    monkeypatch.setitem(
        corporate_actions.CORPORATE_ACTIONS,
        "TEST00000001",
        [{"date": date(2026, 2, 1), "type": "split", "ratio": 4.0,
          "source": "synthetic-test", "note": "Synthetic 4-for-1 split"}],
    )


def test_corporate_action_date_boundaries(synthetic_split) -> None:
    """Lower bound is exclusive, upper bound inclusive."""
    assert corporate_actions.get_corporate_actions(
        "TEST00000001", date(2026, 1, 31), date(2026, 2, 1)
    )[0]["ratio"] == 4.0
    assert corporate_actions.get_corporate_actions(
        "TEST00000001", date(2026, 2, 1), date(2026, 2, 2)
    ) == []
    assert corporate_actions.get_corporate_actions(
        "UNKNOWN00000", date(2026, 1, 1), date(2026, 3, 1)
    ) == []


def test_split_adjusts_quantity_without_changing_cost_basis(
    accounting_engine, synthetic_split
) -> None:
    insert_broker_transaction(
        accounting_engine, booking_date="2026-01-05", transaction_type="buy",
        quantity=10.0, amount=-1000.0, instrument_id=1,
    )
    before = reconstruct_holdings(1, as_of_date=date(2026, 1, 31)).iloc[0]
    after = reconstruct_holdings(1, as_of_date=date(2026, 2, 1)).iloc[0]
    assert before["quantity"] == pytest.approx(10.0)
    assert before["cost_basis"] == pytest.approx(1000.0)
    assert after["quantity"] == pytest.approx(40.0)
    assert after["cost_basis"] == pytest.approx(1000.0)
    assert after["average_cost"] == pytest.approx(25.0)


def test_buy_on_split_date_is_not_split_again(
    accounting_engine, synthetic_split
) -> None:
    insert_broker_transaction(
        accounting_engine, booking_date="2026-01-05", transaction_type="buy",
        quantity=10.0, amount=-1000.0, instrument_id=1,
    )
    insert_broker_transaction(
        accounting_engine, booking_date="2026-02-01", transaction_type="buy",
        quantity=2.0, amount=-50.0, instrument_id=1,
    )
    result = reconstruct_holdings(1, as_of_date=date(2026, 2, 2)).iloc[0]
    assert result["quantity"] == pytest.approx(42.0)
    assert result["cost_basis"] == pytest.approx(1050.0)
    assert result["average_cost"] == pytest.approx(25.0)


def test_sale_after_split_preserves_per_unit_cost(
    accounting_engine, synthetic_split
) -> None:
    insert_broker_transaction(
        accounting_engine, booking_date="2026-01-05", transaction_type="buy",
        quantity=10.0, amount=-1000.0, instrument_id=1,
    )
    insert_broker_transaction(
        accounting_engine, booking_date="2026-02-03", transaction_type="sell",
        quantity=-8.0, amount=240.0, instrument_id=1,
    )
    result = reconstruct_holdings(1, as_of_date=date(2026, 2, 4)).iloc[0]
    assert result["quantity"] == pytest.approx(32.0)
    assert result["cost_basis"] == pytest.approx(800.0)
    assert result["average_cost"] == pytest.approx(25.0)


def test_oversell_after_split_is_rejected(
    accounting_engine, synthetic_split
) -> None:
    insert_broker_transaction(
        accounting_engine, booking_date="2026-01-05", transaction_type="buy",
        quantity=2.0, amount=-200.0, instrument_id=1,
    )
    insert_broker_transaction(
        accounting_engine, booking_date="2026-02-03", transaction_type="sell",
        quantity=-9.0, amount=270.0, instrument_id=1,
    )
    with pytest.raises(ValueError, match="Cannot sell 9"):
        reconstruct_holdings(1, as_of_date=date(2026, 2, 4), strict=True)


@pytest.fixture
def correction_db(accounting_engine, monkeypatch: pytest.MonkeyPatch):
    """Extend existing fixture with the transfer link table used by importer."""
    monkeypatch.setattr(importer, "engine", accounting_engine)
    with accounting_engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE transfers (
                id INTEGER PRIMARY KEY,
                source_broker_transaction_id INTEGER,
                destination_broker_transaction_id INTEGER
            )
        """))
        conn.execute(text("""
            INSERT INTO source_files (id, account_id, filename, sha256)
            VALUES (2, 1, 'synthetic_correction.pdf', 'correction-hash')
        """))
    return accounting_engine


def _add_broker_row(engine, source_id: int, booking_date: str,
                    amount: float, quantity: float) -> int:
    with engine.begin() as conn:
        result = conn.execute(text("""
            INSERT INTO broker_transactions (
                account_id, source_file_id, instrument_id,
                booking_date, transaction_type, quantity, amount, parse_status
            ) VALUES (1, :source_id, 1, :booking_date, 'buy', :quantity, :amount, 'parsed')
        """), {"source_id": source_id, "booking_date": booking_date,
               "quantity": quantity, "amount": amount})
        return int(result.lastrowid)


def _supersede(engine, filename: str, dates: list[str]) -> None:
    """Invoke the actual importer replacement logic inside a transaction."""
    frame = pd.DataFrame({"booking_date": dates})
    with engine.begin() as conn:
        importer._supersede_previous_broker_statement(
            connection=conn, account_id=1, source_file_id=2,
            path=Path(filename), transaction_df=frame,
        )


def test_correction_replaces_original_rows_without_double_counting(
    correction_db,
) -> None:
    engine = correction_db
    original_id = _add_broker_row(engine, 1, "2026-01-05", -100.0, 1.0)
    _add_broker_row(engine, 1, "2026-01-10", -200.0, 2.0)
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO transfers (source_broker_transaction_id)
            VALUES (:transaction_id)
        """), {"transaction_id": original_id})
    _supersede(engine, "synthetic_correction.pdf", ["2026-01-05", "2026-01-10"])
    _add_broker_row(engine, 2, "2026-01-05", -150.0, 1.5)
    _add_broker_row(engine, 2, "2026-01-10", -200.0, 2.0)
    with engine.connect() as conn:
        originals = conn.execute(text(
            "SELECT COUNT(*) FROM broker_transactions WHERE source_file_id=1"
        )).scalar_one()
        matches = conn.execute(text("SELECT COUNT(*) FROM transfers")).scalar_one()
        retained_source = conn.execute(text(
            "SELECT COUNT(*) FROM source_files WHERE id=1"
        )).scalar_one()
    assert originals == 0
    assert matches == 0
    assert retained_source == 1  # audit trail retained
    result = reconstruct_holdings(1, as_of_date=date(2026, 1, 11)).iloc[0]
    assert result["quantity"] == pytest.approx(3.5)
    assert result["cost_basis"] == pytest.approx(350.0)


def test_non_correction_never_supersedes(correction_db) -> None:
    engine = correction_db
    _add_broker_row(engine, 1, "2026-01-05", -100.0, 1.0)
    _supersede(engine, "synthetic_statement.pdf", ["2026-01-05"])
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT COUNT(*) FROM broker_transactions WHERE source_file_id=1"
        )).scalar_one() == 1


def test_different_period_does_not_supersede(correction_db) -> None:
    engine = correction_db
    _add_broker_row(engine, 1, "2026-01-05", -100.0, 1.0)
    _add_broker_row(engine, 1, "2026-01-10", -200.0, 2.0)
    _supersede(engine, "synthetic_correction.pdf", ["2026-01-05", "2026-01-09"])
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT COUNT(*) FROM broker_transactions WHERE source_file_id=1"
        )).scalar_one() == 2


def test_empty_correction_does_not_delete_original(correction_db) -> None:
    engine = correction_db
    _add_broker_row(engine, 1, "2026-01-05", -100.0, 1.0)
    with engine.begin() as conn:
        importer._supersede_previous_broker_statement(
            conn, 1, 2, Path("synthetic_correction.pdf"), pd.DataFrame()
        )
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT COUNT(*) FROM broker_transactions WHERE source_file_id=1"
        )).scalar_one() == 1
