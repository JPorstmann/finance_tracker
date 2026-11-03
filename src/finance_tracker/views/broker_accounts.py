from datetime import date
from typing import Any

import pandas as pd
import streamlit as st

from finance_tracker.allocation import (
    calculate_asset_allocation,
)
from finance_tracker.broker_analytics import (
    build_broker_income_cost_history,
    build_broker_total_value_history,
    calculate_broker_performance,
    load_current_broker_holdings,
    load_latest_broker_data_date,
    value_broker_total_at_date,
)
from finance_tracker.formatter import (
    format_number,
)
from finance_tracker.plots import (
    create_asset_allocation_donut,
    create_broker_income_cost_chart,
    create_broker_top_holdings,
    create_broker_value_history,
)
from finance_tracker.queries import (
    load_broker_snapshots,
    load_broker_transactions,
    load_instrument_metadata,
    load_latest_broker_snapshot,
)
from finance_tracker.snapshot_validation import (
    validate_snapshot,
)
from finance_tracker.views.manual_snapshots import (
    render_manual_snapshot_entry,
)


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

    return (
        f"{format_number(value, decimal_comma)} €"
    )


def _format_percentage(
    value: float | None,
    decimal_comma: bool,
    signed: bool = False,
) -> str:
    """Format a percentage value."""
    if value is None:
        return "—"

    sign = (
        "+"
        if signed
        and value > 0
        else ""
    )

    return (
        f"{sign}"
        f"{format_number(value, decimal_comma)} %"
    )


def _load_metadata_for_holdings(
    holdings: pd.DataFrame,
) -> pd.DataFrame:
    """Load cached metadata needed by holdings."""
    if (
        holdings.empty
        or "instrument_id"
        not in holdings.columns
    ):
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

    return load_instrument_metadata(
        instrument_ids
    )


def _add_metadata_to_holdings(
    holdings: pd.DataFrame,
    metadata: pd.DataFrame,
) -> pd.DataFrame:
    """Add cached metadata fields to holdings."""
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
        .fillna(
            "other"
        )
        .str.replace(
            "_",
            " ",
            regex=False,
        )
        .str.title()
    )

    return result


def _calculate_cash_flow_summary(
    transactions: pd.DataFrame,
) -> dict[str, float | int]:
    """Calculate selected-period cash-flow metrics."""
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

    data["transaction_type"] = (
        data["transaction_type"]
        .fillna("")
        .str.lower()
    )

    data["transaction_subtype"] = (
        data["transaction_subtype"]
        .fillna("")
        .str.lower()
    )

    data["amount"] = pd.to_numeric(
        data["amount"],
        errors="coerce",
    ).fillna(
        0.0
    )

    internal_transfer_mask = data[
        "transaction_subtype"
    ].eq(
        "internal_transfer_candidate"
    )

    deposits = data.loc[
        (
            data["transaction_type"].eq(
                "deposit"
            )
            & ~internal_transfer_mask
        ),
        "amount",
    ].clip(
        lower=0
    ).sum()

    withdrawals = abs(
        data.loc[
            (
                data["transaction_type"].eq(
                    "withdrawal"
                )
                & ~internal_transfer_mask
            ),
            "amount",
        ].clip(
            upper=0
        ).sum()
    )

    income = data.loc[
        data["transaction_type"].isin(
            INCOME_TRANSACTION_TYPES
        ),
        "amount",
    ].sum()

    tax_mask = (
        data["transaction_type"].eq(
            "tax"
        )
        | data["transaction_subtype"].str.contains(
            "tax",
            na=False,
        )
    )

    taxes = data.loc[
        tax_mask,
        "amount",
    ].sum()

    fee_column = pd.to_numeric(
        data.get(
            "fees",
            pd.Series(
                index=data.index,
                dtype=float,
            ),
        ),
        errors="coerce",
    ).fillna(
        0.0
    )

    fees = abs(
        fee_column.sum()
    )

    standalone_fee_mask = (
        data["transaction_type"].eq(
            "fee"
        )
        & fee_column.eq(
            0.0
        )
    )

    fees += abs(
        data.loc[
            standalone_fee_mask,
            "amount",
        ].clip(
            upper=0
        ).sum()
    )

    return {
        "deposits": float(
            deposits
        ),
        "withdrawals": float(
            withdrawals
        ),
        "external_cash_flow": float(
            deposits
            - withdrawals
        ),
        "income": float(
            income
        ),
        "fees": float(
            fees
        ),
        "taxes": float(
            taxes
        ),
        "net_income": float(
            income
            + taxes
            - fees
        ),
        "transaction_count": len(
            data
        ),
    }


