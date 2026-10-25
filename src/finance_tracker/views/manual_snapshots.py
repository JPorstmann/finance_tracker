from datetime import date

import pandas as pd
import streamlit as st
from sqlalchemy import text

from finance_tracker.db import engine
from finance_tracker.instruments import get_or_create_instrument


POSITION_COLUMNS = ["ISIN", "Name", "Quantity", "Statement Price", "Currency"]


def is_manual_broker_account(account_id: int) -> bool:
    """Return True if the configured extractor is manual."""
    with engine.connect() as connection:
        extractor = connection.execute(
            text("SELECT extractor FROM accounts WHERE id = :account_id"),
            {"account_id": account_id},
        ).scalar_one_or_none()

    return extractor == "manual"


def _default_statement_date() -> date:
    """Return the previous calendar year-end."""
    today = date.today()
    return date(today.year - 1, 12, 31)


def _empty_position_table() -> pd.DataFrame:
    """Return the initial editable position table."""
    return pd.DataFrame(
        [{
            "ISIN": "",
            "Name": "",
            "Quantity": None,
            "Statement Price": None,
            "Currency": "EUR",
        }],
        columns=POSITION_COLUMNS,
    )


def _normalize_positions(positions: pd.DataFrame) -> pd.DataFrame:
    """Validate and normalize manually entered positions."""
    normalized = positions.copy()

    normalized["ISIN"] = normalized["ISIN"].fillna("").astype(str).str.strip().str.upper()
    normalized["Name"] = normalized["Name"].fillna("").astype(str).str.strip()
    normalized["Currency"] = normalized["Currency"].fillna("EUR").astype(str).str.strip().str.upper()

    normalized["Quantity"] = pd.to_numeric(normalized["Quantity"], errors="coerce")
    normalized["Statement Price"] = pd.to_numeric(normalized["Statement Price"], errors="coerce")

    populated = (
        normalized["ISIN"].ne("")
        | normalized["Name"].ne("")
        | normalized["Quantity"].notna()
        | normalized["Statement Price"].notna()
    )
    normalized = normalized[populated].copy()

    if normalized.empty:
        raise ValueError("Enter at least one portfolio position.")

    if normalized["ISIN"].eq("").any():
        raise ValueError("Every position requires an ISIN.")

    if normalized["Name"].eq("").any():
        raise ValueError("Every position requires an instrument name.")

    invalid_isin = ~normalized["ISIN"].str.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d")
    if invalid_isin.any():
        raise ValueError("One or more ISIN values are invalid.")

    if normalized["Quantity"].isna().any() or (normalized["Quantity"] <= 0).any():
        raise ValueError("Every position requires a quantity greater than zero.")

    if normalized["Statement Price"].isna().any() or (normalized["Statement Price"] < 0).any():
        raise ValueError("Every position requires a non-negative statement price.")

    normalized.loc[normalized["Currency"].eq(""), "Currency"] = "EUR"
    normalized["Market Value"] = normalized["Quantity"] * normalized["Statement Price"]

    return normalized.reset_index(drop=True)


