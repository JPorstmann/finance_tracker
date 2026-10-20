from datetime import date

import pandas as pd
import streamlit as st

from finance_tracker.broker_analytics import value_broker_total_at_date
from finance_tracker.formatter import format_number
from finance_tracker.plots import (
    create_account_donut,
    create_transfer_sankey,
    get_account_colors,
)
from finance_tracker.queries import (
    load_balances,
    load_transfer_flows,
)


BROKER_ACCOUNT_TYPES = {
    "broker",
    "brokerage",
}


def _format_currency(
    value: float,
    decimal_comma: bool,
) -> str:
    """
    Format a monetary value.

    Args:
        value: Monetary value.
        decimal_comma: Use European number formatting if True.

    Returns:
        Formatted monetary value.
    """
    return f"{format_number(value, decimal_comma)} €"


def _load_cash_or_generic_account_value(
    account_id: int,
    end_date: date,
) -> dict | None:
    """
    Load the latest non-broker account value on or before the selected date.

    Args:
        account_id: Account database ID.
        end_date: Selected dashboard end date.

    Returns:
        Account value information or None if no balance exists.
    """
    balances = load_balances(
        account_id=account_id,
        end_date=end_date.isoformat(),
    )

    if balances.empty:
        return None

    latest = balances.iloc[-1]

    return {
        "value": float(latest["value"]),
        "date": pd.Timestamp(latest["date"]).date(),
        "source": "balance_snapshot",
        "complete": True,
    }


def _load_broker_account_value(
    account_id: int,
    end_date: date,
) -> dict | None:
    """
    Load reconstructed broker account value at the selected date.

    Args:
        account_id: Broker account database ID.
        end_date: Selected dashboard end date.

    Returns:
        Broker account value information or None if valuation is unavailable.
    """
    valuation = value_broker_total_at_date(
        account_id=account_id,
        valuation_date=end_date,
    )

    if valuation is None:
        return None

    return {
        "value": float(valuation["total_value"]),
        "date": end_date,
        "source": (
            "broker_reconstructed"
            if valuation["complete"]
            else "broker_partial"
        ),
        "complete": bool(valuation["complete"]),
    }


def build_global_overview(
    accounts: pd.DataFrame,
    end_date: date,
) -> pd.DataFrame:
    """
    Build the global account-value overview.

    Broker accounts use reconstructed securities plus cash. Other account
    types use the latest balance snapshot on or before the selected end date.

    Args:
        accounts: Configured account rows.
        end_date: Selected dashboard end date.

    Returns:
        Current account overview.
    """
    rows = []

    for account in accounts.itertuples(index=False):
        account_type = str(account.account_type or "").lower()

        if account_type in BROKER_ACCOUNT_TYPES:
            valuation = _load_broker_account_value(
                account_id=int(account.id),
                end_date=end_date,
            )
        else:
            valuation = _load_cash_or_generic_account_value(
                account_id=int(account.id),
                end_date=end_date,
            )

        if valuation is None:
            continue

        rows.append(
            {
                "Institution": account.institution,
                "Account": account.name,
                "Account Type": account.account_type,
                "Value": valuation["value"],
                "Date": valuation["date"],
                "Source": valuation["source"],
                "Complete": valuation["complete"],
            }
        )

    return pd.DataFrame(rows)


def _render_account_details(
    overview_df: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """
    Render account-level details.

    Args:
        overview_df: Global overview values.
        decimal_comma: Use European number formatting if True.
    """
    with st.expander("Account Details"):
        display = overview_df.copy()

        display["Value"] = display["Value"].map(
            lambda value: _format_currency(
                float(value),
                decimal_comma,
            )
        )

        st.dataframe(
            display,
            hide_index=True,
            width="stretch",
            column_config={
                "Date": st.column_config.DateColumn(
                    "Date",
                    format="DD.MM.YYYY",
                ),
                "Complete": st.column_config.CheckboxColumn(
                    "Complete",
                    disabled=True,
                ),
            },
        )


def render_global_overview(
    accounts: pd.DataFrame,
    start_date: date,
    end_date: date,
    decimal_comma: bool,
) -> None:
    """
    Render the global finance overview.

    Args:
        accounts: Configured accounts.
        start_date: Inclusive transfer-flow start date.
        end_date: Inclusive overview and transfer-flow end date.
        decimal_comma: Use European number formatting if True.
    """
    st.header("Overview")

    overview_df = build_global_overview(
        accounts=accounts,
        end_date=end_date,
    )

    if overview_df.empty:
        st.info("No account values are available for the selected end date.")
        return

    account_colors = get_account_colors(
        accounts["name"].tolist()
    )

    total_assets = float(
        overview_df.loc[
            overview_df["Value"] > 0,
            "Value",
        ].sum()
    )
    total_liabilities = float(
        overview_df.loc[
            overview_df["Value"] < 0,
            "Value",
        ].sum()
    )
    net_worth = float(overview_df["Value"].sum())

    asset_col, liability_col, net_col = st.columns(3)

    asset_col.metric(
        "Assets",
        _format_currency(total_assets, decimal_comma),
    )
    liability_col.metric(
        "Liabilities",
        _format_currency(total_liabilities, decimal_comma),
    )
    net_col.metric(
        "Net Worth",
        _format_currency(net_worth, decimal_comma),
    )

    incomplete_count = int((~overview_df["Complete"]).sum())

    if incomplete_count:
        st.caption(
            f"{incomplete_count} account value(s) are based on incomplete reconstruction."
        )

    donut = create_account_donut(
        overview_df=overview_df,
        decimal_comma=decimal_comma,
        account_colors=account_colors,
    )
    st.plotly_chart(
        donut,
        width="stretch",
    )

    st.subheader("Transfers Between Accounts")

    transfer_flows = load_transfer_flows(
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
    )

    if transfer_flows.empty:
        st.info("No confirmed transfers are available for the selected period.")
    else:
        sankey = create_transfer_sankey(
            transfer_flows,
            account_colors=account_colors,
            decimal_comma=decimal_comma,
        )

        left, center, right = st.columns([1, 5, 1])

        with center:
            st.plotly_chart(
                sankey,
                width="stretch",
            )

    _render_account_details(
        overview_df=overview_df,
        decimal_comma=decimal_comma,
    )