def _load_history(
    account_id: int,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """Load account-value history."""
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
    """Render an individual broker dashboard."""
    st.header(
        account.name
    )

    st.caption(
        f"{account.institution} · Broker"
    )

    render_manual_snapshot_entry(
        account_id=account.id
    )

    valuation_date = load_latest_broker_data_date(
        account_id=account.id,
        requested_end=end_date,
    )

    if valuation_date is None:
        st.warning(
            "No broker valuation date is available "
            "for the selected period."
        )
        return

    snapshot = load_latest_broker_snapshot(
        account.id
    )

    transactions = load_broker_transactions(
        account_id=account.id,
        start_date=start_date.isoformat(),
        end_date=valuation_date.isoformat(),
    )

    cash_flow = _calculate_cash_flow_summary(
        transactions
    )

    income_history = build_broker_income_cost_history(
        transactions
    )

    history = _load_history(
        account_id=account.id,
        start_date=start_date,
        end_date=valuation_date,
    )

    performance = calculate_broker_performance(
        account_id=account.id,
        start_date=start_date,
        end_date=valuation_date,
    )

    holdings = load_current_broker_holdings(
        account_id=account.id,
        valuation_date=valuation_date,
    )

    valuation_summary = value_broker_total_at_date(
        account_id=account.id,
        valuation_date=valuation_date,
    )

    if holdings.empty:
        st.warning(
            "No broker holdings can currently "
            "be reconstructed."
        )

        _render_broker_transactions(
            transactions=transactions,
            decimal_comma=decimal_comma,
        )

        return

    metadata = _load_metadata_for_holdings(
        holdings
    )

    allocation = calculate_asset_allocation(
        holdings=holdings,
        metadata=metadata,
    )

    _render_headline_metrics(
        snapshot=snapshot,
        history=history,
        valuation_summary=valuation_summary,
        performance=performance,
        cash_flow=cash_flow,
        valuation_date=valuation_date,
        requested_end_date=end_date,
        decimal_comma=decimal_comma,
    )

    _render_history_and_allocation(
        history=history,
        snapshots=load_broker_snapshots(
            account.id
        ),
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
    )


def _render_headline_metrics(
    snapshot: dict | None,
    history: pd.DataFrame,
    valuation_summary: dict | None,
    performance: dict,
    cash_flow: dict[str, float | int],
    valuation_date: date,
    requested_end_date: date,
    decimal_comma: bool,
) -> None:
    """Render headline broker metrics."""
    current_value = None

    if valuation_summary is not None:
        current_value = float(
            valuation_summary["total_value"]
        )

    elif not history.empty:
        current_value = float(
            history.iloc[
                -1
            ]["market_value"]
        )

    elif snapshot is not None:
        current_value = float(
            snapshot["total_value"]
            or 0.0
        )

    invested_capital = performance.get(
        "invested_capital"
    )

    gain_loss = (
        performance.get(
            "gain_loss"
        )
        if performance.get(
            "available"
        )
        else None
    )

    return_pct = (
        performance.get(
            "money_weighted_return_pct"
        )
        if performance.get(
            "available"
        )
        else None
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
        "Portfolio Value",
        _format_currency(
            current_value,
            decimal_comma,
        ),
        help=(
            "Securities plus reconstructed cash "
            "at the latest imported broker date."
        ),
    )

    capital_col.metric(
        "Invested Capital",
        _format_currency(
            (
                float(
                    invested_capital
                )
                if invested_capital is not None
                else None
            ),
            decimal_comma,
        ),
        help=(
            "Known opening capital basis plus net "
            "external deposits and withdrawals."
        ),
    )

    gain_col.metric(
        "Gain / Loss",
        _format_currency(
            (
                float(
                    gain_loss
                )
                if gain_loss is not None
                else None
            ),
            decimal_comma,
        ),
        help=(
            "Current portfolio value minus invested capital. "
            "May be partial if some positions cannot be priced."
        ),
    )

    return_col.metric(
        "MWR",
        _format_percentage(
            (
                float(
                    return_pct
                )
                if return_pct is not None
                else None
            ),
            decimal_comma,
            signed=True,
        ),
        help=(
            "Annualized money-weighted return (XIRR). "
            "May be partial if closing valuation is incomplete."
        ),
    )

    income_col.metric(
        "Income",
        _format_currency(
            float(
                cash_flow["income"]
            ),
            decimal_comma,
        ),
        help=(
            "Dividends, distributions and interest "
            "in the selected date range."
        ),
    )

    captions = [
        (
            "Portfolio state and prices as of "
            f"{valuation_date.strftime('%d.%m.%Y')}."
        )
    ]

    if valuation_date < requested_end_date:
        captions.append(
            "Newer account activity is not yet "
            "available in the imported statements."
        )

    if performance.get(
        "capital_available"
    ):
        effective_start = performance[
            "effective_start_date"
        ]

        captions.append(
            "Performance anchor: "
            f"{effective_start.strftime('%d.%m.%Y')}."
        )

    if (
        performance.get(
            "available"
        )
        and not performance.get(
            "complete",
            False,
        )
    ):
        valued_positions = int(
            performance.get(
                "valued_positions",
                0,
            )
            or 0
        )

        position_count = int(
            performance.get(
                "position_count",
                0,
            )
            or 0
        )

        if position_count:
            captions.append(
                "Performance is PARTIAL: "
                f"{valued_positions} / "
                f"{position_count} positions "
                f"are currently valued."
            )

        else:
            captions.append(
                "Performance is PARTIAL because "
                "price coverage is incomplete."
            )

    elif not performance.get(
        "available"
    ):
        reason = performance.get(
            "reason"
        )

        if reason:
            captions.append(
                str(
                    reason
                )
            )

    st.caption(
        " ".join(
            captions
        )
    )


def _render_history_and_allocation(
    history: pd.DataFrame,
    snapshots: pd.DataFrame,
    allocation: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render portfolio history and asset allocation."""
    history_col, allocation_col = st.columns(
        [
            2,
            1,
        ],
        gap="large",
    )

    with history_col:
        st.subheader(
            "Portfolio History"
        )

        if history.empty:
            st.info(
                "No historical broker valuation "
                "could be reconstructed."
            )

        else:
            figure = create_broker_value_history(
                history_df=history,
                snapshot_df=snapshots,
                decimal_comma=decimal_comma,
            )

            st.plotly_chart(
                figure,
                width="stretch",
            )

            incomplete_points = int(
                (
                    ~history["complete"]
                ).sum()
            )

            if incomplete_points:
                st.caption(
                    f"{incomplete_points} historical "
                    f"valuation point(s) have incomplete "
                    f"price coverage or transaction history."
                )

    with allocation_col:
        st.subheader(
            "Asset Allocation"
        )

        if allocation.empty:
            st.info(
                "No asset-allocation metadata "
                "is available."
            )

        else:
            figure = create_asset_allocation_donut(
                allocation_df=allocation,
                decimal_comma=decimal_comma,
            )

            st.plotly_chart(
                figure,
                width="stretch",
            )


def _render_dashboard_detail_row(
    holdings: pd.DataFrame,
    valuation_summary: dict | None,
    performance: dict,
    cash_flow: dict[str, float | int],
    income_history: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render performance, income and top holdings."""
    (
        performance_col,
        income_col,
        holdings_col,
    ) = st.columns(
        3,
        gap="large",
    )

    with performance_col:
        st.subheader(
            "Performance"
        )

        if performance.get(
            "available"
        ):
            label = (
                "Gain / Loss"
                if performance.get(
                    "complete"
                )
                else "Gain / Loss · Partial"
            )

            st.metric(
                label,
                _format_currency(
                    float(
                        performance["gain_loss"]
                    ),
                    decimal_comma,
                ),
                delta=_format_percentage(
                    performance.get(
                        "simple_return_pct"
                    ),
                    decimal_comma,
                    signed=True,
                ),
            )

            if performance.get(
                "complete"
            ):
                st.caption(
                    "MWR is annualized XIRR and accounts "
                    "for external cash-flow timing."
                )

            else:
                st.caption(
                    "The calculation uses the available "
                    "portfolio valuation. Missing prices "
                    "make this result a lower-bound estimate."
                )

        elif performance.get(
            "capital_available"
        ):
            st.metric(
                "Invested Capital",
                _format_currency(
                    float(
                        performance[
                            "invested_capital"
                        ]
                    ),
                    decimal_comma,
                ),
            )

            st.caption(
                "Invested capital can be calculated, "
                "but no usable closing valuation exists."
            )

        elif valuation_summary is not None:
            st.metric(
                "Portfolio Value",
                _format_currency(
                    float(
                        valuation_summary[
                            "total_value"
                        ]
                    ),
                    decimal_comma,
                ),
            )

            st.caption(
                "Performance is unavailable "
                "for this period."
            )

        else:
            st.metric(
                "Return",
                "—",
            )

    with income_col:
        st.subheader(
            "Income / Costs"
        )

        if income_history.empty:
            st.info(
                "No income, fee or tax transactions "
                "are available for the selected range."
            )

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

            st.plotly_chart(
                figure,
                width="stretch",
            )

        st.caption(
            "Selected range · Net income: "
            f"{_format_currency(
                float(
                    cash_flow['net_income']
                ),
                decimal_comma,
            )}"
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
    """Render largest portfolio positions."""
    st.subheader(
        "Top Holdings"
    )

    if (
        holdings.empty
        or "market_value"
        not in holdings.columns
    ):
        st.info(
            "No holdings are available."
        )
        return

    valid = holdings[
        holdings["market_value"].notna()
        & (
            holdings["market_value"] > 0
        )
    ].copy()

    if valid.empty:
        st.info(
            "No valued holdings are available."
        )
        return

    total_value = float(
        valid["market_value"].sum()
    )

    valid["allocation"] = (
        valid["market_value"]
        / total_value
        * 100
    )

    top = valid.nlargest(
        limit,
        "market_value",
    ).copy()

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

    st.plotly_chart(
        figure,
        width="stretch",
    )


def _render_holdings_table(
    holdings: pd.DataFrame,
    metadata: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render detailed reconstructed holdings."""
    st.subheader(
        f"Holdings ({len(holdings)})"
    )

    if holdings.empty:
        st.info(
            "No holdings are available."
        )
        return

    display = _add_metadata_to_holdings(
        holdings=holdings,
        metadata=metadata,
    )

    total_market_value = float(
        display["market_value"].sum()
    )

    display["allocation"] = (
        display["market_value"]
        / total_market_value
        * 100
        if total_market_value
        else 0.0
    )

    display = (
        display.sort_values(
            "market_value",
            ascending=False,
        )
        .reset_index(
            drop=True
        )
    )

    display["quantity"] = display[
        "quantity"
    ].map(
        lambda value: format_number(
            value,
            decimal_comma,
        )
    )

    display["latest_price"] = display[
        "latest_price"
    ].map(
        lambda value: (
            _format_currency(
                value,
                decimal_comma,
            )
            if pd.notna(
                value
            )
            else "—"
        )
    )

    display["market_value"] = display[
        "market_value"
    ].map(
        lambda value: (
            _format_currency(
                value,
                decimal_comma,
            )
            if pd.notna(
                value
            )
            else "—"
        )
    )

    display["allocation"] = display[
        "allocation"
    ].map(
        lambda value: (
            f"{format_number(
                value,
                decimal_comma,
            )} %"
        )
    )

    columns = [
        "name",
        "isin",
        "yahoo_symbol",
        "asset_class",
        "quantity",
        "latest_price",
        "market_value",
        "allocation",
    ]

    st.dataframe(
        display[
            columns
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "name": "Instrument",
            "isin": "ISIN",
            "yahoo_symbol": "Yahoo",
            "asset_class": "Asset Class",
            "quantity": "Quantity",
            "latest_price": "Price",
            "market_value": "Value",
            "allocation": "Allocation",
        },
    )


def _render_broker_transactions(
    transactions: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render broker transactions."""
    with st.expander(
        f"Transactions ({len(transactions)})"
    ):
        if transactions.empty:
            st.info(
                "No broker transactions are available "
                "for the selected period."
            )
            return

        display = transactions.copy()

        display["amount"] = display[
            "amount"
        ].map(
            lambda value: _format_currency(
                value,
                decimal_comma,
            )
        )

        display["fees"] = display[
            "fees"
        ].map(
            lambda value: (
                _format_currency(
                    value,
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


def _render_statements_and_validation(
    account_id: int,
    snapshot_id: int,
    decimal_comma: bool,
) -> None:
    """Render official statement history and validation."""
    snapshots = load_broker_snapshots(
        account_id
    )

    comparison, summary = validate_snapshot(
        snapshot_id
    )

    with st.expander(
        "Official Statements & Validation"
    ):
        (
            coverage_col,
            price_col,
            history_col,
        ) = st.columns(
            3
        )

        coverage_col.metric(
            "Position Coverage",
            (
                f"{summary[
                    'position_coverage_pct'
                ]:.1f} %"
            ),
        )

        price_col.metric(
            "Price Matches",
            (
                f"{summary[
                    'price_matches'
                ]} / "
                f"{summary[
                    'position_count'
                ]}"
            ),
        )

        history_col.metric(
            "Incomplete Histories",
            str(
                summary[
                    "incomplete_histories"
                ]
            ),
        )

        if not comparison.empty:
            st.dataframe(
                comparison,
                hide_index=True,
                width="stretch",
            )

        if not snapshots.empty:
            st.markdown(
                "**Statement History**"
            )

            st.dataframe(
                snapshots,
                hide_index=True,
                width="stretch",
            )


