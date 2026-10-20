import pandas as pd
import streamlit as st

from finance_tracker.broker_transaction_qa import (
    VALID_TRANSACTION_TYPES,
    dismiss_broker_transaction_issue,
    load_broker_transaction_qa_queue,
    load_instrument_choices,
    load_recent_manual_reviews,
    reopen_broker_transaction_review,
    resolve_broker_transaction,
)
from finance_tracker.formatter import format_number


def _format_amount(
    value: float | None,
    decimal_comma: bool,
) -> str:
    """
    Format an optional monetary amount.

    Args:
        value: Monetary amount.
        decimal_comma: Use European number formatting if True.

    Returns:
        Formatted amount.
    """
    if value is None or pd.isna(value):
        return "—"

    return f"{format_number(float(value), decimal_comma)} €"


def _instrument_options(
    instruments: pd.DataFrame,
) -> tuple[list[int | None], dict[int | None, str]]:
    """
    Build instrument select-box options.

    Args:
        instruments: Existing instruments.

    Returns:
        Instrument IDs and their display labels.
    """
    options: list[int | None] = [None]
    labels: dict[int | None, str] = {None: "— No instrument —"}

    for instrument in instruments.itertuples(index=False):
        instrument_id = int(instrument.id)
        options.append(instrument_id)

        ticker = (
            f" · {instrument.ticker}"
            if pd.notna(instrument.ticker) and instrument.ticker
            else ""
        )
        labels[instrument_id] = (
            f"{instrument.name} · {instrument.isin}{ticker}"
        )

    return options, labels


def _default_instrument_index(
    options: list[int | None],
    instrument_id: int | None,
) -> int:
    """
    Find the current instrument selection index.

    Args:
        options: Select-box options.
        instrument_id: Existing instrument ID.

    Returns:
        Selection index.
    """
    if instrument_id is None or pd.isna(instrument_id):
        return 0

    value = int(instrument_id)

    return options.index(value) if value in options else 0


