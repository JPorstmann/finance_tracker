import pandas as pd
import streamlit as st

from finance_tracker.config import sync_accounts
from finance_tracker.db import init_db
from finance_tracker.formatter import format_number
from finance_tracker.importer import scan_new_files
from finance_tracker.plots import create_account_donut, create_bank_plot
from finance_tracker.queries import load_accounts, load_balances, load_transactions
from finance_tracker.app_styling import apply_app_style, render_compact_controls


def initialize_app() -> None:
    """
    Initialize the database, account configuration, and source files.
    """
    init_db()
    sync_accounts()

    # Scan source folders only once per Streamlit session.
    if "initial_scan_complete" not in st.session_state:
        st.session_state["imported_files"] = scan_new_files()
        st.session_state["initial_scan_complete"] = True


def main() -> None:
    """
    Run the Finance Tracker application.
    """
    st.set_page_config(
        page_title="Finance Tracker",
        page_icon="€",
        layout="wide",
    )

    initialize_app()

    # Apply app styling for compact options renderer
    apply_app_style()

    st.title("Finance Tracker")

    decimal_comma = render_compact_controls(scan_new_files)

    accounts = load_accounts()

    if accounts.empty:
        st.warning("No accounts configured.")
        return

    tabs = st.tabs(
        ["Overview"] + accounts["name"].tolist()
    )

    # Overview tab.
    with tabs[0]:
        overview = []

        for account in accounts.itertuples():
            balance_df = load_balances(account.id)

            if balance_df.empty:
                continue

            latest = balance_df.iloc[-1]

            overview.append({
                "Institution": account.institution,
                "Account": account.name,
                "Value": latest["value"],
                "Date": latest["date"].date(),
            })

        if overview:
            overview_df = pd.DataFrame(overview)

            # Current account distribution.
            donut = create_account_donut(
                overview_df,
                decimal_comma=decimal_comma,
            )

            st.plotly_chart(
                donut,
                width="stretch",
            )

            st.subheader("Accounts")

            # Create a display-only copy.
            overview_display = overview_df.copy()

            overview_display["Value"] = (
                overview_display["Value"].apply(
                    lambda value: (
                        f"{format_number(value, decimal_comma)} €"
                    )
                )
            )

            st.dataframe(
                overview_display,
                hide_index=True,
                width="stretch",
                column_config={
                    "Date": st.column_config.DateColumn(
                        "Date",
                        format="DD.MM.YYYY",
                    ),
                },
            )

        else:
            st.info("No account balances available.")

    # Individual account tabs.
    for tab, account in zip(
        tabs[1:],
        accounts.itertuples(),
    ):
        with tab:
            st.subheader(account.name)

            st.caption(
                f"{account.institution} · "
                f"{account.account_type}"
            )

            transaction_df = load_transactions(account.id)
            balance_df = load_balances(account.id)

            if transaction_df.empty:
                st.info("No transactions available.")
                continue

            if balance_df.empty:
                st.warning("No balance snapshots available.")
                continue

            figure = create_bank_plot(
                transaction_df,
                balance_df,
                decimal_comma=decimal_comma,
            )

            st.plotly_chart(
                figure,
                width="stretch",
            )

            st.subheader("Transactions")

            # Format values only for display.
            transaction_display = transaction_df.copy()

            transaction_display["amount"] = (
                transaction_display["amount"].apply(
                    lambda value: (
                        f"{format_number(value, decimal_comma)} €"
                    )
                )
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


if __name__ == "__main__":
    main()