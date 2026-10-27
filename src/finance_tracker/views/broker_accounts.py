from datetime import date
from typing import Any

import pandas as pd
import streamlit as st

from finance_tracker.allocation import calculate_asset_allocation
from finance_tracker.formatter import format_number
from finance_tracker.holdings import reconstruct_holdings
from finance_tracker.plots import (
    create_asset_allocation_donut,
    create_broker_income_cost_chart,
    create_broker_top_holdings,
    create_broker_value_history,
)
from finance_tracker.queries import (
    load_broker_snapshot_positions,
    load_broker_snapshots,
    load_broker_transactions,
    load_instrument_metadata,
    load_latest_broker_snapshot,
)
from finance_tracker.snapshot_validation import validate_snapshot
from finance_tracker.broker_analytics import (
    build_broker_income_cost_history,
    build_broker_total_value_history,
    calculate_broker_performance,
)
from finance_tracker.valuation import (
    value_broker_account,
)
from finance_tracker.views.manual_snapshots import render_manual_snapshot_entry


INCOME_TRANSACTION_TYPES = {
    "distribution",
    "dividend",
    "income",
    "interest",
}

CASH_FLOW_TRANSACTION_TYPES = {
    "deposit",
    "withdrawal",
    "distribution",
    "dividend",
    "income",
    "interest",
    "fee",
    "tax",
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
    signed: bool = False,
) -> str:
    """Format a percentage value."""
    if value is None:
        return "—"

    sign = "+" if signed and value > 0 else ""
    return f"{sign}{format_number(value, decimal_comma)} %"


def _load_metadata_for_holdings(
    holdings: pd.DataFrame,
) -> pd.DataFrame:
    """Load cached metadata required by the supplied holdings."""
    if holdings.empty or "instrument_id" not in holdings.columns:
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


def _add_metadata_to_holdings(
    holdings: pd.DataFrame,
    metadata: pd.DataFrame,
) -> pd.DataFrame:
    """Add selected cached metadata fields to holdings."""
    if holdings.empty:
        return holdings.copy()

    result = holdings.copy()

    if metadata.empty:
        result["asset_class"] = "Other"
        result["yahoo_symbol"] = None
        return result

    selected_metadata = metadata[
        [
            "instrument_id",
            "yahoo_symbol",
            "primary_asset_class",
        ]
    ].copy()

    result = result.merge(
        selected_metadata,
        on="instrument_id",
        how="left",
    )

    result["asset_class"] = (
        result["primary_asset_class"]
        .fillna("other")
        .str.replace("_", " ", regex=False)
        .str.title()
    )

    return result


def _calculate_cash_flow_summary(
    transactions: pd.DataFrame,
) -> dict[str, float | int]:
    """Calculate selected-period broker cash-flow metrics."""
    if transactions.empty:
        return {
            "deposits": 0.0,
            "withdrawals": 0.0,
            "external_cash_flow": 0.0,
            "income": 0.0,
            "fees": 0.0,
            "taxes": 0.0,
            "net_income": 0.0,
            "transaction_count": 0,
        }

    data = transactions.copy()
    data["transaction_type"] = data["transaction_type"].fillna("").str.lower()
    data["transaction_subtype"] = data["transaction_subtype"].fillna("").str.lower()
    data["amount"] = pd.to_numeric(data["amount"], errors="coerce").fillna(0.0)

    internal_transfer_mask = data["transaction_subtype"].eq(
        "internal_transfer_candidate"
    )

    deposits = data.loc[
        data["transaction_type"].eq("deposit") & ~internal_transfer_mask,
        "amount",
    ].clip(lower=0).sum()

    withdrawals = abs(
        data.loc[
            data["transaction_type"].eq("withdrawal") & ~internal_transfer_mask,
            "amount",
        ].clip(upper=0).sum()
    )

    income = data.loc[
        data["transaction_type"].isin(INCOME_TRANSACTION_TYPES),
        "amount",
    ].sum()

    tax_mask = (
            data["transaction_type"].eq("tax")
            | data["transaction_subtype"].str.contains("tax", na=False)
    )
    taxes = data.loc[tax_mask, "amount"].sum()

    fee_column = pd.to_numeric(
        data.get("fees", pd.Series(index=data.index, dtype=float)),
        errors="coerce",
    ).fillna(0.0)

    fees = abs(fee_column.sum())
    standalone_fee_mask = data["transaction_type"].eq("fee") & fee_column.eq(0.0)
    fees += abs(data.loc[standalone_fee_mask, "amount"].clip(upper=0).sum())

    return {
        "deposits": float(deposits),
        "withdrawals": float(withdrawals),
        "external_cash_flow": float(deposits - withdrawals),
        "income": float(income),
        "fees": float(fees),
        "taxes": float(taxes),
        "net_income": float(income + taxes - fees),
        "transaction_count": len(data),
    }


