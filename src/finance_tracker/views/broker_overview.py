from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from finance_tracker.allocation import (
    calculate_asset_allocation,
)
from finance_tracker.broker_analytics import (
    build_broker_income_cost_history,
    calculate_broker_overview_performance,
    calculate_broker_performance,
    load_current_broker_holdings,
    load_latest_broker_data_date,
    value_broker_total_at_date,
)
from finance_tracker.broker_forecast import (
    DEFAULT_INFLATION_RATE,
    DEFAULT_SAVINGS_LOOKBACK_MONTHS,
    FORECAST_RATES,
    aggregate_forecast_points,
    build_account_history,
    build_forecast_summary,
    build_live_forecast,
    load_forecast_snapshot_summary,
    save_forecast_snapshot,
)
from finance_tracker.formatter import (
    format_number,
)
from finance_tracker.plots import (
    create_asset_allocation_donut,
    create_broker_income_cost_chart,
    create_broker_top_holdings,
)
from finance_tracker.queries import (
    load_broker_transactions,
    load_instrument_metadata,
)


BROKER_ACCOUNT_TYPES = {
    "broker",
    "brokerage",
}


def _format_currency(
    value: float | None,
    decimal_comma: bool,
) -> str:
    """Format a monetary value."""
    if value is None:
        return "—"

    return (
        f"{format_number(value, decimal_comma)} €"
    )


def _format_percentage(
    value: float | None,
    decimal_comma: bool,
) -> str:
    """Format a percentage."""
    if value is None:
        return "—"

    sign = (
        "+"
        if value > 0
        else ""
    )

    return (
        f"{sign}"
        f"{format_number(value, decimal_comma)} %"
    )


def _filter_broker_accounts(
    accounts: pd.DataFrame,
) -> pd.DataFrame:
    """Return configured broker accounts."""
    if accounts.empty:
        return accounts

    return accounts[
        accounts["account_type"]
        .fillna("")
        .str.lower()
        .isin(
            BROKER_ACCOUNT_TYPES
        )
    ].copy()


def _filter_active_broker_accounts(
    broker_accounts: pd.DataFrame,
    end_date: date,
) -> pd.DataFrame:
    """Keep broker accounts with a usable valuation."""
    if broker_accounts.empty:
        return broker_accounts

    active_ids = []

    for account in broker_accounts.itertuples(
        index=False
    ):
        valuation_date = load_latest_broker_data_date(
            account_id=int(
                account.id
            ),
            requested_end=end_date,
        )

        if valuation_date is None:
            continue

        valuation = value_broker_total_at_date(
            account_id=int(
                account.id
            ),
            valuation_date=valuation_date,
        )

        if valuation is not None:
            active_ids.append(
                int(
                    account.id
                )
            )

    return broker_accounts[
        broker_accounts[
            "id"
        ].astype(
            int
        ).isin(
            active_ids
        )
    ].copy()


def _load_combined_holdings(
    broker_accounts: pd.DataFrame,
    valuation_date: date,
) -> pd.DataFrame:
    """Load and combine current holdings."""
    frames = []

    for account in broker_accounts.itertuples(
        index=False
    ):
        account_date = load_latest_broker_data_date(
            account_id=int(
                account.id
            ),
            requested_end=valuation_date,
        )

        if account_date is None:
            continue

        holdings = load_current_broker_holdings(
            account_id=int(
                account.id
            ),
            valuation_date=account_date,
        )

        if holdings.empty:
            continue

        holdings[
            "account_id"
        ] = int(
            account.id
        )

        holdings[
            "account_name"
        ] = account.name

        frames.append(
            holdings
        )

    if not frames:
        return pd.DataFrame()

    combined = pd.concat(
        frames,
        ignore_index=True,
    )

    grouped = (
        combined.groupby(
            [
                "instrument_id",
                "isin",
                "name",
                "ticker",
            ],
            dropna=False,
            as_index=False,
        )
        .agg(
            quantity=(
                "quantity",
                "sum",
            ),
            market_value=(
                "market_value",
                "sum",
            ),
        )
    )

    grouped["quantity"] = pd.to_numeric(
        grouped["quantity"],
        errors="coerce",
    )

    grouped["market_value"] = pd.to_numeric(
        grouped["market_value"],
        errors="coerce",
    )

    grouped = grouped[
        grouped[
            "market_value"
        ].notna()
        & (
            grouped[
                "market_value"
            ]
            > 0
        )
    ].copy()

    return (
        grouped.sort_values(
            "market_value",
            ascending=False,
        )
        .reset_index(
            drop=True
        )
    )


