from datetime import date

import pandas as pd
import streamlit as st

from finance_tracker.allocation import calculate_asset_allocation
from finance_tracker.broker_analytics import (
    build_broker_income_cost_history,
    build_broker_overview_history,
    calculate_broker_overview_performance,
    load_current_broker_holdings,
    value_broker_total_at_date,
)
from finance_tracker.formatter import format_number
from finance_tracker.plots import (
    create_asset_allocation_donut,
    create_broker_income_cost_chart,
    create_broker_overview_history,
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

    return f"{format_number(value, decimal_comma)} €"


def _format_percentage(
    value: float | None,
    decimal_comma: bool,
) -> str:
    """Format a percentage."""
    if value is None:
        return "—"

    sign = "+" if value > 0 else ""
    return f"{sign}{format_number(value, decimal_comma)} %"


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
        .isin(BROKER_ACCOUNT_TYPES)
    ].copy()


def _filter_active_broker_accounts(
    broker_accounts: pd.DataFrame,
    end_date: date,
) -> pd.DataFrame:
    """
    Keep broker accounts with a usable valuation at the selected end date.

    Empty configured broker accounts must not invalidate aggregate performance
    for accounts that actually contain portfolio data.

    Args:
        broker_accounts: Configured broker accounts.
        end_date: Selected overview end date.

    Returns:
        Broker accounts that have a usable end-date valuation.
    """
    if broker_accounts.empty:
        return broker_accounts

    active_ids = []

    for account in broker_accounts.itertuples(index=False):
        valuation = value_broker_total_at_date(
            account_id=int(account.id),
            valuation_date=end_date,
        )

        if valuation is not None:
            active_ids.append(int(account.id))

    return broker_accounts[
        broker_accounts["id"].astype(int).isin(active_ids)
    ].copy()


def _load_combined_holdings(
    broker_accounts: pd.DataFrame,
    valuation_date: date,
) -> pd.DataFrame:
    """Load and combine current holdings across broker accounts."""
    frames = []

    for account in broker_accounts.itertuples(index=False):
        holdings = load_current_broker_holdings(
            account_id=int(account.id),
            valuation_date=valuation_date,
        )

        if holdings.empty:
            continue

        holdings["account_id"] = int(account.id)
        holdings["account_name"] = account.name
        frames.append(holdings)

    if not frames:
        return pd.DataFrame()

    combined = pd.concat(frames, ignore_index=True)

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
            quantity=("quantity", "sum"),
            market_value=("market_value", "sum"),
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
        grouped["market_value"].notna()
        & (grouped["market_value"] > 0)
        ].copy()

    return grouped.sort_values(
        "market_value",
        ascending=False,
    ).reset_index(drop=True)


def _load_combined_metadata(
    holdings: pd.DataFrame,
) -> pd.DataFrame:
    """Load metadata for combined holdings."""
    if holdings.empty:
        return pd.DataFrame()

    instrument_ids = (
        holdings["instrument_id"]
        .dropna()
        .astype(int)
        .drop_duplicates()
        .tolist()
    )

    if not instrument_ids:
        return pd.DataFrame()

    return load_instrument_metadata(instrument_ids)


