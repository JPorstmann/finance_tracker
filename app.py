import pandas as pd
import streamlit as st

from datetime import date

from finance_tracker.config import sync_accounts
from finance_tracker.db import init_db
from finance_tracker.formatter import format_number
from finance_tracker.importer import scan_new_files
from finance_tracker.plots import create_account_donut, create_bank_plot, create_transfer_sankey, get_account_colors
from finance_tracker.app_styling import apply_app_style, render_compact_controls
from finance_tracker.transfer_matcher import find_transfer_candidates, set_transfer_status
from finance_tracker.queries import (
    load_accounts,
    load_balances,
    load_confirmed_transfers,
    load_pending_transfers,
    load_rejected_transfers,
    load_transactions,
    load_transfer_flows
)

def initialize_app() -> None:
    """
    Initialize the database, account configuration, and source files.
    """
    init_db()
    sync_accounts()
    initialize_filters()

    # Scan source folders only once per Streamlit session.
    if "initial_scan_complete" not in st.session_state:
        st.session_state["imported_files"] = scan_and_match()
        st.session_state["initial_scan_complete"] = True

def scan_and_match() -> int:
    """
    Import new statements and detect transfer candidates.

    Returns:
        Number of newly imported files.
    """
    imported_files = scan_new_files()

    if imported_files:
        find_transfer_candidates()

    return imported_files

def initialize_filters() -> None:
    """Initialize default dashboard filter values."""
    today = date.today()

    if "transfer_start_date" not in st.session_state:
        st.session_state.transfer_start_date = date(today.year, 1, 1)

    if "transfer_end_date" not in st.session_state:
        st.session_state.transfer_end_date = today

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

    decimal_comma, start_date, end_date = render_compact_controls(scan_and_match)

    accounts = load_accounts()
    account_colors = get_account_colors(accounts["name"].tolist())

    if accounts.empty:
        st.warning("No accounts configured.")
        return

    tabs = st.tabs(
        ["Overview"] + accounts["name"].tolist() + ["Transfers"]
    )
    overview_tab = tabs[0]
    account_tabs = tabs[1:-1]
    transfers_tab = tabs[-1]

    # Overview tab.
    with overview_tab:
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
            donut = create_account_donut(overview_df,
                                         decimal_comma=decimal_comma,
                                         account_colors=account_colors)

            st.plotly_chart(donut,width="stretch")

            st.subheader("Transfer between accounts")
            transfer_flows = load_transfer_flows(start_date=start_date.isoformat(), end_date=end_date.isoformat())
            if transfer_flows.empty:
                st.info("No confirmed transfers available for the selected period.")
            else:
                sankey = create_transfer_sankey(transfer_flows,
                                                account_colors=account_colors,
                                                decimal_comma=decimal_comma)
                left, center, right = st.columns([1, 5, 1])

                with center:
                    st.plotly_chart(sankey, width="stretch")

            with st.expander("Accounts Details"):
                overview_display = overview_df.copy()

                overview_display["Value"] = overview_display["Value"].apply(
                    lambda value: f"{format_number(value, decimal_comma)} €"
                )

                st.dataframe(overview_display,
                             hide_index=True, width="stretch",
                             column_config={"Date": st.column_config.DateColumn("Date", format="DD.MM.YYYY")}
                             )
        else:
            st.info("No account balances available.")

    # Individual account tabs.
    for tab, account in zip(account_tabs, accounts.itertuples()):
        with tab:
            st.subheader(account.name)

            st.caption(
                f"{account.institution} · "
                f"{account.account_type}"
            )

            transaction_df = load_transactions(account.id,
                                               end_date=end_date.isoformat())

            balance_df = load_balances(account.id,
                                       start_date=start_date.isoformat(),
                                       end_date=end_date.isoformat())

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
    with transfers_tab:
        st.subheader("Transfer Review")

        pending_transfers = load_pending_transfers()

        if pending_transfers.empty:
            st.info("No transfer candidates require review.")

        for transfer in pending_transfers.itertuples():
            st.markdown(
                f"**{transfer.source_account} → {transfer.destination_account}**  \n"
                f"{format_number(abs(transfer.source_amount), decimal_comma)} €"
            )

            source_col, destination_col = st.columns(2)

            with source_col:
                st.caption("Source")
                st.write(transfer.source_date.strftime("%d.%m.%Y"))
                st.write(f"{format_number(transfer.source_amount, decimal_comma)} €")
                st.write(transfer.source_description)

            with destination_col:
                st.caption("Destination")
                st.write(transfer.destination_date.strftime("%d.%m.%Y"))
                st.write(f"{format_number(transfer.destination_amount, decimal_comma)} €")
                st.write(transfer.destination_description)

            st.caption(f"Confidence: {transfer.confidence:.0%} · Match method: {transfer.match_method}")

            confirm_col, reject_col, _ = st.columns([1, 1, 6])

            with confirm_col:
                if st.button("Confirm", key=f"confirm_transfer_{transfer.id}", type="primary"):
                    set_transfer_status(transfer.id, "confirmed")
                    st.rerun()

            with reject_col:
                if st.button("Reject", key=f"reject_transfer_{transfer.id}"):
                    set_transfer_status(transfer.id, "rejected")
                    st.rerun()

            st.divider()

        st.subheader("Confirmed Transfers")

        confirmed_transfers = load_confirmed_transfers()

        if confirmed_transfers.empty:
            st.caption("No confirmed transfers yet.")
        else:
            confirmed_display = confirmed_transfers[
                ["source_date", "source_account", "destination_account", "amount"]
            ].copy()

            confirmed_display["amount"] = confirmed_display["amount"].apply(
                lambda value: f"{format_number(value, decimal_comma)} €"
            )

            st.dataframe(
                confirmed_display,
                hide_index=True,
                width="stretch",
                column_config={
                    "source_date": st.column_config.DateColumn("Date", format="DD.MM.YYYY"),
                    "source_account": "From",
                    "destination_account": "To",
                    "amount": "Amount",
                },
            )

        rejected_transfers = load_rejected_transfers()

        with st.expander(f"Rejected Transfers ({len(rejected_transfers)})"):
            if rejected_transfers.empty:
                st.caption("No rejected transfers.")
            else:
                rejected_display = rejected_transfers[
                    ["source_date", "source_account", "destination_account", "amount"]
                ].copy()

                rejected_display["amount"] = rejected_display["amount"].apply(
                    lambda value: f"{format_number(value, decimal_comma)} €"
                )

                st.dataframe(
                    rejected_display,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        "source_date": st.column_config.DateColumn("Date", format="DD.MM.YYYY"),
                        "source_account": "From",
                        "destination_account": "To",
                        "amount": "Amount",
                    },
                )

if __name__ == "__main__":
    main()