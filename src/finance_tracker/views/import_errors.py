from collections.abc import Callable

import pandas as pd
import streamlit as st

from finance_tracker.import_errors import (
    file_still_exists,
    load_open_import_errors,
    load_recent_resolved_import_errors,
)


def render_import_errors(scan_function: Callable[[], int]) -> None:
    """Render persistent statement-import failures."""
    st.header("Import Errors")
    st.caption(
        "A failed statement is isolated and logged here. Other statements "
        "continue importing normally."
    )

    errors = load_open_import_errors()

    if errors.empty:
        st.success("No statement import errors require attention.")
    else:
        st.warning(f"{len(errors)} statement file(s) could not be imported.")

        if st.button("Retry All Failed Imports", type="primary"):
            scan_function()
            st.rerun()

        for row in errors.itertuples(index=False):
            title = f"{row.account_name} · {row.filename} · {row.error_type}"

            with st.expander(title, expanded=True):
                account_col, extractor_col, attempts_col = st.columns(3)

                account_col.metric("Account", row.account_name)
                extractor_col.metric("Extractor", row.extractor)
                attempts_col.metric("Attempts", str(int(row.occurrence_count)))

                if not file_still_exists(row.file_path):
                    st.warning(
                        "The original file is no longer present at its stored path."
                    )

                st.write(f"**Error:** {row.error_message}")
                st.caption(f"Path: {row.file_path}")

                if pd.notna(row.last_seen):
                    last_seen = pd.Timestamp(row.last_seen)
                    st.caption(
                        f"Last failed: {last_seen.strftime('%d.%m.%Y %H:%M:%S')}"
                    )

                with st.expander("Technical Details"):
                    st.code(row.traceback or "No traceback available.")

    recent = load_recent_resolved_import_errors()

    with st.expander(f"Recently Resolved ({len(recent)})"):
        if recent.empty:
            st.caption("No resolved import errors yet.")
            return

        st.dataframe(
            recent,
            hide_index=True,
            width="stretch",
            column_config={
                "account_name": "Account",
                "filename": "File",
                "extractor": "Extractor",
                "error_type": "Error",
                "occurrence_count": "Attempts",
                "resolved_at": st.column_config.DatetimeColumn(
                    "Resolved",
                    format="DD.MM.YYYY HH:mm",
                ),
            },
        )
