"""Synthetic regression tests for the production forecast and snapshot functions."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import text

from finance_tracker import broker_forecast


@pytest.fixture()
def forecast_engine(accounting_engine, monkeypatch):
    """Extend the isolated accounting DB with the forecast snapshot schema."""
    with accounting_engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE broker_forecast_snapshots (
                id INTEGER PRIMARY KEY,
                forecast_date DATE NOT NULL,
                horizon_years INTEGER NOT NULL,
                inflation_rate REAL NOT NULL,
                savings_lookback_months INTEGER NOT NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        connection.execute(text("""
            CREATE TABLE broker_forecast_snapshot_accounts (
                id INTEGER PRIMARY KEY,
                snapshot_id INTEGER NOT NULL,
                account_id INTEGER NOT NULL,
                account_key TEXT NOT NULL,
                account_name TEXT NOT NULL,
                valuation_date DATE NOT NULL,
                current_value REAL NOT NULL,
                average_monthly_savings REAL NOT NULL,
                savings_months INTEGER NOT NULL,
                FOREIGN KEY(snapshot_id) REFERENCES broker_forecast_snapshots(id)
                    ON DELETE CASCADE,
                FOREIGN KEY(account_id) REFERENCES accounts(id)
            )
        """))
        connection.execute(text("""
            CREATE TABLE broker_forecast_snapshot_points (
                id INTEGER PRIMARY KEY,
                snapshot_account_id INTEGER NOT NULL,
                scenario_rate REAL NOT NULL,
                month_index INTEGER NOT NULL,
                forecast_date DATE NOT NULL,
                projected_value REAL NOT NULL,
                FOREIGN KEY(snapshot_account_id)
                    REFERENCES broker_forecast_snapshot_accounts(id) ON DELETE CASCADE,
                UNIQUE(snapshot_account_id, scenario_rate, month_index)
            )
        """))
    monkeypatch.setattr(broker_forecast, "engine", accounting_engine)
    return accounting_engine


def _forecast_inputs(*, current_value=1000.0, savings=100.0,
                     start=date(2026, 1, 1), horizon=1, inflation=0.02):
    """Build a realistic single-account summary and all production scenarios."""
    accounts = pd.DataFrame([{
        "account_id": 1,
        "account_key": "test_account",
        "account_name": "Synthetic Broker Account",
        "valuation_date": start,
        "current_value": current_value,
        "average_monthly_savings": savings,
        "savings_months": 12,
        "valuation_complete": True,
    }])
    paths = []
    for annual_return in broker_forecast.FORECAST_RATES:
        path = broker_forecast.calculate_forecast_path(
            current_value=current_value,
            average_monthly_savings=savings,
            forecast_date=start,
            horizon_years=horizon,
            annual_return=annual_return,
            inflation_rate=inflation,
        )
        path["account_id"] = 1
        path["account_key"] = "test_account"
        path["account_name"] = "Synthetic Broker Account"
        paths.append(path)
    return accounts, pd.concat(paths, ignore_index=True)


def _save_snapshot(accounts, points, *, start=date(2026, 1, 1), horizon=1,
                   inflation=0.02, lookback=12):
    return broker_forecast.save_forecast_snapshot(
        account_summary=accounts,
        forecast_points=points,
        forecast_date=start,
        horizon_years=horizon,
        inflation_rate=inflation,
        lookback_months=lookback,
    )


def test_zero_return_with_flat_contributions():
    path = broker_forecast.calculate_forecast_path(
        current_value=1000, average_monthly_savings=100,
        forecast_date=date(2026, 1, 1), horizon_years=1,
        annual_return=0, inflation_rate=0,
    )
    assert len(path) == 13
    assert path["month_index"].tolist() == list(range(13))
    assert path.iloc[0]["projected_value"] == pytest.approx(1000)
    assert path.iloc[1]["projected_value"] == pytest.approx(1100)
    assert path.iloc[12]["projected_value"] == pytest.approx(2200)
    assert path.iloc[12]["forecast_date"] == date(2027, 1, 1)


def test_effective_annual_return_is_not_divided_by_twelve():
    path = broker_forecast.calculate_forecast_path(
        current_value=1000, average_monthly_savings=0,
        forecast_date=date(2026, 1, 1), horizon_years=1,
        annual_return=0.12,
    )
    assert path.iloc[12]["projected_value"] == pytest.approx(1120)


def test_contributions_escalate_after_twelve_months():
    path = broker_forecast.calculate_forecast_path(
        current_value=0, average_monthly_savings=100,
        forecast_date=date(2026, 1, 1), horizon_years=2,
        annual_return=0, inflation_rate=0.10,
    )
    assert path.iloc[12]["monthly_savings"] == pytest.approx(100)
    assert path.iloc[13]["monthly_savings"] == pytest.approx(110)
    assert path.iloc[24]["projected_value"] == pytest.approx(2520)


@pytest.mark.parametrize("horizon,annual_return", [(0, 0.05), (1, -1.0), (1, -1.5)])
def test_invalid_forecast_parameters(horizon, annual_return):
    with pytest.raises(ValueError):
        broker_forecast.calculate_forecast_path(
            current_value=1000, average_monthly_savings=100,
            forecast_date=date(2026, 1, 1), horizon_years=horizon,
            annual_return=annual_return,
        )


def test_monthly_savings_excludes_internal_transfers_and_counts_zero_months(forecast_engine):
    with forecast_engine.begin() as connection:
        for booking_date, amount, subtype in [
            ("2026-01-05", 300.0, None),
            ("2026-01-08", 900.0, "internal_transfer_candidate"),
            ("2026-02-05", 600.0, None),
            ("2026-03-05", -100.0, None),
        ]:
            connection.execute(text("""
                INSERT INTO broker_transactions (
                    account_id, source_file_id, booking_date, transaction_type,
                    transaction_subtype, amount
                ) VALUES (1, 1, :booking_date, 'deposit', :subtype, :amount)
            """), dict(booking_date=booking_date, amount=amount, subtype=subtype))
    average, months = broker_forecast.calculate_average_monthly_savings(
        account_id=1, valuation_date=date(2026, 3, 31), lookback_months=12
    )
    assert months == 3
    assert average == pytest.approx(300.0)


def test_snapshot_save_and_read_preserves_inputs_and_endpoints(forecast_engine):
    accounts, points = _forecast_inputs(inflation=0.03)
    snapshot_id = _save_snapshot(accounts, points, inflation=0.03, lookback=6)
    with forecast_engine.connect() as connection:
        settings = connection.execute(text("""
            SELECT forecast_date, horizon_years, inflation_rate, savings_lookback_months
            FROM broker_forecast_snapshots WHERE id = :id
        """), {"id": snapshot_id}).mappings().one()
        saved_account = connection.execute(text("""
            SELECT account_key, current_value, average_monthly_savings, savings_months
            FROM broker_forecast_snapshot_accounts WHERE snapshot_id = :id
        """), {"id": snapshot_id}).mappings().one()
        point_count = connection.execute(text("""
            SELECT COUNT(*) FROM broker_forecast_snapshot_points p
            JOIN broker_forecast_snapshot_accounts a ON a.id = p.snapshot_account_id
            WHERE a.snapshot_id = :id
        """), {"id": snapshot_id}).scalar_one()
    assert settings["forecast_date"] == "2026-01-01"
    assert settings["horizon_years"] == 1
    assert settings["inflation_rate"] == pytest.approx(0.03)
    assert settings["savings_lookback_months"] == 6
    assert saved_account["account_key"] == "test_account"
    assert saved_account["current_value"] == pytest.approx(1000)
    assert saved_account["average_monthly_savings"] == pytest.approx(100)
    assert saved_account["savings_months"] == 12
    assert point_count == 3 * 13

    result = broker_forecast.load_forecast_snapshot_summary(
        current_account_summary=accounts, current_date=date(2027, 1, 1)
    )
    row = result.iloc[0]
    assert int(row["snapshot_id"]) == snapshot_id
    for rate, field in [(0.05, "forecast_5"), (0.07, "forecast_7"), (0.10, "forecast_10")]:
        expected = points.loc[
            points["scenario_rate"].eq(rate) & points["month_index"].eq(12),
            "projected_value",
        ].iloc[0]
        assert row[field] == pytest.approx(expected)
    assert row["predicted_base_current_date"] == pytest.approx(row["forecast_7"])
    assert row["actual_current_value"] == pytest.approx(1000)
    assert row["difference"] == pytest.approx(1000 - row["forecast_7"])
    assert row["difference_pct"] == pytest.approx(
        (1000 - row["forecast_7"]) / row["forecast_7"] * 100
    )


def test_second_snapshot_does_not_change_first_snapshot(forecast_engine):
    old_accounts, old_points = _forecast_inputs()
    old_id = _save_snapshot(old_accounts, old_points)
    before = broker_forecast.load_forecast_snapshot_summary(
        old_accounts, current_date=date(2027, 1, 1)
    ).set_index("snapshot_id")

    new_accounts, new_points = _forecast_inputs(current_value=5000, savings=250)
    new_id = _save_snapshot(new_accounts, new_points)
    assert new_id != old_id
    after = broker_forecast.load_forecast_snapshot_summary(
        new_accounts, current_date=date(2027, 1, 1)
    ).set_index("snapshot_id")

    assert len(after) == 2
    for field in ("forecast_5", "forecast_7", "forecast_10", "predicted_base_current_date"):
        assert after.loc[old_id, field] == pytest.approx(before.loc[old_id, field])
    # The comparison against current value is intentionally dynamic; saved projection is not.
    assert after.loc[old_id, "actual_current_value"] == pytest.approx(5000)


def test_snapshot_rejects_empty_inputs_without_writing(forecast_engine):
    accounts, points = _forecast_inputs()
    with pytest.raises(ValueError, match="No account forecast data"):
        _save_snapshot(accounts.iloc[0:0], points)
    with pytest.raises(ValueError, match="No forecast points"):
        _save_snapshot(accounts, points.iloc[0:0])
    with forecast_engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM broker_forecast_snapshots")).scalar_one() == 0


def test_forecast_aggregation_sums_accounts():
    _, points = _forecast_inputs(current_value=1000, savings=100)
    other = points.copy()
    other["account_id"] = 2
    other["projected_value"] *= 2
    other["monthly_savings"] *= 2
    combined = broker_forecast.aggregate_forecast_points(pd.concat([points, other]))
    assert len(combined) == 39
    base_month_12 = combined.loc[
        combined["scenario_rate"].eq(0.07) & combined["month_index"].eq(12)
    ].iloc[0]
    original = points.loc[
        points["scenario_rate"].eq(0.07) & points["month_index"].eq(12)
    ].iloc[0]
    assert base_month_12["projected_value"] == pytest.approx(3 * original["projected_value"])
    assert base_month_12["monthly_savings"] == pytest.approx(3 * original["monthly_savings"])