def _load_combined_metadata(
    holdings: pd.DataFrame,
) -> pd.DataFrame:
    """Load metadata for combined holdings."""
    if holdings.empty:
        return pd.DataFrame()

    instrument_ids = (
        holdings[
            "instrument_id"
        ]
        .dropna()
        .astype(
            int
        )
        .drop_duplicates()
        .tolist()
    )

    if not instrument_ids:
        return pd.DataFrame()

    return load_instrument_metadata(
        instrument_ids
    )


def _load_combined_transactions(
    broker_accounts: pd.DataFrame,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """Load broker transactions across active accounts."""
    frames = []

    for account in broker_accounts.itertuples(
        index=False
    ):
        transactions = load_broker_transactions(
            account_id=int(
                account.id
            ),
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
        )

        if transactions.empty:
            continue

        transactions[
            "account_id"
        ] = int(
            account.id
        )

        transactions[
            "account_name"
        ] = account.name

        frames.append(
            transactions
        )

    if not frames:
        return pd.DataFrame()

    return pd.concat(
        frames,
        ignore_index=True,
    )


def _load_individual_performance(
    broker_accounts: pd.DataFrame,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """
    Load account performance using the same dates as individual account pages.

    This makes overview Value, Invested Capital and Gain/Loss exactly additive.
    """
    rows = []

    for account in broker_accounts.itertuples(
        index=False
    ):
        account_id = int(
            account.id
        )

        valuation_date = load_latest_broker_data_date(
            account_id=account_id,
            requested_end=end_date,
        )

        if valuation_date is None:
            continue

        performance = calculate_broker_performance(
            account_id=account_id,
            start_date=start_date,
            end_date=valuation_date,
        )

        valuation = value_broker_total_at_date(
            account_id=account_id,
            valuation_date=valuation_date,
        )

        if valuation is None:
            continue

        invested_capital = performance.get(
            "invested_capital"
        )

        gain_loss = performance.get(
            "gain_loss"
        )

        if (
            gain_loss is None
            and invested_capital is not None
        ):
            gain_loss = (
                float(
                    valuation[
                        "total_value"
                    ]
                )
                - float(
                    invested_capital
                )
            )

        rows.append(
            {
                "account_id": account_id,
                "account_name": str(
                    account.name
                ),
                "valuation_date": valuation_date,
                "current_value": float(
                    valuation[
                        "total_value"
                    ]
                ),
                "invested_capital": (
                    float(
                        invested_capital
                    )
                    if invested_capital is not None
                    else None
                ),
                "gain_loss": (
                    float(
                        gain_loss
                    )
                    if gain_loss is not None
                    else None
                ),
                "performance_available": bool(
                    performance.get(
                        "available",
                        False,
                    )
                ),
            }
        )

    return pd.DataFrame(
        rows
    )


def _calculate_combined_mwr(
    broker_accounts: pd.DataFrame,
    start_date: date,
    end_date: date,
) -> float | None:
    """Calculate portfolio-level MWR on the latest common account date."""
    valuation_dates = []

    for account in broker_accounts.itertuples(
        index=False
    ):
        valuation_date = load_latest_broker_data_date(
            account_id=int(
                account.id
            ),
            requested_end=end_date,
        )

        if valuation_date is not None:
            valuation_dates.append(
                valuation_date
            )

    if not valuation_dates:
        return None

    common_end_date = min(
        valuation_dates
    )

    performance = calculate_broker_overview_performance(
        account_ids=(
            broker_accounts[
                "id"
            ]
            .astype(
                int
            )
            .tolist()
        ),
        start_date=start_date,
        end_date=common_end_date,
    )

    if not performance.get(
        "available"
    ):
        return None

    return performance.get(
        "money_weighted_return_pct"
    )


def _render_headline_metrics(
    account_performance: pd.DataFrame,
    mwr: float | None,
    income_history: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render additive overview metrics."""
    if account_performance.empty:
        broker_value = None
        invested_capital = None
        gain_loss = None

    else:
        broker_value = float(
            account_performance[
                "current_value"
            ].sum()
        )

        invested_values = (
            account_performance[
                "invested_capital"
            ].dropna()
        )

        gain_values = (
            account_performance[
                "gain_loss"
            ].dropna()
        )

        invested_capital = (
            float(
                invested_values.sum()
            )
            if len(
                invested_values
            )
            == len(
                account_performance
            )
            else None
        )

        gain_loss = (
            float(
                gain_values.sum()
            )
            if len(
                gain_values
            )
            == len(
                account_performance
            )
            else None
        )

    income = (
        float(
            income_history[
                "income"
            ].sum()
        )
        if not income_history.empty
        else 0.0
    )

    (
        value_col,
        capital_col,
        gain_col,
        return_col,
        income_col,
    ) = st.columns(
        5
    )

    value_col.metric(
        "Broker Value",
        _format_currency(
            broker_value,
            decimal_comma,
        ),
    )

    capital_col.metric(
        "Invested Capital",
        _format_currency(
            invested_capital,
            decimal_comma,
        ),
    )

    gain_col.metric(
        "Gain / Loss",
        _format_currency(
            gain_loss,
            decimal_comma,
        ),
        help=(
            "Sum of the Gain / Loss values shown "
            "on the individual broker account pages."
        ),
    )

    return_col.metric(
        "MWR",
        _format_percentage(
            (
                float(
                    mwr
                )
                if mwr is not None
                else None
            ),
            decimal_comma,
        ),
        help=(
            "Portfolio-level money-weighted return. "
            "Individual account MWR values are not added or averaged."
        ),
    )

    income_col.metric(
        "Income",
        _format_currency(
            income,
            decimal_comma,
        ),
        help=(
            "Dividends, distributions and interest "
            "in the selected range."
        ),
    )


def _create_history_forecast_figure(
    history: pd.DataFrame,
    forecast_points: pd.DataFrame,
    forecast_date: date,
    decimal_comma: bool,
    show_forecast_start: bool = True,
) -> go.Figure:
    """Create stacked historical account values plus optional forecast."""
    figure = go.Figure()

    if not history.empty:
        pivot = history.pivot_table(
            index="date",
            columns="account_name",
            values="total_value",
            aggfunc="last",
        ).sort_index()

        pivot = pivot.ffill().fillna(
            0.0
        )

        for account_name in pivot.columns:
            figure.add_trace(
                go.Scatter(
                    x=pd.to_datetime(
                        pivot.index
                    ),
                    y=pivot[
                        account_name
                    ],
                    mode="lines",
                    name=str(
                        account_name
                    ),
                    stackgroup="accounts",
                    line={
                        "width": 1.5,
                    },
                    hovertemplate=(
                        "<b>%{x|%d.%m.%Y}</b><br>"
                        f"{account_name}: "
                        "%{y:,.2f} €"
                        "<extra></extra>"
                    ),
                )
            )

    if not forecast_points.empty:
        scenario_styles = {
            0.05: {
                "name": "5% scenario",
                "dash": "dash",
                "width": 2,
            },
            0.07: {
                "name": "7% scenario",
                "dash": "solid",
                "width": 3,
            },
            0.10: {
                "name": "10% scenario",
                "dash": "dot",
                "width": 2,
            },
        }

        for scenario_rate in FORECAST_RATES:
            scenario = forecast_points[
                forecast_points[
                    "scenario_rate"
                ].eq(
                    scenario_rate
                )
            ].sort_values(
                "forecast_date"
            )

            if scenario.empty:
                continue

            style = scenario_styles[
                scenario_rate
            ]

            figure.add_trace(
                go.Scatter(
                    x=pd.to_datetime(
                        scenario[
                            "forecast_date"
                        ]
                    ),
                    y=scenario[
                        "projected_value"
                    ],
                    mode="lines",
                    name=style[
                        "name"
                    ],
                    line={
                        "dash": style[
                            "dash"
                        ],
                        "width": style[
                            "width"
                        ],
                    },
                    hovertemplate=(
                        "<b>%{x|%d.%m.%Y}</b><br>"
                        f"{style['name']}: "
                        "%{y:,.2f} €"
                        "<extra></extra>"
                    ),
                )
            )

    if show_forecast_start:
        figure.add_vline(
            x=pd.Timestamp(
                forecast_date
            ).timestamp()
            * 1000,
            line_dash="dash",
            line_width=1,
        )

        figure.add_annotation(
            x=pd.Timestamp(
                forecast_date
            ),
            y=1.0,
            xref="x",
            yref="paper",
            text="Forecast start",
            showarrow=False,
            yshift=10,
        )

    figure.update_layout(
        height=470,
        hovermode="x unified",
        separators=(
            ",."
            if decimal_comma
            else ".,"
        ),
        xaxis_title=None,
        yaxis_title="EUR",
        margin={
            "t": 35,
            "b": 35,
            "l": 20,
            "r": 20,
        },
        legend={
            "orientation": "h",
            "yanchor": "top",
            "y": -0.15,
            "xanchor": "left",
            "x": 0.0,
        },
    )

    figure.update_xaxes(
        hoverformat="%d.%m.%Y",
        showgrid=False,
    )

    figure.update_yaxes(
        showgrid=True,
        zeroline=False,
    )

    return figure


def _render_forecast_table(
    summary: pd.DataFrame,
    horizon_years: int,
    decimal_comma: bool,
) -> None:
    """Render forecast endpoint table."""
    if summary.empty:
        return

    display = summary[
        [
            "account_name",
            "current_value",
            "average_monthly_savings",
            "forecast_5",
            "forecast_7",
            "forecast_10",
        ]
    ].copy()

    display = display.rename(
        columns={
            "account_name": "Account",
            "current_value": "Current",
            "average_monthly_savings": (
                "Avg. Monthly Savings"
            ),
            "forecast_5": (
                f"{horizon_years}Y @ 5%"
            ),
            "forecast_7": (
                f"{horizon_years}Y @ 7%"
            ),
            "forecast_10": (
                f"{horizon_years}Y @ 10%"
            ),
        }
    )

    for column in display.columns:
        if column == "Account":
            continue

        display[
            column
        ] = display[
            column
        ].map(
            lambda value: (
                _format_currency(
                    float(
                        value
                    ),
                    decimal_comma,
                )
                if pd.notna(
                    value
                )
                else "—"
            )
        )

    st.dataframe(
        display,
        hide_index=True,
        width="stretch",
    )


def _comparison_label(
    difference_pct: float | None,
) -> str:
    """Format actual-vs-saved-forecast comparison."""
    if difference_pct is None:
        return "—"

    if abs(
        difference_pct
    ) < 0.5:
        state = "On track"

    elif difference_pct > 0:
        state = "Ahead"

    else:
        state = "Behind"

    sign = (
        "+"
        if difference_pct > 0
        else ""
    )

    return (
        f"{state} "
        f"({sign}"
        f"{difference_pct:.1f}%)"
    )


def _render_saved_forecasts(
    account_summary: pd.DataFrame,
    forecast_date: date,
    decimal_comma: bool,
) -> None:
    """Render previously saved forecast snapshots."""
    st.subheader(
        "Saved Forecast Snapshots"
    )

    snapshots = load_forecast_snapshot_summary(
        current_account_summary=account_summary,
        current_date=forecast_date,
    )

    if snapshots.empty:
        st.caption(
            "No forecast snapshots have been saved yet."
        )
        return

    display = snapshots[
        [
            "forecast_date",
            "horizon_years",
            "forecast_5",
            "forecast_7",
            "forecast_10",
            "difference_pct",
        ]
    ].copy()

    display[
        "forecast_date"
    ] = display[
        "forecast_date"
    ].map(
        lambda value: value.strftime(
            "%d.%m.%Y"
        )
    )

    display[
        "horizon_years"
    ] = display[
        "horizon_years"
    ].map(
        lambda value: (
            f"{int(value)} years"
        )
    )

    for column in (
        "forecast_5",
        "forecast_7",
        "forecast_10",
    ):
        display[
            column
        ] = display[
            column
        ].map(
            lambda value: (
                _format_currency(
                    float(
                        value
                    ),
                    decimal_comma,
                )
                if pd.notna(
                    value
                )
                else "—"
            )
        )

    display[
        "difference_pct"
    ] = display[
        "difference_pct"
    ].map(
        lambda value: _comparison_label(
            (
                float(
                    value
                )
                if pd.notna(
                    value
                )
                else None
            )
        )
    )

    display = display.rename(
        columns={
            "forecast_date": "Snapshot Date",
            "horizon_years": "Horizon",
            "forecast_5": "5% End",
            "forecast_7": "7% End",
            "forecast_10": "10% End",
            "difference_pct": (
                "Base Forecast vs Actual"
            ),
        }
    )

    st.dataframe(
        display,
        hide_index=True,
        width="stretch",
    )

    st.caption(
        "Comparison uses the saved 7% forecast for the month "
        "nearest to the current live valuation date."
    )


def _render_forecast_section(
    broker_accounts: pd.DataFrame,
    history_start_date: date,
    requested_end_date: date,
    decimal_comma: bool,
) -> None:
    """Render live forecast controls, chart, table and snapshots."""

    st.subheader(
        "Broker Portfolio History & Forecast"
    )

    control_col, save_col = st.columns(
        [
            4,
            1,
        ]
    )

    with control_col:
        horizon_years = st.select_slider(
            "Prediction horizon",
            options=[
                0,
                1,
                2,
                3,
                4,
                5,
                10,
                15,
                20,
                25,
            ],
            value=5,
            format_func=lambda value: (
                "Current" if value == 0 else f"{value} years"
            ),
        )

    if horizon_years == 0:
        history = build_account_history(
            broker_accounts=broker_accounts,
            start_date=history_start_date,
            end_date=requested_end_date,
        )

        if history.empty:
            st.info("No historical portfolio values are available.")
            return

        figure = _create_history_forecast_figure(
            history=history,
            forecast_points=pd.DataFrame(),
            forecast_date=requested_end_date,
            decimal_comma=decimal_comma,
            show_forecast_start=False,
        )
        st.plotly_chart(figure, width="stretch")
        st.caption("Historical portfolio values only; no forecast is shown.")
        return

    (
        account_summary,
        account_forecast,
        forecast_date,
    ) = build_live_forecast(
        broker_accounts=broker_accounts,
        requested_end_date=requested_end_date,
        horizon_years=horizon_years,
        inflation_rate=DEFAULT_INFLATION_RATE,
        lookback_months=(
            DEFAULT_SAVINGS_LOOKBACK_MONTHS
        ),
    )

    if (
        forecast_date is None
        or account_summary.empty
        or account_forecast.empty
    ):
        st.info(
            "No usable forecast data is available."
        )
        return

    with save_col:
        st.write("")
        st.write("")

        if st.button(
            "Save forecast snapshot",
            width="stretch",
        ):
            snapshot_id = save_forecast_snapshot(
                account_summary=account_summary,
                forecast_points=account_forecast,
                forecast_date=forecast_date,
                horizon_years=horizon_years,
                inflation_rate=(
                    DEFAULT_INFLATION_RATE
                ),
                lookback_months=(
                    DEFAULT_SAVINGS_LOOKBACK_MONTHS
                ),
            )

            st.success(
                "Forecast snapshot saved "
                f"(ID {snapshot_id})."
            )

    total_forecast = aggregate_forecast_points(
        account_forecast
    )

    history = build_account_history(
        broker_accounts=broker_accounts,
        start_date=history_start_date,
        end_date=forecast_date,
    )

    figure = _create_history_forecast_figure(
        history=history,
        forecast_points=total_forecast,
        forecast_date=forecast_date,
        decimal_comma=decimal_comma,
    )

    st.plotly_chart(
        figure,
        width="stretch",
    )

    summary = build_forecast_summary(
        account_summary=account_summary,
        forecast_points=account_forecast,
        horizon_years=horizon_years,
    )

    _render_forecast_table(
        summary=summary,
        horizon_years=horizon_years,
        decimal_comma=decimal_comma,
    )

    st.caption(
        "Forecast assumptions: monthly compounding, "
        "5% / 7% / 10% nominal annual return scenarios, "
        "average external monthly contributions from up to "
        "the previous 12 available months, and 2% annual "
        "inflation adjustment of future savings payments."
    )

    _render_saved_forecasts(
        account_summary=account_summary,
        forecast_date=forecast_date,
        decimal_comma=decimal_comma,
    )


def _render_income_and_top_holdings(
    income_history: pd.DataFrame,
    holdings: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render combined income/cost history and largest holdings."""
    income_col, holdings_col = st.columns(
        [
            2,
            1,
        ],
        gap="large",
    )

    with income_col:
        st.subheader(
            "Income / Costs"
        )

        if income_history.empty:
            st.info(
                "No income, fee or tax transactions "
                "exist in the selected date range."
            )

        else:
            figure = create_broker_income_cost_chart(
                income_df=income_history,
                decimal_comma=decimal_comma,
            )

            st.plotly_chart(
                figure,
                width="stretch",
            )

    with holdings_col:
        st.subheader(
            "Top Holdings"
        )

        if holdings.empty:
            st.info(
                "No valued broker holdings are available."
            )

        else:
            total_value = float(
                holdings[
                    "market_value"
                ].sum()
            )

            top = holdings.nlargest(
                5,
                "market_value",
            ).copy()

            top[
                "allocation"
            ] = (
                top[
                    "market_value"
                ]
                / total_value
                * 100
            )

            figure = create_broker_top_holdings(
                holdings_df=top,
                decimal_comma=decimal_comma,
            )

            figure.update_layout(
                height=320
            )

            st.plotly_chart(
                figure,
                width="stretch",
            )


def _render_allocation(
    holdings: pd.DataFrame,
    metadata: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render combined asset allocation."""
    st.subheader(
        "Asset Allocation"
    )

    allocation = calculate_asset_allocation(
        holdings=holdings,
        metadata=metadata,
    )

    if allocation.empty:
        st.info(
            "No combined asset allocation is available."
        )
        return

    figure = create_asset_allocation_donut(
        allocation_df=allocation,
        decimal_comma=decimal_comma,
    )

    st.plotly_chart(
        figure,
        width="stretch",
    )


def _render_account_breakdown(
    account_performance: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render additive account-level overview metrics."""
    with st.expander(
        "Broker Account Details"
    ):
        if account_performance.empty:
            st.info(
                "No broker account valuations are available."
            )
            return

        display = account_performance[
            [
                "account_name",
                "valuation_date",
                "current_value",
                "invested_capital",
                "gain_loss",
            ]
        ].copy()

        display[
            "valuation_date"
        ] = display[
            "valuation_date"
        ].map(
            lambda value: value.strftime(
                "%d.%m.%Y"
            )
        )

        for column in (
            "current_value",
            "invested_capital",
            "gain_loss",
        ):
            display[
                column
            ] = display[
                column
            ].map(
                lambda value: (
                    _format_currency(
                        float(
                            value
                        ),
                        decimal_comma,
                    )
                    if pd.notna(
                        value
                    )
                    else "—"
                )
            )

        display = display.rename(
            columns={
                "account_name": "Account",
                "valuation_date": "Valuation Date",
                "current_value": "Current Value",
                "invested_capital": "Invested Capital",
                "gain_loss": "Gain / Loss",
            }
        )

        st.dataframe(
            display,
            hide_index=True,
            width="stretch",
        )


def render_broker_overview(
    accounts: pd.DataFrame,
    start_date: date,
    end_date: date,
    decimal_comma: bool,
) -> None:
    """
    Render aggregate broker overview and live forecast.

    Args:
        accounts: Configured accounts.
        start_date: Inclusive historical start.
        end_date: Inclusive requested end.
        decimal_comma: Use European number formatting.
    """
    st.header(
        "Broker Accounts"
    )

    st.caption(
        "Combined investment portfolio"
    )

    broker_accounts = _filter_broker_accounts(
        accounts
    )

    if broker_accounts.empty:
        st.info(
            "No broker accounts are configured."
        )
        return

    active_accounts = _filter_active_broker_accounts(
        broker_accounts=broker_accounts,
        end_date=end_date,
    )

    if active_accounts.empty:
        st.info(
            "No broker accounts contain a usable valuation "
            "for the selected end date."
        )
        return

    inactive_count = (
        len(
            broker_accounts
        )
        - len(
            active_accounts
        )
    )

    if inactive_count:
        st.caption(
            f"{inactive_count} configured broker account(s) "
            "contain no usable valuation and are excluded."
        )

    account_performance = _load_individual_performance(
        broker_accounts=active_accounts,
        start_date=start_date,
        end_date=end_date,
    )

    combined_mwr = _calculate_combined_mwr(
        broker_accounts=active_accounts,
        start_date=start_date,
        end_date=end_date,
    )

    transactions = _load_combined_transactions(
        broker_accounts=active_accounts,
        start_date=start_date,
        end_date=end_date,
    )

    income_history = build_broker_income_cost_history(
        transactions
    )

    _render_headline_metrics(
        account_performance=account_performance,
        mwr=combined_mwr,
        income_history=income_history,
        decimal_comma=decimal_comma,
    )

    _render_forecast_section(
        broker_accounts=active_accounts,
        history_start_date=start_date,
        requested_end_date=end_date,
        decimal_comma=decimal_comma,
    )

    holdings = _load_combined_holdings(
        broker_accounts=active_accounts,
        valuation_date=end_date,
    )

    metadata = _load_combined_metadata(
        holdings
    )

    allocation_col, detail_col = st.columns(
        [
            1,
            2,
        ],
        gap="large",
    )

    with allocation_col:
        _render_allocation(
            holdings=holdings,
            metadata=metadata,
            decimal_comma=decimal_comma,
        )

    with detail_col:
        _render_income_and_top_holdings(income_history=income_history, holdings=holdings, decimal_comma=decimal_comma)

    _render_account_breakdown(account_performance=account_performance, decimal_comma=decimal_comma)