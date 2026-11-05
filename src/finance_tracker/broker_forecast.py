from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import text

from finance_tracker.broker_analytics import (
    build_broker_total_value_history,
    load_latest_broker_data_date,
    value_broker_total_at_date,
)
from finance_tracker.db import engine


FORECAST_RATES = (
    0.05,
    0.07,
    0.10,
)

BASE_FORECAST_RATE = 0.07
DEFAULT_INFLATION_RATE = 0.02
DEFAULT_SAVINGS_LOOKBACK_MONTHS = 12


def ensure_forecast_tables() -> None:
    """Create forecast snapshot tables if they do not yet exist."""
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_forecast_snapshots (
                    id INTEGER PRIMARY KEY,
                    forecast_date DATE NOT NULL,
                    horizon_years INTEGER NOT NULL,
                    inflation_rate REAL NOT NULL,
                    savings_lookback_months INTEGER NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )

        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_forecast_snapshot_accounts (
                    id INTEGER PRIMARY KEY,
                    snapshot_id INTEGER NOT NULL,
                    account_id INTEGER NOT NULL,
                    account_key TEXT NOT NULL,
                    account_name TEXT NOT NULL,
                    valuation_date DATE NOT NULL,
                    current_value REAL NOT NULL,
                    average_monthly_savings REAL NOT NULL,
                    savings_months INTEGER NOT NULL,

                    FOREIGN KEY(snapshot_id)
                        REFERENCES broker_forecast_snapshots(id)
                        ON DELETE CASCADE,

                    FOREIGN KEY(account_id)
                        REFERENCES accounts(id)
                )
                """
            )
        )

        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS broker_forecast_snapshot_points (
                    id INTEGER PRIMARY KEY,
                    snapshot_account_id INTEGER NOT NULL,
                    scenario_rate REAL NOT NULL,
                    month_index INTEGER NOT NULL,
                    forecast_date DATE NOT NULL,
                    projected_value REAL NOT NULL,

                    FOREIGN KEY(snapshot_account_id)
                        REFERENCES broker_forecast_snapshot_accounts(id)
                        ON DELETE CASCADE,

                    UNIQUE(
                        snapshot_account_id,
                        scenario_rate,
                        month_index
                    )
                )
                """
            )
        )

        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS
                    ix_broker_forecast_snapshot_accounts_snapshot
                ON broker_forecast_snapshot_accounts(snapshot_id)
                """
            )
        )

        connection.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS
                    ix_broker_forecast_points_account_date
                ON broker_forecast_snapshot_points(
                    snapshot_account_id,
                    forecast_date
                )
                """
            )
        )


def _to_date(value: str | date) -> date:
    """Convert a database date to a date object."""
    if isinstance(value, date):
        return value

    return date.fromisoformat(str(value))


def _load_first_broker_transaction_date(account_id: int,end_date: date) -> date | None:
    """Return the first broker transaction date not after the end date."""
    with engine.connect() as connection:
        value = connection.execute(
            text(
                """
                SELECT MIN(booking_date)
                FROM broker_transactions
                WHERE account_id = :account_id
                  AND booking_date <= :end_date
                """
            ),
            {
                "account_id": account_id,
                "end_date": end_date.isoformat(),
            },
        ).scalar_one_or_none()

    if value is None:
        return None

    return _to_date(value)


def _load_account_key(account_id: int) -> str:
    """
    Load the configured account key.

    Args:
        account_id: Database account ID.

    Returns:
        Configured account key.
    """
    with engine.connect() as connection:
        value = connection.execute(
            text(
                """
                SELECT key
                FROM accounts
                WHERE id = :account_id
                """
            ),
            {
                "account_id": account_id,
            },
        ).scalar_one()

    return str(value)