def _render_review_item(
    row,
    instruments: pd.DataFrame,
    decimal_comma: bool,
) -> None:
    """
    Render one transaction QA item.

    Args:
        row: QA transaction row.
        instruments: Existing instruments.
        decimal_comma: Use European number formatting if True.
    """
    status = str(row.parse_status).upper()
    title = (
        f"{row.booking_date.strftime('%d.%m.%Y')} · "
        f"{row.account_name} · {row.description}"
    )

    with st.expander(title, expanded=True):
        status_col, amount_col, file_col = st.columns([1, 1, 2])

        status_col.metric("Status", status)
        amount_col.metric(
            "Amount",
            _format_amount(row.amount, decimal_comma),
        )
        file_col.caption("Source")
        file_col.write(row.filename or "—")

        if row.parse_message:
            st.warning(str(row.parse_message))

        detail_col, parsed_col = st.columns(2)

        with detail_col:
            st.caption("Statement description")
            st.write(row.description)

            st.caption("Raw detail")
            st.code(row.raw_detail or "—", language=None)

        with parsed_col:
            st.caption("Current parse")
            st.write(f"Type: **{row.transaction_type or '—'}**")
            st.write(f"Subtype: **{row.transaction_subtype or '—'}**")
            st.write(f"Instrument: **{row.instrument_name or '—'}**")
            st.write(f"ISIN: **{row.isin or '—'}**")
            st.write(
                "Quantity: "
                f"**{row.quantity if pd.notna(row.quantity) else '—'}**"
            )

        options, labels = _instrument_options(instruments)
        type_options = sorted(
            transaction_type
            for transaction_type in VALID_TRANSACTION_TYPES
            if transaction_type != "other"
        )

        current_type = str(row.transaction_type or "").lower()
        type_index = (
            type_options.index(current_type)
            if current_type in type_options
            else 0
        )

        form_key = f"transaction_qa_{row.id}"

        with st.form(form_key):
            transaction_type = st.selectbox(
                "Transaction type",
                options=type_options,
                index=type_index,
                key=f"{form_key}_type",
            )

            subtype = st.text_input(
                "Subtype",
                value=row.transaction_subtype or "",
                key=f"{form_key}_subtype",
            )

            selected_instrument = st.selectbox(
                "Instrument",
                options=options,
                index=_default_instrument_index(
                    options=options,
                    instrument_id=row.instrument_id,
                ),
                format_func=lambda value: labels[value],
                key=f"{form_key}_instrument",
            )

            quantity_default = (
                float(row.quantity)
                if pd.notna(row.quantity)
                else 0.0
            )

            quantity = st.number_input(
                "Signed quantity",
                value=quantity_default,
                step=0.000001,
                format="%.6f",
                key=f"{form_key}_quantity",
                help="Buys are positive; sells are negative.",
            )

            save = st.form_submit_button(
                "Save Correction",
                type="primary",
            )

            if save:
                resolved_quantity = (
                    float(quantity)
                    if transaction_type in {"buy", "sell"}
                    else (
                        float(quantity)
                        if abs(float(quantity)) > 1e-12
                        else None
                    )
                )

                try:
                    resolve_broker_transaction(
                        transaction_id=int(row.id),
                        transaction_type=transaction_type,
                        transaction_subtype=subtype or None,
                        instrument_id=selected_instrument,
                        quantity=resolved_quantity,
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.success("Transaction review completed.")
                    st.rerun()

        if row.parse_status == "partial":
            if st.button(
                "Accept As-Is",
                key=f"accept_transaction_{row.id}",
                help=(
                    "Use only if the missing information is optional and does "
                    "not affect portfolio reconstruction."
                ),
            ):
                try:
                    dismiss_broker_transaction_issue(int(row.id))
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.rerun()


def _render_recent_reviews(
    decimal_comma: bool,
) -> None:
    """
    Render recently completed manual reviews.

    Args:
        decimal_comma: Use European number formatting if True.
    """
    reviewed = load_recent_manual_reviews()

    with st.expander(f"Recent Manual Reviews ({len(reviewed)})"):
        if reviewed.empty:
            st.caption("No manually reviewed transactions yet.")
            return

        for row in reviewed.itertuples(index=False):
            cols = st.columns([1, 2, 2, 1, 1])

            cols[0].write(
                pd.Timestamp(row.booking_date).strftime("%d.%m.%Y")
            )
            cols[1].write(row.account_name)
            cols[2].write(row.description)
            cols[3].write(
                _format_amount(row.amount, decimal_comma)
            )

            with cols[4]:
                if st.button(
                    "Reopen",
                    key=f"reopen_transaction_{row.id}",
                ):
                    reopen_broker_transaction_review(int(row.id))
                    st.rerun()


def render_broker_transaction_qa(
    decimal_comma: bool,
) -> None:
    """
    Render broker transaction quality review.

    Args:
        decimal_comma: Use European number formatting if True.
    """
    st.header("Transaction QA")
    st.caption(
        "Review broker transactions that could not be fully classified during import."
    )

    queue = load_broker_transaction_qa_queue()
    instruments = load_instrument_choices()

    if queue.empty:
        st.success("No broker transactions currently require review.")
    else:
        unclassified = int(
            queue["parse_status"].eq("unclassified").sum()
        )
        partial = int(
            queue["parse_status"].eq("partial").sum()
        )

        total_col, unclassified_col, partial_col = st.columns(3)

        total_col.metric("Open Reviews", str(len(queue)))
        unclassified_col.metric("Unclassified", str(unclassified))
        partial_col.metric("Partial", str(partial))

        for row in queue.itertuples(index=False):
            _render_review_item(
                row=row,
                instruments=instruments,
                decimal_comma=decimal_comma,
            )

    _render_recent_reviews(decimal_comma)