def _load_reconstructed_portfolio_data(
    account_id: int,
) -> tuple[pd.DataFrame, dict | None]:
    """Load current reconstructed holdings and valuation summary."""
    raw_holdings = reconstruct_holdings(
        account_id=account_id,
        strict=False,
    )

    if raw_holdings.empty:
        return pd.DataFrame(), None

    try:
        return value_broker_account(account_id=account_id)
    except Exception as exc:
        st.warning(
            "Holdings were reconstructed, but current market valuation is unavailable."
        )
        st.caption(str(exc))
        return pd.DataFrame(), None


def _load_history(
    account_id: int,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """Load broker value history once for the page render."""
    return build_broker_total_value_history(
        account_id=account_id,
        start_date=start_date,
        end_date=end_date,
    )


def render_broker_account(
    account: Any,
    start_date: date,
    end_date: date,
    decimal_comma: bool,
) -> None:
    """Render an individual broker account dashboard."""
    st.header(account.name)
    st.caption(f"{account.institution} · Broker")

    render_manual_snapshot_entry(account_id=account.id)

    snapshot = load_latest_broker_snapshot(account.id)
    transactions = load_broker_transactions(
        account_id=account.id,
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
    )
    cash_flow = _calculate_cash_flow_summary(transactions)
    income_history = build_broker_income_cost_history(transactions)
    history = _load_history(
        account_id=account.id,
        start_date=start_date,
        end_date=end_date,
    )
    performance = calculate_broker_performance(
        account_id=account.id,
        start_date=start_date,
        end_date=end_date,
    )

    valuation_summary = None

    if snapshot is not None:
        holdings = load_broker_snapshot_positions(snapshot["id"])
    else:
        holdings, valuation_summary = _load_reconstructed_portfolio_data(account.id)

        if holdings.empty:
            st.warning("No broker holdings can currently be reconstructed.")
            _render_broker_transactions(
                transactions=transactions,
                decimal_comma=decimal_comma,
            )
            return

    metadata = _load_metadata_for_holdings(holdings)
    allocation = calculate_asset_allocation(
        holdings=holdings,
        metadata=metadata,
    )

    _render_headline_metrics(
        holdings=holdings,
        snapshot=snapshot,
        history=history,
        valuation_summary=valuation_summary,
        performance=performance,
        cash_flow=cash_flow,
        decimal_comma=decimal_comma,
    )

    _render_history_and_allocation(
        history=history,
        snapshots=load_broker_snapshots(account.id),
        allocation=allocation,
        decimal_comma=decimal_comma,
    )

    _render_dashboard_detail_row(
        holdings=holdings,
        valuation_summary=valuation_summary,
        performance=performance,
        cash_flow=cash_flow,
        income_history=income_history,
        decimal_comma=decimal_comma,
    )

    _render_holdings_table(
        holdings=holdings,
        metadata=metadata,
        snapshot=snapshot,
        decimal_comma=decimal_comma,
    )


    _render_broker_transactions(
        transactions=transactions,
        decimal_comma=decimal_comma,
    )

    if snapshot is not None:
        _render_statements_and_validation(
            account_id=account.id,
            snapshot_id=snapshot["id"],
            decimal_comma=decimal_comma,
        )

    _render_income_fees_cashflows(
        transactions=transactions,
        decimal_comma=decimal_comma,
    )

    _render_market_data_details(
        holdings=holdings,
        metadata=metadata,
        decimal_comma=decimal_comma,
    )


def _render_headline_metrics(
    holdings: pd.DataFrame,
    snapshot: dict | None,
    history: pd.DataFrame,
    valuation_summary: dict | None,
    performance: dict,
    cash_flow: dict[str, float | int],
    decimal_comma: bool,
) -> None:
    """Render the five headline broker metrics."""
    current_value = None
    invested_capital = None
    gain_loss = None
    return_pct = None

    if performance.get("available"):
        current_value = float(performance["end_value"])
        invested_capital = performance.get("invested_capital")
        gain_loss = float(performance["investment_gain"])
        return_pct = performance.get("money_weighted_return_pct")
    elif not history.empty:
        current_value = float(history.iloc[-1]["market_value"])
    elif snapshot is not None:
        current_value = float(snapshot["total_value"] or 0.0)
    elif valuation_summary is not None:
        current_value = float(valuation_summary["market_value"])
        invested_capital = float(valuation_summary["cost_basis"])
        gain_loss = float(valuation_summary["unrealized_gain"])
        return_pct = float(valuation_summary["unrealized_gain_pct"])

    value_col, capital_col, gain_col, return_col, income_col = st.columns(5)

    value_col.metric(
        "Portfolio Value",
        _format_currency(current_value, decimal_comma),
        help="Current securities plus reconstructed broker cash where a reliable cash anchor exists.",
    )

    capital_col.metric(
        "Invested Capital",
        _format_currency(
            float(invested_capital) if invested_capital is not None else None,
            decimal_comma,
        ),
        help=(
            "Net external contributions since account inception when the imported history starts with a deposit. "
            "Otherwise this remains unavailable rather than being inferred."
        ),
    )

    gain_col.metric(
        "Gain / Loss",
        _format_currency(gain_loss, decimal_comma),
        help="Investment gain over the effective selected performance period after external cash flows.",
    )

    return_col.metric(
        "MWR",
        _format_percentage(
            float(return_pct) if return_pct is not None else None,
            decimal_comma,
            signed=True,
        ),
        help="Annualized money-weighted return (XIRR), accounting for the timing of deposits and withdrawals.",
    )

    income_col.metric(
        "Income",
        _format_currency(float(cash_flow["income"]), decimal_comma),
        help="Dividends, distributions and interest in the selected date range.",
    )

    if performance.get("available"):
        effective_start = performance["effective_start_date"]
        if effective_start != performance["requested_start_date"]:
            st.caption(
                "Performance starts at the first reliable valuation anchor on "
                f"{effective_start.strftime('%d.%m.%Y')}."
            )
    elif snapshot is not None:
        snapshot_date = pd.Timestamp(snapshot["date"]).strftime("%d.%m.%Y")
        st.caption(
            f"Latest official statement: {snapshot_date}. Performance is unavailable for the selected "
            "period because a complete opening and closing valuation could not be established."
        )
    else:
        st.caption("Current portfolio reconstructed from transaction history and cached Yahoo prices.")

def _render_history_and_allocation(
    history: pd.DataFrame,
    snapshots: pd.DataFrame,
    allocation: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render portfolio history beside asset-class allocation."""
    history_col, allocation_col = st.columns(
        [2, 1],
        gap="large",
    )

    with history_col:
        st.subheader("Portfolio History")

        if history.empty:
            st.info("No historical broker valuation could be reconstructed for the selected period.")
        else:
            figure = create_broker_value_history(
                history_df=history,
                snapshot_df=snapshots,
                decimal_comma=decimal_comma,
            )
            st.plotly_chart(figure, width="stretch")

            incomplete_points = int((~history["complete"]).sum())
            if incomplete_points:
                st.caption(
                    f"{incomplete_points} historical valuation point(s) are based on incomplete "
                    "transaction history or incomplete price coverage."
                )

    with allocation_col:
        st.subheader("Asset Allocation")

        if allocation.empty:
            st.info("No asset-allocation metadata is available for this portfolio.")
        else:
            figure = create_asset_allocation_donut(
                allocation_df=allocation,
                decimal_comma=decimal_comma,
            )
            st.plotly_chart(figure, width="stretch")


def _render_dashboard_detail_row(
    holdings: pd.DataFrame,
    valuation_summary: dict | None,
    performance: dict,
    cash_flow: dict[str, float | int],
    income_history: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render Performance, Income and Top Holdings."""
    performance_col, income_col, holdings_col = st.columns(3, gap="large")

    with performance_col:
        st.subheader("Performance")

        if performance.get("available"):
            st.metric(
                "Investment Gain",
                _format_currency(float(performance["investment_gain"]), decimal_comma),
                delta=_format_percentage(
                    performance.get("money_weighted_return_pct"),
                    decimal_comma,
                    signed=True,
                ),
            )
            st.caption(
                "MWR is annualized XIRR and accounts for the timing of external cash flows."
            )
        elif valuation_summary is not None:
            st.metric(
                "Unrealized P/L",
                _format_currency(float(valuation_summary["unrealized_gain"]), decimal_comma),
                delta=_format_percentage(
                    float(valuation_summary["unrealized_gain_pct"]),
                    decimal_comma,
                    signed=True,
                ),
            )
            st.caption("Cash-flow-aware performance is unavailable for this period.")
        else:
            st.metric("Return", "—")
            st.caption("No complete performance period is available.")

    with income_col:
        st.subheader("Income / Costs")

        if income_history.empty:
            st.info("No income, fee, or tax transactions are available in the selected date range.")
        else:
            figure = create_broker_income_cost_chart(
                income_df=income_history,
                decimal_comma=decimal_comma,
            )
            figure.update_layout(
                height=260,
                margin={
                    "t": 5,
                    "b": 25,
                    "l": 10,
                    "r": 10,
                },
            )
            st.plotly_chart(figure, width="stretch")

        st.caption(
            "Selected range · Net income: "
            f"{_format_currency(float(cash_flow['net_income']), decimal_comma)}"
        )

    with holdings_col:
        _render_top_holdings(
            holdings=holdings,
            decimal_comma=decimal_comma,
            compact=True,
        )

def _render_top_holdings(
    holdings: pd.DataFrame,
    decimal_comma: bool,
    limit: int = 5,
    compact: bool = False,
) -> None:
    """Render the largest portfolio positions as a horizontal bar chart."""
    st.subheader("Top Holdings")

    if holdings.empty or "market_value" not in holdings.columns:
        st.info("No holdings are available.")
        return

    valid = holdings[
        holdings["market_value"].notna()
        & (holdings["market_value"] > 0)
    ].copy()

    if valid.empty:
        st.info("No valued holdings are available.")
        return

    total_value = float(valid["market_value"].sum())
    valid["allocation"] = valid["market_value"] / total_value * 100
    top = valid.nlargest(limit, "market_value").copy()

    figure = create_broker_top_holdings(
        holdings_df=top,
        decimal_comma=decimal_comma,
    )

    if compact:
        figure.update_layout(
            height=260,
            margin={
                "t": 5,
                "b": 25,
                "l": 10,
                "r": 10,
            },
        )

    st.plotly_chart(figure, width="stretch")

def _render_holdings_table(
    holdings: pd.DataFrame,
    metadata: pd.DataFrame,
    snapshot: dict | None,
    decimal_comma: bool,
) -> None:
    """Render the detailed holdings table."""
    st.subheader(f"Holdings ({len(holdings)})")

    if holdings.empty:
        st.info("No holdings are available.")
        return

    display = _add_metadata_to_holdings(
        holdings=holdings,
        metadata=metadata,
    )

    total_market_value = float(display["market_value"].sum())
    display["allocation"] = (
        display["market_value"] / total_market_value * 100
        if total_market_value
        else 0.0
    )

    display = display.sort_values("market_value", ascending=False).reset_index(drop=True)
    display["quantity"] = display["quantity"].map(
        lambda value: format_number(value, decimal_comma)
    )
    display["market_value"] = display["market_value"].map(
        lambda value: _format_currency(value, decimal_comma)
    )
    display["allocation"] = display["allocation"].map(
        lambda value: f"{format_number(value, decimal_comma)} %"
    )

    if snapshot is not None:
        display["statement_price"] = display["statement_price"].map(
            lambda value: _format_currency(value, decimal_comma)
        )

        columns = [
            "name",
            "isin",
            "yahoo_symbol",
            "asset_class",
            "quantity",
            "statement_price",
            "market_value",
            "allocation",
        ]

        column_config = {
            "name": "Instrument",
            "isin": "ISIN",
            "yahoo_symbol": "Yahoo",
            "asset_class": "Asset Class",
            "quantity": "Quantity",
            "statement_price": "Price",
            "market_value": "Value",
            "allocation": "Allocation",
        }
    else:
        display["average_cost"] = display["average_cost"].map(
            lambda value: _format_currency(value, decimal_comma)
        )
        display["latest_price"] = display["latest_price"].map(
            lambda value: _format_currency(value, decimal_comma)
        )
        display["unrealized_gain"] = display["unrealized_gain"].map(
            lambda value: _format_currency(value, decimal_comma)
        )

        columns = [
            "name",
            "isin",
            "yahoo_symbol",
            "asset_class",
            "quantity",
            "average_cost",
            "latest_price",
            "market_value",
            "unrealized_gain",
            "allocation",
        ]

        column_config = {
            "name": "Instrument",
            "isin": "ISIN",
            "yahoo_symbol": "Yahoo",
            "asset_class": "Asset Class",
            "quantity": "Quantity",
            "average_cost": "Avg. Cost",
            "latest_price": "Price",
            "market_value": "Value",
            "unrealized_gain": "P/L",
            "allocation": "Allocation",
        }

    st.dataframe(
        display[columns],
        hide_index=True,
        width="stretch",
        column_config=column_config,
    )


def _render_broker_transactions(
    transactions: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render broker transactions for the selected period."""
    with st.expander(f"Transactions ({len(transactions)})"):
        if transactions.empty:
            st.info("No broker transactions are available for the selected period.")
            return

        display = transactions.copy()
        display["amount"] = display["amount"].map(
            lambda value: _format_currency(value, decimal_comma)
        )
        display["fees"] = display["fees"].map(
            lambda value: (
                _format_currency(value, decimal_comma)
                if pd.notna(value)
                else "—"
            )
        )

        st.dataframe(
            display,
            hide_index=True,
            width="stretch",
            column_config={
                "booking_date": st.column_config.DateColumn(
                    "Date",
                    format="DD.MM.YYYY",
                ),
                "transaction_type": "Type",
                "transaction_subtype": "Subtype",
                "description": "Description",
                "quantity": "Quantity",
                "amount": "Amount",
                "fees": "Fees",
                "isin": "ISIN",
                "name": "Instrument",
            },
        )


def _render_statements_and_validation(
    account_id: int,
    snapshot_id: int,
    decimal_comma: bool,
) -> None:
    """Render official statements and validation in one dashboard section."""
    snapshots = load_broker_snapshots(account_id)
    comparison, summary = validate_snapshot(snapshot_id)

    with st.expander("Official Statements & Validation"):
        coverage_col, price_col, history_col = st.columns(3)
        coverage_col.metric(
            "Position Coverage",
            f"{summary['position_coverage_pct']:.1f} %",
        )
        price_col.metric(
            "Price Matches",
            f"{summary['price_matches']} / {summary['position_count']}",
        )
        history_col.metric(
            "Incomplete Histories",
            str(summary["incomplete_histories"]),
        )

        st.write(
            "Official securities value: "
            f"{_format_currency(summary['official_securities_value'], decimal_comma)}"
        )
        st.write(
            "Comparable official value: "
            f"{_format_currency(summary['comparable_official_value'], decimal_comma)}"
        )

        if summary["full_comparison_available"]:
            st.success("The official snapshot can be fully reconstructed.")
        else:
            st.info(
                "Full portfolio reconstruction is currently unavailable because the "
                "transaction history is incomplete."
            )

        validation_display = comparison[
            [
                "name",
                "quantity_status",
                "price_status",
                "price_difference_pct",
            ]
        ].copy()
        validation_display["price_difference_pct"] = validation_display[
            "price_difference_pct"
        ].map(
            lambda value: f"{value:+.2f} %" if pd.notna(value) else "—"
        )

        st.dataframe(
            validation_display,
            hide_index=True,
            width="stretch",
            column_config={
                "name": "Instrument",
                "quantity_status": "Quantity",
                "price_status": "Price",
                "price_difference_pct": "Price Difference",
            },
        )

        if snapshots.empty:
            return

        st.markdown("**Statement History**")
        display = snapshots.copy()

        for column in (
            "securities_value",
            "cash_value",
            "total_value",
        ):
            display[column] = display[column].map(
                lambda value: _format_currency(value, decimal_comma)
            )

        st.dataframe(
            display[
                [
                    "date",
                    "securities_value",
                    "cash_value",
                    "total_value",
                ]
            ],
            hide_index=True,
            width="stretch",
            column_config={
                "date": st.column_config.DateColumn(
                    "Date",
                    format="DD.MM.YYYY",
                ),
                "securities_value": "Securities",
                "cash_value": "Cash",
                "total_value": "Total",
            },
        )


def _render_income_fees_cashflows(
    transactions: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render income, fee, tax and external cash-flow transactions."""
    with st.expander("Income / Fees / Cashflows"):
        if transactions.empty:
            st.info("No broker cash-flow transactions are available for the selected period.")
            return

        data = transactions.copy()
        transaction_type = data["transaction_type"].fillna("").str.lower()
        transaction_subtype = data["transaction_subtype"].fillna("").str.lower()

        relevant = (
            transaction_type.isin(CASH_FLOW_TRANSACTION_TYPES)
            | transaction_subtype.str.contains("tax", na=False)
        )
        display = data.loc[relevant].copy()

        if display.empty:
            st.info("No income, fee, tax or external cash-flow transactions are available.")
            return

        display["amount"] = display["amount"].map(
            lambda value: _format_currency(value, decimal_comma)
        )
        display["fees"] = display["fees"].map(
            lambda value: (
                _format_currency(value, decimal_comma)
                if pd.notna(value)
                else "—"
            )
        )

        columns = [
            column
            for column in (
                "booking_date",
                "transaction_type",
                "transaction_subtype",
                "description",
                "amount",
                "fees",
                "name",
            )
            if column in display.columns
        ]

        st.dataframe(
            display[columns],
            hide_index=True,
            width="stretch",
            column_config={
                "booking_date": st.column_config.DateColumn(
                    "Date",
                    format="DD.MM.YYYY",
                ),
                "transaction_type": "Type",
                "transaction_subtype": "Subtype",
                "description": "Description",
                "amount": "Amount",
                "fees": "Fees",
                "name": "Instrument",
            },
        )


def _render_market_data_details(
    holdings: pd.DataFrame,
    metadata: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render cached market-data and instrument details."""
    with st.expander("Market Data / Instrument Details"):
        if holdings.empty:
            st.info("No instrument details are available.")
            return

        display = _add_metadata_to_holdings(
            holdings=holdings,
            metadata=metadata,
        )

        metadata_columns = [
            column
            for column in (
                "instrument_id",
                "yahoo_symbol",
                "quote_type",
                "category",
                "fund_family",
                "long_name",
                "currency",
                "primary_asset_class",
                "metadata_status",
                "retrieved_at",
            )
            if column in metadata.columns
        ]

        if metadata.empty:
            st.info("No cached Yahoo metadata is available for these holdings.")
            return

        details = display[
            [
                "instrument_id",
                "name",
                "isin",
                "yahoo_symbol",
                "asset_class",
            ]
        ].merge(
            metadata[metadata_columns],
            on=["instrument_id", "yahoo_symbol"],
            how="left",
        )

        st.dataframe(
            details,
            hide_index=True,
            width="stretch",
            column_config={
                "name": "Instrument",
                "isin": "ISIN",
                "yahoo_symbol": "Yahoo",
                "asset_class": "Asset Class",
                "quote_type": "Yahoo Type",
                "category": "Category",
                "fund_family": "Fund Family",
                "long_name": "Yahoo Name",
                "currency": "Currency",
                "primary_asset_class": "Normalized Class",
                "metadata_status": "Metadata",
                "retrieved_at": st.column_config.DatetimeColumn(
                    "Retrieved",
                    format="DD.MM.YYYY HH:mm",
                ),
            },
        )
