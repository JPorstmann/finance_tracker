import pandas as pd
import streamlit as st

from finance_tracker.market_data.ticker_review import (
    apply_yahoo_symbol_override,
    build_current_yahoo_symbol,
    dismiss_ticker_review,
    load_recent_ticker_reviews,
    load_ticker_review_queue,
    refresh_ticker_review_queue,
    reopen_ticker_review,
    test_yahoo_symbol,
)


def _format_price(
    value: float,
    decimal_comma: bool,
) -> str:
    """Format a Yahoo test price."""
    text = f"{value:,.4f}"

    if decimal_comma:
        text = (
            text.replace(",", "_")
            .replace(".", ",")
            .replace("_", ".")
        )

    return f"{text} €"


def _render_review(
    row,
    decimal_comma: bool,
) -> None:
    """Render one ticker review item."""
    title = f"{row.name} · {row.isin} · {row.issue_type.title()}"

    with st.expander(title, expanded=True):
        status_col, mapping_col, cache_col = st.columns(3)

        status_col.metric("Issue", str(row.issue_type).title())
        mapping_col.metric("Mapping", row.mapping_status or "—")
        cache_col.metric("Cached Prices", str(int(row.cached_price_count or 0)))

        current_symbol = build_current_yahoo_symbol(
            ticker=row.ticker,
            exchange=row.exchange,
            price_lookup_key=row.price_lookup_key,
        )

        details_col, issue_col = st.columns(2)

        with details_col:
            st.caption("Instrument")
            st.write(f"ISIN: **{row.isin}**")
            st.write(f"OpenFIGI ticker: **{row.ticker or '—'}**")
            st.write(f"Exchange: **{row.exchange or '—'}**")
            st.write(f"Yahoo override: **{row.price_lookup_key or '—'}**")
            st.write(f"Current Yahoo symbol: **{current_symbol or '—'}**")

        with issue_col:
            st.caption("Review reason")
            st.write(row.error_message or "No error message.")
            st.write(f"Attempted symbol: **{row.attempted_symbol or '—'}**")
            st.write(f"Metadata: **{row.metadata_status or '—'}**")

            if pd.notna(row.latest_price_date):
                latest_date = pd.Timestamp(row.latest_price_date)
                st.write(f"Latest cached price: **{latest_date.strftime('%d.%m.%Y')}**")

        form_key = f"ticker_review_{row.review_id}"

        with st.form(form_key):
            proposed_symbol = st.text_input(
                "Yahoo symbol",
                value=current_symbol or row.attempted_symbol or "",
                key=f"{form_key}_symbol",
                help="Enter the exact Yahoo Finance symbol, for example WGLD.PA.",
            )

            test_only = st.form_submit_button("Test Symbol")
            save_override = st.form_submit_button(
                "Test & Save Override",
                type="primary",
            )

            if test_only or save_override:
                try:
                    if save_override:
                        result = apply_yahoo_symbol_override(
                            instrument_id=int(row.instrument_id),
                            yahoo_symbol=proposed_symbol,
                        )
                    else:
                        result = test_yahoo_symbol(proposed_symbol)
                except (ValueError, RuntimeError) as exc:
                    st.error(str(exc))
                else:
                    st.success(
                        "Yahoo symbol works. Latest price: "
                        f"{_format_price(result['latest_price'], decimal_comma)}"
                    )

                    if save_override:
                        st.caption(
                            "Override saved. Old Yahoo prices and metadata were cleared "
                            "and will be rebuilt on the next market-data sync."
                        )
                        st.rerun()

        if st.button(
            "Dismiss",
            key=f"dismiss_ticker_review_{row.review_id}",
            help="Close this review without changing the Yahoo symbol.",
        ):
            dismiss_ticker_review(int(row.review_id))
            st.rerun()


def _render_recent_reviews() -> None:
    """Render recently closed ticker reviews."""
    recent = load_recent_ticker_reviews()

    with st.expander(f"Recent Ticker Reviews ({len(recent)})"):
        if recent.empty:
            st.caption("No ticker reviews have been completed yet.")
            return

        for row in recent.itertuples(index=False):
            cols = st.columns([2, 1, 2, 1])

            cols[0].write(row.name)
            cols[1].write(str(row.issue_type).title())
            cols[2].write(row.price_lookup_key or row.attempted_symbol or "—")

            with cols[3]:
                if st.button(
                    "Reopen",
                    key=f"reopen_ticker_review_{row.review_id}",
                ):
                    reopen_ticker_review(int(row.review_id))
                    st.rerun()


def render_ticker_review(
    decimal_comma: bool,
) -> None:
    """
    Render Yahoo ticker review workflow.

    Args:
        decimal_comma: Use European number formatting if True.
    """
    st.header("Ticker Review")
    st.caption(
        "Review instruments whose OpenFIGI mapping, Yahoo prices, or Yahoo metadata require attention."
    )

    if st.button("Refresh Review Queue"):
        detected = refresh_ticker_review_queue()
        st.caption(f"Detected market-data issues: {detected}")
        st.rerun()

    queue = load_ticker_review_queue()

    if queue.empty:
        st.success("No instruments currently require ticker review.")
    else:
        mapping_count = int(queue["issue_type"].eq("mapping").sum())
        price_count = int(queue["issue_type"].eq("price").sum())
        metadata_count = int(queue["issue_type"].eq("metadata").sum())

        total_col, mapping_col, price_col, metadata_col = st.columns(4)

        total_col.metric("Open Reviews", str(len(queue)))
        mapping_col.metric("Mapping", str(mapping_count))
        price_col.metric("Price", str(price_count))
        metadata_col.metric("Metadata", str(metadata_count))

        for row in queue.itertuples(index=False):
            _render_review(
                row=row,
                decimal_comma=decimal_comma,
            )

    _render_recent_reviews()