def calculate_average_monthly_savings(account_id: int,
                                      valuation_date: date,
                                      lookback_months: int = DEFAULT_SAVINGS_LOOKBACK_MONTHS) -> tuple[float, int]:
    """
    Calculate average true external monthly contributions.

    Calendar months without deposits count as zero. Internal transfers are
    excluded. If less than the requested history exists, all available months
    are used.

    Args:
        account_id: Broker account database ID.
        valuation_date: Latest usable account date.
        lookback_months: Maximum number of calendar months.

    Returns:
        Average monthly contribution and number of months used.
    """
    if lookback_months < 1:
        raise ValueError(
            "lookback_months must be at least 1."
        )

    first_transaction_date = _load_first_broker_transaction_date(account_id=account_id, end_date=valuation_date)

    if first_transaction_date is None:
        return 0.0, 0

    end_period = pd.Period(valuation_date, freq="M")

    earliest_allowed_period = (end_period - (lookback_months - 1))

    first_available_period = pd.Period(first_transaction_date, freq="M")

    start_period = max(earliest_allowed_period, first_available_period)

    periods = pd.period_range(start=start_period, end=end_period, freq="M")

    if periods.empty:
        return 0.0, 0

    start_date = periods[0].start_time.date()

    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT
                    booking_date,
                    amount
                FROM broker_transactions
                WHERE account_id = :account_id
                  AND booking_date >= :start_date
                  AND booking_date <= :end_date
                  AND transaction_type = 'deposit'
                  AND COALESCE(
                      transaction_subtype,
                      ''
                  ) != 'internal_transfer_candidate'
                ORDER BY booking_date, id
                """
            ),
            {
                "account_id": account_id,
                "start_date": start_date.isoformat(),
                "end_date": valuation_date.isoformat(),
            },
        ).mappings().all()

    monthly = pd.Series(0.0, index=periods, dtype=float)

    for row in rows:
        amount = float(row["amount"] or 0.0 )

        if amount <= 0:
            continue

        period = pd.Period(_to_date(row["booking_date"]),freq="M")

        if period in monthly.index:
            monthly.loc[period] += amount

    return float(monthly.mean()), int(len(monthly))


def _forecast_dates(start_date: date, horizon_years: int) -> list[date]:
    """Create monthly forecast dates including the starting date."""
    months = horizon_years * 12

    start = pd.Timestamp(start_date)

    return [(start+ pd.DateOffset(months=month)).date() for month in range(months + 1)]


def calculate_forecast_path(current_value: float,
                            average_monthly_savings: float,
                            forecast_date: date,
                            horizon_years: int,
                            annual_return: float,
                            inflation_rate: float = DEFAULT_INFLATION_RATE,
                            ) -> pd.DataFrame:
    """
    Calculate one monthly forecast path.

    Investment returns compound monthly. The monthly savings amount increases
    by the inflation rate once every 12 months.

    Args:
        current_value: Starting portfolio value.
        average_monthly_savings: Current average monthly contribution.
        forecast_date: Forecast starting date.
        horizon_years: Forecast horizon.
        annual_return: Nominal annual investment return.
        inflation_rate: Annual contribution increase.

    Returns:
        Monthly projected values.
    """
    if horizon_years < 1:
        raise ValueError("horizon_years must be positive.")

    if annual_return <= -1.0:
        raise ValueError("annual_return must be greater than -100%.")

    monthly_return = ((1.0 + annual_return)** (1.0 / 12.0) - 1.0)

    dates = _forecast_dates(start_date=forecast_date,
                            horizon_years=horizon_years,)

    rows = [
        {"forecast_date": dates[0],
         "month_index": 0,
         "projected_value": float(current_value),
         "monthly_savings": float(average_monthly_savings),
         "scenario_rate": float(annual_return),
        }
    ]

    value = float(current_value)

    for month_index in range(1,len(dates)):
        contribution_year = ((month_index - 1)// 12)

        monthly_savings = (average_monthly_savings * (1.0 + inflation_rate) ** contribution_year)

        value = (value * (1.0 + monthly_return) + monthly_savings)

        rows.append(
            {
                "forecast_date": dates[month_index],
                "month_index": month_index,
                "projected_value": float(value),
                "monthly_savings": float(monthly_savings),
                "scenario_rate": float(annual_return),
            }
        )

    return pd.DataFrame(rows)


def build_account_history(
    broker_accounts: pd.DataFrame,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """
    Build account-level broker history for stacked plotting.

    Args:
        broker_accounts: Active broker accounts.
        start_date: Historical start.
        end_date: Historical end.

    Returns:
        Long-form account history.
    """
    frames = []

    for account in broker_accounts.itertuples(index=False):
        history = build_broker_total_value_history(account_id=int(account.id),
                                                   start_date=start_date,
                                                   end_date=end_date)

        if history.empty:
            continue

        current = history[
            [
                "date",
                "total_value",
                "complete",
            ]
        ].copy()

        current["account_id"] = int(account.id)

        account_key = _load_account_key(int(account.id))

        current["account_key"] = account_key

        current["account_name"] = str(account.name)

        frames.append(current)

    if not frames:
        return pd.DataFrame()

    result = pd.concat(frames, ignore_index=True)

    result["date"] = pd.to_datetime(result["date"]).dt.date

    result["total_value"] = pd.to_numeric(result["total_value"],errors="coerce")

    return result.sort_values(["date", "account_id", ]).reset_index(drop=True)


def build_live_forecast(broker_accounts: pd.DataFrame,
                        requested_end_date: date,
                        horizon_years: int,
                        inflation_rate: float = DEFAULT_INFLATION_RATE,
                        lookback_months: int = DEFAULT_SAVINGS_LOOKBACK_MONTHS,
                        ) -> tuple[pd.DataFrame, pd.DataFrame, date | None]:
    """
    Build live forecasts for every active account.

    Args:
        broker_accounts: Active broker accounts.
        requested_end_date: Dashboard end date.
        horizon_years: Selected forecast horizon.
        inflation_rate: Annual savings escalation.
        lookback_months: Maximum savings-history window.

    Returns:
        Account summary, forecast points and common forecast start date.
    """
    account_rows = []

    for account in broker_accounts.itertuples(
        index=False
    ):
        account_id = int(account.id)

        valuation_date = load_latest_broker_data_date(account_id=account_id,
                                                      requested_end=requested_end_date,)

        if valuation_date is None:
            continue

        valuation = value_broker_total_at_date(account_id=account_id, valuation_date=valuation_date)

        if valuation is None:
            continue

        average_savings, months_used = (calculate_average_monthly_savings(account_id=account_id,
                                                                          valuation_date=valuation_date,
                                                                          lookback_months=lookback_months))

        account_key = _load_account_key(account_id)

        account_rows.append({"account_id": account_id,
                             "account_key": account_key,
                             "account_name": str(account.name),
                             "valuation_date": valuation_date,
                             "current_value": float(valuation["total_value"]),
                             "average_monthly_savings": float(average_savings),
                             "savings_months": int(months_used),
                             "valuation_complete": bool(valuation.get("complete",False))
                             })

    if not account_rows:
        return pd.DataFrame(), pd.DataFrame(), None

    account_summary = pd.DataFrame(account_rows)

    forecast_date = max(account_summary["valuation_date"])

    forecast_frames = []

    for row in account_summary.itertuples(index=False):
        for annual_return in FORECAST_RATES:
            forecast = calculate_forecast_path(current_value=float(row.current_value),
                                               average_monthly_savings=float(row.average_monthly_savings),
                                               forecast_date=forecast_date,
                                               horizon_years=horizon_years,
                                               annual_return=annual_return,
                                               inflation_rate=inflation_rate)

            forecast["account_id"] = int(row.account_id)

            forecast["account_key"] = str(row.account_key)

            forecast["account_name"] = str(row.account_name)

            forecast_frames.append(forecast)

    forecast_points = pd.concat(forecast_frames,ignore_index=True)

    return account_summary,forecast_points,forecast_date


def aggregate_forecast_points(
    forecast_points: pd.DataFrame,
) -> pd.DataFrame:
    """
    Aggregate account forecasts into total portfolio forecasts.

    Args:
        forecast_points: Account forecast points.

    Returns:
        Total forecast paths by scenario.
    """
    if forecast_points.empty:
        return pd.DataFrame()

    return (
        forecast_points.groupby(
            [
                "forecast_date",
                "month_index",
                "scenario_rate",
            ],
            as_index=False,
        )
        .agg(
            projected_value=(
                "projected_value",
                "sum",
            ),
            monthly_savings=(
                "monthly_savings",
                "sum",
            ),
        )
        .sort_values(
            [
                "scenario_rate",
                "month_index",
            ]
        )
        .reset_index(
            drop=True
        )
    )


def build_forecast_summary(
    account_summary: pd.DataFrame,
    forecast_points: pd.DataFrame,
    horizon_years: int,
) -> pd.DataFrame:
    """
    Build account and total forecast endpoint summary.

    Args:
        account_summary: Current account values and savings rates.
        forecast_points: Monthly account forecast paths.
        horizon_years: Selected horizon.

    Returns:
        Display-oriented forecast summary.
    """
    if (
        account_summary.empty
        or forecast_points.empty
    ):
        return pd.DataFrame()

    final_month = (
        horizon_years
        * 12
    )

    final_points = forecast_points[
        forecast_points[
            "month_index"
        ].eq(
            final_month
        )
    ].copy()

    pivot = final_points.pivot_table(
        index=[
            "account_id",
            "account_name",
        ],
        columns="scenario_rate",
        values="projected_value",
        aggfunc="first",
    ).reset_index()

    result = account_summary.merge(
        pivot,
        on=[
            "account_id",
            "account_name",
        ],
        how="left",
    )

    result = result.rename(
        columns={
            0.05: "forecast_5",
            0.07: "forecast_7",
            0.10: "forecast_10",
        }
    )

    total_row = {
        "account_id": None,
        "account_key": "total",
        "account_name": "Total",
        "valuation_date": result[
            "valuation_date"
        ].max(),
        "current_value": float(
            result[
                "current_value"
            ].sum()
        ),
        "average_monthly_savings": float(
            result[
                "average_monthly_savings"
            ].sum()
        ),
        "savings_months": None,
        "valuation_complete": bool(
            result[
                "valuation_complete"
            ].all()
        ),
        "forecast_5": float(
            result[
                "forecast_5"
            ].sum()
        ),
        "forecast_7": float(
            result[
                "forecast_7"
            ].sum()
        ),
        "forecast_10": float(
            result[
                "forecast_10"
            ].sum()
        ),
    }

    result = pd.concat(
        [
            result,
            pd.DataFrame(
                [
                    total_row
                ]
            ),
        ],
        ignore_index=True,
    )

    return result


def save_forecast_snapshot(
    account_summary: pd.DataFrame,
    forecast_points: pd.DataFrame,
    forecast_date: date,
    horizon_years: int,
    inflation_rate: float = DEFAULT_INFLATION_RATE,
    lookback_months: int = DEFAULT_SAVINGS_LOOKBACK_MONTHS,
) -> int:
    """
    Persist a complete monthly forecast snapshot.

    Args:
        account_summary: Current account forecast inputs.
        forecast_points: Monthly forecast paths.
        forecast_date: Common forecast starting date.
        horizon_years: Saved forecast horizon.
        inflation_rate: Annual savings escalation.
        lookback_months: Savings lookback setting.

    Returns:
        Created snapshot ID.
    """
    ensure_forecast_tables()

    if account_summary.empty:
        raise ValueError(
            "No account forecast data is available."
        )

    if forecast_points.empty:
        raise ValueError(
            "No forecast points are available."
        )

    with engine.begin() as connection:
        result = connection.execute(
            text(
                """
                INSERT INTO broker_forecast_snapshots (
                    forecast_date,
                    horizon_years,
                    inflation_rate,
                    savings_lookback_months
                )
                VALUES (
                    :forecast_date,
                    :horizon_years,
                    :inflation_rate,
                    :savings_lookback_months
                )
                """
            ),
            {
                "forecast_date": (
                    forecast_date.isoformat()
                ),
                "horizon_years": (
                    horizon_years
                ),
                "inflation_rate": (
                    inflation_rate
                ),
                "savings_lookback_months": (
                    lookback_months
                ),
            },
        )

        if result.lastrowid is None:
            raise RuntimeError(
                "Unable to create forecast snapshot."
            )

        snapshot_id = int(
            result.lastrowid
        )

        account_snapshot_ids = {}

        for row in account_summary.itertuples(
            index=False
        ):
            account_result = connection.execute(
                text(
                    """
                    INSERT INTO broker_forecast_snapshot_accounts (
                        snapshot_id,
                        account_id,
                        account_key,
                        account_name,
                        valuation_date,
                        current_value,
                        average_monthly_savings,
                        savings_months
                    )
                    VALUES (
                        :snapshot_id,
                        :account_id,
                        :account_key,
                        :account_name,
                        :valuation_date,
                        :current_value,
                        :average_monthly_savings,
                        :savings_months
                    )
                    """
                ),
                {
                    "snapshot_id": snapshot_id,
                    "account_id": int(
                        row.account_id
                    ),
                    "account_key": str(
                        row.account_key
                    ),
                    "account_name": str(
                        row.account_name
                    ),
                    "valuation_date": (
                        row.valuation_date.isoformat()
                    ),
                    "current_value": float(
                        row.current_value
                    ),
                    "average_monthly_savings": float(
                        row.average_monthly_savings
                    ),
                    "savings_months": int(
                        row.savings_months
                    ),
                },
            )

            if account_result.lastrowid is None:
                raise RuntimeError(
                    "Unable to create forecast account snapshot."
                )

            account_snapshot_ids[
                int(
                    row.account_id
                )
            ] = int(
                account_result.lastrowid
            )

        point_rows = []

        for row in forecast_points.itertuples(
            index=False
        ):
            point_rows.append(
                {
                    "snapshot_account_id": (
                        account_snapshot_ids[
                            int(
                                row.account_id
                            )
                        ]
                    ),
                    "scenario_rate": float(
                        row.scenario_rate
                    ),
                    "month_index": int(
                        row.month_index
                    ),
                    "forecast_date": (
                        row.forecast_date.isoformat()
                    ),
                    "projected_value": float(
                        row.projected_value
                    ),
                }
            )

        connection.execute(
            text(
                """
                INSERT INTO broker_forecast_snapshot_points (
                    snapshot_account_id,
                    scenario_rate,
                    month_index,
                    forecast_date,
                    projected_value
                )
                VALUES (
                    :snapshot_account_id,
                    :scenario_rate,
                    :month_index,
                    :forecast_date,
                    :projected_value
                )
                """
            ),
            point_rows,
        )

    return snapshot_id


def _load_snapshot_base_projection(
    connection,
    snapshot_id: int,
    comparison_date: date,
) -> float | None:
    """Load saved 7% projection closest to a comparison date."""
    account_rows = connection.execute(
        text(
            """
            SELECT id
            FROM broker_forecast_snapshot_accounts
            WHERE snapshot_id = :snapshot_id
            """
        ),
        {
            "snapshot_id": snapshot_id,
        },
    ).scalars().all()

    if not account_rows:
        return None

    total = 0.0

    for snapshot_account_id in account_rows:
        row = connection.execute(
            text(
                """
                SELECT projected_value
                FROM broker_forecast_snapshot_points
                WHERE snapshot_account_id = :snapshot_account_id
                  AND ABS(
                      scenario_rate - :scenario_rate
                  ) < 0.000001
                ORDER BY ABS(
                    JULIANDAY(forecast_date)
                    - JULIANDAY(:comparison_date)
                )
                LIMIT 1
                """
            ),
            {
                "snapshot_account_id": int(
                    snapshot_account_id
                ),
                "scenario_rate": (
                    BASE_FORECAST_RATE
                ),
                "comparison_date": (
                    comparison_date.isoformat()
                ),
            },
        ).mappings().first()

        if row is None:
            return None

        total += float(
            row["projected_value"]
        )

    return float(
        total
    )


def load_forecast_snapshot_summary(
    current_account_summary: pd.DataFrame,
    current_date: date,
    limit: int = 20,
) -> pd.DataFrame:
    """
    Load saved forecast snapshots with current-vs-predicted comparison.

    The comparison uses the saved 7% base-case forecast for the month nearest
    to the current live valuation date.

    Args:
        current_account_summary: Current account values.
        current_date: Current forecast valuation date.
        limit: Maximum snapshots.

    Returns:
        Snapshot summary.
    """
    ensure_forecast_tables()

    if current_account_summary.empty:
        current_total = None
    else:
        current_total = float(
            current_account_summary[
                "current_value"
            ].sum()
        )

    with engine.connect() as connection:
        snapshots = connection.execute(
            text(
                """
                SELECT
                    id,
                    forecast_date,
                    horizon_years,
                    inflation_rate,
                    created_at
                FROM broker_forecast_snapshots
                ORDER BY id DESC
                LIMIT :limit
                """
            ),
            {
                "limit": limit,
            },
        ).mappings().all()

        rows = []

        for snapshot in snapshots:
            snapshot_id = int(
                snapshot["id"]
            )

            endpoint_rows = connection.execute(
                text(
                    """
                    SELECT
                        p.scenario_rate,
                        SUM(p.projected_value) AS projected_value
                    FROM broker_forecast_snapshot_points p
                    JOIN broker_forecast_snapshot_accounts a
                        ON a.id = p.snapshot_account_id
                    WHERE a.snapshot_id = :snapshot_id
                      AND p.month_index = (
                          SELECT MAX(p2.month_index)
                          FROM broker_forecast_snapshot_points p2
                          JOIN broker_forecast_snapshot_accounts a2
                              ON a2.id = p2.snapshot_account_id
                          WHERE a2.snapshot_id = :snapshot_id
                      )
                    GROUP BY p.scenario_rate
                    """
                ),
                {
                    "snapshot_id": snapshot_id,
                },
            ).mappings().all()

            endpoint_map = {
                round(float(row["scenario_rate"]), 4,): float(row["projected_value"]) for row in endpoint_rows
            }

            predicted_now = (
                _load_snapshot_base_projection(
                    connection=connection,
                    snapshot_id=snapshot_id,
                    comparison_date=current_date,
                )
            )

            difference = None
            difference_pct = None

            if (
                current_total is not None
                and predicted_now is not None
                and predicted_now != 0
            ):
                difference = (current_total - predicted_now)

                difference_pct = (difference / predicted_now * 100.0)

            rows.append(
                {
                    "snapshot_id": snapshot_id,
                    "forecast_date": _to_date(snapshot["forecast_date"]),
                    "horizon_years": int(snapshot["horizon_years"]),
                    "forecast_5": endpoint_map.get(0.05),
                    "forecast_7": endpoint_map.get(0.07),
                    "forecast_10": endpoint_map.get(0.10),
                    "predicted_base_current_date": predicted_now,
                    "actual_current_value": current_total,
                    "difference": difference,
                    "difference_pct": difference_pct,
                    "created_at": snapshot["created_at"],
                }
            )

    return pd.DataFrame(rows)