def save_manual_broker_snapshot(
    account_id: int,
    snapshot_date: date,
    positions: pd.DataFrame,
    cash_value: float = 0.0,
    note: str | None = None,
) -> int:
    """Insert or replace one manual broker snapshot."""
    securities_value = float(positions["Market Value"].sum())
    total_value = securities_value + float(cash_value)

    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO broker_snapshots (
                    account_id,
                    source_file_id,
                    date,
                    securities_value,
                    cash_value,
                    total_value,
                    source,
                    note
                )
                VALUES (
                    :account_id,
                    NULL,
                    :date,
                    :securities_value,
                    :cash_value,
                    :total_value,
                    'manual',
                    :note
                )
                ON CONFLICT (account_id, date, source)
                DO UPDATE SET
                    source_file_id = NULL,
                    securities_value = excluded.securities_value,
                    cash_value = excluded.cash_value,
                    total_value = excluded.total_value,
                    note = excluded.note
                """
            ),
            {
                "account_id": account_id,
                "date": snapshot_date.isoformat(),
                "securities_value": securities_value,
                "cash_value": float(cash_value),
                "total_value": total_value,
                "note": note or None,
            },
        )

        snapshot_id = int(
            connection.execute(
                text(
                    """
                    SELECT id
                    FROM broker_snapshots
                    WHERE account_id = :account_id
                      AND date = :date
                      AND source = 'manual'
                    """
                ),
                {
                    "account_id": account_id,
                    "date": snapshot_date.isoformat(),
                },
            ).scalar_one()
        )

        connection.execute(
            text(
                """
                DELETE FROM broker_snapshot_positions
                WHERE broker_snapshot_id = :snapshot_id
                """
            ),
            {"snapshot_id": snapshot_id},
        )

        for _, row in positions.iterrows():
            instrument_id = get_or_create_instrument(
                connection=connection,
                isin=row["ISIN"],
                name=row["Name"],
            )

            connection.execute(
                text(
                    """
                    INSERT INTO broker_snapshot_positions (
                        broker_snapshot_id,
                        instrument_id,
                        quantity,
                        statement_price,
                        market_value,
                        currency
                    )
                    VALUES (
                        :broker_snapshot_id,
                        :instrument_id,
                        :quantity,
                        :statement_price,
                        :market_value,
                        :currency
                    )
                    """
                ),
                {
                    "broker_snapshot_id": snapshot_id,
                    "instrument_id": instrument_id,
                    "quantity": float(row["Quantity"]),
                    "statement_price": float(row["Statement Price"]),
                    "market_value": float(row["Market Value"]),
                    "currency": row["Currency"],
                },
            )

    return snapshot_id


def render_manual_snapshot_entry(account_id: int) -> None:
    """Render annual manual statement entry for a manual broker account."""
    if not is_manual_broker_account(account_id):
        return

    with st.expander("Add / Update Annual Statement"):
        st.caption(
            "Enter the positions exactly as shown on the physical annual statement. "
            "Saving the same date again replaces the previous manual snapshot."
        )

        with st.form(
            key=f"manual_snapshot_form_{account_id}",
            clear_on_submit=False,
        ):
            statement_date = st.date_input(
                "Statement date",
                value=_default_statement_date(),
            )

            cash_value = st.number_input(
                "Cash balance",
                value=0.0,
                step=1.0,
                format="%.2f",
            )

            note = st.text_input("Note", placeholder="Optional")

            positions = st.data_editor(
                _empty_position_table(),
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
                column_config={
                    "ISIN": st.column_config.TextColumn("ISIN", required=True),
                    "Name": st.column_config.TextColumn("Instrument", required=True),
                    "Quantity": st.column_config.NumberColumn(
                        "Quantity",
                        min_value=0.0,
                        format="%.6f",
                        required=True,
                    ),
                    "Statement Price": st.column_config.NumberColumn(
                        "Statement Price",
                        min_value=0.0,
                        format="%.4f",
                        required=True,
                    ),
                    "Currency": st.column_config.TextColumn("Currency", default="EUR"),
                },
            )

            submitted = st.form_submit_button(
                "Save Annual Statement",
                type="primary",
            )

        if not submitted:
            return

        try:
            normalized = _normalize_positions(positions)
            snapshot_id = save_manual_broker_snapshot(
                account_id=account_id,
                snapshot_date=statement_date,
                positions=normalized,
                cash_value=float(cash_value),
                note=note,
            )
        except Exception as exc:
            st.error(str(exc))
            return

        total_value = float(normalized["Market Value"].sum()) + float(cash_value)

        st.success(
            f"Annual statement saved. Snapshot #{snapshot_id} · "
            f"portfolio value {total_value:,.2f} EUR"
        )
        st.rerun()