def _render_income_fees_cashflows(
    transactions: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """Render income, fees, taxes and cash flows."""
    with st.expander(
        "Income / Fees / Cashflows"
    ):
        if transactions.empty:
            st.info(
                "No broker cash-flow transactions "
                "are available."
            )
            return

        data = transactions.copy()

        transaction_type = (
            data["transaction_type"]
            .fillna("")
            .str.lower()
        )

        transaction_subtype = (
            data["transaction_subtype"]
            .fillna("")
            .str.lower()
        )

        relevant = (
            transaction_type.isin(
                CASH_FLOW_TRANSACTION_TYPES
            )
            | transaction_subtype.str.contains(
                "tax",
                na=False,
            )
        )

        display = data.loc[
            relevant
        ].copy()

        if display.empty:
            st.info(
                "No income, fee, tax or cash-flow "
                "transactions are available."
            )
            return

        display["amount"] = display[
            "amount"
        ].map(
            lambda value: _format_currency(
                value,
                decimal_comma,
            )
        )

        st.dataframe(
            display,
            hide_index=True,
            width="stretch",
        )


def _render_market_data_details(
    holdings: pd.DataFrame,
    metadata: pd.DataFrame,
) -> None:
    """Render cached market-data details."""
    with st.expander(
        "Market Data / Instrument Details"
    ):
        if holdings.empty:
            st.info(
                "No instrument details are available."
            )
            return

        if metadata.empty:
            st.info(
                "No cached Yahoo metadata is available."
            )
            return

        display = _add_metadata_to_holdings(
            holdings=holdings,
            metadata=metadata,
        )

        st.dataframe(
            display,
            hide_index=True,
            width="stretch",
        )