def _load_combined_transactions(
    broker_accounts: pd.DataFrame,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """Load selected-period transactions across broker accounts."""
    frames = []

    for account in broker_accounts.itertuples(index=False):
        transactions = load_broker_transactions(
            account_id=int(account.id),
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
        )

        if transactions.empty:
            continue

        transactions["account_id"] = int(account.id)
        transactions["account_name"] = account.name
        frames.append(transactions)

    if not frames:
        return pd.DataFrame()

    return pd.concat(frames, ignore_index=True)


def _render_headline_metrics(
    performance: dict,
    history: pd.DataFrame,
    income_history: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render combined broker metrics."""
    value = None

    if not history.empty:
        value = float(history.iloc[-1]["total_value"])
    elif performance.get("available"):
        value = float(performance["end_value"])
    invested_capital = (
        performance.get("invested_capital")
        if performance.get("available")
        else None
    )
    gain = (
        float(performance["investment_gain"])
        if performance.get("available")
        else None
    )
    mwr = (
        performance.get("money_weighted_return_pct")
        if performance.get("available")
        else None
    )

    income = (
        float(income_history["income"].sum())
        if not income_history.empty
        else 0.0
    )

    value_col, capital_col, gain_col, return_col, income_col = st.columns(5)

    value_col.metric(
        "Broker Value",
        _format_currency(value, decimal_comma),
    )
    capital_col.metric(
        "Invested Capital",
        _format_currency(
            float(invested_capital)
            if invested_capital is not None
            else None,
            decimal_comma,
        ),
    )
    gain_col.metric(
        "Gain / Loss",
        _format_currency(gain, decimal_comma),
    )
    return_col.metric(
        "MWR",
        _format_percentage(
            float(mwr) if mwr is not None else None,
            decimal_comma,
        ),
    )
    income_col.metric(
        "Income",
        _format_currency(income, decimal_comma),
        help="Dividends, distributions, and interest in the selected date range.",
    )

    if performance.get("available"):
        effective_start = performance["effective_start_date"]

        if effective_start != performance["requested_start_date"]:
            st.caption(
                "Combined performance starts at the first date for which all active broker accounts "
                f"have a reliable valuation: {effective_start.strftime('%d.%m.%Y')}."
            )
    elif performance.get("reason"):
        st.caption(f"Performance unavailable: {performance['reason']}")


def _render_history_and_allocation(
    history: pd.DataFrame,
    allocation: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render combined history and asset allocation."""
    history_col, allocation_col = st.columns(
        [2, 1],
        gap="large",
    )

    with history_col:
        st.subheader("Broker Portfolio History")

        if history.empty:
            st.info("No combined broker history is available for the selected period.")
        else:
            figure = create_broker_overview_history(
                history_df=history,
                decimal_comma=decimal_comma,
            )
            st.plotly_chart(figure, width="stretch")

            incomplete = int((~history["complete"]).sum())
            if incomplete:
                st.caption(
                    f"{incomplete} combined history point(s) do not contain complete "
                    "coverage for every broker account."
                )

    with allocation_col:
        st.subheader("Asset Allocation")

        if allocation.empty:
            st.info("No combined asset allocation is available.")
        else:
            figure = create_asset_allocation_donut(
                allocation_df=allocation,
                decimal_comma=decimal_comma,
            )
            st.plotly_chart(figure, width="stretch")


def _render_income_and_top_holdings(
    income_history: pd.DataFrame,
    holdings: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render combined income/cost history and largest holdings."""
    income_col, holdings_col = st.columns(
        [2, 1],
        gap="large",
    )

    with income_col:
        st.subheader("Income / Costs")

        if income_history.empty:
            st.info(
                "No income, fee, or tax transactions exist in the selected date range."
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
        st.subheader("Top Holdings")

        if holdings.empty:
            st.info(
                "No valued broker holdings are available."
            )
        else:
            valid_holdings = holdings.copy()

            valid_holdings["market_value"] = pd.to_numeric(
                valid_holdings["market_value"],
                errors="coerce",
            )

            valid_holdings = valid_holdings[
                valid_holdings["market_value"].notna()
                & (valid_holdings["market_value"] > 0)
            ].copy()

            if valid_holdings.empty:
                st.info(
                    "No valued broker holdings are available."
                )
                return

            total_value = float(
                valid_holdings["market_value"].sum()
            )

            top = valid_holdings.nlargest(
                5,
                "market_value",
            ).copy()

            top["allocation"] = (
                top["market_value"]
                / total_value
                * 100
            )

            figure = create_broker_top_holdings(
                holdings_df=top,
                decimal_comma=decimal_comma,
            )

            figure.update_layout(
                height=320,
            )

            st.plotly_chart(
                figure,
                width="stretch",
            )


def _render_account_breakdown(
    broker_accounts: pd.DataFrame,
    end_date: date,
    decimal_comma: bool,
) -> None:
    """Render current broker-account values."""
    rows = []

    for account in broker_accounts.itertuples(index=False):
        valuation = value_broker_total_at_date(
            account_id=int(account.id),
            valuation_date=end_date,
        )

        if valuation is None:
            continue

        rows.append(
            {
                "Account": account.name,
                "Institution": account.institution,
                "Securities": float(valuation["securities_value"]),
                "Cash": (
                    float(valuation["cash_value"])
                    if valuation["cash_value"] is not None
                    else None
                ),
                "Total": float(valuation["total_value"]),
                "Complete": bool(valuation["complete"]),
            }
        )

    with st.expander("Broker Account Details"):
        if not rows:
            st.info("No broker account valuations are available.")
            return

        display = pd.DataFrame(rows)

        for column in (
            "Securities",
            "Cash",
            "Total",
        ):
            display[column] = display[column].map(
                lambda value: (
                    _format_currency(float(value), decimal_comma)
                    if pd.notna(value)
                    else "—"
                )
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
    Render an aggregate overview of all broker accounts.

    Args:
        accounts: Configured accounts.
        start_date: Inclusive selected start date.
        end_date: Inclusive selected end date.
        decimal_comma: Use European number formatting if True.
    """
    st.header("Broker Accounts")
    st.caption("Combined investment portfolio")

    broker_accounts = _filter_broker_accounts(accounts)

    if broker_accounts.empty:
        st.info("No broker accounts are configured.")
        return

    active_accounts = _filter_active_broker_accounts(
        broker_accounts=broker_accounts,
        end_date=end_date,
    )

    if active_accounts.empty:
        st.info("No broker accounts contain a usable valuation for the selected end date.")
        return

    account_ids = active_accounts["id"].astype(int).tolist()

    inactive_count = len(broker_accounts) - len(active_accounts)

    if inactive_count:
        st.caption(
            f"{inactive_count} configured broker account(s) contain no usable valuation "
            "for the selected end date and are excluded from aggregate metrics."
        )

    performance = calculate_broker_overview_performance(
        account_ids=account_ids,
        start_date=start_date,
        end_date=end_date,
    )
    history = build_broker_overview_history(
        account_ids=account_ids,
        start_date=start_date,
        end_date=end_date,
    )
    holdings = _load_combined_holdings(
        broker_accounts=active_accounts,
        valuation_date=end_date,
    )
    metadata = _load_combined_metadata(holdings)
    allocation = calculate_asset_allocation(
        holdings=holdings,
        metadata=metadata,
    )
    transactions = _load_combined_transactions(
        broker_accounts=active_accounts,
        start_date=start_date,
        end_date=end_date,
    )
    income_history = build_broker_income_cost_history(transactions)

    _render_headline_metrics(
        performance=performance,
        history=history,
        income_history=income_history,
        decimal_comma=decimal_comma,
    )

    _render_history_and_allocation(
        history=history,
        allocation=allocation,
        decimal_comma=decimal_comma,
    )

    _render_income_and_top_holdings(
        income_history=income_history,
        holdings=holdings,
        decimal_comma=decimal_comma,
    )

    _render_account_breakdown(
        broker_accounts=active_accounts,
        end_date=end_date,
        decimal_comma=decimal_comma,
    )
