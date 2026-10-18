import pandas as pd
import streamlit as st

from datetime import date

from finance_tracker.app_styling import apply_app_style, render_sidebar_controls
from finance_tracker.config import sync_accounts
from finance_tracker.db import engine, init_db
from finance_tracker.formatter import format_number
from finance_tracker.importer import scan_new_files
from finance_tracker.plots import create_account_donut, create_transfer_sankey, get_account_colors
from finance_tracker.queries import (
    load_accounts,
    load_balances,
    load_confirmed_transfers,
    load_pending_transfers,
    load_rejected_transfers,
    load_transactions,
    load_transfer_flows,
)
from finance_tracker.transfer_matcher import find_transfer_candidates, set_transfer_status
from finance_tracker.views.cash_accounts import render_cash_account
from finance_tracker.views.broker_accounts import render_broker_account

from finance_tracker.market_data.resolver import resolve_unmapped_instruments
from finance_tracker.market_data.sync import (
    sync_instrument_metadata,
    sync_market_prices,
)


CASH_ACCOUNT_TYPES = {"checking", "savings", "credit_card"}
BROKER_ACCOUNT_TYPES = {"broker"}


def initialize_app() -> None:
    """Initialize the database, account configuration, filters, and source files."""
    init_db()
    sync_accounts()
    initialize_filters()

    if "selected_view" not in st.session_state:
        st.session_state.selected_view = "overview"

    if "initial_scan_complete" not in st.session_state:
        st.session_state["imported_files"] = scan_and_match()
        st.session_state["initial_scan_complete"] = True


def scan_and_match() -> int:
    """
    Import statements and synchronize dependent application data.

    Returns:
        Number of newly imported files.
    """
    imported_files = scan_new_files()

    with engine.begin() as connection:
        resolved_instruments = resolve_unmapped_instruments(
            connection
        )

    if imported_files or resolved_instruments:
        sync_market_prices()

    sync_instrument_metadata()

    find_transfer_candidates()

    return imported_files


def initialize_filters() -> None:
    """Initialize default dashboard filter values."""
    today = date.today()

    if "transfer_start_date" not in st.session_state:
        st.session_state.transfer_start_date = date(today.year, 1, 1)

    if "transfer_end_date" not in st.session_state:
        st.session_state.transfer_end_date = today


def _set_view(view: str) -> None:
    """
    Select the visible application view.

    Args:
        view: Internal route identifier.
    """
    st.session_state.selected_view = view


def _navigation_button(label: str, view: str, key: str) -> None:
    """
    Render one sidebar navigation button.

    Args:
        label: Visible button label.
        view: Internal route identifier.
        key: Unique Streamlit widget key.
    """
    selected = st.session_state.selected_view == view

    st.button(
        label,
        key=key,
        type="primary" if selected else "secondary",
        width="stretch",
        on_click=_set_view,
        args=(view,),
    )


def render_sidebar(
    accounts: pd.DataFrame,
) -> tuple[bool, date, date]:
    """
    Render global controls and application navigation.

    Args:
        accounts: Configured account DataFrame.

    Returns:
        Decimal format selection and inclusive date range.
    """
    with st.sidebar:
        st.title("Finance Tracker")

        decimal_comma, start_date, end_date = render_sidebar_controls(
            scan_function=scan_and_match,
        )

        st.divider()

        _navigation_button(
            label="Overview",
            view="overview",
            key="nav_overview",
        )

        st.divider()

        st.caption("CASH ACCOUNTS")

        _navigation_button(
            label="Overview",
            view="cash_overview",
            key="nav_cash_overview",
        )

        cash_accounts = accounts[
            accounts["account_type"].isin(CASH_ACCOUNT_TYPES)
        ]

        for account in cash_accounts.itertuples():
            _navigation_button(
                label=account.name,
                view=f"account:{account.id}",
                key=f"nav_account_{account.id}",
            )

        st.divider()

        st.caption("BROKER ACCOUNTS")

        _navigation_button(
            label="Overview",
            view="broker_overview",
            key="nav_broker_overview",
        )

        broker_accounts = accounts[
            accounts["account_type"].isin(BROKER_ACCOUNT_TYPES)
        ]

        for account in broker_accounts.itertuples():
            _navigation_button(
                label=account.name,
                view=f"account:{account.id}",
                key=f"nav_account_{account.id}",
            )

        st.divider()

        _navigation_button(
            label="Transfers",
            view="transfers",
            key="nav_transfers",
        )

    return decimal_comma, start_date, end_date


