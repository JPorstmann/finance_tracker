from datetime import date
from typing import Any

import pandas as pd
import streamlit as st

from finance_tracker.formatter import format_number
from finance_tracker.plots import create_bank_plot, create_monthly_cash_flow
from finance_tracker.queries import load_balances, load_transactions


def _get_cash_flow_labels(account_type: str) -> tuple[str, str, str]:
    """
    Return cash-flow labels appropriate for the account type.

    Args:
        account_type: Configured account type.

    Returns:
        Positive, negative, and net-flow labels.
    """
    if account_type == "credit_card":
        return "Payments", "Charges", "Net balance movement"

    return "Income", "Spending", "Net cash flow"


def render_cash_account(
    account: Any,
    start_date: date,
    end_date: date,
    decimal_comma: bool,
) -> None:
    """
    Render a checking, savings, or credit-card account.

    Args:
        account: Account row returned by load_accounts().
        start_date: Inclusive start date of the visible period.
        end_date: Inclusive end date of the visible period.
        decimal_comma: Use European number formatting if True.
    """
    st.subheader(account.name)
    st.caption(f"{account.institution} · {account.account_type}")

    transaction_df = load_transactions(
        account.id,
        end_date=end_date.isoformat(),
    )

    balance_df = load_balances(
        account.id,
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
    )

    visible_transactions = transaction_df.copy()

    if not visible_transactions.empty:
        visible_transactions["date"] = pd.to_datetime(visible_transactions["date"])
        visible_transactions = visible_transactions[
            (visible_transactions["date"] >= pd.Timestamp(start_date))
            & (visible_transactions["date"] <= pd.Timestamp(end_date))
        ].copy()

    positive_label, negative_label, net_label = _get_cash_flow_labels(account.account_type)

    positive_total = visible_transactions.loc[
        visible_transactions["amount"] > 0,
        "amount",
    ].sum()

    negative_total = -visible_transactions.loc[
        visible_transactions["amount"] < 0,
        "amount",
    ].sum()

    net_total = visible_transactions["amount"].sum()

    positive_col, negative_col, net_col = st.columns(3)

    positive_col.metric(
        positive_label,
        f"{format_number(positive_total, decimal_comma)} €",
    )

    negative_col.metric(
        negative_label,
        f"{format_number(negative_total, decimal_comma)} €",
    )

    net_col.metric(
        net_label,
        f"{format_number(net_total, decimal_comma)} €",
    )

    if balance_df.empty:
        st.warning("No balance snapshots available.")
    else:
        figure = create_bank_plot(
            transaction_df,
            balance_df,
            start_date=start_date,
            end_date=end_date,
            decimal_comma=decimal_comma,
        )

        st.plotly_chart(
            figure,
            width="stretch",
        )

    st.subheader("Monthly Cash Flow")

    if visible_transactions.empty:
        st.info("No transactions available for the selected period.")
    else:
        monthly_figure = create_monthly_cash_flow(
            visible_transactions,
            start_date=start_date,
            end_date=end_date,
            account_type=account.account_type,
            decimal_comma=decimal_comma,
        )

        st.plotly_chart(
            monthly_figure,
            width="stretch",
        )

    with st.expander("Transactions Details"):
        if visible_transactions.empty:
            st.info("No transactions available for the selected period.")
            return

        transaction_display = visible_transactions.copy()

        transaction_display["amount"] = transaction_display["amount"].apply(
            lambda value: f"{format_number(value, decimal_comma)} €"
        )

        st.dataframe(
            transaction_display,
            hide_index=True,
            width="stretch",
            column_config={
                "date": st.column_config.DateColumn(
                    "Date",
                    format="DD.MM.YYYY",
                ),
                "description": "Description",
                "amount": "Amount",
            },
        )