def render_main_overview(
    accounts: pd.DataFrame,
    account_colors: dict[str, str],
    start_date: date,
    end_date: date,
    decimal_comma: bool,
) -> None:
    """
    Render the application-wide overview.

    Args:
        accounts: Configured accounts.
        account_colors: Stable account color mapping.
        start_date: Inclusive selected start date.
        end_date: Inclusive selected end date.
        decimal_comma: Use European number formatting if True.
    """
    st.header("Overview")

    overview = []

    for account in accounts.itertuples():
        balance_df = load_balances(account.id)

        if balance_df.empty:
            continue

        latest = balance_df.iloc[-1]

        overview.append(
            {
                "Institution": account.institution,
                "Account": account.name,
                "Value": latest["value"],
                "Date": latest["date"].date(),
            }
        )

    if not overview:
        st.info("No account balances available.")
        return

    overview_df = pd.DataFrame(overview)

    donut = create_account_donut(
        overview_df,
        decimal_comma=decimal_comma,
        account_colors=account_colors,
    )

    st.plotly_chart(
        donut,
        width="stretch",
    )

    st.subheader("Transfers between accounts")

    transfer_flows = load_transfer_flows(
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
    )

    if transfer_flows.empty:
        st.info("No confirmed transfers available for the selected period.")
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

    with st.expander("Account Details"):
        overview_display = overview_df.copy()

        overview_display["Value"] = overview_display["Value"].apply(
            lambda value: f"{format_number(value, decimal_comma)} €"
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


def render_cash_overview(
    accounts: pd.DataFrame,
    start_date: date,
    end_date: date,
    decimal_comma: bool,
) -> None:
    """
    Render the minimal combined cash-account overview.

    Args:
        accounts: Configured accounts.
        start_date: Inclusive selected start date.
        end_date: Inclusive selected end date.
        decimal_comma: Use European number formatting if True.
    """
    st.header("Cash Accounts")
    st.caption("Combined overview of checking, savings, and credit-card accounts.")

    cash_accounts = accounts[accounts["account_type"].isin(CASH_ACCOUNT_TYPES)]

    if cash_accounts.empty:
        st.info("No cash accounts configured.")
        return

    current_balance = 0.0
    period_cash_flow = 0.0
    rows = []

    for account in cash_accounts.itertuples():
        balance_df = load_balances(account.id, end_date=end_date.isoformat())

        transaction_df = load_transactions(account.id, end_date=end_date.isoformat())

        if not balance_df.empty:
            latest_balance = float(balance_df.iloc[-1]["value"])
            latest_date = balance_df.iloc[-1]["date"].date()
            current_balance += latest_balance
        else:
            latest_balance = 0.0
            latest_date = None

        if not transaction_df.empty:
            visible_transactions = transaction_df[
                (transaction_df["date"] >= pd.Timestamp(start_date))
                & (transaction_df["date"] <= pd.Timestamp(end_date))
            ]

            account_cash_flow = float(visible_transactions["amount"].sum())
            period_cash_flow += account_cash_flow
        else:
            account_cash_flow = 0.0

        rows.append(
            {
                "Institution": account.institution,
                "Account": account.name,
                "Balance": latest_balance,
                "Net Flow": account_cash_flow,
                "Date": latest_date,
            }
        )

    balance_col, flow_col, account_col = st.columns(3)

    balance_col.metric("Combined Balance",f"{format_number(current_balance, decimal_comma)} €")

    flow_col.metric("Net Cash Flow",f"{format_number(period_cash_flow, decimal_comma)} €")

    account_col.metric("Accounts", str(len(cash_accounts)),)

    cash_display = pd.DataFrame(rows)

    cash_display["Balance"] = cash_display["Balance"].apply(
        lambda value: f"{format_number(value, decimal_comma)} €"
    )

    cash_display["Net Flow"] = cash_display["Net Flow"].apply(
        lambda value: f"{format_number(value, decimal_comma)} €"
    )

    st.dataframe(
        cash_display,
        hide_index=True,
        width="stretch",
        column_config={
            "Date": st.column_config.DateColumn(
                "Date",
                format="DD.MM.YYYY",
            ),
        },
    )


def render_broker_overview(accounts: pd.DataFrame) -> None:
    """
    Render the temporary broker-account overview shell.

    Args:
        accounts: Configured accounts.
    """
    st.header("Broker Accounts")
    st.caption("Combined overview of investment accounts.")

    broker_accounts = accounts[accounts["account_type"].isin(BROKER_ACCOUNT_TYPES)]

    if broker_accounts.empty:
        st.info("No broker accounts configured.")
        return

    st.info("Broker portfolio aggregation will be added in the next implementation step.")


def render_account_view(
    accounts: pd.DataFrame,
    account_id: int,
    start_date: date,
    end_date: date,
    decimal_comma: bool,
) -> None:
    """
    Render an individual account.

    Args:
        accounts: Configured accounts.
        account_id: Database ID of the selected account.
        start_date: Inclusive selected start date.
        end_date: Inclusive selected end date.
        decimal_comma: Use European number formatting if True.
    """
    matching_accounts = accounts[accounts["id"] == account_id]

    if matching_accounts.empty:
        st.error("The selected account no longer exists.")
        return

    account = next(matching_accounts.itertuples())

    if account.account_type in CASH_ACCOUNT_TYPES:
        render_cash_account(
            account=account,
            start_date=start_date,
            end_date=end_date,
            decimal_comma=decimal_comma,
        )
        return

    if account.account_type in BROKER_ACCOUNT_TYPES:
        render_broker_account(
            account=account,
            start_date=start_date,
            end_date=end_date,
            decimal_comma=decimal_comma,
        )
        return

    st.warning(f"No dedicated view is available for account type '{account.account_type}'.")


def render_transfers(decimal_comma: bool) -> None:
    """
    Render transfer review and confirmed transfer history.

    Args:
        decimal_comma: Use European number formatting if True.
    """
    st.header("Transfers")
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

        st.caption(
            f"Confidence: {transfer.confidence:.0%} · "
            f"Match method: {transfer.match_method}"
        )

        confirm_col, reject_col, _ = st.columns([1, 1, 6])

        with confirm_col:
            if st.button(
                "Confirm",
                key=f"confirm_transfer_{transfer.id}",
                type="primary",
            ):
                set_transfer_status(
                    transfer.id,
                    "confirmed",
                )
                st.rerun()

        with reject_col:
            if st.button(
                "Reject",
                key=f"reject_transfer_{transfer.id}",
            ):
                set_transfer_status(
                    transfer.id,
                    "rejected",
                )
                st.rerun()

        st.divider()

    st.subheader("Confirmed Transfers")

    confirmed_transfers = load_confirmed_transfers()

    if confirmed_transfers.empty:
        st.caption("No confirmed transfers yet.")
    else:
        confirmed_display = confirmed_transfers[
            [
                "source_date",
                "source_account",
                "destination_account",
                "amount",
            ]
        ].copy()

        confirmed_display["amount"] = confirmed_display["amount"].apply(
            lambda value: f"{format_number(value, decimal_comma)} €"
        )

        st.dataframe(
            confirmed_display,
            hide_index=True,
            width="stretch",
            column_config={
                "source_date": st.column_config.DateColumn(
                    "Date",
                    format="DD.MM.YYYY",
                ),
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
                [
                    "source_date",
                    "source_account",
                    "destination_account",
                    "amount",
                ]
            ].copy()

            rejected_display["amount"] = rejected_display["amount"].apply(
                lambda value: f"{format_number(value, decimal_comma)} €"
            )

            st.dataframe(
                rejected_display,
                hide_index=True,
                width="stretch",
                column_config={
                    "source_date": st.column_config.DateColumn(
                        "Date",
                        format="DD.MM.YYYY",
                    ),
                    "source_account": "From",
                    "destination_account": "To",
                    "amount": "Amount",
                },
            )


def main() -> None:
    """Run the Finance Tracker application."""
    st.set_page_config(
        page_title="Finance Tracker",
        page_icon="€",
        layout="wide",
    )

    initialize_app()
    apply_app_style()

    accounts = load_accounts()

    if accounts.empty:
        st.warning("No accounts configured.")
        return

    decimal_comma, start_date, end_date = render_sidebar(accounts=accounts)

    account_colors = get_account_colors(accounts["name"].tolist())

    selected_view = st.session_state.selected_view

    if selected_view == "overview":
        render_main_overview(
            accounts=accounts,
            account_colors=account_colors,
            start_date=start_date,
            end_date=end_date,
            decimal_comma=decimal_comma,
        )
        return

    if selected_view == "cash_overview":
        render_cash_overview(
            accounts=accounts,
            start_date=start_date,
            end_date=end_date,
            decimal_comma=decimal_comma,
        )
        return

    if selected_view == "broker_overview":
        render_broker_overview(accounts)
        return

    if selected_view == "transfers":
        render_transfers(decimal_comma)
        return

    if selected_view.startswith("account:"):
        account_id = int(selected_view.split(":", maxsplit=1)[1])

        render_account_view(
            accounts=accounts,
            account_id=account_id,
            start_date=start_date,
            end_date=end_date,
            decimal_comma=decimal_comma,
        )
        return

    st.session_state.selected_view = "overview"
    st.rerun()


if __name__ == "__main__":
    main()